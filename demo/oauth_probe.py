from __future__ import annotations

import argparse
import html
import json
import os
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import msal
from dotenv import dotenv_values
from requests.exceptions import RequestException

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://windchilldev.seagate.com/Windchill"
REDIRECT_URI = "http://localhost:8501/callback"
DEFAULT_API_ROOT = BASE + "/servlet/odata/v5/DocMgmt"
PTC_API_ROOT = BASE + "/oauth/servlet/odata/v4/PTC"
FLOW_SECONDS = 600
MAX_CALLBACK_BYTES = 16 * 1024
MAX_API_BYTES = 2 * 1024 * 1024
CONFIG_ALIASES = {
    "WINDCHILL_BASE_URL": ("WC_BASE_URL",),
    "WINDCHILL_OAUTH_CLIENT_ID": ("WC_CLIENT_ID",),
    "WINDCHILL_OAUTH_CLIENT_SECRET": ("WC_CLIENT_SECRET",),
    "WINDCHILL_OAUTH_AUTHORIZATION_URL": ("WC_AUTHORIZE_URL",),
    "WINDCHILL_OAUTH_TOKEN_URL": ("WC_TOKEN_URL",),
    "WINDCHILL_OAUTH_SCOPE": ("WC_DELEGATED_SCOPE",),
    "WINDCHILL_OAUTH_REDIRECT_URI": ("WC_LOCAL_REDIRECT_URI",),
    "WINDCHILL_API_ROOT": ("WC_API_BASE_URL",),
}
CONFIG_KEYS = tuple(key for name, aliases in CONFIG_ALIASES.items() for key in (name, *aliases))


class ProbeError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    client_id: str
    client_secret: str = field(repr=False)
    authority: str
    authorization_url: str
    scope: str
    api_root: str
    redirect_uri: str = REDIRECT_URI

    @classmethod
    def from_values(cls, values: dict[str, str | None]) -> Config:
        normalized: dict[str, str] = {}
        for name, aliases in CONFIG_ALIASES.items():
            supplied = {
                key: value for key in (name, *aliases)
                if isinstance(value := values.get(key), str) and value.strip()
            }
            if len(set(supplied.values())) > 1:
                raise ProbeError(f"Conflicting configuration for {name}: {', '.join(supplied)}.")
            if supplied:
                normalized[name] = next(iter(supplied.values()))

        def required(name: str) -> str:
            value = normalized.get(name)
            if value is None:
                raise ProbeError(f"Missing configuration: {name} (or {CONFIG_ALIASES[name][0]}).")
            return value

        base = normalized.get("WINDCHILL_BASE_URL", BASE).rstrip("/")
        if base != BASE:
            raise ProbeError("This probe only supports the approved windchilldev environment.")
        if required("WINDCHILL_OAUTH_REDIRECT_URI") != REDIRECT_URI:
            raise ProbeError("The registered application redirect URI must be http://localhost:8501/callback.")
        client_id = required("WINDCHILL_OAUTH_CLIENT_ID")
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", client_id):
            raise ProbeError("Client ID must be an application UUID.")
        secret = required("WINDCHILL_OAUTH_CLIENT_SECRET")
        if set(secret) == {"*"}:
            raise ProbeError("The local Client Secret is a placeholder, not a usable credential.")
        authorization = required("WINDCHILL_OAUTH_AUTHORIZATION_URL")
        parsed = urlsplit(authorization)
        match = re.fullmatch(r"/([0-9a-fA-F-]{36})/oauth2/v2\.0/authorize", parsed.path)
        if (
            parsed.scheme != "https" or parsed.netloc != "login.microsoftonline.com"
            or parsed.query or parsed.fragment or not match
        ):
            raise ProbeError("Use the supplied HTTPS Microsoft tenant authorization endpoint.")
        authority = f"https://login.microsoftonline.com/{match[1]}"
        if required("WINDCHILL_OAUTH_TOKEN_URL") != authority + "/oauth2/v2.0/token":
            raise ProbeError("Authorization and token endpoints must use the same tenant.")
        scope = required("WINDCHILL_OAUTH_SCOPE")
        if not re.fullmatch(r"(?:api|https)://[^\s?#]+/WINDCHILL_READ", scope):
            raise ProbeError("Use the supplied full api:// or https:// delegated WINDCHILL_READ scope, not .default.")
        api_root = normalized.get("WINDCHILL_API_ROOT", DEFAULT_API_ROOT)
        if api_root not in {
            DEFAULT_API_ROOT,
            BASE + "/oauth/servlet/odata/v5/DocMgmt",
            PTC_API_ROOT,
        }:
            raise ProbeError("API root must be a permitted DocMgmt v5 or OAuth PTC v4 path on windchilldev.")
        return cls(client_id, secret, authority, authorization, scope, api_root)

    @classmethod
    def load(cls, path: Path) -> Config:
        if not path.is_file():
            raise ProbeError("Local configuration file was not found. Use --config to select it.")
        try:
            content = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            raise ProbeError("Unable to read the local UTF-8 configuration file.") from None
        for label, key in (("Client ID", "WC_CLIENT_ID"), ("Client Secret", "WC_CLIENT_SECRET")):
            content = re.sub(rf"(?m)^([ \t]*){label}[ \t]*=", rf"\1{key}=", content)
        values = dict(dotenv_values(stream=StringIO(content), interpolate=False))
        for name, aliases in CONFIG_ALIASES.items():
            keys = (name, *aliases)
            overrides = {key: os.environ[key] for key in keys if key in os.environ}
            if overrides:
                for key in keys:
                    values.pop(key, None)
                values.update(overrides)
        return cls.from_values(values)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl) -> None:
        return None


@dataclass(frozen=True)
class MetadataPage:
    rows: list[dict[str, str]]
    count: int | None
    has_more: bool


@dataclass(frozen=True)
class ServicePage:
    entries: list[dict[str, str]]


def _read_api_json(url: str, access_token: str) -> dict:
    request = Request(url, headers={
        "Accept": "application/json",
        "Authorization": "Bearer " + access_token,
    })
    try:
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            if response.status != 200 or response.headers.get_content_type() != "application/json":
                raise ProbeError("API did not return HTTP 200 JSON. A sign-in page is not API success.")
            body = response.read(MAX_API_BYTES + 1)
    except HTTPError as error:
        error.close()
        if 300 <= error.code < 400:
            raise ProbeError(
                f"API returned HTTP {error.code}, a redirect. Confirm the approved OAuth API path; "
                "the probe will not follow redirects or forward the token."
            ) from None
        raise ProbeError(f"API returned HTTP {error.code}. Check token audience, permissions and API path.") from None
    except (URLError, TimeoutError, OSError):
        raise ProbeError("API connection failed. Check the company network, proxy and trusted TLS certificates.") from None
    if len(body) > MAX_API_BYTES:
        raise ProbeError("API response exceeds the 2 MiB probe limit.")
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        raise ProbeError("API returned invalid JSON.") from None
    if not isinstance(data, dict) or not isinstance(data.get("value"), list):
        raise ProbeError("API JSON is not an OData collection or service index.")
    return data


def read_service_index(config: Config, access_token: str) -> ServicePage:
    data = _read_api_json(config.api_root + "/", access_token)
    entries: list[dict[str, str]] = []
    for entry in data["value"]:
        if not isinstance(entry, dict) or any(
            not isinstance(entry.get(key), str) or not entry[key] for key in ("name", "kind", "url")
        ):
            raise ProbeError("API JSON is not a valid OData service index.")
        entries.append({key: entry[key] for key in ("name", "kind", "url")})
    return ServicePage(entries)


def read_metadata(config: Config, access_token: str) -> MetadataPage:
    query = urlencode({
        "$filter": "Number eq 'ST1126-2'",
        "$select": "ID,VersionID,Number,Revision,Version,State",
        "$count": "true",
    })
    data = _read_api_json(config.api_root + "/Documents?" + query, access_token)
    rows: list[dict[str, str]] = []
    for row in data["value"]:
        if not isinstance(row, dict) or row.get("Number") != "ST1126-2":
            raise ProbeError("API returned an unexpected document record.")
        fields = ("ID", "VersionID", "Number", "Revision", "Version")
        if any(not isinstance(row.get(key), str) or not row[key] for key in fields):
            raise ProbeError("API document identity or version fields are missing.")
        state = row.get("State")
        if not isinstance(state, dict) or not isinstance(state.get("Display"), str):
            raise ProbeError("API lifecycle state is missing.")
        rows.append({**{key: row[key] for key in fields}, "State": state["Display"]})
    count = data.get("@odata.count")
    if count is not None and (isinstance(count, bool) or not isinstance(count, int) or count < len(rows)):
        raise ProbeError("API returned an inconsistent collection count.")
    next_link = data.get("@odata.nextLink")
    if next_link is not None and (not isinstance(next_link, str) or not next_link):
        raise ProbeError("API returned an invalid pagination marker.")
    if not next_link and count is not None and count != len(rows):
        raise ProbeError("API results are incomplete despite having no next-page marker.")
    return MetadataPage(rows, count, bool(next_link))


def token_error(result: dict, stage: str = "Token exchange") -> str:
    code = result.get("error")
    safe_code = code if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", code) else "invalid_response"
    description = result.get("error_description")
    aadsts = re.search(r"\bAADSTS\d+\b", description) if isinstance(description, str) else None
    return f"{stage} failed: {safe_code}" + (f" ({aadsts[0]})." if aadsts else ".")


class OAuthSession:
    def __init__(self, config: Config, application: msal.ConfidentialClientApplication):
        self.config = config
        self.application = application
        self.pending: dict | None = None
        self.started_at = 0.0
        self.token_acquired = False
        self.message = "Ready. Sign in to test OAuth and a read-only metadata request."

    def start(self, *, prompt: str | None = None) -> str:
        try:
            options = {}
            if prompt:
                options["prompt"] = prompt
            flow = self.application.initiate_auth_code_flow(
                scopes=[self.config.scope], redirect_uri=self.config.redirect_uri, response_mode="form_post",
                **options,
            )
        except (RequestException, ValueError):
            raise ProbeError("Could not start sign-in. Check the identity configuration and network.") from None
        if (
            not isinstance(flow, dict) or not isinstance(flow.get("state"), str) or not flow["state"]
            or not flow["state"].isascii()
            or not isinstance(flow.get("auth_uri"), str)
        ):
            raise ProbeError("Identity library did not return a valid sign-in flow.")
        uri = urlsplit(flow["auth_uri"])
        expected = urlsplit(self.config.authorization_url)
        if (uri.scheme, uri.netloc, uri.path) != (expected.scheme, expected.netloc, expected.path):
            raise ProbeError("Sign-in URL left the configured Microsoft authorization endpoint.")
        self.pending = flow
        self.started_at = time.monotonic()
        self.token_acquired = False
        self.message = "Sign-in started. Complete company authentication in this browser."
        return flow["auth_uri"]

    def exchange(self, response: dict[str, str]) -> dict:
        flow = self.pending
        if flow is None:
            raise ProbeError("No pending sign-in, or this callback was already used. Start a new sign-in.")
        if time.monotonic() - self.started_at > FLOW_SECONDS:
            self.pending = None
            raise ProbeError("Sign-in expired after ten minutes. Start a new sign-in.")
        state = response.get("state")
        if not isinstance(state, str) or not state.isascii() or not secrets.compare_digest(state, flow["state"]):
            raise ProbeError("Callback state validation failed. Start sign-in from the local application.")
        self.pending = None
        if "error" in response:
            raise ProbeError(token_error(response, stage="Authorization"))
        try:
            result = self.application.acquire_token_by_auth_code_flow(flow, response)
        except (RequestException, ValueError):
            raise ProbeError("Token exchange or callback validation failed. No credentials were logged.") from None
        if not isinstance(result, dict):
            raise ProbeError("Identity library returned an invalid token response.")
        token = result.get("access_token")
        if not isinstance(token, str) or not token or re.search(r"\s", token):
            raise ProbeError(token_error(result))
        self.token_acquired = True
        return result


class OAuthProbe(OAuthSession):
    def __init__(self, config: Config, application: msal.ConfidentialClientApplication):
        super().__init__(config, application)
        self.page: MetadataPage | ServicePage | None = None

    def start(self) -> str:
        uri = super().start()
        self.page = None
        return uri

    def finish(self, response: dict[str, str]) -> None:
        token = self.exchange(response)["access_token"]
        if self.config.api_root == PTC_API_ROOT:
            self.page = read_service_index(self.config, token)
            self.message = "Access token acquired and PTC service index verified. Document metadata was not requested."
        else:
            self.page = read_metadata(self.config, token)
            self.message = "Access token acquired and read-only API JSON verified. Results below cover one response page."


def parse_callback(body: bytes, content_type: str) -> dict[str, str]:
    if content_type.split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
        raise ProbeError("Callback requires a form-encoded POST.")
    if len(body) > MAX_CALLBACK_BYTES:
        raise ProbeError("Callback exceeds the 16 KiB limit.")
    try:
        values = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=20)
    except (ValueError, UnicodeError):
        raise ProbeError("Callback form is invalid.") from None
    if any(len(value) != 1 for value in values.values()):
        raise ProbeError("Duplicate callback parameters are not allowed.")
    return {key: value[0] for key, value in values.items()}


def handler_for(probe: OAuthProbe) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            # Authorization responses must not appear in HTTP access logs.
            return

        def check_host(self) -> None:
            if self.headers.get("Host") not in {"localhost:8501", "127.0.0.1:8501"}:
                raise ProbeError("Only the local application host is accepted.")

        def headers_for(self, status: int, content_type: str = "text/html; charset=utf-8") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; base-uri 'none'; frame-ancestors 'none'")

        def redirect(self, target: str) -> None:
            self.headers_for(303)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def render(self, status: int = 200) -> None:
            escape = html.escape
            records = ""
            if isinstance(probe.page, ServicePage):
                records = (
                    "<p>PTC service index verified. This does not verify ST1126-2 document access.</p>"
                    "<table><tr><th>Service entry</th><th>Kind</th></tr>"
                )
                for entry in probe.page.entries:
                    records += f"<tr><td>{escape(entry['name'])}</td><td>{escape(entry['kind'])}</td></tr>"
                records += "</table>"
            elif isinstance(probe.page, MetadataPage):
                page = probe.page
                records = (
                    f"<p>Rows in this page: {len(page.rows)}. Reported total: "
                    f"{page.count if page.count is not None else 'not supplied'}. "
                    f"More pages: {'yes; not fetched by this probe' if page.has_more else 'no next-page marker'}.</p>"
                    "<table><tr><th>Number</th><th>Version</th><th>State</th><th>Object ID</th></tr>"
                )
                for row in page.rows:
                    records += "<tr>" + "".join(f"<td>{escape(row[key])}</td>" for key in ("Number", "Version", "State", "ID")) + "</tr>"
                records += "</table>"
            body = (
                "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><title>Windchill OAuth Probe</title>"
                "<h1>Windchill OAuth Probe</h1>"
                f"<p>Target: {escape(probe.config.api_root)}</p>"
                f"<p>Authority: {escape(probe.config.authority)}</p>"
                f"<p>Requested scope: {escape(probe.config.scope)}</p>"
                f"<p>Application callback: {escape(probe.config.redirect_uri)}</p>"
                f"<p>{escape(probe.message)}</p>"
                f"<p>Access token acquired: {'yes' if probe.token_acquired else 'no'}. "
                f"API JSON verified: {'yes' if probe.page is not None else 'no'}.</p>"
                f"<p>Document metadata verified: {'yes' if isinstance(probe.page, MetadataPage) else 'no'}.</p>"
                "<p><a href=\"/login\">Sign in with company account</a></p>"
                f"{records}<p>Single-user development probe only. Tokens remain in server memory. "
                "No files are downloaded and no Windchill objects are modified.</p></html>"
            ).encode("utf-8")
            self.headers_for(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def report_error(self, error: ProbeError) -> None:
            message = str(error)
            if self.headers.get("Host") in {"localhost:8501", "127.0.0.1:8501"}:
                probe.message = message
            print("Probe error: " + message, flush=True)
            body = message.encode("utf-8")
            self.headers_for(400, "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            try:
                self.check_host()
                path = urlsplit(self.path).path
                if path == "/":
                    self.render()
                elif path == "/login":
                    if self.headers.get("Sec-Fetch-Site") == "cross-site":
                        raise ProbeError("Start sign-in from the local application page.")
                    origin = self.headers.get("Origin")
                    if origin is not None and origin not in {"http://localhost:8501", "http://127.0.0.1:8501"}:
                        raise ProbeError("Cross-origin sign-in requests are not accepted.")
                    self.redirect(probe.start())
                else:
                    raise ProbeError("Unknown route. OAuth callback uses POST /callback.")
            except ProbeError as error:
                self.report_error(error)

        def do_POST(self) -> None:
            try:
                self.check_host()
                if urlsplit(self.path).path != "/callback":
                    raise ProbeError("Only POST /callback is supported.")
                length_text = self.headers.get("Content-Length", "")
                if not length_text.isascii() or not length_text.isdigit() or not 0 < int(length_text) <= MAX_CALLBACK_BYTES:
                    raise ProbeError("Callback Content-Length is missing or outside the 16 KiB limit.")
                self.connection.settimeout(10)
                try:
                    body = self.rfile.read(int(length_text))
                except (TimeoutError, OSError):
                    raise ProbeError("Callback body could not be read within the time limit.") from None
                if len(body) != int(length_text):
                    raise ProbeError("Callback body is incomplete.")
                probe.finish(parse_callback(body, self.headers.get("Content-Type", "")))
                print("OAuth token and read-only API JSON verified. No tokens were logged.", flush=True)
                self.redirect("/")
            except ProbeError as error:
                self.report_error(error)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Single-user, read-only Windchill OAuth verification.")
    parser.add_argument("--config", type=Path, default=ROOT / "api_meeting" / ".env.oauth.local")
    parser.add_argument("--check-config", action="store_true", help="Validate local settings without making network requests.")
    args = parser.parse_args()
    try:
        config = Config.load(args.config)
        if args.check_config:
            print(f"Configuration valid. API: {config.api_root}; callback: {config.redirect_uri}")
            print(f"Configuration file: {args.config.resolve()}")
            print(f"Authority: {config.authority}")
            print(f"Requested scope: {config.scope}")
            overrides = [key for key in CONFIG_KEYS if key in os.environ]
            print("Environment overrides (names only): " + (", ".join(overrides) if overrides else "none"))
            return 0
        print("Initializing Microsoft identity metadata; credentials will not be printed.", flush=True)
        application = msal.ConfidentialClientApplication(
            config.client_id, client_credential=config.client_secret, authority=config.authority,
            token_cache=msal.TokenCache(), timeout=30, enable_pii_log=False,
        )
        probe = OAuthProbe(config, application)
    except ProbeError as error:
        print("Startup failed: " + str(error), file=sys.stderr)
        return 1
    except (RequestException, ValueError):
        print("Startup failed while loading identity metadata. Check endpoints and company network access. No credentials were logged.", file=sys.stderr)
        return 1
    try:
        server = HTTPServer(("127.0.0.1", 8501), handler_for(probe))
    except OSError:
        print("Cannot bind localhost:8501. Check whether the registered port is occupied or restricted.", file=sys.stderr)
        return 1
    with server:
        server.timeout = 1
        print("Open http://localhost:8501/ and click Sign in. Stop with Ctrl+C.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nProbe stopped; in-memory authentication state is discarded.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
