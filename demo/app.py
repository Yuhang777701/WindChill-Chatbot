from __future__ import annotations

import argparse
import json
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from analysis import build
from chat import ChatService
from llm import ChatError, ModelClient, ModelConfig
from retrieval import HybridEvidenceIndex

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
    service: ChatService

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DEMO / "web"), **kwargs)

    def end_headers(self) -> None:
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

    def do_GET(self) -> None:
        try:
            self.check_origin()
            path = urlsplit(self.path).path
            if path == "/api/status":
                self.json_response(self.service.status())
            elif path == "/api/case":
                self.json_response(self.service.data)
            elif path == "/api/sessions":
                self.json_response({"sessions": self.service.store.list()})
            elif re.fullmatch(r"/api/sessions/[a-f0-9]{32}", path):
                self.json_response(self.service.store.load(path.rsplit("/", 1)[-1]))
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
            self.check_origin()
            if self.headers.get_content_type() != "application/json":
                raise ChatError("Content-Type must be application/json.", 415)
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or not 0 < int(length) <= 32000 or self.headers.get("Transfer-Encoding"):
                raise ChatError("The request body is missing or exceeds 32 KB.", 413)
            try:
                payload = json.loads(self.rfile.read(int(length)))
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ChatError("The request body is not valid JSON.", 400) from None
            if not isinstance(payload, dict):
                raise ChatError("The JSON request must be an object.", 400)
            if payload.get("case_id") != self.service.data["case_id"]:
                raise ChatError("The source snapshot changed. Reload the page before continuing.", 409)
            path = urlsplit(self.path).path
            if path == "/api/sessions":
                self.json_response(self.service.store.create(), 201)
            elif path == "/api/chat":
                session_id = payload.get("session_id")
                if not isinstance(session_id, str):
                    raise ChatError("A conversation ID is required.", 400)
                self.json_response(self.service.ask(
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Document impact chatbot; localhost only")
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    data = generate()
    if args.build_only:
        return
    config_error = ""
    client = None
    ranker = None
    retrieval_error = ""
    try:
        client = ModelClient(ModelConfig.load(DEMO / ".env"))
    except ChatError as error:
        config_error = str(error)
        print(f"Model unavailable: {config_error}", flush=True)
    if client and client.config.embedding_model:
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
    LocalHandler.service = ChatService(
        data, DEMO / "state" / "sessions", client, config_error, ranker, retrieval_error,
    )
    with ThreadingHTTPServer(("127.0.0.1", args.port), LocalHandler) as server:
        print(f"Open http://127.0.0.1:{args.port} (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()
