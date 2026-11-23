from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Callable
import re

from diagnostics import CURRENT, stage
from llm import ChatError, object_schema
from qa_structure import closure, original_source
from retrieval import change_query
from change_inventory import build_inventory, change_priority, change_units_for, unit_query
from storage import source_identity
from structure import build_structure, digest


@dataclass(frozen=True)
class ImpactPolicy:
    version: str = "impact-body-first-v4"
    candidates_per_pair: int = 3
    max_ready_pairs: int = 60
    max_sources_per_pair: int = 32
    max_sources: int = 600
    max_characters_per_pair: int = 22000
    max_characters: int = 30000
    max_run_characters: int = 150000
    fallback_radius: int = 3
    max_pairs_per_batch: int = 6
    # Depth gate (scale-triggered): when the requested pair count (changes x
    # downstream documents) is small, every ready pair gets a deep model-graded
    # impact level (accuracy first). When that count reaches depth_gate_min_pairs,
    # the gate activates: changes whose change_priority is >= min_depth_priority
    # are recorded for manual review (shallow) rather than deep-graded, so a long
    # downstream list does not require a model call per pair. Shallow pairs are
    # fully bookkept and surfaced in a manual-review annex; they are never
    # claimed as no-impact. change_priority: 0=disposition, 1=requirement/
    # terminology/defect_threshold, 2=section_criteria, 3=general analyzed,
    # 4=reference, 5=administrative/editorial/noise.
    min_depth_priority: int = 2
    depth_gate_min_pairs: int = 16

    def __post_init__(self):
        values = asdict(self)
        invalid_integer = any(
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < (0 if key in {"fallback_radius", "min_depth_priority"} else 1)
            for key, value in values.items()
            if key != "version"
        )
        if (
            not isinstance(self.version, str)
            or not self.version
            or invalid_integer
            or self.max_sources_per_pair > 40
            or self.max_characters > self.max_run_characters
            or self.max_characters_per_pair > self.max_run_characters
            or not 0 <= self.min_depth_priority <= 5
        ):
            raise ChatError("Invalid joint impact policy.", 400)


def reference_only(text: str) -> bool:
    return bool(re.fullmatch(r"\s*(?:see|refer to|reference:|参考|见)\s+[\w.-]+[ .]*", text, re.I))


def _technical_query(
    data: dict,
    change: dict,
    question: str,
    *,
    inventory: dict | None = None,
) -> str | None:
    units = change_units_for(
        change,
        inventory if inventory is not None else data.get("change_inventory", {}),
    )
    technical = [unit_query(unit) for unit in units]
    unique = list(dict.fromkeys(query for query in technical if query))
    if not unique:
        return None
    return question + "\n" + "\n".join(unique)


def _rule_priority(block: dict, roles: dict[str, str]) -> int:
    text = block["text"]
    role = roles.get(block["id"], "unknown")
    if role not in {"body", "unknown"} or re.search(
        r"\brevision\s+(?:history|record)|\bdescription\s+of\s+change|\bcurrent\s+revision\b",
        text,
        re.I,
    ):
        return 3
    if re.match(r"heading\s*\d", block.get("style", ""), re.I) or re.fullmatch(
        r"\s*(?:title|purpose|scope|references?|responsibilities)\s*[:.]?\s*",
        text,
        re.I,
    ):
        return 2
    return 0 if re.search(
        r"\b(?:shall|must|required|effectivity|duration|rework|reject|return|"
        r"sampling|tolerance|threshold)\b|[<>≥≤]=?\s*\d",
        text,
        re.I,
    ) else 1


def _category_kind(category: str) -> str:
    return {
        "requirement": "substantive",
        "reference": "substantive",
        "terminology": "substantive",
        "content": "substantive",
        "approval": "substantive",
        "administrative": "administrative",
        "editorial": "editorial",
        "unclassified": "uncertain",
    }.get(category, "uncertain")


def context(
    index,
    changes: list[dict],
    children: list[dict],
    question: str,
    policy: ImpactPolicy = ImpactPolicy(),
    *,
    missing_targets: list[dict] | None = None,
    previous: dict | None = None,
    model_identity: str = "",
) -> dict:
    parents = index.data["parents"]
    changes = [
        change for change in changes
        if change.get("category") not in {"administrative", "editorial"}
    ]
    documents = [parents["old"], parents["new"], *children]
    identities = {document["id"]: asdict(source_identity(document)) for document in documents}
    if len({identity["origin"] for identity in identities.values()}) != 1:
        raise ChatError("Joint impact evidence cannot mix source environments.", 409)

    views = {
        document["id"]: build_structure(document)
        for document in documents
        if document["blocks"]
    }
    inventory = build_inventory(changes)
    changes = sorted(changes, key=lambda change: change_priority(change, inventory))
    # Priority ordering: changes are processed in ascending priority. Priority-5
    # (page furniture / revision stamps) changes stay in the ledger and get pair
    # bookkeeping, but their pairs are flagged so they are not sent to the model.
    missing_targets = (
        missing_targets
        if missing_targets is not None
        else index.data.get("missing_children", [])
    )
    change_priority_map = {
        change["id"]: change_priority(change, inventory) for change in changes
    }
    request_key = digest([
        asdict(policy),
        {
            key: views[key]["identity"] if key in views else identity
            for key, identity in identities.items()
        },
        changes,
        question,
        model_identity,
        missing_targets,
    ])
    prior = {
        pair["id"]: pair
        for pair in previous.get("pairs", [])
        if pair.get("status") in {"checked", "insufficient_evidence"}
        and pair.get("model_status") in {
            "response_validated",
            "previous_response_validated",
        }
    } if previous and previous.get("request_key") == request_key else {}

    selected_sources: dict[str, dict] = {}
    descriptors: dict[str, dict] = {}
    pairs: list[dict] = []
    ready_count = 0
    used_characters = 0
    unavailable = [{
        "id": "UNAVAILABLE:" + item["number"] + ":" + item["version"],
        "filename": item["number"] + " " + item["version"] + " (content unavailable)",
        "sha256": "unknown",
        "warnings": ["No original content identity or parsed evidence is available."],
        "target": item,
    } for item in missing_targets]

    # Scale-triggered depth gate: with a small downstream set we deep-grade every
    # ready pair (accuracy first). Only once the requested pair count reaches
    # depth_gate_min_pairs do we score low-priority changes shallow (fast).
    requested_pair_count = len(changes) * (len(children) + len(unavailable))
    depth_gate_active = requested_pair_count >= policy.depth_gate_min_pairs

    for change in changes:
        technical = _technical_query(index.data, change, question, inventory=inventory)
        parent_blocks: dict[str, list[dict]] = {}
        parent_groups: dict[str, list[dict]] = {}
        core: dict[str, list[str]] = {}
        invalid_parent = False

        for side in ("old", "new"):
            document = parents[side]
            canonical = {block["id"]: block for block in document["blocks"]}
            core[side] = [
                document["id"] + ":" + block["id"]
                for block in change[side + "_blocks"]
            ]
            required_side = change["operation"] != ("insert" if side == "old" else "delete")
            invalid_parent |= required_side and not bool(core[side])
            wanted: set[str] = set()
            parent_groups[side] = []

            for block in change[side + "_blocks"]:
                if canonical.get(block["id"]) != block:
                    raise ChatError(
                        "A parent change does not map to the exact retained source block.",
                        409,
                    )
                with stage("context_expansion"):
                    group = closure(
                        document,
                        block["id"],
                        views[document["id"]],
                        policy.fallback_radius,
                        compact=technical is not None,
                    )
                parent_groups[side].append(group)
                wanted.update(group["block_ids"])
            parent_blocks[side] = [
                block for block in document["blocks"] if block["id"] in wanted
            ]

        parent_sources = [
            original_source(parents[side], block)
            for side in ("old", "new")
            for block in parent_blocks[side]
        ]
        descriptors[change["id"]] = {
            "id": change["id"],
            "title": change["title"],
            "category": change["category"],
            "kind": _category_kind(change["category"]),
            "action": change["action"],
            "operation": change["operation"],
            "old_text": change["old_text"],
            "new_text": change["new_text"],
            "old_sources": [
                original_source(parents["old"], block)["id"]
                for block in parent_blocks["old"]
            ],
            "new_sources": [
                original_source(parents["new"], block)["id"]
                for block in parent_blocks["new"]
            ],
            "core_old_sources": core["old"],
            "core_new_sources": core["new"],
            "context_sources": [],
            "retrieval_target": "technical_units" if technical is not None else "whole_hunk",
        }

        for child in children:
            row = {
                "id": "PAIR:" + digest([
                    asdict(policy),
                    [
                        views[document["id"]]["identity"]
                        if document["id"] in views
                        else identities[document["id"]]
                        for document in (parents["old"], parents["new"], child)
                    ],
                    change["id"],
                    child["id"],
                ])[:24],
                "change_id": change["id"],
                "document_id": child["id"],
                "status": "pending",
                "model_status": "not_executed",
                "source_ids": [],
                "parent_source_ids": [],
                "required_parent_sources": core,
                "business_quality": "unlabeled",
            }
            pairs.append(row)

            if change_priority_map.get(change["id"]) == 5:
                # Page furniture / revision-stamp blocks remain in the ledger and
                # get pair bookkeeping, but are flagged for manual review and are
                # never sent to the model for normal impact processing.
                row.update(
                    status="deferred",
                    reason="priority_5_noise_manual_review",
                    model_status="not_executed",
                )
                continue

            saved = prior.get(row["id"])
            if saved:
                check = saved.get("model_check", {})
                cited = set(check.get("citations", []))
                child_ids = {child["id"] + ":" + block["id"] for block in child["blocks"]}
                parent_ids = {source["id"] for source in parent_sources}
                if (
                    check.get("status") != saved["status"]
                    or not check.get("reason")
                    or not cited.issubset(child_ids | parent_ids)
                    or not cited.intersection(child_ids)
                    or not cited.intersection(parent_ids)
                    or any(ids and not cited.intersection(ids) for ids in core.values())
                ):
                    raise ChatError(
                        "Retained impact work failed exact source/check validation.",
                        409,
                    )
                retained_ids = set(saved.get("source_ids", []) + saved.get("parent_source_ids", []))
                retained_sources = {
                    source["id"]: source for source in (
                        *parent_sources,
                        *(original_source(child, block) for block in child["blocks"])
                    ) if source["id"] in retained_ids
                }
                if not retained_ids.issubset(retained_sources):
                    raise ChatError("Retained pair sources are missing from the exact document versions.", 409)
                selected_sources.update(retained_sources)
                row.update(
                    status=saved["status"],
                    model_status="previous_response_validated",
                    model_check=deepcopy(check),
                    reused=True,
                    source_ids=list(saved.get("source_ids", [])),
                    parent_source_ids=list(saved.get("parent_source_ids", [])),
                    reason="validated_previous_run_not_new_model_work",
                )
                continue

            if invalid_parent:
                row.update(status="missing_parent_content", reason="required_diff_side_missing")
                continue
            if not child["blocks"]:
                row.update(status="missing_content", reason="child_retained_text_missing")
                continue
            if ready_count >= policy.max_ready_pairs:
                row.update(status="deferred", reason="pair_count_budget")
                continue

            parent_characters = sum(len(source["text"]) for source in parent_sources)
            if (
                len(parent_sources) >= policy.max_sources_per_pair
                or parent_characters >= policy.max_characters_per_pair
            ):
                row.update(
                    status="deferred",
                    reason="joint_context_budget",
                    budget={
                        "parent_sources": len(parent_sources),
                        "parent_characters": parent_characters,
                        "reason": "mandatory_parent_context_leaves_no_room_for_child",
                    },
                )
                continue

            rank_query = technical if technical is not None else question + "\n" + change_query(index.data, change)
            ranked = index.task_rank(
                rank_query,
                [child],
                max(24, policy.candidates_per_pair * 8),
            ) if rank_query else []
            roles = {
                block["ref"]["block_id"]: block["role"]["value"]
                for block in views[child["id"]]["blocks"]
            }
            ranked = sorted(ranked, key=lambda block: _rule_priority(block, roles))[
                :policy.candidates_per_pair
            ]
            if not ranked:
                row.update(
                    status="no_candidates",
                    reason="candidate_absence_is_not_no_impact",
                    retrieval_target="technical_units" if technical is not None else "whole_hunk",
                )
                continue

            with stage("context_expansion"):
                groups = [
                    closure(
                        child,
                        block["id"],
                        views[child["id"]],
                        policy.fallback_radius,
                        compact=technical is not None,
                    )
                    for block in ranked
                ]

            wanted: set[str] = set()
            admitted_groups: list[dict] = []
            omitted_groups: list[dict] = []
            for candidate, group in zip(ranked, groups):
                proposed = wanted | set(group["block_ids"])
                package = {source["id"]: source for source in [
                    *parent_sources,
                    *[
                        original_source(child, block)
                        for block in child["blocks"]
                        if block["id"] in proposed
                    ],
                ]}
                package_characters = sum(len(source["text"]) for source in package.values())
                if (
                    len(package) > policy.max_sources_per_pair
                    or package_characters > policy.max_characters_per_pair
                ):
                    omitted_groups.append({
                        "seed_id": candidate["id"],
                        "reason": "complete_candidate_group_budget",
                        "required_sources": len(package),
                        "required_characters": package_characters,
                    })
                else:
                    wanted = proposed
                    admitted_groups.append(group)

            row["omitted_candidate_groups"] = omitted_groups
            if not admitted_groups:
                row.update(
                    status="deferred",
                    reason="joint_context_budget",
                    budget={
                        "parent_sources": len(parent_sources),
                        "candidate_groups": omitted_groups,
                    },
                )
                continue

            own = [
                original_source(child, block)
                for block in child["blocks"]
                if block["id"] in wanted
            ]
            if not omitted_groups and own and all(reference_only(source["text"]) for source in own):
                row.update(
                    status="reference_only",
                    reason="a_document_reference_is_not_a_child_requirement",
                )
                continue

            combined = {source["id"]: source for source in [*parent_sources, *own]}
            size = sum(len(source["text"]) for source in combined.values())
            row["budget"] = {
                "pair_sources": len(combined),
                "pair_characters": size,
                "parent_sources": len(parent_sources),
                "child_sources": len(own),
                "source_limit_exceeded": len(combined) > policy.max_sources_per_pair,
                "character_limit_exceeded": size > policy.max_characters_per_pair,
            }
            additional = [
                source for source_id, source in combined.items()
                if source_id not in selected_sources
            ]
            if (
                size > policy.max_characters_per_pair
                or len(combined) > policy.max_sources_per_pair
            ):
                row.update(status="deferred", reason="joint_context_budget")
                continue
            if (
                used_characters + sum(len(source["text"]) for source in additional)
                > policy.max_run_characters
                or len(selected_sources) + len(additional) > policy.max_sources
            ):
                row.update(status="deferred", reason="run_evidence_budget")
                continue

            all_groups = [
                *admitted_groups,
                *parent_groups["old"],
                *parent_groups["new"],
            ]
            # Depth gate: with a large downstream set, changes at/above
            # min_depth_priority are recorded for manual review (shallow) rather
            # than deep model-graded impact. The pair stays fully bookkept; it
            # is never claimed as no-impact.
            depth_priority = change_priority_map.get(change["id"], 3)
            deep = not depth_gate_active or depth_priority < policy.min_depth_priority
            row.update(
                status="ready" if deep else "skipped_for_depth",
                reason=(
                    "joint_evidence_selected_not_model_checked"
                    if deep else "shallow_depth_needs_manual_review"
                ),
                depth_priority=depth_priority,
                retrieval_target="technical_units" if technical is not None else "whole_hunk",
                source_ids=[source["id"] for source in own],
                parent_source_ids=[source["id"] for source in parent_sources],
                context_completeness=(
                    "provisional"
                    if omitted_groups or any(
                        group["structure_completeness"] != "mapped_section"
                        or group["unknown_headers"]
                        for group in all_groups
                    )
                    else "mapped_section"
                ),
                parent_context_completeness={
                    side: (
                        "not_applicable"
                        if not core[side]
                        else "provisional"
                        if any(
                            group["structure_completeness"] != "mapped_section"
                            or group["unknown_headers"]
                            for group in parent_groups[side]
                        )
                        else "mapped_section"
                    )
                    for side in ("old", "new")
                },
            )
            selected_sources.update(combined)
            used_characters += sum(len(source["text"]) for source in additional)
            if deep:
                ready_count += 1

        for target in unavailable:
            pairs.append({
                "id": "PAIR:" + digest([
                    asdict(policy),
                    identities[parents["old"]["id"]],
                    identities[parents["new"]["id"]],
                    change["id"],
                    target["target"],
                ])[:24],
                "change_id": change["id"],
                "document_id": target["id"],
                "status": "missing_content",
                "reason": "child_acquisition_failed",
                "model_status": "not_executed",
                "source_ids": [],
                "parent_source_ids": [],
                "required_parent_sources": core,
                "business_quality": "unlabeled",
            })

    work = {
        "policy": asdict(policy),
        "request_key": request_key,
        "source_identities": identities,
        "unavailable_targets": [document["target"] for document in unavailable],
        "requested_pairs": len(changes) * (len(children) + len(unavailable)),
        "pairs": pairs,
        "ready_pairs": ready_count,
        "model_checked_pairs": 0,
        "reused_pairs": sum(bool(pair.get("reused")) for pair in pairs),
        "used_characters": used_characters,
        "business_quality": "unlabeled",
        "scope": "Readiness, model processing and business correctness are different measurements.",
    }
    requested_ids = {change["id"] for change in changes}
    work["parent_changes"] = [{
        "id": change["id"],
        "title": change["title"],
        "category": change["category"],
        "in_scope": change["id"] in requested_ids,
        "pair_states": dict(Counter(
            pair["status"] for pair in pairs if pair["change_id"] == change["id"]
        )),
    } for change in index.data["changes"]]
    work["omissions"] = dict(Counter(
        pair.get("reason", "unspecified")
        for pair in pairs
        if pair["status"] != "ready"
    ))

    coverage = [{
        "document_id": child["id"],
        "total_paragraphs": len(child["blocks"]),
        "retrieved_paragraphs": sum(
            source["document_id"] == child["id"]
            for source in selected_sources.values()
        ),
        "source_ids": [
            source["id"] for source in selected_sources.values()
            if source["document_id"] == child["id"]
        ],
        "pair_states": dict(Counter(
            pair["status"] for pair in pairs if pair["document_id"] == child["id"]
        )),
        "text_review": "Only explicitly checked pairs can support conclusions; not an exhaustive impact clearance.",
    } for child in children]
    coverage.extend({
        "document_id": document["id"],
        "total_paragraphs": None,
        "retrieved_paragraphs": 0,
        "source_ids": [],
        "pair_states": {"missing_content": len(changes)},
        "text_review": "Child acquisition failed; no content identity or no-impact conclusion was inferred.",
    } for document in unavailable)

    deferred_noise_desc = [{
        "change_id": change["id"],
        "title": change["title"],
        "category": change["category"],
        "kind": _category_kind(change["category"]),
        "priority": change_priority_map.get(change["id"]),
        "reason": "priority_5_noise_manual_review",
        "note": "Retained in the change ledger but not sent to the model; "
                "page furniture/revision stamps may be bundled with content. "
                "Review manually before treating as resolved.",
        "old_text": change["old_text"],
        "new_text": change["new_text"],
        "blocks_affected": len(change.get("new_blocks", [])) + len(change.get("old_blocks", [])),
    } for change in index.data["changes"]
      if change_priority_map.get(change["id"]) == 5]

    # Shallow-depth manual-review annex: changes that had ready candidates but
    # sit at/above min_depth_priority were recorded (with sources) but NOT given
    # a deep model impact level. Kept in the ledger/annex so they are never
    # silently dropped nor claimed as no impact.
    shallow_change_ids = {
        pair["change_id"] for pair in pairs
        if pair["status"] == "skipped_for_depth"
    }
    shallow_review = [{
        "change_id": change["id"],
        "title": change["title"],
        "category": change["category"],
        "kind": _category_kind(change["category"]),
        "priority": change_priority_map.get(change["id"]),
        "reason": "shallow_depth_needs_manual_review",
        "note": ("Identified for downstream documents but not deep-graded because its "
                 "change priority is below the deep-grading threshold; assign impact "
                 "manually or raise min_depth_priority to include it."),
        "old_text": change["old_text"],
        "new_text": change["new_text"],
        "blocks_affected": len(change.get("new_blocks", [])) + len(change.get("old_blocks", [])),
    } for change in index.data["changes"]
      if change["id"] in shallow_change_ids]

    if (trace := CURRENT.get()) is not None:
        trace.policy["impact_joint"] = asdict(policy)
        trace.selection.update(
            requested_pairs=len(pairs),
            joint_ready_pairs=ready_count,
            omissions=work["omissions"],
            deferred_noise=len(deferred_noise_desc),
            shallow_depth_pairs=len(shallow_change_ids),
        )

    work["shallow_review"] = shallow_review
    work["shallow_documents"] = dict(Counter(
        pair["document_id"] for pair in pairs
        if pair["status"] == "skipped_for_depth"
    ))

    return {
    "mode": "impact_analysis",
    "deferred_noise": deferred_noise_desc,
    "shallow_review": shallow_review,
    "case_id": index.data["case_id"],
    "version_source": index.data["scenario"]["version_source"],
    "relationship_source": index.data["scenario"]["relationship_source"],
    "missing_references": index.data["missing_references"],
    "change_inventory": inventory,
    "changes": list(descriptors.values()),
    "sources": list(selected_sources.values()),
    "documents": [{
        "id": document["id"],
        "filename": document["filename"],
        "sha256": document["sha256"],
        "warnings": document["warnings"],
    } for document in [*children, *unavailable]],
    "required_document_ids": [document["id"] for document in [*children, *unavailable]],
    "retrieved_documents": [{
        "id": document["id"],
        "filename": document["filename"],
        "role": document["role"],
    } for document in children],
    "coverage": coverage,
    "change_evidence": [{
        "change_id": pair["change_id"],
        "document_id": pair["document_id"],
        "source_ids": pair["source_ids"] if pair["status"] in {"ready", "checked", "insufficient_evidence"} else [],
    } for pair in pairs],
    "retrieval_method": index.retrieval_method + " Parent-change x Child joint structural closure.",
    "impact_policy": asdict(policy),
    "impact_work": work,
    "impact_blocked": not ready_count,
    }


def _check_schema(child_source: dict, pair_source: dict) -> dict:
    return object_schema({
        "status": {"type": "string", "enum": ["checked", "insufficient_evidence"]},
        "reason": {"type": "string", "minLength": 1, "maxLength": 600},
        "impact_level": {
            "type": "string",
            "enum": ["critical", "high", "medium", "conditional", "low", "none"],
        },
        "parent_change": object_schema({
            "old_requirement": {"type": "string", "minLength": 1, "maxLength": 400},
            "new_requirement": {"type": "string", "minLength": 1, "maxLength": 400},
        }),
        "child_rule": object_schema({
            "quoted_rule": {"type": "string", "minLength": 1, "maxLength": 600},
            "source_ids": {"type": "array", "maxItems": 40, "items": child_source},
        }),
        "comparability": object_schema({
            "scope_match": {"type": "boolean"},
            "note": {"type": "string", "maxLength": 400},
        }),
        "relationship": {
            "type": "string",
            "enum": [
                "conflict",
                "potential_dependency",
                "no_conflict_found",
                "insufficient_evidence",
            ],
        },
        "recommendation": {"type": "string", "minLength": 1, "maxLength": 600},
        "citations": {
            "type": "array",
            "minItems": 2,
            "maxItems": 40,
            "items": pair_source,
        },
    })


def schema(base: dict, context: dict, *, compact: bool = False) -> dict:
    result = deepcopy(base)
    if compact:
        result.setdefault("$defs", {})
        result["$defs"].setdefault("source_id", {
            "type": "string",
            "enum": [source["id"] for source in context.get("sources", [])],
        })
        source_ref = {"$ref": "#/$defs/source_id"}
        result["$defs"]["pair_check"] = _check_schema(source_ref, source_ref)
    result["properties"]["pair_checks"] = object_schema({
        pair["id"]: (
            {"$ref": "#/$defs/pair_check"}
            if compact
            else _check_schema(
                {"type": "string", "enum": pair["source_ids"]},
                {
                    "type": "string",
                    "enum": pair["parent_source_ids"] + pair["source_ids"],
                },
            )
        )
        for pair in context["impact_work"]["pairs"]
        if pair["status"] == "ready"
    })
    if "pair_checks" not in result["required"]:
        result["required"].append("pair_checks")

    for document in result["properties"].get("documents", {}).get("items", {}).get("anyOf", []):
        document_id = document["properties"]["document_id"]["enum"][0]
        if any(
            pair["document_id"] == document_id
            and (
                pair["status"] != "ready"
                or pair.get("context_completeness") != "mapped_section"
            )
            for pair in context["impact_work"]["pairs"]
        ):
            document["properties"]["assessment"]["enum"] = [
                value
                for value in document["properties"]["assessment"]["enum"]
                if value != "no_direct_conflict_found"
            ]
    return result


def _expand_refs(value, defs: dict, _seen: int = 0):
    if _seen > 10:
        return value
    if isinstance(value, dict):
        if "$ref" in value and len(value) == 1:
            target = value["$ref"].removeprefix("#/$defs/")
            if target in defs:
                return _expand_refs(deepcopy(defs[target]), defs, _seen + 1)
        return {key: _expand_refs(item, defs, _seen + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_refs(item, defs, _seen + 1) for item in value]
    return value


def _neutralize_unsupported_severity(value):
    if isinstance(value, str):
        value = re.sub(
            r"\b(?:critical|high)[ -]?(?:severity|risk|priority|impact)\b",
            "potential impact requiring review",
            value,
            flags=re.I,
        )
        value = re.sub(
            r"\b(?:severity|risk|priority|impact)\s*[:=-]?\s*(?:critical|high)\b",
            "impact: requires review",
            value,
            flags=re.I,
        )
        return value
    if isinstance(value, list):
        return [_neutralize_unsupported_severity(item) for item in value]
    if isinstance(value, dict):
        return {
            key: item if key in {"citations", "impact_level"}
            else _neutralize_unsupported_severity(item)
            for key, item in value.items()
        }
    return value


def _validate_pair_check(pair: dict, check: dict) -> str | None:
    if not isinstance(check, dict):
        return "pair_check_not_an_object"
    citations = check.get("citations")
    if not isinstance(citations, list):
        return "citations_not_a_list"
    cited = set(citations)
    child_sources = set(pair.get("source_ids") or [])
    parent_sources = set(pair.get("parent_source_ids") or [])
    if not cited.intersection(child_sources):
        return "missing_child_citation"
    if not cited.intersection(parent_sources):
        return "missing_parent_citation"
    if not cited.issubset(child_sources | parent_sources):
        return "cross_pair_citation"

    child_rule = check.get("child_rule")
    if not isinstance(child_rule, dict):
        return "child_rule_not_an_object"
    child_rule_ids = child_rule.get("source_ids")
    if not isinstance(child_rule_ids, list):
        return "child_rule_source_ids_not_a_list"
    child_rule_sources = set(child_rule_ids)
    if not child_rule_sources.issubset(child_sources):
        return "invalid_child_rule_source"

    for side, source_ids in (pair.get("required_parent_sources") or {}).items():
        if source_ids and not cited.intersection(source_ids):
            return f"missing_required_parent_side:{side}"

    status = check.get("status")
    impact_level = check.get("impact_level")
    if impact_level not in {"critical", "high", "medium", "conditional", "low", "none"}:
        return "invalid_impact_level"
    if status == "insufficient_evidence" and impact_level != "none":
        return "insufficient_evidence_has_no_level"
    if status == "checked" and impact_level == "none":
        return "checked_requires_a_level"
    if not child_rule_sources and status != "insufficient_evidence":
        return "missing_child_rule_requires_insufficient_evidence"
    relationship = check.get("relationship")
    if relationship is not None:
        if relationship not in {
            "conflict", "potential_dependency", "no_conflict_found", "insufficient_evidence",
        }:
            return "invalid_relationship"
        if (status == "insufficient_evidence") != (relationship == "insufficient_evidence"):
            return "status_relationship_mismatch"
        if relationship == "conflict":
            comparability = check.get("comparability")
            if not isinstance(comparability, dict):
                return "comparability_not_an_object"
            if not comparability.get("scope_match"):
                return "unreconciled_scope_mismatch"
    return None


def bind_checks(answer: dict, context: dict) -> dict:
    from chat import validate_shape

    if not isinstance(answer, dict):
        raise ChatError("Impact model response must be an object.", 422)
    neutralized = _neutralize_unsupported_severity(deepcopy(answer))
    if neutralized != answer:
        context.setdefault("impact_validation_warnings", []).append(
            "Redundant Critical/High wording in prose was normalized; assign severity "
            "through the structured impact_level field."
        )
    answer = neutralized
    checks = answer.get("pair_checks")
    if not isinstance(checks, dict):
        raise ChatError("Impact response did not contain pair_checks.", 422)

    pair_schema = schema(object_schema({}), context, compact=True)
    expanded_pair_schema = _expand_refs(
        pair_schema["properties"]["pair_checks"],
        pair_schema["$defs"],
    )
    try:
        validate_shape(checks, expanded_pair_schema, "pair_checks")
    except (ChatError, KeyError, TypeError, ValueError) as exc:
        if not context.get("allow_partial_impact"):
            raise ChatError(str(exc), 422) from exc
        context.setdefault("impact_validation_warnings", []).append(
            f"Complete batch structural validation failed; valid individual pairs were retained: {exc}"
        )

    validated: dict[str, dict] = {}
    rejected: dict[str, str] = {}
    ready_pairs = [
        pair for pair in context["impact_work"]["pairs"] if pair["status"] == "ready"
    ]
    expanded_check_schema = _expand_refs(
        pair_schema["$defs"]["pair_check"],
        pair_schema["$defs"],
    )

    for pair in ready_pairs:
        pair_id = pair["id"]
        check = checks.get(pair_id)
        if check is None:
            rejected[pair_id] = "missing_pair_check"
            continue
        try:
            validate_shape(check, expanded_check_schema, f"pair_checks.{pair_id}")
        except (ChatError, KeyError, TypeError, ValueError) as exc:
            rejected[pair_id] = f"pair_schema_validation_failed:{exc}"[:600]
            continue
        reason = _validate_pair_check(pair, check)
        if reason:
            rejected[pair_id] = reason
        else:
            validated[pair_id] = deepcopy(check)

    if rejected and context.get("allow_partial_impact") and not validated:
        raise ChatError("No pair check cited the exact parent change and child version.", 422)
    if rejected and not context.get("allow_partial_impact"):
        reasons = set(rejected.values())
        if "status_relationship_mismatch" in reasons:
            detail = "Pair status and relationship must agree."
        elif "invalid_impact_level" in reasons:
            detail = "Pair impact_level must be one of critical/high/medium/conditional/low/none."
        elif "checked_requires_a_level" in reasons:
            detail = "A checked pair must assign a real impact_level, not 'none'."
        elif "insufficient_evidence_has_no_level" in reasons:
            detail = "An insufficient-evidence pair must use impact_level 'none'."
        elif "invalid_relationship" in reasons:
            detail = "Pair relationship must be conflict/potential_dependency/no_conflict_found/insufficient_evidence."
        elif "cross_pair_citation" in reasons or "invalid_child_rule_source" in reasons:
            detail = "Pair citations must use only their own child and own parent sources."
        else:
            detail = "Pair check must cite the exact parent change and child version."
        raise ChatError(f"{detail} Rejected: {rejected}", 422)
    validated_pair_ids = set(validated)
    for document in answer.get("documents", []):
        if not isinstance(document, dict):
            continue
        document_id = document.get("document_id")
        own = [pair for pair in ready_pairs if pair["document_id"] == document_id]
        all_document_pairs = [pair for pair in context["impact_work"]["pairs"]
                              if pair["document_id"] == document_id]
        if document.get("assessment") == "no_direct_conflict_found":
            complete_clearance = bool(all_document_pairs) and all(
                pair["status"] == "ready" and pair["id"] in validated_pair_ids
                and pair.get("context_completeness") == "mapped_section"
                and validated[pair["id"]]["status"] == "checked"
                and validated[pair["id"]]["relationship"] == "no_conflict_found"
                for pair in all_document_pairs
            )
            if not complete_clearance:
                if not context.get("allow_partial_impact"):
                    raise ChatError("Unvalidated parent-change pairs cannot clear a downstream document.", 422)
                document["assessment"] = "insufficient_evidence"
                document["conclusion"] = (
                    "The checked evidence does not support clearing the complete downstream "
                    "document because some parent-change pairs were incomplete or not validated."
                )
                answer.setdefault("limitations", []).append(
                    f"Document {document_id} was not cleared because complete validated pair coverage was unavailable."
                )
        if document.get("assessment") in {"conflict_found", "potential_impact"} and not any(
            pair["id"] in validated_pair_ids
            and validated[pair["id"]]["status"] == "checked"
            and validated[pair["id"]]["relationship"] in {"conflict", "potential_dependency"}
            for pair in own
        ):
            if not context.get("allow_partial_impact"):
                raise ChatError("A downstream impact lacks a validated parent/child pair check.", 422)
            document["assessment"] = "insufficient_evidence"
            document["overview"] = "No validated pair check supports an impact assessment for this document."
            document["conclusion"] = "This document remains unassessed until its parent-change pairs are verified."

        kept = []
        removed = 0
        for impact in document.get("potential_impacts") or []:
            if not isinstance(impact, dict):
                removed += 1
                continue
            pair = next((
                item for item in own
                if item["change_id"] == impact.get("change_id")
                and item["id"] in validated_pair_ids
            ), None)
            if (
                pair is not None
                and validated[pair["id"]]["status"] == "checked"
                and validated[pair["id"]]["relationship"] in {
                    "conflict",
                    "potential_dependency",
                }
            ):
                kept.append(impact)
            else:
                removed += 1
        if removed and not context.get("allow_partial_impact"):
            raise ChatError("Potential impacts lacked validated parent/child pair checks.", 422)
        document["potential_impacts"] = kept
        if removed:
            answer.setdefault("limitations", []).append(
                f"{removed} unsupported potential impact item(s) for document {document_id} were removed."
            )

    context["impact_checks_pending"] = validated
    context["impact_rejected_pairs_pending"] = rejected
    if rejected:
        answer.setdefault("limitations", []).append(
            f"{len(rejected)} pair check(s) failed validation and remain retryable."
        )
    return {key: value for key, value in answer.items() if key != "pair_checks"}


def finish(context: dict) -> dict:
    work = deepcopy(context["impact_work"])
    checks = context.get("impact_checks_pending", {})
    rejected = context.get("impact_rejected_pairs_pending", {})
    for pair in work["pairs"]:
        if pair["status"] != "ready":
            continue
        pair_id = pair["id"]
        if pair_id in checks:
            check = checks[pair_id]
            pair.update(
                status=check["status"],
                model_status="response_validated",
                model_check=deepcopy(check),
                reason="validated_model_pair_check",
            )
        elif pair_id in rejected:
            pair.update(
                status="ready",
                model_status="response_invalid",
                validation_error=rejected[pair_id],
                reason="model_pair_check_rejected_retryable",
            )

    work["model_checked_pairs"] = sum(pair.get("status") == "checked" for pair in work["pairs"])
    work["newly_processed_pairs"] = sum(
        pair.get("model_status") == "response_validated" for pair in work["pairs"]
    )
    work["model_processed_pairs"] = sum(
        pair.get("model_status") in {"response_validated", "previous_response_validated"}
        for pair in work["pairs"]
    )
    work["invalid_model_pairs"] = sum(
        pair.get("model_status") == "response_invalid" for pair in work["pairs"]
    )
    work["model_statuses"] = dict(Counter(
        pair.get("model_status", "unknown") for pair in work["pairs"]
    ))
    work["validation_warnings"] = list(context.get("impact_validation_warnings", []))
    work["batch_runs"] = deepcopy(context.get("impact_batch_runs", []))
    for change in work.get("parent_changes", []):
        related = [pair for pair in work["pairs"] if pair["change_id"] == change["id"]]
        change["pair_states"] = dict(Counter(pair["status"] for pair in related))
        change["model_states"] = dict(Counter(
            pair.get("model_status", "unknown") for pair in related
        ))
    return work


def reconcile_batch_coverage(answer: dict, context: dict) -> dict:
    result = {key: deepcopy(value) for key, value in answer.items() if key != "pair_checks"}
    pairs = context["impact_work"]["pairs"]
    incomplete = [pair for pair in pairs if pair["status"] == "ready" or
                  pair["status"] == "skipped_for_depth" or
                  pair.get("model_status") in {"response_invalid", "generation_failed", "not_executed"}]
    if incomplete:
        result["limitations"] = [*result.get("limitations", []),
                                 f"{len(incomplete)} parent-change/downstream pairs remain unchecked; "
                                 "this is not complete downstream clearance."]
    for document in result.get("documents", []):
        own = [pair for pair in pairs if pair["document_id"] == document["document_id"]]
        if document["assessment"] != "no_direct_conflict_found":
            continue
        cleared = bool(own) and all(
            pair["status"] == "checked"
            and pair.get("model_status") in {"response_validated", "previous_response_validated"}
            and pair.get("context_completeness") == "mapped_section"
            and pair.get("model_check", {}).get("relationship") == "no_conflict_found"
            for pair in own
        )
        if not cleared:
            document["assessment"] = "insufficient_evidence"
            document["conclusion"] = (
                "Validated pairs do not establish clearance of the full downstream document; "
                "remaining parent changes or missing rule context still require review."
            )
    return result


def for_model(context: dict) -> dict:
    # The impact evidence bundle is the dominant share of every scoped model
    # prompt (~150 KB for 6 pairs in the ST1126-2 case), and per-source
    # metadata (provenance, location_metadata, sha256, anchor, location, role,
    # filename) accounts for far more characters than the source text itself.
    # The response schema and citation binding only need a source's id and
    # document_id plus its text to read and cite it, so the bundle sent to the
    # model strips everything else. Validation and citation binding still run
    # against the untrimmed scoped context; only the prompt payload is slimmer.
    slim_sources = [
        {
            "id": source["id"],
            "document_id": source.get("document_id", ""),
            "text": source.get("text", ""),
        }
        for source in context.get("sources", [])
    ]
    return {
        **{
            key: (slim_sources if key == "sources" else value)
            for key, value in context.items()
            if key not in {
                "previous_impact_batches",
                "impact_batch_results",
                "impact_batch_runs",
            }
        },
        "impact_work": {
            "requested_pairs": context["impact_work"]["requested_pairs"],
            "states": dict(Counter(
                pair["status"] for pair in context["impact_work"]["pairs"]
            )),
            "ready_pairs": [
                pair for pair in context["impact_work"]["pairs"]
                if pair["status"] == "ready"
            ],
            "parent_change_scope": {
                "requested": [
                    change["id"]
                    for change in context["impact_work"].get("parent_changes", [])
                    if change["in_scope"]
                ],
                "selected": [change["id"] for change in context["changes"]],
                "note": (
                    "parent_changes in the answer describes selected evidence only, "
                    "not the complete version difference."
                ),
            },
        },
    }


def _batch_source_characters(context: dict, pair_ids: list[str]) -> int:
    pair_id_set = set(pair_ids)
    wanted: set[str] = set()
    for pair in context["impact_work"]["pairs"]:
        if pair["id"] not in pair_id_set:
            continue
        wanted.update(pair.get("source_ids") or [])
        wanted.update(pair.get("parent_source_ids") or [])
        for source_ids in (pair.get("required_parent_sources") or {}).values():
            wanted.update(source_ids)
    return sum(
        len(source.get("text", ""))
        for source in context.get("sources", [])
        if source.get("id") in wanted
    )


def impact_batches(context: dict, policy) -> tuple[list[list[str]], list[dict]]:
    max_characters = (
        policy.get("max_characters") if isinstance(policy, dict) else policy.max_characters
    )
    max_pairs = (
        policy.get("max_pairs_per_batch", 6)
        if isinstance(policy, dict)
        else policy.max_pairs_per_batch
    )
    ready = [
        pair for pair in context["impact_work"]["pairs"]
        if pair["status"] == "ready"
        and pair.get("model_status") not in {
            "response_validated",
            "previous_response_validated",
        }
    ]
    changes = {change["id"]: change for change in context.get("changes", [])}
    inventory = context.get("change_inventory", {})
    # Keep change-priority ordering so high-priority changes are graded first.
    # Each batch is scoped to a SINGLE parent change (one change_id). Mixing
    # several parent changes in one batch multiplies the parent-diff context and
    # makes cross-pair citation ambiguity far more likely, which forces the
    # driver into repeated full-batch retries and per-pair salvage (a single
    # pathological mixed batch could cost ~11 attempts / ~357s). Within one
    # change, pairs may span several downstream documents and are packed by
    # count/character budget; Batches of the same change run in parallel, so a
    # change with many documents yielding more, smaller batches does not add
    # wall-clock cost.
    ordered = sorted(ready, key=lambda pair: (
        change_priority(changes[pair["change_id"]], inventory)
        if pair.get("change_id") in changes else 3,
        pair.get("change_id", ""),
        pair.get("document_id", ""),
        pair.get("id", ""),
    ))

    batches: list[list[str]] = []
    current: list[str] = []
    current_change: str | None = None
    oversized: list[dict] = []
    for pair in ordered:
        pair_id = pair["id"]
        single_size = _batch_source_characters(context, [pair_id])
        if single_size > max_characters:
            oversized.append({
                "pair_id": pair_id,
                "status": "pending",
                "model_status": "not_executed",
                "reason": "single_pair_budget",
                "required_characters": single_size,
                "maximum_characters": max_characters,
            })
            continue
        change_id = pair.get("change_id")
        starts_new_change = current_change is not None and change_id != current_change
        candidate = [*current, pair_id]
        if current and (
            starts_new_change
            or len(candidate) > max_pairs
            or _batch_source_characters(context, candidate) > max_characters
        ):
            batches.append(current)
            current = [pair_id]
            current_change = change_id
        else:
            current = candidate
            current_change = change_id
    if current:
        batches.append(current)
    return batches, oversized


def scoped_impact_context(context: dict, pair_ids: list[str]) -> dict:
    scoped = deepcopy(context)
    pair_id_set = set(pair_ids)
    selected = [
        deepcopy(pair)
        for pair in context["impact_work"]["pairs"]
        if pair["id"] in pair_id_set and pair["status"] == "ready"
    ]
    scoped["impact_work"]["pairs"] = selected
    wanted: set[str] = set()
    for pair in selected:
        wanted.update(pair.get("source_ids") or [])
        wanted.update(pair.get("parent_source_ids") or [])
        for source_ids in (pair.get("required_parent_sources") or {}).values():
            wanted.update(source_ids)
    scoped["sources"] = [
        deepcopy(source)
        for source in context.get("sources", [])
        if source.get("id") in wanted
    ]
    retained_source_ids = {source["id"] for source in scoped["sources"]}
    document_ids = {pair["document_id"] for pair in selected}
    change_ids = {pair["change_id"] for pair in selected}
    pair_keys = {(pair["change_id"], pair["document_id"]) for pair in selected}
    scoped["changes"] = [
        deepcopy(change)
        for change in context.get("changes", [])
        if change["id"] in change_ids
    ]
    scoped["change_evidence"] = [
        deepcopy(evidence)
        for evidence in context.get("change_evidence", [])
        if (evidence["change_id"], evidence["document_id"]) in pair_keys
    ]
    scoped["documents"] = [
        deepcopy(document)
        for document in context.get("documents", [])
        if document["id"] in document_ids
    ]
    scoped["retrieved_documents"] = [
        deepcopy(document)
        for document in context.get("retrieved_documents", [])
        if document["id"] in document_ids
    ]
    scoped["coverage"] = [{
        **deepcopy(item),
        "source_ids": [
            source_id for source_id in item.get("source_ids", [])
            if source_id in retained_source_ids
        ],
        "pair_states": dict(Counter(
            pair["status"] for pair in selected
            if pair["document_id"] == item["document_id"]
        )),
        "text_review": (
            "This generation covers only the explicitly listed scoped pairs; "
            "it is not complete downstream-document clearance."
        ),
    } for item in context.get("coverage", []) if item["document_id"] in document_ids]
    scoped["impact_work"]["parent_changes"] = [
        deepcopy(change)
        for change in context["impact_work"].get("parent_changes", [])
        if change["id"] in change_ids
    ]
    scoped["impact_work"]["requested_pairs"] = len(selected)
    scoped["impact_work"]["ready_pairs"] = len(selected)
    scoped["required_document_ids"] = [
        document_id
        for document_id in context.get("required_document_ids", [])
        if document_id in document_ids
    ]
    scoped["impact_batch"] = {
        "pair_ids": list(pair_ids),
        "pair_count": len(selected),
        "source_count": len(scoped["sources"]),
        "source_characters": sum(len(source.get("text", "")) for source in scoped["sources"]),
        "scope": "This batch is a partial parent-change/downstream-document review.",
    }
    for key in (
        "impact_checks_pending",
        "impact_rejected_pairs_pending",
        "impact_validation_warnings",
    ):
        scoped.pop(key, None)
    return scoped


def apply_batch_work(full_context: dict, batch_work: dict) -> None:
    full_pairs = {pair["id"]: pair for pair in full_context["impact_work"]["pairs"]}
    for batch_pair in batch_work.get("pairs", []):
        if batch_pair["id"] in full_pairs:
            full_pairs[batch_pair["id"]].update(deepcopy(batch_pair))
    work = full_context["impact_work"]
    work["model_checked_pairs"] = sum(
        pair.get("status") == "checked" for pair in work["pairs"]
    )
    work["model_processed_pairs"] = sum(
        pair.get("model_status") in {"response_validated", "previous_response_validated"}
        for pair in work["pairs"]
    )
    work["invalid_model_pairs"] = sum(
        pair.get("model_status") == "response_invalid" for pair in work["pairs"]
    )
    work["model_statuses"] = dict(Counter(
        pair.get("model_status", "unknown") for pair in work["pairs"]
    ))
    for change in work.get("parent_changes", []):
        related = [pair for pair in work["pairs"] if pair["change_id"] == change["id"]]
        change["pair_states"] = dict(Counter(pair["status"] for pair in related))
        change["model_states"] = dict(Counter(
            pair.get("model_status", "unknown") for pair in related
        ))


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _unique_items(items: list) -> list:
    seen = set()
    result = []
    for item in items:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


# The merged answer is re-validated against the same response schema as a single
# completion, whose citation arrays are capped at 40 items (see llm.response_schema
# bind_citations and validate_shape's default maxItems). Unioning citations across
# many scoped batches can exceed that cap and fail the whole turn, so merged
# citation lists are bounded to the same limit. Per-document and per-impact
# citation detail is preserved in the documents themselves; the bounded lists only
# trim duplicated cross-batch aggregation at the parent-change and top level.
_MAX_MERGED_CITATIONS = 40


def _capped_unique_items(items: list, limit: int = _MAX_MERGED_CITATIONS) -> list:
    return _unique_items(items)[:limit]


def _merge_impact_answers(primary: dict, extra: dict) -> dict:
    merged = deepcopy(primary)
    if "pair_checks" in merged or "pair_checks" in extra:
        merged["pair_checks"] = {**merged.get("pair_checks", {}), **extra.get("pair_checks", {})}
    merged.setdefault("parent_changes", [])
    changes_by_id = {
        change["change_id"]: change
        for change in merged["parent_changes"]
        if isinstance(change, dict) and change.get("change_id")
    }
    for change in extra.get("parent_changes") or []:
        if not isinstance(change, dict) or not change.get("change_id"):
            continue
        existing = changes_by_id.get(change["change_id"])
        if existing is None:
            existing = deepcopy(change)
            changes_by_id[change["change_id"]] = existing
            merged["parent_changes"].append(existing)
        else:
            existing["citations"] = _capped_unique_items([
                *(existing.get("citations") or []),
                *(change.get("citations") or []),
            ])

    merged.setdefault("documents", [])
    documents_by_id = {
        document["document_id"]: document
        for document in merged["documents"]
        if isinstance(document, dict) and document.get("document_id")
    }
    assessment_rank = {
        "review_required": 3,
        "insufficient_evidence": 2,
        "no_direct_conflict_found": 1,
    }
    for document in extra.get("documents") or []:
        if not isinstance(document, dict) or not document.get("document_id"):
            continue
        existing = documents_by_id.get(document["document_id"])
        if existing is None:
            existing = deepcopy(document)
            documents_by_id[document["document_id"]] = existing
            merged["documents"].append(existing)
            continue
        existing["potential_impacts"] = [
            *(existing.get("potential_impacts") or []),
            *(document.get("potential_impacts") or []),
        ]
        existing["relevant_areas"] = [
            *(existing.get("relevant_areas") or []),
            *(document.get("relevant_areas") or []),
        ]
        existing["citations"] = _capped_unique_items([
            *(existing.get("citations") or []), *(document.get("citations") or []),
        ])
        if assessment_rank.get(document.get("assessment"), 0) > assessment_rank.get(existing.get("assessment"), 0):
            existing["assessment"] = document.get("assessment")
        if document.get("overview"):
            existing["overview"] = document["overview"]
        if document.get("conclusion"):
            existing["conclusion"] = document["conclusion"]

    for document in merged["documents"]:
        unique_impacts = []
        seen = set()
        for impact in document.get("potential_impacts") or []:
            if not isinstance(impact, dict):
                continue
            key = (
                impact.get("change_id"),
                tuple(sorted(impact.get("citations") or [])),
                impact.get("affected_area") or impact.get("relevant_area") or "",
            )
            if key not in seen:
                seen.add(key)
                unique_impacts.append(impact)
        document["potential_impacts"] = unique_impacts
        document["relevant_areas"] = _unique_items(document.get("relevant_areas") or [])

    merged["limitations"] = _capped_unique_items([
        item for item in [*_as_list(merged.get("limitations")), *_as_list(extra.get("limitations"))] if item
    ], 4)
    merged["follow_up_questions"] = _capped_unique_items([
        item for item in [*_as_list(merged.get("follow_up_questions")), *_as_list(extra.get("follow_up_questions"))] if item
    ], 3)
    merged["recommended_actions"] = _capped_unique_items([
        item for item in [*_as_list(merged.get("recommended_actions")), *_as_list(extra.get("recommended_actions"))] if item
    ])
    merged["citations"] = _capped_unique_items([
        item for item in [*_as_list(merged.get("citations")), *_as_list(extra.get("citations"))] if item
    ])
    document_count = len(merged.get("documents") or [])
    impact_count = sum(
        len(document.get("potential_impacts") or [])
        for document in merged.get("documents") or []
    )
    merged["summary"] = (
        f"Validated batches currently cover {document_count} downstream document(s) "
        f"and retain {impact_count} supported potential impact item(s). "
        "Unprocessed or rejected pairs remain unestablished."
    )
    return merged


def insufficient_answer(context: dict) -> dict:
    reused = context["impact_work"].get("reused_pairs", 0)
    retained_sources = context["sources"] if reused else []
    parent = next((source["id"] for source in retained_sources
                   if source["role"] in {"parent_old", "parent_new"}), None)
    return {
        "title": "Retained impact work; no new model check" if reused else "Impact analysis not established",
        "summary": (
            f"{reused} validated prior results were reused; no new evidence package is ready. "
            "Read the preceding answer for its original conclusions and citations. "
            "Any unfinished pairs remain unestablished."
        ) if reused else (
            "No joint parent/child evidence package is ready. "
            "This does not establish absence of impact."
        ),
        "citations": [parent] if parent else [],
        "parent_changes": [],
        "documents": [{
            "document_id": document_id,
            "assessment": "insufficient_evidence",
            "overview": "Missing, unprocessed or candidate-free evidence cannot clear this document.",
            "relevant_areas": [],
            "potential_impacts": [],
            "conclusion": "Review the pair work ledger and missing evidence.",
            "citations": [source["id"] for source in retained_sources
                          if source["document_id"] == document_id][:1],
        } for document_id in context["required_document_ids"]],
        "recommended_actions": [],
        "limitations": ["No model pair checks were performed."],
        "follow_up_questions": [],
    }


def run_impact_batches(
    context: dict,
    base_schema: dict,
    generate_batch: Callable[..., dict],
) -> tuple[dict, dict]:
    """Run all ready pairs with scoped generation and batch-level fault isolation.

    generate_batch must accept keyword arguments model_context and response_schema,
    and return a decoded answer dictionary.
    """
    batches, oversized = impact_batches(context, context["impact_policy"])
    aggregate_answer: dict | None = None
    batch_results: list[dict] = []

    for batch_number, pair_ids in enumerate(batches, start=1):
        scoped = scoped_impact_context(context, pair_ids)
        scoped["allow_partial_impact"] = True
        try:
            raw_answer = generate_batch(
                model_context=for_model(scoped),
                response_schema=schema(base_schema, scoped, compact=True),
            )
            validated_answer = bind_checks(raw_answer, scoped)
            batch_work = finish(scoped)
            apply_batch_work(context, batch_work)
            aggregate_answer = (
                deepcopy(validated_answer)
                if aggregate_answer is None
                else _merge_impact_answers(aggregate_answer, validated_answer)
            )
            batch_results.append({
                "batch_number": batch_number,
                "status": "completed",
                "pair_ids": list(pair_ids),
                "validated_pairs": batch_work.get("newly_processed_pairs", 0),
                "invalid_pairs": batch_work.get("invalid_model_pairs", 0),
                "warnings": batch_work.get("validation_warnings", []),
            })
        except ChatError as exc:
            for pair in context["impact_work"]["pairs"]:
                if pair["id"] in pair_ids:
                    pair.update(
                        status="ready",
                        model_status="generation_failed",
                        reason="batch_generation_or_validation_failed",
                        generation_error=str(exc)[:600],
                    )
            batch_results.append({
                "batch_number": batch_number,
                "status": "failed",
                "pair_ids": list(pair_ids),
                "reason": str(exc)[:600],
                "retryable": True,
            })
        except (KeyError, TypeError, ValueError) as exc:
            for pair in context["impact_work"]["pairs"]:
                if pair["id"] in pair_ids:
                    pair.update(
                        status="ready",
                        model_status="generation_failed",
                        reason="malformed_batch_result",
                        generation_error=str(exc)[:600],
                    )
            batch_results.append({
                "batch_number": batch_number,
                "status": "failed",
                "pair_ids": list(pair_ids),
                "reason": f"Malformed batch result: {exc}"[:600],
                "retryable": True,
            })

    context["impact_batch_results"] = batch_results
    context["impact_oversized_pairs"] = oversized
    completed_batches = sum(result["status"] == "completed" for result in batch_results)
    failed_batches = sum(result["status"] == "failed" for result in batch_results)
    processed_pairs = sum(
        pair.get("model_status") in {"response_validated", "previous_response_validated"}
        for pair in context["impact_work"]["pairs"]
    )
    retryable_pairs = sum(
        pair.get("model_status") in {"response_invalid", "generation_failed"}
        for pair in context["impact_work"]["pairs"]
    )
    context["impact_batch_runs"] = {
        "total_batches": len(batches),
        "completed_batches": completed_batches,
        "failed_batches": failed_batches,
        "oversized_pairs": len(oversized),
        "processed_pairs": processed_pairs,
        "retryable_pairs": retryable_pairs,
        "complete": failed_batches == 0 and not oversized and retryable_pairs == 0,
    }

    if aggregate_answer is None:
        aggregate_answer = insufficient_answer(context)
    else:
        limitations = aggregate_answer.setdefault("limitations", [])
        if failed_batches:
            limitations.append(f"{failed_batches} impact batch(es) failed and remain retryable.")
        if oversized:
            limitations.append(f"{len(oversized)} pair(s) exceeded the single-batch evidence budget.")
        if retryable_pairs:
            limitations.append(f"{retryable_pairs} pair(s) did not produce validated model checks.")
        aggregate_answer["summary"] = (
            f"Processed {processed_pairs} validated joint pair(s) across "
            f"{completed_batches} completed batch(es). {failed_batches} batch(es) failed, "
            f"and {retryable_pairs} pair(s) remain retryable. Results cover only "
            "validated pairs and do not constitute complete downstream clearance."
        )

    return aggregate_answer, context["impact_work"]
