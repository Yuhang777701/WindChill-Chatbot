from __future__ import annotations

import tempfile
import io
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from chat import ChatService
from app import LocalHandler
from llm import ModelClient, ModelConfig
from test_chat import answer_for, mock_model_client
from test_wrs import BASE
from test_wrs_chat import FakeBrowser, plan_for
from wrs_chat import WrsConversation
from wrs_tasks import create_task, relation_groups, task_summary


def relation_step(source="targets", take="roots", condition="all", view="count", direction="downstream"):
    return {"tool": "relations", "source": source, "take": take,
            "condition": condition, "direction": direction, "view": view}


def task_plan(targets=(), steps=None, scope="explicit", group_id=""):
    return {"goal": "Query all requested documents without substituting versions.",
            "scope": scope, "group_id": group_id, "targets": list(targets),
            "steps": steps if steps is not None else [relation_step()]}


class ReadTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.browser = FakeBrowser(BASE)
        self.model = mock_model_client()
        self.model.config = ModelConfig("synthetic-test-only", model="synthetic-test-only")
        self.model.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)
        self.factory = lambda data: ChatService(data, self.directory / "inner", self.model)
        self.workspace = WrsConversation(BASE, self.directory, self.factory, lambda base: self.browser)
        self.session = self.workspace.store.create()
        self.targets = []
        for index in range(7):
            number, identity = f"D{index + 200}", str(index + 20)
            self.browser.transport.documents.append({
                "Number": number, "Name": f"Synthetic {number}", "Revision": "A", "Version": "A.1",
                "ID": f"OR:wt.doc.WTDocument:{identity}", "VersionID": f"VR:wt.doc.WTDocument:{identity}",
                "State": {"Display": "Released"},
            })
            self.browser.transport.relations[(identity, "ancestors")] = ["3"] if index % 2 == 0 else []
            self.targets.append({"number": number, "version": "A.1"})

    def tearDown(self):
        self.workspace.close()
        self.temp.cleanup()

    def ask_task(self, specification, question="Count direct downstream files for each of these seven documents.",
                 mode="tool_task", selections=None):
        with patch.object(self.model, "plan", return_value=plan_for(
            mode, self.targets if selections is None else selections, query=question,
        )), patch.object(self.model, "plan_read_task", return_value=specification, create=True):
            return self.workspace.ask(self.session["id"], question)

    def test_seven_exact_roots_are_all_counted_without_downloads(self):
        result = self.ask_task(task_plan(self.targets), mode="tree_count")
        turn = result["turns"][-1]
        self.assertEqual(turn["status"], "complete", turn.get("error"))
        task = turn["task_evidence"]
        self.assertEqual(task["status"], "complete")
        self.assertEqual(task["progress"]["succeeded"], 7)
        self.assertEqual([row["result"]["direct_child_count"] for row in task["steps"][0]["rows"]],
                         [1, 0, 1, 0, 1, 0, 1])
        self.assertEqual(self.browser.tree_calls, 7)
        self.assertFalse(any(binary or "/PrimaryContent" in url for url, binary in self.browser.transport.calls))

    def test_composed_count_then_list_nonempty_roots_uses_verified_results(self):
        steps = [relation_step(), relation_step("step_1", condition="nonempty", view="list")]
        result = self.ask_task(task_plan(self.targets, steps))
        task = result["read_task"]
        self.assertEqual(task["status"], "complete")
        self.assertEqual(task["progress"]["succeeded"], 11)
        rows = task["steps"][1]["rows"]
        self.assertEqual([row["result"]["number"] for row in rows], ["D200", "D202", "D204", "D206"])
        self.assertTrue(all(row["result"]["children"][0]["number"] == "D100" for row in rows))
        self.assertEqual(result["turns"][-1]["tool_evidence"]["steps"][1]["rows"][0]["result"]["children"][0]["number"],
                         "D100")
        self.assertEqual(self.browser.tree_calls, 7)
        self.assertLess(len(json.dumps(result["turns"][-1]["tool_evidence"])), 24000)

    def test_child_scope_is_result_driven_and_deduplicated(self):
        steps = [relation_step(view="list"), relation_step("step_1", take="children")]
        result = self.ask_task(task_plan(self.targets, steps))
        task = result["read_task"]
        self.assertEqual(task["status"], "complete")
        rows = task["steps"][1]["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["target"], {"number": "D100", "version": "C.1"})
        self.assertEqual(rows[0]["result"]["direct_child_count"], 0)
        self.assertEqual(self.browser.tree_calls, 8)

    def test_empty_filter_is_complete_not_a_failure(self):
        self.browser.transport.relations.clear()
        result = self.ask_task(task_plan(self.targets, [
            relation_step(), relation_step("step_1", condition="nonempty", view="list"),
        ]))
        self.assertEqual(result["read_task"]["status"], "complete", result["turns"][-1].get("error"))
        self.assertEqual(result["read_task"]["steps"][1]["rows"], [])
        self.assertEqual(result["read_task"]["progress"]["steps_completed"], 2)

    def test_permission_failure_does_not_skip_other_documents(self):
        request = self.browser.request
        with patch.object(self.browser, "request", side_effect=lambda url, binary: (
            {"error": "Synthetic document permission denied", "status": 403}
            if "D202" in url else request(url, binary)
        )):
            result = self.ask_task(task_plan(self.targets))
        task = result["read_task"]
        self.assertEqual(task["status"], "partial")
        self.assertEqual(task["progress"], {"total": 7, "succeeded": 6, "failed": 1, "pending": 0,
                                           "steps_completed": 0, "steps_total": 1})
        self.assertEqual(task["steps"][0]["rows"][2]["error_status"], 403)
        self.assertEqual(task["steps"][0]["rows"][-1]["status"], "succeeded")

    def test_authentication_expiry_stops_and_resume_keeps_successes_after_restart(self):
        request = self.browser.request
        with patch.object(self.browser, "request", side_effect=lambda url, binary: (
            {"error": "Synthetic authentication expired", "status": 401}
            if "D202" in url else request(url, binary)
        )):
            result = self.ask_task(task_plan(self.targets))
        task = result["read_task"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["progress"]["succeeded"], 2)
        self.assertEqual(task["progress"]["pending"], 5)
        self.assertFalse(self.workspace.state["connected"])
        previous_id = task["id"]
        self.workspace.close()
        self.workspace = WrsConversation(BASE, self.directory, self.factory, lambda base: self.browser)
        result = self.ask_task(task_plan(scope="resume"), question="Please continue the unfinished task.",
                               selections=[])
        self.assertEqual(result["read_task"]["id"], previous_id)
        self.assertEqual(result["read_task"]["progress"]["succeeded"], 7)
        self.assertEqual(self.browser.tree_calls, 7)
        self.assertEqual(result["turns"][-1]["task_evidence"]["status"], "complete")

    def test_global_sign_in_failure_leaves_all_targets_pending(self):
        self.browser.authenticated = False
        result = self.ask_task(task_plan(self.targets))
        task = result["read_task"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["progress"]["pending"], 7)
        self.assertEqual(task["progress"]["failed"], 0)
        self.assertEqual(self.browser.transport.calls, [])

    def test_api_budget_and_resume_do_not_drop_unfinished_targets(self):
        with patch("wrs_tasks.MAX_REQUESTS", 3):
            result = self.ask_task(task_plan(self.targets))
        task = result["read_task"]
        self.assertEqual(task["api_requests"], 3)
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["progress"]["succeeded"], 1)
        self.assertEqual(task["progress"]["pending"], 6)
        result = self.ask_task(task_plan(scope="resume"), question="Continue.", selections=[])
        self.assertEqual(result["read_task"]["status"], "complete", result["turns"][-1].get("error"))
        self.assertEqual(self.browser.tree_calls, 7)

    def test_resuming_partial_parent_recomputes_dependent_scope(self):
        steps = [relation_step(), relation_step("step_1", condition="nonempty", view="list")]
        request = self.browser.request
        with patch.object(self.browser, "request", side_effect=lambda url, binary: (
            {"error": "Synthetic permission denied", "status": 403}
            if "D202" in url else request(url, binary)
        )):
            result = self.ask_task(task_plan(self.targets, steps))
        self.assertEqual(len(result["read_task"]["steps"][1]["rows"]), 3)
        result = self.ask_task(task_plan(scope="resume", steps=steps), selections=[], question="Continue.")
        self.assertEqual(result["read_task"]["status"], "complete", result["turns"][-1].get("error"))
        self.assertEqual(len(result["read_task"]["steps"][1]["rows"]), 4)

    def test_model_cannot_drop_targets_or_finish_without_required_steps(self):
        for invalid in (
            task_plan(self.targets[:1]), task_plan(self.targets, []),
            task_plan([self.targets[0], self.targets[0]]),
            task_plan([{**self.targets[0], "version": "B.1"}, *self.targets[1:]]),
            task_plan(self.targets, [relation_step("step_1")]),
            task_plan(self.targets, [{**relation_step(), "tool": "download"}]),
            task_plan([{"number": "https://example.test", "version": ""}]),
        ):
            with self.subTest(invalid=invalid):
                result = self.ask_task(invalid)
                self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertEqual(self.browser.tree_calls, 0)

    def test_expanded_scope_limit_reports_every_pending_target_without_truncating(self):
        steps = [relation_step(view="list"), relation_step("step_1", take="children")]
        with patch("wrs_tasks.MAX_TARGETS", 3):
            targets = self.targets[:1]
            children = []
            for index in range(4):
                doc = {**self.browser.transport.documents[-1], "Number": f"X{index}",
                       "ID": f"OR:wt.doc.WTDocument:{index + 200}",
                       "VersionID": f"VR:wt.doc.WTDocument:{index + 200}"}
                self.browser.transport.documents.append(doc)
                children.append(str(index + 200))
            self.browser.transport.relations[("20", "ancestors")] = children
            result = self.ask_task(task_plan(targets, steps), selections=targets)
        task = result["read_task"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["progress"]["pending"], 4)
        self.assertEqual(len(task["steps"][1]["pending_targets"]), 4)
        self.assertEqual(self.browser.tree_calls, 1)
        self.assertLess(len(json.dumps(task_summary(task))), 24000)

    def test_retrieval_deadline_preserves_pending_scope(self):
        with patch("wrs_tasks.MAX_SECONDS", 0):
            result = self.ask_task(task_plan(self.targets))
        task = result["read_task"]
        self.assertEqual(task["status"], "blocked")
        self.assertEqual(task["progress"]["pending"], 7)
        self.assertEqual(task["api_requests"], 0)

    def test_browser_shows_all_results_partial_errors_and_retained_progress(self):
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
                steps = [relation_step(), relation_step("step_1", condition="nonempty", view="list")]
                with patch.object(self.model, "plan", return_value=plan_for("tool_task", self.targets)), patch.object(
                    self.model, "plan_read_task", return_value=task_plan(self.targets, steps),
                ):
                    page.locator("#question").fill("Count each document, then list the nonempty roots.")
                    page.locator("#send").click()
                    expect(page.locator(".read-task-evidence")).to_have_count(1, timeout=30000)
                card = page.locator(".read-task-evidence").last
                expect(card).to_contain_text("Completed 11/11 checks")
                expect(card.locator(".task-results").first.locator("tbody tr")).to_have_count(7)
                expect(card.locator(".task-results").last.locator("tbody tr")).to_have_count(4)
                expect(card).not_to_contain_text("source API requests")
                expect(card).not_to_contain_text("Observed:")
                card.locator(".task-children summary").first.click()
                expect(card.locator(".task-children").first).to_contain_text("D100 · C.1")
                page.reload()
                expect(page.locator(".read-task-evidence")).to_have_count(1)
                expect(page.locator(".task-progress")).to_contain_text("Completed 11/11")
                current = self.workspace.store.list()[0]["id"]
                request = self.browser.request
                with patch.object(self.browser, "request", side_effect=lambda url, binary: (
                    {"error": "Synthetic permission denied", "status": 403}
                    if "D202" in url else request(url, binary)
                )), patch.object(self.model, "plan", return_value=plan_for("tool_task", self.targets)), patch.object(
                    self.model, "plan_read_task", return_value=task_plan(self.targets),
                ):
                    self.workspace.ask(current, "Count all seven again.")
                page.reload()
                expect(page.locator(".read-task-evidence")).to_have_count(2)
                expect(page.locator(".read-task-evidence").last).to_contain_text("Partial results")
                expect(page.locator(".read-task-evidence").last).to_contain_text("Synthetic permission denied")
                self.assertEqual(errors, [])
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_exact_historical_version_is_never_substituted(self):
        old = {**self.browser.transport.documents[-7], "ID": "OR:wt.doc.WTDocument:99",
               "VersionID": "VR:wt.doc.WTDocument:99", "Version": "A.2"}
        self.browser.transport.documents.append(old)
        targets = [{"number": "D200", "version": "A.1"}]
        result = self.ask_task(task_plan(targets), selections=targets)
        row = result["read_task"]["steps"][0]["rows"][0]
        self.assertEqual(row["result"]["version"], "A.1")
        self.assertEqual(row["result"]["object_id"], "OR:wt.doc.WTDocument:20")

    def test_group_scope_survives_clarification_and_old_history(self):
        route = plan_for("clarification", self.targets)
        route["clarification"] = "Would you like counts or lists?"
        with patch.object(self.model, "plan", return_value=route):
            result = self.workspace.ask(self.session["id"], "These seven documents.")
        self.assertEqual(self.browser.transport.calls, [])
        group = next(group for group in relation_groups(result).values() if group["count"] == 7)
        result["turns"].extend([{"status": "complete", "question": "Hello", "mode": "conversation",
                                "answer": answer_for({"sources": [], "required_document_ids": []})}
                               for _ in range(5)])
        self.workspace.store.save(result)
        result = self.ask_task(task_plan(scope="group", group_id=group["id"]),
                               question="Each of those seven. You decide the order.", selections=[])
        self.assertEqual(result["read_task"]["progress"]["succeeded"], 7)

    def test_metadata_batch_does_not_read_structure_or_originals(self):
        step = {**relation_step(), "tool": "metadata"}
        result = self.ask_task(task_plan(self.targets, [step]), mode="metadata")
        self.assertEqual(result["read_task"]["progress"]["succeeded"], 7)
        self.assertEqual(self.browser.tree_calls, 0)
        self.assertEqual(len(self.browser.transport.calls), 7)

    def test_reused_metadata_retains_each_documents_original_query_time(self):
        steps = [{**relation_step(), "tool": "metadata"},
                 {**relation_step("step_1"), "tool": "metadata"}]
        result = self.ask_task(task_plan(self.targets, steps))
        task = result["read_task"]
        self.assertEqual(task["status"], "complete")
        first = [row["result"]["queried_at"] for row in task["steps"][0]["rows"]]
        second = [row["result"]["queried_at"] for row in task["steps"][1]["rows"]]
        self.assertEqual(first, second)
        self.assertNotEqual(first[0], first[-1])
        self.assertEqual(len(self.browser.transport.calls), 7)

    def test_task_schema_is_sent_to_the_model_not_freeform_code(self):
        expected = task_plan(self.targets)
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(expected)}}],
        }).encode())
        client = ModelClient(ModelConfig("test-only", provider="openai", base_url="https://example.test/v1"))
        with patch("llm.build_opener", return_value=opener):
            result = client.plan_read_task("Count all seven.", {}, [], plan_for("tool_task", self.targets))
        self.assertEqual(result, expected)
        payload = json.loads(opener.open.call_args.args[0].data)
        self.assertEqual(payload["response_format"]["json_schema"]["name"], "wrs_read_task")
        create_task(result, plan_for("tool_task", self.targets), {}, None, BASE)

    def test_summary_stays_within_answer_context_limit_at_maximum_scope(self):
        targets = [{"number": f"D{index:02}" + "X" * 77, "version": "A" * 78 + ".1"} for index in range(12)]
        steps = [{**relation_step(), "tool": "metadata", "source": source}
                 for source in ("targets", "step_1", "step_2", "step_3")]
        task = create_task(task_plan(targets, steps), plan_for("tool_task", targets), {}, None, BASE)
        task.update(status="complete", error="", progress={})
        for step in task["steps"]:
            step.update(status="complete", rows=[{
                "target": target, "status": "succeeded",
                "result": {**target, "name": "N" * 12000, "state": "S" * 12000,
                           "last_modified": "L" * 12000, "queried_at": "2026-11-09T00:00:00+00:00"},
            } for target in targets])
        summary = task_summary(task)
        self.assertLess(len(json.dumps({"operation": "tool_task", "result": summary}, ensure_ascii=False)), 23000)
        self.assertEqual(len(summary["steps"][3]["rows"]), 12)

    def test_failed_planning_keeps_pending_scope_for_follow_up(self):
        result = self.ask_task(task_plan(self.targets[:1]))
        self.assertEqual(result["read_task_draft"]["targets"], self.targets)
        group = next(group for group in relation_groups(result).values() if group["count"] == 7)
        result = self.ask_task(task_plan(scope="group", group_id=group["id"]),
                               question="Do all of them. You decide the order.", selections=[])
        self.assertEqual(result["read_task"]["status"], "complete")
        self.assertNotIn("read_task_draft", result)


if __name__ == "__main__":
    unittest.main()
