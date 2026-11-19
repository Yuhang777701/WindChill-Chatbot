from __future__ import annotations

from dataclasses import asdict, dataclass
import re

from analysis import tokens
from diagnostics import CURRENT, stage
from llm import ChatError
from structure import build_structure, validate_structure


@dataclass(frozen=True)
class QAPolicy:
    version: str = "qa-structure-v2"
    lexical_candidates_per_document: int = 40
    seeds_per_document: int = 8
    fallback_radius: int = 3
    max_characters_per_document: int = 12000
    max_characters: int = 23000
    max_sources: int = 64

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version or any(
            isinstance(v, bool) or not isinstance(v, int) or v < (0 if key == "fallback_radius" else 1)
            for key, v in asdict(self).items() if key != "version"
        ):
            raise ChatError("Invalid structural QA policy limits.", 400)


def original_source(document: dict, block: dict) -> dict:
    return {
        "id": document["id"] + ":" + block["id"], "document_id": document["id"],
        "filename": document["filename"], "role": document["role"], "anchor": block["id"],
        "location": block["location"], "text": block["text"], "sha256": document["sha256"],
        "location_metadata": block.get("location_metadata", {}), "provenance": document.get("provenance", {}),
    }


def closure(document: dict, seed_id: str, view: dict, radius: int = 3, *, compact: bool = False) -> dict:
    validate_structure(view, document)
    positions = {b["id"]: i for i, b in enumerate(document["blocks"])}
    by_id = {b["ref"]["block_id"]: b for b in view["blocks"]}
    seed = by_id[seed_id]
    wanted = {seed_id}
    sections = {s["id"]: s for s in view["sections"]}
    path = seed["section_path"]
    local_radius = min(radius, 1) if compact else radius
    ancestor_complete = True
    for section_id in path:
        wanted.add(sections[section_id]["heading_ref"]["block_id"])
        parent_path = path[:path.index(section_id) + 1]
        direct_parent = [ref["block_id"] for ref in sections[section_id]["block_refs"]
                         if by_id[ref["block_id"]]["section_path"] == parent_path]
        if section_id != path[-1]:
            if not compact and len(direct_parent) <= 16 and sum(
                    len(document["blocks"][positions[key]]["text"]) for key in direct_parent) <= 8000:
                wanted.update(direct_parent)
            else:
                ancestor_complete = False
        wanted.update(ref["block_id"] for ref in sections[section_id]["block_refs"]
                      if by_id[ref["block_id"]]["section_path"] == parent_path and re.search(
                          r"\b(?:except|unless|provided that|only if|must not|shall not)\b|例外|除非|不得",
                          document["blocks"][positions[ref["block_id"]]]["text"], re.I))
    reliable = bool(seed["section_path"])
    if reliable:
        leaf = sections[path[-1]]
        direct = [ref["block_id"] for ref in leaf["block_refs"]
                  if by_id[ref["block_id"]]["section_path"] == path]
        if not compact and len(direct) <= 16 and sum(len(document["blocks"][positions[key]]["text"]) for key in direct) <= 8000:
            wanted.update(direct)
        else:
            position = positions[seed_id]
            wanted.update(key for key in direct if abs(positions[key] - position) <= local_radius)
            # Qualifications remain required even outside a large section's local window.
            wanted.update(key for key in direct if re.search(
                r"\b(?:except|unless|provided that|only if|must not|shall not|definition)\b|"
                r"例外|除非|不得|定义", document["blocks"][positions[key]]["text"], re.I))
            reliable = False
    reliable = reliable and ancestor_complete
    if not reliable and (not compact or not path):
        position = positions[seed_id]
        wanted.update(b["id"] for b in document["blocks"][
            max(0, position - local_radius):position + local_radius + 1])
        if compact:
            wanted.update(b["id"] for b in document["blocks"][
                max(0, position - radius):position + radius + 1] if re.search(
                    r"\b(?:except|unless|provided that|only if|must not|shall not|definition)\b|"
                    r"例外|除非|不得|定义", b["text"], re.I))
    for block_id in list(wanted):
        table = by_id[block_id]["table"]
        if table:
            wanted.update(ref["block_id"] for ref in table["header_refs"])
    unknown_headers = [key for key in wanted if by_id[key]["table"]
                       and by_id[key]["table"]["header_status"] == "unknown"]
    return {"block_ids": sorted(wanted, key=positions.__getitem__),
            "structure_completeness": "mapped_section" if reliable else "unknown_bounded_window",
            "unknown_headers": unknown_headers}


def select(index, documents: list[dict], query: str, policy: QAPolicy = QAPolicy(),
           views: dict[str, dict] | None = None) -> dict:
    from chat import EvidenceIndex
    lexical = index if index.ranker is None else EvidenceIndex(index.data)
    historical = bool(re.search(r"\brevision\b|\bhistory\b|\bapproval\b|\bcontents\b|修订|历史|审批|目录", query, re.I))
    query_tokens = set(tokens(query))
    rows = []
    for document in documents:
        view = views[document["id"]] if views and document["id"] in views else build_structure(document)
        validate_structure(view, document)
        roles = {b["ref"]["block_id"]: b["role"]["value"] for b in view["blocks"]}
        control = lexical._rank(query, [document], None, policy.lexical_candidates_per_document)
        ranked = index.task_rank(query, [document], policy.lexical_candidates_per_document)
        targets = []
        for section in view["sections"]:
            title_tokens = set(tokens(section["title"]))
            if title_tokens & query_tokens and (
                historical or section["role"] not in {"revision_history", "approval_cover", "table_of_contents"}
            ):
                targets.append(section["heading_ref"]["block_id"])
        # Candidate labels provide a window location only, never a reliable section boundary.
        for candidate in view["heading_candidates"]:
            if set(tokens(candidate["label"])) & query_tokens and (
                historical or candidate["role_hint"] not in {"revision_history", "approval_cover", "table_of_contents"}
            ):
                targets.append(candidate["ref"]["block_id"])
        preferred = sorted(ranked, key=lambda b: (
            0 if historical or roles[b["id"]] in {"body", "unknown"} else 1, -b["score"], b["id"],
        ))
        seeds = list(dict.fromkeys([*targets, *[b["id"] for b in preferred]]))[:policy.seeds_per_document]
        with stage("context_expansion"):
            groups = [closure(document, seed, view, policy.fallback_radius) for seed in seeds]
        mandatory_seeds = set(targets[:policy.seeds_per_document] if targets else seeds[:1])
        required = {key for seed, group in zip(seeds, groups) if seed in mandatory_seeds
                    for key in group["block_ids"]}
        rows.append({"document": document, "seeds": seeds, "groups": groups,
                     "required": required, "chosen": set(), "omitted": [],
                     "mandatory_seeds": mandatory_seeds, "admitted_seeds": [], "candidate_omissions": [],
                     "lexical_control": [b["id"] for b in control[:8]],
                     "unselected_heading_targets": list(dict.fromkeys(targets))[policy.seeds_per_document:],
                     "ambiguous_targets": len(targets) > 1})
    remaining = policy.max_characters
    source_count = 0
    for position in range(max((len(row["groups"]) for row in rows), default=0)):
        for row in rows:
            if position >= len(row["groups"]):
                continue
            blocks = {b["id"]: b for b in row["document"]["blocks"]}
            used = sum(len(blocks[key]["text"]) for key in row["chosen"])
            group = row["groups"][position]
            seed = row["seeds"][position]
            additional = set(group["block_ids"]) - row["chosen"]
            size = sum(len(blocks[key]["text"]) for key in additional)
            if size > remaining or used + size > policy.max_characters_per_document \
                    or source_count + len(additional) > policy.max_sources:
                if seed in row["mandatory_seeds"]:
                    row["omitted"].extend({"block_id": key, "reason": "necessary_context_budget"}
                                          for key in additional)
                else:
                    row["candidate_omissions"].append({"seed_id": seed, "reason": "complete_candidate_group_budget",
                                                       "block_ids": group["block_ids"]})
                continue
            row["required"].update(group["block_ids"])
            row["chosen"].update(additional)
            row["admitted_seeds"].append(seed)
            remaining -= size
            source_count += len(additional)
    sources, coverage = [], []
    for row in rows:
        document = row["document"]
        own = [original_source(document, b) for b in document["blocks"] if b["id"] in row["chosen"]]
        missing = sorted(row["required"] - row["chosen"])
        sources.extend(own)
        coverage.append({
            "document_id": document["id"], "status": "no_candidates" if not row["seeds"] else
            "partial" if missing or row["unselected_heading_targets"] else "provisional" if row["candidate_omissions"] or any(
                g["structure_completeness"] != "mapped_section" or g["unknown_headers"] for g in row["groups"]
            ) else "selected",
            "source_ids": [s["id"] for s in own], "total_paragraphs": len(document["blocks"]),
            "retrieved_paragraphs": len(own), "lexical_top8_control": row["lexical_control"],
            "seed_block_ids": row["seeds"], "necessary_context_missing": missing,
            "admitted_seed_block_ids": row["admitted_seeds"],
            "omitted_candidate_groups": row["candidate_omissions"],
            "unselected_heading_targets": row["unselected_heading_targets"],
            "context_units": row["groups"], "multiple_heading_matches": row["ambiguous_targets"],
            "text_review": "Policy context closure, not semantic completeness or answer correctness.",
        })
    if (trace := CURRENT.get()) is not None:
        trace.policy["qa_structure"] = asdict(policy)
        trace.selection.update(seed_blocks=sum(len(r["seeds"]) for r in rows),
                               expanded_blocks=sum(len(r["required"]) for r in rows),
                               omissions={"necessary_context_budget": sum(len(r["required"] - r["chosen"]) for r in rows)})
    return {
        "mode": "document_qa", "case_id": index.data["case_id"],
        "version_source": index.data["scenario"]["version_source"],
        "relationship_source": index.data["scenario"]["relationship_source"],
        "missing_references": index.data["missing_references"], "changes": [], "documents": [],
        "required_document_ids": [], "change_evidence": [], "sources": sources, "coverage": coverage,
        "retrieved_documents": [{"id": d["id"], "filename": d["filename"], "role": d["role"]} for d in documents],
        "retrieval_method": index.retrieval_method + " Versioned structural QA context closure.",
        "qa_policy": asdict(policy),
        "qa_blocked": not documents or any(row["status"] in {"no_candidates", "partial"} for row in coverage),
    }


def insufficient_answer(context: dict) -> dict:
    chinese = context.get("answer_language") == "Chinese"
    return {
        "title": "证据范围不足" if chinese else "Insufficient evidence scope",
        "summary": "必要上下文缺失或超出证据预算，未生成确定性答案。" if chinese else
                   "Necessary context is missing or exceeds the evidence budget. No definitive answer was generated.",
        "citations": [s["id"] for s in context["sources"][:1]], "parent_changes": [], "documents": [],
        "recommended_actions": [], "limitations": [
            row["document_id"] + ": " + row["status"] + "; missing required context blocks: "
            + str(len(row["necessary_context_missing"])) for row in context["coverage"]
        ], "follow_up_questions": [],
    }
