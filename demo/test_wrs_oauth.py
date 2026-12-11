from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import LocalHandler, main
from chat import ChatService
from llm import ChatError, ModelConfig
from oauth_probe import BASE, Config
from test_chat import answer_for, mock_model_client
from test_oauth_probe import configuration
from test_wrs import FixtureTransport
from test_wrs_chat import fixture_plan
from wrs import MAX_FILE_BYTES, WrsClient
from wrs_chat import CachedClient, WrsConversation
from wrs_oauth import MAX_DATA_BYTES, MAX_DOWNLOAD_REDIRECTS, OAuthConnection

METADATA = b'''<edmx:Edmx xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx"
xmlns="http://docs.oasis-open.org/odata/ns/edm"><edmx:DataServices>
<Schema Namespace="Synthetic"><EntityContainer Name="Container">
<EntitySet Name="Documents" EntityType="Synthetic.Document"/>
</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>'''


def response(body: bytes, content_type: str = "application/json"):
    result = MagicMock()
    result.status = 200
    result.headers = Message()
    result.headers["Content-Type"] = content_type
    result.read.side_effect = io.BytesIO(body).read
    result.__enter__.return_value = result
    return result


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.from_values(configuration())
        self.application = MagicMock()
        self.application.get_accounts.return_value = [{"home_account_id": "synthetic-account"}]
        self.application.initiate_auth_code_flow.return_value = {
            "state": "synthetic-state", "auth_uri": self.config.authorization_url + "?state=synthetic-state",
        }
        self.application.acquire_token_by_auth_code_flow.return_value = {
            "access_token": "synthetic-access-token", "expires_in": 3600,
        }
        self.connection = OAuthConnection(self.config, self.application)
        self.opener = MagicMock()
        self.network = patch("wrs_oauth.build_opener", return_value=self.opener)
        self.network.start()
        self.addCleanup(self.network.stop)
        self.addCleanup(self.connection.close)

    def sign_in(self):
        self.connection.start()
        self.opener.open.return_value = response(METADATA, "application/xml")
        self.connection.finish({"state": "synthetic-state", "code": "synthetic-code"})

    def test_account_workspace_identity_is_stable_private_and_select_account_is_requested(self):
        first_uri = self.connection.start()
        first_workspace = self.connection.workspace_id
        self.assertIsNone(first_workspace)
        self.application.initiate_auth_code_flow.assert_called_with(
            scopes=[self.config.scope], redirect_uri=self.config.redirect_uri,
            response_mode="form_post", prompt="select_account",
        )
        self.opener.open.return_value = response(METADATA, "application/xml")
        self.connection.finish({"state": "synthetic-state", "code": "synthetic-code"})
        first_workspace = self.connection.workspace_id
        self.assertRegex(first_workspace, r"^[a-f0-9]{64}$")
        self.assertNotIn("synthetic-account", first_workspace)
        self.connection.start()
        self.opener.open.return_value = response(METADATA, "application/xml")
        self.connection.finish({"state": "synthetic-state", "code": "synthetic-code"})
        self.assertEqual(self.connection.workspace_id, first_workspace)

        self.application.get_accounts.return_value = [{"home_account_id": "another-synthetic-account"}]
        self.connection.start()
        self.assertNotEqual(self.connection.workspace_id, first_workspace)
        self.assertTrue(first_uri.startswith(self.config.authorization_url))

    def test_sign_in_verifies_docmgmt_not_ptc_and_does_not_expose_credentials(self):
        self.sign_in()
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, self.connection.api_root + "/$metadata")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + "synthetic-access-token")
        status = self.connection.status()
        self.assertTrue(status["authenticated"])
        self.assertEqual(status["connection_mode"], "oauth")
        self.assertNotIn("synthetic-access-token", json.dumps(status))
        self.assertNotIn("synthetic-test-secret", json.dumps(status))

    def test_no_sign_in_never_uses_browser_or_network(self):
        with self.assertRaisesRegex(ChatError, "Sign in"):
            self.connection.open()
        self.opener.open.assert_not_called()

    def test_silent_renewal_uses_the_signed_in_account(self):
        self.sign_in()
        self.connection._expires_at = time.monotonic() - 1
        self.application.acquire_token_silent_with_error.return_value = {
            "access_token": "synthetic-renewed-token", "expires_in": 3600,
        }
        self.opener.open.return_value = response(b'{"value":[]}')
        self.connection.request(self.connection.api_root + "/Documents", False)
        self.application.acquire_token_silent_with_error.assert_called_once_with(
            scopes=[self.config.scope], account={"home_account_id": "synthetic-account"},
        )
        self.assertEqual(
            self.opener.open.call_args.args[0].get_header("Authorization"), "Bearer " + "synthetic-renewed-token",
        )

    def test_interactive_renewal_error_requires_login_without_leaking_description(self):
        self.sign_in()
        self.connection._expires_at = 0
        self.application.acquire_token_silent_with_error.return_value = {
            "error": "interaction_required", "error_description": "AADSTS65001 private-value",
        }
        with self.assertRaisesRegex(ChatError, "AADSTS65001") as error:
            self.connection.open()
        self.assertNotIn("private-value", str(error.exception))
        self.assertFalse(self.connection.status()["connected"])

    def test_invalid_token_lifetimes_and_ambiguous_accounts_are_rejected(self):
        for lifetime in (None, True, 0, -1, "3600"):
            with self.subTest(lifetime=lifetime):
                self.connection.start()
                self.application.acquire_token_by_auth_code_flow.return_value = {
                    "access_token": "synthetic-access-token", "expires_in": lifetime,
                }
                with self.assertRaisesRegex(ChatError, "expiry"):
                    self.connection.finish({"state": "synthetic-state", "code": "synthetic-code"})
                self.assertFalse(self.connection.status()["connected"])
        self.application.get_accounts.return_value = []
        self.connection.start()
        with self.assertRaisesRegex(ChatError, "one cached user"):
            self.connection.finish({"state": "synthetic-state", "code": "synthetic-code"})

    def test_logout_clears_pending_flow_accounts_and_access(self):
        self.sign_in()
        self.connection.close()
        self.assertIsNone(self.connection.pending)
        self.assertFalse(self.connection.status()["connected"])
        self.application.remove_account.assert_called()
        with self.assertRaises(ChatError):
            self.connection.open()

    def test_docmgmt_failure_is_distinct_from_obtaining_a_token(self):
        self.connection.start()
        self.opener.open.side_effect = HTTPError(self.connection.api_root, 403, "Forbidden", Message(), None)
        with self.assertRaisesRegex(ChatError, "403"):
            self.connection.finish({"state": "synthetic-state", "code": "synthetic-code"})
        status = self.connection.status()
        self.assertTrue(status["token_acquired"])
        self.assertFalse(status["authenticated"])
        self.assertIn("403", status["connection_error"])

    def test_invalid_metadata_is_not_api_verification(self):
        for body in (b"<invalid/>", b"<broken", METADATA.replace(b'Name="Documents"', b'Name="Other"')):
            with self.subTest(body=body):
                self.connection.start()
                self.opener.open.return_value = response(body, "application/xml")
                with self.assertRaises(ChatError):
                    self.connection.finish({"state": "synthetic-state", "code": "synthetic-code"})
                self.assertFalse(self.connection.status()["authenticated"])

    def test_metadata_and_file_boundaries_are_enforced_exactly(self):
        self.sign_in()
        for binary, limit in ((False, MAX_DATA_BYTES), (True, MAX_FILE_BYTES)):
            with self.subTest(binary=binary):
                url = BASE + "/files/synthetic.docx" if binary else self.connection.api_root + "/Documents"
                body = b"x" * limit if binary else b'{"value":[]}' + b" " * (limit - 12)
                self.opener.open.return_value = response(body, "application/octet-stream" if binary else "application/json")
                result = self.connection.request(url, binary)
                if binary:
                    self.assertEqual(len(base64.b64decode(result["encoded"])), limit)
                else:
                    self.assertEqual(result["data"], {"value": []})
                self.opener.open.return_value = response(body + b"x", "application/octet-stream" if binary else "application/json")
                with self.assertRaisesRegex(ChatError, "read limit"):
                    self.connection.request(url, binary)

    def test_forbidden_urls_are_rejected_before_credentials_are_used(self):
        for url, binary in (
            ("https://other.invalid/file", True),
            ("http://windchilldev.seagate.com/Windchill/file", True),
            (BASE + "/../private", True),
            (BASE + "/%2e%2e/private", True),
            (BASE + "/oauth/servlet/odata/v5/DocMgmt/DeleteAll", False),
            (BASE + "/servlet/odata/v5/DocMgmt/Documents", False),
            (BASE + "/oauth/servlet/odata/v5/DocMgmt/Documents#private", False),
        ):
            with self.subTest(url=url), self.assertRaises(ChatError):
                self.connection.request(url, binary)
        self.opener.open.assert_not_called()

    def test_json_xml_and_binary_requests_preserve_transport_shapes(self):
        self.sign_in()
        for url, body, content_type, expected in (
            (self.connection.api_root + "/Documents", b'{"value":[]}', "application/json", "data"),
            (self.connection.structure_root + "/VR:wt.doc.WTDocument:1/ancestors", b"<structure/>", "application/xml", "text"),
            (BASE + "/files/synthetic.docx", b"synthetic-file", "application/octet-stream", "encoded"),
        ):
            self.opener.open.return_value = response(body, content_type)
            result = self.connection.request(url, expected == "encoded")
            self.assertIn(expected, result)
            self.assertEqual(self.opener.open.call_args.args[0].get_method(), "GET")

    def test_html_invalid_json_and_wrong_json_shape_are_explicit_errors(self):
        self.sign_in()
        for body, content_type in ((b"<html>login</html>", "text/html"), (b"{broken", "application/json"), (b"[]", "application/json")):
            self.opener.open.return_value = response(body, content_type)
            with self.assertRaises(ChatError):
                self.connection.request(self.connection.api_root + "/Documents", False)

    def test_api_redirect_is_not_followed_and_http_errors_stay_explicit(self):
        self.sign_in()
        for code in (302, 401, 403, 404, 500):
            with self.subTest(code=code):
                self.connection._needs_login = False
                self.opener.open.side_effect = HTTPError(
                    self.connection.api_root, code, "Synthetic", Message(), None,
                )
                self.opener.open.reset_mock()
                with self.assertRaises(ChatError):
                    self.connection.request(self.connection.api_root + "/Documents", False)
                self.opener.open.assert_called_once()

    def test_binary_redirects_are_bounded_and_never_forward_tokens_off_origin(self):
        self.sign_in()
        headers = Message()
        headers["Location"] = BASE + "/files/final.docx"
        self.opener.open.side_effect = [
            HTTPError(BASE + "/files/start", 302, "Synthetic", headers, None),
            response(b"synthetic-word", "application/octet-stream"),
        ]
        result = self.connection.request(BASE + "/files/start", True)
        self.assertEqual(base64.b64decode(result["encoded"]), b"synthetic-word")
        self.opener.open.reset_mock()
        headers.replace_header("Location", "https://other.invalid/private?token=synthetic-sensitive")
        self.opener.open.side_effect = HTTPError(BASE + "/files/start", 302, "Synthetic", headers, None)
        with self.assertRaises(ChatError) as error:
            self.connection.request(BASE + "/files/start", True)
        self.assertNotIn("synthetic-sensitive", str(error.exception))
        self.opener.open.assert_called_once()
        chain = []
        for index in range(MAX_DOWNLOAD_REDIRECTS + 1):
            headers = Message()
            headers["Location"] = BASE + f"/files/{index + 1}"
            chain.append(HTTPError(BASE + f"/files/{index}", 302, "Synthetic", headers, None))
        self.opener.open.side_effect = chain
        with self.assertRaisesRegex(ChatError, "five-redirect"):
            self.connection.request(BASE + "/files/0", True)

    def test_network_errors_do_not_echo_sensitive_urls(self):
        self.sign_in()
        self.opener.open.side_effect = URLError("https://private.invalid/?token=synthetic-sensitive")
        with self.assertRaises(ChatError) as error:
            self.connection.request(self.connection.api_root + "/Documents", False)
        self.assertNotIn("synthetic-sensitive", str(error.exception))

    def test_single_file_http_500_does_not_mark_authenticated_oauth_session_broken(self):
        self.sign_in()
        self.assertTrue(self.connection.status()["authenticated"])
        self.assertEqual(self.connection.status()["connection_error"], "")
        self.opener.open.side_effect = HTTPError(BASE + "/files/missing_vault_file", 500, "Internal Server Error", Message(), None)
        with self.assertRaisesRegex(ChatError, "HTTP 500"):
            self.connection.request(BASE + "/files/missing_vault_file", True)
        status = self.connection.status()
        self.assertTrue(status["connected"])
        self.assertTrue(status["authenticated"])
        self.assertEqual(status["connection_error"], "")

    def test_http_401_silently_refreshes_token_once_and_recovers_without_relogin(self):
        self.sign_in()
        self.opener.open.reset_mock()
        self.application.acquire_token_silent_with_error.return_value = {
            "access_token": "freshly-renewed-token",
            "expires_in": 3600,
        }
        self.opener.open.side_effect = [
            HTTPError(self.connection.api_root + "/Documents", 401, "Unauthorized", Message(), None),
            response(b'{"value":[{"Number":"81453343"}]}'),
        ]
        result = self.connection.request(self.connection.api_root + "/Documents", False)
        self.assertEqual(result["data"]["value"][0]["Number"], "81453343")
        self.assertEqual(self.opener.open.call_count, 2)
        self.assertEqual(
            self.opener.open.call_args.args[0].get_header("Authorization"),
            "Bearer freshly-renewed-token",
        )
        status = self.connection.status()
        self.assertTrue(status["connected"])
        self.assertTrue(status["authenticated"])
        self.assertEqual(status["connection_error"], "")

    def test_main_handler_login_callback_status_logout_and_origin_checks(self):
        class Handler(LocalHandler):
            oauth = self.connection
            conversation = MagicMock()
            bridge = None

        Handler.conversation.status.return_value = {"busy": False}
        Handler.conversation.store.case_id = "synthetic-case"
        Handler.conversation.workspace_ready = True
        Handler.conversation.workspace_case_id = "synthetic-case"
        Handler.conversation.require_account_workspace = True
        Handler.conversation.base = BASE
        def request(method, path, body=None, headers=None):
            handler = object.__new__(Handler)
            handler.server = SimpleNamespace(server_port=8501)
            handler.path = path
            handler.client_address = ("127.0.0.1", 12345)
            handler.headers = Message()
            handler.headers["Host"] = "localhost:8501"
            for name, value in (headers or {}).items():
                handler.headers[name] = value
            content = (body or "").encode()
            if body is not None:
                handler.headers["Content-Length"] = str(len(content))
            handler.rfile = io.BytesIO(content)
            handler.wfile = io.BytesIO()
            handler.connection = MagicMock()
            handler.send_response = MagicMock()
            result_headers = {}
            handler.send_header = lambda name, value: result_headers.update({name: value})
            handler.end_headers = MagicMock()
            if method == "POST":
                handler.do_POST()
            else:
                handler.do_GET()
            return handler.send_response.call_args.args[0], result_headers, handler.wfile.getvalue()

        with redirect_stderr(io.StringIO()) as logs:
            self.assertEqual(request("GET", "/login", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
            code, headers, _ = request("GET", "/login")
            self.assertEqual(code, 303)
            self.assertTrue(headers["Location"].startswith(self.config.authorization_url))
            self.opener.open.return_value = response(METADATA, "application/xml")
            body = urlencode({"state": "synthetic-state", "code": "synthetic-private-code"})
            code, headers, _ = request("POST", "/callback", body, {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "https://login.microsoftonline.com", "Sec-Fetch-Site": "cross-site",
            })
            self.assertEqual((code, headers["Location"]), (303, "/"))
            navigation = {
                "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document", "Origin": "https://login.microsoftonline.com",
            }
            with patch("http.server.SimpleHTTPRequestHandler.do_GET", lambda handler: handler.json_response({"shell": True})):
                self.assertEqual(request("GET", "/", headers=navigation)[0], 200)
                self.assertEqual(request("GET", "/index.html", headers=navigation)[0], 200)
                self.assertEqual(request("GET", "/", headers={**navigation, "Sec-Fetch-Dest": "iframe"})[0], 403)
                self.assertEqual(request("GET", "/", headers={**navigation, "Sec-Fetch-Mode": "cors"})[0], 403)
            self.assertEqual(request("GET", "/api/status", headers=navigation)[0], 403)
            self.assertEqual(request("POST", "/api/oauth/logout", "{}", {
                **navigation, "Content-Type": "application/json",
            })[0], 403)
            code, _, body = request("GET", "/api/status")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["acquisition"]["authenticated"])
            self.assertNotIn(b"synthetic-access-token", body)
            Handler.conversation.activate_workspace.assert_called_with(self.connection.workspace_id)
            Handler.conversation.status.return_value = {"busy": True}
            self.assertEqual(request("POST", "/api/oauth/logout", "{}", {"Content-Type": "application/json"})[0], 409)
            self.assertEqual(request("GET", "/login")[0], 409)
            self.assertTrue(self.connection.status()["connected"])
            Handler.conversation.status.return_value = {"busy": False}
            self.assertEqual(request("POST", "/api/oauth/logout", "{}", {"Content-Type": "application/json"})[0], 200)
            self.assertFalse(self.connection.status()["connected"])
            self.assertEqual(request("GET", "/api/sessions")[0], 401)
            Handler.conversation.deactivate_workspace.assert_called()
            self.assertNotIn("synthetic-private-code", logs.getvalue())

    def test_conversation_uses_oauth_endpoints_for_metadata_relations_and_files(self):
        self.sign_in()
        fixture = FixtureTransport()
        model = mock_model_client()
        model.config = ModelConfig("synthetic-model-only")
        model.plan.side_effect = fixture_plan
        model.complete.side_effect = lambda context, history, question: answer_for(context, model_response=True)

        def wire(request, **kwargs):
            url = request.full_url
            if url.endswith("/$metadata"):
                return response(METADATA, "application/xml")
            binary = request.get_header("Accept") == "application/octet-stream"
            result = fixture(url, binary)
            if binary:
                return response(base64.b64decode(result["encoded"]), "application/octet-stream")
            if "text" in result:
                return response(result["text"].encode(), "application/xml")
            return response(json.dumps(result["data"]).encode())

        self.opener.open.side_effect = wire
        with tempfile.TemporaryDirectory() as directory, patch("test_wrs.BASE", BASE):
            path = Path(directory)
            workspace = WrsConversation(
                BASE, path, lambda data: ChatService(data, path / "inner", model), lambda base: self.connection,
                api_root=self.connection.api_root, structure_root=self.connection.structure_root,
            )
            try:
                session = workspace.store.create()
                for question in ("比较 P100 的两个版本", "对 P100 的下游有什么影响？"):
                    with patch.object(model, "plan", return_value={
                        "mode": "change_summary" if "比较" in question else "impact_analysis",
                        "selections": [], "query": "temporary changes require review", "freshness": "reuse",
                        "clarification": "", "root": "P100", "direction": "downstream",
                    }):
                        result = workspace.ask(session["id"], question)
                    self.assertEqual(result["turns"][-1]["status"], "complete", result["turns"][-1].get("error"))
                self.assertTrue(any(binary for _, binary in fixture.calls))
                self.assertTrue(any("/oauth/servlet/rest/" in url for url, _ in fixture.calls))
                self.assertTrue(all("/oauth/servlet/odata/" in url for url, binary in fixture.calls if not binary and "/odata/" in url))
            finally:
                workspace.close()


class StartupTests(unittest.TestCase):
    def test_wrong_oauth_port_and_server_fail_before_identity_initialization(self):
        for arguments in (["--wrs-chat", "--port", "8767"], ["--wrs-chat", "--windchill-url", "https://other.seagate.com/Windchill"]):
            with self.subTest(arguments=arguments), patch("sys.argv", ["app.py", *arguments]), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error, patch("app.OAuthConnection") as constructor:
                    main()
                self.assertEqual(error.exception.code, 2)
                constructor.assert_not_called()

    def test_historical_fixtures_are_rejected_for_live_oauth(self):
        with patch("sys.argv", ["app.py", "--wrs-chat", "--historical-fixtures"]), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error, \
                patch("app.OAuthConnection") as constructor:
            main()
        self.assertEqual(error.exception.code, 2)
        constructor.assert_not_called()

    def test_oauth_main_binds_registered_port(self):
        with patch("sys.argv", ["app.py", "--wrs-chat"]), patch("app.Config.load"), patch("app.OAuthConnection") as oauth, patch("app.WrsConversation") as conversation, patch("app.ThreadingHTTPServer") as server:
            main()
        server.assert_called_once_with(("127.0.0.1", 8501), LocalHandler)
        conversation.assert_called_once()
        self.assertTrue(conversation.call_args.kwargs["require_account_workspace"])
        self.assertTrue(callable(conversation.call_args.kwargs["workspace_service_factory"]))
        oauth.return_value.close.assert_called()
        LocalHandler.oauth = None
        LocalHandler.conversation = None

    def test_explicit_api_roots_survive_cached_clients_and_reject_other_origins(self):
        root = BASE + "/oauth/servlet/odata/v4/DocMgmt"
        with tempfile.TemporaryDirectory() as directory:
            client = CachedClient(BASE, lambda url, binary: {}, Path(directory), api_root=root)
            self.assertEqual(client.api, root)
        for root in ("https://other.invalid/DocMgmt", BASE + "/oauth/servlet/odata/v5/PTC"):
            with self.assertRaises(ChatError):
                WrsClient(BASE, lambda url, binary: {}, api_root=root)


class OAuthUiTests(unittest.TestCase):
    def test_oauth_controls_errors_and_logout_in_browser_without_a_local_socket(self):
        from playwright.sync_api import expect, sync_playwright

        web = Path(__file__).parent / "web"
        signed_out = {
            "connection_mode": "oauth", "connected": False, "authenticated": False,
            "token_acquired": False, "connection_error": "", "verified_at": "",
        }
        status = {
            "ready": True, "case_ready": False, "case_id": "synthetic-ui-case",
            "chat_acquisition": True, "windchill_url": BASE, "model": "UI TEST ONLY",
            "acquisition": dict(signed_out),
        }
        logout_requests = []

        def route_request(route):
            path = urlsplit(route.request.url).path
            if path == "/api/status":
                route.fulfill(json=status)
            elif path == "/api/sessions":
                route.fulfill(json={"sessions": []})
            elif path == "/api/library":
                route.fulfill(json={"files": []})
            elif path == "/api/oauth/logout":
                logout_requests.append(route.request.post_data_json)
                status["acquisition"] = dict(signed_out)
                route.fulfill(json={"signed_out": True})
            else:
                filename = "index.html" if path == "/" else path.lstrip("/")
                if filename not in {"index.html", "app.js", "style.css", "favicon.svg"}:
                    self.fail(f"Unexpected synthetic UI request: {path}")
                mime = {
                    "index.html": "text/html", "app.js": "application/javascript",
                    "style.css": "text/css", "favicon.svg": "image/svg+xml",
                }[filename]
                route.fulfill(body=(web / filename).read_bytes(), content_type=mime)

        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="msedge", headless=True)
            try:
                page = browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.route("**/*", route_request)
                page.goto("http://oauth-ui.test/")
                expect(page.locator("#oauth-login")).to_be_visible()
                expect(page.locator("#windchill-status-text")).to_have_text("Windchill sign-in required")
                status["acquisition"].update(connected=True, authenticated=True, token_acquired=True)
                page.reload()
                expect(page.locator("#oauth-login")).to_be_hidden()
                expect(page.locator("#oauth-logout")).to_be_visible()
                expect(page.locator("#windchill-status-text")).to_have_text("Windchill OAuth connected")
                status["acquisition"].update(authenticated=False, connection_error="DocMgmt permission denied (HTTP 403).")
                page.reload()
                expect(page.locator("#oauth-message")).to_contain_text("HTTP 403")
                expect(page.locator("#oauth-login")).to_have_text("Sign in again")
                page.locator("#oauth-logout").click()
                expect(page.locator("#oauth-login")).to_have_text("Sign in with company account")
                expect(page.locator("#oauth-logout")).to_be_hidden()
                self.assertEqual(logout_requests, [{}])
                page.set_viewport_size({"width": 390, "height": 844})
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                self.assertEqual(errors, [])
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
