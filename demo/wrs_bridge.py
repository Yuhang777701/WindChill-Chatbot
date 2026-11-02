from __future__ import annotations

import secrets
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from llm import ChatError
from wrs import WrsClient
from wrs_chat import tree_selection

MAX_BRIDGE_BYTES = 29 * 1024 * 1024


class BrowserBridge:
    """Read-only jobs executed by an explicitly connected, already signed-in page."""

    def __init__(self, base: str):
        self.base = WrsClient(base, lambda url, binary: {}).base
        self.origin = "https://" + urlsplit(base).netloc
        self.lock = threading.Lock()
        self.token = ""
        self.last_seen = 0.0
        self.job: dict | None = None
        self.result: dict | None = None
        self.done = threading.Event()
        self.ready = threading.Event()
        self.authenticated = False
        self.verified_at = ""
        self.connection_error = ""

    def connected(self) -> bool:
        with self.lock:
            return bool(self.token) and (self.job is not None or time.monotonic() - self.last_seen < 60)

    def status(self) -> dict:
        with self.lock:
            connected = bool(self.token) and (self.job is not None or time.monotonic() - self.last_seen < 60)
            return {
                "connected": connected, "authenticated": connected and self.authenticated,
                "verified_at": self.verified_at, "connection_error": self.connection_error,
            }

    def connect(self) -> dict:
        with self.lock:
            if self.job is not None:
                raise ChatError("A Windchill read is in progress. Wait before reconnecting.", 409)
            self.token = secrets.token_urlsafe(32)
            self.last_seen = time.monotonic()
            self.authenticated = False
            self.verified_at = ""
            self.connection_error = ""
            return {"token": self.token}

    def authorize(self, token: str) -> None:
        with self.lock:
            if not self.token or not secrets.compare_digest(token, self.token):
                raise ChatError("The browser connection expired. Reconnect the Windchill page.", 401)
            self.last_seen = time.monotonic()

    def poll(self, *, wait: bool = False, token: str = "") -> dict:
        if wait:
            self.ready.wait(25)
        with self.lock:
            if token and not secrets.compare_digest(token, self.token):
                raise ChatError("The browser connection expired. Reconnect the Windchill page.", 401)
            if self.job is None or self.job.get("delivered"):
                return {"job": None}
            self.job["delivered"] = True
            self.ready.clear()
            return {"job": {key: value for key, value in self.job.items() if key != "delivered"}}

    def submit(self, payload: dict) -> None:
        with self.lock:
            if self.job is None or payload.get("id") != self.job["id"] or self.result is not None:
                raise ChatError("The browser result does not match an active request.", 409)
            result = payload.get("result")
            if not isinstance(result, dict):
                raise ChatError("The browser result must be a JSON object.", 400)
            if self.job["operation"] == "check":
                self.authenticated = result.get("authenticated") is True and not result.get("error")
                self.verified_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) if self.authenticated else ""
                self.connection_error = "" if self.authenticated else str(result.get("error") or "Windchill authentication could not be verified.")
            self.result = result
            self.done.set()

    def call(self, operation: str, **arguments) -> dict:
        self.open()
        with self.lock:
            if self.job is not None:
                raise ChatError("A browser source request is already running.", 409)
            self.done.clear()
            self.result = None
            self.job = {"id": uuid.uuid4().hex, "operation": operation, **arguments}
            self.ready.set()
        try:
            if not self.done.wait(90):
                raise ChatError("已连接的 Windchill 页面没有及时返回。请保持该页打开；没有使用替代来源。", 504)
            with self.lock:
                result = self.result
            if result is None:
                raise ChatError("The browser connection ended without a result.", 502)
            return result
        finally:
            with self.lock:
                self.job = None
                self.result = None
                self.ready.clear()

    def open(self) -> None:
        if not self.connected():
            raise ChatError("尚未连接已登录的 Windchill 标签页，或该页已关闭/刷新。请重新连接该页面；程序不会新开 Edge。", 409)

    def check(self) -> bool:
        with self.lock:
            self.authenticated = False
            self.verified_at = ""
        try:
            result = self.call("check")
        except ChatError as error:
            with self.lock:
                self.connection_error = str(error)
            raise
        if result.get("error"):
            status = 401 if result.get("needs_login") else 403 if result.get("forbidden") else 502
            raise ChatError(result["error"], status)
        return result.get("authenticated") is True

    def request(self, url: str, binary: bool) -> dict:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != urlsplit(self.base).netloc:
            raise ChatError("The source request left the configured Windchill origin.", 502)
        return self.call("fetch", url=url, binary=binary)

    def tree(self, document: dict) -> dict:
        result = self.call("tree", document={"ID": document["ID"], "Number": document["Number"], "Version": document["Version"]})
        children = tree_selection(result, document["Number"])
        from wrs import timestamp
        return {
            "source": "authenticated_document_tree_ui", "view": "Latest",
            "scope": "direct_children", "root_id": document["ID"], "root_number": document["Number"],
            "fetched_at": timestamp(), "children": children,
        }

    def close(self) -> None:
        with self.lock:
            self.token = ""
            self.authenticated = False
            self.result = {"error": "The browser bridge was stopped."}
            self.done.set()
            self.ready.set()


def bridge_script(base: str, port: int) -> str:
    import json
    from wrs import FETCH
    from wrs_chat import TREE_READ

    script = Path(__file__).with_name("wrs_bridge.js").read_text(encoding="utf-8")
    return script.replace("__WRS_BASE__", json.dumps(base)).replace(
        "__LOCAL_BASE__", json.dumps(f"http://127.0.0.1:{port}")
    ).replace("__WRS_FETCH__", FETCH).replace("__TREE_READ__", TREE_READ)

