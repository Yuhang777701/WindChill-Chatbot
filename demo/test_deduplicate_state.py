from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from chat import ChatService
from deduplicate_state import apply_report, backup_state, digest, dry_run, restore_backup, verify_backup
from library import DocumentLibrary
from llm import ChatError, ModelConfig
from state_config import migrate_state, state_directory
from test_chat import answer_for, mock_model_client
from test_wrs import BASE
from test_wrs_chat import FakeBrowser, plan_for
from wrs_chat import CASE_ID, WrsConversation


class DeduplicationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.directory = self.root / "state" / "wrs-chat"
        self.model = mock_model_client()
        self.model.config = ModelConfig("test-only", model="synthetic-test")
        self.model.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        self.browser = FakeBrowser(BASE)
        self.workspace = self.open_workspace()
        self.sessions = []
        with patch.object(self.model, "plan", return_value=plan_for("document_qa", [
            {"number": "D100", "version": "C.1"},
        ])):
            for _ in range(2):
                session = self.workspace.store.create()
                result = self.workspace.ask(session["id"], "Summarize D100 C.1.")
                self.assertEqual(result["turns"][-1]["status"], "complete", result["turns"][-1].get("error"))
                self.sessions.append(result)
        self.data = self.workspace.snapshot(self.sessions[0]["id"])
        snapshot = self.directory / "snapshots" / (self.data["case_id"] + ".json")
        snapshot.write_text(json.dumps(self.data), encoding="utf-8")
        record = self.workspace.library.select("D100", "C.1")
        _, original = self.workspace.library.file(record["id"])
        case = self.directory / "cases" / ("a" * 32)
        cache = self.directory / "cache" / ("b" * 32) / ("c" * 64)
        for folder in (case, cache):
            folder.mkdir(parents=True)
            (folder / record["filename"]).write_bytes(original.read_bytes())
        (case / "snapshot.json").write_text(json.dumps(self.data), encoding="utf-8")
        (cache / "source.json").write_text(json.dumps({
            "filename": record["filename"], "provenance": record["provenance"],
        }), encoding="utf-8")

    def open_workspace(self):
        return WrsConversation(
            BASE, self.directory, lambda data: ChatService(data, self.root / "analysis", self.model),
            lambda base: self.browser,
        )

    def tearDown(self):
        self.workspace.close()
        self.temporary.cleanup()

    def apply(self, report):
        return apply_report(report, backup_directory=self.root / "backup")

    def test_dry_run_identifies_hash_duplicates_and_affected_history_without_writing(self):
        before = {str(path): digest(path) for path in self.directory.rglob("*") if path.is_file()}
        report = dry_run(self.directory)
        after = {str(path): digest(path) for path in self.directory.rglob("*") if path.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(report["summary"]["original_files"], 3)
        self.assertEqual(report["summary"]["unique_content_hashes"], 1)
        self.assertEqual(report["summary"]["cleanup_candidate_files"], 2)
        self.assertEqual(report["summary"]["affected_conversations"], 2)
        self.assertEqual(report["summary"]["snapshot_reference_updates"], 2)
        group = report["groups"][0]
        self.assertTrue(group["retain_exists"])
        self.assertEqual(group["source_identities"][0]["provenance"]["origin"], BASE)
        self.assertEqual(group["source_identities"][0]["document"]["Version"], "C.1")

    def test_cleanup_updates_references_and_history_survives_restart(self):
        result = self.apply(dry_run(self.directory))
        self.assertEqual(result["removed_binary_copies"], 2)
        self.assertEqual(len(list(self.directory.rglob("*.docx"))), 1)
        for path in (self.directory / "snapshots").glob("*.json"):
            self.assertNotIn("blocks", json.loads(path.read_text(encoding="utf-8"))["children"][0])
        for session in self.sessions:
            self.assertEqual(self.workspace.snapshot(session["id"]), self.data)
            for source in session["turns"][-1]["sources"]:
                document = self.data["children"][0]
                self.assertIn(source["anchor"], {block["id"] for block in document["blocks"]})
                self.assertEqual(source["text"], next(
                    block["text"] for block in document["blocks"] if block["id"] == source["anchor"]
                ))
        self.workspace.close()
        self.workspace = self.open_workspace()
        self.assertEqual(self.workspace.snapshot(self.sessions[0]["id"]), self.data)
        self.assertEqual(dry_run(self.directory)["summary"]["cleanup_candidate_files"], 0)
        self.browser.authenticated = False
        with patch.object(self.model, "plan", return_value=plan_for("document_qa", [
            {"number": "D100", "version": "C.1"},
        ])):
            result = self.workspace.ask(self.sessions[0]["id"], "Explain the saved evidence again.")
        self.assertEqual(result["turns"][-1]["status"], "complete", result["turns"][-1].get("error"))
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 1)

    def test_changed_source_or_metadata_invalidates_reviewed_plan(self):
        report = dry_run(self.directory)
        conversation = Path(report["groups"][0]["affected_conversations"][0]["file"])
        conversation.write_text(conversation.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with self.assertRaisesRegex(ChatError, "State changed"):
            self.apply(report)
        self.assertEqual(len(list(self.directory.rglob("*.docx"))), 3)

    def test_unknown_copies_and_project_inputs_are_not_cleanup_candidates(self):
        original = next((self.directory / "library" / "files").glob("*.docx"))
        unknown = self.directory / "cases" / "unknown" / "unidentified.docx"
        unknown.parent.mkdir()
        unknown.write_bytes(original.read_bytes())
        protected = self.root / "input.docx"
        protected.write_bytes(original.read_bytes())
        report = dry_run(self.directory)
        self.assertIn(str(unknown), report["groups"][0]["protected_files"])
        self.apply(report)
        self.assertTrue(unknown.exists())
        self.assertTrue(protected.exists())

    def test_corrupt_shared_evidence_blocks_cleanup(self):
        report = dry_run(self.directory)
        Path(report["groups"][0]["retain"]).write_bytes(b"corrupted")
        with self.assertRaisesRegex(ChatError, "missing or corrupt"):
            dry_run(self.directory)
        self.assertEqual(len(list(self.directory.rglob("*.docx"))), 3)

    def test_same_bytes_preserve_distinct_number_version_catalog_entries(self):
        record = self.workspace.library.select("D100", "C.1")
        _, original = self.workspace.library.file(record["id"])
        source = {**record["provenance"], "number": "OTHER", "version": "A.1", "revision": "A",
                  "object_id": "OR:wt.doc.WTDocument:999"}
        document = {**record["document"], "Number": "OTHER", "Version": "A.1", "Revision": "A",
                    "ID": source["object_id"]}
        folder = self.root / "alias"
        folder.mkdir()
        path = folder / "OTHER_A.1.docx"
        path.write_bytes(original.read_bytes())
        self.workspace.library.add(path, source, document)
        report = dry_run(self.directory)
        self.assertEqual(len(report["groups"][0]["source_identities"]), 2)
        self.apply(report)
        self.assertEqual(len(self.workspace.library.list()), 2)
        self.assertEqual(len(list((self.directory / "library" / "files").glob("*.docx"))), 1)

    def test_migration_is_separate_and_does_not_copy_cache_case_originals(self):
        before = {str(path): digest(path) for path in self.directory.rglob("*") if path.is_file()}
        target = self.root / "outside-onedrive"
        result = migrate_state(self.root / "state", target)
        self.assertTrue(result["originals_untouched"])
        self.assertEqual(before, {str(path): digest(path) for path in self.directory.rglob("*") if path.is_file()})
        self.assertFalse((target / "wrs-chat" / "cache").exists())
        self.assertFalse((target / "wrs-chat" / "cases").exists())
        self.assertEqual(len(list(target.rglob("*.docx"))), 1)
        library = DocumentLibrary(target / "wrs-chat" / "library", BASE)
        snapshot = target / "wrs-chat" / "snapshots" / (self.data["case_id"] + ".json")
        self.assertEqual(library.restore_case(json.loads(snapshot.read_text(encoding="utf-8"))), self.data)
        with self.assertRaisesRegex(ChatError, "empty, separate"):
            migrate_state(self.root / "state", target)
        with self.assertRaises(ChatError):
            migrate_state(self.root / "state", self.directory / "nested")

    def test_configured_state_path_and_invalid_values(self):
        with patch.dict("os.environ", {"WC_STATE_DIR": str(self.root / "configured")}):
            self.assertEqual(state_directory(), (self.root / "configured").resolve())
        for value in ("", "  ", "relative\\state"):
            with patch.dict("os.environ", {"WC_STATE_DIR": value}), self.assertRaisesRegex(ChatError, "absolute"):
                state_directory()

    def test_default_state_is_outside_project_and_onedrive(self):
        with patch.dict("os.environ", clear=True), patch("state_config.STATE_ENV", self.root / "missing.env"):
            expected = Path(r"C:\wc-state") if os.name == "nt" else Path.home() / ".wc-state"
            self.assertEqual(state_directory(), expected)

    def test_apply_and_migration_cli_require_stopped_server_confirmation(self):
        report = self.root / "report.json"
        report.write_text(json.dumps(dry_run(self.directory)), encoding="utf-8")
        for script, arguments in (
            ("deduplicate_state.py", ["--report", str(report), "--apply"]),
            ("state_config.py", ["--migrate-from", str(self.root / "state"), "--to", str(self.root / "new")]),
        ):
            command = [sys.executable, str(Path(__file__).with_name(script)), *arguments]
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--server-stopped", result.stderr)
        self.assertFalse((self.root / "new").exists())
        self.assertEqual(len(list(self.directory.rglob("*.docx"))), 3)

    def test_retained_reference_corruption_is_explicit(self):
        self.apply(dry_run(self.directory))
        with closing(sqlite3.connect(self.directory / "library" / "library.sqlite3")) as db, db:
            db.execute("UPDATE retained_documents SET payload='corrupt'")
        with self.assertRaisesRegex(ChatError, "integrity"):
            self.workspace.snapshot(self.sessions[0]["id"])

    def test_backup_and_rollback_restore_database_metadata_and_original_copies(self):
        report = dry_run(self.directory)
        directory = self.root / "backup"
        backup_state(report, directory)
        manifest = verify_backup(directory)
        self.assertEqual(len(manifest["redundant_copies"]), 2)
        self.assertTrue(any(row["kind"] == "database" for row in manifest["files"]))
        self.assertEqual(len(list(directory.rglob("*.docx"))), 1)
        self.apply(report)
        restored = restore_backup(directory)
        self.assertTrue(restored["fingerprint_verified"])
        self.assertEqual(dry_run(self.directory)["fingerprint"], report["fingerprint"])
        self.assertEqual(len(list(self.directory.rglob("*.docx"))), 3)
        self.assertEqual(self.workspace.snapshot(self.sessions[0]["id"]), self.data)

    def test_missing_case_cache_or_snapshot_stops_before_cleanup(self):
        files = [
            next((self.directory / "cache").rglob("*.docx")),
            next((self.directory / "cases").rglob("*.docx")),
            next((self.directory / "snapshots").glob("*.json")),
        ]
        for path in files:
            body = path.read_bytes()
            path.unlink()
            try:
                with self.subTest(path=path), self.assertRaisesRegex(ChatError, "missing"):
                    dry_run(self.directory)
                self.assertFalse((self.root / "backup").exists())
            finally:
                path.write_bytes(body)

    def test_corrupt_backup_stops_before_any_cleanup(self):
        report = dry_run(self.directory)
        directory = self.root / "backup"
        backup_state(report, directory)
        manifest = verify_backup(directory)
        (directory / manifest["files"][0]["backup_path"]).write_bytes(b"corrupt")
        with self.assertRaisesRegex(ChatError, "Backup files"):
            self.apply(report)
        self.assertEqual(len(list(self.directory.rglob("*.docx"))), 3)

    def test_persisted_reference_failure_stops_before_deleting_any_original(self):
        report = dry_run(self.directory)
        with patch("deduplicate_state.snapshot_digest", side_effect=["before", "before", "after"]):
            with self.assertRaisesRegex(ChatError, "Persisted historical evidence"):
                self.apply(report)
        self.assertEqual(len(list(self.directory.rglob("*.docx"))), 3)

    def test_local_state_pin_is_persistent_and_environment_can_override_it(self):
        path = self.root / ".env.state"
        path.write_text("WC_STATE_DIR='" + str(self.root / "pinned") + "'\n", encoding="utf-8")
        with patch.dict("os.environ", clear=True), patch("state_config.STATE_ENV", path):
            self.assertEqual(state_directory(), (self.root / "pinned").resolve())
            with patch.dict("os.environ", {"WC_STATE_DIR": str(self.root / "override")}):
                self.assertEqual(state_directory(), (self.root / "override").resolve())

    def test_legacy_conversation_identity_is_scoped_to_its_original_environment(self):
        path = self.directory / "conversations" / (self.sessions[0]["id"] + ".json")
        session = json.loads(path.read_text(encoding="utf-8"))
        session["case_id"] = CASE_ID
        path.write_text(json.dumps(session), encoding="utf-8")
        result = self.apply(dry_run(self.directory))
        self.assertEqual(len(result["history_namespace_updates"]), 1)
        self.assertEqual(result["history_namespace_updates"][0]["origin"], BASE)
        self.assertEqual(self.workspace.snapshot(session["id"]), self.data)
        current = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual({key: value for key, value in current.items() if key != "case_id"},
                         {key: value for key, value in session.items() if key != "case_id"})


if __name__ == "__main__":
    unittest.main()
