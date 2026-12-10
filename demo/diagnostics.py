from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
import math
import threading
from time import perf_counter
from typing import Callable, Generator, ParamSpec, TypeVar
from urllib.parse import urlsplit
import uuid
from content_config import POLICY


P = ParamSpec("P")
R = TypeVar("R")
STAGES = (
    "routing", "source_resolution", "acquisition", "download", "parsing", "diff",
    "retrieval", "context_expansion", "evidence_selection", "generation",
    "citation_validation", "model_transport", "summary_generation",
)
CURRENT: ContextVar[RunDiagnostics | None] = ContextVar("run_diagnostics", default=None)
ENABLED: ContextVar[bool] = ContextVar("diagnostics_enabled", default=True)
GENERATION: ContextVar[GenerationBudget | None] = ContextVar("generation_budget", default=None)


class GenerationLimit(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class GenerationBudget:
    """Counts HTTP admissions, including failed attempts and compatibility retries."""

    def __init__(self, max_requests: int = 64, max_seconds: float | None = None, clock=perf_counter):
        if isinstance(max_requests, bool) or not isinstance(max_requests, int) or max_requests <= 0:
            raise ValueError("Generation request limit must be a positive integer.")
        if max_seconds is not None and (
            isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float))
            or not math.isfinite(max_seconds) or max_seconds <= 0
        ):
            raise ValueError("Generation deadline must be positive and finite.")
        self.limit = max_requests
        self.requests = 0
        self.clock = clock
        self.deadline = None if max_seconds is None else clock() + max_seconds
        self.blocked = 0
        self._lock = threading.RLock()

    def admit(self, configured_limit: int, timeout: float) -> float:
        with self._lock:
            self.limit = min(self.limit, configured_limit)
            reason = self.exhausted_code()
            if reason:
                self.blocked += 1
                raise GenerationLimit(reason)
            remaining = None if self.deadline is None else self.deadline - self.clock()
            self.requests += 1
            return timeout if remaining is None else min(timeout, remaining)

    def exhausted_code(self) -> str | None:
        with self._lock:
            if self.requests >= self.limit:
                return "generation_request_limit"
            if self.deadline is not None and self.deadline <= self.clock():
                return "generation_deadline"
            return None

    def report(self) -> dict:
        with self._lock:
            return {"limit": self.limit, "admitted_http_requests": self.requests,
                    "blocked_admissions": self.blocked, "deadline_configured": self.deadline is not None,
                    "scope": "Generation HTTP attempts only; embeddings are separately observed, not counted."}


@contextmanager
def generation_run(max_requests: int = 64, max_seconds: float | None = None, *, clock=perf_counter):
    """Share one request cap across routing, generation and retries in a logical run.

    Nested scopes tighten the existing allowance; they never replenish it.
    """
    existing = GENERATION.get()
    proposed = GenerationBudget(max_requests, max_seconds, clock)
    if existing is not None:
        existing.limit = min(existing.limit, proposed.limit)
        if max_seconds is not None:
            deadline = existing.clock() + max_seconds
            existing.deadline = deadline if existing.deadline is None else min(existing.deadline, deadline)
        yield existing
        return
    token = GENERATION.set(proposed)
    try:
        yield proposed
    finally:
        GENERATION.reset(token)


def environment(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme in {"http", "https"} and parsed.hostname:
        host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        port = f":{parsed.port}" if parsed.port is not None else ""
        return f"{parsed.scheme}://{host}{port}{parsed.path.rstrip('/')}"
    return "local"


class RunDiagnostics:
    def __init__(self, entrypoint: str, origin: str = "local"):
        self.run_id = uuid.uuid4().hex
        self.task_id = uuid.uuid4().hex
        self.entrypoint = entrypoint
        self.origin = environment(origin)
        self.started = perf_counter()
        self.task = "unknown"
        self.spans: list[dict] = []
        self.skipped: dict[str, str] = {}
        self.documents: dict[tuple, dict] = {}
        self.ranking: list[dict] = []
        self.selection: dict = {"status": "not_executed"}
        self.models: list[dict] = []
        self.generation_budget = None
        self._lock = threading.RLock()
        self.policy = {
            "diagnostics": "s0-v1", "business_policy": "unchanged",
            "max_documents": POLICY.max_documents, "max_children": POLICY.max_children,
            "max_comparison_changes": POLICY.max_changes,
            "chunk_unit": "existing_source_block", "context_policy": "existing-flat-v1",
        }

    def skip(self, stage: str, reason: str) -> None:
        with self._lock:
            self.skipped[stage] = reason

    def add_documents(self, documents: list[dict]) -> None:
        with self._lock:
            for doc in documents:
                source = doc.get("provenance", {})
                number, _, version = doc.get("filename", doc.get("id", "")).rsplit("\\", 1)[-1].rpartition("_")
                identity = {
                    "environment": environment(source.get("origin", self.origin)),
                    "number": source.get("number", number),
                    "version": source.get("version", version.rsplit(".", 1)[0]),
                    "sha256": doc.get("sha256"),
                    "object_id": source.get("object_id"),
                    "block_count": len(doc.get("blocks", [])),
                    "parser": doc.get("extractor_version", "unknown"),
                }
                key = tuple(identity[name] for name in ("environment", "number", "version", "sha256"))
                self.documents[key] = identity

    def candidates(self, scanned: int, eligible: int, returned: int, limit: int, mode: str) -> None:
        with self._lock:
            self.ranking.append({
                "mode": mode, "scanned_blocks": scanned, "eligible_candidates": eligible,
                "returned_seeds": returned, "top_k": limit,
                "omitted_at_ranking": max(0, eligible - returned),
            })

    def bundle(self, context: dict, documents: list[dict]) -> None:
        mode = context["mode"]
        method = context["retrieval_method"]
        self.task = {
            "document_qa": "summary" if method.startswith("Document overview:") else "qa",
            "document_summary": "summary",
            "change_summary": "comparison", "impact_analysis": "impact",
        }.get(mode, mode)
        selected_ids = {row["id"] for row in context.get("retrieved_documents", [])}
        selected_ids.update(source["document_id"] for source in context["sources"])
        self.add_documents([doc for doc in documents if doc["id"] in selected_ids])
        self.policy.update(
            route_mode=mode,
            configured_retrieval_mode=self.policy.get("configured_retrieval_mode", "unknown"),
            selection_method=(
                ("ordered_summary_windows" if mode == "document_summary" else "overview_sampling") if self.task == "summary" else
                "deterministic_diff" if self.task == "comparison" else
                "none" if mode in {"conversation", "clarification"} else "ranked"
            ),
        )
        self.policy["actual_retrieval_modes"] = sorted({row["mode"] for row in self.ranking}) or ["not_applicable"]
        self.selection["source_document_ids"] = sorted(selected_ids)
        self.selection.update(
            status="success", final_sources=len(context["sources"]),
            final_source_characters=sum(len(source["text"]) for source in context["sources"]),
            source_ids=[source["id"] for source in context["sources"]],
            change_count=len(context.get("changes", [])),
            change_child_pairs=len(context.get("change_evidence", [])),
        )
        if self.task in {"summary", "comparison", "conversation", "clarification"}:
            self.skip("retrieval", self.policy["selection_method"])
        if self.task != "qa" and self.task != "summary":
            self.skip("context_expansion", "no_neighbor_expansion_on_this_path")
        if self.task != "comparison" and self.task != "impact":
            self.skip("diff", "task_does_not_compare_versions")

    def report(self, status: str = "success") -> dict:
        with self._lock:
            stages = {}
            for stage in STAGES:
                spans = [span for span in self.spans if span["stage"] == stage]
                stages[stage] = {
                    "status": spans[-1]["status"] if spans else (
                        "not_applicable" if stage in self.skipped else "not_executed"
                    ),
                    "duration_ms": round(sum(span["duration_ms"] for span in spans), 3) if spans else None,
                    "attempts": len(spans),
                    "failed_attempts": sum(span["status"] == "failed" for span in spans),
                    "reason": None if spans else self.skipped.get(stage, "not_reached_or_not_observed"),
                }
            return deepcopy({
                "schema_version": 1, "run_id": self.run_id, "task_id": self.task_id, "task": self.task,
                "entrypoint": self.entrypoint, "environment": self.origin, "status": status,
                "duration_ms": round((perf_counter() - self.started) * 1000, 3),
                "timing_scope": "Observed inclusive spans; nested stage durations are not additive.",
                "documents": list(self.documents.values()), "stages": stages, "spans": self.spans,
                "ranking": self.ranking, "selection": self.selection, "policy": self.policy,
                "model_calls": self.models,
                "generation_budget": self.generation_budget.report() if self.generation_budget else {"status": "not_executed"},
                "token_usage": {"status": "reported" if self.models and all(
                    call["usage"]["status"] == "reported" for call in self.models
                ) else "unknown", "scope": "Per-request provider counts are in model_calls; no token estimates are made."},
                "input_token_budget": {"status": "unknown", "reason": "No existing tokenizer or total input-token limiter."},
                "business_quality": {"status": "unlabeled"},
            })


@contextmanager
def capture(entrypoint: str, origin: str = "local", *, max_generation_requests: int = 64,
            generation_timeout_seconds: float | None = None) -> Generator[RunDiagnostics, None, None]:
    trace = RunDiagnostics(entrypoint, origin)
    token = CURRENT.set(trace)
    try:
        with generation_run(max_generation_requests, generation_timeout_seconds) as budget:
            trace.generation_budget = budget
            yield trace
    finally:
        CURRENT.reset(token)


@contextmanager
def stage(name: str) -> Generator[None, None, None]:
    trace = CURRENT.get()
    if trace is None:
        yield
        return
    started = perf_counter()
    span = {"stage": name, "status": "success", "error_type": None}
    try:
        yield
    except BaseException as error:
        span.update(status="failed", error_type=type(error).__name__)
        if name == "evidence_selection":
            trace.selection["status"] = "failed"
        raise
    finally:
        span["duration_ms"] = round((perf_counter() - started) * 1000, 3)
        with trace._lock:
            trace.spans.append(span)


def observed(name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with stage(name):
                return function(*args, **kwargs)
        return wrapper
    return decorate


def task_run(function: Callable[P, R]) -> Callable[P, R]:
    @wraps(function)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        if CURRENT.get() is not None:
            return function(*args, **kwargs)
        if not ENABLED.get():
            with generation_run():
                return function(*args, **kwargs)
        owner = args[0]
        with capture("wrs" if hasattr(owner, "base") else "local", getattr(owner, "base", "local")):
            return function(*args, **kwargs)
    return wrapper


def selection_run(function: Callable[P, dict]) -> Callable[P, dict]:
    @wraps(function)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> dict:
        trace = CURRENT.get()
        if trace is not None:
            index = args[0]
            trace.policy["configured_retrieval_mode"] = "hybrid" if index.ranker else "lexical_only"
            trace.policy["document_filter"] = "Existing task-selected documents; no cross-environment expansion."
            trace.policy["lexical_eligibility"] = "At least two matched terms, or an existing d2000/effectivity exception."
            if index.ranker:
                configuration = getattr(getattr(index.ranker, "client", None), "config", None)
                model = getattr(configuration, "embedding_model", None)
                dimensions = getattr(index.ranker, "dimensions", None)
                if isinstance(model, str) and isinstance(dimensions, int):
                    from retrieval import SEMANTIC_FLOOR
                    trace.policy["embedding"] = {
                        "status": "configured", "model": model,
                        "dimensions": dimensions, "semantic_floor": SEMANTIC_FLOOR,
                        "fusion": {"method": "reciprocal_rank", "k": 60, "lexical_weight": 0.45, "semantic_weight": 0.55},
                    }
                else:
                    trace.policy["embedding"] = {"status": "unknown", "reason": "Injected ranker configuration is not observable."}
            else:
                trace.policy["embedding"] = {"status": "not_applicable", "reason": "No embedding ranker on this path."}
        with stage("evidence_selection"):
            result = function(*args, **kwargs)
        if trace is not None:
            trace.bundle(result, list(index.documents.values()))
        return result
    return wrapper


def usage(record: dict, response: dict) -> None:
    raw = response.get("usage")
    if not isinstance(raw, dict):
        return
    for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = raw.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            record["usage"][name] = value
    details = raw.get("completion_tokens_details")
    if isinstance(details, dict):
        value = details.get("reasoning_tokens")
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            record["usage"]["reasoning_tokens"] = value
    if any(value is not None for key, value in record["usage"].items() if key != "status"):
        record["usage"]["status"] = "reported"


def completion_metadata(record: dict, response: dict) -> None:
    """Persist only allowlisted metadata; provider strings are never diagnostic text."""
    usage(record, response)
    choices = response.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    reason = choice.get("finish_reason")
    record["finish_reason"] = reason if isinstance(reason, str) and reason in {
        "stop", "length", "content_filter", "tool_calls", "function_call",
    } else "unknown"
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    record["content_characters"] = len(content) if isinstance(content, str) else None
    record["content_utf8_bytes"] = len(content.encode("utf-8", errors="replace")) if isinstance(content, str) else None


def safe_failure_code(error: BaseException) -> str:
    code = getattr(error, "code", None)
    return code if isinstance(code, str) and code in {
        "generation_request_limit", "generation_deadline", "generation_failed",
        "output_token_limit", "content_filtered", "unexpected_finish_reason", "model_refusal",
        "missing_message", "missing_content", "empty_content", "missing_completion",
        "invalid_response_json", "invalid_response_envelope", "invalid_structured_json",
        "invalid_structured_object", "response_size_limit", "transport_timeout",
        "provider_http_error", "transport_connection", "transport_tls", "transport_dns",
    } else "generation_failed"


@contextmanager
def model_request(kind: str, payload: dict, timeout: float) -> Generator[dict, None, None]:
    record = {
        "kind": kind, "model": payload["model"], "timeout_seconds": timeout,
        "output_token_limit": payload.get("max_completion_tokens", payload.get("max_tokens")),
        "usage": {"status": "unknown", "prompt_tokens": None, "completion_tokens": None, "total_tokens": None,
                  "reasoning_tokens": None},
        "http_status": None, "transport_status": "unknown", "finish_reason": "unknown", "content_characters": None,
        "content_utf8_bytes": None, "failure_code": None, "generation_status": "unknown",
    }
    trace = CURRENT.get()
    if trace is not None:
        with trace._lock:
            trace.models.append(record)
    try:
        with stage("model_transport"):
            yield record
    except BaseException as error:
        record.update(status="failed", error_type=type(error).__name__)
        status = getattr(error, "code", None)
        if isinstance(status, int) and not isinstance(status, bool):
            record.update(http_status=status, failure_code=f"http_{status}")
        elif record["failure_code"] is None:
            record["failure_code"] = "transport_timeout" if isinstance(error, TimeoutError) else "transport_failed"
        record["transport_status"] = ("success" if record["http_status"] == 200 else
                                      "http_error" if record["http_status"] is not None else "failed")
        raise
    else:
        record["status"] = "success"
        record["transport_status"] = "success"


def attach(turn: dict) -> None:
    trace = CURRENT.get()
    if trace is not None:
        if trace.task == "unknown" or turn.get("mode") in {"metadata", "tree_list", "tree_count", "version_check", "tool_task", "follow_up"}:
            trace.task = turn.get("mode", "unknown")
        if trace.task in {"metadata", "tree_list", "tree_count", "version_check", "tool_task", "follow_up", "conversation", "clarification"}:
            trace.skip("retrieval", "task_does_not_retrieve_new_content")
            trace.skip("context_expansion", "task_does_not_expand_new_content")
        turn["diagnostics"] = trace.report("failed" if turn.get("status") == "error" else "success")


def redact(report: dict) -> dict:
    result = deepcopy(report)
    result["run_id"] = "redacted-run"
    result["task_id"] = "redacted-task"
    result["environment"] = "environment-1"
    for i, document in enumerate(result["documents"], 1):
        document.update(environment="environment-1", number=f"DOCUMENT-{i}", version="REDACTED",
                        sha256="redacted", object_id="redacted")
    result["selection"].pop("source_ids", None)
    result["selection"].pop("requested_document_ids", None)
    result["selection"].pop("source_document_ids", None)
    if "used_characters_per_child" in result["selection"]:
        result["selection"]["used_characters_per_child"] = {
            f"DOCUMENT-{i}": value for i, value in enumerate(result["selection"]["used_characters_per_child"].values(), 1)
        }
    for call in result["model_calls"]:
        call["model"] = "configured-model"
    if "model" in result["policy"].get("embedding", {}):
        result["policy"]["embedding"]["model"] = "configured-embedding-model"
    return result
