from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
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
    version: str = "impact-body-first-v3"
    candidates_per_pair: int = 3
    max_ready_pairs: int = 200
    max_sources_per_pair: int = 32
    max_sources: int = 2000
    max_characters_per_pair: int = 22000
    max_characters: int = 35000
    max_run_characters: int = 400000
    fallback_radius: int = 3

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version or any(
            isinstance(value, bool) or not isinstance(value, int) or value < (0 if key == "fallback_radius" else 1)
            for key, value in asdict(self).items() if key != "version"
        ) or self.max_sources_per_pair > 40:
            raise ChatError("Invalid joint impact policy.", 400)


def reference_only(text: str) -> bool:
    return bool(re.fullmatch(r"\s*(?:see|refer to|reference:|参考|见)\s+[\w.-]+[ .]*", text, re.I))


def _technical_query(data: dict, change: dict, question: str, *, inventory: dict | None = None) -> str | None:
    """Return a unit-scoped technical query for Child-rule seeking, or None.

    When a change carries analyzed technical units we aggregate their compact
    unit queries (object/action/defect/disposition/value tokens) instead of the
    whole-hunk blob that is dominated by document numbers and revision stamps.
    ``None`` means "no technical units; use the whole-hunk fallback".
    """
    units = change_units_for(change, inventory if inventory is not None else data.get("change_inventory", {}))
    technical = [unit_query(u) for u in units]
    query = " ".join(q for q in technical if q)
    if not query:
        return None
    return question + "\n" + "\n".join(dict.fromkeys(q for q in technical if q))


def _rule_priority(block: dict, roles: dict[str, str]) -> int:
    text = block["text"]
    if roles[block["id"]] not in {"body", "unknown"} or re.search(
        r"\brevision\s+(?:history|record)|\bdescription\s+of\s+change|\bcurrent\s+revision\b", text, re.I,
    ):
        return 3
    if re.match(r"heading\s*\d", block.get("style", ""), re.I) or re.fullmatch(
        r"\s*(?:title|purpose|scope|references?|responsibilities)\s*[:.]?\s*", text, re.I,
    ):
        return 2
    return 0 if re.search(
        r"\b(?:shall|must|required|effectivity|duration|rework|reject|return|"
        r"sampling|tolerance|threshold)\b|[<>≥≤]=?\s*\d", text, re.I,
    ) else 1


def context(index, changes: list[dict], children: list[dict], question: str,
            policy: ImpactPolicy = ImpactPolicy(), *, missing_targets: list[dict] | None = None,
            previous: dict | None = None, model_identity: str = "") -> dict:
    parents = index.data["parents"]
    changes = [c for c in changes if c["category"] not in {"administrative", "editorial"}]
    documents = [parents["old"], parents["new"], *children]
    identities = {d["id"]: asdict(source_identity(d)) for d in documents}
    if len({s["origin"] for s in identities.values()}) != 1:
        raise ChatError("Joint impact evidence cannot mix source environments.", 409)
    views = {d["id"]: build_structure(d) for d in documents if d["blocks"]}
    inventory = build_inventory(changes)
    changes = sorted(changes, key=lambda change: change_priority(change, inventory))
    missing_targets = missing_targets if missing_targets is not None else index.data.get("missing_children", [])
    request_key = digest([asdict(policy), {
        key: views[key]["identity"] if key in views else identity for key, identity in identities.items()
    }, changes, question, model_identity, missing_targets])
    prior = {p["id"]: p for p in previous.get("pairs", [])
             if p.get("status") in {"checked", "insufficient_evidence"}
             and p.get("model_status") in {"response_validated", "previous_response_validated"}} \
        if previous and previous.get("request_key") == request_key else {}
    selected_sources, descriptors, pairs = {}, {}, []
    ready_count = used_characters = 0
    unavailable = [{
        "id": "UNAVAILABLE:" + item["number"] + ":" + item["version"],
        "filename": item["number"] + " " + item["version"] + " (content unavailable)",
        "sha256": "unknown", "warnings": ["No original content identity or parsed evidence is available."],
        "target": item,
    } for item in missing_targets]
    for change in changes:
        technical = _technical_query(index.data, change, question, inventory=inventory)
        parent_blocks, parent_groups, core = {}, {}, {}
        invalid_parent = False
        for side in ("old", "new"):
            document = parents[side]
            canonical = {b["id"]: b for b in document["blocks"]}
            core[side] = [document["id"] + ":" + b["id"] for b in change[side + "_blocks"]]
            required_side = change["operation"] != ("insert" if side == "old" else "delete")
            invalid_parent |= required_side and not bool(core[side])
            wanted = set()
            parent_groups[side] = []
            for block in change[side + "_blocks"]:
                if canonical.get(block["id"]) != block:
                    raise ChatError("A parent change does not map to the exact retained source block.", 409)
                with stage("context_expansion"):
                    group = closure(document, block["id"], views[document["id"]], policy.fallback_radius,
                                    compact=technical is not None)
                    parent_groups[side].append(group)
                    wanted.update(group["block_ids"])
            parent_blocks[side] = [b for b in document["blocks"] if b["id"] in wanted]
        parent_sources = [original_source(parents[side], b) for side in ("old", "new") for b in parent_blocks[side]]
        for child in children:
            row = {
                "id": "PAIR:" + digest([asdict(policy), [
                    views[d["id"]]["identity"] if d["id"] in views else identities[d["id"]]
                    for d in (parents["old"], parents["new"], child)
                ], change["id"], child["id"]])[:24],
                "change_id": change["id"], "document_id": child["id"], "status": "pending",
                "model_status": "not_executed", "source_ids": [], "parent_source_ids": [],
                "required_parent_sources": core, "business_quality": "unlabeled",
            }
            pairs.append(row)
            saved = prior.get(row["id"])
            if saved:
                check = saved.get("model_check", {})
                cited = set(check.get("citations", []))
                child_ids = {child["id"] + ":" + b["id"] for b in child["blocks"]}
                parent_ids = {s["id"] for s in parent_sources}
                if (check.get("status") != saved["status"] or not check.get("reason")
                        or not cited.issubset(child_ids | parent_ids)
                        or not cited.intersection(child_ids) or not cited.intersection(parent_ids)
                        or any(ids and not cited.intersection(ids) for ids in core.values())):
                    raise ChatError("Retained impact work failed exact source/check validation.", 409)
                row.update(status=saved["status"], model_status="previous_response_validated",
                           model_check=deepcopy(check), reused=True,
                           source_ids=list(saved.get("source_ids", [])),
                           parent_source_ids=list(saved.get("parent_source_ids", [])),
                           reason="validated_previous_run_not_new_model_work")
                continue
            if invalid_parent:
                row.update(status="missing_parent_content", reason="required_diff_side_missing")
                continue
            if not child["blocks"]:
                row.update(status="missing_content", reason="child_retained_text_missing")
                continue
            if ready_count >= policy.max_ready_pairs:
                row["reason"] = "pair_count_budget"
                continue
            parent_characters = sum(len(s["text"]) for s in parent_sources)
            if len(parent_sources) >= policy.max_sources_per_pair or parent_characters >= policy.max_characters_per_pair:
                row.update(reason="joint_context_budget", budget={
                    "parent_sources": len(parent_sources), "parent_characters": parent_characters,
                    "reason": "mandatory_parent_context_leaves_no_room_for_child",
                })
                continue
            rank_query = technical if technical is not None \
                else question + "\n" + change_query(index.data, change)
            ranked = index.task_rank(
                rank_query, [child], max(24, policy.candidates_per_pair * 8),
            ) if rank_query else []
            roles = {b["ref"]["block_id"]: b["role"]["value"] for b in views[child["id"]]["blocks"]}
            ranked = sorted(ranked, key=lambda block: _rule_priority(block, roles))[:policy.candidates_per_pair]
            if not ranked:
                row.update(
                    status="no_candidates",
                    reason="candidate_absence_is_not_no_impact",
                    retrieval_target="technical_units" if technical is not None else "whole_hunk",
                )
                continue
            with stage("context_expansion"):
                groups = [closure(child, b["id"], views[child["id"]], policy.fallback_radius,
                                  compact=technical is not None)
                          for b in ranked]
            wanted, admitted_groups, omitted_groups = set(), [], []
            for candidate, group in zip(ranked, groups):
                proposed = wanted | set(group["block_ids"])
                package = {s["id"]: s for s in [
                    *parent_sources, *[original_source(child, b) for b in child["blocks"] if b["id"] in proposed],
                ]}
                if len(package) > policy.max_sources_per_pair or sum(
                        len(s["text"]) for s in package.values()) > policy.max_characters_per_pair:
                    omitted_groups.append({"seed_id": candidate["id"], "reason": "complete_candidate_group_budget",
                                           "required_sources": len(package),
                                           "required_characters": sum(len(s["text"]) for s in package.values())})
                else:
                    wanted = proposed
                    admitted_groups.append(group)
            row["omitted_candidate_groups"] = omitted_groups
            if not admitted_groups:
                row.update(reason="joint_context_budget", budget={
                    "parent_sources": len(parent_sources), "candidate_groups": omitted_groups,
                })
                continue
            groups = admitted_groups
            own = [original_source(child, b) for b in child["blocks"] if b["id"] in wanted]
            if not omitted_groups and all(reference_only(s["text"]) for s in own):
                row.update(status="reference_only", reason="a_document_reference_is_not_a_child_requirement")
                continue
            combined = {s["id"]: s for s in [*parent_sources, *own]}
            size = sum(len(s["text"]) for s in combined.values())
            row["budget"] = {"pair_sources": len(combined), "pair_characters": size,
                             "parent_sources": len(parent_sources), "child_sources": len(own),
                             "source_limit_exceeded": len(combined) > policy.max_sources_per_pair,
                             "character_limit_exceeded": size > policy.max_characters_per_pair}
            additional = [s for key, s in combined.items() if key not in selected_sources]
            if size > policy.max_characters_per_pair or len(combined) > policy.max_sources_per_pair:
                row["reason"] = "joint_context_budget"
                continue
            if used_characters + sum(len(s["text"]) for s in additional) > policy.max_run_characters \
                    or len(selected_sources) + len(additional) > policy.max_sources:
                row["reason"] = "run_evidence_budget"
                continue
            row.update(status="ready", reason="joint_evidence_selected_not_model_checked",
                       retrieval_target="technical_units" if technical is not None else "whole_hunk",
                       source_ids=[s["id"] for s in own], parent_source_ids=[s["id"] for s in parent_sources],
                       context_completeness="provisional" if omitted_groups or any(
                           g["structure_completeness"] != "mapped_section" or g["unknown_headers"]
                           for g in [*groups, *parent_groups["old"], *parent_groups["new"]]
                       ) else "mapped_section",
                       parent_context_completeness={
                           side: "not_applicable" if not core[side] else
                           "provisional" if any(g["structure_completeness"] != "mapped_section" or g["unknown_headers"]
                                                for g in parent_groups[side]) else "mapped_section"
                           for side in ("old", "new")
                       })
            selected_sources.update(combined)
            used_characters += sum(len(s["text"]) for s in additional)
            ready_count += 1
            descriptors[change["id"]] = {
                "id": change["id"], "title": change["title"], "category": change["category"],
                "kind": {"requirement": "substantive", "reference": "substantive", "terminology": "substantive",
                         "content": "substantive", "approval": "substantive",
                         "administrative": "administrative",
                         "editorial": "editorial", "unclassified": "uncertain"}[change["category"]],
                "action": change["action"], "operation": change["operation"],
                "old_text": change["old_text"], "new_text": change["new_text"],
                "old_sources": [original_source(parents["old"], b)["id"] for b in parent_blocks["old"]],
                "new_sources": [original_source(parents["new"], b)["id"] for b in parent_blocks["new"]],
                "core_old_sources": core["old"], "core_new_sources": core["new"], "context_sources": [],
            }
        for target in unavailable:
            pairs.append({"id": "PAIR:" + digest([asdict(policy), identities[parents["old"]["id"]],
                                                identities[parents["new"]["id"]], change["id"], target["target"]])[:24],
                          "change_id": change["id"], "document_id": target["id"], "status": "missing_content",
                          "reason": "child_acquisition_failed", "model_status": "not_executed",
                          "source_ids": [], "parent_source_ids": [], "required_parent_sources": core,
                          "business_quality": "unlabeled"})
    work = {"policy": asdict(policy), "request_key": request_key, "source_identities": identities,
            "unavailable_targets": [d["target"] for d in unavailable],
            "requested_pairs": len(changes) * (len(children) + len(unavailable)),
            "pairs": pairs, "ready_pairs": ready_count, "model_checked_pairs": 0,
            "reused_pairs": len([p for p in pairs if p.get("reused")]),
            "used_characters": used_characters, "business_quality": "unlabeled",
            "scope": "Readiness, model processing and business correctness are different measurements."}
    requested_ids = {change["id"] for change in changes}
    work["parent_changes"] = [
        {"id": change["id"], "title": change["title"], "category": change["category"],
         "in_scope": change["id"] in requested_ids,
         "pair_states": dict(Counter(p["status"] for p in pairs if p["change_id"] == change["id"]))}
        for change in index.data["changes"]
    ]
    coverage = [{
        "document_id": child["id"], "total_paragraphs": len(child["blocks"]),
        "retrieved_paragraphs": sum(s["document_id"] == child["id"] for s in selected_sources.values()),
        "source_ids": [s["id"] for s in selected_sources.values() if s["document_id"] == child["id"]],
        "pair_states": dict(Counter(p["status"] for p in pairs if p["document_id"] == child["id"])),
        "text_review": "Only explicitly checked pairs can support conclusions; not an exhaustive impact clearance.",
    } for child in children]
    coverage.extend({
        "document_id": d["id"], "total_paragraphs": None, "retrieved_paragraphs": 0, "source_ids": [],
        "pair_states": {"missing_content": len(changes)},
        "text_review": "Child acquisition failed; no content identity or no-impact conclusion was inferred.",
    } for d in unavailable)
    if (trace := CURRENT.get()) is not None:
        trace.policy["impact_joint"] = asdict(policy)
        trace.selection.update(requested_pairs=len(pairs), joint_ready_pairs=ready_count,
                               omissions=dict(Counter(p["reason"] for p in pairs if p["status"] != "ready")))
    return {
        "mode": "impact_analysis", "case_id": index.data["case_id"],
        "version_source": index.data["scenario"]["version_source"],
        "relationship_source": index.data["scenario"]["relationship_source"],
        "missing_references": index.data["missing_references"],
        "changes": list(descriptors.values()), "sources": list(selected_sources.values()),
        "documents": [{"id": d["id"], "filename": d["filename"], "sha256": d["sha256"], "warnings": d["warnings"]}
                      for d in [*children, *unavailable]],
        "required_document_ids": [d["id"] for d in [*children, *unavailable]],
        "retrieved_documents": [{"id": d["id"], "filename": d["filename"], "role": d["role"]} for d in children],
        "coverage": coverage, "change_evidence": [
            {"change_id": p["change_id"], "document_id": p["document_id"],
             "source_ids": p["source_ids"] if p["status"] == "ready" else []} for p in pairs
        ],
        "retrieval_method": index.retrieval_method + " Parent-change x Child joint structural closure.",
        "impact_policy": asdict(policy), "impact_work": work, "impact_blocked": not ready_count,
    }


def _check_schema(child_source: dict, pair_source: dict) -> dict:
    return object_schema({
            "status": {"type": "string", "enum": ["checked", "insufficient_evidence"]},
            "reason": {"type": "string", "minLength": 1, "maxLength": 600},
            # Iteration 3 judgment contract: every impact must answer these.
            "parent_change": object_schema({
                "old_requirement": {"type": "string", "minLength": 1, "maxLength": 400},
                "new_requirement": {"type": "string", "minLength": 1, "maxLength": 400},
            }),
            "child_rule": object_schema({
                "quoted_rule": {"type": "string", "minLength": 1, "maxLength": 600},
                "source_ids": {"type": "array", "maxItems": 40,
                               "items": child_source},
            }),
            "comparability": object_schema({
                "scope_match": {"type": "boolean"},
                "note": {"type": "string", "maxLength": 400},
            }),
            "relationship": {"type": "string", "enum": [
                "conflict", "potential_dependency", "no_conflict_found", "insufficient_evidence",
            ]},
            "recommendation": {"type": "string", "minLength": 1, "maxLength": 600},
            "citations": {"type": "array", "minItems": 2, "maxItems": 40,
                          "items": pair_source},
    })


def schema(base: dict, context: dict, *, compact: bool = False) -> dict:
    result = deepcopy(base)
    if compact:
        # The compact transport and validation are served the same schema. Guarantee a
        # shared child/pair source enum (global over all selected sources) so a valid
        # model citation is never rejected for belonging to a sibling pair; per-pair
        # correctness is enforced semantically in bind_checks.
        if "$defs" not in result:
            result["$defs"] = {}
        if "source_id" not in result["$defs"]:
            result["$defs"]["source_id"] = {
                "type": "string", "enum": [s["id"] for s in context.get("sources", [])],
            }
        source_ref = {"$ref": "#/$defs/source_id"}
        result["$defs"]["pair_check"] = _check_schema(source_ref, source_ref)
    result["properties"]["pair_checks"] = object_schema({
        pair["id"]: {"$ref": "#/$defs/pair_check"} if compact else _check_schema(
            {"type": "string", "enum": pair["source_ids"]},
            {"type": "string", "enum": pair["parent_source_ids"] + pair["source_ids"]},
        ) for pair in context["impact_work"]["pairs"] if pair["status"] == "ready"
    })
    result["required"].append("pair_checks")
    for document in result["properties"].get("documents", {}).get("items", {}).get("anyOf", []):
        key = document["properties"]["document_id"]["enum"][0]
        if any(p["document_id"] == key and (p["status"] != "ready" or
               p.get("context_completeness") != "mapped_section") for p in context["impact_work"]["pairs"]):
            document["properties"]["assessment"]["enum"] = [
                value for value in document["properties"]["assessment"]["enum"] if value != "no_direct_conflict_found"
            ]
    return result


def _expand_refs(schema: dict, defs: dict, _seen: int = 0) -> dict:
    """Inline local JSON-Schema $refs so the compact schema can be structurally validated.

    The compact schema the model is served references #/$defs/*. The local validator
    (chat.validate_shape) does not resolve refs, so expand them once here and validate
    that expanded form. This keeps transport and validation parameter-identical.
    """
    if _seen > 10:
        return schema
    if isinstance(schema, dict):
        if "$ref" in schema and len(schema) == 1:
            target = schema["$ref"].removeprefix("#/$defs/")
            if target in defs:
                return _expand_refs(deepcopy(defs[target]), defs, _seen + 1)
        return {key: _expand_refs(value, defs, _seen + 1) for key, value in schema.items()}
    if isinstance(schema, list):
        return [_expand_refs(item, defs, _seen + 1) for item in schema]
    return schema


def bind_checks(answer: dict, context: dict) -> dict:
    from chat import validate_shape
    checks = answer.get("pair_checks")
    # Validate against the same compact schema the model generated against, expanded so
    # the structural validator (no $ref support) can apply it. Pair-level correctness
    # (exact parent change + child version) is enforced semantically below.
    pair_schema = schema(object_schema({}), context, compact=True)
    expanded = _expand_refs(pair_schema["properties"]["pair_checks"], pair_schema["$defs"])
    validate_shape(checks, expanded, "pair_checks")
    for pair in context["impact_work"]["pairs"]:
        if pair["status"] != "ready":
            continue
        check = checks[pair["id"]]
        cited = set(check["citations"])
        if not cited.intersection(pair["source_ids"]) or not cited.intersection(pair["parent_source_ids"]):
            raise ChatError("A pair check must bind its exact parent change and child version.", 422)
        if not cited.issubset(set(pair["source_ids"] + pair["parent_source_ids"])):
            raise ChatError("A pair check may cite only its own child and parent sources.", 422)
        if not set(check["child_rule"]["source_ids"]).issubset(pair["source_ids"]):
            raise ChatError("A pair child rule may cite only its own child sources.", 422)
        for ids in pair["required_parent_sources"].values():
            if ids and not cited.intersection(ids):
                raise ChatError("A replacement check must bind both original parent sides, including the changed clauses.", 422)
        relationship = check["relationship"]
        if not check["child_rule"]["source_ids"] and (
            check["status"] != "insufficient_evidence" or relationship != "insufficient_evidence"
        ):
            raise ChatError("No cited current child rule: mark the pair insufficient_evidence.", 422)
        if (check["status"] == "insufficient_evidence") != (relationship == "insufficient_evidence"):
            raise ChatError("Pair status and relationship must agree on insufficient_evidence.", 422)
        # The plan forbids a final "must modify" / "no impact" without a real child rule.
        if relationship in {"conflict", "no_conflict_found"} and not check["child_rule"]["source_ids"]:
            raise ChatError("A conflict or no-conflict judgement needs a cited child rule; otherwise keep insufficient_evidence.", 422)
        # A conflict that compares mismatched scope (product/process/defect/unit) must
        # reconcile that mismatch; a numeric difference alone (e.g. >15 vs >=5) is not proof.
        if relationship == "conflict" and not check["comparability"]["scope_match"] \
                and not re.search(r"product|process|defect|unit|applicab|scope|condition", check["reason"], re.I):
            raise ChatError("A conflict judgement must reconcile product/process/unit/condition applicability before asserting conflict.", 422)
    severity_label = re.compile(r"\b(?:critical|high)[ -]?(?:severity|risk|priority|impact)\b|\b(?:severity|risk|priority|impact)\s*[:=-]?\s*(?:critical|high)\b", re.I)
    def unsupported_severity(value):
        if isinstance(value, str):
            return bool(severity_label.search(value))
        if isinstance(value, list):
            return any(unsupported_severity(item) for item in value)
        if isinstance(value, dict):
            return any(unsupported_severity(item) for key, item in value.items() if key != "citations")
        return False

    if unsupported_severity(answer):
        raise ChatError("Critical/High severity is not established by the supplied evidence.", 422)
    for document in answer.get("documents", []):
        own = [p for p in context["impact_work"]["pairs"] if p["document_id"] == document["document_id"]]
        if document["assessment"] == "no_direct_conflict_found" and (
            not own or any(p["status"] != "ready" or p.get("context_completeness") != "mapped_section"
                           or checks[p["id"]]["status"] != "checked" for p in own)
        ):
            raise ChatError("Unprocessed or incomplete parent-change pairs cannot clear a downstream document.", 422)
        kept = []
        for impact in document["potential_impacts"]:
            pair = next((p for p in own if p["change_id"] == impact["change_id"]), None)
            if pair is not None and pair["status"] == "ready" and checks[pair["id"]]["status"] == "checked":
                kept.append(impact)
        document["potential_impacts"] = kept
    context["impact_checks_pending"] = deepcopy(checks)
    return {key: value for key, value in answer.items() if key != "pair_checks"}


def finish(context: dict) -> dict:
    work = deepcopy(context["impact_work"])
    checks = context.get("impact_checks_pending", {})
    for pair in work["pairs"]:
        if pair["status"] == "ready" and pair["id"] in checks:
            pair.update(status=checks[pair["id"]]["status"], model_status="response_validated",
                        model_check=checks[pair["id"]])
    work["model_checked_pairs"] = sum(p["status"] == "checked" for p in work["pairs"])
    work["newly_processed_pairs"] = sum(p["model_status"] == "response_validated" for p in work["pairs"])
    work["model_processed_pairs"] = sum(
        p["model_status"] in {"response_validated", "previous_response_validated"} for p in work["pairs"]
    )
    for change in work.get("parent_changes", []):
        change["pair_states"] = dict(Counter(p["status"] for p in work["pairs"] if p["change_id"] == change["id"]))
    return work


def for_model(context: dict) -> dict:
    return {**{key: value for key, value in context.items() if key not in {
        "previous_impact_batches", "impact_batch_results", "impact_batch_runs",
    }}, "impact_work": {
        "requested_pairs": context["impact_work"]["requested_pairs"],
        "states": dict(Counter(p["status"] for p in context["impact_work"]["pairs"])),
        "ready_pairs": [p for p in context["impact_work"]["pairs"] if p["status"] == "ready"],
        "parent_change_scope": {
            "requested": [c["id"] for c in context["impact_work"].get("parent_changes", []) if c["in_scope"]],
            "selected": [c["id"] for c in context["changes"]],
            "note": "parent_changes in the answer describes selected evidence only, not the complete version difference.",
        },
    }}


def _pair_characters(pair: dict) -> int:
    try:
        return int(pair.get("budget", {}).get("pair_characters", 0) or 0)
    except (TypeError, ValueError):
        return 0


def impact_batches(context: dict, policy) -> tuple[list[list[str]], list[dict]]:
    """Partition ready pairs into character-budgeted batches for generation.

    A single document_impact call must stay under the model-generation context
    budget (ImpactPolicy.max_characters); large parents with many ready pairs
    otherwise exceed the endpoint's generation timeout. Ordering favors disposition
    and threshold changes; this is processing priority, not assessed severity.
    """
    max_characters = (policy.get("max_characters") if isinstance(policy, dict) else policy.max_characters)
    ready = [p for p in context["impact_work"]["pairs"] if p["status"] == "ready"]
    changes = {change["id"]: change for change in context.get("changes", [])}
    inventory = context.get("change_inventory", {})
    ordered = sorted(ready, key=lambda p: (
        change_priority(changes[p["change_id"]], inventory) if p.get("change_id") in changes else 3,
        p.get("change_id", ""), p.get("document_id", ""), p.get("id", ""),
    ))
    batches, current, budget, oversized = [], [], 0, []
    for pair in ordered:
        size = _pair_characters(pair)
        if current and (budget + size > max_characters or len(current) >= 2):
            batches.append(current)
            current, budget = [], 0
        if size > max_characters:
            oversized.append({"pair_id": pair["id"], "status": "pending", "reason": "single_pair_budget"})
        else:
            current.append(pair["id"])
            budget += size
    if current:
        batches.append(current)
    return batches, oversized


def _merge_impact_answers(primary: dict, extra: dict) -> dict:
    """Merge a per-batch impact answer into a running aggregate.

    pair_checks/parent_changes/documents are keyed uniquely; summary structures
    and evidence lists are concatenated so every batch's contribution is kept.
    """
    merged = deepcopy(primary)
    for pair_id, check in (extra.get("pair_checks") or {}).items():
        merged.setdefault("pair_checks", {})[pair_id] = deepcopy(check)
    merged.setdefault("parent_changes", [])
    changes_by_id = {c["change_id"]: c for c in merged["parent_changes"]}
    for change in extra.get("parent_changes") or []:
        existing = changes_by_id.get(change.get("change_id"))
        if existing is None:
            changes_by_id[change["change_id"]] = deepcopy(change)
            merged["parent_changes"].append(changes_by_id[change["change_id"]])
        else:
            for field in ("citations", "affected_areas"):
                if change.get(field):
                    existing[field] = list(dict.fromkeys([*(existing.get(field) or []), *change[field]]))
    merged.setdefault("documents", [])
    documents_by_id = {d["document_id"]: d for d in merged["documents"]}
    extra_docs = extra.get("documents") or []
    for document in extra_docs:
        existing = documents_by_id.get(document.get("document_id"))
        if existing is None:
            documents_by_id[document["document_id"]] = deepcopy(document)
            merged["documents"].append(documents_by_id[document["document_id"]])
        else:
            existing["potential_impacts"] = [
                *(existing.get("potential_impacts") or []),
                *(document.get("potential_impacts") or []),
            ]
            existing["relevant_areas"] = [
                *(existing.get("relevant_areas") or []),
                *(document.get("relevant_areas") or []),
            ]
    for document in merged["documents"]:
        if document.get("potential_impacts"):
            seen, unique = set(), []
            for impact in document["potential_impacts"]:
                key = impact.get("change_id")
                if key not in seen:
                    seen.add(key)
                    unique.append(impact)
            document["potential_impacts"] = unique
    def _as_list(value):
        if value is None:
            return []
        return value if isinstance(value, list) else [value]

    merged["summary"] = "\n".join(str(item) for item in
                                  [*_as_list(merged.get("summary")), *_as_list(extra.get("summary"))] if item)
    for field in ("limitations", "follow_up_questions", "recommended_actions", "citations"):
        merged[field] = _as_list(merged.get(field)) + _as_list(extra.get(field))
    return merged


def scoped_impact_context(context: dict, pair_ids: list[str]) -> dict:
    """Return a generation-context limited to one batch of ready pairs.

    The model must only see this batch's pairs and the sources they bind; otherwise
    the evidence bundle for a large parent exceeds one generation's context budget.
    Validation/binding still runs on the full context afterwards.
    """
    scoped = deepcopy(context)
    pairs = scoped.setdefault("impact_work", {}).setdefault("pairs", [])
    id_set = set(pair_ids)
    selected = [p for p in pairs if p["id"] in id_set]
    scoped["impact_work"]["pairs"] = [p for p in selected]
    wanted = set()
    for p in selected:
        wanted.update(p.get("source_ids") or [])
        wanted.update(p.get("parent_source_ids") or [])
        for ids in (p.get("required_parent_sources") or {}).values():
            wanted.update(ids)
    scoped["sources"] = [s for s in context.get("sources", []) if s.get("id") in wanted]
    source_ids = {s["id"] for s in scoped["sources"]}
    doc_ids = {p["document_id"] for p in selected}
    change_ids = {p["change_id"] for p in selected}
    pair_keys = {(p["change_id"], p["document_id"]) for p in selected}
    scoped["changes"] = [c for c in context.get("changes", []) if c["id"] in change_ids]
    scoped["change_evidence"] = [e for e in context.get("change_evidence", [])
                                 if (e["change_id"], e["document_id"]) in pair_keys]
    scoped["documents"] = [d for d in context.get("documents", []) if d["id"] in doc_ids]
    scoped["retrieved_documents"] = [d for d in context.get("retrieved_documents", []) if d["id"] in doc_ids]
    scoped["coverage"] = [
        {**c, "source_ids": [sid for sid in c.get("source_ids", []) if sid in source_ids],
         "pair_states": dict(Counter(p["status"] for p in selected if p["document_id"] == c["document_id"]))}
        for c in context.get("coverage", []) if c["document_id"] in doc_ids
    ]
    scoped["impact_work"]["parent_changes"] = [
        c for c in context["impact_work"].get("parent_changes", []) if c["id"] in change_ids
    ]
    scoped["impact_work"]["requested_pairs"] = len(selected)
    scoped["impact_work"]["ready_pairs"] = len(selected)
    scoped["required_document_ids"] = [d for d in context.get("required_document_ids", []) if d in doc_ids]
    return scoped


def insufficient_answer(context: dict) -> dict:
    reused = context["impact_work"].get("reused_pairs", 0)
    return {
        "title": "Retained impact work; no new model check" if reused else "Impact analysis not established",
        "summary": (f"{reused} validated prior results were reused; no new evidence package is ready. "
                    "Read the preceding answer for its original conclusions and citations. "
                    "Any unfinished pairs remain unestablished.") if reused else
                   "No joint parent/child evidence package is ready. This does not establish absence of impact.",
        "citations": [], "parent_changes": [], "documents": [{
            "document_id": key, "assessment": "insufficient_evidence",
            "overview": "Missing, unprocessed or candidate-free evidence cannot clear this document.",
            "relevant_areas": [], "potential_impacts": [], "conclusion": "Review the pair work ledger and missing evidence.",
            "citations": [],
        } for key in context["required_document_ids"]],
        "recommended_actions": [], "limitations": ["No model pair checks were performed."], "follow_up_questions": [],
    }
