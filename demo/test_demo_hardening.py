from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import create_service
from chat import EvidenceIndex
from documents import extract
from library import DocumentLibrary
from llm import ChatError, ModelConfig
from qa_structure import closure, select
from retrieval import LazyHybridEvidenceIndex
from storage import SQLiteStore
from structure import build_structure
from test_diagnostics import case_data
from test_storage import embedding_client, stored_case, stored_document
from test_structure import package, paragraph
from test_wrs import BASE, FixtureTransport
from wrs import prepare_documents, snapshot_identity
from wrs_chat import CachedClient


class DemoHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.client = embedding_client()
        self.store = SQLiteStore(self.root / "vectors.sqlite3")

    def tearDown(self):
        self.temporary.cleanup()

    def lazy(self, data, client=None):
        return LazyHybridEvidenceIndex(data, client or self.client, self.root / "embeddings", vector_store=self.store)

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
                    "origin": "https://another.invalid",
                    "number": "D100",
                    "version": "A",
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

    def test_embedding_failure_is_explicit(self):
        data = case_data()
        self.client.embed.side_effect = ChatError("Synthetic embedding unavailable.")
        with self.assertRaisesRegex(ChatError, "Hybrid retrieval failed"):
            EvidenceIndex(data, self.lazy(data)).task_rank("maintenance", data["children"][:1], 3)

    def test_long_change_queries_are_windowed(self):
        ranker = self.lazy(stored_case([], "long-query"))
        query = "Parent requirement with several conditions. " * 1000
        vectors = ranker.embed_queries([query, query])
        self.assertEqual(vectors[0], vectors[1])
        inputs = [text for call in self.client.embed.call_args_list for text in call.args[0]]
        self.assertTrue(all(len(text) <= 1600 for text in inputs))

    def test_snapshot_identity_includes_parser_representation(self):
        data = case_data()
        identity = snapshot_identity(data)
        changed = deepcopy(data)
        changed.update(case_id="legacy-id", generated_at="another-time")
        self.assertEqual(snapshot_identity(changed), identity)
        changed["parents"]["old"]["extractor_version"] = "next-parser-policy"
        self.assertNotEqual(snapshot_identity(changed), identity)

    def test_shared_preparation_uses_disposable_temp_not_synced_state_folders(self):
        transient = self.root / "transient"
        transient.mkdir()
        state = self.root / "synced-state"
        library = DocumentLibrary(state / "library", BASE)
        transport = FixtureTransport()
        client = CachedClient(BASE, transport, state / "cache", transport.documents, library)
        with patch("wrs.tempfile.gettempdir", return_value=str(transient)):
            data = prepare_documents(
                client, state / "cases", [{"number": "D100", "version": "C.1"}], "P100", lambda message: None,
            )
        self.assertTrue(data["children"][0]["blocks"])
        self.assertFalse((state / "cases").exists())
        self.assertEqual(list(transient.iterdir()), [])

    def test_wrs_service_factory_does_not_eagerly_embed_at_startup(self):
        config = ModelConfig(
            "synthetic",
            provider="openai",
            base_url="https://example.test/v1",
            embedding_model="test-embedding",
            embedding_dimensions=3,
        )
        with patch("app.ModelConfig.load", return_value=config), patch("app.ModelClient", return_value=self.client):
            service = create_service(case_data(), state_dir=self.root, lazy_retrieval=True)
        self.assertIsInstance(service.index.ranker, LazyHybridEvidenceIndex)
        self.client.embed.assert_not_called()

    def test_section_closure_includes_ancestor_heading(self):
        path = self.root / "SYN_A.docx"
        body = paragraph("Procedure", "Heading1") + paragraph("Unless authorized, work must not start.")
        body += "".join(paragraph("Task " + str(i), "Heading2") + paragraph("Task body " + str(i)) for i in range(20))
        path.write_bytes(package(body))
        document = extract(path, "child")
        expanded = closure(document, ["P0022"], view=build_structure(document, original=path), neighbor_radius=1)
        anchors = [item["anchor"] for item in expanded]
        self.assertIn("P0001", anchors)
        self.assertIn("P0022", anchors)


if __name__ == "__main__":
    unittest.main()
