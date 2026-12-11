from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import Request, build_opener
from xml.etree import ElementTree as ET

import msal
from requests.exceptions import RequestException

from llm import ChatError
from oauth_probe import BASE, Config, NoRedirect, OAuthSession, ProbeError, token_error
from wrs import MAX_FILE_BYTES, WrsClient, timestamp

MAX_DATA_BYTES = 4 * 1024 * 1024
MAX_DOWNLOAD_REDIRECTS = 5


class OAuthConnection(OAuthSession):
    """Single-user, in-memory OAuth session and bounded read-only WRS transport."""

    def __init__(
        self, config: Config, application: msal.ConfidentialClientApplication | None = None, *,
        api_root: str | None = None, structure_root: str | None = None,
    ):
        endpoints = WrsClient(
            BASE, self.request,
            api_root=api_root or (
                config.api_root if "/oauth/" in config.api_root and config.api_root.endswith("/DocMgmt")
                else BASE + "/oauth/servlet/odata/v5/DocMgmt"
            ),
            structure_root=structure_root or BASE + "/oauth/servlet/rest/structure/objects",
        )
        self.base = endpoints.base
        self.api_root = endpoints.api
        self.structure_root = endpoints.structure
        if application is None:
            try:
                application = msal.ConfidentialClientApplication(
                    config.client_id, client_credential=config.client_secret, authority=config.authority,
                    token_cache=msal.TokenCache(), timeout=30, enable_pii_log=False,
                )
            except (RequestException, ValueError):
                raise ChatError("Could not initialize Microsoft identity metadata. Check the tenant, network and trusted certificates.", 503) from None
        super().__init__(config, application)
        self.lock = threading.RLock()
        self._token = ""
        self._expires_at = 0.0
        self._account: dict | None = None
        self._needs_login = True
        self.authenticated = False
        self.verified_at = ""
        self.connection_error = ""

    @property
    def workspace_id(self) -> str | None:
        with self.lock:
            account_id = self._account.get("home_account_id") if self._account else None
            if not isinstance(account_id, str) or not account_id.strip():
                return None
            scope = self.config.authority.rstrip("/").casefold() + "\n" + account_id
            return hashlib.sha256(scope.encode("utf-8")).hexdigest()

    def status(self) -> dict:
        with self.lock:
            signed_in = bool(self._token) and not self._needs_login
            return {
                "connection_mode": "oauth", "connected": signed_in,
                "token_acquired": signed_in, "authenticated": signed_in and self.authenticated,
                "verified_at": self.verified_at, "connection_error": self.connection_error,
                "api_root": self.api_root, "structure_root": self.structure_root,
                "login_url": "/login", "callback": self.config.redirect_uri,
            }

    def report_error(self, error: Exception) -> None:
        with self.lock:
            self.connection_error = str(error)

    def close(self) -> None:
        with self.lock:
            for account in self.application.get_accounts():
                self.application.remove_account(account)
            self.pending = None
            self._account = None
            self._token = ""
            self._expires_at = 0.0
            self._needs_login = True
            self.token_acquired = False
            self.authenticated = False
            self.verified_at = ""
            self.connection_error = ""

    def start(self) -> str:
        with self.lock:
            self.close()
            try:
                return super().start(prompt="select_account")
            except ProbeError as error:
                self.report_error(error)
                raise ChatError(str(error), 502) from None

    def _accept_token(self, result: dict) -> None:
        token = result.get("access_token")
        lifetime = result.get("expires_in")
        if (
            not isinstance(token, str) or not token or re.search(r"\s", token)
            or isinstance(lifetime, bool) or not isinstance(lifetime, int) or lifetime <= 0
        ):
            raise ChatError("The identity service returned an invalid access token or expiry. Sign in again.", 502)
        self._token = token
        self._expires_at = time.monotonic() + lifetime
        self._needs_login = False
        self.token_acquired = True

    def finish(self, response: dict[str, str]) -> None:
        with self.lock:
            try:
                result = self.exchange(response)
            except ProbeError as error:
                self.report_error(error)
                raise ChatError(str(error), 401) from None
            accounts = self.application.get_accounts()
            if len(accounts) != 1:
                self.token_acquired = False
                raise ChatError("The sign-in did not identify one cached user account. Start a new sign-in.", 502)
            account_id = accounts[0].get("home_account_id")
            if not isinstance(account_id, str) or not account_id.strip():
                self.token_acquired = False
                raise ChatError("The sign-in did not provide a stable account identity for workspace isolation. Start a new sign-in.", 502)
            self._account = accounts[0]
            self._accept_token(result)
        self.check()

    def _access_token(self) -> str:
        with self.lock:
            if self._needs_login or not self._token or self._account is None:
                raise ChatError("Sign in with your company account using the chat page's Sign in button.", 401)
            if time.monotonic() < self._expires_at - 60:
                return self._token
            try:
                result = self.application.acquire_token_silent_with_error(
                    scopes=[self.config.scope], account=self._account,
                )
            except (RequestException, ValueError):
                self.authenticated = False
                self.connection_error = "Token renewal could not reach the identity service. Check the network and retry."
                raise ChatError(self.connection_error, 503) from None
            if not isinstance(result, dict) or not result.get("access_token"):
                self._needs_login = True
                self.authenticated = False
                message = token_error(result, "Token renewal") if isinstance(result, dict) else "Token renewal requires a new company sign-in."
                self.connection_error = message
                raise ChatError(message, 401)
            self._accept_token(result)
            return self._token

    def open(self) -> None:
        self._access_token()

    def check(self) -> bool:
        with self.lock:
            self.authenticated = False
        try:
            result = self.request(self.api_root + "/$metadata", False)
            text = result["text"]
            if re.search(r"<!DOCTYPE|<!ENTITY", text, re.IGNORECASE):
                raise ChatError("DocMgmt metadata contains unsupported XML declarations.", 502)
            try:
                root = ET.fromstring(text)
            except ET.ParseError:
                raise ChatError("DocMgmt returned invalid metadata XML.", 502) from None
            if root.tag != "{http://docs.oasis-open.org/odata/ns/edmx}Edmx" or not any(
                node.tag == "{http://docs.oasis-open.org/odata/ns/edm}EntitySet"
                and node.get("Name") == "Documents" for node in root.iter()
            ):
                raise ChatError("The configured DocMgmt endpoint did not expose a Documents entity set.", 502)
        except ChatError as error:
            self.report_error(error)
            raise
        with self.lock:
            self.authenticated = True
            self.verified_at = timestamp()
            self.connection_error = ""
        return True

    def _validate_url(self, url: str, binary: bool) -> str:
        parsed = urlsplit(url)
        path = unquote(parsed.path)
        if (
            parsed.scheme != "https" or parsed.netloc != urlsplit(self.base).netloc
            or parsed.username or parsed.password or parsed.fragment
            or not path.startswith("/Windchill/") or "\\" in path
            or any(part in {".", ".."} for part in path.split("/"))
        ):
            raise ChatError("The OAuth request left the approved HTTPS Windchill source.", 502)
        if binary:
            return "binary"
        api_path = urlsplit(self.api_root).path
        structure_path = urlsplit(self.structure_root).path
        if path == api_path + "/$metadata":
            return "xml"
        if re.fullmatch(
            re.escape(api_path) + r"/Documents(?:\('OR:wt\.doc\.WTDocument:\d+'\))?(?:/(?:Versions|PrimaryContent))?",
            path,
        ):
            return "json"
        if re.fullmatch(
            re.escape(structure_path) + r"/VR:wt\.doc\.WTDocument:\d+/(?:ancestors|descendants)", path,
        ):
            return "xml"
        raise ChatError("The OAuth transport only permits configured read-only document and structure paths.", 502)

    def _try_force_refresh_after_401(self, rejected_token: str) -> str | None:
        """Attempt one silent MSAL token refresh when Windchill rejects an unexpired token with HTTP 401."""
        with self.lock:
            if self._account is None:
                return None
            # If a sibling worker thread already refreshed the token, reuse the newer token immediately.
            if self._token and self._token != rejected_token and not self._needs_login:
                return self._token
            try:
                result = self.application.acquire_token_silent_with_error(
                    scopes=[self.config.scope],
                    account=self._account,
                    force_refresh=True,
                )
            except (RequestException, ValueError, TypeError):
                return None
            if not isinstance(result, dict):
                return None
            new_token = result.get("access_token")
            lifetime = result.get("expires_in")
            if (
                not isinstance(new_token, str)
                or not new_token
                or new_token == rejected_token
                or re.search(r"\s", new_token)
                or isinstance(lifetime, bool)
                or not isinstance(lifetime, int)
                or lifetime <= 0
            ):
                return None
            self._accept_token(result)
            self.authenticated = True
            self.connection_error = ""
            return self._token

    def request(self, url: str, binary: bool) -> dict:
        try:
            result = self._request(url, binary)
        except ChatError as error:
            with self.lock:
                # Only auth-level failures or pre-verification ($metadata) failures
                # belong on the global OAuth connection banner; a single missing vault
                # file returning HTTP 404/500 must not mark the OAuth session broken.
                connection_level_failure = (
                    not self.authenticated or self._needs_login or error.status == 401
                )
            if connection_level_failure:
                self.report_error(error)
            raise
        with self.lock:
            if self.authenticated and not self._needs_login:
                self.connection_error = ""
        return result

    def _request(self, url: str, binary: bool, *, _retried_401: bool = False) -> dict:
        original_url = url
        kind = self._validate_url(url, binary)
        token = self._access_token()
        opener = build_opener(NoRedirect())
        visited: set[str] = set()
        for _ in range(MAX_DOWNLOAD_REDIRECTS + 1):
            if url in visited:
                raise ChatError("The primary-file download repeated a redirect.", 502)
            visited.add(url)
            request = Request(url, headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/octet-stream" if binary else "application/xml" if kind == "xml" else "application/json",
            })
            limit = MAX_FILE_BYTES if binary else MAX_DATA_BYTES
            try:
                with opener.open(request, timeout=45) as response:
                    content_type = response.headers.get_content_type()
                    if response.status != 200:
                        raise ChatError("Windchill did not return a complete HTTP 200 response.", 502)
                    if (
                        (kind == "json" and content_type != "application/json")
                        or (kind == "xml" and content_type not in {"application/xml", "text/xml"})
                        or (binary and content_type in {
                            "text/html", "application/xhtml+xml", "application/json", "application/xml", "text/xml",
                        })
                    ):
                        raise ChatError("Windchill returned an unexpected content type, possibly a sign-in page; no result was accepted.", 502)
                    body = response.read(limit + 1)
            except HTTPError as error:
                code = error.code
                location = error.headers.get("Location")
                error.close()
                if 300 <= code < 400:
                    if not binary or not location:
                        raise ChatError("The OAuth API redirected instead of returning data. Check the configured OAuth API path; no browser fallback was used.", 502) from None
                    target = urljoin(url, location)
                    self._validate_url(target, True)
                    url = target
                    continue
                if code == 401:
                    if not _retried_401 and self._try_force_refresh_after_401(token) is not None:
                        return self._request(original_url, binary, _retried_401=True)
                    with self.lock:
                        self._needs_login = True
                        self.authenticated = False
                    raise ChatError("Windchill rejected the OAuth token (HTTP 401). Sign in again; verify its audience and delegated scope if this persists.", 401) from None
                if code == 403:
                    raise ChatError("Windchill denied this OAuth read (HTTP 403). Check delegated permissions and document access; no alternative source was used.", 403) from None
                if code == 404:
                    raise ChatError("The configured OAuth resource was not found (HTTP 404). Verify the DocMgmt/Structure API root and requested document; no path fallback was used.", 404) from None
                raise ChatError(f"Windchill OAuth read failed (HTTP {code}).", 502) from None
            except (URLError, TimeoutError, OSError, HTTPException):
                raise ChatError("Windchill OAuth connection failed. Check the company network, proxy and trusted TLS certificates.", 502) from None
            if len(body) > limit:
                raise ChatError(f"Windchill response exceeds the {limit // (1024 * 1024)} MiB read limit.", 422)
            if binary:
                return {"status": 200, "content_type": content_type, "encoded": base64.b64encode(body).decode("ascii")}
            if kind == "xml":
                try:
                    text = body.decode("utf-8-sig")
                except UnicodeError:
                    raise ChatError("Windchill returned invalid UTF-8 XML.", 502) from None
                return {"status": 200, "content_type": content_type, "text": text}
            try:
                data = json.loads(body)
            except (ValueError, UnicodeError):
                raise ChatError("Windchill returned invalid JSON.", 502) from None
            if not isinstance(data, dict):
                raise ChatError("Windchill returned a JSON value instead of an OData object.", 502)
            return {"status": 200, "content_type": content_type, "data": data}
        raise ChatError("The primary-file download exceeded the five-redirect limit.", 502)
