from __future__ import annotations

from contextlib import closing
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import compare
from chat import EvidenceIndex
from diagnostics import CURRENT, attach, capture, environment, redact, stage
from evaluate_tasks import inventory, replay, save_report, task_case, task_report, validate_case
from llm import ChatError, ModelClient, ModelConfig
import test_library
from test_wrs_chat import plan_for


ORIGIN = "https://example.invalid/Windchill"
SECRET = "NEVER-LOG-THIS-KEY"
PRIVATE = "PRIVATE-BODY-TEXT"


def document(number: str, version: str, role: str, body: str = "old") -> dict:
    texts = ["Approval", "Document", "Revision", "Owner", "Site", "History",
             "PURPOSE", f"{PRIVATE} maintenance requirements {body}", "SCOPE", "Duration conditions exceptions apply."]
    digest = hashlib.sha256((number + version).encode()).hexdigest()
    return {
        "id": number + "_" + version, "filename": number + "_" + version + ".docx",
        "role": role, "sha256": digest, "warnings": [], "format": ".docx",
        "extractor_version": "docx-1",
        "provenance": {"origin": ORIGIN, "number": number, "version": version,
                       "object_id": "OR:wt.doc.WTDocument:1", "sha256": digest},
        "blocks": [{"id": f"P{i:04d}", "text": text, "location": "Body", "style": ""}
                   for i, text in enumerate(texts, 1)],
    }


def case_data() -> dict:
    old, new = document("P100", "A.1", "parent_old"), document("P100", "B.1", "parent_new", "new")
    return {
        "case_id": "a" * 20, "parents": {"old": old, "new": new},
        "children": [document(f"D{i}00", "A.1", "child") for i in range(1, 8)],
        "changes": compare(old, new, generic=True), "pairs": [], "missing_references": [],
        "scenario": {"version_source": "Synthetic", "relationship_source": "Synthetic"},
    }


def plan_for_task(data: dict, task: str) -> tuple[str, dict]:
    questions = {
        "summary": "Summarize each of these seven documents.",
        "qa": "Which maintenance requirements and duration conditions apply?",
        "comparison": "Compare the two revisions.",
        "impact": "Analyze impacts on the selected downstream documents.",
    }
    return questions[task], {
        "mode": {"summary": "document_qa", "qa": "document_qa", "comparison": "change_summary",
                 "impact": "impact_analysis"}[task],
        "document_ids": [doc["id"] for doc in data["children"]] if task != "comparison" else [],
        "change_ids": [], "query": questions[task], "clarification": "",
    }


def provider_response(usage: dict | None = None) -> bytes:
    result = {"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}
    if usage is not None:
        result["usage"] = usage
    return json.dumps(result).encode()


class DiagnosticsTests(unittest.TestCase):
    def test_all_four_tasks_preserve_complete_context_and_model_wire_parameters(self):
        data = case_data()
        client = ModelClient(ModelConfig(SECRET, provider="openai", base_url="https://example.invalid/v1", model="test-model"))
        for task in ("summary", "qa", "comparison", "impact"):
            question, plan = plan_for_task(data, task)
            with self.subTest(task=task), patch("llm.build_opener") as opener:
                opener.return_value.open.side_effect = [io.BytesIO(provider_response()), io.BytesIO(provider_response())]
                original = deepcopy(data)
                expected = EvidenceIndex(data).context(question, plan=plan)
                client.complete(expected, [], question)
                first = opener.return_value.open.call_args
                with capture("test", ORIGIN) as trace:
                    actual = EvidenceIndex(data).context(question, plan=plan)
                    client.complete(actual, [], question)
                    report = trace.report()
                second = opener.return_value.open.call_args
                self.assertEqual(expected, actual)
                self.assertEqual(data, original)
                self.assertEqual(first.args[0].data, second.args[0].data)
                self.assertEqual(first.args[0].headers, second.args[0].headers)
                self.assertEqual(first.kwargs, second.kwargs)
                self.assertEqual(opener.return_value.open.call_count, 2)
                self.assertEqual(report["task"], task)
                self.assertNotIn(SECRET, json.dumps(report))
                self.assertNotIn(PRIVATE, json.dumps(report))
                self.assertEqual(report["model_calls"][0]["usage"]["status"], "unknown")
                self.assertEqual(report["stages"]["generation"]["status"], "success")

    def test_summary_failure_remains_opening_only_with_exact_stage_counts(self):
        data = case_data()
        question, plan = plan_for_task(data, "summary")
        with capture("test", ORIGIN) as trace:
            context = EvidenceIndex(data).context(question, plan=plan)
            report = trace.report()
        self.assertEqual(len(context["sources"]), 24)
        self.assertFalse(any(PRIVATE in source["text"] for source in context["sources"]))
        self.assertEqual(report["selection"]["seed_blocks"], 21)
        self.assertEqual(report["selection"]["expanded_blocks"], 28)
        self.assertEqual(report["selection"]["omissions"]["expanded_item_limit"], 4)
        self.assertEqual(report["selection"]["used_characters"], sum(len(source["text"]) for source in context["sources"]))
        self.assertEqual(report["stages"]["retrieval"]["status"], "not_applicable")
        self.assertEqual(report["stages"]["generation"]["status"], "not_executed")
        self.assertEqual(report["ranking"], [])
        self.assertEqual(report["policy"]["configured_retrieval_mode"], "lexical_only")

    def test_budget_skips_are_measured_without_changing_selection(self):
        data = case_data()
        data["children"][0]["blocks"][0]["text"] = "X" * 24000
        question, plan = plan_for_task(data, "summary")
        expected = EvidenceIndex(data).context(question, plan=plan)
        with capture("test", ORIGIN) as trace:
            actual = EvidenceIndex(data).context(question, plan=plan)
            self.assertEqual(trace.selection["omissions"]["block_exceeds_remaining_characters"], 1)
        self.assertEqual(expected, actual)

    def test_ranking_and_comparison_non_applicable_are_not_conflated(self):
        data = case_data()
        question, plan = plan_for_task(data, "qa")
        with capture("test", ORIGIN) as trace:
            EvidenceIndex(data).context(question, plan=plan)
            self.assertTrue(trace.ranking)
            self.assertEqual(trace.ranking[0]["top_k"], 8)
            self.assertEqual(trace.report()["stages"]["retrieval"]["status"], "success")
        question, plan = plan_for_task(data, "comparison")
        with capture("test", ORIGIN) as trace:
            EvidenceIndex(data).context(question, plan=plan)
            self.assertEqual(trace.report()["stages"]["retrieval"]["status"], "not_applicable")

    def test_provider_usage_is_reported_but_unavailable_fields_stay_unknown(self):
        client = ModelClient(ModelConfig(SECRET, provider="openai"))
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(provider_response({"prompt_tokens": 12, "total_tokens": 15, "secret": SECRET}))
            client._completion([], {}, "test", 100, 30)
            usage = trace.models[0]["usage"]
            self.assertEqual(usage["prompt_tokens"], 12)
            self.assertIsNone(usage["completion_tokens"])
            self.assertEqual(usage["status"], "reported")
            self.assertNotIn(SECRET, json.dumps(trace.report()))

    def test_transport_failure_has_timing_and_type_not_exception_text(self):
        client = ModelClient(ModelConfig(SECRET, provider="openai"))
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = URLError(SECRET)
            with self.assertRaises(ChatError):
                client._completion([], {}, "test", 100, 30)
            report = trace.report("failed")
        self.assertEqual(report["stages"]["model_transport"]["status"], "failed")
        self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertIsNone(CURRENT.get())

    def test_existing_temperature_retry_preserves_requests_and_call_count(self):
        client = ModelClient(ModelConfig(SECRET, provider="openai"))
        wires = []
        for enabled in (False, True):
            with capture("retry") as trace, patch("llm.build_opener") as opener:
                token = CURRENT.set(trace if enabled else None)
                try:
                    opener.return_value.open.side_effect = [
                        HTTPError("https://example.invalid", 400, "Bad request", {}, io.BytesIO(
                            b'{"error":{"message":"Unsupported value: \'temperature\'. Only the default (1) value is supported."}}')),
                        io.BytesIO(provider_response()),
                    ]
                    client._completion([], {}, "test", 100, 30)
                    wires.append([call.args[0].data for call in opener.return_value.open.call_args_list])
                    self.assertEqual(opener.return_value.open.call_count, 2)
                    if enabled:
                        self.assertEqual(trace.report()["stages"]["model_transport"]["failed_attempts"], 1)
                finally:
                    CURRENT.reset(token)
        self.assertEqual(wires[0], wires[1])

    def test_embedding_request_is_unchanged_and_not_added_by_diagnostics(self):
        client = ModelClient(ModelConfig(SECRET, provider="openai", embedding_model="synthetic", embedding_dimensions=2))
        wires = []
        for enabled in (False, True):
            with capture("embedding") as trace, patch("llm.build_opener") as opener:
                token = CURRENT.set(trace if enabled else None)
                try:
                    opener.return_value.open.return_value = io.BytesIO(b'{"data":[{"index":0,"embedding":[1,0]}]}')
                    self.assertEqual(client.embed([PRIVATE]), [[1.0, 0.0]])
                    wires.append(opener.return_value.open.call_args.args[0].data)
                    self.assertEqual(opener.return_value.open.call_count, 1)
                    self.assertNotIn(PRIVATE, json.dumps(trace.report()))
                finally:
                    CURRENT.reset(token)
        self.assertEqual(wires[0], wires[1])

    def test_failed_stage_and_nested_capture_do_not_leak_between_runs(self):
        with capture("outer") as outer:
            with self.assertRaises(ValueError), stage("parsing"):
                raise ValueError(SECRET)
            with capture("inner") as inner:
                self.assertIs(CURRENT.get(), inner)
                self.assertNotEqual(inner.run_id, outer.run_id)
                self.assertNotEqual(inner.task_id, outer.task_id)
            self.assertIs(CURRENT.get(), outer)
            self.assertEqual(outer.report()["stages"]["parsing"]["status"], "failed")
        self.assertIsNone(CURRENT.get())

    def test_redaction_removes_source_and_budget_identity_keys(self):
        self.assertEqual(environment("https://user:secret@example.invalid:8443/Windchill?token=secret"),
                         "https://example.invalid:8443/Windchill")
        self.assertEqual(environment("https://[::1]:8443/Windchill"), "https://[::1]:8443/Windchill")
        with capture("test", ORIGIN) as trace:
            trace.add_documents([document("PRIVATE-DOC", "A.1", "child")])
            trace.selection.update(source_ids=["PRIVATE-DOC_A.1:P0001"],
                                   requested_document_ids=["PRIVATE-DOC_A.1"],
                                   used_characters_per_child={"PRIVATE-DOC_A.1": 20})
            result = redact(trace.report())
        text = json.dumps(result)
        self.assertNotIn("PRIVATE-DOC", text)
        self.assertNotIn("example.invalid", text)
        self.assertNotIn("OR:wt.doc", text)

    def test_two_wrs_conversations_keep_one_original_and_previous_snapshot(self):
        fixture = test_library.LibraryTests("test_two_conversations_download_once_and_store_only_one_original")
        fixture.setUp()
        try:
            plan = plan_for("document_qa", [{"number": "D100", "version": "C.1"}])
            with patch.object(fixture.model, "plan", return_value=plan):
                first = fixture.workspace.store.create()
                # The WRS worker has its own Context, so use a disabled default.
                with patch("diagnostics.ENABLED", ContextVar("test_disabled", default=False)):
                    first_turn = fixture.workspace.ask(first["id"], "Summarize D100 C.1.")["turns"][-1]
                snapshot = fixture.root / "snapshots" / (first_turn["snapshot_id"] + ".json")
                saved = snapshot.read_bytes()
                old_session = fixture.root / "conversations" / (first["id"] + ".json")
                saved_session = old_session.read_bytes()
                second = fixture.workspace.store.create()
                second_turn = fixture.workspace.ask(second["id"], "Summarize D100 C.1.")["turns"][-1]
            self.assertEqual(first_turn["sources"], second_turn["sources"])
            self.assertNotIn("diagnostics", first_turn)
            self.assertEqual(second_turn["diagnostics"]["task"], "summary")
            self.assertEqual(snapshot.read_bytes(), saved)
            self.assertEqual(old_session.read_bytes(), saved_session)
            self.assertEqual(sum(binary for _, binary in fixture.browser.transport.calls), 1)
            self.assertEqual(len(list(fixture.root.rglob("*.docx"))), 1)
            self.assertEqual(second_turn["diagnostics"]["stages"]["download"]["status"], "not_applicable")
        finally:
            fixture.tearDown()

    def test_unexpected_error_does_not_attach_diagnostics_to_historical_turn(self):
        fixture = test_library.LibraryTests()
        fixture.setUp()
        try:
            session = fixture.workspace.store.create()
            old = {"id": "1" * 32, "question": "Old question", "status": "error", "error": "Old error"}
            session["turns"].append(deepcopy(old))
            fixture.workspace.store.save(session)
            with patch.object(fixture.workspace, "service_factory", side_effect=ValueError("unexpected")):
                with self.assertRaises(ValueError):
                    fixture.workspace.ask(session["id"], "New question")
            self.assertEqual(fixture.workspace.store.load(session["id"])["turns"], [old])
        finally:
            fixture.tearDown()

    def test_metadata_explicitly_marks_retrieval_not_applicable(self):
        turn = {"mode": "metadata", "status": "complete"}
        with capture("test"):
            attach(turn)
        self.assertEqual(turn["diagnostics"]["stages"]["retrieval"]["status"], "not_applicable")

    def test_snapshot_identity_collision_stops_without_overwriting_history(self):
        fixture = test_library.LibraryTests()
        fixture.setUp()
        try:
            plan = plan_for("document_qa", [{"number": "D100", "version": "C.1"}])
            with patch.object(fixture.model, "plan", return_value=plan):
                session = fixture.workspace.store.create()
                session = fixture.workspace.ask(session["id"], "Summarize D100 C.1.")
            data = fixture.workspace.snapshot(session["id"])
            path = fixture.root / "snapshots" / (data["case_id"] + ".json")
            before = path.read_bytes()
            data["changes"] = [{"id": "UNEXPECTED-COLLISION"}]
            with self.assertRaisesRegex(ChatError, "identity collision"):
                fixture.workspace._save_snapshot(session, {}, data)
            self.assertEqual(path.read_bytes(), before)
        finally:
            fixture.tearDown()


class TaskEvaluationTests(unittest.TestCase):
    def test_four_case_contracts_never_auto_pass_business_quality(self):
        examples = json.loads((Path(__file__).parent / "task_evaluation" / "cases.example.json").read_text())
        self.assertEqual({case["task"] for case in examples["cases"]}, {"summary", "qa", "comparison", "impact"})
        for case in examples["cases"]:
            validate_case(case)
            report = task_report(case, {"task": case["task"]}, True)
            self.assertEqual(report["quality"]["status"], "unlabeled")
            first = next(iter(case["quality_labels"].values()))
            first.update(status="labeled", expected="Synthetic human judgment")
            report = task_report(case, {"task": case["task"]}, True)
            self.assertEqual(report["quality"]["status"], "not_evaluated")

    def test_invalid_or_missing_labels_are_rejected(self):
        case = task_case("test-case", "qa", {})
        del case["quality_labels"]["correctness"]
        with self.assertRaises(ChatError):
            validate_case(case)
        with self.assertRaises(ChatError):
            task_case("test-case", "unsupported", {})
        with self.assertRaises(ChatError):
            validate_case({"schema_version": 1, "task": []})

    def test_parity_mismatch_is_not_success_shaped_and_cli_exits_nonzero(self):
        from evaluate_tasks import main
        report = task_report(task_case("synthetic", "summary", {}), {"task": "summary"}, False)
        self.assertEqual(report["status"], "parity_mismatch")
        self.assertEqual(report["quality"]["status"], "unlabeled")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            argv = ["evaluate_tasks", "--directory", str(directory / "retained"),
                    "--session", "1" * 32, "--turn", "2" * 32, "--report", str(directory / "report.json")]
            with patch.object(sys, "argv", argv), patch("evaluate_tasks.replay", return_value=report), \
                    patch("evaluate_tasks.save_report") as save, patch("sys.stdout", new_callable=io.StringIO), \
                    patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
                save.assert_called_once()

    def test_offline_replay_preserves_all_files_and_rejects_source_corruption(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "retained"
            root.mkdir()
            for name in ("conversations", "snapshots", "library"):
                (root / name).mkdir()
            data = case_data()
            question, plan = plan_for_task(data, "summary")
            sources = EvidenceIndex(data).context(question, plan=plan)["sources"]
            session_id, turn_id = "1" * 32, "2" * 32
            turn = {"id": turn_id, "status": "complete", "snapshot_id": data["case_id"],
                    "question": question, "plan": plan, "sources": sources}
            database = root / "library" / "library.sqlite3"
            with closing(sqlite3.connect(database)) as db:
                db.execute("CREATE TABLE retained_documents (id TEXT, origin TEXT, payload TEXT)")
                def reference(doc):
                    payload = json.dumps({k: v for k, v in doc.items() if k != "role"}, sort_keys=True)
                    identity = hashlib.sha256(payload.encode()).hexdigest()
                    db.execute("INSERT INTO retained_documents VALUES (?, ?, ?)", (identity, ORIGIN, payload))
                    return {"document_ref": identity, "number": doc["provenance"]["number"],
                            "version": doc["provenance"]["version"], "sha256": doc["sha256"],
                            "role": doc["role"], "block_ids": [b["id"] for b in doc["blocks"]]}
                data["parents"] = {key: reference(doc) for key, doc in data["parents"].items()}
                data["children"] = [reference(doc) for doc in data["children"]]
                db.commit()
            snapshot = root / "snapshots" / (data["case_id"] + ".json")
            snapshot.write_text(json.dumps(data))
            (root / "conversations" / (session_id + ".json")).write_text(json.dumps({"turns": [turn]}))
            before = inventory(root)
            with patch("llm.build_opener", side_effect=AssertionError("No online calls allowed")):
                report = replay(root, session_id, turn_id)
            self.assertTrue(report["source_parity"]["ids_order_text_equal"])
            self.assertEqual(report["quality"]["status"], "unlabeled")
            self.assertEqual(inventory(root), before)
            with self.assertRaises(ChatError):
                save_report(report, root / "report.json", root)
            output = Path(temporary) / "report.json"
            save_report(report, output, root)
            with self.assertRaises(FileExistsError):
                save_report(report, output, root)
            wal = root / "library" / "library.sqlite3-wal"
            wal.write_bytes(b"live WAL")
            with self.assertRaisesRegex(ChatError, "checkpointed"):
                replay(root, session_id, turn_id)
            wal.unlink()
            data["children"][0]["sha256"] = "corrupt"
            snapshot.write_text(json.dumps(data))
            with self.assertRaisesRegex(ChatError, "identity mismatch"):
                replay(root, session_id, turn_id)


if __name__ == "__main__":
    unittest.main()
