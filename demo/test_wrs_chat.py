from __future__ import annotations

import json
import io
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import LocalHandler
from chat import ChatService
from llm import ChatError, ModelConfig, ModelClient
from test_chat import answer_for, mock_model_client
from test_wrs import BASE, FixtureTransport
from wrs import WrsClient, latest_major_pair
from wrs_chat import NUMBER, TREE_READ, WrsConversation, tree_selection, validate_wrs_plan


def plan_for(mode, selections=(), query="temporary changes require review", freshness="reuse"):
    return {"mode": mode, "selections": list(selections), "query": query,
            "freshness": freshness, "clarification": ""}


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

    def test_tree_rejects_wrong_root_ambiguous_versions_and_partial_results(self):
        root = {"level": 0, "number": NUMBER, "versions": []}
        child = {"level": 1, "number": "D100", "versions": ["C.1"]}
        self.assertEqual(tree_selection({"total": 2, "nodes": [root, child]}, NUMBER), [{"number": "D100", "version": "C.1"}])
        for raw in (
            {"total": 3, "nodes": [root, child]},
            {"total": 2, "nodes": [{**root, "number": "WRONG"}, child]},
            {"total": 2, "nodes": [root, {**child, "versions": ["C.1", "D.1"]}]},
            {"total": 2, "nodes": [root, {**child, "level": 2}]},
        ):
            with self.subTest(raw=raw), self.assertRaises(ChatError):
                tree_selection(raw, NUMBER)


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
        return self.transport(url, binary)

    def tree(self, document):
        self.tree_calls += 1
        if self.tree_error:
            raise ChatError("Tree unavailable", 502)
        return {
            "source": "authenticated_document_tree_ui", "view": "Latest", "scope": "direct_children",
            "root_id": document["ID"], "root_number": NUMBER,
            "children": [{"number": "D100", "version": "C.1"}],
        }

    def close(self):
        pass


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.browser = FakeBrowser(BASE)
        self.model = mock_model_client()
        self.model.config = ModelConfig("synthetic-test-only")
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

    def test_greeting_needs_no_windchill_or_sources(self):
        self.browser.authenticated = False
        result = self.ask_planned("你好", plan_for("conversation", query="Hello"))
        self.assertEqual(result["turns"][-1]["mode"], "conversation")
        self.assertFalse(self.browser.transport.calls)
        self.assertEqual(self.browser.tree_calls, 0)
        self.assertIsNone(self.workspace.snapshot(self.session["id"]))
        context = self.model.complete.call_args.args[0]
        self.assertEqual(context["sources"], [])

    def test_count_list_and_metadata_work_with_one_major_and_zero_downloads(self):
        self.browser.transport.documents = self.browser.transport.documents[1:]
        result = self.ask_planned("下游有几个文件", plan_for("tree_count"))
        self.assertIn("直接下游数量：1", result["turns"][-1]["answer"]["summary"])
        result = self.ask_planned("分别是哪几个", plan_for("tree_list"))
        self.assertIn("D100 · C.1", result["turns"][-1]["answer"]["summary"])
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
        original_tree = self.browser.tree
        def updated_tree(document):
            return {**original_tree(document), "children": [{"number": "D100", "version": "C.2"}]}
        with patch.object(self.browser, "tree", side_effect=updated_tree):
            refreshed = self.ask_planned("刷新 D100", plan_for("document_qa", selection, freshness="refresh"))
        self.assertEqual(refreshed["turns"][-1]["status"], "complete")
        self.assertNotEqual(old_snapshot, refreshed["turns"][-1]["snapshot_id"])
        self.assertEqual(self.workspace.snapshot(self.session["id"], old_snapshot)["children"][0]["provenance"]["version"], "C.1")
        self.assertEqual(self.workspace.snapshot(self.session["id"])["children"][0]["provenance"]["version"], "C.2")

    def test_no_retrieved_evidence_and_missing_reference_do_not_make_impact_cards(self):
        selection = [{"number": "D100", "version": ""}]
        result = self.ask_planned("未知规则", plan_for("document_qa", selection, query="unfindablexyz nonexistentxyz"))
        self.assertEqual(result["turns"][-1]["sources"], [])
        self.assertEqual(result["turns"][-1]["answer"]["documents"], [])
        result = self.ask_planned("获取引用的指令", plan_for("document_qa", [{"number": "D2000034047", "version": ""}]))
        self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertIn("不在本次 Document Tree", result["turns"][-1]["error"])

    def test_unknown_child_and_requested_version_never_substituted(self):
        for selection in ({"number": "D999", "version": ""}, {"number": "D100", "version": "Z.2"}):
            result = self.ask_planned("查询指定文件", plan_for("document_qa", [selection]))
            self.assertEqual(result["turns"][-1]["status"], "error")
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))

    def test_router_cannot_inject_urls_unknown_fields_or_conversation_reads(self):
        invalid = [
            {**plan_for("conversation"), "url": "https://example.test"},
            plan_for("metadata", [{"number": "https://example.test", "version": ""}]),
            plan_for("conversation", [{"number": NUMBER, "version": ""}]),
            plan_for("follow_up", freshness="refresh"),
        ]
        for plan in invalid:
            with self.subTest(plan=plan), self.assertRaises(ChatError):
                validate_wrs_plan(plan)
        self.assertFalse(self.browser.transport.calls)

    def test_zero_direct_children_is_a_count_not_an_impact_clearance(self):
        with patch.object(self.browser, "tree", return_value={
            "source": "authenticated_document_tree_ui", "view": "Latest", "scope": "direct_children",
            "root_id": "OR:wt.doc.WTDocument:2", "root_number": NUMBER, "children": [],
        }):
            result = self.ask_planned("下游数量", plan_for("tree_count"))
        self.assertIn("直接下游数量：0", result["turns"][-1]["answer"]["summary"])
        result = self.ask("对下游有什么影响？")
        self.assertEqual(result["turns"][-1]["status"], "error")

    def test_three_questions_download_on_demand_reuse_parents_and_persist_context(self):
        first = self.ask("ST1126-2 最近有没有更新？")
        self.assertEqual(first["turns"][-1]["mode"], "version_check")
        self.assertFalse(any(binary for _, binary in self.browser.transport.calls))
        self.model.complete.assert_not_called()
        self.ask("新版本和旧版本发生了什么改变？")
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 2)
        self.assertEqual(self.browser.tree_calls, 0)
        last = self.ask("对下游有什么影响？")
        self.assertEqual([turn["mode"] for turn in last["turns"]], ["version_check", "change_summary", "impact_analysis"])
        self.assertEqual(sum(binary for _, binary in self.browser.transport.calls), 3)
        self.assertEqual(self.browser.tree_calls, 1)
        data = self.workspace.snapshot(self.session["id"])
        self.assertEqual(len(data["children"]), 1)
        self.assertEqual(data["scenario"]["document_tree"]["view"], "Latest")
        self.assertIn("Document Tree", data["scenario"]["relationship_source"])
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
        self.assertIn("登录", failed["turns"][-1]["error"])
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

    def test_real_browser_original_ui_three_turns_and_tree_reader(self):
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
                self.assertEqual(errors, [])
                page.reload()
                expect(page.locator(".answer-body")).to_have_count(3)
                page.locator(".citation").first.click()
                expect(page.locator("#source-dialog")).to_be_visible()
                tree_page = browser.new_page()
                tree_page.set_content("""
                  <div id="table__whereUsed.view_TABLE"><input type="text" value="Latest">
                    <div class="x-grid3-row ux-maximgb-tg-level-0"><div class="x-grid3-col-number">ST1126-2</div></div>
                    <div class="x-grid3-row ux-maximgb-tg-level-1"><div class="x-grid3-col-number">D100</div>
                      <div class="x-grid3-col-groupedVersions"><a>C.1</a></div></div>
                  </div><script>window.Ext={getCmp:()=>({getStore:()=>({getCount:()=>2,getTotalCount:()=>2})})};</script>
                """)
                self.assertEqual(tree_selection(tree_page.evaluate(TREE_READ), NUMBER), [{"number": "D100", "version": "C.1"}])
                tree_page.locator("input").fill("All")
                self.assertIn("Latest", tree_page.evaluate(TREE_READ)["error"])
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
