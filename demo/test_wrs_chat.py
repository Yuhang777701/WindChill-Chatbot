from __future__ import annotations

import json
import io
import http.client
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import LocalHandler
from chat import ChatService, SessionStore
from llm import ChatError, ModelConfig, ModelClient
from test_chat import answer_for, mock_model_client
from test_wrs import BASE, FixtureTransport
from wrs import WrsClient, latest_major_pair
from wrs_chat import NUMBER, WrsConversation, validate_wrs_plan

DEMO = Path(__file__).resolve().parent


def plan_for(mode, selections=(), query="temporary changes require review", freshness="reuse", root="", direction="downstream"):
    return {"mode": mode, "selections": list(selections), "query": query,
            "freshness": freshness, "clarification": "", "root": root, "direction": direction}


def fixture_plan(question, catalog, history):
    if "你好" in question or "hello" in question.lower():
        return plan_for("conversation", query="Greet the user.")
    if "最近" in question or "更新" in question or "有更新" in question:
        return plan_for("version_check")
    if "比较" in question or "区别" in question or "变化" in question or "改变" in question:
        return plan_for("change_summary")
    if "下游" in question or "影响" in question:
        return plan_for("impact_analysis")
    return plan_for("document_qa", [{"number": NUMBER, "version": ""}])


def source(revision: str, iteration: int, identity: int) -> dict:
    return {
        "Number": NUMBER, "Revision": revision, "Version": f"{revision}.{iteration}",
        "ID": f"OR:wt.doc.WTDocument:{identity}", "MasterID": "master-1",
        "State": {"Display": "Released (Inactive)"},
    }


class SelectionTests(unittest.TestCase):
    def test_application_chrome_is_english(self):
        for filename in ("index.html", "app.js", "style.css"):
            with self.subTest(filename=filename):
                text = (DEMO / "web" / filename).read_text(encoding="utf-8")
                self.assertNotRegex(text, r"[\u3400-\u9fff]")

    def test_wrs_model_router_uses_constrained_schema_and_context(self):
        expected = plan_for("tree_count")
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(expected)}}],
        }).encode())
        client = ModelClient(ModelConfig("test-only", provider="openai", base_url="https://example.test/v1"))
        with patch("llm.build_opener", return_value=opener):
            result = client.plan("它下游有几个", {"wrs_scope": NUMBER, "active_selections": []},
                                 [{"question": "ST1126-2"}])
        validate_wrs_plan(result)
        payload = json.loads(opener.open.call_args.args[0].data)
        schema = payload["response_format"]["json_schema"]
        self.assertEqual(schema["name"], "wrs_question_route")
        self.assertNotIn("url", schema["schema"]["properties"])
        self.assertIn("tree_count", schema["schema"]["properties"]["mode"]["enum"])
        self.assertEqual(json.loads(payload["messages"][-1]["content"])["recent_turns"], [{"question": "ST1126-2"}])
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 60)

    def test_distinct_majors_and_numeric_iterations_not_dates_or_states(self):
        rows = [source("AC", 11, 1), source("AD", 9, 2), source("AC", 9, 3), source("AD", 10, 4)]
        old, new = latest_major_pair(rows, NUMBER)
        self.assertEqual((old["Version"], new["Version"]), ("AC.11", "AD.10"))
        rows.append(source("AE", 1, 5))
        self.assertEqual([d["Revision"] for d in latest_major_pair(rows, NUMBER)], ["AD", "AE"])
        self.assertEqual([d["Revision"] for d in latest_major_pair([source("Z", 1, 1), source("AA", 1, 2)], NUMBER)], ["Z", "AA"])

    def test_tool_answer_prompt_treats_api_direction_as_mapping_and_keeps_relation_evidence(self):
        context = {
            "mode": "conversation", "changes": [], "documents": [], "sources": [], "required_document_ids": [],
            "tool_result": {"operation": "metadata", "result": {
                "records": [{"number": "D100", "version": "C.1"}],
                "relations": [{"root": NUMBER, "root_version": "B.1", "direction": "upstream",
                               "related_number": "D100", "related_version": "C.1"}],
            }},
        }
        mock_reply = {"title": "Metadata", "markdown": "D100 C.1 details.", "follow_up_questions": []}
        with patch.object(ModelClient, "_completion", return_value=mock_reply) as completion:
            ModelClient(ModelConfig("synthetic-test-only")).complete(context, [], "Parent details?")
        messages = completion.call_args.args[0]
        self.assertIn("upstream", messages[0]["content"])
        self.assertIn("descendants", messages[0]["content"])
        evidence = json.loads(messages[1]["content"].split("\n", 1)[1])
        self.assertEqual(evidence["tool_result"], context["tool_result"])

    def test_single_major_never_compares_minor_iterations(self):
        with self.assertRaisesRegex(ChatError, "Fewer than two"):
            latest_major_pair([source("AD", 8, 1), source("AD", 9, 2)], NUMBER)

    def test_ambiguous_identity_or_iteration_is_not_selected(self):
        for rows in (
            [source("AC", 1, 1), source("AD", 1, 2), source("AD", 1, 3)],
            [source("AC", 1, 1), {**source("AD", 1, 2), "MasterID": "other"}],
            [source("AC", 1, 1), {**source("AD", 1, 2), "Version": "AC.2"}],
        ):
            with self.subTest(rows=rows), self.assertRaises(ChatError):
                latest_major_pair(rows, NUMBER)

    def test_collection_count_detects_silent_top_truncation(self):
        client = WrsClient(BASE, lambda url, binary: {"data": {"@odata.count": 428, "value": [{"ID": "one"}]}})
        with self.assertRaisesRegex(ChatError, "incomplete collection"):
            client.collection(client.api + "/Documents")

class FakeBrowser:
    def __init__(self, base: str):
        self.transport = FixtureTransport()
        for doc in self.transport.documents[:2]:
            doc["Number"] = NUMBER
        self.authenticated = True
        self.tree_calls = 0
        self.tree_error = False

    def open(self):
        pass

    def check(self):
        return self.authenticated

    def request(self, url, binary):
        if "/structure/" in url:
            self.tree_calls += 1
            if self.tree_error:
                raise ChatError("Tree unavailable", 502)
        return self.transport(url, binary)

    def close(self):
        pass


class WorkspaceIsolationTests(unittest.TestCase):
    def test_account_workspaces_keep_sessions_library_and_legacy_data_separate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "wrs-chat"
            legacy = WrsConversation(BASE, root, lambda data: None, lambda base: None)
            legacy_session = legacy.store.create()
            legacy.close()

            workspace = WrsConversation(
                BASE, root, lambda data: None, lambda base: None,
                require_account_workspace=True,
                workspace_service_factory=lambda data, directory: None,
            )
            try:
                self.assertFalse(workspace.workspace_ready)
                with self.assertRaises(ChatError):
                    workspace.snapshot("0" * 32)

                account_a = "a" * 64
                account_b = "b" * 64
                workspace.activate_workspace(account_a)
                case_a = workspace.workspace_case_id
                session_a = workspace.store.create()
                library_a = workspace.library.directory
                self.assertEqual(library_a, root / "workspaces" / account_a / "library")

                workspace.deactivate_workspace()
                self.assertFalse(workspace.workspace_ready)
                workspace.activate_workspace(account_b)
                self.assertNotEqual(workspace.workspace_case_id, case_a)
                self.assertEqual(workspace.store.list(), [])
                self.assertEqual(workspace.library.directory, root / "workspaces" / account_b / "library")
                with self.assertRaises(ChatError):
                    workspace.store.load(session_a["id"])

                workspace.deactivate_workspace()
                workspace.activate_workspace(account_a)
                self.assertEqual(workspace.workspace_case_id, case_a)
                self.assertEqual([item["id"] for item in workspace.store.list()], [session_a["id"]])
                self.assertTrue((root / "conversations" / f"{legacy_session['id']}.json").exists())
            finally:
                workspace.close()


class ConversationTests(unittest.TestCase):
    def test_three_downstream_contents_acquire_without_metadata_task(self):
        original = self.browser.transport.documents[2]
        for identity, number in (("4", "D200"), ("5", "D300")):
            row = {**original, "ID": "OR:wt.doc.WTDocument:" + identity, "Number": number,
                   "VersionID": "VR:wt.doc.WTDocument:" + identity}
            self.browser.transport.documents.append(row)
            self.browser.transport.bodies[identity] = self.browser.transport.bodies["3"]
        selections = [{"number": number, "version": "C.1"} for number in ("D100", "D200", "D300")]
        self.model.plan.side_effect = lambda *args: plan_for("document_qa", selections)
        result = self.workspace.ask(self.session["id"], "Download and explain each of these three documents.")
        turn = result["turns"][-1]
        self.assertEqual(turn["status"], "complete")
        self.assertEqual(turn["mode"], "document_qa")
        self.assertEqual({source["document_id"] for source in turn["sources"]}, {"D100_C.1", "D200_C.1", "D300_C.1"})
        self.assertEqual(len(turn["execution_evidence"]["files"]), 3)
        self.model.plan_read_task.assert_not_called()

    def test_conversation_and_followup_receive_retained_metadata_relations_and_content(self):
        self.model.plan.side_effect = lambda *args: plan_for("tree_count")
        self.workspace.ask(self.session["id"], "Count direct downstream files.")
        self.model.plan.side_effect = lambda *args: plan_for("metadata", [{"number": "D100", "version": "C.1"}])
        self.workspace.ask(self.session["id"], "Show D100 metadata.")
        self.model.plan.side_effect = lambda *args: plan_for("document_qa", [{"number": "D100", "version": "C.1"}])
        self.workspace.ask(self.session["id"], "Explain D100.")
        self.model.plan.side_effect = lambda *args: plan_for("conversation", query="Discuss the verified results.")
        for _ in range(5):
            self.workspace.ask(self.session["id"], "Thanks, explain our verified context.")
        context = self.model.complete.call_args.args[0]
        self.assertEqual(context["mode"], "conversation")
        kinds = {record["kind"] for record in context["verified_evidence"]["records"]}
        self.assertTrue({"tool_evidence", "tree_evidence", "version_evidence", "content"}.issubset(kinds))
        catalog = self.model.plan.call_args.args[1]
        self.assertIn("verified_evidence", catalog)
        self.model.plan.side_effect = lambda *args: plan_for("follow_up")
        result = self.workspace.ask(self.session["id"], "Explain that again.")
        self.assertEqual(result["turns"][-1]["status"], "complete")
        self.assertTrue(self.model.complete.call_args.args[0]["verified_evidence"]["records"])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.browser = FakeBrowser(BASE)
        self.model = mock_model_client()
        self.model.config = ModelConfig("synthetic-test-only", model="synthetic-test-only")
        self.model.plan.side_effect = fixture_plan
        self.model.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        self.factory = lambda data: ChatService(data, self.directory / "inner", self.model)
        self.workspace = WrsConversation(BASE, self.directory, self.factory, lambda base: self.browser)
        self.session = self.workspace.store.create()

    def tearDown(self):
        self.workspace.close()
        self.temp.cleanup()

    def ask(self, question):
        return self.workspace.ask(self.session["id"], question)

    def ask_planned(self, question, plan):
        with patch.object(self.model, "plan", return_value=plan) as planner:
            result = self.ask(question)
            self.last_route_call = planner.call_args
            return result

    def test_worker_submit_failure_clears_busy(self):
        with patch.object(self.workspace.executor, "submit", side_effect=RuntimeError("shutting down")):
            with self.assertRaisesRegex(ChatError, "worker could not start"):
                self.ask("hello")
        self.assertFalse(self.workspace.status()["busy"])

    def test_invalid_continue_turn_id_rejected_before_submit(self):
        with patch.object(self.workspace.executor, "submit") as submit:
            with self.assertRaisesRegex(ChatError, "saved turn ID"):
                self.workspace.ask_async(self.session["id"], "hello", continue_turn_id="bad-id")
            submit.assert_not_called()
        self.assertFalse(self.workspace.status()["busy"])

    def test_unknown_async_job_is_404(self):
        self.browser.authenticated = False
        with self.assertRaisesRegex(ChatError, "No known background analysis job"):
            self.workspace.job("0" * 32)

    def test_ask_async_returns_accept_and_completed_job_returns_session(self):
        self.browser.authenticated = False
        accepted = self.workspace.ask_async(self.session["id"], "你好", continue_turn_id="")
        self.assertEqual(set(accepted), {"accepted", "job_id"})
        self.assertTrue(accepted["accepted"])
        self.assertEqual(len(accepted["job_id"]), 32)
        running = self.workspace.job(accepted["job_id"])
        self.assertEqual(running["status"], "running")
        # The single worker completes the synthetic greeting quickly; poll until done.
        deadline = time.monotonic() + 20
        while True:
            polled = self.workspace.job(accepted["job_id"])
            if polled["status"] == "done" or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        self.assertEqual(polled["status"], "done")
        self.assertIsInstance(polled["session"], dict)
        self.assertEqual(polled["session"]["turns"][-1]["mode"], "conversation")
        self.assertFalse(self.workspace.status()["busy"])

    def test_ask_async_rejects_duplicate_while_running(self):
        self.browser.authenticated = False
        with patch.object(self.workspace.executor, "submit", wraps=self.workspace.executor.submit):
            accepted = self.workspace.ask_async(self.session["id"], "你好")
            self.assertEqual(self.workspace.job(accepted["job_id"])["status"], "running")
            with self.assertRaisesRegex(ChatError, "still running"):
                self.workspace.ask_async(self.session["id"], "你好")
            deadline = time.monotonic() + 20
            while True:
                polled = self.workspace.job(accepted["job_id"])
                if polled["status"] == "done" or time.monotonic() >= deadline:
                    break
                time.sleep(0.01)
            self.assertEqual(polled["status"], "done")

    def test_failed_job_reports_error_without_crashing(self):
        self.browser.authenticated = False
        with patch.object(self.workspace, "_ask", side_effect=ChatError("Open failed.", 500)):
            accepted = self.workspace.ask_async(self.session["id"], "\u4f60\u597d")
        deadline = time.monotonic() + 20
        while True:
            polled = self.workspace.job(accepted["job_id"])
            if polled["status"] == "error" or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        self.assertEqual(polled["status"], "error")
        self.assertIn("Open failed", polled["error"])
        # The mock bypasses the real _ask finally that clears busy; error state is what
        # this test verifies, and busy-clearing is exercised by successful async runs.

    def test_greeting_needs_no_windchill_or_sources(self):
        self.browser.authenticated = False
        result = self.ask_planned("你好", plan_for("conversation", query="Hello"))
        self.assertEqual(result["turns"][-1]["mode"], "conversation")
        self.assertFalse(self.browser.transport.calls)
        self.assertEqual(self.browser.tree_calls, 0)
        self.assertIsNone(self.workspace.snapshot(self.session["id"]))
        context = self.model.complete.call_args.args[0]
        self.assertEqual(context["sources"], [])

    def test_delete_conversation_endpoint_removes_saved_wrs_session(self):
        session = self.workspace.store.create()

        class Handler(LocalHandler):
            conversation = self.workspace
            service = None

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
            connection.request("DELETE", f"/api/sessions/{session['id']}")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), {"deleted": True})
            connection.close()
            self.assertNotIn(session["id"], [item["id"] for item in self.workspace.store.list()])
            with self.assertRaisesRegex(ChatError, "not found"):
                self.workspace.store.load(session["id"])
            other_case = SessionStore(self.workspace.store.directory, "other-case")
            other_session = other_case.create()
            with self.assertRaisesRegex(ChatError, "not found"):
                self.workspace.store.delete(other_session["id"])
            self.assertTrue(other_case.path(other_session["id"]).exists())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_local_service_deletion_waits_for_active_response(self):
        with tempfile.TemporaryDirectory() as directory:
            service = ChatService({"case_id": "test", "parents": {}, "children": []}, Path(directory), None)
            session = service.store.create()
            with service._lock:
                service._active.add(session["id"])
            with self.assertRaisesRegex(ChatError, "response finishes"):
                service.delete_session(session["id"])
            with service._lock:
                service._active.remove(session["id"])
            service.delete_session(session["id"])
            with self.assertRaisesRegex(ChatError, "not found"):
                service.store.load(session["id"])

    def test_answer_language_follows_each_question(self):
        self.ask_planned("你好", plan_for("conversation", query="Greet the user."))
        self.assertEqual(self.model.complete.call_args.args[0]["answer_language"], "Chinese")
        self.ask_planned("Hello", plan_for("conversation", query="Greet the user."))
        self.assertEqual(self.model.complete.call_args.args[0]["answer_language"], "English")

    def test_upstream_count_preserves_related_identity_for_answer_and_metadata_followup(self):
        self.browser.transport.relations[("2", "descendants")] = ["3"]
        result = self.ask_planned(
            "Does ST1126-2 have any parent relation?",
            plan_for("tree_count", root=NUMBER, direction="upstream"),
        )
        count = self.model.complete.call_args.args[0]["tool_result"]["result"]
        self.assertEqual(count["direct_child_count"], 1)
        self.assertEqual(count["children"][0]["number"], "D100")
        self.assertTrue(count["children_complete"])
        self.assertEqual(result["turns"][-1]["tree_evidence"]["children"][0]["object_id"],
                         "OR:wt.doc.WTDocument:3")
        result = self.ask_planned(
            "Give me the details of the parent doc.",
            plan_for("metadata", [{"number": "D100", "version": "C.1"}], root="D100"),
        )
        tool = self.model.complete.call_args.args[0]["tool_result"]["result"]
        self.assertEqual(tool["records"][0]["name"], "Synthetic downstream")
        relation = tool["relations"][0]
        self.assertEqual(relation["root"], NUMBER)
        self.assertEqual(relation["root_version"], "B.1")
        self.assertEqual(relation["direction"], "upstream")
        self.assertEqual(relation["related_number"], "D100")
        self.assertEqual(relation["related_version"], "C.1")
        self.assertEqual(relation["related_object_id"], "OR:wt.doc.WTDocument:3")
        self.assertEqual(relation["fetched_at"], result["turns"][-2]["tree_evidence"]["fetched_at"])
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))

    def test_zero_upstream_count_is_not_an_unknown_or_a_fabricated_relation(self):
        result = self.ask_planned("Any parents?", plan_for("tree_count", direction="upstream"))
        count = self.model.complete.call_args.args[0]["tool_result"]["result"]
        self.assertEqual(result["turns"][-1]["status"], "complete")
        self.assertEqual(count["direct_child_count"], 0)
        self.assertEqual(count["children"], [])
        self.assertTrue(count["children_complete"])
        self.ask_planned("D100 details", plan_for("metadata", [{"number": "D100", "version": "C.1"}]))
        self.assertEqual(self.model.complete.call_args.args[0]["tool_result"]["result"]["relations"], [])

    def test_metadata_does_not_infer_relationship_from_a_number_or_wrong_origin(self):
        self.browser.transport.relations[("2", "descendants")] = ["3"]
        self.ask_planned("Parents?", plan_for("tree_count", direction="upstream"))
        record = self.browser.transport.documents[2]
        newer = {**record, "ID": "OR:wt.doc.WTDocument:4", "VersionID": "VR:wt.doc.WTDocument:4",
                 "Version": "C.2"}
        self.browser.transport.documents.append(newer)
        self.ask_planned("D100 C.2 details", plan_for("metadata", [{"number": "D100", "version": "C.2"}]))
        tool = self.model.complete.call_args.args[0]["tool_result"]["result"]
        self.assertEqual(tool["relations"], [])
        saved = self.workspace.store.load(self.session["id"])
        saved["wrs_context"]["tree"]["origin"] = "https://other.seagate.com/Windchill"
        self.workspace.store.save(saved)
        self.ask_planned("D100 C.1 details", plan_for("metadata", [{"number": "D100", "version": "C.1"}]))
        tool = self.model.complete.call_args.args[0]["tool_result"]["result"]
        self.assertEqual(tool["relations"], [])

    def test_count_identity_preview_is_bounded_and_full_tree_is_retained(self):
        targets = []
        for index in range(20):
            identity = str(100 + index)
            targets.append(identity)
            self.browser.transport.documents.append({
                "Number": f"D{identity}", "Name": "Synthetic related document", "Revision": "A", "Version": "A.1",
                "ID": f"OR:wt.doc.WTDocument:{identity}", "VersionID": f"VR:wt.doc.WTDocument:{identity}",
            })
        self.browser.transport.relations[("2", "ancestors")] = targets
        result = self.ask_planned("Count downstream.", plan_for("tree_count"))
        tool = self.model.complete.call_args.args[0]["tool_result"]["result"]
        self.assertEqual(tool["direct_child_count"], 20)
        self.assertEqual(len(tool["children"]), 12)
        self.assertFalse(tool["children_complete"])
        self.assertEqual(len(result["turns"][-1]["tree_evidence"]["children"]), 20)
        self.assertLess(len(json.dumps(tool)), 24000)

    def test_count_list_and_metadata_work_with_one_major_and_zero_downloads(self):
        self.browser.transport.documents = self.browser.transport.documents[1:]
        result = self.ask_planned("下游有几个文件", plan_for("tree_count"))
        count_turn = result["turns"][-1]
        self.assertIn("直接下游数量：1", count_turn["answer"]["summary"])
        self.assertIn("fetched_at", count_turn["tool_evidence"])
        result = self.ask_planned("分别是哪几个", plan_for("tree_list"))
        list_turn = result["turns"][-1]
        self.assertIn("D100 · C.1", list_turn["answer"]["summary"])
        self.assertEqual(result["turns"][-1]["model"], "synthetic-test-only")
        self.assertEqual(self.last_route_call.args[2][-1]["mode"], "tree_count")
        self.ask_planned("当前版本状态呢", plan_for("metadata", [{"number": NUMBER, "version": ""}]))
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))
        self.assertEqual(self.browser.tree_calls, 1)
        self.assertEqual(self.model.complete.call_count, 3)
        self.assertEqual(
            [call.args[0]["tool_result"]["operation"] for call in self.model.complete.call_args_list],
            ["tree_count", "tree_list", "metadata"],
        )
        result = self.ask("ST1126-2 最近有没有更新？")
        self.assertEqual(result["turns"][-1]["status"], "complete")
        self.assertFalse(result["turns"][-1]["tool_evidence"]["has_comparison_baseline"])

    def test_explicit_recent_versions_uses_the_named_root_not_the_model_route(self):
        number = "81457273"
        for document in self.browser.transport.documents:
            if document["Number"] == NUMBER:
                document["Number"] = number
        self.model.plan.side_effect = lambda *args: plan_for(
            "version_check", [{"number": number, "version": ""}], root=NUMBER,
        )
        turn = self.ask(f"list the recent 2 versions of {number}")["turns"][-1]
        self.assertEqual(turn["status"], "complete", turn.get("error"))
        self.assertEqual(turn["mode"], "version_check")
        self.assertEqual(turn["tool_evidence"]["number"], number)
        self.assertTrue(turn["tool_evidence"]["has_comparison_baseline"])
        self.model.plan.assert_not_called()
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))

    def test_multi_document_recent_versions_still_uses_normal_validation(self):
        self.model.plan.side_effect = lambda *args: plan_for(
            "version_check", [{"number": "D100", "version": ""}], root=NUMBER,
        )
        turn = self.ask(f"list the recent 2 versions of {NUMBER} and D100")["turns"][-1]
        self.model.plan.assert_called_once()
        self.assertEqual(turn["status"], "error")
        self.assertIn("needs a single document root", turn["error"])
        self.assertFalse(self.browser.transport.calls)

    def test_version_check_with_one_major_reports_latest_without_comparison_error(self):
        self.browser.transport.documents = self.browser.transport.documents[1:]
        result = self.ask_planned("最新版本是什么", plan_for("version_check"))
        self.assertEqual(result["turns"][-1]["status"], "complete")
        self.assertIn("latest_major", result["turns"][-1]["tool_evidence"])
        self.assertIn("latest_version", result["turns"][-1]["tool_evidence"])
        self.assertFalse(result["turns"][-1]["tool_evidence"]["has_comparison_baseline"])

    def test_child_qa_follow_up_alignment_and_cached_answer(self):
        child = {"number": "D100", "version": ""}
        first = self.ask_planned("D100 主要讲什么", plan_for("document_qa", [child]))
        self.assertEqual(first["turns"][-1]["status"], "complete")
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 1)
        self.assertEqual(len(self.workspace.snapshot(self.session["id"])["parents"]), 0)
        child_snapshot = first["turns"][-1]["snapshot_id"]
        second = self.ask_planned("它的时限呢", plan_for("document_qa", [child]))
        self.assertEqual(second["turns"][-1]["mode"], "document_qa")
        self.assertEqual(self.last_route_call.args[1]["active_selections"], [{"number": "D100", "version": "C.1"}])
        aligned = self.ask_planned("它和新版父文档一致吗", plan_for("document_qa", [child, {"number": NUMBER, "version": ""}]))
        self.assertEqual(aligned["turns"][-1]["status"], "complete")
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 2)
        selected = {doc["filename"] for doc in aligned["turns"][-1]["retrieved_documents"]}
        self.assertEqual(selected, {"D100_C.1.docx", "ST1126-2_B.1.docx"})
        self.assertEqual(len(self.workspace.snapshot(self.session["id"], child_snapshot)["children"]), 1)
        calls = len(self.browser.transport.calls)
        self.browser.authenticated = False
        follow = self.ask_planned("简单一点，只解释第二点", plan_for("follow_up"))
        self.assertEqual(follow["turns"][-1]["status"], "complete")
        self.assertEqual(follow["turns"][-1]["mode"], "follow_up")
        self.assertEqual(follow["turns"][-1]["sources"], aligned["turns"][-1]["sources"])
        cached = self.ask_planned("继续查它的条款", plan_for("document_qa", [child]))
        self.assertEqual(cached["turns"][-1]["status"], "complete")
        self.assertEqual(len(self.browser.transport.calls), calls)

    def test_refresh_failure_preserves_pinned_sources_and_old_citations(self):
        selection = [{"number": "D100", "version": ""}]
        previous = self.ask_planned("查 D100", plan_for("document_qa", selection))
        snapshot = previous["turns"][-1]["snapshot_id"]
        self.browser.authenticated = False
        failed = self.ask_planned("重新查询最新资料", plan_for("document_qa", selection, freshness="refresh"))
        self.assertEqual(failed["turns"][-1]["status"], "error")
        self.assertEqual(self.workspace.snapshot(self.session["id"])["case_id"], snapshot)
        self.assertEqual(self.workspace.snapshot(self.session["id"], snapshot)["case_id"], snapshot)

    def test_successful_refresh_keeps_previous_version_citations(self):
        selection = [{"number": "D100", "version": ""}]
        previous = self.ask_planned("查 D100", plan_for("document_qa", selection))
        old_snapshot = previous["turns"][-1]["snapshot_id"]
        self.browser.transport.documents[2]["Version"] = "C.2"
        refreshed = self.ask_planned("刷新 D100", plan_for("document_qa", selection, freshness="refresh"))
        self.assertEqual(refreshed["turns"][-1]["status"], "complete")
        self.assertNotEqual(old_snapshot, refreshed["turns"][-1]["snapshot_id"])
        self.assertEqual(self.workspace.snapshot(self.session["id"], old_snapshot)["children"][0]["provenance"]["version"], "C.1")
        self.assertEqual(self.workspace.snapshot(self.session["id"])["children"][0]["provenance"]["version"], "C.2")

    def test_refresh_and_library_reuse_have_distinct_authoritative_execution_facts(self):
        selection = [{"number": "D100", "version": ""}]
        first = self.ask_planned(
            "请刷新并下载 D100，概述用途",
            plan_for("document_qa", selection, freshness="refresh"),
        )["turns"][-1]
        self.assertEqual(first["status"], "complete", first.get("error"))
        evidence = first["execution_evidence"]
        self.assertTrue(evidence["refresh_requested"])
        self.assertEqual(evidence["metadata_checks"][0]["latest_visible_version"], "C.1")
        original = evidence["files"][0]
        self.assertEqual(original["acquisition"], "downloaded")
        self.assertTrue(original["latest_visible_verified"])
        self.assertTrue(original["saved_to_library"])
        self.assertEqual(self.model.complete.call_args.args[0]["execution_evidence"], evidence)
        self.assertNotIn("如需最新资料", " ".join(first["answer"]["limitations"]))
        saved = self.workspace.library.select("D100", "C.1")
        _, path = self.workspace.library.file(saved["id"])
        self.assertEqual(path.read_bytes(), self.browser.transport.bodies["3"])
        calls = len(self.browser.transport.calls)
        self.browser.authenticated = False
        reused = self.ask_planned(
            "Explain saved D100", plan_for("document_qa", selection),
        )["turns"][-1]["execution_evidence"]
        self.assertFalse(reused["refresh_requested"])
        self.assertEqual(reused["metadata_checks"], [])
        self.assertEqual(reused["files"][0]["acquisition"], "library")
        self.assertFalse(reused["files"][0]["latest_visible_verified"])
        self.assertEqual(reused["files"][0]["source_fetched_at"], original["source_fetched_at"])
        self.assertEqual(len(self.browser.transport.calls), calls)

    def test_explicit_historical_refresh_does_not_claim_latest_version(self):
        turn = self.ask_planned("刷新并概述 A.1", plan_for(
            "document_qa", [{"number": NUMBER, "version": "A.1"}], freshness="refresh",
        ))["turns"][-1]
        self.assertEqual(turn["status"], "complete", turn.get("error"))
        evidence = turn["execution_evidence"]
        self.assertEqual(evidence["metadata_checks"][0]["latest_visible_version"], "B.1")
        self.assertEqual(evidence["files"][0]["version"], "A.1")
        self.assertFalse(evidence["files"][0]["latest_visible_verified"])

    def test_repeated_refresh_rechecks_metadata_but_reuses_exact_library_version(self):
        plan = plan_for("document_qa", [{"number": "D100", "version": ""}], freshness="refresh")
        first = self.ask_planned("Refresh and summarize D100", plan)["turns"][-1]
        second = self.ask_planned("再刷新并概述 D100", plan)["turns"][-1]
        self.assertEqual(first["status"], "complete", first.get("error"))
        self.assertEqual(second["status"], "complete", second.get("error"))
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 1)
        self.assertEqual(second["execution_evidence"]["files"][0]["acquisition"], "library")
        self.assertEqual(second["execution_evidence"]["files"][0]["source_fetched_at"],
                         first["execution_evidence"]["files"][0]["source_fetched_at"])
        self.assertTrue(second["execution_evidence"]["files"][0]["latest_visible_verified"])
        self.assertEqual(len(self.workspace.library.list()), 1)

    def test_partial_download_failure_preserves_completed_operations_without_analysis(self):
        self.browser.transport.fail_file = "3"
        turn = self.ask_planned("分析第一层下游影响", plan_for("impact_analysis"))["turns"][-1]
        self.assertEqual(turn["status"], "error")
        self.assertNotIn("answer", turn)
        self.assertIsNone(self.workspace.snapshot(self.session["id"]))
        files = turn["execution_evidence"]["files"]
        self.assertEqual({item["version"] for item in files}, {"A.1", "B.1"})
        self.assertTrue(all(item["saved_to_library"] for item in files))
        self.assertNotRegex(turn["error"], r"[\u3400-\u9fff]")
        self.assertEqual(len(self.workspace.library.list()), 2)

    def test_chinese_and_english_answers_keep_requested_language_in_context(self):
        selection = [{"number": "D100", "version": "C.1"}]
        for question, language in [("请概述 D100", "Chinese"), ("Summarize D100", "English")]:
            with self.subTest(language=language):
                turn = self.ask_planned(question, plan_for("document_qa", selection))["turns"][-1]
                self.assertEqual(turn["status"], "complete", turn.get("error"))
                self.assertEqual(self.model.complete.call_args.args[0]["answer_language"], language)
                self.assertNotRegex(self.workspace.status()["message"], r"[\u3400-\u9fff]")

    def test_evidence_followup_does_not_replay_previous_download_as_current(self):
        first = self.ask_planned("概述 D100", plan_for(
            "document_qa", [{"number": "D100", "version": ""}],
        ))["turns"][-1]
        calls = len(self.browser.transport.calls)
        follow = self.ask_planned("解释上面的用途", plan_for("follow_up"))["turns"][-1]
        self.assertEqual(follow["status"], "complete", follow.get("error"))
        self.assertEqual(follow["execution_evidence"]["metadata_checks"], [])
        self.assertEqual(follow["execution_evidence"]["files"][0]["acquisition"], "snapshot")
        self.assertFalse(follow["execution_evidence"]["files"][0]["latest_visible_verified"])
        self.assertEqual(follow["sources"], first["sources"])
        self.assertEqual(len(self.browser.transport.calls), calls)

    def test_execution_evidence_excludes_unselected_children_from_retained_impact_snapshot(self):
        extra = {
            "ID": "OR:wt.doc.WTDocument:4", "VersionID": "VR:wt.doc.WTDocument:4",
            "Number": "D200", "Revision": "D", "Version": "D.1",
            "State": {"Display": "Released"},
        }
        self.browser.transport.documents.append(extra)
        self.browser.transport.bodies["4"] = self.browser.transport.bodies["3"]
        self.browser.transport.relations[("2", "ancestors")] = ["3", "4"]
        first = self.ask_planned("分析所有直接下游", plan_for("impact_analysis"))["turns"][-1]
        self.assertEqual(first["status"], "complete", first.get("error"))
        focused = self.ask_planned("只分析 D100", plan_for(
            "impact_analysis", [{"number": "D100", "version": "C.1"}],
        ))["turns"][-1]
        self.assertEqual(focused["status"], "complete", focused.get("error"))
        self.assertEqual(
            {item["number"] for item in focused["execution_evidence"]["files"]}, {NUMBER, "D100"},
        )
        self.assertEqual(len(focused["execution_evidence"]["files"]), 3)

    def test_child_conflict_followup_preserves_parent_diff_and_promotes_to_focused_impact(self):
        # Reproduce exact bug: after impact_analysis, user clicks "Show the exact threshold conflicts in D100."
        # Even if the router emits document_qa with root="D100" and selections=[D100], the backend must keep
        # the parent root & diff in scope and run focused impact_analysis across parent + D100.
        first = self.ask_planned("How do these changes affect downstream documents?", plan_for("impact_analysis"))["turns"][-1]
        self.assertEqual(first["status"], "complete")
        downloads_before = sum(binary for _, binary in self.browser.transport.calls)

        misrouted_followup = {
            "mode": "document_qa",
            "root": "D100",
            "direction": "downstream",
            "freshness": "reuse",
            "selections": [{"number": "D100", "version": "C.1"}],
            "query": f"Identify exact threshold conflicts in D100 C.1 compared with {NUMBER} B.1.",
            "clarification": "",
        }
        drilldown = self.ask_planned("Show the exact threshold conflicts in D100.", misrouted_followup)["turns"][-1]
        self.assertEqual(drilldown["status"], "complete", drilldown.get("error"))
        self.assertEqual(drilldown["mode"], "impact_analysis")
        self.assertEqual({d["id"] for d in drilldown["retrieved_documents"]}, {f"{NUMBER}_A.1", f"{NUMBER}_B.1", "D100_C.1"})
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), downloads_before)

        # Plain single-child Q&A (not asking about conflict/parent) stays document_qa without wiping parent wrs_context
        plain_qa = {
            "mode": "document_qa",
            "root": "D100",
            "direction": "downstream",
            "freshness": "reuse",
            "selections": [{"number": "D100", "version": "C.1"}],
            "query": "Summarize the scope section of D100 C.1.",
            "clarification": "",
        }
        qa_turn = self.ask_planned("What is the scope of D100?", plain_qa)
        self.assertEqual(qa_turn["turns"][-1]["mode"], "document_qa")
        self.assertEqual(qa_turn["wrs_context"]["number"], NUMBER)
        self.assertIsNotNone(qa_turn["wrs_context"].get("tree"))

    def test_comparison_completes_cleanly_in_one_turn_and_reuses_snapshot(self):
        from comparison_work import ComparisonPolicy
        def bounded(data):
            service = self.factory(data)
            service.comparison_policy = ComparisonPolicy()
            return service
        self.workspace.service_factory = bounded
        question = "Compare the versions"
        first = self.ask_planned(question, plan_for("change_summary"))
        original = first["turns"][-1]
        self.assertEqual(original["status"], "complete", original.get("error"))
        downloads = sum(binary for _, binary in self.browser.transport.calls)
        continued = self.workspace.ask(self.session["id"], question, continue_turn_id=original["id"])
        self.assertEqual(continued["turns"][-1]["status"], "complete")
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), downloads)

    def test_cached_generic_profile_is_rebuilt_without_overwriting_old_snapshot(self):
        first = self.ask_planned("Compare", plan_for("change_summary"))["turns"][-1]
        self.assertEqual(first["status"], "complete", first.get("error"))
        path = self.directory / "snapshots" / (first["snapshot_id"] + ".json")
        original = path.read_bytes()
        downloads = sum(binary for _, binary in self.browser.transport.calls)
        with patch("wrs_chat.verified_parent_sample", return_value=True), \
                patch("wrs.verified_parent_sample", return_value=True):
            second = self.ask_planned("Compare again", plan_for("change_summary"))["turns"][-1]
        self.assertEqual(second["status"], "complete", second.get("error"))
        self.assertNotEqual(first["snapshot_id"], second["snapshot_id"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), downloads)
        current = self.workspace.snapshot(self.session["id"])
        self.assertEqual(current["scenario"]["analysis_profile"], "verified_st1126_ac_ad")

    def test_unmatched_query_falls_back_gracefully_and_missing_doc_errors_explicitly(self):
        selection = [{"number": "D100", "version": ""}]
        result = self.ask_planned("未知规则", plan_for("document_qa", selection, query="unfindablexyz nonexistentxyz"))
        self.assertEqual(result["turns"][-1]["status"], "complete")
        self.assertTrue(result["turns"][-1]["answer"]["markdown"])
        result = self.ask_planned("获取引用的指令", plan_for("document_qa", [{"number": "D2000034047", "version": ""}]))
        self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertIn("No visible document records", result["turns"][-1]["error"])

    def test_unknown_child_and_requested_version_never_substituted(self):
        for selection in ({"number": "D999", "version": ""}, {"number": "D100", "version": "Z.2"}):
            result = self.ask_planned("查询指定文件", plan_for("document_qa", [selection]))
            self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))

    def test_other_root_and_next_layer_followup_use_api_and_preserve_direction(self):
        descendant = {
            "ID": "OR:wt.doc.WTDocument:4", "VersionID": "VR:wt.doc.WTDocument:4",
            "Number": "D200", "Revision": "D", "Version": "D.12",
            "State": {"Display": "Released"},
        }
        self.browser.transport.documents.append(descendant)
        self.browser.transport.relations[("3", "ancestors")] = ["4"]
        first = self.ask_planned("根文件下游", plan_for("tree_list", root=NUMBER))
        self.assertEqual(first["turns"][-1]["tool_evidence"]["children"][0]["number"], "D100")
        next_layer = self.ask_planned(
            "这个子文件的子文件呢",
            plan_for("tree_list", [{"number": "D100", "version": "C.1"}], root="D100"),
        )
        self.assertEqual(next_layer["turns"][-1]["status"], "complete")
        self.assertEqual(next_layer["turns"][-1]["tool_evidence"]["root"], "D100")
        self.assertEqual(next_layer["turns"][-1]["tool_evidence"]["children"][0]["version"], "D.12")
        upstream = self.ask_planned("它的上游呢", plan_for("tree_list", root="D100", direction="upstream"))
        self.assertEqual(upstream["turns"][-1]["tool_evidence"]["children"][0]["number"], NUMBER)
        calls = self.browser.tree_calls
        listed = self.ask_planned("再列一下", plan_for("tree_list", direction="upstream"))
        self.assertEqual(listed["turns"][-1]["tool_evidence"]["root"], "D100")
        self.assertEqual(self.browser.tree_calls, calls)
        self.assertEqual(self.last_route_call.args[1]["direction"], "upstream")
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))

    def test_non_sample_file_qa_and_comparison_are_not_download_allowlisted(self):
        other = {
            "ID": "OR:wt.doc.WTDocument:4", "VersionID": "VR:wt.doc.WTDocument:4",
            "Number": "P200", "Revision": "D", "Version": "D.7",
            "State": {"Display": "Released"},
        }
        newer = {**other, "ID": "OR:wt.doc.WTDocument:5", "VersionID": "VR:wt.doc.WTDocument:5",
                 "Revision": "E", "Version": "E.11"}
        self.browser.transport.documents.extend([other, newer])
        self.browser.transport.bodies["4"] = self.browser.transport.bodies["1"]
        self.browser.transport.bodies["5"] = self.browser.transport.bodies["2"]
        result = self.ask_planned("比较 P200", plan_for("change_summary", root="P200"))
        self.assertEqual(result["turns"][-1]["status"], "complete", result["turns"][-1].get("error"))
        data = self.workspace.snapshot(self.session["id"])
        self.assertEqual(data["parents"]["new"]["provenance"]["number"], "P200")
        self.assertEqual(data["parents"]["new"]["provenance"]["version"], "E.11")
        self.assertEqual(self.browser.tree_calls, 0)
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 2)

    def test_existing_relation_without_primary_content_remains_queryable(self):
        self.browser.transport.fail_file = "3"
        relation = self.ask_planned("D100 的上游", plan_for("tree_list", root="D100", direction="upstream"))
        self.assertEqual(relation["turns"][-1]["status"], "complete")
        failed = self.ask_planned("下载并解释 D100", plan_for("document_qa", [{"number": "D100", "version": ""}]))
        self.assertEqual(failed["turns"][-1]["status"], "error")
        self.assertIn("Content file not found", failed["turns"][-1]["error"])
        self.assertEqual(self.workspace.store.load(self.session["id"])["wrs_context"]["number"], "D100")

    def test_environment_switch_does_not_reuse_other_origin_sessions_or_library(self):
        self.ask("比较新旧版本")
        other = WrsConversation(
            "https://other.seagate.com/Windchill", self.directory,
            self.factory, lambda base: self.browser,
        )
        try:
            self.assertEqual(other.store.list(), [])
            self.assertEqual(other.library.list(), [])
            with self.assertRaisesRegex(ChatError, "different source"):
                other.store.load(self.session["id"])
        finally:
            other.close()

    def test_router_cannot_inject_urls_unknown_fields_or_conversation_reads(self):
        invalid = [
            {**plan_for("conversation"), "url": "https://example.test"},
            plan_for("metadata", [{"number": "https://example.test", "version": ""}]),
            plan_for("conversation", [{"number": NUMBER, "version": ""}]),
            plan_for("follow_up", freshness="refresh"),
            plan_for("tree_list", root="https://example.test"),
            plan_for("tree_list", direction="recursive"),
            plan_for("impact_analysis", direction="upstream"),
        ]
        for plan in invalid:
            with self.subTest(plan=plan), self.assertRaises(ChatError):
                validate_wrs_plan(plan)
        self.assertFalse(self.browser.transport.calls)

    def test_zero_direct_children_is_a_count_not_an_impact_clearance(self):
        self.browser.transport.relations.clear()
        result = self.ask_planned("下游数量", plan_for("tree_count"))
        self.assertIn("直接下游数量：0", result["turns"][-1]["answer"]["summary"])
        result = self.ask("对下游有什么影响？")
        self.assertEqual(result["turns"][-1]["status"], "error")

    def test_three_questions_download_on_demand_reuse_parents_and_persist_context(self):
        first = self.ask("ST1126-2 最近有没有更新？")
        self.assertEqual(first["turns"][-1]["mode"], "version_check")
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))
        self.model.complete.assert_called_once()
        self.assertEqual(self.model.complete.call_args.args[0]["tool_result"]["operation"], "version_check")
        self.ask("新版本和旧版本发生了什么改变？")
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 2)
        self.assertEqual(self.browser.tree_calls, 0)
        last = self.ask("对下游有什么影响？")
        self.assertEqual([turn["mode"] for turn in last["turns"]], ["version_check", "change_summary", "impact_analysis"])
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 3)
        self.assertEqual(self.browser.tree_calls, 1)
        data = self.workspace.snapshot(self.session["id"])
        self.assertEqual(len(data["children"]), 1)
        self.assertEqual(data["scenario"]["document_tree"]["view"], "API default")
        self.assertIn("Structure API", data["scenario"]["relationship_source"])
        saved = self.workspace.store.load(self.session["id"])
        self.assertEqual(saved["wrs_context"]["new"]["Version"], "B.1")
        previous = saved["turns"][1]["snapshot_id"]
        self.assertEqual(len(self.workspace.snapshot(self.session["id"], previous)["children"]), 0)
        other = self.workspace.store.create()
        with self.assertRaisesRegex(ChatError, "does not belong"):
            self.workspace.snapshot(other["id"], previous)
        self.ask("再比较一下变化")
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 3)

    def test_minor_update_reports_no_new_major_and_refreshes_source_context(self):
        self.ask("ST1126-2 有更新吗？")
        self.browser.transport.documents[1]["Version"] = "B.2"
        result = self.ask("最近有没有更新？")
        self.assertIn("没有新增大版本", result["turns"][-1]["answer"]["summary"])
        self.assertEqual(result["wrs_context"]["new"]["Version"], "B.2")

    def test_authentication_and_tree_failures_are_saved_without_invented_answers(self):
        self.browser.authenticated = False
        failed = self.ask("ST1126-2 最近有没有更新？")
        self.assertEqual(failed["turns"][-1]["status"], "error")
        self.assertIn("not authenticated", failed["turns"][-1]["error"])
        self.assertNotRegex(failed["turns"][-1]["error"], r"[\u3400-\u9fff]")
        self.assertFalse(self.workspace.status()["busy"])
        self.browser.authenticated = True
        self.ask("新旧版本有什么区别？")
        before = self.workspace.snapshot(self.session["id"])["case_id"]
        self.browser.tree_error = True
        result = self.ask("对下游有什么影响？")
        self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertEqual(self.workspace.snapshot(self.session["id"])["case_id"], before)

    def test_missing_child_file_keeps_comparison_and_reports_failure(self):
        self.ask("比较新旧版本")
        before = self.workspace.snapshot(self.session["id"])["case_id"]
        self.browser.transport.fail_file = "3"
        result = self.ask("对下游有什么影响？")
        self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertIn("Content file not found", result["turns"][-1]["error"])
        self.assertEqual(self.workspace.snapshot(self.session["id"])["case_id"], before)

    def test_real_browser_original_ui_three_turns_and_api_sources(self):
        from playwright.sync_api import expect, sync_playwright

        class Handler(LocalHandler):
            conversation = self.workspace
            service = None

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as driver:
                browser = driver.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}")
                expect(page.locator("#import-wrs")).to_have_count(0)
                expect(page.locator("#wrs-nav")).to_have_count(0)
                for index, question in enumerate(("ST1126-2 最近有没有更新？", "新版本和旧版本发生了什么改变？", "对下游有什么影响？"), 1):
                    page.locator("#question").fill(question)
                    page.locator("#send").click()
                    expect(page.locator(".answer-body")).to_have_count(index, timeout=30000)
                expect(page.locator("#source-count")).to_have_text("3")
                expect(page.locator(".turn-error")).to_have_count(0)
                expect(page.locator(".execution-evidence")).to_have_count(0)
                expect(page.locator(".document-scope")).to_have_count(3)
                expect(page.locator(".document-scope").nth(1)).to_contain_text(f"{NUMBER} A.1")
                expect(page.locator(".document-scope").nth(1)).to_contain_text(f"{NUMBER} B.1")
                for diagnostic in ("SHA-256", " bytes", "No live metadata check", "Reused from",
                                   "Original acquired", "Generated with", "API ancestors", BASE):
                    self.assertNotIn(diagnostic, page.locator("#messages").inner_text())
                ui_session = self.workspace.store.list()[0]["id"]
                comparison = next(
                    turn for turn in self.workspace.store.load(ui_session)["turns"]
                    if turn["mode"] == "change_summary"
                )
                primary = [group for group in comparison["answer"]["change_groups"] if group["kind"] == "substantive"]
                raw_count = len(comparison["revision_changes"])
                expect(page.locator(".comparison-overview")).to_have_text(
                    f"{len(primary)} key {'change' if len(primary) == 1 else 'changes'}",
                )
                self.assertNotIn("Other changes", page.locator("#messages").inner_text())
                raw = page.locator("details.chat-diff")
                expect(raw.locator("summary").first).to_contain_text(f"Inspect all {raw_count} text differences")
                raw.locator("summary").first.click()
                expect(raw).to_contain_text(comparison["revision_changes"][-1]["id"])
                self.assertEqual(errors, [])
                page.reload()
                expect(page.locator(".answer-body")).to_have_count(3)
                comparison_evidence = page.locator(".comparison-group").first.locator("details")
                comparison_evidence.locator("summary").click()
                comparison_evidence.locator(".citation").first.click()
                expect(page.locator("#source-dialog")).to_be_visible()
                expect(page.locator("#source-metadata")).not_to_contain_text("SHA-256")
                expect(page.locator("#source-metadata")).not_to_contain_text("WRS object")
                page.locator("#source-dialog").evaluate("dialog => dialog.close()")
                ui_session = self.workspace.store.list()[0]["id"]
                with patch.object(self.model, "plan", return_value=plan_for(
                    "tree_list", root="D100", direction="upstream",
                )):
                    result = self.workspace.ask(ui_session, "D100 的直接上游")
                self.assertEqual(result["turns"][-1]["status"], "complete")
                page.reload()
                expect(page.locator(".model-tag").last).to_have_text("Direct upstream list")
                expect(page.locator(".answer-summary").last).not_to_contain_text("API descendants")
                expect(page.locator(".answer-body").last.locator(".document-scope")).to_contain_text("D100 C.1")
                expect(page.locator(".answer-body").last).not_to_contain_text("descendants")
                saved = self.workspace.store.load(ui_session)
                saved["turns"].append({
                    **comparison, "id": "test-incomplete-answer", "status": "error", "answer": None,
                    "error": "The requested document could not be opened.",
                })
                self.workspace.store.save(saved)
                page.reload()
                expect(page.locator(".turn-error")).to_contain_text("The requested document could not be opened.")
                expect(page.locator(".execution-evidence")).to_have_count(0)
                expect(page.locator(".turn-error")).not_to_contain_text("SHA-256")
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
