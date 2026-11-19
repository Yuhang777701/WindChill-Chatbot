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
from documents import EXTRACTORS
from fixture_case import HISTORICAL, historical_extract
from storage import SQLiteStore, VectorStore
from state_config import state_directory
from llm import ChatError, ModelClient, ModelConfig
from oauth_probe import BASE, MAX_CALLBACK_BYTES, Config, ProbeError, parse_callback
from retrieval import HybridEvidenceIndex, LazyHybridEvidenceIndex
from wrs_chat import WrsConversation, empty_case
from wrs_bridge import MAX_BRIDGE_BYTES, BrowserBridge, bridge_script
from wrs_oauth import OAuthConnection

DEMO = Path(__file__).resolve().parent
ROOT = DEMO.parent


def _historical_children() -> dict[str, dict]:
    """Offline demo: resolve historical scenario revisions (e.g. RQIDC001_AY) from test
    snapshots when the exact revision is not on disk. This is build-time only and keeps
    analysis.build production-pure; it honours the same contract fixture_case uses."""
    resolved: dict[str, dict] = {}
    scenario = json.loads((DEMO / "scenario.json").read_text(encoding="utf-8"))
    for name in scenario["children"]:
        if name in HISTORICAL and not (ROOT / "child_document" / name).exists():
            resolved[name] = historical_extract(ROOT / "child_document" / name, "child", ROOT)
    return resolved


def generate(*, state_dir: Path | None = None) -> dict:
    directory = state_dir if state_dir is not None else state_directory()
    data = build(
        ROOT, DEMO, document_store=SQLiteStore(directory / "content.sqlite3"),
        extracted=_historical_children(),
    )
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
    oauth: OAuthConnection | None = None
    retrieval_configuration: dict = {}

    def log_message(self, format: str, *args) -> None:
        if urlsplit(getattr(self, "path", "")).path not in {"/login", "/callback"}:
            super().log_message(format, *args)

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

    def check_local_host(self) -> set[str]:
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if host not in allowed:
            raise ChatError("This service accepts local requests only.", 403)
        return allowed

    def check_origin(self) -> None:
        allowed = self.check_local_host()
        origin = self.headers.get("Origin")
        if origin and origin not in {f"http://{item}" for item in allowed}:
            raise ChatError("Cross-origin requests are not allowed.", 403)
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise ChatError("Cross-site requests are not allowed.", 403)

    def redirect(self, target: str) -> None:
        self.send_response(303)
        self.send_header("Location", target)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def check_auth_idle(self) -> None:
        if self.conversation and self.conversation.status()["busy"]:
            raise ChatError("Wait until the current answer finishes before changing the OAuth sign-in.", 409)

    def oauth_callback(self) -> None:
        self.check_local_host()
        if self.oauth is None:
            raise ChatError("OAuth login is not enabled.", 404)
        try:
            length = self.headers.get("Content-Length", "")
            if (
                not length.isascii() or not length.isdigit() or len(length) > 5
                or not 0 < int(length) <= MAX_CALLBACK_BYTES or self.headers.get("Transfer-Encoding")
            ):
                raise ChatError("OAuth callback requires a body within the 16 KiB limit.", 400)
            self.connection.settimeout(10)
            try:
                body = self.rfile.read(int(length))
            except (TimeoutError, OSError):
                raise ChatError("OAuth callback body could not be read within the time limit.", 400) from None
            if len(body) != int(length):
                raise ChatError("OAuth callback body is incomplete.", 400)
            self.oauth.finish(parse_callback(body, self.headers.get("Content-Type", "")))
        except (ProbeError, ChatError) as error:
            self.oauth.report_error(error)
        self.redirect("/")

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
            if (
                self.oauth and path in {"/", "/index.html"}
                and self.headers.get("Sec-Fetch-Mode") == "navigate"
                and self.headers.get("Sec-Fetch-Dest") == "document"
            ):
                self.check_local_host()
            else:
                self.check_origin()
            if path == "/login" and self.oauth:
                self.check_auth_idle()
                self.redirect(self.oauth.start())
                return
            if self.conversation:
                if path == "/api/status":
                    acquisition = self.conversation.status()
                    if self.bridge:
                        acquisition.update(self.bridge.status())
                        acquisition["connection_mode"] = "existing_browser"
                    if self.oauth:
                        acquisition.update(self.oauth.status())
                    self.json_response({
                        "ready": True, "case_ready": False, "case_id": self.conversation.store.case_id,
                        "chat_acquisition": True,
                        "windchill_url": self.conversation.base,
                        "model": self.retrieval_configuration.get("model", "WRS + configured analysis model"),
                        "error": self.retrieval_configuration.get("error", ""),
                        "retrieval_mode": self.retrieval_configuration.get("retrieval_mode", "lexical_only"),
                        "retrieval_state": "configured_lazy",
                        "last_task_retrieval": acquisition.get("last_task_retrieval", "not_executed"),
                        "retrieval_error": self.retrieval_configuration.get("retrieval_error", ""),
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
                if path == "/api/library":
                    self.json_response({"files": self.conversation.library.list()})
                    return
                library_file = re.fullmatch(r"/api/library/([a-f0-9]{64})/(preview|download)", path)
                if library_file:
                    identity, action = library_file.groups()
                    if action == "preview":
                        self.json_response(self.conversation.library.preview(identity))
                    else:
                        record, source = self.conversation.library.file(identity)
                        body = source.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", EXTRACTORS[source.suffix].media_type)
                        self.send_header("Content-Disposition", f'attachment; filename="{record["filename"]}"')
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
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
            if path == "/callback":
                self.oauth_callback()
                return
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
            if path == "/api/oauth/logout" and self.oauth:
                self.check_auth_idle()
                self.oauth.close()
                self.json_response({"signed_out": True})
                return
            if self.conversation:
                if path not in {"/api/sessions", "/api/chat"}:
                    raise ChatError("Manual source operations are disabled in conversational WRS mode.", 404)
                if payload.get("case_id") != self.conversation.store.case_id:
                    raise ChatError("This request belongs to a different workspace. Reload the page.", 409)
                if path == "/api/sessions":
                    self.json_response(self.conversation.store.create(), 201)
                else:
                    session_id = payload.get("session_id")
                    if not isinstance(session_id, str):
                        raise ChatError("A conversation ID is required.", 400)
                    self.json_response(self.conversation.ask(
                        session_id, payload.get("question", ""),
                        continue_turn_id=payload.get("continue_turn_id", ""),
                    ))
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

    def do_DELETE(self) -> None:
        try:
            self.check_origin()
            path = urlsplit(self.path).path
            library_file = re.fullmatch(r"/api/library/([a-f0-9]{64})", path)
            if library_file and self.conversation:
                self.conversation.delete_library_file(library_file.group(1))
                self.json_response({"deleted": True})
                return
            match = re.fullmatch(r"/api/sessions/([a-f0-9]{32})", path)
            if not match:
                raise ChatError("Not found.", 404)
            session_id = match.group(1)
            if self.conversation:
                self.conversation.delete_session(session_id)
            else:
                self.active_service().delete_session(session_id)
            self.json_response({"deleted": True})
        except ChatError as error:
            self.log_message("Request failed: HTTP %s", error.status)
            self.json_response({"error": str(error)}, error.status)
        except OSError:
            self.log_error("Local storage operation failed during DELETE.")
            self.json_response({"error": "Could not delete the local item. Check storage permissions."}, 500)


def create_service(
    data: dict, *, semantic: bool = True, vector_store: VectorStore | None = None, state_dir: Path | None = None,
    lazy_retrieval: bool = False,
) -> ChatService:
    directory = state_dir if state_dir is not None else state_directory()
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
            store = vector_store if vector_store is not None else SQLiteStore(directory / "content.sqlite3")
            if lazy_retrieval:
                ranker = LazyHybridEvidenceIndex(data, client, directory / "embeddings", vector_store=store)
            else:
                ranker = HybridEvidenceIndex(data, client, directory / "embeddings", vector_store=store)
                ranker.refresh_review_pairs()
            print("Hybrid retrieval configured; task-scoped embeddings are lazy." if lazy_retrieval
                  else "Hybrid semantic index ready.", flush=True)
        except ChatError as error:
            retrieval_error = str(error)
            ranker = None
            print(
                f"Hybrid retrieval unavailable; using explicit lexical-only mode: {retrieval_error}",
                flush=True,
            )
    service = ChatService(
        data, directory / "sessions", client, config_error, ranker, retrieval_error,
    )
    from qa_structure import QAPolicy
    service.qa_policy = QAPolicy()
    from comparison_work import ComparisonPolicy
    service.comparison_policy = ComparisonPolicy()
    from impact_work import ImpactPolicy
    service.impact_policy = ImpactPolicy()
    return service


def main() -> None:
    parser = argparse.ArgumentParser(description="Document impact chatbot; localhost only")
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument("--port", type=int, help="Local-file mode defaults to 8765; OAuth WRS chat requires 8501.")
    parser.add_argument("--wrs-chat", action="store_true", help="Chat-driven document metadata, API relations, comparison and impact")
    parser.add_argument("--windchill-url", default="https://windchilldev.seagate.com/Windchill")
    parser.add_argument("--oauth-config", type=Path, default=ROOT / "api_meeting" / ".env.oauth.local")
    parser.add_argument("--docmgmt-url", help="Explicit same-origin DocMgmt root; defaults to OAuth v5.")
    parser.add_argument("--structure-url", help="Explicit same-origin Structure API objects root.")
    args = parser.parse_args()
    try:
        directory = state_directory()
    except ChatError as error:
        parser.exit(1, f"State configuration failed: {error}\n")
    if args.wrs_chat and args.build_only:
        parser.error("--build-only is for the existing local-file scenario, not interactive WRS mode")
    port = args.port if args.port is not None else 8501 if args.wrs_chat else 8765
    if args.wrs_chat and (port != 8501 or args.windchill_url.rstrip("/") != BASE):
        parser.error("OAuth WRS chat requires port 8501 and the approved windchilldev server.")
    LocalHandler.bridge = None
    LocalHandler.oauth = None
    LocalHandler.conversation = None
    if args.wrs_chat:
        LocalHandler.service = None
        try:
            config = Config.load(args.oauth_config)
            connection = OAuthConnection(config, api_root=args.docmgmt_url, structure_root=args.structure_url)
        except (ProbeError, ChatError) as error:
            parser.exit(1, f"OAuth startup failed: {error}\n")
        LocalHandler.oauth = connection
        LocalHandler.retrieval_configuration = create_service(
            empty_case(), lazy_retrieval=True, state_dir=directory,
        ).status()
        LocalHandler.conversation = WrsConversation(
            args.windchill_url, directory / "wrs-chat",
            lambda data: create_service(data, semantic=True, lazy_retrieval=True, state_dir=directory),
            lambda base: connection, api_root=connection.api_root, structure_root=connection.structure_root,
            fresh_qa_followups=True,
            bounded_analysis=True,
        )
    else:
        data = generate(state_dir=directory)
        if args.build_only:
            return
        LocalHandler.service = create_service(data, state_dir=directory)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), LocalHandler)
    except OSError:
        if LocalHandler.conversation:
            LocalHandler.conversation.close()
        if LocalHandler.oauth:
            LocalHandler.oauth.close()
        parser.exit(1, f"Cannot bind 127.0.0.1:{port}: another instance or service may already be listening. "
                       "Use the existing instance or stop that specific process before restarting; restarting OAuth chat requires signing in again.\n")
    with server:
        host = "localhost" if args.wrs_chat else "127.0.0.1"
        print(f"Open http://{host}:{port} (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            if LocalHandler.conversation:
                if LocalHandler.bridge:
                    LocalHandler.bridge.close()
                LocalHandler.conversation.close()
            if LocalHandler.oauth:
                LocalHandler.oauth.close()


if __name__ == "__main__":
    main()
