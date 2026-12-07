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
from typing import Any, Callable

from analysis import tokens, word_diff
from diagnostics import CURRENT, attach, observed, selection_run, stage, task_run
from llm import ANSWER_SCHEMA, COMPARISON_SCHEMA, ChatError, ModelClient, bound_comparison_schema, response_schema
from retrieval import HybridEvidenceIndex, change_neighbors, change_query
from qa_structure import QAPolicy
from comparison_work import ComparisonPolicy
from impact_work import ImpactPolicy


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def response_language(text: str) -> str:
    return "Chinese" if re.search(r"[\u3400-\u9fff]", text) else "English"


def validate_plan(plan: dict, data: dict) -> None:
    if not isinstance(plan, dict) or set(plan) != {"mode", "document_ids", "change_ids", "query", "clarification"}:
        raise ChatError("The question router returned an invalid plan.")
    if not isinstance(plan["mode"], str) or plan["mode"] not in {"document_qa", "document_summary", "change_summary", "impact_analysis", "conversation", "clarification"}:
        raise ChatError("The question router returned an unsupported task.")
    docs = {doc["id"]: doc for doc in [*data["parents"].values(), *data["children"]]}
    for field, allowed in (("document_ids", set(docs)), ("change_ids", {c["id"] for c in data["changes"]})):
        values = plan[field]
        if (
            not isinstance(values, list) or not all(isinstance(value, str) for value in values)
            or len(values) != len(set(values)) or not set(values).issubset(allowed)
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
            raise ChatError(f"Invalid model answer: missing supporting source evidence at {path}.")
        for index, item in enumerate(value):
            validate_shape(item, schema["items"], f"{path}[{index}]")
    elif kind == "string" and (len(value.strip()) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 12000)):
        raise ChatError(f"Invalid model answer: text length is out of bounds at {path}.")


def validate_comparison(answer: dict, context: dict) -> None:
    validate_shape(answer, bound_comparison_schema(context["changes"]))
    changes = {change["id"]: change for change in context["changes"]}
    accounted: set[str] = set()
    counts: Counter[str] = Counter()
    for group in answer["change_groups"]:
        ids = group["change_ids"]
        if len(set(ids)) != len(ids) or accounted.intersection(ids) or not set(ids).issubset(changes):
            raise ChatError("Each supplied change must appear in exactly one comparison group; no unknown or duplicate IDs.")
        expected: set[str] = set()
        cited = set(group["citations"])
        if len(cited) != len(group["citations"]):
            raise ChatError("Comparison citations must not contain duplicates.")
        for change_id in ids:
            change = changes[change_id]
            if group["kind"] != change["kind"]:
                raise ChatError("Comparison groups must preserve substantive, administrative, editorial and uncertain kinds.")
            for side in ("old", "new"):
                own = set(change[f"{side}_sources"])
                expected.update(own)
                if own and not own.intersection(cited):
                    raise ChatError(
                        f"Comparison group for {change_id} must cite its {side} wording; "
                        "replacements require both old and new evidence."
                    )
        if group["kind"] == "substantive":
            if len({changes[change_id]["category"] for change_id in ids}) > 1:
                raise ChatError("Keep reference additions, terminology edits and requirement edits in separate comparison themes.")
        if not cited.issubset(expected):
            raise ChatError("Comparison citations must belong to that group's own changes.")
        accounted.update(ids)
        counts[group["kind"]] += 1
    if accounted != set(changes):
        raise ChatError("Comparison omitted changes: " + ", ".join(sorted(set(changes) - accounted)) + ".")
    if any(counts[kind] > 1 for kind in ("administrative", "editorial", "uncertain")):
        raise ChatError("Present each secondary kind in one group; keep independent substantive requirements separate.")


def bind_comparison_sources(answer: dict, context: dict) -> dict:
    validate_shape(answer, response_schema(context))
    changes = {change["id"]: change for change in context["changes"]}
    groups = [{**group, "kind": "substantive"} for group in answer["change_groups"]]
    for kind, title in (
        ("administrative", "Approval / revision-history text differences"),
        ("editorial", "Editorial / contents text differences"),
        ("uncertain", "Unclassified text differences requiring verification"),
    ):
        ids = [change["id"] for change in context["changes"] if change["kind"] == kind]
        if ids:
            groups.append({
                "kind": kind, "title": f"{title} ({len(ids)})", "change_ids": ids,
                "before": "Original extracted text is retained in the full comparison below.",
                "after": "Updated extracted text is retained in the full comparison below. "
                         "This presentation category does not establish business significance.",
            })
    return {
        **answer,
        "change_groups": [{
            **group,
            "citations": list(dict.fromkeys(
                source_id for change_id in group["change_ids"]
                for source_id in changes[change_id]["old_sources"] + changes[change_id]["new_sources"]
            )),
        } for group in groups],
    }


@observed("citation_validation")
def validate_answer(answer: dict, context: dict) -> None:
    if context["mode"] == "document_summary":
        sources = {s["id"]: s for s in context["sources"]}
        for document in context["summary_report"]["documents"]:
            for claim in document["final_claims"]:
                source_id = claim.get("source_id")
                if source_id is None and claim.get("citation_status") == "unmatched_quote":
                    continue
                source = sources.get(source_id)
                if source is None or source["document_id"] != document["document_id"]:
                    raise ChatError("Final summary cites a different document/version or missing original source.", 422)
        return
    if context.get("mode") == "change_summary":
        validate_comparison(answer, context)
        return
    validate_shape(answer, ANSWER_SCHEMA)
    if context.get("qa_blocked"):
        from qa_structure import insufficient_answer
        if answer != insufficient_answer(context):
            raise ChatError("Necessary QA context is missing; a definitive generated answer is not allowed.", 422)
    if context.get("mode") == "document_qa":
        if answer["documents"] or answer["parent_changes"]:
            raise ChatError("Document Q&A must not invent parent changes or downstream impact cards.")
        if context["sources"] and not answer["citations"]:
            raise ChatError("A document answer must cite supporting source evidence.")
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
    reported_changes = {item["change_id"] for item in answer["parent_changes"]}
    for doc in answer["documents"]:
        own = {key for key, source in source_by_id.items() if source["document_id"] == doc["document_id"]}
        unprocessed = (
            doc["document_id"] in context.get("impact_unprocessed_document_ids", set())
            and doc["assessment"] == "insufficient_evidence"
            and not doc["citations"] and not doc["relevant_areas"]
            and not doc["potential_impacts"]
        )
        if own and not own.intersection(doc["citations"]) and not unprocessed:
            raise ChatError("A document assessment did not cite its own source version.")
        if context.get("impact_policy") and not set(doc["citations"]).issubset(own):
            raise ChatError("Document assessments may cite only their own downstream version.", 422)
        if not own and doc["assessment"] != "insufficient_evidence":
            raise ChatError("A document without retrieved evidence must be marked insufficient evidence.")
        for index, area in enumerate(doc["relevant_areas"], 1):
            if context.get("impact_policy") and not set(area["citations"]).issubset(own):
                raise ChatError("Relevant areas may cite only their own downstream version.", 422)
            if not own.intersection(area["citations"]):
                raise ChatError(
                    f"Relevant area {index} for {doc['document_id']} must cite that downstream document's "
                    "own source, not just a parent or another document. Remove unsupported areas."
                )
        for impact in doc["potential_impacts"]:
            cited = set(impact["citations"])
            change = changes.get(impact["change_id"])
            if not change:
                raise ChatError("A potential impact references an unavailable parent change.")
            if impact["change_id"] not in reported_changes:
                raise ChatError("A potential impact's parent change must also appear in the key changes.")
            parent_sources = set(change["old_sources"] + change["new_sources"])
            if context.get("impact_policy"):
                for side in ("core_old_sources", "core_new_sources"):
                    if change[side] and not cited.intersection(change[side]):
                        raise ChatError("An impact must cite both applicable parent diff sides, not just surrounding context.", 422)
            pair_sources = {
                source_id for evidence in context.get("change_evidence", [])
                if evidence["change_id"] == impact["change_id"]
                and evidence["document_id"] == doc["document_id"]
                for source_id in evidence["source_ids"]
            }
            child_sources = pair_sources if "change_evidence" in context else own
            if (
                not parent_sources.intersection(cited) or not child_sources.intersection(cited)
                or not cited.issubset(parent_sources | child_sources)
            ):
                raise ChatError(
                    "A potential impact must cite its identified parent change and the matching "
                    "change-to-document retrieval evidence."
                )
        if doc["assessment"] == "insufficient_evidence" and doc["potential_impacts"]:
            raise ChatError("An insufficient-evidence assessment cannot claim specific potential impacts.")
    for action in answer["recommended_actions"]:
        if not action["citations"]:
            raise ChatError("A recommended action is missing supporting source evidence.")
    if (answer["parent_changes"] or answer["documents"]) and not answer["citations"] and not (
        context.get("impact_blocked") and not source_by_id
        and all(d["assessment"] == "insufficient_evidence" for d in answer["documents"])
    ):
        raise ChatError("The answer summary is missing source evidence.")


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
        return "Lexical-only fallback: semantic embeddings are unavailable; matches are candidates, not proof."

    def task_rank(self, query: str, documents: list[dict], limit: int) -> list[dict]:
        if self.ranker:
            try:
                if (trace := CURRENT.get()) is not None:
                    trace.policy["embedding_retrieval"] = {
                        "model": self.ranker.client.config.embedding_model,
                        "dimensions": self.ranker.client.config.embedding_dimensions,
                        "chunks": getattr(self.ranker, "chunk_policy", "original_blocks"),
                        "query_pooling": "normalized_sum_of_1600_character_windows"
                            if hasattr(self.ranker, "chunk_policy") else "whole_query",
                        "top_k": limit, "filters": "exact_selected_document_identities",
                    }
                vector = self.ranker.embed_queries([query])[0]
                return self._rank(query, documents, vector, limit)
            except ChatError as error:
                if (trace := CURRENT.get()) is not None:
                    trace.policy["embedding_failure"] = {"error_type": type(error).__name__, "status": error.status}
                raise ChatError("Hybrid retrieval failed; no lexical-only answer was silently substituted. "
                                "Check the embedding service and retry.", error.status) from error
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
                    **block, "document_id": document["id"],
                    "score": round(score, 3), "matched_terms": hits,
                    "retrieval_method": "lexical",
                })
        if (trace := CURRENT.get()) is not None:
            trace.candidates(sum(len(doc["blocks"]) for doc in documents), len(scored), min(limit, len(scored)), limit, "lexical")
        return sorted(scored, key=lambda item: (-item["score"], item["id"]))[:limit]

    @selection_run
    def context(
        self, question: str, previous_question: str = "", previous_mode: str = "",
        mode: str = "auto", document_id: str = "", plan: dict | None = None,
        *, qa_policy: QAPolicy | None = None, impact_policy: ImpactPolicy | None = None,
        missing_impact_targets: list[dict] | None = None,
        previous_impact: dict | None = None, model_identity: str = "",
    ) -> dict:
        overview_requested = bool(re.search(
            r"\bwhat (?:is|are)\b[^?\n]{1,120}\babout\b|"
            r"\b(?:summarize|summarise|summary|overview)\b|"
            r"概述|概括|主要内容|讲什么|讲的什么|介绍一下",
            question, re.I,
        ))
        if plan is not None:
            validate_plan(plan, self.data)
            if plan["mode"] in {"conversation", "clarification"}:
                return {
                    "mode": plan["mode"], "case_id": self.data["case_id"],
                    "changes": [], "documents": [], "required_document_ids": [],
                    "coverage": [], "sources": [], "missing_references": [],
                    "retrieval_method": "No document retrieval.",
                }
            question = plan["query"]
            mode = plan["mode"]
        if mode not in {"auto", "document_qa", "impact_analysis", "change_summary"}:
            raise ChatError("Choose a supported question mode.", 400)
        if document_id and document_id not in self.documents:
            raise ChatError("The selected document version is not in this snapshot.", 400)
        requested_mode = mode
        if re.fullmatch(r"\s*(?:hi|hello|hey|good (?:morning|afternoon|evening)|thanks|thank you)[!.,\s]*", question, re.I):
            return {
                "mode": "conversation",
                "case_id": self.data["case_id"], "changes": [], "documents": [],
                "required_document_ids": [], "coverage": [], "sources": [],
                "missing_references": self.data["missing_references"],
                "retrieval_method": "No document retrieval for a greeting.",
            }

        def mentioned(text: str) -> list[dict]:
            found = []
            for child in self.data["children"]:
                base = child["id"].rsplit("_", 1)[0]
                requested = re.findall(r"(?<![A-Z0-9])" + re.escape(base) + r"_([A-Z]+)\b", text, re.I)
                if any(revision.upper() != child["id"].rsplit("_", 1)[1] for revision in requested):
                    raise ChatError("The requested downstream version is not supplied. Select an available version.", 400)
                if re.search(
                    r"(?<![A-Z0-9])" + re.escape(base) + r"(?:_[A-Z]+)?(?![A-Z0-9])",
                    text, re.I,
                ):
                    found.append(child)
            parent_id = self.data["parents"]["old"]["id"].rsplit("_", 1)[0]
            parents = self.data["parents"]
            known_revisions = {side["id"].rsplit("_", 1)[1] for side in parents.values()}
            rev_old = parents["old"]["id"].rsplit("_", 1)[1]
            rev_new = parents["new"]["id"].rsplit("_", 1)[1]
            parent_revisions = re.findall(
                r"(?<![A-Z0-9])" + re.escape(parent_id) + r"(?:_|\s+revision\s+)([A-Z]{2})\b",
                text, re.I,
            )
            if any(revision.upper() not in {rev.upper() for rev in known_revisions} for revision in parent_revisions):
                raise ChatError("Only the supplied parent versions are available for this case.", 400)
            if re.search(r"(?<![A-Z0-9])" + re.escape(parent_id) + r"(?:_[A-Z]+)?(?![A-Z0-9])", text, re.I):
                mentions_old = bool(re.search(r"(?:\b|_)" + re.escape(rev_old) + r"\b|\bprevious\b|\bold\b", text, re.I))
                mentions_new = bool(re.search(r"(?:\b|_)" + re.escape(rev_new) + r"\b|\bupdated\b|\bnew\b", text, re.I))
                if mentions_old and not mentions_new:
                    found.append(parents["old"])
                elif mentions_new and not mentions_old:
                    found.append(parents["new"])
                else:
                    found.extend(parents.values())
            unique = {doc["id"]: doc for doc in found}
            return list(unique.values())

        explicit = [self.documents[key] for key in plan["document_ids"]] if plan else mentioned(question)
        if document_id:
            if explicit and document_id not in {doc["id"] for doc in explicit}:
                raise ChatError("The question names a different file than the selected version. Update the scope selection.", 400)
            explicit = [self.documents[document_id]]
        all_requested = not plan["document_ids"] if plan else bool(re.search(r"\ball\b|\bseven\b|全部|所有", question, re.I))
        if document_id:
            all_requested = False
        follow_up = bool(re.search(
            r"\bit\b|\bthis\b|\bthat\b|\bthere\b|\bthey\b|what about|how about|^\s*(?:and|also)\b|该文档|这个|那",
            question, re.I,
        ))
        if plan:
            follow_up = False
        if not explicit and not all_requested and follow_up:
            explicit = mentioned(previous_question)
        impact_requested = bool(re.search(
            r"\bimpact\b|\baffected\b|\baffect(?:s|ed|ing)?\b|"
            r"\bconflict\b|\balign(?:ment|ed)?\b|\bshould change\b|\bneed(?:s)? to change\b|"
            r"\b(?:assess|analyze|review)\b.*\bdownstream\b|"
            r"^\s*review\s+[A-Z0-9_-]+(?:\s|$)|"
            r"\bchange[- ]impact\b|影响|下游|冲突|受影响|影响分析",
            question, re.I,
        ))
        summary_requested = bool(re.search(
            r"\bwhat changed\b|\bchanges? between\b|\bdiff\b|"
            r"\bcompare\b.*(?:\bAC\b|\bAD\b|\brevisions?\b)|"
            r"\brevision changes?\b|\bhow did\b.*\bchange\b|差异|区别|改了什么|变化",
            question, re.I,
        ))
        if requested_mode != "auto":
            mode = requested_mode
        elif impact_requested:
            mode = "impact_analysis"
        elif summary_requested:
            mode = "change_summary"
        elif follow_up and previous_mode in {"impact_analysis", "change_summary", "document_qa"}:
            mode = previous_mode
        else:
            mode = "document_qa"

        children = self.data["children"]
        if mode == "impact_analysis":
            if not children and not (impact_policy and (missing_impact_targets or self.data.get("missing_children"))):
                raise ChatError("No downstream documents were supplied for this snapshot. Load an explicit downstream scope before requesting impact analysis.", 400)
            if document_id and self.documents[document_id]["role"] != "child":
                raise ChatError("For impact analysis, select a downstream document or all downstream documents.", 400)
            selected = (
                [doc for doc in explicit if doc["role"] == "child"]
                if explicit and not all_requested else []
            ) or children
            selected_changes = [
                change for change in self.data["changes"]
                if change["category"] in {"requirement", "reference", "terminology", "content"}
                or re.search(r"all changes|approval|editorial|history|全部|审批", question, re.I)
            ]
            requested_changes = set(plan["change_ids"]) if plan else set(re.findall(r"\bCHG-\d+\b", question.upper()))
            if requested_changes:
                available = {change["id"] for change in self.data["changes"]}
                if not requested_changes.issubset(available):
                    raise ChatError("A requested parent change ID is not in this snapshot.", 400)
                selected_changes = [change for change in self.data["changes"] if change["id"] in requested_changes]
        elif mode == "change_summary":
            selected = []
            selected_changes = [
                change for change in self.data["changes"]
                if not plan or not plan["change_ids"] or change["id"] in plan["change_ids"]
            ]
        else:
            selected = explicit or list(self.documents.values())
            selected_changes = []

        if mode == "impact_analysis" and impact_policy is not None:
            from impact_work import context as joint_context
            return joint_context(self, selected_changes, selected, question, impact_policy,
                                 missing_targets=missing_impact_targets, previous=previous_impact,
                                 model_identity=model_identity)
        sources: dict[str, dict] = {}

        def add(doc: dict, block: dict) -> str:
            key = f"{doc['id']}:{block['id']}"
            sources[key] = {
                "id": key, "document_id": doc["id"], "filename": doc["filename"],
                "role": doc["role"], "anchor": block["id"], "location": block["location"],
                "text": block["text"], "sha256": doc["sha256"],
                "location_metadata": block.get("location_metadata", {}),
            }
            if "provenance" in doc:
                sources[key]["provenance"] = doc["provenance"]
            return key

        parent_changes = []
        for change in selected_changes:
            parent_changes.append({
                "id": change["id"], "title": change["title"], "category": change["category"],
                "kind": {
                    "requirement": "substantive", "reference": "substantive", "terminology": "substantive",
                    "content": "substantive", "approval": "substantive",
                    "administrative": "administrative", "editorial": "editorial",
                    "unclassified": "uncertain",
                }[change["category"]],
                "action": change["action"], "operation": change["operation"],
                "old_text": change["old_text"], "new_text": change["new_text"],
                "old_sources": [add(self.data["parents"]["old"], block) for block in change["old_blocks"]],
                "new_sources": [add(self.data["parents"]["new"], block) for block in change["new_blocks"]],
                "context_sources": [] if mode == "change_summary" else [
                    add(doc, block) for doc, block in change_neighbors(self.data, change)
                ],
            })

        if mode == "change_summary":
            return {
                "mode": mode, "case_id": self.data["case_id"],
                "comparison": {
                    side: {
                        "id": self.data["parents"][side]["id"], "filename": self.data["parents"][side]["filename"],
                        **({"provenance": self.data["parents"][side]["provenance"]} if "provenance" in self.data["parents"][side] else {}),
                    }
                    for side in ("old", "new")
                },
                "comparison_notes": [
                    "Referenced instructions were not supplied: " + ", ".join(self.data["missing_references"]) +
                    ". Their detailed rules cannot be confirmed.",
                ] if self.data["missing_references"] else [],
                "version_source": self.data["scenario"]["version_source"],
                "relationship_source": self.data["scenario"]["relationship_source"],
                "missing_references": self.data["missing_references"],
                "changes": parent_changes, "documents": [], "required_document_ids": [],
                "comparison_diffs": {change["id"]: word_diff(change["old_text"], change["new_text"])
                                     for change in parent_changes if change["kind"] == "substantive"},
                "coverage": [], "change_evidence": [], "sources": list(sources.values()),
                "retrieval_method": "Deterministic paragraph and word diff; model summarizes supplied changes.",
            }

        coverage = []
        change_evidence = []
        if mode == "document_qa" and qa_policy is not None:
            from qa_structure import select
            return select(self, selected, question, qa_policy)
        if mode == "document_qa":
            query = question + ("\nFollow-up context: " + previous_question if follow_up else "")
            if overview_requested:
                ranked = []
                per_document = max(1, 24 // len(selected)) if selected else 24
                for doc in selected:
                    blocks = doc["blocks"]
                    if len(blocks) <= per_document:
                        positions = list(range(len(blocks)))
                    else:
                        positions = list(range(min(6, per_document)))
                        for position, block in enumerate(blocks):
                            if re.search(
                                r"\b(?:purpose|scope|objective|introduction)\b|目的|范围|概述",
                                block["text"], re.I,
                            ):
                                for candidate in range(position, min(position + 3, len(blocks))):
                                    if candidate not in positions and len(positions) < per_document:
                                        positions.append(candidate)
                        for slot in range(per_document):
                            position = round(slot * (len(blocks) - 1) / max(1, per_document - 1))
                            if position not in positions and len(positions) < per_document:
                                positions.append(position)
                    ranked.extend(
                        {**blocks[position], "document_id": doc["id"]}
                        for position in sorted(positions)
                    )
                if (trace := CURRENT.get()) is not None:
                    trace.selection.update(available_blocks=sum(len(doc["blocks"]) for doc in selected),
                                           seed_blocks=len(ranked), seed_policy="opening_purpose_sample",
                                           per_document_seed_limit=per_document)
            else:
                query_vector = self.ranker.embed_queries([query])[0] if self.ranker else None
                ranked = self._rank(query, selected, query_vector, 8)
            retained: list[tuple[dict, dict]] = []
            for result in ranked:
                document = self.documents[result["document_id"]]
                retained.append((document, result))
            selected_keys = {(doc["id"], block["id"]) for doc, block in retained}
            expanded = list(retained)
            with stage("context_expansion"):
                for doc, block in retained:
                    position = next(i for i, candidate in enumerate(doc["blocks"]) if candidate["id"] == block["id"])
                    for neighbor_position in (position - 1, position + 1):
                        if 0 <= neighbor_position < len(doc["blocks"]):
                            neighbor = doc["blocks"][neighbor_position]
                            key = (doc["id"], neighbor["id"])
                            if key not in selected_keys:
                                selected_keys.add(key)
                                expanded.append((doc, neighbor))
            remaining = 23000
            skipped_for_characters = 0
            retained_ids_by_doc: dict[str, list[str]] = {}
            for doc, block in expanded[:24]:
                if len(block["text"]) > remaining:
                    skipped_for_characters += 1
                    continue
                source_id = add(doc, block)
                retained_ids_by_doc.setdefault(doc["id"], []).append(source_id)
                remaining -= len(block["text"])
            if (trace := CURRENT.get()) is not None:
                trace.selection.update(
                    seed_blocks=len(ranked), expanded_blocks=len(expanded),
                    source_limit=24, character_limit=23000, used_characters=23000 - remaining,
                    omissions={"expanded_item_limit": max(0, len(expanded) - 24),
                               "block_exceeds_remaining_characters": skipped_for_characters,
                               "outside_seed_and_neighbors": sum(len(doc["blocks"]) for doc in selected) - len(expanded)},
                    omission_scope="Selection-stage counts; ranking omissions are recorded separately and may overlap.",
                )
            coverage = [{
                "document_id": doc["id"], "total_paragraphs": len(doc["blocks"]),
                "retrieved_paragraphs": len(retained_ids_by_doc.get(doc["id"], [])),
                "source_ids": retained_ids_by_doc.get(doc["id"], []),
                "text_review": (
                    "Representative overview excerpts only; not an exhaustive document review."
                    if overview_requested else
                    "Retrieved excerpts only; not an exhaustive document review."
                ),
            } for doc in selected if retained_ids_by_doc.get(doc["id"])]
        else:
            query_texts = [
                "\n".join((
                    question,
                    "Previous follow-up: " + previous_question if follow_up else "",
                    change_query(self.data, change),
                ))
                for change in selected_changes
            ]
            query_vectors = self.ranker.embed_queries(query_texts) if self.ranker else [None] * len(query_texts)
            ranked_by_change: list[list[list[dict]]] = []
            per_change_limit = 3 if explicit and not all_requested else 2
            for query, vector in zip(query_texts, query_vectors):
                ranked_by_change.append([
                    self._rank(query, [doc], vector, per_change_limit)
                    for doc in selected
                ])
            retained_by_doc: dict[str, list[str]] = {doc["id"]: [] for doc in selected}
            remaining_by_doc = {
                doc["id"]: (23000 if explicit and not all_requested else 6500)
                for doc in selected
            }
            chosen_by_pair: dict[tuple[str, str], list[str]] = {}
            skipped_for_characters = 0
            for rank in range(per_change_limit):
                for change_index, change in enumerate(selected_changes):
                    for document_index, doc in enumerate(selected):
                        results = ranked_by_change[change_index][document_index]
                        if rank >= len(results):
                            continue
                        block = results[rank]
                        key = (change["id"], doc["id"])
                        source_id = f"{doc['id']}:{block['id']}"
                        already_retained = source_id in retained_by_doc[doc["id"]]
                        if not already_retained and len(block["text"]) > remaining_by_doc[doc["id"]]:
                            skipped_for_characters += 1
                            continue
                        add(doc, block)
                        if not already_retained:
                            retained_by_doc[doc["id"]].append(source_id)
                            remaining_by_doc[doc["id"]] -= len(block["text"])
                        chosen_by_pair.setdefault(key, []).append(source_id)
            if (trace := CURRENT.get()) is not None:
                limit = 23000 if explicit and not all_requested else 6500
                trace.selection.update(
                    seed_mappings=sum(len(results) for row in ranked_by_change for results in row),
                    expanded_blocks=None, expansion_status="not_applicable",
                    top_k_per_change_child=per_change_limit,
                    character_limit_per_child=limit,
                    used_characters_per_child={key: limit - value for key, value in remaining_by_doc.items()},
                    omissions={"pair_candidate_exceeds_remaining_characters": skipped_for_characters},
                )
            for change in selected_changes:
                for doc in selected:
                    change_evidence.append({
                        "change_id": change["id"], "document_id": doc["id"],
                        "source_ids": chosen_by_pair.get((change["id"], doc["id"]), []),
                    })
            coverage = [{
                "document_id": doc["id"], "total_paragraphs": len(doc["blocks"]),
                "retrieved_paragraphs": len(retained_by_doc[doc["id"]]),
                "source_ids": retained_by_doc[doc["id"]],
                "text_review": "Retrieved per-change excerpts only; not an exhaustive impact clearance.",
            } for doc in selected]

        return {
            "mode": mode,
            "case_id": self.data["case_id"],
            "version_source": self.data["scenario"]["version_source"],
            "relationship_source": self.data["scenario"]["relationship_source"],
            "missing_references": self.data["missing_references"],
            "changes": parent_changes,
            "documents": [{
                "id": doc["id"], "filename": doc["filename"], "sha256": doc["sha256"],
                "warnings": doc["warnings"],
            } for doc in selected] if mode == "impact_analysis" else [],
            "retrieved_documents": [{
                "id": doc["id"], "filename": doc["filename"], "role": doc["role"],
            } for doc in selected],
            "required_document_ids": [doc["id"] for doc in selected] if mode == "impact_analysis" else [],
            "coverage": coverage, "change_evidence": change_evidence,
            "sources": list(sources.values()),
            "retrieval_method": (
                "Document overview: representative opening, purpose/scope and sampled paragraphs."
                if mode == "document_qa" and overview_requested else self.retrieval_method
            ),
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

    def delete(self, session_id: str) -> None:
        with self.lock:
            session = self.load(session_id, require_current=False)
            if session.get("case_id") != self.case_id:
                raise ChatError("Conversation not found.", 404)
            self.path(session_id).unlink()


class ChatService:
    def __init__(
        self, data: dict, directory: Path, client: ModelClient | None,
        config_error: str = "", ranker: HybridEvidenceIndex | None = None, retrieval_error: str = "",
    ):
        self.data = data
        self.index = EvidenceIndex(data, ranker)
        self.store = SessionStore(directory, data["case_id"])
        self.client = client
        self.summary_file_resolver: Callable[[dict], Path | None] | None = None
        self.config_error = config_error
        self.retrieval_error = retrieval_error
        self.retrieval_mode = "hybrid" if ranker else "lexical_only"
        self.strict_comparison_coverage = False
        self.bind_impact_citations = False
        self.qa_policy: QAPolicy | None = None
        self.comparison_policy: ComparisonPolicy | None = None
        self.impact_policy: ImpactPolicy | None = None
        self.missing_impact_targets: list[dict] | None = None
        self.on_batch: Callable[[int, dict], None] | None = None
        self._active: set[str] = set()
        self._lock = threading.Lock()

    def status(self) -> dict:
        return {
            "ready": self.client is not None, "error": self.config_error,
            "model": self.client.config.model if self.client else "Not configured",
            "provider": self.client.config.provider if self.client else "deepseek",
            "retrieval_mode": self.retrieval_mode,
            "retrieval_error": self.retrieval_error,
            "case_id": self.data["case_id"], "document_count": len(self.index.documents),
            "storage": "Local files", "api_connected": False,
            "model_processing": "Selected text excerpts and chat history are sent to the configured model endpoint when you send a message.",
        }

    def delete_session(self, session_id: str) -> None:
        with self._lock:
            if session_id in self._active:
                raise ChatError("Wait until the response finishes before deleting this conversation.", 409)
            self.store.delete(session_id)

    @task_run
    def ask(
        self, session_id: str, question: str, mode: str = "auto", document_id: str = "",
        *, plan: dict | None = None, evidence_turn: dict | None = None,
        tool_result: dict | None = None, execution_evidence: dict | None = None,
            verified_evidence: dict | None = None,
    ) -> dict:
        if not isinstance(question, str) or not question.strip() or len(question) > 6000:
            raise ChatError("Enter a question between 1 and 6,000 characters.", 400)
        if not isinstance(mode, str) or mode not in {"auto", "document_qa", "document_summary", "impact_analysis", "change_summary"}:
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
            history = []
            recent_turns = [saved for saved in session["turns"] if saved["status"] == "complete"][-3:]
            for saved in recent_turns:
                answer = saved["answer"]
                digest = answer["summary"] + "\n" + "\n".join([
                    *[f"{doc['document_id']}: {doc['conclusion']}" for doc in answer.get("documents", [])],
                    *[f"{group['title']} ({', '.join(group['change_ids'])}): {group['after']}"
                      for group in answer.get("change_groups", [])],
                ])
                history.extend([
                    {"role": "user", "content": saved["question"]},
                    {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)[:16000] if evidence_turn else digest[:3500]},
                ])
            previous = session["turns"][-1]["question"] if session["turns"] else ""
            previous_mode = session["turns"][-1].get("mode", "") if session["turns"] else ""
            turn = {
                "id": uuid.uuid4().hex, "question": question.strip(), "created_at": now(),
                            "model": self.client.config.model, "status": "complete", "case_id": self.data["case_id"],
                "mode": "retrieval", "retrieval_method": self.index.retrieval_method,
                "coverage": [], "sources": [],
                "answer": None, "error": None, "validation_errors": [],
            }
            failure: ChatError | None = None
            context: dict | None = None
            try:
                if mode == "auto" and not document_id and plan is None:
                    catalog = {
                        "documents": [{
                            "id": doc["id"], "filename": doc["filename"], "role": doc["role"],
                        } for doc in self.index.documents.values()],
                        "change_ids": [change["id"] for change in self.data["changes"]],
                        "changes": [{
                            "id": change["id"], "title": change["title"], "category": change["category"],
                        } for change in self.data["changes"]],
                        "comparison": {
                            side: self.data["parents"][side]["id"] for side in ("old", "new")
                        },
                    }
                    recent = [{
                        "question": saved["question"], "mode": saved.get("mode", ""),
                        "plan": saved.get("plan"),
                        "document_ids": [doc["id"] for doc in saved.get("retrieved_documents", [])],
                        "answer_summary": saved["answer"]["summary"][:3500],
                        "change_groups": [{
                            "title": group["title"], "change_ids": group["change_ids"], "kind": group["kind"],
                        } for group in saved["answer"].get("change_groups", [])],
                    } for saved in recent_turns]
                    plan = self.client.plan(question.strip(), catalog, recent)
                if plan is not None:
                    validate_plan(plan, self.data)
                    turn["plan"] = plan
                summary_result = None
                if (plan and plan["mode"] == "document_summary") or mode == "document_summary":
                    from summaries import run_summary
                    ids = plan["document_ids"] if plan else ([document_id] if document_id else [])
                    selected = [self.index.documents[key] for key in ids] if ids else list(self.index.documents.values())
                    previous_summary = next((t.get("summary_report") for t in reversed(session["turns"])
                                             if t.get("summary_report")), None)
                    summary_result = run_summary(
                        selected, self.client, question.strip(), language=response_language(question),
                        previous=previous_summary, failures=self.data.get("summary_failures", []),
                        file_resolver=self.summary_file_resolver,
                    )
                    context = summary_result["context"]
                    turn["summary_report"] = summary_result["report"]
                    if (trace := CURRENT.get()) is not None:
                        trace.bundle(context, selected)
                        trace.selection.update(summary_calls=summary_result["report"]["calls"],
                                               summary_input_bytes=summary_result["report"]["input_bytes"])
                elif evidence_turn is not None:
                    if not plan or plan["mode"] != "document_qa" or evidence_turn.get("status") != "complete":
                        raise ChatError("Only a successful cited answer can supply follow-up evidence.")
                    context = {
                        "mode": "document_qa", "case_id": self.data["case_id"],
                        "changes": [], "documents": [], "required_document_ids": [],
                        "sources": evidence_turn["sources"], "coverage": evidence_turn.get("coverage", []),
                        "retrieved_documents": evidence_turn.get("retrieved_documents", []),
                        "missing_references": self.data["missing_references"],
                        "retrieval_method": "Retained evidence from the previous verified answer; no live refresh.",
                    }
                    if (trace := CURRENT.get()) is not None:
                        trace.policy["configured_retrieval_mode"] = "hybrid" if self.index.ranker else "lexical_only"
                        trace.policy["embedding"] = {"status": "not_applicable", "reason": "Retained sources reused without retrieval."}
                        trace.bundle(context, list(self.index.documents.values()))
                        trace.policy["selection_method"] = "retained_sources"
                        trace.skip("retrieval", "retained_sources")
                        trace.skip("context_expansion", "retained_sources")
                else:
                    context = self.index.context(question.strip(), previous, previous_mode, mode, document_id, plan,
                                                 qa_policy=self.qa_policy, impact_policy=self.impact_policy,
                                                 missing_impact_targets=self.missing_impact_targets,
                                                 previous_impact=next((t.get("impact_work") for t in reversed(session["turns"])
                                                                       if t.get("impact_work")), None),
                                                 model_identity=self.client.config.base_url + "|" + self.client.config.model)
                if verified_evidence is not None:
                    context["verified_evidence"] = verified_evidence
                if tool_result is not None:
                    if context["mode"] != "conversation" or len(json.dumps(tool_result, ensure_ascii=False)) > 24000:
                        raise ChatError("The read-only tool result is invalid or exceeds its response limit.")
                    context["tool_result"] = tool_result
                if execution_evidence is not None:
                    if context["mode"] not in {"document_qa", "document_summary", "change_summary", "impact_analysis"} or len(json.dumps(execution_evidence)) > 24000:
                        raise ChatError("The execution evidence is invalid or exceeds its response limit.")
                    context["execution_evidence"] = execution_evidence
                    turn["execution_evidence"] = execution_evidence
                context["answer_language"] = response_language(question.strip())
                context["strict_comparison_coverage"] = self.strict_comparison_coverage
                context["bind_impact_citations"] = self.bind_impact_citations
                if context.get("impact_policy"):
                    latest_comparison = next((
                        work for old_turn in reversed(session["turns"])
                        if (work := old_turn.get("comparison_work"))
                        and set(work.get("computed_change_ids", [])) == {
                            change["id"] for change in self.data["changes"]
                        }
                    ), None)
                    if latest_comparison and not latest_comparison.get("complete"):
                        context["parent_comparison_pending"] = len(latest_comparison.get("pending_ids", []))
                    request_key = context["impact_work"]["request_key"]
                    prior_batches = next((
                        progress["results"] for old_turn in reversed(session["turns"])
                        if (progress := old_turn.get("impact_batch_progress"))
                        and progress.get("request_key") == request_key
                        and isinstance(progress.get("results"), dict)
                    ), {})
                    context["previous_impact_batches"] = prior_batches
                turn["mode"] = context["mode"]
                turn["requested_mode"] = mode
                turn["selected_document_id"] = document_id
                turn["retrieved_documents"] = context.get("retrieved_documents", [])
                turn["change_evidence"] = context.get("change_evidence", [])
                if context.get("qa_policy"):
                    turn["qa_policy"] = context["qa_policy"]
                if context.get("impact_policy"):
                    turn["impact_work"] = context["impact_work"]
                turn["retrieval_method"] = context["retrieval_method"]
                turn["coverage"] = context["coverage"]
                turn["sources"] = context["sources"]
                turn["comparison"] = context.get("comparison")
                turn["comparison_notes"] = context.get("comparison_notes", [])
                turn["revision_changes"] = [
                    change for change in self.data["changes"]
                    if context["mode"] == "change_summary"
                    and change["id"] in {item["id"] for item in context["changes"]}
                ]
                validation_context = context
                comparison_report = None
                if plan and plan["mode"] == "clarification":
                    answer = {
                        "title": "需要确认" if response_language(question) == "Chinese" else "A quick clarification",
                        "summary": plan["clarification"],
                        "citations": [], "parent_changes": [], "documents": [],
                        "recommended_actions": [], "limitations": [], "follow_up_questions": [],
                    }
                elif summary_result is not None:
                    answer = summary_result["answer"]
                elif context["mode"] == "change_summary" and self.comparison_policy is not None:
                    from comparison_work import comparison_request_key, interpret, shadow
                    turn["comparison_shadow"] = shadow(self.data["parents"]["old"], self.data["parents"]["new"])
                    request_key = comparison_request_key(context, self.client, question.strip(), self.comparison_policy)
                    previous_work = next((t["comparison_work"] for t in reversed(session["turns"])
                                          if t.get("comparison_work", {}).get("request_key") == request_key), None)
                    answer, comparison_report, validation_context = interpret(
                        context, self.client, history, question.strip(),
                        policy=self.comparison_policy, previous=previous_work,
                    )
                    turn["comparison_work"] = comparison_report
                elif context.get("qa_blocked"):
                    from qa_structure import insufficient_answer
                    answer = insufficient_answer(context)
                elif context.get("impact_blocked"):
                    from impact_work import insufficient_answer
                    answer = insufficient_answer(context)
                else:
                                    self.client.on_batch = self.on_batch
                                    answer = self.client.complete(context, history, question.strip())
                try:
                    if context.get("impact_policy") and context.get("parent_comparison_pending"):
                        answer["limitations"] = [*answer.get("limitations", []),
                            f"Parent comparison has {context['parent_comparison_pending']} uninterpreted "
                            "differences. This downstream assessment covers only the selected raw parent "
                            "changes and cannot establish complete revision impact."]
                    if context.get("impact_batch_runs"):
                        from impact_work import reconcile_batch_coverage
                        answer = reconcile_batch_coverage(answer, context)
                    elif context.get("impact_policy") and not context.get("impact_blocked"):
                        from impact_work import bind_checks
                        answer = bind_checks(answer, context)
                    if context["mode"] == "change_summary" and comparison_report is None:
                        answer = bind_comparison_sources(answer, context)
                    validate_answer(answer, validation_context)
                except ChatError as error:
                    if summary_result is not None or comparison_report is not None \
                            or context.get("impact_batch_runs"):
                        raise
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
                        + ("Group every supplied substantive change once. Sources and secondary groups "
                           "are bound by the server; do not output citations or kind fields."
                           if context["mode"] == "change_summary" else
                        "Each relevant area must cite its own downstream document. Each potential impact "
                        "must cite both parent and that child. Do not invent references or attach an "
                        "unrelated citation; remove unsupported claims instead. For greetings use the "
                        "evidence-free response structure."),
                    )
                    try:
                        if context["mode"] == "change_summary":
                            answer = bind_comparison_sources(answer, context)
                        if context.get("impact_policy") and not context.get("impact_blocked") \
                                and not context.get("impact_batch_runs"):
                            from impact_work import bind_checks
                            answer = bind_checks(answer, context)
                        validate_answer(answer, context)
                    except ChatError as final_error:
                        turn["validation_errors"].append(str(final_error))
                        raise
                if context.get("impact_policy"):
                    from impact_work import finish
                    turn["impact_work"] = finish(context)
                turn["answer"] = answer
            except ChatError as error:
                failure = error
                turn["status"] = "error"
                turn["error"] = str(error)
            if context and context.get("impact_batch_runs"):
                turn["impact_batch_runs"] = context["impact_batch_runs"]
                if context.get("impact_batch_results"):
                    turn["impact_batch_progress"] = {
                        "request_key": context["impact_work"]["request_key"],
                        "results": {**context.get("previous_impact_batches", {}),
                                    **context["impact_batch_results"]},
                    }
            turn["duration_ms"] = round((time.monotonic() - started) * 1000)
            attach(turn)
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
