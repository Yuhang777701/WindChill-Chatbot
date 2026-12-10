from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable
import uuid

from analysis import tokens
from comparison_work import ComparisonPolicy, build_comparison_context
from diagnostics import CURRENT, attach, observed, selection_run, task_run
from impact_work import ImpactPolicy, context as build_impact_context
from llm import COPILOT_SCHEMA, ChatError, ModelClient, normalize_copilot_answer, strip_anchor_tokens
from qa_structure import QAPolicy, select as select_qa_context
from retrieval import HybridEvidenceIndex


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def response_language(text: str) -> str:
    return "Chinese" if re.search(r"[\u3400-\u9fff]", text) else "English"


def validate_plan(plan: dict, data: dict) -> None:
    if not isinstance(plan, dict) or set(plan) != {"mode", "document_ids", "change_ids", "query", "clarification"}:
        raise ChatError("The question router returned an invalid plan.")
    if not isinstance(plan["mode"], str) or plan["mode"] not in {
        "document_qa",
        "document_summary",
        "change_summary",
        "impact_analysis",
        "conversation",
        "clarification",
    }:
        raise ChatError("The question router returned an unsupported task.")
    docs = {doc["id"]: doc for doc in [*data["parents"].values(), *data["children"]]}
    for field, allowed in (("document_ids", set(docs)), ("change_ids", {c["id"] for c in data["changes"]})):
        values = plan[field]
        if (
            not isinstance(values, list)
            or not all(isinstance(value, str) for value in values)
            or len(values) != len(set(values))
            or not set(values).issubset(allowed)
        ):
            raise ChatError("The question router selected an unavailable or duplicate source/version.")
    if not isinstance(plan["query"], str) or not 0 < len(plan["query"].strip()) <= 6000:
        raise ChatError("The question router did not return a valid retrieval query.")
    if not isinstance(plan["clarification"], str) or len(plan["clarification"]) > 1000:
        raise ChatError("The question router returned an invalid clarification.")
    if (plan["mode"] == "clarification") != bool(plan["clarification"].strip()):
        raise ChatError("The question router returned an inconsistent clarification.")
    if plan["mode"] in {"conversation", "clarification"} and (plan["document_ids"] or plan["change_ids"]):
        raise ChatError("A conversational routing plan cannot select document evidence.")
    if plan["mode"] == "impact_analysis" and any(docs[key]["role"] != "child" for key in plan["document_ids"]):
        raise ChatError("The question router selected a parent as a downstream document.")
    if plan["mode"] == "change_summary" and any(docs[key]["role"] == "child" for key in plan["document_ids"]):
        raise ChatError("Revision summaries must compare the configured parent pair.")
    if plan["mode"] in {"document_qa", "document_summary"} and plan["change_ids"]:
        raise ChatError("Document Q&A cannot select a parent-change analysis.")


def validate_shape(value: Any, schema: dict, path: str = "answer") -> None:
    kind = schema["type"]
    expected = {"object": dict, "array": list, "string": str, "boolean": bool}[kind]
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
        if len(value) > schema.get("maxItems", 40):
            raise ChatError(f"Invalid model answer: too many items at {path}.")
        if len(value) < schema.get("minItems", 0):
            raise ChatError(f"Invalid model answer: too few items at {path}.")
        for index, item in enumerate(value):
            validate_shape(item, schema["items"], f"{path}[{index}]")
    elif kind == "string" and (
        len(value.strip()) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 32000)
    ):
        raise ChatError(f"Invalid model answer: text length is out of bounds at {path}.")


@observed("citation_validation")
def validate_answer(answer: dict, context: dict | None = None) -> None:
    """Validate M365 Copilot response structure (no paragraph-level citation policing)."""
    del context
    if not isinstance(answer, dict):
        raise ChatError("Invalid model answer: response must be an object.", 422)
    core = {
        "title": answer.get("title", ""),
        "markdown": answer.get("markdown") if isinstance(answer.get("markdown"), str) else answer.get("summary", ""),
        "follow_up_questions": answer.get("follow_up_questions", []),
    }
    validate_shape(core, COPILOT_SCHEMA)
    cleaned = strip_anchor_tokens(core["markdown"])
    if not cleaned:
        raise ChatError("Invalid model answer: empty markdown body.", 422)
    answer["markdown"] = cleaned
    answer["summary"] = cleaned
    answer.setdefault("referenced_documents", [])
    answer.setdefault("limitations", [])


def build_referenced_documents(context: dict, data: dict) -> list[dict]:
    """Attach clean document-level reference chips (number + version) like M365 Copilot — never paragraph anchors."""
    all_docs = {doc["id"]: doc for doc in [*data.get("parents", {}).values(), *data.get("children", [])]}
    refs: list[dict] = []
    seen: set[str] = set()

    for row in context.get("retrieved_documents", []):
        doc_id = row.get("id")
        if not doc_id or doc_id in seen:
            continue
        seen.add(doc_id)
        full_doc = all_docs.get(doc_id, row)
        prov = full_doc.get("provenance") or {}
        label = (
            f"{prov['number']} {prov['version']}"
            if prov.get("number") and prov.get("version")
            else doc_id.replace("_", " ", 1)
        )
        refs.append({
            "id": doc_id,
            "label": label,
            "filename": full_doc.get("filename", doc_id),
            "role": full_doc.get("role", "document"),
        })
    return refs


class EvidenceIndex:
    def __init__(self, data: dict, ranker: HybridEvidenceIndex | None = None):
        self.data = data
        self.ranker = ranker
        self.documents = {
            doc["id"]: doc for doc in [*data["parents"].values(), *data["children"]]
        }
        all_blocks = [block for doc in self.documents.values() for block in doc["blocks"]]
        counts = Counter(token for block in all_blocks for token in set(tokens(block["text"])))
        self.idf = {
            token: math.log(1 + (len(all_blocks) + 1) / (count + 1))
            for token, count in counts.items()
        }

    @property
    def retrieval_method(self) -> str:
        if self.ranker:
            return "Hybrid retrieval: lexical ranking + semantic embeddings, merged by reciprocal rank fusion."
        return "Lexical retrieval"

    def task_rank(self, query: str, documents: list[dict], limit: int) -> list[dict]:
        if self.ranker:
            try:
                if (trace := CURRENT.get()) is not None:
                    trace.policy["embedding_retrieval"] = {
                        "model": self.ranker.client.config.embedding_model,
                        "dimensions": self.ranker.client.config.embedding_dimensions,
                        "chunks": getattr(self.ranker, "chunk_policy", "original_blocks"),
                        "query_pooling": "normalized_sum_of_1600_character_windows"
                        if hasattr(self.ranker, "chunk_policy")
                        else "whole_query",
                        "top_k": limit,
                        "filters": "exact_selected_document_identities",
                    }
                vector = self.ranker.embed_queries([query])[0]
                return self._rank(query, documents, vector, limit)
            except ChatError as error:
                if (trace := CURRENT.get()) is not None:
                    trace.policy["embedding_failure"] = {"error_type": type(error).__name__, "status": error.status}
                raise ChatError(
                    "Hybrid retrieval failed. Check the embedding service and retry.",
                    error.status,
                ) from error
        return self._rank(query, documents, None, limit)

    @observed("retrieval")
    def _rank(
        self, query: str, documents: list[dict], query_vector: list[float] | None, limit: int,
    ) -> list[dict]:
        if self.ranker and query_vector:
            return self.ranker.rank(query, documents, query_vector, limit)
        terms = set(tokens(query))
        scored = []
        for document in documents:
            for block in document["blocks"]:
                frequency = Counter(tokens(block["text"]))
                hits = sorted(terms & frequency.keys())
                if not hits or (
                    len(hits) < 2
                    and not any(term.startswith("d2000") or term == "effectivity" for term in hits)
                ):
                    continue
                score = sum(
                    self.idf.get(term, 0) * min(frequency[term], 2)
                    for term in hits
                ) / (1 + len(frequency) / 180)
                scored.append({
                    **block,
                    "document_id": document["id"],
                    "score": round(score, 3),
                    "matched_terms": hits,
                    "retrieval_method": "lexical",
                })
        if (trace := CURRENT.get()) is not None:
            trace.candidates(
                sum(len(doc["blocks"]) for doc in documents),
                len(scored),
                min(limit, len(scored)),
                limit,
                "lexical",
            )
        return sorted(scored, key=lambda item: (-item["score"], item["id"]))[:limit]

    def _infer_mode(self, question: str) -> str:
        if re.search(
            r"\b(?:downstream|impact|impacts|affect|affected|child\s+documents?)\b|下游|影响|子文档|子文件",
            question,
            re.I,
        ):
            return "impact_analysis"
        if re.search(
            r"\b(?:what\s+changed|compare|comparison|differences?\s+between|revision\s+changes?)\b|比较|区别|差异|变化|更新了什么",
            question,
            re.I,
        ):
            return "change_summary"
        return "document_qa"

    @selection_run
    def context(
        self,
        question: str,
        previous_question: str = "",
        previous_mode: str = "",
        mode: str = "auto",
        document_id: str = "",
        plan: dict | None = None,
        *,
        qa_policy: QAPolicy | None = None,
        impact_policy: ImpactPolicy | None = None,
        comparison_policy: ComparisonPolicy | None = None,
        missing_impact_targets: list[dict] | None = None,
        file_resolver: Callable[[dict], Path | None] | None = None,
    ) -> dict:
        del previous_question, previous_mode
        if plan is not None:
            validate_plan(plan, self.data)
            if plan["mode"] in {"conversation", "clarification"}:
                return {
                    "mode": plan["mode"],
                    "case_id": self.data["case_id"],
                    "changes": [],
                    "documents": [],
                    "required_document_ids": [],
                    "retrieved_documents": [],
                    "coverage": [],
                    "sources": [],
                    "missing_references": [],
                    "retrieval_method": "No document retrieval.",
                }
            question = plan["query"]
            mode = plan["mode"]

        if mode not in {"auto", "document_qa", "document_summary", "impact_analysis", "change_summary"}:
            raise ChatError("Choose a supported question mode.", 400)
        if document_id and document_id not in self.documents:
            raise ChatError("The selected document version is not in this snapshot.", 400)

        if mode == "document_summary":
            from summaries import _summary_context
            docs = (
                [self.documents[document_id]]
                if document_id
                else ([self.documents[key] for key in plan["document_ids"]] if plan and plan.get("document_ids") else list(self.documents.values()))
            )
            return {**_summary_context(docs), "case_id": self.data["case_id"]}

        if re.fullmatch(
            r"\s*(?:hi|hello|hey|good (?:morning|afternoon|evening)|thanks|thank you|你好|您好|谢谢)[!.,，。！\s]*",
            question,
            re.I,
        ):
            return {
                "mode": "conversation",
                "case_id": self.data["case_id"],
                "changes": [],
                "documents": [],
                "required_document_ids": [],
                "retrieved_documents": [],
                "coverage": [],
                "sources": [],
                "missing_references": self.data.get("missing_references", []),
                "retrieval_method": "No document retrieval for a greeting.",
            }

        resolved_mode = self._infer_mode(question) if mode == "auto" and not document_id else (
            "document_qa" if mode == "auto" else mode
        )

        if resolved_mode == "change_summary":
            if not self.data.get("parents", {}).get("old") or not self.data.get("parents", {}).get("new"):
                raise ChatError("Two parent revisions are required for comparison.", 422)
            selected_change_ids = set(plan["change_ids"]) if plan and plan.get("change_ids") else None
            changes = [
                ch for ch in self.data["changes"]
                if selected_change_ids is None or ch["id"] in selected_change_ids
            ]
            comp_ctx = build_comparison_context(
                self.data,
                changes,
                comparison_policy or ComparisonPolicy(),
            )
            old_p = self.data["parents"]["old"]
            new_p = self.data["parents"]["new"]
            return {
                "mode": "change_summary",
                "case_id": self.data["case_id"],
                "comparison": {
                    "old": {"id": old_p["id"], "filename": old_p["filename"], "provenance": old_p.get("provenance")},
                    "new": {"id": new_p["id"], "filename": new_p["filename"], "provenance": new_p.get("provenance")},
                },
                "comparison_context": comp_ctx,
                "changes": changes,
                "documents": [],
                "required_document_ids": [],
                "retrieved_documents": [
                    {"id": old_p["id"], "filename": old_p["filename"], "role": old_p["role"]},
                    {"id": new_p["id"], "filename": new_p["filename"], "role": new_p["role"]},
                ],
                "sources": [],
                "coverage": [],
                "missing_references": self.data.get("missing_references", []),
                "retrieval_method": "Deterministic parent revision diff",
            }

        if resolved_mode == "impact_analysis":
            if plan and plan.get("document_ids"):
                children = [self.documents[key] for key in plan["document_ids"]]
            elif document_id:
                children = [self.documents[document_id]]
            else:
                children = list(self.data["children"])
            selected_change_ids = set(plan["change_ids"]) if plan and plan.get("change_ids") else None
            changes = [
                ch for ch in self.data["changes"]
                if selected_change_ids is None or ch["id"] in selected_change_ids
            ]
            return build_impact_context(
                self,
                changes,
                children,
                question,
                impact_policy or ImpactPolicy(),
                missing_targets=missing_impact_targets,
                file_resolver=file_resolver,
            )

        # document_qa
        if document_id:
            docs = [self.documents[document_id]]
        elif plan and plan.get("document_ids"):
            docs = [self.documents[key] for key in plan["document_ids"]]
        else:
            docs = list(self.documents.values())
        qa_ctx = select_qa_context(self, docs, question, qa_policy or QAPolicy())
        if file_resolver is not None and len(docs) <= 4:
            from vision_pdf import collect_visual_page_images
            vis = collect_visual_page_images(docs, file_resolver, max_pages_per_doc=3, max_total_images=6)
            if vis:
                qa_ctx["visual_pages"] = vis
        return qa_ctx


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
            "id": uuid.uuid4().hex,
            "case_id": self.case_id,
            "title": "New conversation",
            "created_at": now(),
            "updated_at": now(),
            "turns": [],
        }
        self.save(session)
        return session

    def save(self, session: dict) -> None:
        with self.lock:
            path = self.path(session["id"])
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
            for attempt in range(5):
                try:
                    temporary.replace(path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.03 * (attempt + 1))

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
                results.append({key: session[key] for key in ("id", "title", "created_at", "updated_at", "case_id")})
            return sorted(results, key=lambda row: row["updated_at"], reverse=True)

    def delete(self, session_id: str) -> None:
        with self.lock:
            session = self.load(session_id, require_current=False)
            if session.get("case_id") != self.case_id:
                raise ChatError("Conversation not found.", 404)
            self.path(session_id).unlink()


class ChatService:
    def __init__(
        self,
        data: dict,
        directory: Path,
        client: ModelClient | None,
        config_error: str = "",
        ranker: HybridEvidenceIndex | None = None,
        retrieval_error: str = "",
    ):
        self.data = data
        self.index = EvidenceIndex(data, ranker)
        self.store = SessionStore(directory, data["case_id"])
        self.client = client
        self.summary_file_resolver: Callable[[dict], Path | None] | None = None
        self.config_error = config_error
        self.retrieval_error = retrieval_error
        self.retrieval_mode = "hybrid" if ranker else "lexical_only"
        self.qa_policy: QAPolicy | None = None
        self.comparison_policy: ComparisonPolicy | None = None
        self.impact_policy: ImpactPolicy | None = None
        self.missing_impact_targets: list[dict] | None = None
        self.on_batch: Callable[[int, dict], None] | None = None
        self._active: set[str] = set()
        self._lock = threading.Lock()

    def status(self) -> dict:
        return {
            "ready": self.client is not None,
            "error": self.config_error,
            "model": self.client.config.model if self.client else "Not configured",
            "provider": self.client.config.provider if self.client else "deepseek",
            "retrieval_mode": self.retrieval_mode,
            "retrieval_error": self.retrieval_error,
            "case_id": self.data["case_id"],
            "document_count": len(self.index.documents),
            "storage": "Local files",
            "api_connected": False,
            "model_processing": "Relevant document excerpts and recent conversation turns are sent to the configured model.",
        }

    def delete_session(self, session_id: str) -> None:
        with self._lock:
            if session_id in self._active:
                raise ChatError("Wait until the response finishes before deleting this conversation.", 409)
            self.store.delete(session_id)

    @task_run
    def ask(
        self,
        session_id: str,
        question: str,
        mode: str = "auto",
        document_id: str = "",
        *,
        plan: dict | None = None,
        evidence_turn: dict | None = None,
        tool_result: dict | None = None,
        execution_evidence: dict | None = None,
        verified_evidence: dict | None = None,
    ) -> dict:
        if not isinstance(question, str) or not question.strip() or len(question) > 6000:
            raise ChatError("Enter a question between 1 and 6,000 characters.", 400)
        if not isinstance(mode, str) or mode not in {
            "auto",
            "document_qa",
            "document_summary",
            "impact_analysis",
            "change_summary",
        }:
            raise ChatError("Choose a supported question mode.", 400)
        if not isinstance(document_id, str) or (document_id and document_id not in self.index.documents):
            raise ChatError("Choose a document version from the current snapshot.", 400)
        if not self.client:
            raise ChatError(self.config_error or "The model is not configured.", 503)

        with self._lock:
            if session_id in self._active:
                raise ChatError("This conversation already has a response in progress.", 409)
            self._active.add(session_id)

        try:
            session = self.store.load(session_id)
            started = time.monotonic()
            recent_turns = [saved for saved in session["turns"] if saved["status"] == "complete"][-3:]
            history: list[dict[str, str]] = []
            for saved in recent_turns:
                ans = saved.get("answer") or {}
                body = ans.get("markdown") or ans.get("summary") or ""
                history.extend([
                    {"role": "user", "content": saved["question"]},
                    {"role": "assistant", "content": body[:4000]},
                ])

            turn: dict[str, Any] = {
                "id": uuid.uuid4().hex,
                "question": question.strip(),
                "created_at": now(),
                "model": self.client.config.model,
                "status": "complete",
                "case_id": self.data["case_id"],
                "mode": "retrieval",
                "retrieval_method": self.index.retrieval_method,
                "coverage": [],
                "sources": [],
                "answer": None,
                "error": None,
                "validation_errors": [],
            }
            failure: ChatError | None = None
            context: dict | None = None

            try:
                if mode == "auto" and not document_id and plan is None:
                    catalog = {
                        "documents": [
                            {"id": doc["id"], "filename": doc["filename"], "role": doc["role"]}
                            for doc in self.index.documents.values()
                        ],
                        "change_ids": [change["id"] for change in self.data["changes"]],
                        "changes": [
                            {"id": change["id"], "title": change["title"], "category": change["category"]}
                            for change in self.data["changes"]
                        ],
                        "comparison": {
                            side: self.data["parents"][side]["id"]
                            for side in ("old", "new")
                            if side in self.data.get("parents", {})
                        },
                    }
                    recent_meta = [
                        {
                            "question": saved["question"],
                            "mode": saved.get("mode", ""),
                            "plan": saved.get("plan"),
                            "document_ids": [doc["id"] for doc in saved.get("retrieved_documents", [])],
                            "answer_summary": (saved["answer"].get("markdown") or saved["answer"].get("summary") or "")[:2400],
                        }
                        for saved in recent_turns
                    ]
                    plan = self.client.plan(question.strip(), catalog, recent_meta)

                if plan is not None:
                    validate_plan(plan, self.data)
                    turn["plan"] = plan

                summary_result = None
                if (plan and plan["mode"] == "document_summary") or mode == "document_summary":
                    from summaries import run_summary

                    ids = plan["document_ids"] if plan else ([document_id] if document_id else [])
                    selected = [self.index.documents[key] for key in ids] if ids else list(self.index.documents.values())
                    summary_result = run_summary(
                        selected,
                        self.client,
                        question.strip(),
                        language=response_language(question),
                        failures=self.data.get("summary_failures", []),
                        file_resolver=self.summary_file_resolver,
                    )
                    context = summary_result["context"]
                    turn["summary_report"] = summary_result["report"]
                    if (trace := CURRENT.get()) is not None:
                        trace.bundle(context, selected)
                        trace.selection.update(
                            summary_calls=summary_result["report"]["calls"],
                            summary_input_bytes=summary_result["report"]["input_bytes"],
                        )
                elif evidence_turn is not None:
                    if not plan or plan["mode"] != "document_qa" or evidence_turn.get("status") != "complete":
                        raise ChatError("Only a successful previous answer can supply follow-up context.")
                    context = {
                        "mode": "document_qa",
                        "case_id": self.data["case_id"],
                        "changes": [],
                        "documents": [],
                        "required_document_ids": [],
                        "sources": evidence_turn.get("sources", []),
                        "coverage": evidence_turn.get("coverage", []),
                        "retrieved_documents": evidence_turn.get("retrieved_documents", []),
                        "missing_references": self.data.get("missing_references", []),
                        "retrieval_method": "Follow-up on retained conversation context",
                    }
                    if (trace := CURRENT.get()) is not None:
                        trace.bundle(context, list(self.index.documents.values()))
                        trace.skip("retrieval", "retained_sources")
                        trace.skip("context_expansion", "retained_sources")
                else:
                    context = self.index.context(
                        question.strip(),
                        mode=mode,
                        document_id=document_id,
                        plan=plan,
                        qa_policy=self.qa_policy,
                        impact_policy=self.impact_policy,
                        comparison_policy=self.comparison_policy,
                        missing_impact_targets=self.missing_impact_targets,
                        file_resolver=self.summary_file_resolver,
                    )

                if verified_evidence is not None:
                    context["verified_evidence"] = verified_evidence
                if tool_result is not None:
                    if context["mode"] != "conversation" or len(json.dumps(tool_result, ensure_ascii=False)) > 24000:
                        raise ChatError("The read-only tool result is invalid or exceeds its response limit.")
                    context["tool_result"] = tool_result
                if execution_evidence is not None:
                    context["execution_evidence"] = execution_evidence
                    turn["execution_evidence"] = execution_evidence

                context["answer_language"] = response_language(question.strip())
                turn["mode"] = context["mode"]
                turn["requested_mode"] = mode
                turn["selected_document_id"] = document_id
                turn["retrieved_documents"] = context.get("retrieved_documents", [])
                turn["retrieval_method"] = context["retrieval_method"]
                turn["coverage"] = context.get("coverage", [])
                turn["sources"] = context.get("sources", [])
                turn["comparison"] = context.get("comparison")

                if plan and plan["mode"] == "clarification":
                    clar_title = "确认一下" if response_language(question) == "Chinese" else "Quick clarification"
                    answer = normalize_copilot_answer({
                        "title": clar_title,
                        "markdown": plan["clarification"],
                        "follow_up_questions": [],
                    })
                elif summary_result is not None:
                    answer = summary_result["answer"]
                else:
                    self.client.on_batch = self.on_batch
                    answer = self.client.complete(context, history, question.strip())

                refs = build_referenced_documents(context, self.data)
                if refs and not answer.get("referenced_documents"):
                    answer["referenced_documents"] = refs
                validate_answer(answer, context)
                turn["answer"] = answer
            except ChatError as error:
                failure = error
                turn["status"] = "error"
                turn["error"] = str(error)

            turn["duration_ms"] = round((time.monotonic() - started) * 1000)
            attach(turn)
            session["turns"].append(turn)
            if len(session["turns"]) == 1:
                session["title"] = question.strip()[:80]
            session["updated_at"] = now()
            try:
                self.store.save(session)
            except OSError:
                raise ChatError("The response could not be saved to local storage.", 500) from None
            if failure:
                raise failure
            return session
        finally:
            with self._lock:
                self._active.discard(session_id)
