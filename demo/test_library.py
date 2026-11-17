from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import LocalHandler
from chat import ChatService
from documents import extract
from library import DocumentLibrary
from llm import ChatError, ModelConfig
from test_chat import answer_for, mock_model_client
from test_wrs import BASE, FixtureTransport
from test_wrs_chat import FakeBrowser, plan_for
from wrs import WrsClient
from wrs_chat import CachedClient, WrsConversation


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.transport = FixtureTransport()
        self.client = WrsClient(BASE, self.transport)
        self.model = mock_model_client()
        self.model.config = ModelConfig("test-only", model="synthetic-test")
        self.model.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        self.browser = FakeBrowser(BASE)
        self.workspace = self.open_workspace()

    def open_workspace(self):
        return WrsConversation(
            BASE, self.root,
            lambda data: ChatService(data, self.root / "analysis", self.model),
            lambda base: self.browser,
        )

    def tearDown(self):
        self.workspace.close()
        self.temporary.cleanup()

    def seed(self, index=0):
        document = self.transport.documents[index]
        folder = self.root / f"seed-{index}"
        folder.mkdir(exist_ok=True)
        name, provenance = self.client.download(document, folder)
        return self.workspace.library.add(folder / name, provenance, document)

    def test_persistent_deduplicated_library_preserves_exact_original(self):
        record = self.seed()
        self.workspace.library.add(
            self.root / "seed-0" / record["filename"], record["provenance"], record["document"],
        )
        reopened = DocumentLibrary(self.root / "library", BASE)
        self.assertEqual(len(reopened.list()), 1)
        saved, path = reopened.file(record["id"])
        self.assertEqual(path.read_bytes(), self.transport.bodies["1"])
        self.assertEqual(saved["provenance"]["version"], "A.1")
        preview = reopened.preview(record["id"])
        self.assertIn("temporary changes", preview["blocks"][0]["text"])

    def test_bad_checksum_and_invalid_identity_never_return_download(self):
        record = self.seed()
        _, path = self.workspace.library.file(record["id"])
        path.write_bytes(b"corrupted")
        with self.assertRaisesRegex(ChatError, "checksum"):
            self.workspace.library.file(record["id"])
        with self.assertRaisesRegex(ChatError, "Invalid"):
            self.workspace.library.file("..\\secret")

    def test_existing_cache_is_imported_without_removing_original(self):
        record = self.seed()
        folder = self.root / "cache" / ("a" * 32) / ("b" * 64)
        folder.mkdir(parents=True)
        source = folder / record["filename"]
        source.write_bytes(self.transport.bodies["1"])
        (folder / "source.json").write_text(json.dumps({
            "filename": record["filename"], "provenance": record["provenance"],
        }), encoding="utf-8")
        library = DocumentLibrary(self.root / "imported", BASE)
        library.import_cache(self.root / "cache")
        self.assertEqual(len(library.list()), 1)
        self.assertTrue(source.exists())

    def test_delete_is_persistent_skips_old_cache_and_requires_real_download(self):
        record = self.seed()
        cache = self.root / "cache" / ("a" * 32)
        client = CachedClient(BASE, self.transport, cache)
        (self.root / "first-download").mkdir()
        (self.root / "second-download").mkdir()
        client.download(record["document"], self.root / "first-download")
        client.library = self.workspace.library
        manifest = next(cache.rglob("source.json"))
        stale = self.root / "cache" / ("b" * 32) / manifest.parent.name
        stale.mkdir(parents=True)
        (stale / "source.json").write_bytes(manifest.read_bytes())
        (stale / record["filename"]).write_bytes((manifest.parent / record["filename"]).read_bytes())
        self.seed(1)
        self.workspace.delete_library_file(record["id"])
        self.assertTrue(self.workspace.library.is_deleted(record["document"]["ID"]))
        self.assertEqual(len(self.workspace.library.list()), 1)
        self.assertFalse((self.root / "library" / "files" / (record["provenance"]["sha256"] + ".docx")).exists())
        reopened = DocumentLibrary(self.root / "library", BASE)
        reopened.import_cache(self.root / "cache")
        self.assertEqual(len(reopened.list()), 1)
        with self.assertRaises(ChatError):
            reopened.file(record["id"])
        self.transport.fail_file = "1"
        with self.assertRaises(ChatError):
            client.download(record["document"], self.root / "second-download")
        self.assertTrue(reopened.is_deleted(record["document"]["ID"]))
        self.transport.fail_file = ""
        self.transport.bodies["1"] = self.transport.bodies["2"]
        self.transport.calls.clear()
        client.download(record["document"], self.root / "second-download")
        self.assertTrue(any(binary for _, binary in self.transport.calls))
        self.assertFalse(reopened.is_deleted(record["document"]["ID"]))
        self.assertEqual(len(reopened.list()), 2)
        reopened.import_cache(self.root / "cache")
        self.assertEqual(len(reopened.list()), 2)
        self.assertNotEqual(reopened.select("P100", "A.1")["provenance"]["sha256"], record["provenance"]["sha256"])
        self.assertTrue(reopened.cache_invalidated(record["document"]["ID"]))

    def test_delete_preserves_chat_evidence_and_blocks_snapshot_reuse(self):
        session = self.workspace.store.create()
        plan = plan_for("document_qa", [{"number": "ST1126-2", "version": "A.1"}])
        with patch.object(self.model, "plan", return_value=plan):
            result = self.workspace.ask(session["id"], "Summarize ST1126-2 A.1.")
            first = result["turns"][-1]
            self.assertEqual(first["status"], "complete", first.get("error"))
            before = self.workspace.snapshot(session["id"], first["snapshot_id"])
            record = self.workspace.library.select("ST1126-2", "A.1")
            self.workspace.delete_library_file(record["id"])
            self.assertEqual(self.workspace.snapshot(session["id"], first["snapshot_id"]), before)
            self.browser.transport.calls.clear()
            result = self.workspace.ask(session["id"], "Summarize ST1126-2 A.1 again.")
        self.assertEqual(result["turns"][-1]["status"], "complete", result["turns"][-1].get("error"))
        self.assertTrue(any(binary for _, binary in self.browser.transport.calls))

    def test_delete_during_answer_is_rejected(self):
        record = self.seed()
        self.workspace.state["busy"] = True
        with self.assertRaisesRegex(ChatError, "current answer"):
            self.workspace.delete_library_file(record["id"])
        self.assertEqual(len(self.workspace.library.list()), 1)
        self.workspace.state["busy"] = False

    def test_delete_keeps_original_still_referenced_by_another_library_entry(self):
        record = self.seed()
        self.transport.bodies["3"] = self.transport.bodies["1"]
        other = self.seed(2)
        _, path = self.workspace.library.file(other["id"])
        self.workspace.delete_library_file(record["id"])
        self.assertTrue(path.exists())
        self.assertEqual(self.workspace.library.preview(other["id"])["filename"], other["filename"])

    def test_delete_storage_failure_keeps_catalog_entry(self):
        record = self.seed()
        with patch.object(Path, "unlink", side_effect=PermissionError("Synthetic locked file")):
            with self.assertRaises(PermissionError):
                self.workspace.delete_library_file(record["id"])
        self.assertEqual(self.workspace.library.get(record["id"])["filename"], record["filename"])
        self.assertFalse(self.workspace.library.is_deleted(record["document"]["ID"]))

    def test_new_conversation_and_restart_use_library_without_windchill(self):
        record = self.seed(2)
        self.workspace.close()
        self.workspace = self.open_workspace()
        self.browser.authenticated = False
        session = self.workspace.store.create()
        with patch.object(self.model, "plan", return_value=plan_for(
            "document_qa", [{"number": "D100", "version": "C.1"}],
        )):
            result = self.workspace.ask(session["id"], "Summarize saved D100 C.1.")
        turn = result["turns"][-1]
        self.assertEqual(turn["status"], "complete", turn.get("error"))
        self.assertTrue(turn["sources"])
        self.assertFalse(self.browser.transport.calls)
        before = self.workspace.snapshot(session["id"], turn["snapshot_id"])
        self.workspace.delete_session(session["id"])
        self.assertEqual(self.workspace.library.get(record["id"])["filename"], "D100_C.1.docx")
        self.assertEqual(before["children"][0]["provenance"]["version"], "C.1")

    def test_two_conversations_download_once_and_store_only_one_original(self):
        plan = plan_for("document_qa", [{"number": "D100", "version": "C.1"}])
        with patch.object(self.model, "plan", return_value=plan), patch("content.extract", wraps=extract) as extraction:
            for _ in range(2):
                session = self.workspace.store.create()
                result = self.workspace.ask(session["id"], "Summarize D100 C.1.")
                turn = result["turns"][-1]
                self.assertEqual(turn["status"], "complete", turn.get("error"))
                self.assertTrue(turn["sources"])
            self.assertEqual(extraction.call_count, 1)
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 1)
        originals = list(self.root.rglob("*.docx"))
        self.assertEqual(len(originals), 1, [str(path.relative_to(self.root)) for path in originals])
        self.assertEqual(originals[0].parent, self.root / "library" / "files")
        for path in (self.root / "snapshots").glob("*.json"):
            saved = json.loads(path.read_text(encoding="utf-8"))
            document = saved["children"][0]
            self.assertNotIn("blocks", document)
            self.assertTrue(document["block_ids"])
            self.assertEqual(document["number"], "D100")
            self.assertEqual(document["version"], "C.1")

    def test_same_object_and_bytes_do_not_collapse_distinct_version_labels(self):
        record = self.seed(2)
        _, original = self.workspace.library.file(record["id"])
        source = {**record["provenance"], "version": "C.2"}
        document = {**record["document"], "Version": "C.2"}
        path = self.root / "D100_C.2.docx"
        path.write_bytes(original.read_bytes())
        other = self.workspace.library.add(path, source, document)
        self.assertNotEqual(other["id"], record["id"])
        self.assertEqual(self.workspace.library.select("D100", "C.2")["id"], other["id"])
        self.assertEqual(len(self.workspace.library.list()), 2)
        self.assertEqual(len(list((self.root / "library" / "files").glob("*.docx"))), 1)

    def test_explicit_saved_versions_compare_in_requested_order_offline(self):
        self.seed(0)
        self.seed(1)
        self.browser.authenticated = False
        session = self.workspace.store.create()
        with patch.object(self.model, "plan", return_value=plan_for("change_summary", [
            {"number": "P100", "version": "B.1"}, {"number": "P100", "version": "A.1"},
        ])):
            result = self.workspace.ask(session["id"], "Compare saved P100 B.1 to A.1.")
        turn = result["turns"][-1]
        self.assertEqual(turn["status"], "complete", turn.get("error"))
        snapshot = self.workspace.snapshot(session["id"], turn["snapshot_id"])
        self.assertEqual(snapshot["parents"]["old"]["provenance"]["version"], "B.1")
        self.assertEqual(snapshot["parents"]["new"]["provenance"]["version"], "A.1")
        self.assertFalse(self.browser.transport.calls)

    def test_explicit_refresh_requires_live_access_and_keeps_saved_version(self):
        record = self.seed(2)
        self.browser.authenticated = False
        session = self.workspace.store.create()
        with patch.object(self.model, "plan", return_value=plan_for(
            "document_qa", [{"number": "D100", "version": "C.1"}], freshness="refresh",
        )):
            result = self.workspace.ask(session["id"], "Refresh D100 C.1 from Windchill.")
        self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertEqual(self.workspace.library.get(record["id"])["provenance"]["version"], "C.1")

    def test_live_downloads_enter_library_and_old_citations_remain_pinned(self):
        session = self.workspace.store.create()
        with patch.object(self.model, "plan", return_value=plan_for("change_summary")):
            result = self.workspace.ask(session["id"], "Compare the parent revisions.")
        first = result["turns"][-1]
        self.assertEqual(first["status"], "complete", first.get("error"))
        self.assertEqual(len(self.workspace.library.list()), 2)
        before = self.workspace.snapshot(session["id"], first["snapshot_id"])
        self.browser.authenticated = False
        other = self.workspace.store.create()
        with patch.object(self.model, "plan", return_value=plan_for("document_qa", [
            {"number": "ST1126-2", "version": "A.1"},
        ])):
            result = self.workspace.ask(other["id"], "Summarize saved ST1126-2 A.1.")
        self.assertEqual(result["turns"][-1]["status"], "complete", result["turns"][-1].get("error"))
        self.assertEqual(self.workspace.snapshot(session["id"], first["snapshot_id"]), before)

    def test_download_and_preview_http_endpoints_return_saved_file(self):
        record = self.seed()
        workspace = self.workspace

        class Handler(LocalHandler):
            conversation = workspace
            service = None

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
            for action in ("download", "preview"):
                connection.request("GET", f"/api/library/{record['id']}/{action}")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                body = response.read()
                if action == "download":
                    self.assertEqual(body, self.transport.bodies["1"])
                    self.assertIn('filename="P100_A.1.docx"', response.getheader("Content-Disposition"))
                else:
                    self.assertEqual(json.loads(body)["filename"], record["filename"])
            connection.request("DELETE", f"/api/library/{record['id']}",
                               headers={"Origin": "https://untrusted.example"})
            response = connection.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            connection.request("DELETE", f"/api/library/{record['id']}")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(json.loads(response.read())["deleted"])
            connection.request("GET", f"/api/library/{record['id']}/download")
            response = connection.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
            connection.request("DELETE", f"/api/library/{record['id']}")
            response = connection.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
