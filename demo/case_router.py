"""Cross-case conversation router for the document-library driven chatbot.

A single conversation in the UI starts in a *default case* (the OOB ``generate``
payload), but the user may switch to any other discovered library case in the
middle of the conversation ("\u91cd\u5b9a\u5411\u65f6\u52a0\u8f7d\u76ee\u6807\u7528\u4f8b",
"bind each question to the case it ran under").  The router owns that switching:

* It keeps a flat, case-agnostic session store (each session file records a
  ``current_case`` plus a per-turn ``case_id`` that ``ChatService.ask`` stamps).
* For every question it asks ``CaseRegistry`` which case the text references.
  An unambiguous match wins; an ambiguous-cased number is left on the current
  case rather than silently misrouted.
* When the resolved case differs from the one the conversation is currently on,
  it builds (or reuses) a ``ChatService`` for that case via ``service_factory``
  and delegates the turn to it, updating the session's ``current_case`` and
  persisting the new ``case_id`` before dispatch so the target service's own
  ``SessionStore`` accepts the resume.

The factory keeps this module decoupled from model/ranker/policy wiring (the app
builds a factory that mirrors ``create_service``).  When no registry is supplied
the router degrades to a plain single-case router so existing behavior is
unchanged.
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from case_registry import CaseRegistry
from chat import ChatService, SessionStore, now
from llm import ChatError


@dataclass
class RoutedService:
    case_dir: str
    service: ChatService = field(repr=False)


class CaseRouter:
    def __init__(
        self,
        directory: Path,
        default_service: ChatService,
        default_case_dir: str,
        registry: CaseRegistry | None = None,
        service_factory: Callable[[str, dict], ChatService] | None = None,
    ) -> None:
        self.default_service = default_service
        self.default_case_dir = default_case_dir
        self.registry = registry
        self.service_factory = service_factory
        # Flat, case-agnostic session store: the router manages the current case
        # per conversation, so it must be able to load any conversation regardless
        # of the case recorded in the file.
        self.store = SessionStore(directory, default_service.data["case_id"])
        self._lock = threading.RLock()
        self._services: dict[str, ChatService] = {default_case_dir: default_service}

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #
    def _service_for(self, case_dir: str, data: dict) -> ChatService:
        if case_dir not in self._services and self.service_factory is not None:
            self._services[case_dir] = self.service_factory(case_dir, data)
        return self._services[case_dir]

    def _resolve(self, question: str, current: str) -> str:
        """Return the case a question targets, defaulting to ``current``."""
        if self.registry is None:
            return current
        resolved = self.registry.resolve_case(question, current)
        if resolved is None or not self.registry.has(resolved):
            return current
        if resolved not in self._services and self.service_factory is None:
            # We cannot build an extra case service; stay on the current case.
            return current
        return resolved

    def create(self) -> dict:
        session = {
            "id": uuid.uuid4().hex,
            "case_id": self.default_case_dir,
            "current_case": self.default_case_dir,
            "title": "New conversation",
            "created_at": now(),
            "updated_at": now(),
            "turns": [],
        }
        self.store.save(session)
        return session

    # ------------------------------------------------------------------ #
    # Turn dispatch
    # ------------------------------------------------------------------ #
    def ask(
        self, session_id: str, question: str, mode: str = "auto", document_id: str = "",
    ) -> dict:
        session = self.store.load(session_id, require_current=False)

        start_case = session.get("current_case") or self.default_case_dir
        if start_case not in self._services:
            raise ChatError("The conversation's source snapshot is no longer available. Start a new conversation.", 409)
        start_service = self._services[start_case]

        target = self._resolve(question, start_case)
        with self._lock:
            if target == start_case:
                answered = start_service.ask(session_id, question, mode, document_id)
                answered["current_case"] = target
                session["current_case"] = target
                session["case_id"] = target
                session["updated_at"] = now()
                self.store.save(session)
                return answered

            # Cross-case reroute: load the target payload and build/reuse its
            # service, then align the session's case_id so the target service's
            # own SessionStore accepts the resume.
            data = (self.registry.ensure_loaded(target)
                    if self.registry is not None else None)
            if data is None:
                raise ChatError("The requested source snapshot could not be loaded. Reload the page.", 500)
            service = self._service_for(target, data)
            session["case_id"] = target
            session["current_case"] = target
            session["updated_at"] = now()
            self.store.save(session)
            answered = service.ask(session_id, question, mode, document_id)
            answered["current_case"] = target
            self.store.save(session)
            return answered

    def delete_session(self, session_id: str) -> None:
        self.store.delete(session_id)

    def list(self) -> list[dict]:
            with self.store.lock:
                results = []
                for path in self.store.directory.glob("*.json"):
                    try:
                        conv = self.store.load(path.stem, require_current=False)
                    except ChatError:
                        continue
                    if conv.get("current_case") in self._services:
                        results.append({key: conv[key] for key in [
                            "id", "title", "created_at", "updated_at", "case_id",
                        ]})
                return sorted(results, key=lambda row: row["updated_at"], reverse=True)