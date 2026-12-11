from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import json
import logging
import re
import threading
import time
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from pathlib import Path
from typing import Callable, Protocol

from analysis import verified_parent_sample
from chat import ChatService, SessionStore, now, response_language, validate_shape
from content import ContentAcquisition
from diagnostics import CURRENT, attach, observed, task_run
from evidence import VerifiedEvidence
from llm import ChatError, ModelClient, WRS_PLAN_SCHEMA
from library import DocumentLibrary
from wrs import RELATION_ENDPOINTS, WrsClient, latest_major_pair, latest_major_versions, prepare_case, prepare_documents
from wrs_tasks import ReadBudget, ReadTaskStop, create_task, relation_groups, run_task, task_summary

CASE_ID = "wrs-conversation-v1"
NUMBER = "ST1126-2"
JOB_RETENTION_SECONDS = 600


def localized(question: str, english: str, chinese: str) -> str:
    return chinese if response_language(question) == "Chinese" else english


def file_evidence(document: dict, filename: str, source: dict, acquisition: str) -> dict:
    return {
        "number": document["Number"], "version": document["Version"],
        "object_id": document["ID"], "filename": filename,
        "state": document.get("State", {}).get("Display", ""),
        "sha256": source["sha256"], "bytes": source["bytes"],
        "source_fetched_at": source["fetched_at"], "acquisition": acquisition,
        "saved_to_library": False,
    }


def metadata_relations(tree: dict | None, documents: list[dict], origin: str) -> list[dict]:
    if (
        not tree or tree.get("source") != "windchill_structure_api" or tree.get("origin") != origin
        or tree.get("direction") not in RELATION_ENDPOINTS
        or tree.get("api_direction") != RELATION_ENDPOINTS[tree["direction"]]
    ):
        return []
    identities = {(doc["ID"], doc["Number"], doc["Version"]) for doc in documents}
    return [{
        "root": tree["root_number"], "root_version": tree["root_version"], "root_object_id": tree["root_id"],
        "direction": tree["direction"], "api_direction": tree["api_direction"],
        "related_number": child["number"], "related_version": child["version"],
        "related_object_id": child["object_id"], "fetched_at": tree["fetched_at"],
        "origin": origin, "scope": tree["scope"],
    } for child in tree["children"]
        if (child["object_id"], child["number"], child["version"]) in identities]


class SourceConnection(Protocol):
    def open(self) -> None: ...
    def check(self) -> bool: ...
    def request(self, url: str, binary: bool) -> dict: ...
    def close(self) -> None: ...

class CachedClient(WrsClient):
    def __init__(
        self, base: str, request: Callable, directory: Path, known: list[dict] | None = None,
        library: DocumentLibrary | None = None, reuse_library: bool = True,
        *, api_root: str | None = None, structure_root: str | None = None,
    ):
        super().__init__(base, request, api_root=api_root, structure_root=structure_root)
        self.directory = directory
        self.known = known if known is not None else []
        self.library = library
        self.document_store = library.content_store if library else None
        self.reuse_library = reuse_library
        self.acquisitions: list[dict] = []
        self._state_lock = threading.RLock()

    def _record(
        self, document: dict, name: str, source: dict, method: str, *, filename: str | None = None,
    ) -> tuple[str, dict]:
        record = file_evidence(document, filename or name, source, method)
        record["saved_to_library"] = self.library is not None
        with self._state_lock:
            self.acquisitions.append(record)
        if method != "downloaded" and (trace := CURRENT.get()) is not None:
            trace.skip("download", "original_reused")
        return name, source

    def resolve(self, number: str, version: str) -> dict:
        with self._state_lock:
            matches = [doc for doc in self.known if doc["Number"] == number and doc["Version"] == version]
        if matches:
            if len({doc["ID"] for doc in matches}) != 1:
                raise ChatError("The retained object identity is ambiguous.", 422)
            return matches[0]
        document = super().resolve(number, version)
        with self._state_lock:
            if not any(doc["ID"] == document["ID"] and doc["Version"] == document["Version"] for doc in self.known):
                self.known.append(document)
        return document

    def download(self, document: dict, directory: Path) -> tuple[str, dict]:
        if self.library:
            with self.library.lock:
                retained = self.library.select(document["Number"], document["Version"])
                if retained:
                    if retained["provenance"]["origin"] != self.base or retained["document"]["ID"] != document["ID"]:
                        raise ChatError("The saved version has a different Windchill identity. No source was substituted.", 409)
                    record, path = self.library.file(retained["id"])
                    return self._record(document, str(path), record["provenance"], "library", filename=record["filename"])
            self.library.directory.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="download-", dir=self.library.directory) as temporary:
                folder = Path(temporary)
                name, provenance = super().download(document, folder)
                with self.library.lock:
                    retained = self.library.select(document["Number"], document["Version"])
                    if retained is None:
                        retained = self.library.add(folder / name, provenance, document)
                    elif retained["provenance"]["origin"] != self.base or retained["document"]["ID"] != document["ID"]:
                        raise ChatError("The saved version has a different Windchill identity. No source was substituted.", 409)
                    record, path = self.library.file(retained["id"])
            return self._record(document, str(path), record["provenance"], "downloaded", filename=record["filename"])
        key = hashlib.sha256(document["ID"].encode()).hexdigest()
        folder = self.directory / key
        manifest = folder / "source.json"
        if self.reuse_library and manifest.exists() and not (self.library and self.library.cache_invalidated(document["ID"])):
            try:
                cached = json.loads(manifest.read_text(encoding="utf-8"))
                provenance = cached["provenance"]
                filename = cached["filename"]
                if Path(filename).name != filename:
                    raise ValueError("Invalid cache filename")
                body = (folder / filename).read_bytes()
                if hashlib.sha256(body).hexdigest() != provenance["sha256"]:
                    raise ValueError("Invalid cache hash")
                if (
                    provenance["origin"] != self.base or provenance["object_id"] != document["ID"]
                    or provenance["version"] != document["Version"]
                ):
                    raise ValueError("Invalid cache identity")
                metadata = {
                    "ID": provenance["content_id"], "FileName": provenance["original_filename"],
                    "FileSize": provenance["bytes"],
                }
            except (ValueError, KeyError, TypeError):
                raise ChatError("The retained source cache failed validation. Ask for a fresh version check to reacquire files.", 422) from None
            name, _ = self.store_file(document, metadata, {"encoded": base64.b64encode(body).decode()}, directory)
            if self.library:
                self.library.add(directory / name, provenance, document)
            return self._record(document, name, provenance, "cache")
        folder.mkdir(parents=True, exist_ok=True)
        name, provenance = super().download(document, directory)
        (folder / name).write_bytes((directory / name).read_bytes())
        temporary = manifest.with_suffix(".tmp")
        temporary.write_text(json.dumps({"filename": name, "provenance": provenance}), encoding="utf-8")
        temporary.replace(manifest)
        if self.library:
            self.library.add(directory / name, provenance, document)
        return self._record(document, name, provenance, "downloaded")


def empty_case() -> dict:
    return {
        "case_id": CASE_ID, "parents": {}, "children": [], "changes": [], "pairs": [],
        "missing_references": [], "scenario": {
            "version_source": "No source acquired.", "relationship_source": "No tree queried.",
        },
    }


def explicit_version_check(question: str) -> dict | None:
    match = re.fullmatch(
        r"(?:please\s+)?(?:list|show)\s+(?:the\s+)?(?:latest|most\s+recent|recent)\s+"
        r"(?:2|two)\s+(?:major\s+)?(?:versions|revisions)\s+(?:of|for)\s+"
        r"(?:document\s+)?([A-Za-z0-9][A-Za-z0-9._-]{0,79}?)[?.]?",
        question.strip(), flags=re.IGNORECASE | re.ASCII,
    )
    if not match:
        return None
    return {
        "mode": "version_check", "root": match[1].upper(), "selections": [],
        "query": question.strip(), "freshness": "refresh", "direction": "downstream", "clarification": "",
    }


def validate_wrs_plan(plan: dict) -> None:
    validate_shape(plan, WRS_PLAN_SCHEMA, "routing")
    if not 0 < len(plan["query"].strip()) <= 6000 or len(plan["clarification"]) > 1000:
        raise ChatError("The router returned an invalid query or clarification.")
    if (plan["mode"] == "clarification") != bool(plan["clarification"].strip()):
        raise ChatError("The router returned an inconsistent clarification.")
    if plan["root"] and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", plan["root"]):
        raise ChatError("The router returned an invalid relation root.")
    if plan["mode"] == "impact_analysis" and plan["direction"] != "downstream":
        raise ChatError("Impact analysis requires the root's downstream structure direction.")
    seen = set()
    for selection in plan["selections"]:
        number, version = selection["number"], selection["version"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", number):
            raise ChatError("The router returned an invalid document number.")
        if version and not re.fullmatch(r"[A-Z]+(?:\.[1-9]\d*)?", version):
            raise ChatError("The router returned an unsupported document version.")
        key = (number.upper(), version)
        if key in seen:
            raise ChatError("The router repeated a source selection.")
        seen.add(key)
    if plan["mode"] in {"conversation", "follow_up"} and (
        plan["selections"] or plan["root"] or plan["freshness"] != "reuse"
    ):
        raise ChatError("A conversational answer cannot request source acquisition.")
    if plan["mode"] == "clarification" and (plan["root"] or plan["freshness"] != "reuse"):
        raise ChatError("A clarification can retain selections but cannot request source acquisition.")


def _normalize_followup_scope(plan: dict, question: str, retained: dict) -> dict:
    """Keep parent context intact on child Q&A and promote child conflict drill-downs to focused impact_analysis."""
    tree = retained.get("tree") if isinstance(retained.get("tree"), dict) else None
    parent_num = str(retained.get("number") or "").upper()
    if not tree or not parent_num or tree.get("direction") != "downstream":
        return plan
    child_nums = {
        str(c.get("number") or "").upper()
        for c in (tree.get("children") or [])
        if isinstance(c, dict) and c.get("number")
    }
    if not child_nums:
        return plan

    selections = plan.get("selections") or []
    selected_nums = {s["number"].upper() for s in selections if s.get("number")}

    # 1. Never clobber the active parent root in wrs_context just because document_qa/summary/metadata
    # placed a downstream child number into plan["root"].
    if (
        plan["mode"] in {"document_qa", "document_summary", "metadata"}
        and plan.get("root", "").upper() in child_nums
        and plan.get("root", "").upper() != parent_num
    ):
        plan = {**plan, "root": ""}

    # 2. When the user drills into conflicts/impacts/parent-comparison on specific downstream child(ren)
    # right after parent revisions & downstream tree are established, promote to focused impact_analysis
    # so both the parent revision diff and the child document(s) are analyzed together.
    if (
        plan["mode"] == "document_qa"
        and plan.get("freshness") != "refresh"
        and retained.get("old")
        and retained.get("new")
        and selected_nums
        and selected_nums.issubset(child_nums)
    ):
        combined = f"{question}\n{plan.get('query', '')}"
        asks_conflict_or_parent = (
            bool(re.search(
                r"\b(?:conflicts?|conflicting|impacts?|affect(?:s|ed|ing)?|parent|"
                r"compare|comparison|versus|vs\.?|align(?:ed|ment)?|mismatch(?:es)?)\b|"
                r"\u51b2\u7a81|\u5f71\u54cd|\u7236\u6587\u6863|\u7236\u6587\u4ef6|\u5bf9\u6bd4|\u4e00\u81f4",
                combined,
                re.I,
            ))
            or parent_num in combined.upper()
        )
        if asks_conflict_or_parent:
            plan = {
                **plan,
                "mode": "impact_analysis",
                "root": parent_num,
                "direction": "downstream",
            }
    return plan


def plain_turn(question: str, title: str, summary: str, mode: str, *, limitations: list[str] | None = None) -> dict:
    return {
        "id": uuid.uuid4().hex, "question": question, "created_at": now(),
        "status": "complete", "mode": mode, "model": "Windchill Copilot",
        "duration_ms": 0, "sources": [], "coverage": [], "validation_errors": [],
        "answer": {
            "title": title,
            "markdown": summary,
            "summary": summary,
            "referenced_documents": [],
            "limitations": limitations or [],
            "follow_up_questions": [],
        },
    }


class WrsConversation:
    def __init__(
        self, base: str, directory: Path, service_factory: Callable[[dict], ChatService],
        connection_factory: Callable[[str], SourceConnection], *,
        api_root: str | None = None, structure_root: str | None = None, fresh_qa_followups: bool = False,
        bounded_analysis: bool = False, require_account_workspace: bool = False,
        workspace_service_factory: Callable[[dict, Path], ChatService] | None = None,
    ):
        endpoints = WrsClient(base, lambda url, binary: {}, api_root=api_root, structure_root=structure_root)
        self.base = endpoints.base
        self.api_root = endpoints.api
        self.structure_root = endpoints.structure
        self.root_directory = directory.resolve()
        self.directory = self.root_directory
        self.store: SessionStore | None = None
        self.library: DocumentLibrary | None = None
        self._workspace_id: str | None = None
        self.require_account_workspace = require_account_workspace
        self.workspace_service_factory = workspace_service_factory
        self.service_factory = service_factory
        self.fresh_qa_followups = fresh_qa_followups
        self.bounded_analysis = bounded_analysis
        self.connection_factory = connection_factory
        self.connection: SourceConnection | None = None
        self._client: WrsClient | None = None
        self.metadata_checks: dict[str, dict] = {}
        self.acquisitions: list[dict] = []
        self.refresh_requested = False
        self.stage = "Question understanding"
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wrs-chat")
        self.lock = threading.Lock()
        self.workspace_lock = threading.RLock()
        self.jobs: dict[str, dict] = {}
        self.state = {
            "busy": False, "connected": False,
            "message": "Sign in to Windchill, then ask directly; no file import is needed.",
        }
        if not require_account_workspace:
            self._open_workspace(self.root_directory, None)

    def _open_workspace(self, directory: Path, workspace_id: str | None) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        suffix = "-" + workspace_id[:16] if workspace_id else ""
        case_id = CASE_ID + "-" + hashlib.sha256(self.base.encode()).hexdigest()[:12] + suffix
        self.store = SessionStore(directory / "conversations", case_id)
        self.library = DocumentLibrary(directory / "library", self.base)
        self.library.import_cache(directory / "cache")
        self._workspace_id = workspace_id or "legacy"

    @property
    def workspace_ready(self) -> bool:
        return self.store is not None and self.library is not None

    @property
    def workspace_case_id(self) -> str:
        return self.store.case_id if self.store is not None else ""

    def activate_workspace(self, workspace_id: str) -> None:
        if not isinstance(workspace_id, str) or not re.fullmatch(r"[a-f0-9]{64}", workspace_id):
            raise ChatError("A valid authenticated account workspace is required.", 401)
        with self.workspace_lock:
            if self._workspace_id == workspace_id and self.workspace_ready:
                return
            with self.lock:
                if self.state["busy"]:
                    raise ChatError("Wait until the current answer finishes before changing the account workspace.", 409)
            self._close_workspace()
            self._open_workspace(self.root_directory / "workspaces" / workspace_id, workspace_id)

    def deactivate_workspace(self) -> None:
        with self.workspace_lock:
            with self.lock:
                if self.state["busy"]:
                    raise ChatError("Wait until the current answer finishes before changing the account workspace.", 409)
            self._close_workspace()
            self.directory = self.root_directory
            self.store = None
            self.library = None
            self._workspace_id = None

    def _close_workspace(self) -> None:
        self.store = None
        self.library = None
        self._workspace_id = None
        self._client = None
        self.metadata_checks = {}
        self.acquisitions = []
        self.refresh_requested = False
        self.jobs.clear()
        self._active_read_task = None
        with self.lock:
            self.state["connected"] = False
            self.state["last_task_retrieval"] = "not_executed"
            self.state["message"] = "Sign in to Windchill, then ask directly; no file import is needed."

    def _require_workspace(self) -> None:
        if not self.workspace_ready:
            raise ChatError("Sign in with the account whose workspace you want to access.", 401)

    def _resolve_summary_file(self, document: dict) -> Path | None:
        if self.library is None:
            return None
        provenance = document.get("provenance")
        if not isinstance(provenance, dict):
            return None
        number, version = provenance.get("number"), provenance.get("version")
        if not isinstance(number, str) or not isinstance(version, str) or not number or not version:
            return None
        if provenance.get("origin") != self.base:
            raise ChatError("The summary source belongs to a different Windchill origin.", 409)
        retained = self.library.select(number, version)
        if retained is None:
            return None
        saved = retained["provenance"]
        if any(saved.get(key) != provenance.get(key)
               for key in ("origin", "object_id", "number", "version", "sha256", "bytes")):
            raise ChatError("The saved file does not match the selected document version. No substitute was used.", 409)
        _record, path = self.library.file(retained["id"])
        return path

    def _create_service(self, data: dict) -> ChatService:
        if self.workspace_service_factory is not None:
            service = self.workspace_service_factory(data, self.directory)
        else:
            service = self.service_factory(data)
        service.summary_file_resolver = self._resolve_summary_file
        return service

    def status(self) -> dict:
        with self.lock:
            result = dict(self.state)
        result["workspace_ready"] = self.workspace_ready
        result["case_id"] = self.workspace_case_id
        return result

    def progress(self, message: str) -> None:
        with self.lock:
            self.state["message"] = message

    def snapshot(self, session_id: str, requested: str = "") -> dict | None:
        self._require_workspace()
        session = self.store.load(session_id)
        snapshot_id = session.get("wrs_context", {}).get("snapshot_id")
        if requested:
            allowed = {turn.get("snapshot_id") for turn in session["turns"]} | {snapshot_id}
            if requested not in allowed:
                raise ChatError("This source snapshot does not belong to the conversation.", 403)
            snapshot_id = requested
        if not snapshot_id:
            return None
        if not re.fullmatch(r"[a-f0-9]{20}", snapshot_id):
            raise ChatError("The conversation contains an invalid snapshot identity.", 500)
        path = self.directory / "snapshots" / (snapshot_id + ".json")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            raise ChatError("The retained source snapshot cannot be read.", 500) from None
        return self.library.restore_case(data)

    def delete_session(self, session_id: str) -> None:
        self._require_workspace()
        with self.lock:
            if self.state["busy"]:
                raise ChatError("Wait until the current answer finishes before deleting a conversation.", 409)
            self.store.delete(session_id)

    def delete_library_file(self, identity: str) -> None:
        self._require_workspace()
        with self.lock:
            if self.state["busy"]:
                raise ChatError("Wait until the current answer finishes before deleting a library file.", 409)
            self.library.delete(identity)

    def ask(self, session_id: str, question: str, *, continue_turn_id: str = "") -> dict:
        self._require_workspace()
        if not isinstance(question, str) or not 0 < len(question.strip()) <= 6000:
            raise ChatError("Enter a question between 1 and 6,000 characters.", 400)
        if not isinstance(continue_turn_id, str) or continue_turn_id and not re.fullmatch(r"[a-f0-9]{32}", continue_turn_id):
            raise ChatError("A valid saved turn ID is required for continuation.", 400)
        self.store.load(session_id)
        future = self._submit(session_id, question.strip(), continue_turn_id=continue_turn_id)
        return future.result()

    def _submit(self, session_id: str, question: str, *, continue_turn_id: str = "",
                    on_batch: Callable[[int, dict], None] | None = None):
        with self.lock:
            if self.state["busy"]:
                raise ChatError("A WRS answer is still running. Check status before retrying; do not submit a duplicate.", 409)
            self.state.update(busy=True, message="Understanding the question and conversation context…")
        try:
            future = self.executor.submit(self._ask, session_id, question, continue_turn_id=continue_turn_id,
                                          on_batch=on_batch)
        except RuntimeError:
            with self.lock:
                self.state.update(busy=False, message="The worker could not start; retry after restarting the service.")
            raise ChatError("The WRS worker could not start. Restart the service and sign in again.", 503) from None
        return future

    def ask_async(self, session_id: str, question: str, *, continue_turn_id: str = "") -> dict:
        self._require_workspace()
        if not isinstance(question, str) or not 0 < len(question.strip()) <= 6000:
            raise ChatError("Enter a question between 1 and 6,000 characters.", 400)
        if not isinstance(continue_turn_id, str) or continue_turn_id and not re.fullmatch(r"[a-f0-9]{32}", continue_turn_id):
            raise ChatError("A valid saved turn ID is required for continuation.", 400)
        self.store.load(session_id)
        job_id = uuid.uuid4().hex
        with self.lock:
            self.jobs[job_id] = {
                "future": None, "started": now(), "finished_monotonic": None,
                "session": None, "message": "", "progress": [], "batches_total": 0,
            }
            self._prune_jobs()

        def on_batch(batch_number: int, snapshot: dict) -> None:
            with self.lock:
                job = self.jobs.get(job_id)
                if job is None:
                    return
                job["batches_total"] = max(job["batches_total"], batch_number)
                existing = [p for p in job.get("progress", []) if p.get("batch") != batch_number]
                existing.append(snapshot)
                job["progress"] = existing
                done = sum(1 for p in job["progress"] if p.get("status") in {"completed", "failed"})
                job["message"] = f"Downstream analysis {done}/{job['batches_total']} batch(es) complete."
        try:
            future = self._submit(session_id, question.strip(), continue_turn_id=continue_turn_id, on_batch=on_batch)
        except BaseException:
            with self.lock:
                self.jobs.pop(job_id, None)
            raise
        with self.lock:
            if job_id in self.jobs:
                self.jobs[job_id]["future"] = future
        return {"accepted": True, "job_id": job_id}

    def _prune_jobs(self) -> None:
        # Release finished Futures after a retention window so completed results stay
        # pollable long enough to be consumed while not accumulating indefinitely.
        cutoff = time.monotonic() - JOB_RETENTION_SECONDS
        stale = [
            job_id for job_id, job in self.jobs.items()
            if job["finished_monotonic"] is not None and job["finished_monotonic"] < cutoff
        ]
        for job_id in stale:
            self.jobs.pop(job_id, None)

    def job(self, job_id: str) -> dict:
        self._require_workspace()
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                raise ChatError("No known background analysis job with that identity.", 404)
            future = job["future"]
            message = job.get("message") or self.state["message"]
            if future is None:
                return {"job_id": job_id, "status": "running", "message": message,
                        "progress": [], "batches_total": 0}
            if job["finished_monotonic"] is None and future.done():
                job["finished_monotonic"] = time.monotonic()
            if job["finished_monotonic"] is not None:
                if future.exception() is not None:
                    return {"job_id": job_id, "status": "error", "error": self._job_error(future)}
                if job["session"] is None:
                    job["session"] = future.result()
                result = {"job_id": job_id, "status": "done", "session": job["session"]}
                if message:
                    result["message"] = message
                return result
            return {"job_id": job_id, "status": "running", "message": message,
                    "progress": list(job.get("progress", [])), "batches_total": job.get("batches_total", 0)}

    @staticmethod
    def _job_error(future) -> str:
        error = future.exception()
        if isinstance(error, ChatError):
            return str(error)
        if isinstance(error, Exception):
            return f"Background analysis failed: {error}"
        return "Background analysis failed without a specific error."

    def _connect(self) -> WrsClient:
        if self.connection is None:
            self.connection = self.connection_factory(self.base)
        self.connection.open()
        if not self.connection.check():
            raise ChatError("The Windchill connection is not authenticated. Sign in and retry; no file import is needed.", 401)
        with self.lock:
            self.state["connected"] = True
        return WrsClient(
            self.base, self.connection.request, api_root=self.api_root, structure_root=self.structure_root,
        )

    def _live(self) -> WrsClient:
        if self._client is None:
            self.stage = "Windchill connection and retrieval"
            self.progress("Verifying Windchill access and reading the requested data…")
            self._client = self._connect()
        return self._client

    @observed("source_resolution")
    def _document(self, context: dict, number: str, version: str = "") -> dict:
        catalog = context.setdefault("document_rows", {})
        if number not in catalog:
            catalog[number] = self._live().documents(number)
            context["queried_at"] = now()
            if catalog[number]:
                latest = latest_major_versions(catalog[number], number)[-1]
                self.metadata_checks[number] = {
                    "number": number, "queried_at": context["queried_at"],
                    "latest_visible_version": latest["Version"], "latest_object_id": latest["ID"],
                }
        rows = catalog[number]
        if not rows:
            raise ChatError(f"No visible document records were returned for {number}.", 422)
        if version and "." in version:
            exact = [row for row in rows if row.get("Version") == version]
            if not exact:
                document = self._live().resolve(number, version)
                rows.append(document)
                exact = [document]
            identities = {row.get("ID") for row in exact}
            if len(identities) != 1 or None in identities:
                raise ChatError("The explicitly requested document version is ambiguous.", 422)
            return exact[0]
        selected = [row for row in rows if row.get("Revision") == version] if version else rows
        if not selected:
            raise ChatError(f"{number} {version}: no visible requested revision. No version was substituted.", 422)
        return latest_major_versions(selected, number)[-1]

    def _root(self, context: dict) -> dict:
        number = context.get("number", NUMBER)
        if not context.get("rows") and context.get("old") and context.get("new"):
            context["rows"] = [context["old"], context["new"]]
        if not context.get("rows"):
            latest = self._document(context, number, context.get("root_version", ""))
            rows = context["document_rows"][number]
            # Older sessions may already pin a version; do not silently move that pin.
            if context.get("new") and context["new"]["ID"] != latest["ID"]:
                raise ChatError("The retained version differs from the current query. Explicitly request the latest version to continue; the existing snapshot was preserved.", 409)
            context.update(rows=rows, new=latest, queried_at=now())
        context.setdefault("cache_id", uuid.uuid4().hex)
        return context["new"]

    def _pair(self, context: dict) -> tuple[dict, dict]:
        self._root(context)
        old, new = latest_major_pair(context["rows"], context.get("number", NUMBER))
        context.update(old=old, new=new)
        return old, new

    def _tree(self, context: dict, direction: str = "downstream") -> dict:
        root = self._root(context)
        tree = context.get("tree")
        if (
            not tree or tree.get("source") != "windchill_structure_api"
            or tree.get("root_id") != root["ID"] or tree.get("direction") != direction
        ):
            self.stage = "Structure API retrieval"
            self.progress(f"Reading {direction} relations of {root['Number']} {root['Version']} through the API…")
            tree = self._live().tree(root, direction)
            context["tree"] = tree
            known = context.setdefault("resolved", [])
            for document in tree["documents"]:
                if not any(doc["ID"] == document["ID"] for doc in known):
                    known.append(document)
        return context["tree"]

    def _selections(self, plan: dict, context: dict) -> list[dict]:
        requested = plan["selections"]
        if not requested:
            requested = (
                self._tree(context)["children"] if plan["mode"] == "impact_analysis"
                else context.get("active_selections") or [{"number": context.get("number", NUMBER), "version": ""}]
            )
        result = []
        ContentAcquisition.check_count(len(requested))
        for selection in requested:
            number, version = selection["number"].upper(), selection["version"]
            if plan["mode"] == "impact_analysis":
                tree = self._tree(context)
                matches = [child for child in tree["children"] if child["number"].upper() == number]
                if len(matches) != 1:
                    raise ChatError(f"{number} is not in the root's returned direct downstream API relations.", 422)
                exact = {"number": matches[0]["number"], "version": matches[0]["version"]}
                if version and version not in {exact["version"], exact["version"].split(".")[0]}:
                    raise ChatError(f"Requested {number} {version} is outside the API relation scope; the available version is {exact['version']}. No version was silently substituted.", 422)
            else:
                document = self._document(context, number, version)
                exact = {"number": document["Number"], "version": document["Version"]}
                known = context.setdefault("resolved", [])
                if not any(doc["ID"] == document["ID"] for doc in known):
                    known.append(document)
            if exact in result:
                raise ChatError("Multiple requested selections resolved to the same version.", 422)
            result.append(exact)
        return result

    def _cached_client(self, context: dict, *, refresh: bool = False) -> CachedClient:
        if not re.fullmatch(r"[a-f0-9]{32}", context["cache_id"]):
            raise ChatError("Invalid retained cache identity.", 500)
        known = context.setdefault("resolved", [])
        for doc in context.get("rows", []):
            if not any(item["ID"] == doc["ID"] for item in known):
                known.append(doc)
        client = CachedClient(
            self.base, lambda url, binary: self._live().request(url, binary),
            self.directory / "cache" / context["cache_id"], known, self.library,
            reuse_library=not refresh,
            api_root=self.api_root, structure_root=self.structure_root,
        )
        client.acquisitions = self.acquisitions
        return client

    def _execution_evidence(self, documents: list[dict]) -> dict:
        files = []
        for doc in documents:
            source = doc["provenance"]
            acquired = next((
                item for item in reversed(self.acquisitions)
                if item["object_id"] == source["object_id"] and item["sha256"] == source["sha256"]
            ), None)
            if acquired:
                record = dict(acquired)
            else:
                record = file_evidence(
                    {"Number": source["number"], "Version": source["version"],
                     "ID": source["object_id"], "State": source["state"]},
                    doc["filename"], source, "snapshot",
                )
                saved = self.library.select(source["number"], source["version"])
                if saved and saved["provenance"]["object_id"] == source["object_id"] and saved["provenance"]["sha256"] == source["sha256"]:
                    self.library.file(saved["id"])
                    record["saved_to_library"] = True
            check = self.metadata_checks.get(source["number"])
            record["latest_visible_verified"] = bool(check and check["latest_object_id"] == source["object_id"])
            files.append(record)
        return {
            "origin": self.base, "refresh_requested": self.refresh_requested,
            "metadata_checks": list(self.metadata_checks.values()), "files": files,
        }

    def _save_snapshot(self, session: dict, context: dict, data: dict) -> None:
        snapshots = self.directory / "snapshots"
        snapshots.mkdir(exist_ok=True)
        path = snapshots / (data["case_id"] + ".json")
        if path.exists():
            saved = self.library.restore_case(json.loads(path.read_text(encoding="utf-8")))
            if ({key: value for key, value in saved.items() if key != "generated_at"}
                    != {key: value for key, value in data.items() if key != "generated_at"}):
                raise ChatError("Retained snapshot identity collision; no historical snapshot was overwritten.", 409)
        else:
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.library.reference_case(data), ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
        context["snapshot_id"] = data["case_id"]
        session["wrs_context"] = context
        self.store.save(session)

    def _run_analysis(
        self, session: dict, question: str, data: dict, plan: dict, ids: list[str],
        previous: dict | None = None, tool_result: dict | None = None,
        on_batch: Callable[[int, dict], None] | None = None,
    ) -> dict:
        self.stage = "Retrieval and Copilot response generation"
        self.progress("Preparing follow-up response…" if previous else "Reading relevant document sections and drafting response…")
        service = self._create_service(data)
        service.on_batch = on_batch
        service.missing_impact_targets = [
            item for item in data.get("missing_children", [])
            if not plan["selections"] or any(
                item["number"].upper() == s["number"].upper()
                and s["version"] in {"", item["version"], item["version"].split(".")[0]}
                for s in plan["selections"]
            )
        ]
        service.store = SessionStore(self.directory / "analysis_sessions", data["case_id"])
        service.store.save({**session, "case_id": data["case_id"]})
        legacy_mode = plan["mode"] if plan["mode"] in {
            "conversation", "clarification", "document_qa", "document_summary", "change_summary", "impact_analysis",
        } else "conversation"
        inner = {
            "mode": "document_qa" if previous else legacy_mode,
            "document_ids": ids,
            "change_ids": list(dict.fromkeys(re.findall(r"\bCHG-\d+\b", question.upper())))
                if legacy_mode in {"change_summary", "impact_analysis"} else [],
            "query": plan["query"], "clarification": "",
        }
        documents = [*data["parents"].values(), *data["children"]]
        if previous:
            retained_ids = {source["document_id"] for source in previous["sources"]}
            documents = [doc for doc in documents if doc["id"] in retained_ids]
        elif legacy_mode in {"change_summary", "impact_analysis"}:
            documents = [
                *data["parents"].values(),
                *[doc for doc in data["children"] if legacy_mode == "impact_analysis" and doc["id"] in ids],
            ]
        elif legacy_mode in {"document_qa", "document_summary"} and ids:
            documents = [doc for doc in documents if doc["id"] in ids]
        if (trace := CURRENT.get()) is not None:
            trace.add_documents(documents)
            if documents and not self.acquisitions:
                trace.skip("acquisition", "retained_snapshot")
                trace.skip("download", "retained_snapshot")
                trace.skip("parsing", "retained_snapshot")
            if legacy_mode in {"change_summary", "impact_analysis"}:
                trace.skip("diff", "precomputed_snapshot_diff")
        execution = self._execution_evidence(documents) if documents else None
        result = service.ask(
                    session["id"], question, plan=inner, evidence_turn=previous, tool_result=tool_result,
                    execution_evidence=execution,
                    verified_evidence=VerifiedEvidence(session, self.base).context(),
                )
        turn = result["turns"][-1]
        with self.lock:
            self.state["last_task_retrieval"] = turn.get("retrieval_method", "not_applicable")
        if data["case_id"] != CASE_ID:
            turn["snapshot_id"] = data["case_id"]
        if previous:
            turn["mode"] = "follow_up"
        elif plan["mode"] not in {
            "conversation", "clarification", "document_qa", "document_summary", "change_summary", "impact_analysis",
        }:
            turn["mode"] = plan["mode"]
        return turn

    def _tool_reply(
        self, session: dict, question: str, plan: dict, mode: str,
        result: dict, verified_details: list[str],
    ) -> dict:
        del verified_details
        reply_plan = {
            **plan, "mode": "conversation", "selections": [], "freshness": "reuse",
            "root": "", "direction": "downstream",
            "query": f"Answer the user's question clearly using the verified {mode} Windchill result.",
            "clarification": "",
        }
        turn = self._run_analysis(
            session, question, empty_case(), reply_plan, [],
            tool_result={"operation": mode, "result": result},
        )
        turn["mode"] = mode
        turn["tool_evidence"] = result
        body = turn["answer"].get("markdown") or turn["answer"].get("summary", "")
        turn["answer"]["markdown"] = body
        turn["answer"]["summary"] = body
        return turn

    def _read_task(self, session: dict, question: str, plan: dict, client: ModelClient, catalog: dict,
                   history: list[dict], groups: dict) -> dict:
        self.stage = "Read-only task planning"
        self.progress("Planning the complete document scope and read-only query steps…")
        if plan["selections"]:
            session["read_task_draft"] = {"goal": question, "targets": deepcopy(plan["selections"])}
            self.store.save(session)
        spec = client.plan_read_task(question, catalog, history, plan)
        task = create_task(spec, plan, groups, session.get("read_task"), self.base)
        session.pop("read_task_draft", None)
        session["read_task"] = task
        self._active_read_task = task
        budget: ReadBudget | None = None

        def persist() -> None:
            session["updated_at"] = now()
            self.store.save(session)

        def query(target: dict, definition: dict) -> dict:
            nonlocal budget
            if budget is None:
                try:
                    source = self._live()
                except ChatError as error:
                    raise ReadTaskStop(str(error), error.status) from error
                budget = ReadBudget(source.request, task)
                self._client = WrsClient(
                    self.base, budget, api_root=self.api_root, structure_root=self.structure_root,
                )
            budget.check()
            document = self._document(task_context, target["number"], target["version"])
            result = {
                "number": document["Number"], "version": document["Version"],
                "object_id": document["ID"], "queried_at": self.metadata_checks[document["Number"]]["queried_at"],
            }
            if definition["tool"] == "metadata":
                result.update(name=document.get("Name", ""), state=document.get("State", {}).get("Display", ""),
                              last_modified=document.get("LastModified", ""))
            else:
                key = (document["ID"], definition["direction"])
                if key not in trees:
                    trees[key] = self._live().tree(document, definition["direction"])
                tree = trees[key]
                result.update(
                    direction=tree["direction"], api_direction=tree["api_direction"],
                    direct_child_count=len(tree["children"]), children=tree["children"],
                    fetched_at=tree["fetched_at"], coverage=tree["coverage"],
                )
            return result

        self.stage = "Read-only task execution"
        task_context: dict = {}
        trees: dict = {}
        run_task(task, query, persist, self.progress)
        if task.get("error_status") in {401, 403}:
            with self.lock:
                self.state["connected"] = False
        result = task_summary(task)
        counts = task["progress"]
        details = [localized(
            question,
            f"Task {task['status']}: {counts['succeeded']}/{counts['total']} operations succeeded; "
            f"{counts['failed']} failed, {counts['pending']} pending; "
            f"{counts['steps_completed']}/{counts['steps_total']} steps complete.",
            f"任务状态 {task['status']}：{counts['succeeded']}/{counts['total']} 项操作成功；"
            f"{counts['failed']} 项失败，{counts['pending']} 项待处理；"
            f"{counts['steps_completed']}/{counts['steps_total']} 个步骤完成。",
        )]
        result["disclaimer"] = localized(
            question,
            "Counts cover accessible direct relations under the API's version configuration, not recursive totals "
            "or a permission-independent guarantee. Structural links are not proof of business impact. "
            "Full requested lists and per-item errors are retained in the task evidence card and export.",
            "数量仅代表 API 版本配置下可见的直接关系，不是递归总数或不受权限影响的完整性保证。"
            "结构关系不能证明业务影响。完整列表和逐项错误保存在任务证据卡及导出中。",
        )
        turn = self._tool_reply(session, question, plan, "tool_task", result, details)
        turn["task_evidence"] = deepcopy(task)
        return turn

    def _library_answer(self, session: dict, question: str, plan: dict, context: dict) -> dict | None:
        mode = plan["mode"]
        if mode not in {"document_qa", "document_summary", "change_summary"} or plan["freshness"] == "refresh":
            return None
        requested = plan["selections"] or (
            context.get("active_selections", []) if mode in {"document_qa", "document_summary"} else []
        ) or [{"number": context.get("number", NUMBER), "version": ""}]
        ContentAcquisition.check_count(len(requested))
        records = []
        if mode == "change_summary" and len(requested) == 1 and not requested[0]["version"]:
            number = requested[0]["number"].upper()
            saved = [row for row in self.library.list() if row["document"]["Number"].upper() == number]
            if not saved:
                return None
            majors = latest_major_versions([row["document"] for row in saved], saved[0]["document"]["Number"])
            if len(majors) < 2:
                return None
            requested = [{"number": number, "version": doc["Version"]} for doc in majors[-2:]]
        for item in requested:
            record = self.library.select(item["number"], item["version"])
            if record is None:
                return None
            records.append(record)
        if mode == "change_summary" and (
            len(records) != 2 or records[0]["document"]["Number"] != records[1]["document"]["Number"]
            or records[0]["id"] == records[1]["id"]
        ):
            raise ChatError("Choose two different saved versions of the same document for comparison.", 422)
        selections = [{"number": row["document"]["Number"], "version": row["document"]["Version"]} for row in records]
        context.setdefault("cache_id", uuid.uuid4().hex)
        known = context.setdefault("resolved", [])
        for row in records:
            if not any(doc["ID"] == row["document"]["ID"] for doc in known):
                known.append(row["document"])
        client = self._cached_client(context)
        self.stage = "Shared library retrieval"
        self.progress("Using saved file versions from the shared document library…")
        if mode == "change_summary":
            old, new = selections
            data = prepare_case(client, self.directory / "cases", {
                "number": old["number"], "old_version": old["version"], "new_version": new["version"],
                "children": [],
            }, self.progress, allow_batched_changes=self.bounded_analysis)
            ids = []
        else:
            data = prepare_documents(client, self.directory / "cases", selections, context.get("number", NUMBER), self.progress)
            ids = [doc["id"] for doc in [*data["parents"].values(), *data["children"]]]
        self._save_snapshot(session, context, data)
        context["active_selections"] = selections
        turn = self._run_analysis(session, question, data, plan, ids)
        return turn

    def _summary_answer(self, session: dict, question: str, plan: dict, context: dict) -> dict:
        requested = plan["selections"] or context.get("active_selections") or [
            {"number": context.get("number", NUMBER), "version": ""},
        ]
        ContentAcquisition.check_count(len(requested))
        selections, failures = [], []
        context.setdefault("cache_id", uuid.uuid4().hex)
        for item in requested:
            try:
                record = self.library.select(item["number"], item["version"]) if plan["freshness"] != "refresh" else None
                doc = record["document"] if record else self._document(context, item["number"], item["version"])
                known = context.setdefault("resolved", [])
                if not any(d["ID"] == doc["ID"] for d in known):
                    known.append(doc)
                exact = {"number": doc["Number"], "version": doc["Version"]}
                if exact in selections:
                    raise ChatError("Multiple summary targets resolve to the same exact version.", 409)
                selections.append(exact)
            except ChatError as error:
                if error.status in {401, 403, 409}:
                    raise
                failures.append({**item, "stage": "metadata_resolution", "error_type": type(error).__name__,
                                 "reason": "Requested version could not be resolved; no version was substituted."})
        cached = self._cached_client(context, refresh=plan["freshness"] == "refresh")
        data = prepare_documents(cached, self.directory / "cases", selections, context.get("number", NUMBER),
                                 self.progress, context.get("tree"), allow_partial=True)
        if failures:
            data.setdefault("summary_failures", []).extend(failures)
            data["case_id"] = hashlib.sha256(json.dumps(
                [data["case_id"], failures], sort_keys=True).encode()).hexdigest()[:20]
        self._save_snapshot(session, context, data)
        context["active_selections"] = requested
        session["wrs_context"] = context
        ids = [doc["id"] for doc in [*data["parents"].values(), *data["children"]]]
        return self._run_analysis(session, question, data, plan, ids)

    def _answer(self, session: dict, question: str, plan: dict, context: dict,
                on_batch: Callable[[int, dict], None] | None = None) -> dict:
        mode = plan["mode"]
        number = context.get("number", NUMBER)
        if mode == "clarification":
            return plain_turn(question, localized(question, "Clarification", "确认一下"), plan["clarification"], mode)
        if mode == "conversation":
            return self._run_analysis(session, question, empty_case(), plan, [])
        if mode == "document_summary":
            return self._summary_answer(session, question, plan, context)
        if mode == "follow_up" and self.fresh_qa_followups:
            explanation = bool(re.search(
                r"\b(?:explain|clarify|rephrase|translate|repeat)\b.*(?:answer|that|again|previous|above)|"
                r"(?:解释|翻译).*(?:回答|刚才|上面)|再说一遍", question, re.I,
            ))
            new_content = bool(re.search(
                r"\b(?:body|clause|section|purpose|scope|requirements?|exceptions?|conditions?|definition)\b|"
                r"正文|章节|目的|范围|条款|例外|条件|定义", question, re.I,
            ))
            if not explanation or new_content:
                return self._answer(session, question, {**plan, "mode": "document_qa"}, context)
        if mode == "follow_up":
            previous = next((turn for turn in reversed(session["turns"]) if turn["status"] == "complete"), None)
            if not previous:
                return plain_turn(
                    question,
                    localized(question, "Clarification", "确认一下"),
                    localized(question, "Which document or previous answer would you like me to explain?",
                              "你想让我解释哪份文档或哪一条回答？"),
                    "clarification",
                )
            if not previous.get("sources"):
                reply_plan = {**plan, "mode": "conversation"}
                turn = self._run_analysis(session, question, empty_case(), reply_plan, [])
                turn["mode"] = "follow_up"
                return turn
            data = self.snapshot(session["id"], previous["snapshot_id"])
            if data is None:
                raise ChatError("The previous answer's source snapshot is unavailable.", 500)
            return self._run_analysis(session, question, data, plan, [], previous)

        library_turn = self._library_answer(session, question, plan, context)
        if library_turn is not None:
            return library_turn

        if mode == "version_check":
            self._root(context)
            majors = latest_major_versions(context["rows"], number)
            old = majors[-2] if len(majors) > 1 else None
            new = majors[-1]
            previous_context = session.get("wrs_context", {})
            previous_major = (
                previous_context.get("new", {}).get("Revision")
                if previous_context.get("number", NUMBER) == number else None
            )
            result = {
                "number": number, "previous_major": old["Revision"] if old else None, "latest_major": new["Revision"],
                "old_version": old["Version"] if old else None, "latest_version": new["Version"],
                "old_state": old.get("State", {}).get("Display", localized(question, "Not provided", "未提供")) if old else None,
                "latest_state": new.get("State", {}).get("Display", localized(question, "Not provided", "未提供")),
                "same_major_as_previous_check": previous_major == new["Revision"],
                "queried_at": context["queried_at"],
                "has_comparison_baseline": old is not None,
                "disclaimer": localized(
                    question,
                    "A currently visible version does not prove that the document was released or became effective today.",
                    "当前可见版本不代表今天发布或正式生效。",
                ),
            }
            verified_details = [localized(
                question,
                f"Latest major revision: {new['Revision']} · {new['Version']}",
                f"最新大版本 {new['Revision']} · {new['Version']}",
            )]
            if result["same_major_as_previous_check"]:
                verified_details.insert(0, localized(
                    question,
                    f"No new major revision since the previous check; current iteration: {new['Version']}.",
                    f"自上次检查没有新增大版本；当前迭代：{new['Version']}。",
                ))
            if old:
                verified_details.insert(0, localized(
                    question, f"Major revision change: {old['Revision']} → {new['Revision']}",
                    f"大版本变化：{old['Revision']} → {new['Revision']}",
                ))
                verified_details.insert(1, localized(
                    question, f"Version change: {old['Version']} → {new['Version']}",
                    f"版本变化：{old['Version']} → {new['Version']}",
                ))
                verified_details.append(localized(
                    question, f"Previous state: {result['old_state']}",
                    f"旧状态：{result['old_state']}",
                ))
            else:
                result["disclaimer"] += localized(
                    question,
                    " Only one major revision is currently visible, so no before-and-after comparison is possible.",
                    " 当前只看到一个大版本，不能据此比较更新前后差异。",
                )
            verified_details.append(localized(
                question, f"Current state: {result['latest_state']}",
                f"当前状态：{result['latest_state']}",
            ))
            turn = self._tool_reply(
                session, question, plan, mode, result, [*verified_details, str(result["latest_state"])],
            )
            turn["version_evidence"] = {"old": old, "new": new, "queried_at": context["queried_at"]}
            return turn
        if mode in {"tree_count", "tree_list"}:
            direction = plan["direction"]
            tree = self._tree(context, direction)
            children = tree["children"] if mode == "tree_list" else [
                {key: child[key] for key in ("number", "version", "object_id")}
                for child in tree["children"][:12]
            ]
            result = {
                "root": number, "root_version": tree["root_version"],
                "origin": self.base, "direction": direction, "api_direction": tree["api_direction"],
                "view": tree["view"], "scope": tree["scope"],
                "root_excluded": True, "direct_child_count": len(tree["children"]),
                "children": children, "children_complete": len(children) == len(tree["children"]),
                "fetched_at": tree["fetched_at"], "coverage": tree["coverage"],
            }
            details = [localized(
                question, f"{number} {tree['root_version']} · {direction}",
                f"{number} {tree['root_version']} · {'下游' if direction == 'downstream' else '上游'}",
            ), localized(
                question, f"Direct {direction} count: {len(tree['children'])}",
                f"直接{'下游' if direction == 'downstream' else '上游'}数量：{len(tree['children'])}",
            )]
            if mode == "tree_list":
                details.extend(f"{child['number']} · {child['version']}" for child in tree["children"])
            context["relation_direction"] = direction
            turn = self._tool_reply(session, question, plan, mode, result, details)
            turn["tree_evidence"] = tree
            return turn
        if mode == "metadata":
            selections = self._selections(plan, context)
            client = self._cached_client(context)
            docs = [client.resolve(item["number"], item["version"]) for item in selections]
            records = [{
                "number": doc["Number"],
                "name": doc.get("Name", localized(question, "Name not provided", "名称未提供")),
                "revision": doc.get("Revision"), "version": doc["Version"],
                "state": doc.get("State", {}).get("Display", localized(question, "State not provided", "状态未提供")),
                "last_modified": doc.get("LastModified", localized(question, "Not provided", "未提供")),
            } for doc in docs]
            context["active_selections"] = selections
            relation_tree = context.get("tree") or session.get("wrs_context", {}).get("tree")
            turn = self._tool_reply(
                session, question, plan, mode,
                {"records": records, "relations": metadata_relations(relation_tree, docs, self.base),
                 "queried_at": context["queried_at"],
                 "disclaimer": localized(
                     question,
                     "Lifecycle state is metadata and does not establish formal effectiveness.",
                     "生命周期状态是元数据，不等同正式生效判定。",
                 )},
                [
                    f"{record['number']} {record['version']} · {record['state']}"
                    for record in records
                ],
            )
            turn["version_evidence"] = {"documents": docs, "queried_at": context["queried_at"]}
            return turn

        if mode in {"change_summary", "impact_analysis"}:
            parent_selections = [s for s in plan["selections"] if s["number"].upper() == number.upper()]
            if (mode == "change_summary" and len(plan["selections"]) == 2) or (
                    mode == "impact_analysis" and parent_selections):
                requested_pair = plan["selections"] if mode == "change_summary" else parent_selections
                if len(requested_pair) != 2 or any(not item["version"] for item in requested_pair):
                    raise ChatError("Select two explicit versions or request the latest major pair.", 422)
                exact_pair = self._selections({**plan, "mode": "change_summary", "selections": requested_pair}, context)
                old, new = [self._document(context, item["number"], item["version"]) for item in exact_pair]
                context.update(old=old, new=new)
            else:
                old, new = self._pair(context)
            selections = [] if mode == "change_summary" else self._selections({
                **plan, "selections": [s for s in plan["selections"] if s not in parent_selections],
            }, context)
            if mode == "change_summary" and any(item["version"] and item["version"] not in {
                old["Version"], old["Revision"], new["Version"], new["Revision"],
            } for item in plan["selections"]):
                raise ChatError("Only the latest two major revisions are supported for comparison. The explicitly requested versions were not substituted.", 422)
            if mode == "impact_analysis" and (not selections or any(item["number"] == number for item in selections)):
                raise ChatError("No direct downstream documents were selected for analysis. This does not establish that there is no impact; specify a downstream document number.", 422)
            wanted = [{"number": number, "version": old["Version"]}, {"number": number, "version": new["Version"]}, *selections]
        else:
            selections = self._selections(plan, context)
            wanted = selections
        data = self.snapshot(session["id"])
        available = {(doc["provenance"]["number"], doc["provenance"]["version"]): doc
                     for doc in [*data["parents"].values(), *data["children"]]} if data else {}
        suitable = data is not None and all((item["number"], item["version"]) in available for item in wanted)
        if suitable:
            suitable = not any(
                self.library.is_deleted(available[(item["number"], item["version"])]["provenance"]["object_id"])
                for item in wanted
            )
        suitable = suitable and (mode in {"document_qa", "document_summary"} or data["source_mode"] != "wrs_documents")
        if suitable and mode in {"change_summary", "impact_analysis"} and verified_parent_sample(
            data["parents"]["old"].get("provenance", {}), data["parents"]["new"].get("provenance", {}),
        ):
            suitable = data["scenario"].get("analysis_profile") == "verified_st1126_ac_ad"
        if mode == "impact_analysis":
            retained_tree = data["scenario"].get("document_tree", {}) if data else {}
            suitable = suitable and (
                retained_tree.get("root_id") == context["new"]["ID"]
                and retained_tree.get("direction") == "downstream"
                and retained_tree.get("source") == "windchill_structure_api"
            )
        if not suitable or plan["freshness"] == "refresh":
            self.stage = "Document retrieval and parsing"
            cached = self._cached_client(context, refresh=plan["freshness"] == "refresh")
            if mode in {"document_qa", "document_summary"}:
                data = prepare_documents(cached, self.directory / "cases", wanted, number, self.progress, context.get("tree"))
            else:
                data = prepare_case(cached, self.directory / "cases", {
                    "number": number, "old_version": old["Version"], "new_version": new["Version"],
                    "children": selections,
                }, self.progress, tree=context.get("tree") if mode == "impact_analysis" else None,
                    major_revisions=not (len(parent_selections) == 2 or
                                         mode == "change_summary" and len(plan["selections"]) == 2),
                    allow_batched_changes=self.bounded_analysis,
                    allow_partial_children=self.bounded_analysis and mode == "impact_analysis")
            self._save_snapshot(session, context, data)
        ids = [doc["id"] for doc in [*data["parents"].values(), *data["children"]]
               if any(doc["provenance"]["number"] == item["number"] and doc["provenance"]["version"] == item["version"] for item in selections)]
        context["active_selections"] = wanted if mode == "change_summary" else selections
        session["wrs_context"] = context
        turn = self._run_analysis(session, question, data, plan, ids, on_batch=on_batch)
        return turn

    def _continued_plan(self, session: dict, question: str, turn_id: str) -> dict:
        turn = next((t for t in session["turns"] if t["id"] == turn_id), None)
        if not turn or turn.get("status") != "complete" or turn["question"] != question:
            raise ChatError("Continuation must reference this conversation's exact saved question and successful turn.", 409)
        plan = turn.get("wrs_plan", {})
        if plan.get("mode") not in {"document_summary", "change_summary", "impact_analysis"}:
            raise ChatError("Only saved summary, comparison and impact work can be continued.", 400)
        if not turn.get("snapshot_id") or turn["snapshot_id"] != session.get("wrs_context", {}).get("snapshot_id"):
            raise ChatError("The current source snapshot differs from that work. Select its exact versions explicitly; no scope was substituted.", 409)
        data = self.snapshot(session["id"], turn["snapshot_id"])
        if data is None:
            raise ChatError("The exact retained source snapshot is unavailable.", 409)
        documents = [*data["parents"].values(), *data["children"]]
        if plan["mode"] == "document_summary":
            wanted = {d["document_id"] for d in turn["summary_report"]["documents"]}
            selected = [d for d in documents if d["id"] in wanted]
            if len(selected) != len(wanted):
                raise ChatError("Some unfinished targets have no retained exact content identity; retry their explicit document versions.", 409)
        else:
            selected = [data["parents"][side] for side in ("old", "new") if side in data["parents"]]
            if plan["mode"] == "impact_analysis":
                selected.extend(data["children"])
        selections = [{"number": d["provenance"]["number"], "version": d["provenance"]["version"]} for d in selected]
        return {**plan, "freshness": "reuse", "selections": selections}

    @task_run
    def _ask(self, session_id: str, question: str, *, continue_turn_id: str = "",
             on_batch: Callable[[int, dict], None] | None = None) -> dict:
        self._require_workspace()
        started = time.monotonic()
        session = self.store.load(session_id)
        previous_turn_count = len(session["turns"])
        self._client = None
        self.metadata_checks = {}
        self.acquisitions = []
        self.refresh_requested = False
        self._active_read_task = None
        self.stage = "Question understanding and routing"
        try:
            verified = VerifiedEvidence(session, self.base)
            if not verified.records:
                for previous in session["turns"]:
                    verified.retain(previous)
            self._require_workspace()
            planner = self._create_service(empty_case())
            if not planner.client:
                raise ChatError(planner.config_error or "The model is not configured; the question cannot be routed.", 503)
            retained = session.get("wrs_context", {})
            groups = relation_groups(session)
            catalog = {"wrs_scope": "all_visible_documents", "default_root": NUMBER,
                       "root": retained.get("number", NUMBER),
                       "direction": retained.get("relation_direction", "downstream"),
                       "active_selections": retained.get("active_selections", []),
                       "parent": retained.get("new"), "tree": retained.get("tree"),
                       "relation_groups": [
                           {**group, "targets": group["targets"][:12], "selectable": group["count"] <= 12}
                           for group in groups.values()
                       ],
                       "verified_evidence": verified.context(),
                       "read_task": ({
                           **task_summary(session["read_task"]),
                           "step_definitions": [step["definition"] for step in session["read_task"]["steps"]],
                       } if session.get("read_task") else None),
                       "pending_read_scope": session.get("read_task_draft"),
                       "library": [{
                           "number": row["document"]["Number"], "name": row["document"].get("Name", ""),
                           "version": row["document"]["Version"],
                       } for row in self.library.list()]}
            history = []
            for saved in [turn for turn in session["turns"] if turn["status"] == "complete"][-4:]:
                answer = saved["answer"]
                body = answer.get("markdown") or answer.get("summary", "")
                history.append({
                    "question": saved["question"],
                    "mode": saved.get("mode"),
                    "plan": saved.get("wrs_plan"),
                    "answer": {
                        "title": answer.get("title", ""),
                        "summary": body[:2400],
                    },
                    "tool_result": saved.get("tool_evidence"),
                })
            if continue_turn_id:
                plan = self._continued_plan(session, question, continue_turn_id)
                if (trace := CURRENT.get()) is not None:
                    trace.skip("routing", "validated_saved_plan_continuation")
            elif (plan := explicit_version_check(question)) is not None:
                if (trace := CURRENT.get()) is not None:
                    trace.skip("routing", "explicit_single_document_version_check")
            else:
                plan = planner.client.plan(question, catalog, history)
            validate_wrs_plan(plan)
            plan = _normalize_followup_scope(plan, question, retained)
            if (trace := CURRENT.get()) is not None:
                trace.task = {
                    "document_qa": "qa", "document_summary": "summary", "change_summary": "comparison", "impact_analysis": "impact",
                }.get(plan["mode"], plan["mode"])
            if plan["mode"] == "clarification" and plan["selections"]:
                session["read_task_draft"] = {"goal": question, "targets": deepcopy(plan["selections"])}
            if plan["mode"] in {"metadata", "tree_count", "tree_list"} and len(plan["selections"]) > 1:
                plan = {**plan, "mode": "tool_task"}
            refresh = plan["freshness"] == "refresh" or plan["mode"] == "version_check"
            self.refresh_requested = refresh
            number = (retained.get("number", NUMBER) if plan["mode"] == "tool_task"
                      else plan["root"].upper() or retained.get("number", NUMBER))
            if plan["mode"] in {"tree_count", "tree_list", "version_check", "change_summary"} and plan["selections"]:
                number = plan["root"].upper() or plan["selections"][0]["number"].upper()
                if any(item["number"].upper() != number for item in plan["selections"]):
                    raise ChatError("This operation needs a single document root, not unrelated documents.", 422)
                if plan["mode"] in {"tree_count", "tree_list"} and len(plan["selections"]) != 1:
                    raise ChatError("A relation query needs one exact root version.", 422)
            context = {"number": number} if refresh and plan["mode"] != "tool_task" else deepcopy(retained)
            if context.get("number", NUMBER) != number:
                for key in ("rows", "old", "new", "tree", "root_version", "active_selections"):
                    context.pop(key, None)
            context["number"] = number
            context.setdefault("cache_id", uuid.uuid4().hex)
            if plan["mode"] in {"tree_count", "tree_list"} and plan["selections"]:
                version = plan["selections"][0]["version"]
                if version != context.get("root_version", ""):
                    for key in ("rows", "old", "new", "tree"):
                        context.pop(key, None)
                context["root_version"] = version
            if not refresh and context.get("snapshot_id") and "tree" not in context:
                snapshot = self.snapshot(session["id"])
                tree = snapshot["scenario"].get("document_tree") if snapshot else None
                if tree and tree.get("source") == "windchill_structure_api" and tree["root_id"] == context.get("new", {}).get("ID"):
                    context["tree"] = tree
            turn = (self._read_task(session, question, plan, planner.client, catalog, history, groups)
                    if plan["mode"] == "tool_task" else self._answer(session, question, plan, context, on_batch=on_batch))
            turn["wrs_plan"] = plan
            verified.retain(turn)
            if plan["mode"] not in {"conversation", "clarification", "follow_up"}:
                session["wrs_context"] = context
            turn["duration_ms"] = round((time.monotonic() - started) * 1000)
            if continue_turn_id and plan["mode"] == "change_summary":
                position = next(index for index, saved in enumerate(session["turns"])
                                if saved["id"] == continue_turn_id)
                turn["id"] = continue_turn_id
                turn["created_at"] = session["turns"][position]["created_at"]
                session["turns"][position] = turn
            else:
                session["turns"].append(turn)
            self.progress("The answer was saved. You can ask a follow-up or start a new question.")
        except (ChatError, OSError) as error:
            if isinstance(error, ChatError):
                message = str(error)
            else:
                message = "Local source or conversation storage failed. Check disk space and permissions; no substitute conclusion was generated."
                logging.getLogger(__name__).exception("Local conversation/source storage failed.")
            if self._active_read_task is not None and self._active_read_task["status"] == "running":
                self._active_read_task.update(status="blocked", error=message, error_status=500, updated_at=now())
            with self.lock:
                self.state["message"] = message
                if isinstance(error, ChatError) and error.status in {401, 403}:
                    self.state["connected"] = False
            error_turn = {
                "id": uuid.uuid4().hex, "question": question, "created_at": now(),
                "status": "error", "error_stage": self.stage,
                "error": f"{self.stage} failed: {message}\nNo new conclusion was generated. Saved sources are preserved. You can retry or explicitly ask to continue from a previous answer.",
                "execution_evidence": {
                    "origin": self.base, "refresh_requested": self.refresh_requested,
                    "metadata_checks": list(self.metadata_checks.values()),
                    "files": deepcopy(self.acquisitions),
                },
            }
            if self._active_read_task is not None:
                error_turn["task_evidence"] = deepcopy(self._active_read_task)
            session["turns"].append(error_turn)
        finally:
            try:
                session["title"] = session["turns"][0]["question"][:80] if session["turns"] else session["title"]
                session["updated_at"] = now()
                if len(session["turns"]) > previous_turn_count:
                    attach(session["turns"][-1])
                self.store.save(session)
            finally:
                with self.lock:
                    self.state["busy"] = False
        return session

    def close(self) -> None:
        def close_connection() -> None:
            if self.connection is not None:
                self.connection.close()
        self.executor.submit(close_connection).result()
        self.executor.shutdown(wait=True)
