from __future__ import annotations

import json
import math
import re
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from analysis import query_for, tokens
from llm import ANSWER_SCHEMA, ChatError, ModelClient, response_schema


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_shape(value: Any, schema: dict, path: str = "answer") -> None:
    kind = schema["type"]
    expected = {"object": dict, "array": list, "string": str}[kind]
    if not isinstance(value, expected):
        raise ChatError(f"Invalid model answer: {path} must be {kind}.")
    if "enum" in schema and value not in schema["enum"]:
        raise ChatError(f"Invalid model answer: unsupported value at {path}.")
    if kind == "object":
        if set(value) != set(schema["required"]):
            raise ChatError(f"Invalid model answer: missing or unexpected fields at {path}.")
        for key, child in schema["properties"].items():
            validate_shape(value[key], child, f"{path}.{key}")
    elif kind == "array":
        if len(value) > min(40, schema.get("maxItems", 40)):
            raise ChatError(f"Invalid model answer: too many items at {path}.")
        if len(value) < schema.get("minItems", 0):
            raise ChatError(f"Invalid model answer: missing supporting source evidence at {path}.")
        for index, item in enumerate(value):
            validate_shape(item, schema["items"], f"{path}[{index}]")
    elif len(value) > 12000:
        raise ChatError(f"Invalid model answer: text is too long at {path}.")


def validate_answer(answer: dict, context: dict) -> None:
    validate_shape(answer, ANSWER_SCHEMA)
    source_by_id = {source["id"]: source for source in context["sources"]}

    def check_citations(value: Any) -> None:
        if isinstance(value, dict):
            if "citations" in value:
                for citation in value["citations"]:
                    if citation not in source_by_id:
                        raise ChatError("The model cited an unavailable source. No unsupported answer was saved; try again.")
            for item in value.values():
                check_citations(item)
        elif isinstance(value, list):
            for item in value:
                check_citations(item)

    check_citations(answer)
    if not source_by_id and not context["required_document_ids"]:
        validate_shape(answer, response_schema(context))
    changes = {change["id"]: change for change in context["changes"]}
    for item in answer["parent_changes"]:
        if item["change_id"] not in changes or not item["citations"]:
            raise ChatError("The model returned an unsupported parent change.")
        expected = set(changes[item["change_id"]]["old_sources"] + changes[item["change_id"]]["new_sources"])
        if not set(item["citations"]).issubset(expected):
            raise ChatError("The model cited sources that do not belong to the stated parent change.")
    returned = [doc["document_id"] for doc in answer["documents"]]
    allowed = {doc["id"] for doc in context["documents"]}
    if len(set(returned)) != len(returned) or not set(returned).issubset(allowed):
        raise ChatError("The model returned a duplicate or out-of-scope document.")
    if not set(context["required_document_ids"]).issubset(returned):
        raise ChatError("The model omitted a requested downstream document. Try a narrower scope.")
    for doc in answer["documents"]:
        own = {key for key, source in source_by_id.items() if source["document_id"] == doc["document_id"]}
        if own and not own.intersection(doc["citations"]):
            raise ChatError("A document assessment did not cite its own source version.")
        if not own and doc["assessment"] != "insufficient_evidence":
            raise ChatError("A document without retrieved evidence must be marked insufficient evidence.")
        for index, area in enumerate(doc["relevant_areas"], 1):
            if not own.intersection(area["citations"]):
                raise ChatError(
                    f"Relevant area {index} for {doc['document_id']} must cite that downstream document's "
                    "own source, not just a parent or another document. Remove unsupported areas."
                )
        for impact in doc["potential_impacts"]:
            cited = set(impact["citations"])
            parent = any(source_by_id[key]["role"].startswith("parent") for key in cited)
            if not parent or not own.intersection(cited):
                raise ChatError("A potential impact must cite both parent and child evidence.")
        if doc["assessment"] == "insufficient_evidence" and doc["potential_impacts"]:
            raise ChatError("An insufficient-evidence assessment cannot claim specific potential impacts.")
    for action in answer["recommended_actions"]:
        if not action["citations"]:
            raise ChatError("A recommended action is missing supporting source evidence.")
    if (answer["parent_changes"] or answer["documents"]) and not answer["citations"]:
        raise ChatError("The answer summary is missing source evidence.")


class EvidenceIndex:
    def __init__(self, data: dict):
        self.data = data
        self.documents = {
            doc["id"]: doc for doc in [*data["parents"].values(), *data["children"]]
        }
        all_blocks = [block for doc in self.documents.values() for block in doc["blocks"]]
        counts = Counter(token for block in all_blocks for token in set(tokens(block["text"])))
        self.idf = {
            token: math.log(1 + (len(all_blocks) + 1) / (count + 1))
            for token, count in counts.items()
        }

    def context(self, question: str, previous_question: str = "") -> dict:
        if re.fullmatch(r"\s*(?:hi|hello|hey|good (?:morning|afternoon|evening)|thanks|thank you)[!.,\s]*", question, re.I):
            return {
                "case_id": self.data["case_id"], "changes": [], "documents": [],
                "required_document_ids": [], "coverage": [], "sources": [],
                "missing_references": self.data["missing_references"],
            }

        def mentioned(text: str) -> list[dict]:
            return [
            doc for doc in self.data["children"]
            if re.search(r"(?<![A-Z0-9])" + re.escape(doc["id"].rsplit("_", 1)[0]) +
                         r"(?:_[A-Z]+)?(?![A-Z0-9])", text, re.I)
            ]

        explicit = mentioned(question)
        if not explicit and not re.search(r"\ball\b|\bseven\b|全部|所有", question, re.I) and re.search(
            r"\bit\b|\bthis\b|\bthat\b|\bthere\b|该文档|这个", question, re.I
        ):
            explicit = mentioned(previous_question)
        selected = explicit or self.data["children"]
        impact_question = bool(explicit) or bool(re.search(
            r"impact|downstream|child|children|complying|affected|all seven|影响|下游|分析",
            question, re.I,
        ))
        changes = [
            change for change in self.data["changes"]
            if change["category"] in {"requirement", "reference", "terminology"}
            or re.search(r"all changes|approval|editorial|history|全部|审批", question, re.I)
        ]
        sources: dict[str, dict] = {}

        def add(doc: dict, block: dict) -> str:
            key = f"{doc['id']}:{block['id']}"
            sources[key] = {
                "id": key, "document_id": doc["id"], "filename": doc["filename"],
                "role": doc["role"], "anchor": block["id"], "location": block["location"],
                "text": block["text"], "sha256": doc["sha256"],
            }
            return key

        parent_changes = []
        for change in changes:
            parent_changes.append({
                "id": change["id"], "title": change["title"], "category": change["category"],
                "old_sources": [add(self.data["parents"]["old"], block) for block in change["old_blocks"]],
                "new_sources": [add(self.data["parents"]["new"], block) for block in change["new_blocks"]],
            })
        query = set(tokens(question + " " + previous_question))
        for change in changes:
            query.update(query_for(change))
        coverage = []
        for doc in selected:
            scored = []
            for position, block in enumerate(doc["blocks"]):
                words = Counter(tokens(block["text"]))
                score = sum(
                    self.idf.get(token, 0) * min(words[token], 2)
                    for token in query.intersection(words)
                ) / (1 + len(words) / 180)
                if score > 0:
                    scored.append((score, position))
            ranked = sorted(scored, key=lambda pair: (-pair[0], pair[1]))
            positions = set()
            # A focused document question can use more context than a seven-document scan.
            limit = 14 if explicit else 5
            for _, position in ranked[:limit]:
                positions.add(position)
                if position + 1 < len(doc["blocks"]):
                    positions.add(position + 1)
                if position > 0:
                    positions.add(position - 1)
            if not positions:
                positions.update(range(min(3, len(doc["blocks"]))))
            retained = []
            remaining = 23000 if explicit else 6500
            for position in sorted(positions):
                block = doc["blocks"][position]
                if len(block["text"]) > remaining:
                    continue
                retained.append(add(doc, block))
                remaining -= len(block["text"])
            coverage.append({
                "document_id": doc["id"], "total_paragraphs": len(doc["blocks"]),
                "retrieved_paragraphs": len(retained), "source_ids": retained,
                "text_review": "Retrieved excerpts only, not an exhaustive semantic review.",
            })
        return {
            "case_id": self.data["case_id"],
            "version_source": self.data["scenario"]["version_source"],
            "relationship_source": self.data["scenario"]["relationship_source"],
            "missing_references": self.data["missing_references"],
            "changes": parent_changes,
            "documents": [{
                "id": doc["id"], "filename": doc["filename"], "sha256": doc["sha256"],
                "warnings": doc["warnings"],
            } for doc in selected],
            "required_document_ids": [doc["id"] for doc in selected] if impact_question else [],
            "coverage": coverage, "sources": list(sources.values()),
            "retrieval_method": "Local lexical ranking plus neighboring paragraphs, with a per-document budget. No embeddings.",
        }


class SessionStore:
    def __init__(self, directory: Path, case_id: str):
        self.directory = directory
        self.case_id = case_id
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def path(self, session_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{32}", session_id):
            raise ChatError("Invalid conversation ID.", 400)
        return self.directory / f"{session_id}.json"

    def create(self) -> dict:
        session = {
            "id": uuid.uuid4().hex, "case_id": self.case_id,
            "title": "New conversation", "created_at": now(), "updated_at": now(),
            "turns": [],
        }
        self.save(session)
        return session

    def save(self, session: dict) -> None:
        with self.lock:
            path = self.path(session["id"])
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)

    def load(self, session_id: str, require_current: bool = True) -> dict:
        with self.lock:
            path = self.path(session_id)
            if not path.exists():
                raise ChatError("Conversation not found.", 404)
            try:
                session = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raise ChatError("The saved conversation could not be read. Its file has not been overwritten.", 500) from None
            if not isinstance(session, dict) or session.get("id") != session_id or not isinstance(session.get("turns"), list):
                raise ChatError("The saved conversation has an invalid format.", 500)
            if require_current and session.get("case_id") != self.case_id:
                raise ChatError("This conversation belongs to a different source snapshot. Start a new conversation.", 409)
            return session

    def list(self) -> list[dict]:
        with self.lock:
            results = []
            for path in self.directory.glob("*.json"):
                session = self.load(path.stem, require_current=False)
                if session.get("case_id") != self.case_id:
                    continue
                results.append({key: session[key] for key in [
                    "id", "title", "created_at", "updated_at", "case_id"
                ]})
            return sorted(results, key=lambda row: row["updated_at"], reverse=True)


class ChatService:
    def __init__(self, data: dict, directory: Path, client: ModelClient | None, config_error: str = ""):
        self.data = data
        self.index = EvidenceIndex(data)
        self.store = SessionStore(directory, data["case_id"])
        self.client = client
        self.config_error = config_error
        self._active: set[str] = set()
        self._lock = threading.Lock()

    def status(self) -> dict:
        return {
            "ready": self.client is not None, "error": self.config_error,
            "model": self.client.config.model if self.client else "Not configured",
            "provider": self.client.config.provider if self.client else "deepseek",
            "case_id": self.data["case_id"], "document_count": len(self.data["children"]) + 2,
            "storage": "Local files", "api_connected": False,
            "model_processing": "Selected text excerpts and chat history are sent to the configured model endpoint when you send a message.",
        }

    def ask(self, session_id: str, question: str) -> dict:
        if not isinstance(question, str) or not question.strip() or len(question) > 6000:
            raise ChatError("Enter a question between 1 and 6,000 characters.", 400)
        if not self.client:
            raise ChatError(self.config_error or "The model is not configured.", 503)
        with self._lock:
            if session_id in self._active:
                raise ChatError("This conversation already has a response in progress.", 409)
            self._active.add(session_id)
        try:
            session = self.store.load(session_id)
            started = time.monotonic()
            history = []
            for turn in session["turns"][-3:]:
                if turn["status"] == "complete":
                    answer = turn["answer"]
                    digest = answer["summary"] + "\n" + "\n".join(
                        f"{doc['document_id']}: {doc['conclusion']}" for doc in answer["documents"]
                    )
                    history.extend([
                        {"role": "user", "content": turn["question"]},
                        {"role": "assistant", "content": digest[:3500]},
                    ])
            previous = session["turns"][-1]["question"] if session["turns"] else ""
            context = self.index.context(question.strip(), previous)
            turn = {
                "id": uuid.uuid4().hex, "question": question.strip(), "created_at": now(),
                "model": self.client.config.model, "status": "complete",
                "coverage": context["coverage"], "sources": context["sources"],
                "answer": None, "error": None, "validation_errors": [],
            }
            failure: ChatError | None = None
            try:
                answer = self.client.complete(context, history, question.strip())
                try:
                    validate_answer(answer, context)
                except ChatError as error:
                    turn["validation_errors"].append(str(error))
                    correction_history = [
                        *history,
                        {"role": "user", "content": question.strip()},
                        {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)},
                    ]
                    answer = self.client.complete(
                        context, correction_history,
                        "Correct your previous JSON answer to the original question:\n"
                        + question.strip()
                        + "\nThe evidence validator rejected it:\n"
                        + str(error)
                        + "\nReturn a complete replacement answer using only the supplied evidence bundle. "
                        "Each relevant area must cite its own downstream document. Each potential impact "
                        "must cite both parent and that child. Do not invent references or attach an "
                        "unrelated citation; remove unsupported claims instead. For greetings use the "
                        "evidence-free response structure.",
                    )
                    try:
                        validate_answer(answer, context)
                    except ChatError as final_error:
                        turn["validation_errors"].append(str(final_error))
                        raise
                turn["answer"] = answer
            except ChatError as error:
                failure = error
                turn["status"] = "error"
                turn["error"] = str(error)
            turn["duration_ms"] = round((time.monotonic() - started) * 1000)
            session["turns"].append(turn)
            if len(session["turns"]) == 1:
                session["title"] = question.strip()[:80]
            session["updated_at"] = now()
            try:
                self.store.save(session)
            except OSError:
                raise ChatError("The response could not be saved to local storage. Check disk access; no success was reported.", 500) from None
            if failure:
                raise failure
            return session
        finally:
            with self._lock:
                self._active.discard(session_id)
