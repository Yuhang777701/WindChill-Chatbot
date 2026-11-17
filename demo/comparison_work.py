from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
import difflib

from llm import ChatError
from structure import build_structure, digest, reference, validate_structure


@dataclass(frozen=True)
class ComparisonPolicy:
    version: str = "comparison-shadow-v1"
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


def batches(context: dict, policy: ComparisonPolicy) -> tuple[list[list[str]], list[dict]]:
    result, current, oversized = [], [], []
    for change in context["changes"]:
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


def interpret(context: dict, client, history: list[dict], question: str, *, policy: ComparisonPolicy,
              previous: dict | None = None) -> tuple[dict, dict, dict]:
    from chat import bind_comparison_sources, validate_comparison
    configuration = getattr(client, "config", None)
    model = getattr(configuration, "model", "unknown")
    key = digest([asdict(policy), context["comparison"], context["changes"],
                  [(s["id"], s["sha256"], digest(s["text"])) for s in context["sources"]], question, model])
    planned, oversized = batches(context, policy)
    previous_batches = previous.get("batches", []) if previous and previous.get("request_key") == key else []
    work = []
    for position, ids in enumerate(planned):
        saved = previous_batches[position] if position < len(previous_batches) else {}
        entry = {"change_ids": ids, "status": "pending", "reason": "one_batch_per_run"}
        if saved.get("status") == "interpreted" and saved.get("change_ids") == ids:
            checked = subset(context, saved["validation_change_ids"])
            validate_comparison(saved["answer"], checked)
            entry = deepcopy(saved)
        work.append(entry)
    secondary = [c["id"] for c in context["changes"] if c["kind"] != "substantive"]
    # Existing group schemas cap one secondary category at forty IDs.
    secondary_counts, included_secondary = Counter(), []
    for change in context["changes"]:
        if change["kind"] != "substantive" and secondary_counts[change["kind"]] < 40:
            included_secondary.append(change["id"])
            secondary_counts[change["kind"]] += 1
    pending = next((entry for entry in work if entry["status"] != "interpreted"), None)
    validation_ids = [*(pending["change_ids"] if pending else []), *included_secondary]
    checked = subset(context, validation_ids)
    answer = None
    if pending:
        try:
            answer = client.complete(checked, history, question)
            answer = bind_comparison_sources(answer, checked)
            validate_comparison(answer, checked)
            pending.update(status="interpreted", answer=deepcopy(answer), validation_change_ids=validation_ids)
            pending.pop("reason", None)
        except ChatError as error:
            pending.update(status="failed", reason="model_or_citation_validation_failed",
                           error_type=type(error).__name__, error_status=error.status)
            answer = None
    if answer is None:
        done = next((entry for entry in reversed(work) if entry["status"] == "interpreted"), None)
        if done:
            checked = subset(context, done["validation_change_ids"])
            answer = deepcopy(done["answer"])
        else:
            checked = subset(context, included_secondary)
            answer = bind_comparison_sources({
                "title": "Computed comparison; interpretation pending",
                "summary": "The deterministic differences are available below. No new model interpretation is asserted.",
                "change_groups": [], "limitations": ["Unprocessed/oversized/failed changes are not explained."],
                "follow_up_questions": [],
            }, checked)
    interpreted_ids = {key for entry in work if entry["status"] == "interpreted" for key in entry["change_ids"]}
    report = {"policy": asdict(policy), "request_key": key, "batches": work, "oversized": oversized,
              "computed_changes": len(context["changes"]), "computed_change_ids": [c["id"] for c in context["changes"]],
              "model_interpreted_ids": sorted(interpreted_ids),
              "pending_ids": [c["id"] for c in context["changes"] if c["kind"] == "substantive" and c["id"] not in interpreted_ids],
              "secondary_raw_not_model_interpreted": secondary,
              "input_scope": "Unique original source text characters per interpretation batch; not a token budget.",
              "run_scope": "At most one new logical completion per run; existing transport compatibility retry remains bounded.",
              "new_logical_calls": 1 if pending else 0,
              "business_quality": "unlabeled"}
    answer = {**answer, "limitations": [*answer["limitations"][:39],
               f"Computed {report['computed_changes']} changes; locally interpreted {len(interpreted_ids)} substantive changes; "
               f"{len(report['pending_ids'])} substantive changes pending. Secondary groups are not model interpretations."]}
    validate_comparison(answer, checked)
    return answer, report, checked
