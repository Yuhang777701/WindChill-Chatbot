from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
import difflib
import re

from change_inventory import DISPOSITION, build_inventory, change_priority
from llm import ChatError, ModelClient
from structure import build_structure, digest, reference, validate_structure


@dataclass(frozen=True)
class ComparisonPolicy:
    version: str = "comparison-body-first-v3"
    changes_per_batch: int = 20
    source_characters_per_batch: int = 18000

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version or any(
            isinstance(v, bool) or not isinstance(v, int) or v < 1
            for v in (self.changes_per_batch, self.source_characters_per_batch)
        ) or self.changes_per_batch > 40:
            raise ChatError("Invalid comparison batch policy.", 400)


def regions(document: dict, view: dict) -> list[dict]:
    validate_structure(view, document)
    sections = {s["id"]: s for s in view["sections"]}
    result = []
    for block, mapped in zip(document["blocks"], view["blocks"]):
        key = mapped["section_path"][-1] if mapped["section_path"] else "unstructured"
        if not result or result[-1]["section_id"] != key:
            path = tuple(" ".join(sections[s]["title"].casefold().split()) for s in mapped["section_path"])
            result.append({"id": key + ":" + str(len(result)), "section_id": key,
                           "path": path or ("__unknown__",), "blocks": []})
        result[-1]["blocks"].append(block)
    for region in result:
        region["text_hash"] = digest([b["text"] for b in region["blocks"]])
    return result


def shadow(old: dict, new: dict, *, old_view: dict | None = None, new_view: dict | None = None) -> dict:
    old_view = old_view if old_view is not None else build_structure(old)
    new_view = new_view if new_view is not None else build_structure(new)
    left, right = regions(old, old_view), regions(new, new_view)
    identity = {"old": old_view["identity"], "new": new_view["identity"]}
    matches, bases, used, ambiguities = {}, {}, set(), []
    for field in ("path", "text_hash"):
        lc = Counter(r[field] for i, r in enumerate(left) if i not in matches)
        rc = Counter(r[field] for i, r in enumerate(right) if i not in used)
        for i, region in enumerate(left):
            if i in matches:
                continue
            possible = [j for j, r in enumerate(right) if j not in used and r[field] == region[field]]
            if lc[region[field]] == rc[region[field]] == 1:
                matches[i] = possible[0]
                bases[i] = "unique_" + field
                used.add(possible[0])
            elif possible:
                ambiguities.append({"old_region": region["id"], "candidate_new_regions": [right[j]["id"] for j in possible],
                                    "basis": field, "status": "ambiguous_not_zipped"})
    events, aligned = [], []
    for i, region in enumerate(left):
        if i not in matches:
            events.append({"operation": "unmatched_old", "old_refs": [reference(b) for b in region["blocks"]], "new_refs": []})
            continue
        j = matches[i]
        other = right[j]
        reordered = any((i - k) * (j - value) < 0 for k, value in matches.items())
        equal = region["text_hash"] == other["text_hash"]
        row = {"old_region": region["id"], "new_region": other["id"],
               "status": "reordered_exact" if equal and reordered else "unchanged" if equal else "changed",
               "order_relation": "inversion_detected" if reordered else "monotonic",
               "old_refs": [reference(b) for b in region["blocks"]], "new_refs": [reference(b) for b in other["blocks"]],
               "alignment_basis": bases[i] if region["section_id"] != "unstructured" else "whole_unknown_region",
               "semantic_alignment": "unlabeled"}
        aligned.append(row)
        if reordered:
            events.append({"operation": "reordered", "old_refs": row["old_refs"], "new_refs": row["new_refs"],
                           "scope": "Relative order inversion; the uniquely moved section is not inferred."})
        if not equal:
            matcher = difflib.SequenceMatcher(a=[b["text"] for b in region["blocks"]],
                                             b=[b["text"] for b in other["blocks"]], autojunk=False)
            for operation, a, b, c, d in matcher.get_opcodes():
                if operation != "equal":
                    events.append({"operation": operation, "old_refs": [reference(x) for x in region["blocks"][a:b]],
                                   "new_refs": [reference(x) for x in other["blocks"][c:d]]})
    for j, region in enumerate(right):
        if j not in used:
            events.append({"operation": "unmatched_new", "old_refs": [], "new_refs": [reference(b) for b in region["blocks"]]})
    old_blocks = {b["id"]: b for b in old["blocks"]}
    new_blocks = {b["id"]: b for b in new["blocks"]}
    removed, inserted = {}, {}
    for event in events:
        if event["old_refs"] and not event["new_refs"]:
            removed.setdefault(digest([old_blocks[r["block_id"]]["text"] for r in event["old_refs"]]), []).append(event)
        if event["new_refs"] and not event["old_refs"]:
            inserted.setdefault(digest([new_blocks[r["block_id"]]["text"] for r in event["new_refs"]]), []).append(event)
    for key in sorted(removed.keys() & inserted.keys()):
        if len(removed[key]) == len(inserted[key]) == 1:
            events.append({"operation": "exact_text_relocation", "old_refs": removed[key][0]["old_refs"],
                           "new_refs": inserted[key][0]["new_refs"],
                           "scope": "Unique exact span text; semantic equivalence and move intent remain unlabeled."})
    for i, event in enumerate(events, 1):
        event["id"] = "SHADOW:" + digest([identity, i, event])[:24]
    return {"policy": "section-alignment-shadow-v1", "old_document_id": old["id"], "new_document_id": new["id"],
            "old_regions": len(left), "new_regions": len(right), "aligned": aligned, "ambiguities": ambiguities,
            "events": events, "identity": identity, "default_diff_replaced": False,
            "xlsx_alignment": "physical_rows_only_no_business_key",
            "quality": "unlabeled", "scope": "Retained text only; no visual/parser completeness guarantee."}


def subset(context: dict, ids: list[str]) -> dict:
    changes = [c for c in context["changes"] if c["id"] in ids]
    wanted = {s for c in changes for side in ("old_sources", "new_sources") for s in c[side]}
    return {**context, "changes": changes, "sources": [s for s in context["sources"] if s["id"] in wanted]}


_SLIDER_DISPOSITION_LIMIT = re.compile(
    r"(?:[<>]=?|[\u2264\u2265])\s*\d+(?:\.\d+)?\s+sliders?\b", re.I
)


def _batch_priority(change: dict) -> tuple[int, int]:
    def limits(text: str) -> Counter:
        return Counter(
            re.sub(r"\s+", "", match[0].lower()).replace("\u2264", "<=").replace("\u2265", ">=").rstrip("s")
            for match in _SLIDER_DISPOSITION_LIMIT.finditer(text)
            if DISPOSITION.search(text[max(0, match.start() - 28):match.end() + 38])
        )

    old, new = (limits(change.get(side, "")) for side in ("old_text", "new_text"))
    changed = (old - new).total() + (new - old).total()
    return -changed, change_priority(change)


def batches(context: dict, policy: ComparisonPolicy) -> tuple[list[list[str]], list[dict]]:
    result, current, oversized = [], [], []
    for change in sorted(context["changes"], key=lambda change: (change["category"], _batch_priority(change))):
        if change["kind"] != "substantive":
            continue
        trial = [*current, change["id"]]
        source_size = sum(len(s["text"]) for s in subset(context, trial)["sources"])
        if current and (len(trial) > policy.changes_per_batch or source_size > policy.source_characters_per_batch):
            result.append(current)
            current, trial = [], [change["id"]]
        if sum(len(s["text"]) for s in subset(context, trial)["sources"]) > policy.source_characters_per_batch:
            oversized.append({"change_id": change["id"], "status": "pending", "reason": "single_hunk_source_budget"})
        else:
            current = trial
    if current:
        result.append(current)
    return result, oversized


def comparison_request_key(context: dict, client, question: str, policy: ComparisonPolicy) -> str:
    configuration = getattr(client, "config", None)
    model = getattr(configuration, "model", "unknown")
    return digest([asdict(policy), context["comparison"], context["changes"],
                   [(s["id"], s["sha256"], digest(s["text"])) for s in context["sources"]], question, model])


def interpret(context: dict, client, history: list[dict], question: str, *, policy: ComparisonPolicy,
              previous: dict | None = None) -> tuple[dict, dict, dict]:
    from chat import bind_comparison_sources, validate_comparison
    key = comparison_request_key(context, client, question, policy)
    full_changes = list(context["changes"])
    inventory = build_inventory(context["changes"])
    deferred = {
        change["id"] for change in context["changes"]
        if change["kind"] == 'substantive' and change_priority(change, inventory) == 5
    }
    deferred_noise = [{
        "change_id": change["id"], "title": change["title"], "category": change["category"],
        "kind": change["kind"], "priority": 5, "reason": 'priority_5_noise_manual_review',
        "note": 'Page furniture / revision-stamp differences retained in the change ledger '
                'but not sent to the model for interpretation; review manually before '
                'treating as resolved.',
        "old_text": change["old_text"], "new_text": change["new_text"],
        "blocks_affected": len(change.get("new_blocks", [])) + len(change.get("old_blocks", [])),
    } for change in context["changes"] if change["id"] in deferred]
    if deferred:
        # Deferred page-furniture differs share no interpretation scope; run the model,
        # batching, synthesis and completion logic only over the remaining changes.
        context = subset(context, [c["id"] for c in context["changes"] if c["id"] not in deferred])
    if type(client) is ModelClient and any(change["kind"] == "substantive" for change in context["changes"]):
        saved = previous if previous and previous.get("request_key") == key else {}
        if saved.get("strategy") == "whole_compact" and saved.get("complete"):
            result = deepcopy(saved["whole_answer"])
            validate_comparison(result, context)
            return result, deepcopy(saved), context
        coverage_repaired = False
        try:
            result = client.complete_comparison(context, question)
            if result is not None:
                result = bind_comparison_sources(result, context)
                validate_comparison(result, context)
        except ChatError as error:
            if error.code != "comparison_coverage_incomplete":
                raise
            corrected = client.complete_comparison(context, question, correction=str(error))
            if corrected is None:
                raise ChatError("The whole-comparison correction exceeded its evidence budget; no complete answer was published.",
                                422, code="comparison_coverage_incomplete") from None
            result = bind_comparison_sources(corrected, context)
            validate_comparison(result, context)
            coverage_repaired = True
        if result is not None:
            report = {"policy": asdict(policy), "request_key": key, "strategy": "whole_compact",
                      "coverage_repaired": coverage_repaired,
                      "whole_answer": deepcopy(result), "batches": [], "oversized": [],
                      "synthesis": {"status": "not_required", "attempts": 0}, "complete": True,
                      "computed_changes": len(full_changes),
                      "computed_change_ids": [change["id"] for change in full_changes],
                      "model_interpreted_ids": [change["id"] for change in context["changes"]
                                                if change["kind"] == "substantive"],
                      "pending_ids": [], "secondary_raw_not_model_interpreted": [change["id"]
                          for change in context["changes"] if change["kind"] != "substantive"],
                      "deferred_noise": deferred_noise,
                      "can_continue": False, "input_scope": "Original changed spans; full source citations bound locally."}
            return result, report, context
    planned, oversized = batches(context, policy)
    previous_batches = previous.get("batches", []) if previous and previous.get("request_key") == key else []
    work = []
    for position, ids in enumerate(planned):
        saved = previous_batches[position] if position < len(previous_batches) else {}
        entry = {"change_ids": ids, "status": "pending", "reason": "one_batch_per_run"}
        if saved.get("change_ids") == ids:
            if saved.get("status") == "interpreted":
                checked = subset(context, saved["validation_change_ids"])
                validate_comparison(saved["answer"], checked)
                entry = deepcopy(saved)
            elif saved.get("status") == "failed":
                entry = deepcopy(saved)
                entry.setdefault("attempts", 1)
        work.append(entry)
    secondary = [c["id"] for c in context["changes"] if c["kind"] != "substantive"]
    # Existing group schemas cap one secondary category at forty IDs.
    secondary_counts, included_secondary = Counter(), []
    for change in context["changes"]:
        if change["kind"] != "substantive" and secondary_counts[change["kind"]] < 40:
            included_secondary.append(change["id"])
            secondary_counts[change["kind"]] += 1
    def next_batch():
        return next((entry for entry in work if entry["status"] == "pending"), None) or next(
            (entry for entry in work if entry["status"] == "failed" and entry["attempts"] < 2), None
        )

    pending = next_batch()
    validation_ids = [*(pending["change_ids"] if pending else []), *included_secondary]
    checked = subset(context, validation_ids)
    answer = None
    if pending:
        pending["attempts"] = pending.get("attempts", 0) + 1
        error_stage = "model_response"
        try:
            answer = client.complete(checked, history, question)
            error_stage = "source_binding"
            answer = bind_comparison_sources(answer, checked)
            error_stage = "comparison_validation"
            validate_comparison(answer, checked)
            pending.update(status="interpreted", answer=deepcopy(answer), validation_change_ids=validation_ids)
            for field in ("reason", "error_type", "error_status", "error_stage", "error_detail"):
                pending.pop(field, None)
        except ChatError as error:
            pending.update(status="failed", reason="model_or_citation_validation_failed",
                           error_type=type(error).__name__, error_status=error.status,
                           error_stage=error_stage, error_detail=str(error)[:500])
            answer = None
    interpreted_ids = {change_id for entry in work if entry["status"] == "interpreted"
                       for change_id in entry["change_ids"]}
    pending_ids = [change["id"] for change in context["changes"]
                   if change["kind"] == "substantive" and change["id"] not in interpreted_ids]
    synthesis = deepcopy(previous.get("synthesis", {})) if previous and previous.get("request_key") == key else {}
    if not synthesis or synthesis.get("status") not in {"pending", "failed", "complete"}:
        synthesis = {"status": "pending", "attempts": 0}
    if synthesis["status"] == "complete":
        validate_comparison(synthesis["answer"], context)
    synthesizing = False
    if not pending and not pending_ids and len(work) > 1 and synthesis["status"] != "complete" \
            and synthesis["attempts"] < 2:
        synthesizing = True
        synthesis["attempts"] += 1
        error_stage = "model_response"
        try:
            change_by_id = {change["id"]: change for change in context["changes"]}
            themes = [{"change_ids": group["change_ids"],
                       "category": change_by_id[group["change_ids"][0]]["category"],
                       "title": group["title"], "before": group["before"], "after": group["after"]}
                      for entry in work if entry["status"] == "interpreted"
                      for group in entry["answer"]["change_groups"] if group["kind"] == "substantive"]
            candidate = client.synthesize_comparison(context, themes, question)
            error_stage = "source_binding"
            candidate = bind_comparison_sources(candidate, context)
            error_stage = "comparison_validation"
            validate_comparison(candidate, context)
            synthesis = {"status": "complete", "attempts": synthesis["attempts"], "answer": deepcopy(candidate)}
        except ChatError as error:
            synthesis.update(status="failed", error_stage=error_stage, error_status=error.status,
                             error_detail=str(error)[:500])
    complete = not pending_ids and (len(work) <= 1 or synthesis["status"] == "complete")
    if complete and len(work) <= 1:
        synthesis = {"status": "not_required", "attempts": 0}
    if complete and len(work) > 1:
        checked = context
        answer = deepcopy(synthesis["answer"])
    elif complete and work:
        checked = subset(context, work[0]["validation_change_ids"])
        answer = deepcopy(work[0]["answer"])
    elif complete:
        checked = context
        answer = bind_comparison_sources({
            "title": "No substantive changes computed",
            "summary": "No substantive differences were computed between the selected revisions. Review the raw differences for editorial, administrative or uncertain entries.",
            "change_groups": [], "limitations": [], "follow_up_questions": [],
        }, checked)
    else:
        checked = subset(context, included_secondary)
        answer = bind_comparison_sources({
            "title": "Comparison in progress",
            "summary": (f"Comparison in progress: {len(interpreted_ids)} of "
                        f"{len(interpreted_ids) + len(pending_ids)} substantive differences interpreted; "
                        + ("final cross-batch synthesis pending." if not pending_ids else
                           f"{len(pending_ids)} not interpreted.")),
            "change_groups": [], "limitations": ["No whole-document conclusion is available until all batches and synthesis pass validation."],
            "follow_up_questions": [],
        }, checked)
    report = {"policy": asdict(policy), "request_key": key, "batches": work, "oversized": oversized,
              "synthesis": synthesis, "complete": complete,
              "computed_changes": len(full_changes), "computed_change_ids": [c["id"] for c in full_changes],
              "model_interpreted_ids": sorted(interpreted_ids), "pending_ids": pending_ids,
              "secondary_raw_not_model_interpreted": secondary,
              "deferred_noise": deferred_noise,
              "can_continue": next_batch() is not None or (
                  not pending_ids and not complete and synthesis["attempts"] < 2),
              "input_scope": "Unique source characters per batch; synthesis uses validated batch themes, not raw documents.",
              "run_scope": "One batch or one final synthesis per request; never a partial whole-document conclusion.",
              "new_logical_calls": 1 if pending or synthesizing else 0,
              "business_quality": "unlabeled"}
    deferred_note = f"; {len(deferred_noise)} page-furniture/revision-stamp differences deferred for manual review" \
        if deferred_noise else ""
    answer = {**answer, "limitations": [*answer["limitations"][:39],
               f"Computed {report['computed_changes']} differences; {len(interpreted_ids)} substantive differences "
               f"interpreted; {len(pending_ids)} substantive differences pending. Secondary groups are raw categories.{deferred_note}"]}
    if complete and len(work) > 1:
        prefix = (f"Comparison complete: all {len(interpreted_ids)} substantive differences were "
                  "interpreted and synthesized across validated batches. ")
        answer["summary"] = prefix + answer["summary"][:800 - len(prefix)]
    elif complete and not work:
        answer["title"] = "Computed comparison; no modeled substantive differences"
        answer["summary"] = "No substantive changes were selected for model interpretation. Check the original differences and unclassified text below."
    validate_comparison(answer, checked)
    return answer, report, checked
