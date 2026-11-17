from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import create_service
from chat import ChatService, EvidenceIndex
from impact_work import ImpactPolicy, bind_checks, context, finish
from llm import ChatError, ModelConfig
from qa_structure import closure, select
from retrieval import LazyHybridEvidenceIndex
from storage import SQLiteStore
from structure import build_structure
from test_diagnostics import case_data
from test_impact_work import checked_answer
from test_chat import mock_model_client
from test_storage import embedding_client, stored_case, stored_document
from test_structure import package, paragraph
from test_wrs_chat import FakeBrowser, plan_for
from test_wrs import BASE, FixtureTransport
from documents import extract
from wrs_chat import CachedClient, WrsConversation
from wrs import prepare_documents, snapshot_identity
from library import DocumentLibrary


class DemoHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.client = embedding_client()
        self.store = SQLiteStore(self.root / "vectors.sqlite3")

    def tearDown(self):
        self.temporary.cleanup()

    def lazy(self, data, client=None):
        return LazyHybridEvidenceIndex(data, client or self.client, self.root / "embeddings",
                                       vector_store=self.store)

    def test_lazy_scope_has_no_startup_requests_and_maps_long_chunks_to_original(self):
        document = stored_document("D100", "Long procedure " * 800)
        other = stored_document("D200", "Do not index this unselected document.")
        data = stored_case([document, other], "lazy-test")
        ranker = self.lazy(data)
        self.client.embed.assert_not_called()
        vector = ranker.embed_queries(["procedure"])[0]
        result = ranker.rank("procedure", [document], vector, 8)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["id"], "P0001")
        self.assertEqual(result[0]["text"], document["blocks"][0]["text"])
        self.assertIn("@", result[0]["matched_chunk"])
        indexed = [text for call in self.client.embed.call_args_list[1:] for text in call.args[0]]
        self.assertTrue(all(len(text) <= 1600 for text in indexed))
        self.assertFalse(any("unselected" in text for text in indexed))
        self.assertGreater(len(indexed), 1)

    def test_vectors_reuse_across_runs_but_not_models_origins_or_text(self):
        document = stored_document("D100", "Procedure for daily maintenance.")
        data = stored_case([document], "a")
        vector = self.lazy(data).embed_queries(["query"])[0]
        self.lazy(data).rank("query", [document], vector, 3)
        self.client.embed.reset_mock()
        self.lazy(data).rank("query", [document], vector, 3)
        self.client.embed.assert_not_called()
        for mutation in ("model", "origin", "text"):
            client = embedding_client()
            changed = deepcopy(data)
            if mutation == "model":
                client.config = replace(client.config, embedding_model="another-approved-model")
            elif mutation == "origin":
                changed["children"][0]["provenance"] = {
                    "origin": "https://another.invalid", "number": "D100", "version": "A",
                    "object_id": "OR:wt.doc.WTDocument:100",
                }
            else:
                changed["children"][0]["blocks"][0]["text"] += " New condition."
            self.lazy(changed, client).rank("query", changed["children"], vector, 3)
            self.assertTrue(client.embed.called, mutation)

    def test_qa_uses_embedding_and_preserves_canonical_source_text(self):
        data = case_data()
        index = EvidenceIndex(data, self.lazy(data))
        bundle = select(index, data["children"][:1], "maintenance requirements")
        self.assertTrue(self.client.embed.called)
        self.assertIn("hybrid", bundle["retrieval_method"].lower())
        originals = {b["id"]: b["text"] for b in data["children"][0]["blocks"]}
        self.assertTrue(bundle["sources"])
        self.assertTrue(all(s["text"] == originals[s["anchor"]] for s in bundle["sources"]))

    def test_embedding_failure_is_explicit_not_a_lexical_answer(self):
        data = case_data()
        self.client.embed.side_effect = ChatError("Synthetic embedding unavailable.")
        with self.assertRaisesRegex(ChatError, "no lexical-only answer was silently substituted"):
            EvidenceIndex(data, self.lazy(data)).task_rank("maintenance", data["children"][:1], 3)

    def test_long_change_queries_are_windowed_not_sent_as_oversize_embedding_input(self):
        ranker = self.lazy(stored_case([], "long-query"))
        query = "Parent requirement with several conditions. " * 1000
        vectors = ranker.embed_queries([query, query])
        self.assertEqual(vectors[0], vectors[1])
        self.assertEqual(len(vectors[0]), 3)
        inputs = [text for call in self.client.embed.call_args_list for text in call.args[0]]
        self.assertGreater(len(inputs), 1)
        self.assertTrue(all(len(text) <= 1600 for text in inputs))
        self.client.embed.reset_mock()
        ranker.embed_queries([query])
        self.client.embed.assert_not_called()

    def test_new_snapshot_identity_includes_parser_representation_not_only_original_hash(self):
        data = case_data()
        identity = snapshot_identity(data)
        changed = deepcopy(data)
        changed.update(case_id="legacy-id", generated_at="another-time")
        self.assertEqual(snapshot_identity(changed), identity)
        changed["parents"]["old"]["extractor_version"] = "next-parser-policy"
        self.assertNotEqual(snapshot_identity(changed), identity)
        changed = deepcopy(data)
        changed["parents"]["old"]["blocks"][0]["location_metadata"] = {"section": "read-only-native-metadata"}
        self.assertNotEqual(snapshot_identity(changed), identity)
        self.assertEqual(snapshot_identity(data), identity)

    def test_shared_preparation_uses_disposable_temp_not_synced_state_folders(self):
        transient = self.root / "transient"
        transient.mkdir()
        state = self.root / "synced-state"
        library = DocumentLibrary(state / "library", BASE)
        transport = FixtureTransport()
        client = CachedClient(BASE, transport, state / "cache", transport.documents, library)
        with patch("wrs.tempfile.gettempdir", return_value=str(transient)):
            data = prepare_documents(client, state / "cases",
                                     [{"number": "D100", "version": "C.1"}], "P100", lambda message: None)
        self.assertTrue(data["children"][0]["blocks"])
        self.assertFalse((state / "cases").exists())
        self.assertEqual(list(transient.iterdir()), [])
        self.assertEqual(len(list((library.directory / "files").iterdir())), 1)

    def test_wrs_service_factory_does_not_eagerly_embed_or_refresh_pairs(self):
        config = ModelConfig("synthetic", provider="openai", base_url="https://example.test/v1",
                             embedding_model="test-embedding", embedding_dimensions=3)
        with patch("app.ModelConfig.load", return_value=config), patch("app.ModelClient", return_value=self.client):
            service = create_service(case_data(), state_dir=self.root, lazy_retrieval=True)
        self.assertIsInstance(service.index.ranker, LazyHybridEvidenceIndex)
        self.client.embed.assert_not_called()

    def test_nested_sections_do_not_expand_whole_ancestor_and_keep_qualification(self):
        path = self.root / "SYN_A.docx"
        body = paragraph("Procedure", "Heading1") + paragraph("Unless authorized, work must not start.")
        body += "".join(paragraph("Task " + str(i), "Heading2") + paragraph("Task body " + str(i))
                        for i in range(100))
        path.write_bytes(package(body))
        document = extract(path, "child")
        result = closure(document, "P0102", build_structure(document, original=path))
        self.assertLess(len(result["block_ids"]), 10)
        self.assertIn("P0001", result["block_ids"])
        self.assertIn("P0002", result["block_ids"])
        self.assertIn("P0102", result["block_ids"])

    def test_large_section_keeps_late_exception_but_is_provisional(self):
        path = self.root / "SYN_A.docx"
        path.write_bytes(package(paragraph("Procedure", "Heading1")
                                 + "".join(paragraph(f"Ordinary step {i}") for i in range(100))
                                 + paragraph("Except emergencies, obtain prior authorization.")))
        document = extract(path, "child")
        result = closure(document, "P0004", build_structure(document, original=path))
        self.assertIn("P0102", result["block_ids"])
        self.assertLess(len(result["block_ids"]), 16)
        self.assertEqual(result["structure_completeness"], "unknown_bounded_window")

    def test_long_document_qa_admits_complete_primary_window_without_optional_overflow_blocking_it(self):
        data = case_data()
        document = data["children"][0]
        document["blocks"] = [{"id": f"P{i:04d}", "text": ("Native PDF body page " + str(i) + ". ") * 20,
                              "style": "", "location": f"Page {i}"} for i in range(1, 201)]
        index = EvidenceIndex(data)
        ranked = [{**document["blocks"][i], "score": 100 - position}
                  for position, i in enumerate((50, 80, 110, 140, 170, 190, 20, 1))]
        with patch.object(index, "task_rank", return_value=ranked):
            bundle = select(index, [document], "precise requested requirement")
        self.assertFalse(bundle["qa_blocked"])
        row = bundle["coverage"][0]
        self.assertEqual(row["necessary_context_missing"], [])
        self.assertTrue(row["omitted_candidate_groups"])
        primary = closure(document, ranked[0]["id"], build_structure(document))
        self.assertTrue(set(primary["block_ids"]).issubset({s["anchor"] for s in bundle["sources"]}))
        self.assertEqual(row["status"], "provisional")

    def test_impact_resume_advances_exact_scope_without_rechecking_previous_pairs(self):
        data = case_data()
        index = EvidenceIndex(data)
        policy = ImpactPolicy(max_ready_pairs=1)
        first = context(index, data["changes"], data["children"], "maintenance", policy, model_identity="model")
        bind_checks(checked_answer(first), first)
        prior = finish(first)
        before = deepcopy(prior)
        second = context(index, data["changes"], data["children"], "maintenance", policy,
                         previous=prior, model_identity="model")
        rows = second["impact_work"]["pairs"]
        self.assertEqual(rows[0]["model_status"], "previous_response_validated")
        self.assertEqual(rows[1]["status"], "ready")
        self.assertEqual(second["impact_work"]["reused_pairs"], 1)
        bind_checks(checked_answer(second), second)
        self.assertEqual(finish(second)["model_checked_pairs"], 2)
        self.assertEqual(prior, before)
        for changes in ({"question": "different"}, {"model_identity": "another"},
                        {"policy": replace(policy, version="another-policy")}):
            arguments = {"question": "maintenance", "model_identity": "model", "policy": policy, **changes}
            result = context(index, data["changes"], data["children"], previous=prior, **arguments)
            self.assertEqual(result["impact_work"]["reused_pairs"], 0)
            self.assertEqual(result["impact_work"]["pairs"][0]["status"], "ready")

    def test_retained_invalid_joint_citation_cannot_be_reused(self):
        data = case_data()
        first = context(EvidenceIndex(data), data["changes"], data["children"], "maintenance",
                        ImpactPolicy(max_ready_pairs=1))
        bind_checks(checked_answer(first), first)
        prior = finish(first)
        prior["pairs"][0]["model_check"]["citations"][-1] = "OTHER:P9999"
        with self.assertRaisesRegex(ChatError, "Retained impact"):
            context(EvidenceIndex(data), data["changes"], data["children"], "maintenance",
                    ImpactPolicy(max_ready_pairs=1), previous=prior)

    def test_candidate_budget_omits_whole_groups_not_required_context(self):
        data = case_data()
        child = data["children"][0]
        child["blocks"] = [{"id": f"P{i:04d}", "text": f"Maintenance requirement {i}.", "style": "",
                            "location": "Body"} for i in range(1, 36)]
        index = EvidenceIndex(data)
        seeds = [child["blocks"][i] for i in (0, 15, 30)]
        with patch.object(index, "task_rank", return_value=seeds):
            bundle = context(index, data["changes"][:1], [child], "maintenance",
                             ImpactPolicy(max_sources_per_pair=24))
        pair = bundle["impact_work"]["pairs"][0]
        self.assertEqual(pair["status"], "ready")
        self.assertTrue(pair["omitted_candidate_groups"])
        self.assertEqual(pair["context_completeness"], "provisional")
        omitted = {g["seed_id"] for g in pair["omitted_candidate_groups"]}
        view = build_structure(child)
        expected = {child["id"] + ":" + key for seed in seeds if seed["id"] not in omitted
                    for key in closure(child, seed["id"], view)["block_ids"]}
        self.assertEqual(set(pair["source_ids"]), expected)
        bad = checked_answer(bundle)
        bad["documents"][0]["assessment"] = "no_direct_conflict_found"
        with self.assertRaisesRegex(ChatError, "cannot clear"):
            bind_checks(bad, bundle)

    def test_chat_service_persists_resume_and_leaves_prior_turn_unchanged(self):
        data = case_data()
        client = mock_model_client()
        client.config = ModelConfig("synthetic", model="synthetic")
        client.complete.side_effect = checked_answer
        service = ChatService(data, self.root / "sessions", client)
        service.impact_policy = ImpactPolicy(max_ready_pairs=1)
        session = service.store.create()
        plan = {"mode": "impact_analysis", "document_ids": [d["id"] for d in data["children"]],
                "change_ids": [], "query": "maintenance requirements", "clarification": ""}
        first = service.ask(session["id"], "maintenance requirements", plan=plan)
        original_turn = deepcopy(first["turns"][-1])
        second = service.ask(session["id"], "maintenance requirements", plan=plan)
        self.assertEqual(second["turns"][-1]["status"], "complete")
        self.assertEqual(second["turns"][-1]["impact_work"]["model_checked_pairs"], 2)
        self.assertEqual(second["turns"][0], original_turn)

    def test_real_wrs_orchestrator_forwards_exact_change_and_parent_pair(self):
        browser = FakeBrowser(BASE)
        client = mock_model_client()
        client.config = ModelConfig("synthetic", model="synthetic")
        client.plan.side_effect = lambda *args: plan_for("impact_analysis", [
            {"number": "ST1126-2", "version": "A.1"},
            {"number": "ST1126-2", "version": "B.1"},
            {"number": "D100", "version": "C.1"},
        ])
        client.complete.side_effect = checked_answer

        def factory(data):
            service = ChatService(data, self.root / "inner", client)
            service.impact_policy = ImpactPolicy()
            return service

        workspace = WrsConversation(BASE, self.root / "wrs", factory, lambda base: browser,
                                    bounded_analysis=True)
        try:
            session = workspace.store.create()
            result = workspace.ask(session["id"], "ST1126-2 A.1 to B.1 CHG-01 impact on D100 C.1")
            turn = result["turns"][-1]
            self.assertEqual(turn["status"], "complete", turn.get("error"))
            self.assertEqual(turn["plan"]["change_ids"], ["CHG-01"])
            self.assertEqual({p["change_id"] for p in turn["impact_work"]["pairs"]}, {"CHG-01"})
            self.assertEqual(turn["impact_work"]["requested_pairs"], 1)
        finally:
            workspace.close()

    def test_explicit_wrs_continuation_does_not_reroute_or_regenerate_validated_work(self):
        browser = FakeBrowser(BASE)
        client = mock_model_client()
        client.config = ModelConfig("synthetic", model="synthetic")
        client.plan.side_effect = lambda *args: plan_for(
            "impact_analysis", [{"number": "D100", "version": "C.1"}], root="ST1126-2")
        client.complete.side_effect = checked_answer

        def factory(data):
            service = ChatService(data, self.root / "continued-inner", client)
            service.impact_policy = ImpactPolicy()
            return service

        workspace = WrsConversation(BASE, self.root / "continued-wrs", factory, lambda base: browser,
                                    bounded_analysis=True)
        try:
            session = workspace.store.create()
            question = "ST1126-2 CHG-01 impact on D100 C.1"
            first = workspace.ask(session["id"], question)
            original = deepcopy(first["turns"][-1])
            self.assertEqual(original["status"], "complete")
            model_calls = client.complete.call_count
            client.plan.side_effect = AssertionError("Continuation must not ask the model to reroute.")
            second = workspace.ask(session["id"], question, continue_turn_id=original["id"])
            turn = second["turns"][-1]
            self.assertEqual(turn["status"], "complete", turn.get("error"))
            self.assertEqual(turn["impact_work"]["reused_pairs"], 1)
            self.assertEqual(turn["impact_work"]["newly_processed_pairs"], 0)
            self.assertEqual(client.complete.call_count, model_calls)
            self.assertEqual(second["turns"][0], original)
            third = workspace.ask(session["id"], "Different question", continue_turn_id=original["id"])
            self.assertEqual(third["turns"][-1]["status"], "error")
            self.assertEqual(client.complete.call_count, model_calls)
            other = workspace.store.create()
            rejected = workspace.ask(other["id"], question, continue_turn_id=original["id"])
            self.assertEqual(rejected["turns"][-1]["status"], "error")
        finally:
            workspace.close()


if __name__ == "__main__":
    unittest.main()
