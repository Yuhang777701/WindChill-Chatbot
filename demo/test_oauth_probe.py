from __future__ import annotations

import json
import io
import sys
import time
import unittest
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from oauth_probe import (
    BASE, DEFAULT_API_ROOT, FLOW_SECONDS, MAX_API_BYTES, MAX_CALLBACK_BYTES, REDIRECT_URI,
    Config, MetadataPage, NoRedirect, OAuthProbe, ProbeError, ServicePage, handler_for, parse_callback,
    read_metadata, read_service_index, token_error,
)


def configuration() -> dict[str, str]:
    tenant = "11111111-1111-4111-8111-111111111111"
    return {
        "WINDCHILL_BASE_URL": BASE + "/",
        "WINDCHILL_OAUTH_CLIENT_ID": "22222222-2222-4222-8222-222222222222",
        "WINDCHILL_OAUTH_CLIENT_SECRET": "synthetic-test-secret",
        "WINDCHILL_OAUTH_AUTHORIZATION_URL": f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
        "WINDCHILL_OAUTH_TOKEN_URL": f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        "WINDCHILL_OAUTH_SCOPE": "api://synthetic-resource/WINDCHILL_READ",
        "WINDCHILL_OAUTH_REDIRECT_URI": REDIRECT_URI,
    }


class ConfigTests(unittest.TestCase):
    def test_confirmed_environment_and_callback(self):
        config = Config.from_values(configuration())
        self.assertEqual(config.api_root, DEFAULT_API_ROOT)
        self.assertEqual(config.redirect_uri, REDIRECT_URI)
        self.assertNotIn("synthetic-test-secret", repr(config))

    def test_other_servers_callbacks_or_identity_hosts_are_rejected(self):
        for key, value in (
            ("WINDCHILL_BASE_URL", "https://windchill13.seagate.com/Windchill/"),
            ("WINDCHILL_OAUTH_REDIRECT_URI", BASE + "/oauth2/callback"),
            ("WINDCHILL_OAUTH_AUTHORIZATION_URL", "https://other.invalid/authorize"),
            ("WINDCHILL_OAUTH_TOKEN_URL", "https://other.invalid/token"),
            ("WINDCHILL_OAUTH_CLIENT_SECRET", "******"),
            ("WINDCHILL_API_ROOT", "https://other.invalid/DocMgmt"),
        ):
            with self.subTest(key=key):
                values = configuration()
                values[key] = value
                with self.assertRaises(ProbeError):
                    Config.from_values(values)

    def test_explicit_oauth_api_root_is_allowed_without_automatic_fallback(self):
        values = configuration()
        values["WINDCHILL_API_ROOT"] = BASE + "/oauth/servlet/odata/v5/DocMgmt"
        self.assertEqual(Config.from_values(values).api_root, values["WINDCHILL_API_ROOT"])

    def test_wc_settings_use_delegated_scope_and_local_callback(self):
        old = configuration()
        values = {
            "WC_CLIENT_ID": old["WINDCHILL_OAUTH_CLIENT_ID"],
            "WC_CLIENT_SECRET": old["WINDCHILL_OAUTH_CLIENT_SECRET"],
            "WC_AUTHORIZE_URL": old["WINDCHILL_OAUTH_AUTHORIZATION_URL"],
            "WC_TOKEN_URL": old["WINDCHILL_OAUTH_TOKEN_URL"],
            "WC_SCOPE": "https://seagate.com/windchill/.default",
            "WC_DELEGATED_SCOPE": "https://seagate.com/windchill/WINDCHILL_READ",
            "WC_REDIRECT_URI": BASE + "/oauth2/callback",
            "WC_LOCAL_REDIRECT_URI": REDIRECT_URI,
            "WC_API_BASE_URL": BASE + "/oauth/servlet/odata/v4/PTC",
        }
        config = Config.from_values(values)
        self.assertEqual(config.scope, values["WC_DELEGATED_SCOPE"])
        self.assertEqual(config.redirect_uri, REDIRECT_URI)
        self.assertEqual(config.api_root, values["WC_API_BASE_URL"])

    def test_invalid_delegated_scopes_are_rejected(self):
        for scope in (
            "https://seagate.com/windchill/.default",
            "http://seagate.com/windchill/WINDCHILL_READ",
            "https://seagate.com/windchill/WINDCHILL_READ openid",
            "https://seagate.com/windchill/WINDCHILL_READ?extra=1",
        ):
            with self.subTest(scope=scope):
                values = configuration()
                values["WINDCHILL_OAUTH_SCOPE"] = scope
                with self.assertRaises(ProbeError):
                    Config.from_values(values)

    def test_conflicting_aliases_are_rejected_without_disclosing_values(self):
        values = configuration()
        values["WC_CLIENT_SECRET"] = "synthetic-other-secret"
        with self.assertRaisesRegex(ProbeError, "Conflicting configuration") as error:
            Config.from_values(values)
        self.assertNotIn("synthetic-test-secret", str(error.exception))
        self.assertNotIn("synthetic-other-secret", str(error.exception))

    def test_loader_accepts_supplied_credential_labels_without_changing_file(self):
        values = configuration()
        text = "\n".join(f"{key}={value}" for key, value in values.items())
        text = text.replace("WINDCHILL_OAUTH_CLIENT_ID=", "Client ID=")
        text = text.replace("WINDCHILL_OAUTH_CLIENT_SECRET=", "Client Secret=")
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env.oauth.local"
            path.write_text(text, encoding="utf-8-sig")
            with patch.dict("os.environ", {}, clear=True):
                config = Config.load(path)
            self.assertEqual(config.client_id, values["WINDCHILL_OAUTH_CLIENT_ID"])
            self.assertEqual(config.client_secret, values["WINDCHILL_OAUTH_CLIENT_SECRET"])
            self.assertEqual(path.read_text(encoding="utf-8-sig"), text)

    def test_environment_alias_overrides_file_value_in_either_direction(self):
        for file_key, environment_key in (
            ("WINDCHILL_OAUTH_SCOPE", "WC_DELEGATED_SCOPE"),
            ("WC_DELEGATED_SCOPE", "WINDCHILL_OAUTH_SCOPE"),
        ):
            with self.subTest(environment_key=environment_key), TemporaryDirectory() as directory:
                values = configuration()
                values[file_key] = values.pop("WINDCHILL_OAUTH_SCOPE")
                path = Path(directory) / ".env.oauth.local"
                path.write_text("\n".join(f"{key}={value}" for key, value in values.items()), encoding="utf-8")
                scope = "https://seagate.com/windchill/WINDCHILL_READ"
                with patch.dict("os.environ", {environment_key: scope}, clear=True):
                    self.assertEqual(Config.load(path).scope, scope)

    def test_blank_environment_credential_cannot_fall_back_to_file_secret(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env.oauth.local"
            path.write_text(
                "\n".join(f"{key}={value}" for key, value in configuration().items()), encoding="utf-8",
            )
            with patch.dict("os.environ", {"WC_CLIENT_SECRET": ""}, clear=True):
                with self.assertRaisesRegex(ProbeError, "Missing configuration: WINDCHILL_OAUTH_CLIENT_SECRET"):
                    Config.load(path)

    def test_reference_scope_and_server_callback_cannot_replace_delegated_settings(self):
        for required_key, reference_key, reference_value in (
            ("WINDCHILL_OAUTH_SCOPE", "WC_SCOPE", "https://seagate.com/windchill/.default"),
            ("WINDCHILL_OAUTH_REDIRECT_URI", "WC_REDIRECT_URI", BASE + "/oauth2/callback"),
        ):
            with self.subTest(required_key=required_key):
                values = configuration()
                values.pop(required_key)
                values[reference_key] = reference_value
                with self.assertRaisesRegex(ProbeError, "Missing configuration"):
                    Config.from_values(values)


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.from_values(configuration())
        self.application = MagicMock()
        self.application.initiate_auth_code_flow.return_value = {
            "state": "synthetic-state",
            "auth_uri": self.config.authorization_url + "?state=synthetic-state",
        }
        self.application.acquire_token_by_auth_code_flow.return_value = {"access_token": "synthetic-access-token"}
        self.probe = OAuthProbe(self.config, self.application)

    def test_login_uses_registered_callback_and_form_post(self):
        self.probe.start()
        self.application.initiate_auth_code_flow.assert_called_once_with(
            scopes=[self.config.scope], redirect_uri=REDIRECT_URI, response_mode="form_post",
        )

    def test_successful_callback_uses_access_token_and_keeps_only_metadata(self):
        self.probe.start()
        page = MetadataPage([], 0, False)
        with patch("oauth_probe.read_metadata", return_value=page) as read:
            self.probe.finish({"state": "synthetic-state", "code": "synthetic-code"})
        read.assert_called_once_with(self.config, "synthetic-access-token")
        self.assertTrue(self.probe.token_acquired)
        self.assertIs(self.probe.page, page)
        self.assertIsNone(self.probe.pending)
        self.assertNotIn("synthetic-access-token", self.probe.message)

    def test_ptc_callback_checks_service_root_without_requesting_documents(self):
        values = configuration()
        values["WINDCHILL_API_ROOT"] = BASE + "/oauth/servlet/odata/v4/PTC"
        probe = OAuthProbe(Config.from_values(values), self.application)
        probe.start()
        with patch("oauth_probe.read_service_index") as service, patch("oauth_probe.read_metadata") as metadata:
            probe.finish({"state": "synthetic-state", "code": "synthetic-code"})
        service.assert_called_once_with(probe.config, "synthetic-access-token")
        metadata.assert_not_called()
        self.assertTrue(probe.token_acquired)

    def test_bad_state_does_not_exchange_code_or_consume_valid_flow(self):
        self.probe.start()
        for state in ("wrong-state", "\u00e9"):
            with self.subTest(state=state):
                with self.assertRaisesRegex(ProbeError, "state validation"):
                    self.probe.finish({"state": state, "code": "synthetic-code"})
        self.application.acquire_token_by_auth_code_flow.assert_not_called()
        self.assertIsNotNone(self.probe.pending)

    def test_successful_callback_cannot_be_replayed(self):
        self.probe.start()
        response = {"state": "synthetic-state", "code": "synthetic-code"}
        with patch("oauth_probe.read_metadata", return_value=MetadataPage([], 0, False)):
            self.probe.finish(response)
            with self.assertRaisesRegex(ProbeError, "already used"):
                self.probe.finish(response)
        self.application.acquire_token_by_auth_code_flow.assert_called_once()

    def test_expired_flow_and_callback_replay_are_rejected(self):
        self.probe.start()
        self.probe.started_at = time.monotonic() - FLOW_SECONDS - 1
        with self.assertRaisesRegex(ProbeError, "expired"):
            self.probe.finish({"state": "synthetic-state"})
        with self.assertRaisesRegex(ProbeError, "No pending"):
            self.probe.finish({"state": "synthetic-state"})
        self.application.acquire_token_by_auth_code_flow.assert_not_called()

    def test_id_token_is_not_used_as_api_access_token(self):
        self.probe.start()
        self.application.acquire_token_by_auth_code_flow.return_value = {"id_token": "synthetic-id-token"}
        with patch("oauth_probe.read_metadata") as read:
            with self.assertRaisesRegex(ProbeError, "invalid_response"):
                self.probe.finish({"state": "synthetic-state", "code": "synthetic-code"})
            read.assert_not_called()
        self.assertFalse(self.probe.token_acquired)

    def test_authorization_error_does_not_attempt_token_exchange(self):
        self.probe.start()
        with self.assertRaisesRegex(ProbeError, "Authorization failed: invalid_resource"):
            self.probe.finish({
                "state": "synthetic-state", "error": "invalid_resource",
                "error_description": "AADSTS500011: synthetic-resource-not-found",
            })
        self.application.acquire_token_by_auth_code_flow.assert_not_called()
        self.assertFalse(self.probe.token_acquired)
        self.assertIsNone(self.probe.pending)

    def test_api_failure_is_distinct_from_token_exchange_success(self):
        self.probe.start()
        with patch("oauth_probe.read_metadata", side_effect=ProbeError("API returned HTTP 403.")):
            with self.assertRaisesRegex(ProbeError, "403"):
                self.probe.finish({"state": "synthetic-state", "code": "synthetic-code"})
        self.assertTrue(self.probe.token_acquired)
        self.assertIsNone(self.probe.page)

    def test_provider_error_description_is_not_echoed(self):
        result = {
            "error": "invalid_client",
            "error_description": "AADSTS7000215: synthetic-sensitive-value https://other.invalid/private",
        }
        message = token_error(result)
        self.assertIn("invalid_client", message)
        self.assertIn("AADSTS7000215", message)
        self.assertNotIn("synthetic-sensitive-value", message)
        self.assertNotIn("https://", message)


class CallbackTests(unittest.TestCase):
    def test_form_post_is_parsed(self):
        self.assertEqual(
            parse_callback(b"state=synthetic-state&code=a%2Bb", "application/x-www-form-urlencoded; charset=UTF-8"),
            {"state": "synthetic-state", "code": "a+b"},
        )

    def test_duplicate_oversized_and_wrong_content_type_are_rejected(self):
        for body, content_type in (
            (b"state=a&state=b", "application/x-www-form-urlencoded"),
            (b"x" * (MAX_CALLBACK_BYTES + 1), "application/x-www-form-urlencoded"),
            (b"{}", "application/json"),
        ):
            with self.subTest(content_type=content_type, length=len(body)):
                with self.assertRaises(ProbeError):
                    parse_callback(body, content_type)

    def test_invalid_host_error_does_not_disclose_existing_metadata(self):
        config = Config.from_values(configuration())
        probe = OAuthProbe(config, MagicMock())
        probe.page = MetadataPage([{"Number": "synthetic-private-document"}], 1, False)
        handler_type = handler_for(probe)
        handler = object.__new__(handler_type)
        handler.headers = Message()
        handler.headers["Host"] = "other.invalid:8501"
        handler.wfile = io.BytesIO()
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        with patch("builtins.print"):
            handler.do_GET()
        self.assertNotIn(b"synthetic-private-document", handler.wfile.getvalue())
        handler.send_response.assert_called_once_with(400)

    def test_page_displays_effective_scope_and_authority_without_secret(self):
        config = Config.from_values(configuration())
        probe = OAuthProbe(config, MagicMock())
        handler_type = handler_for(probe)
        handler = object.__new__(handler_type)
        handler.wfile = io.BytesIO()
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        handler.render()
        body = handler.wfile.getvalue().decode("utf-8")
        self.assertIn(config.scope, body)
        self.assertIn(config.authority, body)
        self.assertIn(REDIRECT_URI, body)
        self.assertNotIn("synthetic-test-secret", body)

    def test_ptc_page_does_not_claim_document_metadata_success(self):
        probe = OAuthProbe(Config.from_values(configuration()), MagicMock())
        probe.token_acquired = True
        probe.page = ServicePage([{"name": "<synthetic-entry>", "kind": "EntitySet", "url": "Test"}])
        handler = object.__new__(handler_for(probe))
        handler.wfile = io.BytesIO()
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        handler.render()
        body = handler.wfile.getvalue().decode("utf-8")
        self.assertIn("API JSON verified: yes", body)
        self.assertIn("Document metadata verified: no", body)
        self.assertIn("&lt;synthetic-entry&gt;", body)


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.from_values(configuration())
        self.document = {
            "ID": "OR:wt.doc.WTDocument:1", "VersionID": "VR:wt.doc.WTDocument:2",
            "Number": "ST1126-2", "Revision": "A", "Version": "A.1",
            "State": {"Display": "Released"},
        }
        self.opener = MagicMock()
        self.response = MagicMock()
        self.response.status = 200
        self.response.headers = Message()
        self.response.headers["Content-Type"] = "application/json; charset=utf-8"
        self.opener.open.return_value.__enter__.return_value = self.response

    def read(self, data: dict) -> MetadataPage:
        self.response.read.return_value = json.dumps(data).encode()
        with patch("oauth_probe.build_opener", return_value=self.opener):
            return read_metadata(self.config, "synthetic-access-token")

    def test_read_only_request_is_scoped_and_uses_bearer_header(self):
        page = self.read({"value": [self.document], "@odata.count": 1})
        request = self.opener.open.call_args.args[0]
        self.assertEqual(urlsplit(request.full_url).netloc, "windchilldev.seagate.com")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(parse_qs(urlsplit(request.full_url).query)["$filter"], ["Number eq 'ST1126-2'"])
        self.assertEqual(request.get_header("Authorization"), "Bearer synthetic-access-token")
        self.assertNotIn("synthetic-access-token", request.full_url)
        self.assertEqual(page.rows[0]["Version"], "A.1")

    def test_more_pages_are_reported_not_claimed_complete(self):
        page = self.read({"value": [self.document], "@odata.count": 2, "@odata.nextLink": "Documents?$skip=1"})
        self.assertTrue(page.has_more)
        self.assertEqual(page.count, 2)

    def test_service_index_uses_exact_configured_root_and_never_follows_entry_urls(self):
        values = configuration()
        values["WC_API_BASE_URL"] = BASE + "/oauth/servlet/odata/v4/PTC"
        config = Config.from_values(values)
        entry = {"name": "Synthetic", "kind": "EntitySet", "url": "https://other.invalid/private"}
        self.response.read.return_value = json.dumps({"value": [entry]}).encode()
        with patch("oauth_probe.build_opener", return_value=self.opener):
            page = read_service_index(config, "synthetic-access-token")
        self.assertEqual(page.entries, [entry])
        self.opener.open.assert_called_once()
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, config.api_root + "/")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + "synthetic-access-token")

    def test_document_rows_and_invalid_entries_are_not_service_index_success(self):
        for data in (
            {"value": [self.document]},
            {"value": [{"name": "Synthetic", "kind": "EntitySet", "url": None}]},
            {"value": ["Synthetic"]},
        ):
            with self.subTest(data=data):
                self.response.read.return_value = json.dumps(data).encode()
                with patch("oauth_probe.build_opener", return_value=self.opener):
                    with self.assertRaisesRegex(ProbeError, "service index"):
                        read_service_index(self.config, "synthetic-access-token")

    def test_incomplete_count_missing_version_and_invalid_shape_are_errors(self):
        for data in (
            {"value": [self.document], "@odata.count": 2},
            {"value": [{**self.document, "VersionID": None}]},
            {"value": "not a collection"},
            {"value": [], "@odata.count": True},
        ):
            with self.subTest(data=data):
                with self.assertRaises(ProbeError):
                    self.read(data)

    def test_html_and_oversized_responses_are_rejected(self):
        self.response.read.return_value = b"x" * (MAX_API_BYTES + 1)
        with patch("oauth_probe.build_opener", return_value=self.opener):
            with self.assertRaisesRegex(ProbeError, "2 MiB"):
                read_metadata(self.config, "synthetic-access-token")
        self.response.headers.replace_header("Content-Type", "text/html")
        with patch("oauth_probe.build_opener", return_value=self.opener):
            with self.assertRaisesRegex(ProbeError, "sign-in page"):
                read_metadata(self.config, "synthetic-access-token")

    def test_redirect_is_an_error_and_never_followed(self):
        self.opener.open.side_effect = HTTPError(self.config.api_root, 302, "Found", Message(), None)
        with patch("oauth_probe.build_opener", return_value=self.opener):
            with self.assertRaisesRegex(ProbeError, "will not follow redirects"):
                read_metadata(self.config, "synthetic-access-token")
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "Found", Message(), "https://other.invalid"))


if __name__ == "__main__":
    unittest.main()
