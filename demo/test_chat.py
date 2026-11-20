from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
from copy import deepcopy
from collections import Counter
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixture_case import build
from app import LocalHandler
from chat import ChatService, EvidenceIndex, SessionStore, bind_comparison_sources, validate_answer
from http.server import ThreadingHTTPServer
from llm import ChatError, ModelClient, ModelConfig, read_env, response_schema
from retrieval import HybridEvidenceIndex

DEMO = Path(__file__).resolve().parent


def mock_model_client() -> Mock:
    def route(question, catalog, history):
        return {
            "mode": "conversation" if question.lower().strip("!. ") in {"hello", "hi"} else "impact_analysis",
            "document_ids": [
                doc["id"] for doc in catalog["documents"]
                if doc["role"] == "child" and doc["id"].rsplit("_", 1)[0].lower() in question.lower()
            ],
            "change_ids": [], "query": question, "clarification": "",
        }
    return Mock(spec=ModelClient, plan=Mock(side_effect=route))


def answer_for(context: dict, *, model_response: bool = False) -> dict:
    if context.get("mode") == "change_summary":
        changes = [change for change in context["changes"] if change["kind"] == "substantive"]
        categories = list(dict.fromkeys(change["category"] for change in changes))
        groups = [{
            "title": "Synthetic " + category + " comparison",
            "before": "Original supplied wording.", "after": "Updated supplied wording.",
            "change_ids": [change["id"] for change in changes if change["category"] == category],
        } for category in categories]
        answer = {
            "title": "Synthetic revision comparison", "summary": "Test-only grouped comparison.",
            "change_groups": groups, "limitations": [], "follow_up_questions": [],
        }
        return answer if model_response else bind_comparison_sources(answer, context)
    sources = context["sources"]
    parent = next((source["id"] for source in sources if source["role"] == "parent_new"), "")
    if context.get("mode") == "document_qa" and sources and not parent:
        parent = sources[0]["id"]
    docs = []
    for doc_id in context["required_document_ids"]:
        own = next((source["id"] for source in sources if source["document_id"] == doc_id), "")
        docs.append({
            "document_id": doc_id, "assessment": "insufficient_evidence",
            "overview": "This is a test response, not a business conclusion.",
            "relevant_areas": [{"text": "Test-only evidence linkage.", "citations": [own]}] if own else [],
            "potential_impacts": [], "conclusion": "Applicability needs human review.",
            "citations": [own] if own else [],
        })
    return {
        "title": "Synthetic test response",
        "summary": "Evidence-linked test response, not an actual impact assessment.",
        "citations": [parent] if parent else [],
        "parent_changes": [], "documents": docs,
        "recommended_actions": [], "limitations": ["Test fixture only."] if sources else [],
        "follow_up_questions": [],
    }


class RoutingTransportTests(unittest.TestCase):
    def test_wrs_routing_retries_when_model_only_supports_default_temperature(self) -> None:
        catalog = {"wrs_scope": "ST1126-2", "active_selections": []}
        plan = {
            "mode": "impact_analysis", "selections": [], "query": "Assess the selected impact.",
            "clarification": "", "freshness": "reuse",
        }
        opener = Mock()
        opener.open.side_effect = [
            HTTPError(
                "https://example.test/v1/chat/completions", 400, "unsupported temperature", {},
                io.BytesIO(json.dumps({"error": {"message":
                    "Unsupported value: 'temperature' does not support 0.2 with this model. "
                    "Only the default (1) value is supported."
                }}).encode()),
            ),
            io.BytesIO(json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan)}}],
            }).encode()),
        ]
        config = ModelConfig(
            "test-only", provider="openai", base_url="https://example.test/v1",
        )
        with patch("llm.build_opener", return_value=opener):
            result = ModelClient(config).plan("Assess the impact.", catalog, [])
        self.assertEqual(result, plan)
        requests = [json.loads(call.args[0].data) for call in opener.open.call_args_list]
        self.assertEqual(requests[0]["temperature"], 0.2)
        self.assertNotIn("temperature", requests[1])
        self.assertEqual(requests[0]["response_format"]["json_schema"]["name"], "wrs_question_route")

    def test_routing_uses_provider_protocol_and_bounded_timeout(self) -> None:
        catalog = {
            "documents": [{"id": "PARENT_AD", "role": "parent_new"}],
            "change_ids": ["CHG-01"],
        }
        plan = {"mode": "document_qa", "document_ids": ["PARENT_AD"], "change_ids": [],
                "query": "Explain the requirements in PARENT_AD.", "clarification": ""}
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                opener = Mock()
                opener.open.return_value = io.BytesIO(json.dumps({
                    "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(plan)}}],
                }).encode())
                config = ModelConfig("test-only", provider=provider, base_url="https://example.test/v1")
                with patch("llm.build_opener", return_value=opener):
                    result = ModelClient(config).plan("Explain it", catalog, [{"question": "AD?"}])
                self.assertEqual(result, plan)
                self.assertEqual(opener.open.call_args.kwargs["timeout"], 30)
                request = opener.open.call_args.args[0]
                self.assertEqual(request.full_url, "https://example.test/v1/chat/completions")
                payload = json.loads(request.data)
                user = json.loads(payload["messages"][-1]["content"])
                self.assertEqual(user["catalog"], catalog)
                self.assertEqual(user["recent_turns"], [{"question": "AD?"}])
                if provider == "openai":
                    schema = payload["response_format"]["json_schema"]
                    self.assertEqual(schema["name"], "question_route")
                    self.assertEqual(schema["schema"]["properties"]["document_ids"]["items"]["enum"], ["PARENT_AD"])
                    self.assertEqual(payload["max_completion_tokens"], 1200)
                else:
                    self.assertEqual(payload["response_format"], {"type": "json_object"})
                    self.assertIn('"clarification"', payload["messages"][0]["content"])
                    self.assertEqual(payload["max_tokens"], 1200)


class EnvironmentTests(unittest.TestCase):
    def test_dotenv_quotes_comments_and_no_secret_repr(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "\ufeff# local\nMODEL_PROVIDER=openai\nOPENAI_API_KEY='sample-secret' # comment\n"
                'OPENAI_MODEL="gpt-4.1-mini"\n', encoding="utf-8"
            )
            with patch.dict(os.environ, {}, clear=True):
                config = ModelConfig.load(path)
        self.assertEqual(config.api_key, "sample-secret")
        self.assertNotIn("sample-secret", repr(config))

    def test_environment_overrides_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("MODEL_PROVIDER=openai\nOPENAI_API_KEY=file-key\n", encoding="utf-8")
            with patch.dict(os.environ, {"OPENAI_API_KEY": "env-key"}, clear=True):
                self.assertEqual(ModelConfig.load(path).api_key, "env-key")

    def test_company_gateway_uses_explicit_endpoint_and_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                "MODEL_PROVIDER=openai\n"
                "OPENAI_BASE_URL=https://models.agents.seagate.com/v1\n"
                "OPENAI_MODEL=azure/gpt-4.1-mini\n"
                "OPENAI_API_KEY=test-only-genai-token\n", encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                config = ModelConfig.load(path)
        self.assertEqual(config.provider, "openai")
        self.assertEqual(config.base_url, "https://models.agents.seagate.com/v1")
        self.assertEqual(config.model, "azure/gpt-4.1-mini")
        self.assertEqual(config.embedding_model, "azure/text-embedding-3-small")
        self.assertEqual(config.embedding_dimensions, 512)
        self.assertEqual(config.api_key, "test-only-genai-token")
        self.assertNotIn("test-only-genai-token", repr(config))

    def test_missing_key_and_invalid_endpoints_are_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(ChatError, "DEEPSEEK_API_KEY"):
                    ModelConfig.load(path)
            for url in ["http://external.example/v1", "https://user:pass@example.com/v1", "https://example.com/v1?key=value"]:
                path.write_text(f"MODEL_PROVIDER=openai\nOPENAI_API_KEY=fake\nOPENAI_BASE_URL={url}", encoding="utf-8")
                with patch.dict(os.environ, {}, clear=True), self.assertRaises(ChatError):
                    ModelConfig.load(path)

    def test_invalid_assignment_does_not_echo_value(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("secret-without-assignment", encoding="utf-8")
            with self.assertRaises(ChatError) as raised:
                read_env(path)
            self.assertNotIn("secret-without", str(raised.exception))

    def test_deepseek_is_default_and_never_uses_an_openai_key(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("OPENAI_API_KEY=openai-only", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ChatError, "not reused"):
                ModelConfig.load(path)
            path.write_text("DEEPSEEK_API_KEY=deepseek-only\nOPENAI_API_KEY=openai-only", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                config = ModelConfig.load(path)
        self.assertEqual(config.provider, "deepseek")
        self.assertEqual(config.model, "deepseek-chat")
        self.assertEqual(config.base_url, "https://api.deepseek.com")
        self.assertEqual(config.api_key, "deepseek-only")

    def test_unknown_provider_and_placeholder_keys_fail_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("MODEL_PROVIDER=unknown", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ChatError, "MODEL_PROVIDER"):
                ModelConfig.load(path)
            path.write_text("DEEPSEEK_API_KEY=your_deepseek_api_key", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ChatError, "DEEPSEEK_API_KEY"):
                ModelConfig.load(path)


class GroundingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = build(DEMO.parent, DEMO)
        cls.index = EvidenceIndex(cls.data)

    def test_broad_impact_covers_all_seven_without_claiming_full_review(self) -> None:
        context = self.index.context("Analyze downstream impact on all seven documents.")
        self.assertEqual(len(context["required_document_ids"]), 7)
        self.assertEqual(len(context["coverage"]), 7)
        for coverage in context["coverage"]:
            self.assertGreater(coverage["retrieved_paragraphs"], 0)
            self.assertLess(coverage["retrieved_paragraphs"], coverage["total_paragraphs"])
        self.assertIn("D2000034047", context["missing_references"])
        validate_answer(answer_for(context), context)

    def test_focused_scope_and_actual_da_maximum_life_evidence(self) -> None:
        context = self.index.context("Does the Cloud System exception affect RQIDC001_AV and its DA maximum life?")
        self.assertEqual(context["required_document_ids"], ["RQIDC001_AV"])
        self.assertTrue(any("90 days" in source["text"] and "60 days" in source["text"]
                            for source in context["sources"] if source["document_id"] == "RQIDC001_AV"))
        for source in context["sources"]:
            document = self.index.documents[source["document_id"]]
            block = next(block for block in document["blocks"] if block["id"] == source["anchor"])
            self.assertEqual(source["text"], block["text"])
            self.assertEqual(source["sha256"], document["sha256"])

    def test_nonimpact_question_does_not_require_downstream_cards(self) -> None:
        context = self.index.context("Summarize what changed between AC and AD.")
        self.assertEqual(context["required_document_ids"], [])
        self.assertEqual(context["mode"], "change_summary")
        self.assertEqual(len(context["changes"]), 24)
        self.assertEqual(context["documents"], [])

    def test_document_qa_retrieves_sources_without_impact_cards(self) -> None:
        context = self.index.context("What does RQIDC001_AV say about DA maximum life?")
        self.assertEqual(context["mode"], "document_qa")
        self.assertEqual(context["required_document_ids"], [])
        self.assertEqual(context["documents"], [])
        self.assertTrue(context["sources"])
        self.assertTrue(any("90 days" in source["text"] and "60 days" in source["text"]
                            for source in context["sources"]))

    def test_exact_parent_version_is_not_mixed_with_other_revision(self) -> None:
        for document_id in ("ST1126-2_AC", "ST1126-2_AD"):
            context = self.index.context(f"What is the temporary change duration in {document_id}?")
            self.assertEqual(context["mode"], "document_qa")
            self.assertEqual([doc["id"] for doc in context["retrieved_documents"]], [document_id])
            self.assertTrue(context["sources"])
            self.assertEqual({source["document_id"] for source in context["sources"]}, {document_id})

    def test_explicit_mode_and_scope_override_auto_detection(self) -> None:
        context = self.index.context(
            "Explain the impact section.", mode="document_qa", document_id="RQIDC001_AV",
        )
        self.assertEqual(context["mode"], "document_qa")
        self.assertEqual(context["changes"], [])
        self.assertEqual(context["documents"], [])
        self.assertEqual([doc["id"] for doc in context["retrieved_documents"]], ["RQIDC001_AV"])

    def test_specific_parent_change_and_unique_coverage(self) -> None:
        context = self.index.context("Analyze CHG-11 impact on all seven documents.")
        self.assertEqual([change["id"] for change in context["changes"]], ["CHG-11"])
        self.assertEqual(len(context["change_evidence"]), 7)
        broad = self.index.context("Analyze impact on all downstream documents.")
        for coverage in broad["coverage"]:
            self.assertEqual(len(coverage["source_ids"]), len(set(coverage["source_ids"])))
            self.assertEqual(coverage["retrieved_paragraphs"], len(coverage["source_ids"]))
            texts = {source["id"]: source["text"] for source in broad["sources"]}
            self.assertLessEqual(sum(len(texts[key]) for key in coverage["source_ids"]), 6500)

    def test_missing_versions_and_conflicting_selection_are_explicit_errors(self) -> None:
        for question in ("Explain ST1126-2_AE duration", "Explain RQIDC001_AZ duration"):
            with self.subTest(question=question), self.assertRaises(ChatError):
                self.index.context(question)
        with self.assertRaisesRegex(ChatError, "different file"):
            self.index.context("Explain RQIDC001_AV duration", document_id="ST1126-2_AD")
        with self.assertRaises(ChatError):
            self.index.context("Analyze CHG-99 impact")

    def test_content_applicability_question_is_not_automatically_an_impact(self) -> None:
        context = self.index.context("What rules apply to temporary ECN duration in ST1126-2 AD?")
        self.assertEqual(context["mode"], "document_qa")

    def test_document_qa_rejects_an_uncited_summary(self) -> None:
        context = self.index.context("Explain temporary ECN duration in ST1126-2 AD")
        answer = answer_for(context)
        answer["citations"] = []
        with self.assertRaisesRegex(ChatError, "must cite"):
            validate_answer(answer, context)

    def test_impact_retrieval_is_mapped_per_parent_change_and_child(self) -> None:
        context = self.index.context("Analyze downstream impact on all seven documents.")
        expected = len(context["changes"]) * len(context["required_document_ids"])
        self.assertEqual(len(context["change_evidence"]), expected)
        self.assertTrue(all(entry["change_id"] for entry in context["change_evidence"]))
        self.assertTrue(any(entry["source_ids"] for entry in context["change_evidence"]))
        self.assertIn("lexical", context["retrieval_method"].lower())

    def test_greeting_does_not_send_document_text(self) -> None:
        context = self.index.context("Hello!")
        self.assertEqual(context["sources"], [])
        self.assertEqual(context["required_document_ids"], [])
        validate_answer(answer_for(context), context)

    def test_uncited_actions_are_not_accepted_as_document_recommendations(self) -> None:
        for question in ("Hello!", "Review RQIDC001"):
            with self.subTest(question=question):
                context = self.index.context(question)
                answer = answer_for(context)
                answer["recommended_actions"] = [{
                    "text": "Change a controlled requirement without evidence.", "citations": [],
                }]
                with self.assertRaises(ChatError):
                    validate_answer(answer, context)

    def test_followup_keeps_the_explicit_document_scope(self) -> None:
        context = self.index.context("What should change in this document?", "Review RQIDC001_AV")
        self.assertEqual(context["required_document_ids"], ["RQIDC001_AV"])
        context = self.index.context("Now assess all seven downstream documents.", "Review RQIDC001_AV")
        self.assertEqual(len(context["required_document_ids"]), 7)

    def test_unknown_citation_rejected(self) -> None:
        context = self.index.context("Review RQIDC001")
        answer = answer_for(context)
        answer["citations"] = ["FAKE:P9999"]
        with self.assertRaisesRegex(ChatError, "unavailable source"):
            validate_answer(answer, context)

    def test_omitted_document_rejected(self) -> None:
        context = self.index.context("Analyze all downstream impact.")
        answer = answer_for(context)
        answer["documents"].pop()
        with self.assertRaisesRegex(ChatError, "omitted"):
            validate_answer(answer, context)

    def test_impact_requires_parent_and_same_child(self) -> None:
        context = self.index.context("Review RQIDC001")
        answer = answer_for(context)
        doc = answer["documents"][0]
        evidence = next(
            item for item in context["change_evidence"]
            if item["document_id"] == doc["document_id"] and item["source_ids"]
        )
        change = next(item for item in context["changes"] if item["id"] == evidence["change_id"])
        parent = (change["old_sources"] + change["new_sources"])[0]
        child_source = evidence["source_ids"][0]
        answer["parent_changes"] = [{
            "change_id": change["id"], "summary": "Supported test change.",
            "citations": [parent],
        }]
        doc["assessment"] = "review_required"
        doc["potential_impacts"] = [{
            "change_id": change["id"],
            "title": "Test", "reason": "Test", "recommended_action": "Test",
            "citations": [child_source],
        }]
        with self.assertRaisesRegex(ChatError, "matching change-to-document"):
            validate_answer(answer, context)
        doc["potential_impacts"][0]["citations"].append(parent)
        validate_answer(answer, context)

    def test_incomplete_or_extra_schema_fields_rejected(self) -> None:
        context = self.index.context("Hello")
        answer = answer_for(context)
        answer["invented"] = True
        with self.assertRaisesRegex(ChatError, "unexpected fields"):
            validate_answer(answer, context)

    def test_change_citations_belong_to_that_change(self) -> None:
        context = self.index.context("Analyze downstream impact.")
        answer = answer_for(context)
        change = context["changes"][0]
        other_change_source = context["changes"][1]["new_sources"][0]
        answer["parent_changes"] = [{
            "change_id": change["id"], "summary": "Test",
            "citations": [other_change_source],
        }]
        with self.assertRaisesRegex(ChatError, "do not belong"):
            validate_answer(answer, context)


class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = build(DEMO.parent, DEMO)
        cls.index = EvidenceIndex(cls.data)
        cls.context = cls.index.context(
            "whats the differences about the 2 versions of parent document", mode="change_summary",
        )

    def test_all_changes_accounted_for_with_secondary_kinds_preserved(self) -> None:
        answer = answer_for(self.context)
        validate_answer(answer, self.context)
        self.assertEqual(len(self.context["changes"]), 24)
        self.assertEqual(Counter(change["kind"] for change in self.context["changes"]), {
                    "substantive": 14, "editorial": 7, "uncertain": 3,
        })
        self.assertEqual(len(answer["change_groups"]), 6)
        self.assertNotIn("documents", answer)
        self.assertNotIn("recommended_actions", answer)

    def test_replacements_require_both_versions_for_every_change(self) -> None:
        for side in ("old", "new"):
            answer = answer_for(self.context)
            group = next(group for group in answer["change_groups"] if "CHG-11" in group["change_ids"])
            change = next(change for change in self.context["changes"] if change["id"] == "CHG-11")
            group["citations"] = [source for source in group["citations"] if source not in change[f"{side}_sources"]]
            with self.subTest(side=side), self.assertRaisesRegex(ChatError, f"CHG-11 must cite its {side}"):
                validate_answer(answer, self.context)

    def test_missing_and_duplicate_changes_are_rejected(self) -> None:
        for kind in ("missing", "duplicate", "unknown"):
            answer = answer_for(self.context)
            if kind == "missing":
                answer["change_groups"].pop()
            elif kind == "duplicate":
                answer["change_groups"].append(deepcopy(answer["change_groups"][0]))
            else:
                answer["change_groups"][0]["change_ids"].append("CHG-999")
            with self.subTest(kind=kind), self.assertRaises(ChatError):
                validate_answer(answer, self.context)

    def test_unrelated_sources_and_reclassified_changes_are_rejected(self) -> None:
        answer = answer_for(self.context)
        answer["change_groups"][0]["citations"].append(answer["change_groups"][1]["citations"][0])
        with self.assertRaisesRegex(ChatError, "own changes"):
            validate_answer(answer, self.context)
        answer = answer_for(self.context)
        answer["change_groups"][-1]["kind"] = "editorial"
        with self.assertRaisesRegex(ChatError, "preserve"):
            validate_answer(answer, self.context)

    def test_independent_main_groups_allowed_but_secondary_kinds_stay_grouped(self) -> None:
        for kind in ("substantive", "editorial"):
            context = {**self.context, "changes": [
                change for change in self.context["changes"] if change["kind"] == kind
            ]}
            answer = answer_for(context)
            answer["change_groups"] = [{
                "kind": kind, "title": change["id"], "before": "Original wording.",
                "after": "Updated wording.", "change_ids": [change["id"]],
                "citations": change["old_sources"] + change["new_sources"],
            } for change in context["changes"]]
            if kind == "editorial":
                with self.assertRaises(ChatError):
                    validate_answer(answer, context)
            else:
                validate_answer(answer, context)

    def test_insertions_and_deletions_only_require_the_existing_side(self) -> None:
        for change_id in ("CHG-10", "CHG-24"):
            context = self.index.context("Compare one change", plan={
                "mode": "change_summary", "document_ids": [], "change_ids": [change_id],
                "query": "Compare " + change_id, "clarification": "",
            })
            validate_answer(answer_for(context), context)
            self.assertEqual(len(context["changes"]), 1)

    def test_no_change_comparison_has_no_invented_groups(self) -> None:
        data = deepcopy(self.data)
        data["changes"] = []
        context = EvidenceIndex(data).context("What changed between AC and AD?")
        validate_answer(answer_for(context), context)
        self.assertEqual(response_schema(context)["properties"]["change_groups"]["maxItems"], 0)

    def test_blank_or_overlong_overviews_are_rejected(self) -> None:
        for summary in (" ", "x" * 801):
            answer = answer_for(self.context)
            answer["summary"] = summary
            with self.subTest(summary_length=len(summary)), self.assertRaises(ChatError):
                validate_answer(answer, self.context)

    def test_independent_categories_and_oversized_sides_cannot_be_merged_into_one_wall(self) -> None:
        answer = answer_for(self.context)
        target = answer["change_groups"][0]
        extra = answer["change_groups"].pop(1)
        target["change_ids"].extend(extra["change_ids"])
        target["citations"].extend(extra["citations"])
        with self.assertRaisesRegex(ChatError, "separate comparison themes"):
            validate_answer(answer, self.context)
        answer = answer_for(self.context)
        answer["change_groups"][0]["after"] = "word " * 61
        validate_answer(answer, self.context)
        answer["change_groups"][0]["after"] = "word " * 210
        with self.assertRaisesRegex(ChatError, "text length is out of bounds"):
            validate_answer(answer, self.context)

    def test_comparison_transport_has_its_own_schema_prompt_and_compact_evidence(self) -> None:
        answer = answer_for(self.context, model_response=True)
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}],
        }).encode())
        with patch("llm.build_opener", return_value=opener):
            ModelClient(ModelConfig("test-only", provider="openai")).complete(self.context, [], "Compare the parents")
        payload = json.loads(opener.open.call_args.args[0].data)
        schema = payload["response_format"]["json_schema"]
        self.assertEqual(schema["name"], "revision_comparison")
        self.assertNotIn("documents", schema["schema"]["properties"])
        self.assertNotIn("citations", schema["schema"]["properties"]["change_groups"]["items"]["properties"])
        self.assertIn("without a fixed group count", payload["messages"][0]["content"])
        evidence = json.loads(payload["messages"][1]["content"].split("\n", 1)[1])
        self.assertTrue(all("old_text" not in change and "action" not in change for change in evidence["changes"]))
        self.assertEqual(len(evidence["changes"]), 14)
        self.assertEqual(evidence["secondary_counts"], {"administrative": 0, "editorial": 7, "uncertain": 3})
        self.assertIn("identify each one by its exact", payload["messages"][0]["content"])
        source_text = " ".join(source["text"] for source in evidence["sources"])
        self.assertIn("D2000034047 Temporary ECN Processing Work Instructions", source_text)
        self.assertIn("D2000034046 PRE-DRAFT ECN PROCESSING WORK INSTRUCTIONS", source_text)
        direct_sources = {source for change in self.context["changes"]
                          if change["kind"] == "substantive"
                          for source in change["old_sources"] + change["new_sources"]}
        self.assertEqual({source["id"] for source in evidence["sources"]}, direct_sources)
        # Approval / revision-history changes are substantive key changes and carry
        # their page sources, so the compact evidence is larger than it was when
        # those changes were demoted to administrative. Keep the guard meaningful:
        # it bounds runaway growth but allows the larger legitimate bundle.
        self.assertLess(len(json.dumps(evidence)), 32000)

    def test_server_binds_exact_sources_and_rejects_model_supplied_citations(self) -> None:
        raw = answer_for(self.context, model_response=True)
        bound = bind_comparison_sources(raw, self.context)
        validate_answer(bound, self.context)
        self.assertNotIn("citations", raw["change_groups"][0])
        self.assertEqual(bound, answer_for(self.context))
        raw["change_groups"][0]["citations"] = ["UNRELATED:P0001"]
        with self.assertRaisesRegex(ChatError, "unexpected fields"):
            bind_comparison_sources(raw, self.context)

    def test_unwanted_welcome_cards_are_removed(self) -> None:
        html = (DEMO / "web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("Review the 60-day exception", html)
        self.assertNotIn("Ask a document question", html)
        self.assertEqual(html.count('class="starter"'), 2)

    def test_comparison_correction_is_bounded_and_persists_all_changes(self) -> None:
        valid = answer_for(self.context, model_response=True)
        invalid = deepcopy(valid)
        next(group for group in invalid["change_groups"] if "CHG-11" in group["change_ids"])["change_ids"].remove("CHG-11")
        client = mock_model_client()
        client.config = ModelConfig("test-only")
        client.plan.side_effect = None
        client.plan.return_value = {
            "mode": "change_summary", "document_ids": [], "change_ids": [],
            "query": "Compare the supplied parent revisions.", "clarification": "",
        }
        client.complete.side_effect = [invalid, valid]
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            result = service.ask(session["id"], "What are the differences?")
            turn = result["turns"][-1]
            self.assertEqual(client.complete.call_count, 2)
            self.assertEqual(len(turn["validation_errors"]), 1)
            self.assertEqual(len(turn["revision_changes"]), 24)
            self.assertEqual(turn["comparison"]["old"]["id"], "ST1126-2_AC")
            self.assertIn("D2000034047", turn["comparison_notes"][0])
            self.assertEqual(service.store.load(session["id"]), result)
            self.assertIn("Group every supplied substantive change once", client.complete.call_args.args[2])

    def test_legacy_comparison_history_can_be_followed_by_new_questions(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("test-only")
        client.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            session["turns"].append({
                "question": "What changed before the UI update?", "mode": "change_summary",
                "status": "complete", "answer": answer_for({"sources": [], "required_document_ids": []}),
            })
            service.store.save(session)
            result = service.ask(session["id"], "How does that affect RQIDC001?")
            self.assertEqual(result["turns"][-1]["status"], "complete")
            self.assertEqual(client.plan.call_args.args[2][0]["change_groups"], [])
            self.assertEqual(client.complete.call_args.args[1][0]["content"], session["turns"][0]["question"])


class HybridRetrievalTests(unittest.TestCase):
    class FakeEmbeddingClient:
        def __init__(self) -> None:
            self.config = ModelConfig(
                "test-only", provider="openai", embedding_model="fake-embedding-model",
                embedding_dimensions=3,
            )
            self.calls = []

        def embed(self, texts: list[str]) -> list[list[float]]:
            self.calls.append(list(texts))
            vectors = []
            for text in texts:
                lowered = text.lower()
                if any(term in lowered for term in ("duration", "extension", "length", "period")):
                    vectors.append([1.0, 0.0, 0.0])
                elif any(term in lowered for term in ("gasket", "blue", "color")):
                    vectors.append([0.0, 1.0, 0.0])
                else:
                    vectors.append([0.0, 0.0, 1.0])
            return vectors

    @staticmethod
    def synthetic_data() -> dict:
        def document(document_id: str, role: str, texts: list[str]) -> dict:
            return {
                "id": document_id, "filename": document_id + ".docx", "role": role,
                "blocks": [
                    {"id": f"P{index:04d}", "text": text, "location": f"paragraph {index}"}
                    for index, text in enumerate(texts, 1)
                ],
            }

        old = document("PARENT_AC", "parent_old", ["Old duration rule."])
        new = document("PARENT_AD", "parent_new", ["New duration rule."])
        child = document(
            "CHILD_A", "child",
            ["A maximum extension length applies in exceptional cases.", "The blue gasket uses a narrow specification."],
        )
        change = {
            "id": "CHG-01", "title": "Duration rule updated", "category": "requirement",
            "action": "Check the extension period.", "operation": "replace",
            "old_text": "The old duration rule.", "new_text": "The updated duration rule.",
            "old_blocks": old["blocks"], "new_blocks": new["blocks"],
        }
        return {
            "case_id": "test-case", "parents": {"old": old, "new": new},
            "children": [child], "changes": [change],
            "pairs": [{
                "id": "CHG-01::CHILD_A", "change_id": "CHG-01",
                "document_id": "CHILD_A", "status": "candidate", "evidence": [],
            }],
        }

    def test_semantic_search_finds_paraphrase_and_reuses_local_cache(self) -> None:
        data = self.synthetic_data()
        with tempfile.TemporaryDirectory() as directory:
            first_client = self.FakeEmbeddingClient()
            index = HybridEvidenceIndex(data, first_client, Path(directory))
            query = "duration"
            vector = index.embed_queries([query])[0]
            ranked = index.rank(query, data["children"], vector, 2)
            self.assertEqual(ranked[0]["id"], "P0001")
            self.assertEqual(ranked[0]["matched_terms"], [])
            self.assertEqual(ranked[0]["retrieval_method"], "hybrid")
            cache = next(Path(directory).glob("*.bin")).read_bytes()
            self.assertNotIn(b"maximum extension length", cache)

            second_client = self.FakeEmbeddingClient()
            cached = HybridEvidenceIndex(data, second_client, Path(directory))
            self.assertEqual(second_client.calls, [])
            self.assertEqual(cached.vector_bytes, index.vector_bytes)

    def test_review_ledger_is_refreshed_per_change_child_pair(self) -> None:
        data = self.synthetic_data()
        with tempfile.TemporaryDirectory() as directory:
            index = HybridEvidenceIndex(data, self.FakeEmbeddingClient(), Path(directory))
            index.refresh_review_pairs()
        pair = data["pairs"][0]
        self.assertEqual(pair["retrieval_method"], "hybrid")
        self.assertEqual(pair["status"], "candidate")
        self.assertEqual(pair["evidence"][0]["id"], "P0001")

    def test_corrupt_vector_cache_is_not_silently_used(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data = self.synthetic_data()
            client = self.FakeEmbeddingClient()
            index = HybridEvidenceIndex(data, client, Path(directory))
            raw = bytearray(index.cache_path.read_bytes())
            raw[-1] ^= 1
            index.cache_path.write_bytes(raw)
            with self.assertRaisesRegex(ChatError, "checksum"):
                HybridEvidenceIndex(data, client, Path(directory))

    def test_changed_text_invalidates_same_case_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data = self.synthetic_data()
            HybridEvidenceIndex(data, self.FakeEmbeddingClient(), Path(directory))
            data["children"][0]["blocks"][0]["text"] = "A revised extension period."
            client = self.FakeEmbeddingClient()
            HybridEvidenceIndex(data, client, Path(directory))
            self.assertTrue(client.calls)

    def test_semantic_candidate_cannot_escape_selected_document(self) -> None:
        data = self.synthetic_data()
        with tempfile.TemporaryDirectory() as directory:
            index = HybridEvidenceIndex(data, self.FakeEmbeddingClient(), Path(directory))
            results = index.rank("duration", data["children"], [1.0, 0.0, 0.0], 8)
        self.assertTrue(results)
        self.assertEqual({row["document_id"] for row in results}, {"CHILD_A"})


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = build(DEMO.parent, DEMO)

    def test_invalid_routing_plans_fail_closed(self) -> None:
        base = {"mode": "document_qa", "document_ids": [], "change_ids": [],
                "query": "Explain the requirements.", "clarification": ""}
        for update in (
            {"mode": []}, {"document_ids": ["UNKNOWN"]}, {"document_ids": [{}]},
            {"change_ids": ["CHG-999"]}, {"query": " "}, {"clarification": None},
            {"mode": "clarification"}, {"mode": "conversation", "change_ids": ["CHG-01"]},
            {"mode": "impact_analysis", "document_ids": ["ST1126-2_AD"]},
            {"mode": "change_summary", "document_ids": ["RQIDC001_AV"]},
            {"document_ids": ["RQIDC001_AV", "RQIDC001_AV"]},
        ):
            with self.subTest(update=update):
                client = mock_model_client()
                client.config = ModelConfig("test-only")
                client.plan.side_effect = None
                client.plan.return_value = base | update
                with tempfile.TemporaryDirectory() as directory:
                    service = ChatService(self.data, Path(directory), client)
                    session = service.store.create()
                    with self.assertRaises(ChatError):
                        service.ask(session["id"], "Explain it")
                    self.assertEqual(service.store.load(session["id"])["turns"][-1]["status"], "error")
                    client.complete.assert_not_called()

    def test_clarification_then_qa_uses_successful_history_and_exact_scope(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("test-only")
        clarification = {
            "mode": "clarification", "document_ids": [], "change_ids": [],
            "query": "Explain ST1126-2 revision AE.",
            "clarification": "Only AC and AD are supplied. Which would you like to read?",
        }
        qa = {
            "mode": "document_qa", "document_ids": ["ST1126-2_AD"], "change_ids": [],
            "query": "Explain the requirements in ST1126-2_AD.", "clarification": "",
        }
        client.plan.side_effect = [clarification, qa]
        client.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            first = service.ask(session["id"], "Explain ST1126-2 revision AE")
            turn = first["turns"][-1]
            self.assertEqual(turn["answer"]["summary"], clarification["clarification"])
            self.assertEqual(turn["sources"], [])
            client.complete.assert_not_called()
            result = service.ask(session["id"], "AD please")
            history = client.plan.call_args.args[2]
            self.assertEqual(history[0]["plan"], clarification)
            self.assertEqual(history[0]["answer_summary"], clarification["clarification"])
            turn = result["turns"][-1]
            self.assertEqual(turn["mode"], "document_qa")
            self.assertEqual([doc["id"] for doc in turn["retrieved_documents"]], ["ST1126-2_AD"])
            self.assertEqual(service.store.load(session["id"]), result)

    def test_summary_saves_exact_diff_and_routes_followup_to_one_child(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("test-only")
        client.plan.side_effect = [
            {"mode": "change_summary", "document_ids": ["ST1126-2_AC", "ST1126-2_AD"], "change_ids": ["CHG-11"],
             "query": "Summarize CHG-11.", "clarification": ""},
            {"mode": "impact_analysis", "document_ids": ["RQIDC001_AV"], "change_ids": ["CHG-11"],
             "query": "How does CHG-11 affect RQIDC001_AV?", "clarification": ""},
        ]
        client.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            first = service.ask(session["id"], "What changed in CHG-11?")
            self.assertEqual(first["turns"][-1]["revision_changes"],
                             [change for change in self.data["changes"] if change["id"] == "CHG-11"])
            result = service.ask(session["id"], "How does that affect RQIDC001?")
            self.assertEqual(client.plan.call_args.args[2][-1]["plan"]["change_ids"], ["CHG-11"])
            self.assertEqual(client.plan.call_args.args[2][-1]["change_groups"][0]["change_ids"], ["CHG-11"])
            self.assertIn("CHG-11", client.complete.call_args.args[1][-1]["content"])
            turn = result["turns"][-1]
            self.assertEqual(turn["mode"], "impact_analysis")
            self.assertEqual({pair["change_id"] for pair in turn["change_evidence"]}, {"CHG-11"})
            self.assertEqual({pair["document_id"] for pair in turn["change_evidence"]}, {"RQIDC001_AV"})
            self.assertEqual(turn["revision_changes"], [])

    def test_router_transport_failure_is_saved_without_answer_call(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("test-only")
        client.plan.side_effect = ChatError("Routing endpoint unavailable.")
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            with self.assertRaisesRegex(ChatError, "Routing endpoint"):
                service.ask(session["id"], "What changed?")
            turn = service.store.load(session["id"])["turns"][-1]
            self.assertEqual(turn["status"], "error")
            self.assertIsNone(turn["answer"])
            client.complete.assert_not_called()

    def test_planned_qa_supports_multiple_versions_without_old_scope(self) -> None:
        plan = {"mode": "document_qa", "document_ids": ["ST1126-2_AC", "ST1126-2_AD"],
                "change_ids": [], "query": "Explain Cloud System exceptions.", "clarification": ""}
        context = EvidenceIndex(self.data).context(
            "What are the parent exceptions?", "Review RQIDC001", "impact_analysis", plan=plan,
        )
        self.assertEqual(context["mode"], "document_qa")
        self.assertEqual({doc["id"] for doc in context["retrieved_documents"]},
                         {"ST1126-2_AC", "ST1126-2_AD"})

    def test_conversations_persist_and_keep_model_secrets_out(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("sample-secret")
        client.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            result = service.ask(session["id"], "Review the impact on RQIDC001")
            self.assertEqual(result["turns"][0]["status"], "complete")
            self.assertEqual(service.store.load(session["id"]), result)
            text = service.store.path(session["id"]).read_text(encoding="utf-8")
            self.assertNotIn("sample-secret", text)
            service.ask(session["id"], "What should I review next?")
            self.assertEqual(len(client.complete.call_args.args[1]), 2)

    def test_model_failure_saved_without_fake_success(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("sample-secret")
        client.complete.side_effect = ChatError("Rate limit reached.")
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            with self.assertRaisesRegex(ChatError, "Rate limit"):
                service.ask(session["id"], "Review RQIDC001")
            turn = service.store.load(session["id"])["turns"][0]
            self.assertEqual(turn["status"], "error")
            self.assertIsNone(turn["answer"])
            client.complete.assert_called_once()

    def test_query_embedding_failure_is_saved_and_does_not_call_chat_model(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("test-only")
        ranker = Mock(spec=HybridEvidenceIndex)
        ranker.embed_queries.side_effect = ChatError("Embedding quota unavailable.")
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client, ranker=ranker)
            session = service.store.create()
            with self.assertRaisesRegex(ChatError, "Embedding quota"):
                service.ask(session["id"], "Explain temporary duration.", mode="document_qa")
            self.assertEqual(service.store.load(session["id"])["turns"][-1]["status"], "error")
            client.complete.assert_not_called()

    def test_invalid_evidence_gets_one_validated_correction(self) -> None:
        question = "Review RQIDC001"
        context = EvidenceIndex(self.data).context(question)
        invalid = answer_for(context)
        invalid["citations"] = ["FAKE:P9999"]
        client = mock_model_client()
        client.config = ModelConfig("sample-secret")
        client.complete.side_effect = [invalid, answer_for(context)]
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            result = service.ask(session["id"], question)
            turn = result["turns"][0]
            self.assertEqual(turn["status"], "complete")
            self.assertEqual(len(turn["validation_errors"]), 1)
            self.assertEqual(client.complete.call_count, 2)
            first, correction = client.complete.call_args_list
            self.assertEqual(first.args[0], correction.args[0])
            self.assertIn(question, correction.args[2])
            self.assertIn("unavailable source", correction.args[2])
            self.assertEqual(json.loads(correction.args[1][-1]["content"]), invalid)
            self.assertEqual(service.store.load(session["id"]), result)

    def test_invalid_correction_still_fails_without_a_substituted_answer(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("sample-secret")

        def invalid_answer(context, history, question):
            answer = answer_for(context)
            answer["citations"] = ["FAKE:P9999"]
            return answer

        client.complete.side_effect = invalid_answer
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            with self.assertRaisesRegex(ChatError, "unavailable source"):
                service.ask(session["id"], "Review RQIDC001")
            turn = service.store.load(session["id"])["turns"][0]
            self.assertEqual(client.complete.call_count, 2)
            self.assertEqual(turn["status"], "error")
            self.assertIsNone(turn["answer"])
            self.assertEqual(len(turn["validation_errors"]), 2)

    def test_transport_error_during_correction_is_not_retried(self) -> None:
        context = EvidenceIndex(self.data).context("Review RQIDC001")
        invalid = answer_for(context)
        invalid["citations"] = ["FAKE:P9999"]
        client = mock_model_client()
        client.config = ModelConfig("sample-secret")
        client.complete.side_effect = [invalid, ChatError("Rate limit reached.")]
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            with self.assertRaisesRegex(ChatError, "Rate limit"):
                service.ask(session["id"], "Review RQIDC001")
            turn = service.store.load(session["id"])["turns"][0]
            self.assertEqual(client.complete.call_count, 2)
            self.assertEqual(turn["status"], "error")
            self.assertIsNone(turn["answer"])
            self.assertEqual(len(turn["validation_errors"]), 1)

    def test_stale_case_hidden_and_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            old = SessionStore(Path(directory), "old-case")
            session = old.create()
            current = SessionStore(Path(directory), "new-case")
            self.assertEqual(current.list(), [])
            with self.assertRaisesRegex(ChatError, "different source snapshot"):
                current.load(session["id"])
            with self.assertRaisesRegex(ChatError, "Invalid"):
                current.load("..\\secrets")

    def test_corrupt_storage_is_not_silently_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SessionStore(Path(directory), "test")
            session = store.create()
            store.path(session["id"]).write_text("not JSON", encoding="utf-8")
            with self.assertRaisesRegex(ChatError, "could not be read"):
                store.list()

    def test_same_conversation_cannot_send_concurrently(self) -> None:
        client = mock_model_client()
        client.config = ModelConfig("sample-secret")
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService(self.data, Path(directory), client)
            session = service.store.create()
            service._active.add(session["id"])
            with self.assertRaisesRegex(ChatError, "in progress"):
                service.ask(session["id"], "Review RQIDC001")
            client.complete.assert_not_called()


class ProviderTests(unittest.TestCase):
    def test_company_embedding_request_normalizes_and_orders_vectors(self) -> None:
        vectors = [[3.0, 4.0] + [0.0] * 510, [0.0, 2.0] + [0.0] * 510]
        body = {"data": [
            {"index": 1, "embedding": vectors[1]},
            {"index": 0, "embedding": vectors[0]},
        ]}
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        config = ModelConfig(
            "test-only-genai-token", provider="openai", model="azure/gpt-4.1-mini",
            base_url="https://models.agents.seagate.com/v1",
            embedding_model="azure/text-embedding-3-small",
        )
        with patch("llm.build_opener", return_value=opener):
            embeddings = ModelClient(config).embed(["first synthetic input", "second synthetic input"])
        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://models.agents.seagate.com/v1/embeddings")
        self.assertEqual(payload["model"], "azure/text-embedding-3-small")
        self.assertEqual(payload["dimensions"], 512)
        self.assertEqual(payload["input"], ["first synthetic input", "second synthetic input"])
        self.assertAlmostEqual(embeddings[0][0], 0.6)
        self.assertAlmostEqual(embeddings[0][1], 0.8)
        self.assertAlmostEqual(embeddings[1][1], 1.0)

    def test_malformed_embedding_batches_fail_closed(self) -> None:
        for result in (
            {"data": [{"index": 0, "embedding": [1.0] * 511}]},
            {"data": [{"index": 0, "embedding": [float("nan")] * 512}]},
            {"data": [{"index": 1, "embedding": [1.0] * 512}]},
        ):
            with self.subTest(result="malformed"):
                opener = Mock()
                opener.open.return_value = io.BytesIO(json.dumps(result).encode())
                config = ModelConfig(
                    "test-only", provider="openai", base_url="https://example.test/v1",
                    embedding_model="test-embedding-model",
                )
                with patch("llm.build_opener", return_value=opener), self.assertRaises(ChatError):
                    ModelClient(config).embed(["synthetic input"])

    def test_document_schema_keeps_relevant_areas_with_their_own_sources(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        context = {
            "sources": [
                {"id": "PARENT:P0001", "document_id": "PARENT"},
                {"id": "CHILD_A:P0002", "document_id": "CHILD_A"},
                {"id": "CHILD_B:P0003", "document_id": "CHILD_B"},
            ],
            "documents": [{"id": "CHILD_A"}, {"id": "CHILD_B"}],
            "required_document_ids": ["CHILD_A", "CHILD_B"],
        }
        with patch("llm.build_opener", return_value=opener):
            ModelClient(ModelConfig("test-only", provider="openai")).complete(context, [], "test")
        payload = json.loads(opener.open.call_args.args[0].data)
        schema = payload["response_format"]["json_schema"]["schema"]
        documents = schema["properties"]["documents"]
        self.assertEqual(documents["minItems"], 2)
        self.assertEqual(documents["maxItems"], 2)
        for index, name in enumerate(("CHILD_A", "CHILD_B")):
            properties = documents["items"]["anyOf"][index]["properties"]
            self.assertEqual(properties["document_id"]["enum"], [name])
            definition = f"document_source_{index}"
            self.assertEqual(schema["$defs"][definition]["enum"], [context["sources"][index + 1]["id"]])
            own_ref = {"$ref": f"#/$defs/{definition}"}
            self.assertEqual(properties["citations"]["items"], own_ref)
            self.assertEqual(properties["relevant_areas"]["items"]["properties"]["citations"]["items"], own_ref)
            self.assertEqual(properties["potential_impacts"]["maxItems"], 0)

    def test_impact_schema_binds_change_and_child_citations(self) -> None:
        context = {
            "sources": [
                {"id": "PARENT:P0001", "document_id": "PARENT"},
                {"id": "CHILD:P0002", "document_id": "CHILD"},
                {"id": "OTHER:P0003", "document_id": "OTHER"},
            ],
            "changes": [{
                "id": "CHG-01", "old_sources": ["PARENT:P0001"], "new_sources": [],
            }],
            "change_evidence": [{
                "change_id": "CHG-01", "document_id": "CHILD",
                "source_ids": ["CHILD:P0002"],
            }],
            "documents": [{"id": "CHILD"}], "required_document_ids": ["CHILD"],
        }
        schema = response_schema(context)
        impact = schema["properties"]["documents"]["items"]["anyOf"][0]["properties"]["potential_impacts"]["items"]["anyOf"][0]
        properties = impact["properties"]
        self.assertEqual(properties["change_id"]["enum"], ["CHG-01"])
        source_ref = properties["citations"]["items"]["$ref"]
        self.assertEqual(
            schema["$defs"][source_ref.rsplit("/", 1)[-1]]["enum"],
            ["PARENT:P0001", "CHILD:P0002"],
        )
        self.assertEqual(properties["citations"]["minItems"], 2)

    def test_document_without_excerpts_can_only_report_insufficient_evidence(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        context = {
            "sources": [{"id": "PARENT:P0001", "document_id": "PARENT"}],
            "documents": [{"id": "CHILD"}], "required_document_ids": ["CHILD"],
        }
        with patch("llm.build_opener", return_value=opener):
            ModelClient(ModelConfig("test-only", provider="openai")).complete(context, [], "test")
        payload = json.loads(opener.open.call_args.args[0].data)
        properties = payload["response_format"]["json_schema"]["schema"]["properties"]["documents"]["items"]["anyOf"][0]["properties"]
        self.assertEqual(properties["assessment"]["enum"], ["insufficient_evidence"])
        for name in ("citations", "relevant_areas", "potential_impacts"):
            self.assertEqual(properties[name]["maxItems"], 0)

    def test_source_citations_are_constrained_without_mutating_other_requests(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        schemas = []
        source_ids = ["ST1126-2_AD:P0001", "RQIDC001_AY:P0002"]
        for sources in ([{"id": source_id} for source_id in source_ids], []):
            opener = Mock()
            opener.open.return_value = io.BytesIO(json.dumps(body).encode())
            with patch("llm.build_opener", return_value=opener):
                ModelClient(ModelConfig("test-only", provider="openai")).complete(
                    {"sources": sources, "required_document_ids": []}, [], "test",
                )
            payload = json.loads(opener.open.call_args.args[0].data)
            schemas.append(payload["response_format"]["json_schema"]["schema"])
        self.assertEqual(schemas[0]["$defs"]["source_id"]["enum"], source_ids)
        properties = schemas[0]["properties"]
        for rule in (
            properties,
            properties["parent_changes"]["items"]["properties"],
            properties["documents"]["items"]["properties"],
            properties["recommended_actions"]["items"]["properties"],
            properties["documents"]["items"]["properties"]["relevant_areas"]["items"]["properties"],
            properties["documents"]["items"]["properties"]["potential_impacts"]["items"]["properties"],
        ):
            self.assertEqual(rule["citations"]["items"], {"$ref": "#/$defs/source_id"})
        self.assertNotIn("$defs", schemas[1])
        self.assertEqual(schemas[1]["properties"]["recommended_actions"]["maxItems"], 0)

    def test_greeting_schema_excludes_grounded_sections_for_both_providers(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                opener = Mock()
                opener.open.return_value = io.BytesIO(json.dumps(body).encode())
                with patch("llm.build_opener", return_value=opener):
                    ModelClient(ModelConfig("test-only", provider=provider)).complete(
                        {"sources": [], "required_document_ids": []}, [], "hello",
                    )
                payload = json.loads(opener.open.call_args.args[0].data)
                self.assertIn(
                    "short, natural questions the USER could send next",
                    payload["messages"][0]["content"],
                )
                if provider == "openai":
                    schema = payload["response_format"]["json_schema"]["schema"]
                else:
                    schema = json.loads(payload["messages"][0]["content"].split("fields:\n", 1)[1])
                for name in ("citations", "parent_changes", "documents", "recommended_actions", "limitations"):
                    self.assertEqual(schema["properties"][name]["maxItems"], 0)

    def test_evidence_schema_requires_action_citations_after_a_greeting(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        requests = []
        for sources in ([], [{"id": "test:P0001"}]):
            opener = Mock()
            opener.open.return_value = io.BytesIO(json.dumps(body).encode())
            with patch("llm.build_opener", return_value=opener):
                ModelClient(ModelConfig("test-only", provider="openai")).complete(
                    {"sources": sources, "required_document_ids": []}, [], "test",
                )
            requests.append(json.loads(opener.open.call_args.args[0].data))
        schema = requests[-1]["response_format"]["json_schema"]["schema"]
        actions = schema["properties"]["recommended_actions"]
        self.assertNotIn("maxItems", actions)
        self.assertEqual(actions["items"]["properties"]["citations"]["minItems"], 1)

    def test_strict_schema_request_and_valid_response(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        with patch("llm.build_opener", return_value=opener):
            returned = ModelClient(ModelConfig(
                "test-only", provider="openai", model="gpt-4.1-mini",
                base_url="https://api.openai.com/v1",
            )).complete({}, [], "Hello")
        self.assertEqual(returned, answer)
        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        self.assertEqual(payload["model"], "gpt-4.1-mini")
        self.assertEqual(payload["max_completion_tokens"], 6500)
        self.assertNotIn("max_tokens", payload)

    def test_company_gateway_request_matches_documented_contract(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        with patch("llm.build_opener", return_value=opener):
            returned = ModelClient(ModelConfig(
                "test-only-genai-token", provider="openai", model="azure/gpt-4.1-mini",
                base_url="https://models.agents.seagate.com/v1",
            )).complete({}, [], "Hello")
        self.assertEqual(returned, answer)
        opener.open.assert_called_once()
        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://models.agents.seagate.com/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-only-genai-token")
        self.assertEqual(payload["model"], "azure/gpt-4.1-mini")
        self.assertEqual(payload["max_completion_tokens"], 6500)
        self.assertNotIn("max_tokens", payload)
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])

    def test_company_gateway_errors_do_not_retry_another_endpoint(self) -> None:
        for status in (401, 403, 429):
            with self.subTest(status=status):
                opener = Mock()
                opener.open.side_effect = HTTPError(
                    "https://models.agents.seagate.com/v1/chat/completions",
                    status, "test-only", {}, io.BytesIO(b"test-only-genai-token"),
                )
                with patch("llm.build_opener", return_value=opener), self.assertRaises(ChatError) as raised:
                    ModelClient(ModelConfig(
                        "test-only-genai-token", provider="openai", model="azure/gpt-4.1-mini",
                        base_url="https://models.agents.seagate.com/v1",
                    )).complete({}, [], "Hello")
                opener.open.assert_called_once()
                self.assertEqual(
                    opener.open.call_args.args[0].full_url,
                    "https://models.agents.seagate.com/v1/chat/completions",
                )
                self.assertNotIn("test-only-genai-token", str(raised.exception))

    def test_deepseek_uses_json_mode_and_a_prompt_schema(self) -> None:
        answer = answer_for({"sources": [], "required_document_ids": []})
        body = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(body).encode())
        with patch("llm.build_opener", return_value=opener):
            ModelClient(ModelConfig("test-only-deepseek")).complete({}, [], "Hello")
        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(payload["model"], "deepseek-chat")
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertIn('"additionalProperties": false', payload["messages"][0]["content"])
        self.assertEqual(payload["max_tokens"], 6500)
        self.assertNotIn("max_completion_tokens", payload)

    def test_provider_errors_never_echo_body_or_key(self) -> None:
        opener = Mock()
        opener.open.side_effect = HTTPError(
            "https://example.test", 401, "bad", {}, io.BytesIO(b"secret-value")
        )
        with patch("llm.build_opener", return_value=opener), self.assertRaises(ChatError) as raised:
            ModelClient(ModelConfig("secret-value")).complete({}, [], "Hello")
        self.assertIn("rejected", str(raised.exception))
        self.assertNotIn("secret-value", str(raised.exception))

    def test_network_and_incomplete_responses_are_explicit(self) -> None:
        opener = Mock()
        opener.open.side_effect = URLError(TimeoutError())
        with patch("llm.build_opener", return_value=opener), self.assertRaisesRegex(ChatError, "connect"):
            ModelClient(ModelConfig("fake")).complete({}, [], "Hello")
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps({
            "choices": [{"finish_reason": "length", "message": {"content": "{}"}}],
        }).encode())
        with patch("llm.build_opener", return_value=opener), self.assertRaisesRegex(ChatError, "incomplete"):
            ModelClient(ModelConfig("fake")).complete({}, [], "Hello")

    def test_interrupted_response_is_a_model_error_not_a_storage_error(self) -> None:
        opener = Mock()
        opener.open.side_effect = ConnectionResetError("test reset")
        with patch("llm.build_opener", return_value=opener), self.assertRaisesRegex(ChatError, "interrupted"):
            ModelClient(ModelConfig("fake")).complete({}, [], "Hello")

    def test_malformed_provider_envelopes_fail_explicitly(self) -> None:
        for body in [
            [], {"choices": []}, {"choices": [None]}, {"choices": ["text"]},
            {"choices": [{"finish_reason": "stop", "message": None}]},
            {"choices": [{"finish_reason": "stop", "message": {"content": None}}]},
        ]:
            with self.subTest(body=body):
                opener = Mock()
                opener.open.return_value = io.BytesIO(json.dumps(body).encode())
                with patch("llm.build_opener", return_value=opener), self.assertRaises(ChatError):
                    ModelClient(ModelConfig("fake")).complete({}, [], "Hello")


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.directory = tempfile.TemporaryDirectory()
        data = build(DEMO.parent, DEMO)
        cls.service = ChatService(data, Path(cls.directory.name), None, "Test configuration missing.")

        class TestHandler(LocalHandler):
            service = cls.service

            def log_message(self, format, *args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.directory.cleanup()

    def test_status_does_not_contain_secrets(self) -> None:
        with urlopen(self.url + "/api/status") as response:
            status = json.load(response)
        self.assertFalse(status["ready"])
        self.assertNotIn("api_key", status)

    def test_env_and_state_are_not_static_assets(self) -> None:
        for path in ["/.env", "/../.env", "/state/sessions", "/data.js"]:
            with self.assertRaises(HTTPError) as raised:
                urlopen(self.url + path)
            self.assertEqual(raised.exception.code, 404)

    def test_retired_browser_bridge_routes_are_unavailable(self) -> None:
        with self.assertRaises(HTTPError) as raised:
            urlopen(self.url + "/api/browser/script")
        self.assertEqual(raised.exception.code, 404)
        request = Request(self.url + "/api/browser/connect", data=b"{}",
                          headers={"Content-Type": "application/json"})
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)
        self.assertEqual(raised.exception.code, 404)
        self.assertNotIn("Access-Control-Allow-Origin", raised.exception.headers)

    def test_cross_origin_and_old_source_snapshot_are_rejected(self) -> None:
        body = json.dumps({"case_id": self.service.data["case_id"]}).encode()
        request = Request(self.url + "/api/sessions", data=body, headers={
            "Content-Type": "application/json", "Origin": "https://unrelated.example",
        })
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)
        self.assertEqual(raised.exception.code, 403)
        request = Request(self.url + "/api/sessions", data=b'{"case_id":"stale"}',
                          headers={"Content-Type": "application/json"})
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)
        self.assertEqual(raised.exception.code, 409)

    def test_session_creation_and_explicit_configuration_failure(self) -> None:
        body = json.dumps({"case_id": self.service.data["case_id"]}).encode()
        with urlopen(Request(self.url + "/api/sessions", data=body,
                            headers={"Content-Type": "application/json"})) as response:
            session = json.load(response)
        body = json.dumps({
            "case_id": self.service.data["case_id"], "session_id": session["id"], "question": "Hello",
        }).encode()
        with self.assertRaises(HTTPError) as raised:
            urlopen(Request(self.url + "/api/chat", data=body, headers={"Content-Type": "application/json"}))
        self.assertEqual(raised.exception.code, 503)


def serve_browser_fixture(port: int = 8766) -> None:
    """Explicit test-only server; never loaded by the production application."""
    data = build(DEMO.parent, DEMO)
    client = mock_model_client()
    client.config = ModelConfig("test-fixture-not-a-key", model="deepseek-chat (UI TEST ONLY)")
    original_route = client.plan.side_effect

    def route(question, catalog, history):
        if "differences" in question.lower():
            return {
                "mode": "change_summary", "document_ids": [], "change_ids": [],
                "query": question, "clarification": "",
            }
        if "maximum duration" in question.lower():
            return {
                "mode": "document_qa", "document_ids": ["RQIDC001_AV"], "change_ids": [],
                "query": question, "clarification": "",
            }
        return original_route(question, catalog, history)

    client.plan.side_effect = route

    def respond(context: dict, history: list[dict], question: str) -> dict:
        if question == "simulate model failure":
            raise ChatError("UI TEST ONLY: simulated model connection failure.")
        answer = answer_for(context, model_response=True)
        answer["title"] = "UI TEST ONLY — not a model response"
        answer["summary"] += " <img src=x onerror=alert(1)>"
        for doc in answer.get("documents", []):
            evidence = next((
                item for item in context["change_evidence"]
                if item["document_id"] == doc["document_id"] and item["source_ids"]
            ), None)
            if not evidence:
                continue
            change = next(item for item in context["changes"] if item["id"] == evidence["change_id"])
            parent = (change["old_sources"] + change["new_sources"])[0]
            if not any(item["change_id"] == change["id"] for item in answer["parent_changes"]):
                answer["parent_changes"].append({
                    "change_id": change["id"], "summary": "Synthetic change linkage.",
                    "citations": [parent],
                })
            doc["assessment"] = "review_required"
            doc["potential_impacts"] = [{
                "change_id": change["id"],
                "title": "Synthetic layout check",
                "reason": "This fixture checks presentation and citations, not business impact.",
                "recommended_action": "Replace this fixture with a verified live model response.",
                "citations": [parent, evidence["source_ids"][0]],
            }]
        answer["follow_up_questions"] = ["What should I review next in this document?"]
        return answer

    client.complete.side_effect = respond
    with tempfile.TemporaryDirectory(prefix="windchill-ui-test-") as directory:
        service = ChatService(data, Path(directory), client)

        class BrowserFixtureHandler(LocalHandler):
            pass

        BrowserFixtureHandler.service = service
        with ThreadingHTTPServer(("127.0.0.1", port), BrowserFixtureHandler) as server:
            print(f"UI TEST ONLY at http://127.0.0.1:{port} — no live model calls.", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("UI test fixture stopped.", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--browser-fixture"]:
        serve_browser_fixture()
    else:
        unittest.main()
