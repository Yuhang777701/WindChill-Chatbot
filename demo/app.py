from __future__ import annotations

import argparse
import json
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from analysis import build
from chat import ChatService
from llm import ChatError, ModelClient, ModelConfig
from retrieval import HybridEvidenceIndex
from wrs_chat import CASE_ID as WRS_CHAT_CASE_ID, WrsConversation
from wrs_bridge import MAX_BRIDGE_BYTES, BrowserBridge, bridge_script

DEMO = Path(__file__).resolve().parent
ROOT = DEMO.parent


def generate() -> dict:
    data = build(ROOT, DEMO)
    web = DEMO / "web"
    web.mkdir(exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    (web / "report.json").write_text(payload, encoding="utf-8")
    (web / "data.js").write_text(
        "window.IMPACT_DATA = " + payload.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029") + ";\n",
        encoding="utf-8",
    )
    print(
        f"Built {len(data['changes'])} change hunks, "
        f"{len(data['children'])} children, {len(data['pairs'])} review pairs.",
        flush=True,
    )
    return data


class LocalHandler(SimpleHTTPRequestHandler):
    service: ChatService | None = None
    conversation: WrsConversation | None = None
    bridge: BrowserBridge | None = None

    def active_service(self) -> ChatService:
        if self.service is None:
            raise ChatError("No source snapshot is loaded.", 409)
        return self.service

    def __init__(self, *args, **kwargs):
        self.browser_cors = False
        super().__init__(*args, directory=str(DEMO / "web"), **kwargs)

    def end_headers(self) -> None:
        if self.browser_cors and self.bridge:
            self.send_header("Access-Control-Allow-Origin", self.bridge.origin)
            self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        super().end_headers()

    def json_response(self, value: Any, status: int = 200) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def check_origin(self) -> None:
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if host not in allowed:
            raise ChatError("This service accepts local requests only.", 403)
        origin = self.headers.get("Origin")
        if origin and origin not in {f"http://{item}" for item in allowed}:
            raise ChatError("Cross-origin requests are not allowed.", 403)
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise ChatError("Cross-site requests are not allowed.", 403)

    def check_browser_origin(self) -> BrowserBridge:
        if self.bridge is None:
            raise ChatError("The existing-browser bridge is not enabled.", 404)
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if self.headers.get("Host") not in allowed or self.headers.get("Origin") != self.bridge.origin:
            raise ChatError("Only the configured Windchill page can use the browser bridge.", 403)
        self.browser_cors = True
        return self.bridge

    def do_OPTIONS(self) -> None:
        try:
            if urlsplit(self.path).path not in {"/api/browser/connect", "/api/browser/poll", "/api/browser/result"}:
                raise ChatError("Not found.", 404)
            self.check_browser_origin()
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Content-Length", "0")
            self.end_headers()
        except ChatError as error:
            self.json_response({"error": str(error)}, error.status)

    def do_GET(self) -> None:
        try:
            path = urlsplit(self.path).path
            if path == "/api/browser/script" and self.bridge:
                self.check_browser_origin()
                script = bridge_script(self.bridge.base, self.server.server_port).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(script)))
                self.end_headers()
                self.wfile.write(script)
                return
            self.check_origin()
            if self.conversation:
                if path == "/api/status":
                    acquisition = self.conversation.status()
                    if self.bridge:
                        acquisition.update(self.bridge.status())
                        acquisition["connection_mode"] = "existing_browser"
                    self.json_response({
                        "ready": True, "case_ready": False, "case_id": WRS_CHAT_CASE_ID,
                        "chat_acquisition": True,
                        "model": "WRS + configured analysis model", "error": "",
                        "retrieval_mode": "lexical_only",
                        "acquisition": acquisition,
                    })
                    return
                if path == "/api/case":
                    query = parse_qs(urlsplit(self.path).query)
                    session_id = query.get("session_id", [""])[0]
                    requested = query.get("snapshot_id", [""])[0]
                    self.json_response({"snapshot": self.conversation.snapshot(session_id, requested) if session_id else None})
                    return
                if path == "/api/sessions":
                    self.json_response({"sessions": self.conversation.store.list()})
                    return
                if re.fullmatch(r"/api/sessions/[a-f0-9]{32}", path):
                    self.json_response(self.conversation.store.load(path.rsplit("/", 1)[-1]))
                    return
            if path == "/api/status":
                status = self.service.status() if self.service else {
                    "ready": False, "error": "", "model": "Waiting for WRS sources",
                    "retrieval_mode": "lexical_only", "retrieval_error": "", "case_id": "",
                }
                status["case_ready"] = self.service is not None
                self.json_response(status)
            elif path == "/api/case":
                self.json_response(self.active_service().data)
            elif path == "/api/sessions":
                self.json_response({"sessions": self.active_service().store.list()})
            elif re.fullmatch(r"/api/sessions/[a-f0-9]{32}", path):
                self.json_response(self.active_service().store.load(path.rsplit("/", 1)[-1]))
            elif path in {"/", "/index.html", "/style.css", "/app.js", "/favicon.svg"}:
                super().do_GET()
            else:
                self.json_response({"error": "Not found."}, 404)
        except ChatError as error:
            self.json_response({"error": str(error)}, error.status)
        except OSError:
            self.log_error("Local file access failed during GET.")
            self.json_response({"error": "Could not read local files. Check the server terminal and storage permissions."}, 500)

    def do_POST(self) -> None:
        try:
            path = urlsplit(self.path).path
            browser_action = path in {"/api/browser/connect", "/api/browser/poll", "/api/browser/result"}
            bridge = None
            if browser_action:
                bridge = self.check_browser_origin()
                if path != "/api/browser/connect":
                    bridge.authorize(self.headers.get("Authorization", "").removeprefix("Bearer "))
            else:
                self.check_origin()
            if self.headers.get_content_type() != "application/json":
                raise ChatError("Content-Type must be application/json.", 415)
            length = self.headers.get("Content-Length", "")
            limit = MAX_BRIDGE_BYTES if path == "/api/browser/result" else 32000
            if not length.isdigit() or not 0 < int(length) <= limit or self.headers.get("Transfer-Encoding"):
                raise ChatError(f"The request body is missing or exceeds {limit} bytes.", 413)
            self.connection.settimeout(30)
            try:
                payload = json.loads(self.rfile.read(int(length)))
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ChatError("The request body is not valid JSON.", 400) from None
            if not isinstance(payload, dict):
                raise ChatError("The JSON request must be an object.", 400)
            if bridge is not None:
                if path == "/api/browser/connect":
                    self.json_response(bridge.connect(), 201)
                elif path == "/api/browser/poll":
                    self.json_response(bridge.poll(
                        wait=True, token=self.headers.get("Authorization", "").removeprefix("Bearer "),
                    ))
                else:
                    bridge.submit(payload)
                    self.json_response({"accepted": True})
                return
            if self.conversation:
                if path not in {"/api/sessions", "/api/chat"}:
                    raise ChatError("Manual source operations are disabled in conversational WRS mode.", 404)
                if payload.get("case_id") != WRS_CHAT_CASE_ID:
                    raise ChatError("This request belongs to a different workspace. Reload the page.", 409)
                if path == "/api/sessions":
                    self.json_response(self.conversation.store.create(), 201)
                else:
                    session_id = payload.get("session_id")
                    if not isinstance(session_id, str):
                        raise ChatError("A conversation ID is required.", 400)
                    self.json_response(self.conversation.ask(session_id, payload.get("question", "")))
                return
            service = self.active_service()
            if payload.get("case_id") != service.data["case_id"]:
                raise ChatError("The source snapshot changed. Reload the page before continuing.", 409)
            if path == "/api/sessions":
                self.json_response(service.store.create(), 201)
            elif path == "/api/chat":
                session_id = payload.get("session_id")
                if not isinstance(session_id, str):
                    raise ChatError("A conversation ID is required.", 400)
                self.json_response(service.ask(
                    session_id, payload.get("question", ""),
                    payload.get("mode", "auto"), payload.get("document_id", ""),
                ))
            else:
                raise ChatError("Not found.", 404)
        except ChatError as error:
            self.log_message("Request failed: HTTP %s", error.status)
            self.json_response({"error": str(error)}, error.status)
        except OSError:
            self.log_error("Local storage operation failed during POST.")
            self.json_response({"error": "Could not save local conversation files. Check storage permissions."}, 500)


def create_service(data: dict, *, semantic: bool = True) -> ChatService:
    config_error = ""
    client = None
    ranker = None
    retrieval_error = ""
    try:
        client = ModelClient(ModelConfig.load(DEMO / ".env"))
    except ChatError as error:
        config_error = str(error)
        print(f"Model unavailable: {config_error}", flush=True)
    if semantic and client and client.config.embedding_model:
        try:
            ranker = HybridEvidenceIndex(data, client, DEMO / "state" / "embeddings")
            ranker.refresh_review_pairs()
            print("Hybrid semantic index ready.", flush=True)
        except ChatError as error:
            retrieval_error = str(error)
            ranker = None
            print(
                f"Hybrid retrieval unavailable; using explicit lexical-only mode: {retrieval_error}",
                flush=True,
            )
    return ChatService(
        data, DEMO / "state" / "sessions", client, config_error, ranker, retrieval_error,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Document impact chatbot; localhost only")
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--wrs-chat", action="store_true", help="Chat-driven ST1126-2 revision lookup, comparison and Document Tree impact")
    parser.add_argument("--windchill-url", default="https://windchill13.seagate.com/Windchill")
    args = parser.parse_args()
    if args.wrs_chat and args.build_only:
        parser.error("--build-only is for the existing local-file scenario, not interactive WRS mode")
    if args.wrs_chat:
        LocalHandler.service = None
        bridge = BrowserBridge(args.windchill_url)
        LocalHandler.bridge = bridge
        LocalHandler.conversation = WrsConversation(
            args.windchill_url, DEMO / "state" / "wrs-chat",
            lambda data: create_service(data, semantic=False),
            lambda base: bridge,
        )
    else:
        data = generate()
        if args.build_only:
            return
        LocalHandler.service = create_service(data)
    with ThreadingHTTPServer(("127.0.0.1", args.port), LocalHandler) as server:
        print(f"Open http://127.0.0.1:{args.port} (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            if LocalHandler.conversation:
                if LocalHandler.bridge:
                    LocalHandler.bridge.close()
                LocalHandler.conversation.close()


if __name__ == "__main__":
    main()
