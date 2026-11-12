from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import LocalHandler
from llm import ChatError
from test_wrs import BASE, FixtureTransport
from wrs_bridge import BrowserBridge, bridge_script


class BridgeTests(unittest.TestCase):
    def test_sample_classification_is_gated_by_both_hashes_and_revisions(self):
        from analysis import VERIFIED_PARENT_HASHES, verified_parent_sample

        old = {"number": "ST1126-2", "revision": "AC", "sha256": VERIFIED_PARENT_HASHES[0]}
        new = {"number": "ST1126-2", "revision": "AD", "sha256": VERIFIED_PARENT_HASHES[1]}
        self.assertTrue(verified_parent_sample(old, new))
        self.assertFalse(verified_parent_sample(old, {**new, "sha256": "changed"}))
        self.assertFalse(verified_parent_sample(old, {**new, "revision": "AE"}))
        self.assertFalse(verified_parent_sample(new, old))

    def test_real_model_transport_binds_wrs_evidence_without_network(self):
        from chat import ChatService, bind_comparison_sources, validate_answer
        from llm import ModelClient, ModelConfig
        from test_chat import answer_for
        from wrs import WrsClient, prepare_case

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            data = prepare_case(WrsClient(BASE, FixtureTransport()), folder, {
                "number": "P100", "old_version": "A.1", "new_version": "B.1",
                "children": [{"number": "D100", "version": "C.1"}],
            }, lambda message: None)
            service = ChatService(data, folder / "sessions", None)
            client = ModelClient(ModelConfig("synthetic-only"))
            for mode in ("change_summary", "impact_analysis"):
                with self.subTest(mode=mode):
                    context = service.index.context("Compare all changes and downstream", "", "", mode, "")
                    context.update(answer_language="Chinese", strict_comparison_coverage=True, bind_impact_citations=True)
                    wire = answer_for(context, model_response=True)
                    if mode == "change_summary":
                        coverage = {}
                        for index, group in enumerate(wire["change_groups"], 1):
                            for identity in group.pop("change_ids"):
                                coverage[identity] = str(index)
                        wire["coverage"] = coverage
                    else:
                        for document in wire["documents"]:
                            for impact in document["potential_impacts"]:
                                del impact["citations"]
                    with patch.object(client, "_completion", return_value=wire) as request:
                        answer = client.complete(context, [], "请分析")
                    prompt = request.call_args.args[0][0]["content"]
                    self.assertIn("Chinese", prompt)
                    if mode == "change_summary":
                        answer = bind_comparison_sources(answer, context)
                    validate_answer(answer, context)

    def test_impact_binding_uses_only_the_selected_change_document_mapping(self):
        from llm import bind_impact_sources

        context = {
            "changes": [{"id": "CHG-1", "old_sources": ["old:1"], "new_sources": ["new:1"]}],
            "change_evidence": [
                {"change_id": "CHG-1", "document_id": "D1", "source_ids": ["D1:1"]},
                {"change_id": "CHG-1", "document_id": "D2", "source_ids": ["D2:1"]},
            ],
        }
        answer = {"documents": [{"document_id": "D1", "potential_impacts": [{"change_id": "CHG-1"}]}]}
        result = bind_impact_sources(answer, context)
        self.assertEqual(result["documents"][0]["potential_impacts"][0]["citations"], ["old:1", "new:1", "D1:1"])
        with self.assertRaises(ChatError):
            bind_impact_sources({"documents": [{"document_id": "missing", "potential_impacts": [{"change_id": "CHG-1"}]}]}, context)
        with self.assertRaises(ChatError):
            bind_impact_sources(result, context)

    def test_complete_comparison_schema_and_binding_require_every_change(self):
        from llm import bind_comparison_coverage, comparison_coverage_schema

        context = {"mode": "change_summary", "changes": [
            {"id": f"CHG-{index}", "kind": "substantive"} for index in range(1, 25)
        ]}
        schema = comparison_coverage_schema(context)
        self.assertEqual(len(schema["properties"]["coverage"]["required"]), 24)
        response = {
            "coverage": {change["id"]: "1" if index < 12 else "2" for index, change in enumerate(context["changes"])},
            "change_groups": [{"title": "First theme"}, {"title": "Second theme"}],
        }
        result = bind_comparison_coverage(response, context)
        self.assertEqual(sum(len(group["change_ids"]) for group in result["change_groups"]), 24)
        with self.assertRaises(ChatError):
            bind_comparison_coverage({**response, "coverage": {"CHG-1": "1"}}, context)
        with self.assertRaises(ChatError):
            bind_comparison_coverage({**response, "coverage": {**response["coverage"], "CHG-1": "6"}}, context)

    def test_unconnected_page_never_launches_a_browser(self):
        bridge = BrowserBridge(BASE)
        with self.assertRaisesRegex(ChatError, "will not launch Edge"):
            bridge.open()

    def test_reconnect_replaces_the_old_page_token(self):
        bridge = BrowserBridge(BASE)
        try:
            old_token = bridge.connect()["token"]
            new_token = bridge.connect()["token"]
            self.assertNotEqual(old_token, new_token)
            with self.assertRaisesRegex(ChatError, "expired"):
                bridge.authorize(old_token)
            bridge.authorize(new_token)
        finally:
            bridge.close()

    def test_transport_is_not_authenticated_until_check_job_returns(self):
        bridge = BrowserBridge(BASE)
        bridge.connect()
        self.assertTrue(bridge.status()["connected"])
        self.assertFalse(bridge.status()["authenticated"])
        bridge.job = {"id": "check-1", "operation": "check"}
        bridge.submit({"id": "check-1", "result": {"authenticated": True}})
        self.assertTrue(bridge.status()["authenticated"])
        self.assertTrue(bridge.status()["verified_at"])
        bridge.job = None
        bridge.connect()
        self.assertFalse(bridge.status()["authenticated"])
        self.assertEqual(bridge.status()["verified_at"], "")

    def test_old_pending_poll_cannot_read_new_connection_jobs(self):
        bridge = BrowserBridge(BASE)
        old_token = bridge.connect()["token"]

        def reconnect(_timeout):
            bridge.connect()
            bridge.job = {"id": "new-connection-job", "operation": "check"}

        with patch.object(bridge.ready, "wait", side_effect=reconnect):
            with self.assertRaisesRegex(ChatError, "expired"):
                bridge.poll(wait=True, token=old_token)
        self.assertNotIn("delivered", bridge.job)

    def test_reconnect_does_not_replace_a_running_read(self):
        bridge = BrowserBridge(BASE)
        token = bridge.connect()["token"]
        bridge.job = {"id": "active-read", "operation": "fetch"}
        with self.assertRaisesRegex(ChatError, "in progress"):
            bridge.connect()
        bridge.authorize(token)

    def test_verification_distinguishes_login_from_permission_errors(self):
        bridge = BrowserBridge(BASE)
        for result, code in (
            ({"error": "SSO required", "needs_login": True}, 401),
            ({"error": "WRS permission denied", "forbidden": True}, 403),
            ({"error": "Network unavailable"}, 502),
        ):
            with self.subTest(result=result), patch.object(bridge, "call", return_value=result):
                with self.assertRaises(ChatError) as raised:
                    bridge.check()
                self.assertEqual(raised.exception.status, code)
                self.assertFalse(bridge.status()["authenticated"])

    def test_read_job_requires_matching_result_and_capability(self):
        bridge = BrowserBridge(BASE)
        secret = bridge.connect()["token"]
        with self.assertRaises(ChatError):
            bridge.authorize("not-the-connection-token")
        answer = []
        worker = threading.Thread(target=lambda: answer.append(bridge.request(BASE + "/servlet/odata/v5/DocMgmt/Documents", False)))
        worker.start()
        try:
            deadline = time.monotonic() + 5
            job = None
            while job is None and time.monotonic() < deadline:
                bridge.authorize(secret)
                job = bridge.poll()["job"]
                time.sleep(0.01)
            self.assertIsNotNone(job)
            with self.assertRaises(ChatError):
                bridge.submit({"id": "wrong", "result": {}})
            self.assertIsNone(bridge.poll()["job"])
            bridge.submit({"id": job["id"], "result": {"data": {"value": []}}})
            worker.join(timeout=5)
            self.assertEqual(answer, [{"data": {"value": []}}])
        finally:
            bridge.close()
            worker.join(timeout=5)

    def test_cors_is_limited_to_bridge_and_exact_windchill_origin(self):
        bridge = BrowserBridge(BASE)

        class Handler(LocalHandler):
            pass

        Handler.bridge = bridge
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                req = Request(url + "/api/browser/connect", data=b"{}", headers={
                    "Origin": bridge.origin, "Content-Type": "application/json",
                })
                with urlopen(req) as response:
                    self.assertEqual(response.headers["Access-Control-Allow-Origin"], bridge.origin)
                    secret = json.load(response)["token"]
                for origin, path in (("https://untrusted.example", "/api/browser/poll"), (bridge.origin, "/api/sessions")):
                    with self.subTest(origin=origin, path=path), self.assertRaises(HTTPError) as error:
                        urlopen(Request(url + path, headers={"Origin": origin}))
                    self.assertEqual(error.exception.code, 403)
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(url + "/api/browser/poll", data=b"{}", headers={
                        "Origin": bridge.origin, "Content-Type": "application/json",
                    }))
                self.assertEqual(error.exception.code, 401)
                with urlopen(Request(url + "/api/browser/poll", data=b"{}", headers={
                    "Origin": bridge.origin, "Content-Type": "application/json", "Authorization": "Bearer " + secret,
                })) as response:
                    self.assertEqual(json.load(response), {"job": None})
                with urlopen(Request(url + "/api/browser/poll", method="OPTIONS", headers={"Origin": bridge.origin})) as response:
                    self.assertEqual(response.status, 204)
                self.assertNotIn(secret, bridge_script(BASE, server.server_port))
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_connector_has_api_paths_and_no_dom_tree_reader(self):
        script = bridge_script(BASE, 8767)
        self.assertIn("application/xml", script)
        self.assertIn("ancestors|descendants", script)
        self.assertIn("/servlet/odata/v5/DocMgmt/$metadata", script)
        self.assertNotIn("Document Tree", script)
        self.assertNotIn("whereUsed.view", script)
        self.assertNotIn("__TREE_READ__", script)


if __name__ == "__main__":
    unittest.main()
