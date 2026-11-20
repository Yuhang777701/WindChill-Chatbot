from __future__ import annotations

import difflib
import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from documents import extract
from diagnostics import observed
from content import extract_document
from storage import DocumentStore

STOP = set(
    "the and for are this that with from will shall have has was were been "
    "not can may must into other their these those all any each its per "
    "when then than which who how use used using new old also only within "
    "document documents change changes ecn ecr".split()
)


def tokens(text: str) -> list[str]:
    return [
        word for word in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
        if word not in STOP and (len(word) > 2 or word.isdigit())
    ]


def word_diff(old: str, new: str) -> dict[str, list[dict[str, str]]]:
    before = re.findall(r"\s+|[^\s]+", old)
    after = re.findall(r"\s+|[^\s]+", new)
    result: dict[str, list[dict[str, str]]] = {"old": [], "new": []}
    for tag, i, j, k, l in difflib.SequenceMatcher(
        None, before, after, autojunk=False
    ).get_opcodes():
        if i != j:
            result["old"].append({
                "kind": "equal" if tag == "equal" else "delete",
                "text": "".join(before[i:j]),
            })
        if k != l:
            result["new"].append({
                "kind": "equal" if tag == "equal" else "insert",
                "text": "".join(after[k:l]),
            })
    return result


def _approval_revision_change(old: str, new: str) -> bool:
    """Detect an actual approval/signature or revision-history table update by content.

    The classifier intentionally does not rely on a raw block offset, because the
    same physical change can sit at a different index depending on extraction.
    """
    text = f"{old}\n{new}"
    role = re.compile(
        r"\bAppro(?:val|er|ved)?\s+by\b[^\n]*\b(?:Engineer|Director|Manager|Supervisor|"
        r"Officer|Owner|Analyst|Specialist|Lead|Coordinator|Reviewer|Approver|Signatory)\b|"
        r"\b(?:Engineering|Process|PDG|Quality|QA)\s+(?:Engineer|Director|Manager|"
        r"Supervisor|Owner|Analyst|Specialist|Lead|Coordinator|Reviewer|Approver)\b|"
        r"\b(?:Sr\.?\s+)?(?:Engineering\s+)?(?:Director|Manager|Supervisor|Officer|"
        r"Chief\s+Engineer|Team\s+Lead|Engineer)\b", re.I)
    approval_heading = re.compile(
        r"\bAppro(?:val|er|ved)?\s+by\b|"
        r"\b(?:Sign-?off|Revision\s+[Hh]istory|Document\s+[Cc]ontrol|Approval\s+[Ss]heet|"
        r"Review(?:ed|er)?\s+Dates?)\b", re.I)
    revision_row = re.compile(
        r"\b(?:AC|AD|AE|AF|AR|AS)\b[^\n]*\n?\s*"
        r"\b(?:ECN|Workflow|Approvers?|Update\s+\w+|Add\s+\w+|removed\s+\w+|Edit\w*)\b", re.I)
    return bool(role.search(text) or approval_heading.search(text) or revision_row.search(text))


def categorize(old: str, new: str, offset: int) -> tuple[str, str, str]:
    if re.sub(r"\W", "", old).lower() == re.sub(r"\W", "", new).lower():
        return "editorial", "Punctuation, spacing or spelling", "Text-level editorial classification; verify manually."
    if "9.5 Resolve ECN" in new:
        return "editorial", "Table of contents page number", "Not classified as a process requirement change."
    if "D2000034046" in new and "PRE-DRAFT" in new:
        return "reference", "Two work instruction references added", "Obtain the referenced instructions to establish exceptions and applicability."
    if "All temporary changes shall" in new:
        return "requirement", "Temporary ECN: Cloud System exception", "Do not apply the 60-day limit unconditionally to every scope."
    if "*Days Duration:" in new:
        return "requirement", "Days Duration: Cloud System exception", "Review downstream default duration, limits and applicability."
    if "*Effectivity End Date:" in new:
        return "requirement", "End date: maximum allowable period", "Distinguish default values, allowable limits and actual configuration."
    if "For Temporary changes the EC Admin" in new:
        return "requirement", "Admin verification: selected duration", "Fixed 60-day wording is replaced with the selected duration."
    if "Review the Factory CRB members" in new:
        return "requirement", "Factory DA / CRB: Cloud System exception", "Review factory process applicability and responsibilities."
    if "ECR" in old and "ECN" in new:
        return "terminology", "Relationship operation: ECR to ECN", "Check the same operation context; do not globally replace every ECR."
    if _approval_revision_change(old, new):
        return "approval", "Approval / signature or revision-history update", "Document-control page text update; verify approver and revision records. Not a new body requirement."
    return "unclassified", "Other text change: manual classification", "May include shape text or extraction differences; not automatically a requirement change."


VERIFIED_PARENT_HASHES = (
    "7a012bd5989d6f5d92310cc402eeb61029dfa175c044c6149675d119aede9651",
    "1a4a426e372a0fda08ce7c74d16ff433593bd3b71e6c1485d1e6bd18a6e68c7a",
)


def verified_parent_sample(old: dict, new: dict) -> bool:
    return all(
        source.get("number") == "ST1126-2"
        and source.get("revision") == revision
        and source.get("sha256") == digest
        for source, revision, digest in zip((old, new), ("AC", "AD"), VERIFIED_PARENT_HASHES)
    )


@observed("diff")
def compare(old: dict, new: dict, *, generic: bool = False) -> list[dict]:
    before, after = old["blocks"], new["blocks"]
    changes = []
    if old.get("format") == new.get("format") == ".xlsx":
        def row_key(block: dict) -> tuple[str, int]:
            location = block["location_metadata"]
            return location["sheet"], location["row"]

        old_rows = {row_key(block): index for index, block in enumerate(before)}
        new_rows = {row_key(block): index for index, block in enumerate(after)}
        opcodes = []
        for key in dict.fromkeys([*old_rows, *new_rows]):
            i, k = old_rows.get(key), new_rows.get(key)
            if i is not None and k is not None and before[i]["text"] == after[k]["text"]:
                continue
            tag = "insert" if i is None else "delete" if k is None else "replace"
            opcodes.append((tag, i or 0, i + 1 if i is not None else 0, k or 0, k + 1 if k is not None else 0))
    else:
        opcodes = difflib.SequenceMatcher(
            None, [b["text"] for b in before], [b["text"] for b in after], autojunk=False
        ).get_opcodes()
    for tag, i, j, k, l in opcodes:
        if tag == "equal":
            continue
        old_text = "\n".join(b["text"] for b in before[i:j])
        new_text = "\n".join(b["text"] for b in after[k:l])
        if generic:
            editorial = re.sub(r"\W", "", old_text).lower() == re.sub(r"\W", "", new_text).lower()
            category = "editorial" if editorial else "content"
            title = "Formatting / punctuation change" if editorial else "Extracted text change"
            action = "Verify the original text and business significance; no case-specific requirement classification was applied."
        else:
            category, title, action = categorize(old_text, new_text, i)
        changes.append({
            "id": f"CHG-{len(changes) + 1:02d}", "operation": tag,
            "category": category, "title": title, "action": action,
            "old_blocks": before[i:j], "new_blocks": after[k:l],
            "old_text": old_text, "new_text": new_text,
            "diff": word_diff(old_text, new_text),
        })
    return changes


def query_for(change: dict) -> list[str]:
    text = change["new_text"] + " " + change["old_text"]
    if change["category"] == "content":
        return tokens(text)
    if change["category"] == "requirement":
        extra = "temporary effectivity duration calendar maximum default deviation"
        if "CRB" in text:
            extra += " factory analyst crb"
        return tokens(extra)
    if change["category"] == "reference":
        return tokens("D2000034047 D2000034046 temporary pre-draft")
    if change["category"] == "terminology":
        return tokens("relationships reference parts related relationship")
    return []


def rank_evidence(query: list[str], document: dict, corpus: list[dict]) -> list[dict]:
    if not query:
        return []
    terms = set(query)
    counts = Counter(term for block in corpus for term in set(tokens(block["text"])))
    size = len(corpus)
    results = []
    for block in document["blocks"]:
        frequency = Counter(tokens(block["text"]))
        hits = sorted(terms & frequency.keys())
        if not hits:
            continue
        score = sum(
            (math.log(1 + (size + 1) / (counts[term] + 1)))
            * (frequency[term] / (frequency[term] + 0.6 + len(frequency) / 160))
            for term in hits
        )
        if len(hits) < 2 and not any(
            term.startswith("d2000") or term == "effectivity" for term in hits
        ):
            continue
        if len(block["text"]) > 1800:
            score *= 0.6
        results.append({**block, "score": round(score, 3), "matched_terms": hits})
    return sorted(results, key=lambda item: (-item["score"], item["id"]))[:3]


def scope_note(change: dict) -> str:
    if change["category"] == "terminology":
        return "Relationship/reference terms matched. Check the same operation context; do not replace all ECR occurrences with ECN."
    if change["category"] == "reference":
        return "Newly referenced instructions were not supplied. Matching temporary or pre-draft wording does not establish that a reference must be added."
    return "Topic candidate only. Verify product/factory scope, the Cloud System exception, ECN versus PCA, and effective applicability before judging a conflict."


def make_insights(changes: list[dict], children: list[dict]) -> list[dict]:
    insights = []
    parent_change = next(
        (change for change in changes if "All temporary changes shall" in change["new_text"]),
        None,
    )
    child = next((doc for doc in children if doc["id"] == "RQIDC001_AV"), None)
    if parent_change and child:
        evidence = next(
            (block for block in child["blocks"]
                 if "90 days" in block["text"] and "60 days" in block["text"] and "ECN" in block["text"]),
            None,
        )
        if evidence:
            insights.append({
                    "title": "Review priority: DA maximum life (90 days PCA / 60 days ECN) versus parent temporary-change rule",
                "change_id": parent_change["id"], "document_id": child["id"],
                "block_id": evidence["id"],
                    "text": "The child fixes the DA maximum life at 90 days for PCA and 60 days for ECN. "
                            "Applicability of the parent temporary-change rule (including any exception) to "
                            "that stated life is not established. This is not a confirmed conflict and does not "
                            "justify changing the child's limits. Confirm scope with the process owner before treating it as a conflict.",
                "source": "Case-specific review hint verified against source text; not a live model assessment.",
            })
    return insights


def build(
    root: Path, demo_dir: Path, *, extracted: dict[str, dict] | None = None,
    document_store: DocumentStore | None = None,
    scenario: dict | None = None,
) -> dict[str, Any]:
    # ``scenario`` may be supplied directly (e.g. library-discovered via
    # library_discovery.to_scenario). When omitted we fall back to the on-disk
    # scenario.json for backward compatibility with existing callers/tests.
    scenario = scenario if scenario is not None else json.loads(
        (demo_dir / "scenario.json").read_text(encoding="utf-8"))
    case_dir = scenario.get("case_dir")
    parent_dir = root / "test_documents" / case_dir if case_dir else root / "parent_document"
    child_dir = parent_dir / "children" if case_dir else root / "child_document"

    def document(folder: Path, name: str, role: str) -> dict:
        if extracted is not None and name in extracted:
            return extracted[name]
        if document_store is not None:
            return extract_document(folder / name, role, document_store)
        return extract(folder / name, role)

    old = document(parent_dir, scenario["parent_old"], "parent_old")
    new = document(parent_dir, scenario["parent_new"], "parent_new")
    children = [
        document(child_dir, name, "child")
        for name in scenario["children"]
    ]
    for doc in [old, new, *children]:
        if doc["filename"] in scenario.get("wrs_sources", {}):
            doc["provenance"] = scenario["wrs_sources"][doc["filename"]]
    generic = scenario.get("analysis_profile") == "generic"
    changes = compare(old, new, generic=generic)
    corpus = [block for doc in children for block in doc["blocks"]]
    pairs = []
    for change in changes:
        for child in children:
            candidates = rank_evidence(query_for(change), child, corpus)
            searchable = change["category"] in {"requirement", "reference", "terminology", "content"}
            pairs.append({
                "id": f"{change['id']}::{child['id']}",
                "change_id": change["id"], "document_id": child["id"],
                "status": "candidate" if candidates else "no_match" if searchable else "manual",
                "evidence": candidates, "note": scope_note(change) if searchable
                else "Editorial, approval or unclassified change retained for manual review; no automatic business impact conclusion.",
            })
    supplied_ids = {doc["id"].rsplit("_", 1)[0].upper() for doc in [old, new, *children]}
    missing = [
        ref for ref in scenario["required_references"] if ref.upper() not in supplied_ids
        and any(ref in block["text"] for block in new["blocks"])
    ]
    identity = "|".join(doc["sha256"] for doc in [old, new, *children])
    identity += json.dumps(scenario, sort_keys=True, ensure_ascii=False)
    case_id = hashlib.sha256(("offline-impact-v1|" + identity).encode()).hexdigest()[:20]
    try:
        from change_inventory import build_inventory
        change_inventory = build_inventory(changes)
    except Exception:
        # The inventory is additive diagnostic metadata; a parse/version mismatch
        # must not fail the case build. The raw `changes` remain authoritative.
        change_inventory = {
            "policy": "change-inventory-v1", "per_change": [], "summary": {
                "raw_changes": len(changes), "raw_changes_with_technical_unit": 0,
                "derived_units": 0, "technical_units": 0,
                "counts": {"analyzed": 0, "not_analyzed": 0, "unresolvable": 0, "noise": 0},
            },
            "limitations": ["Change inventory failed to build; derived units unavailable."],
        }
    return {
        "schema_version": 1, "case_id": case_id, "scenario": scenario,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "method": "Local paragraph diff and lexical evidence retrieval. Chat adds model-assisted interpretation; citations and coverage remain explicit.",
        "parents": {"old": old, "new": new}, "children": children,
        "changes": changes, "pairs": pairs, "missing_references": missing,
        "change_inventory": change_inventory,
        "insights": [] if generic or scenario.get("analysis_profile") == "verified_st1126_ac_ad" else make_insights(changes, children),
    }
