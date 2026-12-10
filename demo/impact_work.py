from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
import re
from typing import Any

from change_inventory import build_inventory, change_priority, change_units_for, unit_query
from comparison_work import _compact_span
from llm import ChatError
from qa_structure import closure
from retrieval import change_query
from storage import source_identity
from structure import build_structure
from vision_pdf import collect_visual_page_images, strip_windchill_furniture


@dataclass(frozen=True)
class ImpactPolicy:
    version: str = "copilot-impact-v3"
    excerpts_per_child: int = 6
    neighbor_radius: int = 1
    max_blocks_per_child: int = 12
    max_characters_per_child: int = 4200
    single_pass_max_children: int = 8
    single_pass_max_characters: int = 56000
    children_per_chunk: int = 6
    max_change_snippet_characters: int = 2400

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version or any(
            isinstance(v, bool) or not isinstance(v, int) or v < 0
            for k, v in asdict(self).items()
            if k != "version"
        ):
            raise ChatError("Invalid impact policy.", 400)


def _is_revision_history_block(text: str) -> bool:
    return bool(
        re.search(
            r"\brevision\s+(?:history|record)|\bdescription\s+of\s+change|\bcurrent\s+revision\b",
            text,
            re.I,
        )
    )


def _doc_label(document: dict) -> str:
    prov = document.get("provenance") or {}
    if prov.get("number") and prov.get("version"):
        return f"{prov['number']} {prov['version']}"
    return document["id"].replace("_", " ", 1)


def _technical_queries(data: dict, changes: list[dict], inventory: dict, question: str) -> list[str]:
    queries: list[str] = []
    for change in changes:
        units = change_units_for(change, inventory)
        unit_texts = [unit_query(u) for u in units if unit_query(u)]
        if unit_texts:
            queries.append(question + "\n" + "\n".join(dict.fromkeys(unit_texts)))
        else:
            queries.append(change_query(data, change))
    return queries[:12]


def context(
    index: Any,
    changes: list[dict],
    children: list[dict],
    question: str,
    policy: ImpactPolicy = ImpactPolicy(),
    *,
    missing_targets: list[dict] | None = None,
    file_resolver: Callable[[dict], Path | None] | None = None,
) -> dict:
    """Assemble a clean, compact parent-diff + downstream-excerpt (+ visual diagram) context for M365 Copilot impact analysis."""
    parents = index.data["parents"]
    all_docs = [parents["old"], parents["new"], *children]
    origins = {source_identity(doc).origin for doc in all_docs}
    if len(origins) != 1:
        raise ChatError("Downstream impact analysis cannot mix documents from different Windchill environments.", 409)

    inventory = build_inventory(changes)
    ordered_changes = sorted(changes, key=lambda ch: change_priority(ch, inventory))

    substantive_changes = []
    parent_change_cards = []
    minor_count = 0
    for change in ordered_changes:
        prio = change_priority(change, inventory)
        cat = change.get("category", "content")
        if cat in {"administrative", "editorial"} or prio == 5:
            minor_count += 1
            continue
        old_pages = {b.get("location_metadata", {}).get("page") for b in change.get("old_blocks", [])}
        new_pages = {b.get("location_metadata", {}).get("page") for b in change.get("new_blocks", [])}
        old_pno = min((p for p in old_pages if isinstance(p, int)), default=None)
        new_pno = min((p for p in new_pages if isinstance(p, int)), default=None)
        cleaned_old = strip_windchill_furniture(change.get("old_text") or "", page_number=old_pno)
        cleaned_new = strip_windchill_furniture(change.get("new_text") or "", page_number=new_pno)
        if cleaned_old == cleaned_new:
            minor_count += 1
            continue
        substantive_changes.append(change)
        if len(parent_change_cards) < 24:
            parent_change_cards.append({
                "title": change.get("title") or "Updated parent requirement",
                "category": cat,
                "operation": change.get("operation", "replace"),
                "before": (
                    _compact_span(cleaned_old, cleaned_new, "old", policy.max_change_snippet_characters)
                    if cleaned_old
                    else "(not present at this location)"
                ),
                "after": (
                    _compact_span(cleaned_old, cleaned_new, "new", policy.max_change_snippet_characters)
                    if cleaned_new
                    else "(removed at this location)"
                ),
            })

    search_queries = _technical_queries(index.data, substantive_changes, inventory, question) if substantive_changes else [question]

    visual_images = collect_visual_page_images(children, file_resolver)
    visual_pages_by_doc: dict[str, list[int]] = {}
    for img_item in visual_images:
        visual_pages_by_doc.setdefault(img_item["document_id"], []).append(img_item["page"])

    missing_list = list(missing_targets if missing_targets is not None else index.data.get("missing_children", []))
    downstream_bundles: list[dict] = []
    collected_sources: list[dict] = []

    for child in children:
        label = _doc_label(child)
        blocks = child.get("blocks") or []
        doc_vis_pages = visual_pages_by_doc.get(child["id"], [])
        if not blocks and not doc_vis_pages:
            downstream_bundles.append({
                "document_id": child["id"],
                "document": label,
                "filename": child["filename"],
                "status": "empty_or_unreadable",
                "excerpts": [],
            })
            continue

        scored_by_id: dict[str, tuple[int, float]] = {}
        for query in search_queries:
            hits = index.task_rank(query, [child], limit=policy.excerpts_per_child)
            for rank_pos, hit in enumerate(hits):
                bid = hit["id"].split("@", 1)[0]
                penalty = 1 if _is_revision_history_block(hit.get("text", "")) else 0
                score = float(hit.get("score", 1.0 / (rank_pos + 1)))
                prev = scored_by_id.get(bid)
                candidate_rank = (-penalty, score)
                if prev is None or candidate_rank > prev:
                    scored_by_id[bid] = candidate_rank

        ordered_seeds = [
            bid
            for bid, _ in sorted(scored_by_id.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True)
        ][: policy.excerpts_per_child]
        if not ordered_seeds and blocks:
            ordered_seeds = [b["id"] for b in blocks[: min(3, len(blocks))]]

        view = build_structure(child) if blocks else None
        passages = closure(
            child,
            ordered_seeds,
            view=view,
            neighbor_radius=policy.neighbor_radius,
            max_blocks=policy.max_blocks_per_child,
            max_characters=policy.max_characters_per_child,
        ) if blocks else []
        collected_sources.extend(passages)
        clean_excerpts = []
        for p in passages:
            pno = (p.get("location_metadata") or {}).get("page")
            cleaned_txt = strip_windchill_furniture(p["text"], page_number=pno if isinstance(pno, int) else None)
            if cleaned_txt:
                clean_excerpts.append({"section": p.get("location", "Body"), "text": cleaned_txt})
        bundle_entry: dict[str, Any] = {
            "document_id": child["id"],
            "document": label,
            "filename": child["filename"],
            "status": "ready",
            "excerpts": clean_excerpts,
        }
        if doc_vis_pages:
            bundle_entry["visual_diagram_pages_attached"] = doc_vis_pages
        downstream_bundles.append(bundle_entry)

    for item in missing_list:
        num = item.get("number", "Unknown")
        ver = item.get("version", "")
        label = f"{num} {ver}".strip()
        downstream_bundles.append({
            "document_id": f"UNAVAILABLE:{num}:{ver}",
            "document": label,
            "filename": label,
            "status": "unavailable",
            "note": item.get("reason", "Primary content could not be downloaded or parsed."),
            "excerpts": [],
        })

    parent_old = parents["old"]
    parent_new = parents["new"]
    impact_context = {
        "parent_document": parent_new.get("provenance", {}).get("number") or parent_new["id"].rsplit("_", 1)[0],
        "old_version": parent_old.get("provenance", {}).get("version") or parent_old["id"],
        "new_version": parent_new.get("provenance", {}).get("version") or parent_new["id"],
        "substantive_change_count": len(substantive_changes),
        "minor_editorial_or_admin_count": minor_count,
        "parent_changes": parent_change_cards,
        "downstream_documents": downstream_bundles,
    }

    return {
        "mode": "impact_analysis",
        "case_id": index.data["case_id"],
        "changes": substantive_changes,
        "documents": [
            {"id": d["id"], "filename": d["filename"], "sha256": d["sha256"], "warnings": d.get("warnings", [])}
            for d in children
        ],
        "required_document_ids": [d["id"] for d in children],
        "retrieved_documents": [
            {"id": p["id"], "filename": p["filename"], "role": p["role"]}
            for p in (parent_old, parent_new, *children)
        ],
        "sources": collected_sources,
        "coverage": [
            {"document_id": b["document_id"], "status": b["status"], "excerpts": len(b["excerpts"])}
            for b in downstream_bundles
        ],
        "missing_references": index.data.get("missing_references", []),
        "retrieval_method": index.retrieval_method + " (Copilot downstream excerpt selection)",
        "impact_policy": asdict(policy),
        "impact_context": impact_context,
        "visual_pages": visual_images,
    }
