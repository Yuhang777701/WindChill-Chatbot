from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from chat import ChatService, validate_answer, validate_plan
from diagnostics import capture
from llm import ChatError, ModelClient, ModelConfig
from structure import build_structure
from summaries import SummaryPolicy, checked_claims, plan_document, run_summary
from test_diagnostics import case_data, document
from test_chat import mock_model_client
from wrs_chat import validate_wrs_plan
import test_wrs_chat as wrs_tests


class WindowModel:
    def __init__(self, fail_document=""):
        self.calls = []
        self.fail_document = fail_document

    def summarize_window(self, unit, question, language, limit, timeout):
        self.calls.append((deepcopy(unit), limit, timeout))
        if unit["spans"][0]["source_id"].startswith(self.fail_document + ":"):
            raise ChatError("Synthetic failure; PRIVATE-ERROR-DETAIL")
        span = unit["spans"][-1]
        return {"claims": [{"field": "main", "text": span["text"][:120],
                            "source_id": span["source_id"], "quote": span["text"][:120]}], "gaps": []}


class FileSummaryModel(WindowModel):
    def __init__(self, document, supported=True):
        super().__init__()
        self.document = document
        self.supported = supported
        self.file_calls = []

    def supports_file_summary(self, filename):
        return self.supported and Path(filename).suffix.lower() in {".doc", ".docx", ".xls", ".xlsx", ".pdf"}

    def summary_file_request_bytes(self, path, question, language, limit):
        return 50000

    def summarize_document_file(self, path, question, language, limit, timeout):
        self.file_calls.append((path, question, language, limit, timeout))
        text = self.document["blocks"][7]["text"]
        return {"claims": [{"field": "main", "text": "Maintenance requirements.", "quote": text}],
                "gaps": []}


class SummaryTests(unittest.TestCase):
    def docs(self, count=1):
        return [document("SYN" + str(i), "A.1", "child") for i in range(count)]

    def assert_full_mapping(self, doc, plan):
        grouped = {b["id"]: [] for b in doc["blocks"]}
        for unit in plan["units"]:
            self.assertLessEqual(unit["characters"], plan["policy"]["window_characters"])
            for span in unit["spans"]:
                grouped[span["ref"]["block_id"]].append(span)
        for block in doc["blocks"]:
            spans = grouped[block["id"]]
            self.assertEqual("".join(s["text"] for s in spans), block["text"])
            end = 0
            for span in spans:
                self.assertEqual(span["ref"]["start"], end)
                end = span["ref"]["end"]
            self.assertEqual(end, len(block["text"]))

    def test_unknown_and_misclassified_roles_do_not_remove_text(self):
        doc = self.docs()[0]
        view = build_structure(doc)
        for block in view["blocks"]:
            block["role"]["value"] = "revision_history"
        plan = plan_document(doc, view=view)
        self.assert_full_mapping(doc, plan)
        self.assertEqual(plan["excluded_blocks"], 0)
        self.assertIn("exceptions", "".join(s["text"] for u in plan["units"] for s in u["spans"]))

    def test_giant_unicode_block_has_exact_nonoverlapping_original_spans(self):
        doc = self.docs()[0]
        doc["blocks"][0]["text"] = ("中文 body \U0001f600 revision " * 4000) + "LATE REQUIREMENT"
        self.assert_full_mapping(doc, plan_document(doc))

    def test_long_cover_and_history_do_not_prevent_late_body_planning(self):
        doc = self.docs()[0]
        doc["blocks"] = [{"id": f"P{i:04d}", "text": "Revision history line", "location": "Body", "style": ""}
                         for i in range(1, 1500)] + [
            {"id": "P1500", "text": "Late body must preserve exceptions.", "location": "Body", "style": ""},
        ]
        plan = plan_document(doc)
        self.assert_full_mapping(doc, plan)
        result = run_summary([doc], WindowModel(), "总结", language="Chinese")
        self.assertTrue(any("Late body" in c["text"] for c in result["report"]["documents"][0]["final_claims"]))

    def test_seven_and_twelve_batch_plans_equal_single_document_plans(self):
        for count in (7, 12):
            docs = self.docs(count)
            before = deepcopy(docs)
            batch = run_summary(docs, WindowModel(), "Summarize every document")
            for doc, outcome in zip(docs, batch["report"]["documents"]):
                single = run_summary([doc], WindowModel(), "Summarize every document")
                self.assertEqual(outcome, single["report"]["documents"][0] | {"elapsed_seconds": outcome["elapsed_seconds"]})
                self.assertEqual(outcome["status"], "complete")
                self.assertEqual(outcome["final_key_content_retention"], "unlabeled")
            self.assertEqual(docs, before)

    def test_call_budget_round_robin_reports_pending_with_original_mapping(self):
        docs = self.docs(7)
        policy = SummaryPolicy(max_calls=2)
        result = run_summary(docs, WindowModel(), "Summarize", policy=policy)["report"]
        self.assertEqual(result["calls"], 2)
        self.assertEqual([d["status"] for d in result["documents"]], ["complete"] * 2 + ["pending"] * 5)
        self.assertTrue(result["documents"][-1]["units"][0]["block_refs"])
        self.assertEqual(result["documents"][-1]["processed_characters"], 0)

    def test_input_and_output_budgets_do_not_make_calls(self):
        for policy in (SummaryPolicy(max_input_bytes=1), SummaryPolicy(max_request_bytes=1),
                       SummaryPolicy(max_output_tokens=1), SummaryPolicy(max_input_bytes_per_document=1)):
            model = WindowModel()
            report = run_summary(self.docs(), model, "Summarize", policy=policy)["report"]
            self.assertEqual(report["calls"], 0)
            self.assertEqual(report["documents"][0]["status"], "pending")
            self.assertEqual(model.calls, [])

    def test_per_document_call_cap_does_not_starve_other_document(self):
        docs = self.docs(2)
        for doc in docs:
            doc["blocks"][0]["text"] *= 2000
        policy = SummaryPolicy(max_calls_per_document=1)
        report = run_summary(docs, WindowModel(), "Summarize", policy=policy)["report"]
        self.assertEqual([d["calls"] for d in report["documents"]], [1, 1])
        self.assertTrue(all(d["status"] == "partial" for d in report["documents"]))

    def test_failed_document_is_explicit_and_others_continue(self):
        docs = self.docs(7)
        report = run_summary(docs, WindowModel(docs[2]["id"]), "Summarize")["report"]
        self.assertEqual(len(report["documents"]), 7)
        self.assertEqual(report["documents"][2]["status"], "failed")
        self.assertTrue(all(d["status"] == "complete" for d in report["documents"][:2] + report["documents"][3:]))
        self.assertNotIn("PRIVATE-ERROR-DETAIL", json.dumps(report))

    def test_retry_reuses_generated_units_and_retries_failed_only(self):
        docs = self.docs(7)
        first = run_summary(docs, WindowModel(docs[2]["id"]), "Summarize")["report"]
        frozen = deepcopy(first)
        model = WindowModel()
        second = run_summary(docs, model, "Summarize", previous=first)["report"]
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(first, frozen)
        self.assertTrue(all(d["status"] == "complete" for d in second["documents"]))

    def test_retry_after_acquisition_recovery_reuses_unchanged_document(self):
        docs = self.docs(2)
        first = run_summary(docs[:1], WindowModel(), "Summarize", failures=[
            {"number": "SYN1", "version": "A.1", "reason": "Synthetic missing original"},
        ])["report"]
        model = WindowModel()
        second = run_summary(docs, model, "Summarize", previous=first)["report"]
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(len(second["documents"]), 2)

    def test_policy_environment_and_question_changes_invalidate_reuse(self):
        docs = self.docs()
        first = run_summary(docs, WindowModel(), "Summarize")["report"]
        for changed, question, policy in (
            (docs, "Another question", SummaryPolicy()),
            (docs, "Summarize", SummaryPolicy(version="summary-v2")),
            ([{**docs[0], "provenance": {**docs[0]["provenance"], "origin": "https://other.invalid"}}],
             "Summarize", SummaryPolicy()),
        ):
            model = WindowModel()
            run_summary(changed, model, question, policy=policy, previous=first)
            self.assertEqual(len(model.calls), 1)

    def test_citations_and_quotes_must_belong_to_exact_window(self):
        unit = plan_document(self.docs()[0])["units"][0]
        reply = WindowModel().summarize_window(unit, "", "", 1, 1)
        for key, value in (("source_id", "OTHER_A:P0001"), ("quote", "fabricated quotation"), ("quote", "")):
            bad = deepcopy(reply)
            bad["claims"][0][key] = value
            with self.assertRaises(ChatError):
                checked_claims(bad, unit)

    def test_final_budget_distinguishes_generation_from_retention(self):
        result = run_summary(self.docs(), WindowModel(), "Summarize",
                             policy=SummaryPolicy(max_final_characters_per_document=1))
        doc = result["report"]["documents"][0]
        self.assertEqual(doc["processed_characters"], doc["planned_characters"])
        self.assertEqual(doc["locally_generated_characters"], doc["planned_characters"])
        self.assertEqual(doc["final_claims"], [])
        self.assertTrue(doc["omitted_claims"])
        self.assertEqual(doc["status"], "partial")

    def test_administrative_only_response_is_not_a_complete_body_summary(self):
        model = WindowModel()
        original = model.summarize_window
        def administration(*args):
            reply = original(*args)
            reply["claims"][0]["field"] = "administrative"
            return reply
        model.summarize_window = administration
        report = run_summary(self.docs(), model, "Summarize")["report"]
        self.assertEqual(report["documents"][0]["status"], "partial")
        self.assertIn("body_summary_not_established", report["documents"][0]["reasons"])

    def test_empty_model_claims_are_insufficient_not_complete(self):
        model = Mock(summarize_window=Mock(return_value={"claims": [], "gaps": ["No supported claim"]}))
        doc = run_summary(self.docs(), model, "Summarize")["report"]["documents"][0]
        self.assertEqual(doc["status"], "partial")
        self.assertEqual(doc["locally_generated_characters"], 0)

    def test_deadline_overrun_is_explicit_and_stops_admitting_calls(self):
        now = [0.0]
        model = WindowModel()
        original = model.summarize_window
        def late(*args):
            now[0] += 200
            return original(*args)
        model.summarize_window = late
        report = run_summary(self.docs(2), model, "Summarize", clock=lambda: now[0])["report"]
        self.assertEqual(report["calls"], 1)
        self.assertEqual([d["status"] for d in report["documents"]], ["partial", "pending"])

    def test_invalid_limits_and_more_than_twelve_targets_rejected(self):
        for values in ({"max_calls": 0}, {"window_characters": 1.5},
                       {"max_seconds": float("nan")}, {"version": ""}):
            with self.assertRaises(ChatError):
                SummaryPolicy(**values)
        with self.assertRaises(ChatError):
            run_summary(self.docs(13), WindowModel(), "Summarize")

    def test_local_and_wrs_explicit_summary_routes_validate(self):
        data = case_data()
        validate_plan({"mode": "document_summary", "document_ids": [data["children"][0]["id"]],
                       "change_ids": [], "query": "总结", "clarification": ""}, data)
        validate_wrs_plan({"mode": "document_summary", "selections": [{"number": "SYN1", "version": "A.1"}],
                           "query": "总结", "clarification": "", "freshness": "reuse",
                           "root": "", "direction": "downstream"})

    def test_single_word_file_uses_one_direct_call_and_maps_exact_source_quotes(self):
        doc = self.docs()[0]
        doc["filename"] = "SYN0_A.1.docx"
        model = FileSummaryModel(doc)
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / doc["filename"]
            source.write_bytes(b"synthetic Word bytes")
            result = run_summary([doc], model, "Summarize", file_resolver=lambda _document: source)
        report = result["report"]
        self.assertEqual(len(model.file_calls), 1)
        self.assertEqual(model.calls, [])
        self.assertEqual(report["documents"][0]["status"], "complete")
        self.assertEqual(report["documents"][0]["units"][0]["request_bytes"], 50000)
        self.assertEqual(report["model_policy"]["summary_transport"], "responses_input_file_v2")
        claim = report["documents"][0]["final_claims"][0]
        self.assertEqual(claim["source_id"], doc["id"] + ":" + doc["blocks"][7]["id"])

    def test_direct_file_summary_keeps_claims_when_quote_does_not_match_extracted_text(self):
        doc = self.docs()[0]
        doc["filename"] = "SYN0_A.1.docx"
        model = FileSummaryModel(doc)
        model.summarize_document_file = Mock(return_value={
            "claims": [{"field": "main", "text": "The document defines maintenance requirements.",
                        "quote": "Model wording not present in extracted text."}],
            "gaps": [],
        })
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / doc["filename"]
            source.write_bytes(b"synthetic Word bytes")
            result = run_summary([doc], model, "Summarize", file_resolver=lambda _document: source)
        outcome = result["report"]["documents"][0]
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(len(outcome["final_claims"]), 1)
        self.assertEqual(outcome["final_claims"][0]["citation_status"], "unmatched_quote")
        self.assertNotIn("source_id", outcome["final_claims"][0])
        self.assertEqual(result["context"]["sources"], [])
        validate_answer(result["answer"], result["context"])

    def test_unsupported_file_type_keeps_existing_text_window_path(self):
        doc = self.docs()[0]
        doc["filename"] = "SYN0_A.1.txt"
        model = FileSummaryModel(doc)
        result = run_summary([doc], model, "Summarize", file_resolver=lambda _document: self.fail("resolver must not run"))
        self.assertEqual(result["report"]["documents"][0]["status"], "complete")
        self.assertEqual(model.file_calls, [])
        self.assertEqual(len(model.calls), 1)

    def test_responses_file_payload_and_wire_size_for_every_supported_document_format(self):
        config = ModelConfig("synthetic-test-only", model="azure/gpt-6-luna", provider="openai",
                             base_url="https://models.agents.seagate.com/v1")
        client = ModelClient(config)
        reply = {"claims": [], "gaps": []}
        body = json.dumps({"status": "completed", "output_text": json.dumps(reply)}).encode()
        formats = {
            ".doc": "application/msword",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".xls": "application/vnd.ms-excel",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".pdf": "application/pdf",
        }
        with tempfile.TemporaryDirectory() as root:
            for extension, mime in formats.items():
                with self.subTest(extension=extension):
                    source = Path(root) / ("synthetic" + extension)
                    source.write_bytes(b"synthetic " + extension.encode())
                    self.assertTrue(client.supports_file_summary(source.name))
                    expected_size = client.summary_file_request_bytes(source, "Summarize", "English", 4000)
                    with patch("llm.build_opener") as opener:
                        opener.return_value.open.return_value = io.BytesIO(body)
                        self.assertEqual(client.summarize_document_file(source, "Summarize", "English", 4000, 1), reply)
                        request = opener.return_value.open.call_args.args[0]
                        payload = json.loads(request.data)
                        system_message, user_message = payload["input"]
                        attached = user_message["content"][1]
                        self.assertTrue(request.full_url.endswith("/responses"))
                        self.assertEqual(system_message["role"], "system")
                        self.assertEqual(user_message["role"], "user")
                        self.assertEqual(len(request.data), expected_size)
                        self.assertEqual(attached["filename"], source.name)
                        self.assertTrue(attached["file_data"].startswith("data:" + mime + ";base64,"))
                        self.assertEqual(payload["text"]["format"]["name"], "document_summary_file")

    def test_chat_dispatch_stores_dedicated_report_without_generic_answer_call(self):
        data = case_data()
        with tempfile.TemporaryDirectory() as root:
            client = mock_model_client()
            client.config = ModelConfig("synthetic-test-only")
            client.summarize_window.side_effect = WindowModel().summarize_window
            service = ChatService(data, Path(root), client)
            session = service.store.create()
            plan = {"mode": "document_summary", "document_ids": [d["id"] for d in data["children"]],
                    "change_ids": [], "query": "总结", "clarification": ""}
            with capture("summary_test", "https://example.invalid") as trace:
                result = service.ask(session["id"], "总结", plan=plan)
            turn = result["turns"][-1]
            self.assertEqual(turn["mode"], "document_summary")
            self.assertEqual(len(turn["summary_report"]["documents"]), 7)
            self.assertFalse(client.complete.called)
            self.assertEqual(trace.report()["policy"]["actual_retrieval_modes"], ["not_applicable"])
            self.assertEqual(trace.report()["task"], "summary")

    def test_summary_temperature_failure_has_no_hidden_transport_retry(self):
        unit = plan_document(self.docs()[0])["units"][0]
        error = HTTPError("https://example.invalid", 400, "bad temperature", {}, io.BytesIO(json.dumps({
            "error": {"message": "Unsupported value: 'temperature'. Only the default (1) value is supported."},
        }).encode()))
        with patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = error
            client = ModelClient(ModelConfig("synthetic-test-only", provider="openai", base_url="https://example.invalid/v1"))
            with self.assertRaises(ChatError):
                client.summarize_window(unit, "Summarize", "English", 100, 1)
            self.assertEqual(opener.return_value.open.call_count, 1)

    def test_exact_input_budget_matches_provider_wire_and_omits_optional_temperature(self):
        unit = plan_document(self.docs()[0])["units"][0]
        reply = WindowModel().summarize_window(unit, "", "", 1, 1)
        for provider in ("openai", "deepseek"):
            client = ModelClient(ModelConfig("synthetic-test-only", provider=provider, base_url="https://example.invalid/v1"))
            expected = client.summary_request_bytes(unit, "Summarize", "English", 100)
            body = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply)}}]}).encode()
            with self.subTest(provider=provider), patch("llm.build_opener") as opener:
                opener.return_value.open.return_value = io.BytesIO(body)
                self.assertEqual(client.summarize_window(unit, "Summarize", "English", 100, 1), reply)
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(len(request.data), expected)
                self.assertNotIn("temperature", json.loads(request.data))
                self.assertEqual(opener.return_value.open.call_count, 1)

    def test_changed_model_invalidates_successful_unit_reuse(self):
        docs = self.docs()
        model = WindowModel()
        model.config = ModelConfig("synthetic-test-only", model="model-one")
        first = run_summary(docs, model, "Summarize")["report"]
        second = WindowModel()
        second.config = ModelConfig("synthetic-test-only", model="model-two")
        run_summary(docs, second, "Summarize", previous=first)
        self.assertEqual(len(second.calls), 1)

    def test_wrs_summary_reuses_shared_original_across_conversations_and_preserves_history(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            browser = wrs_tests.FakeBrowser(wrs_tests.BASE)
            client = mock_model_client()
            client.config = ModelConfig("synthetic-test-only")
            client.summarize_window.side_effect = WindowModel().summarize_window
            workspace = wrs_tests.WrsConversation(
                wrs_tests.BASE, path, lambda data: ChatService(data, path / "inner", client), lambda base: browser,
            )
            plan = wrs_tests.plan_for("document_summary", [{"number": "D100", "version": ""}])
            try:
                results = []
                with patch.object(client, "plan", return_value=plan):
                    for _ in range(2):
                        session = workspace.store.create()
                        results.append(workspace.ask(session["id"], "Summarize D100"))
                for result in results:
                    self.assertEqual(result["turns"][-1]["mode"], "document_summary")
                    self.assertEqual(result["turns"][-1]["summary_report"]["documents"][0]["status"], "complete")
                binaries = [call for call in browser.transport.calls if call[1]]
                self.assertEqual(len(binaries), 1)
                originals = list((path / "library" / "files").iterdir())
                self.assertEqual(len(originals), 1)
                snapshots = {p.name: p.read_bytes() for p in (path / "snapshots").glob("*.json")}
                with patch.object(client, "plan", return_value=plan):
                    retried = workspace.ask(results[-1]["id"], "Summarize D100")
                self.assertEqual(retried["turns"][-1]["summary_report"]["calls"], 0)
                self.assertEqual(snapshots, {p.name: p.read_bytes() for p in (path / "snapshots").glob("*.json")})
                self.assertEqual(len([call for call in browser.transport.calls if call[1]]), 1)
            finally:
                workspace.close()

    def test_wrs_missing_target_is_reported_without_hiding_successful_target(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            browser = wrs_tests.FakeBrowser(wrs_tests.BASE)
            client = mock_model_client()
            client.config = ModelConfig("synthetic-test-only")
            client.summarize_window.side_effect = WindowModel().summarize_window
            workspace = wrs_tests.WrsConversation(
                wrs_tests.BASE, path, lambda data: ChatService(data, path / "inner", client), lambda base: browser,
            )
            try:
                session = workspace.store.create()
                plan = wrs_tests.plan_for("document_summary", [
                    {"number": "D100", "version": ""}, {"number": "MISSING", "version": "A.1"},
                ])
                with patch.object(client, "plan", return_value=plan):
                    result = workspace.ask(session["id"], "Summarize both")
                documents = result["turns"][-1]["summary_report"]["documents"]
                self.assertEqual([d["status"] for d in documents], ["complete", "failed"])
                self.assertEqual(documents[1]["version"], "A.1")
                self.assertEqual(documents[1]["stage"], "metadata_resolution")
            finally:
                workspace.close()


if __name__ == "__main__":
    unittest.main()
