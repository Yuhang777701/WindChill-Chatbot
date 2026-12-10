from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from diagnostics import stage
from llm import ChatError
from structure import build_structure


@dataclass(frozen=True)
class QAPolicy:
    version: str = "copilot-qa-v3"
    seeds_per_document: int = 5
    neighbor_radius: int = 2
    max_blocks_per_document: int = 18
    max_characters_per_document: int = 12000
    max_total_characters: int = 42000

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version or any(
            isinstance(v, bool) or not isinstance(v, int) or v < 1
            for k, v in asdict(self).items()
            if k != "version"
        ):
            raise ChatError("Invalid QA retrieval policy.", 400)


def original_source(document: dict, block: dict) -> dict:
    return {
        "id": f"{document['id']}:{block['id']}",
        "document_id": document["id"],
        "filename": document["filename"],
        "role": document["role"],
        "anchor": block["id"],
        "location": block.get("location", "Body"),
        "location_metadata": block.get("location_metadata", {}),
        "text": block["text"],
        "sha256": document["sha256"],
        **({"provenance": document["provenance"]} if "provenance" in document else {}),
    }


def closure(
    document: dict,
    seed_ids: list[str],
    *,
    view: dict | None = None,
    neighbor_radius: int = 2,
    max_blocks: int = 18,
    max_characters: int = 12000,
) -> list[dict]:
    """Expand seed blocks with section heading context and nearby paragraphs for coherent reading."""
    if not document.get("blocks") or not seed_ids:
        return []
    blocks = document["blocks"]
    pos_by_id = {b["id"]: idx for idx, b in enumerate(blocks)}
    view = view if view is not None else build_structure(document)
    sections_by_id = {s["id"]: s for s in view.get("sections", [])}
    mapped_by_id = {m["ref"]["block_id"]: m for m in view.get("blocks", [])}

    chosen_indices: list[int] = []
    seen_indices: set[int] = set()
    used_chars = 0

    def try_add(idx: int) -> bool:
        nonlocal used_chars
        if idx in seen_indices or not 0 <= idx < len(blocks):
            return True
        if len(chosen_indices) >= max_blocks:
            return False
        text_len = len(blocks[idx]["text"])
        if chosen_indices and used_chars + text_len > max_characters:
            return False
        seen_indices.add(idx)
        chosen_indices.append(idx)
        used_chars += text_len
        return True

    with stage("context_expansion"):
        for seed_id in seed_ids:
            base_id = seed_id.split("@", 1)[0]
            center = pos_by_id.get(base_id)
            if center is None:
                continue
            mapped = mapped_by_id.get(base_id)
            if mapped:
                for sec_id in mapped.get("section_path", []):
                    sec = sections_by_id.get(sec_id)
                    if sec:
                        h_idx = pos_by_id.get(sec["heading_ref"]["block_id"])
                        if h_idx is not None:
                            try_add(h_idx)
            for offset in range(-neighbor_radius, neighbor_radius + 1):
                try_add(center + offset)

    chosen_indices.sort()
    return [original_source(document, blocks[i]) for i in chosen_indices]


def select(
    index: Any,
    documents: list[dict],
    query: str,
    policy: QAPolicy = QAPolicy(),
) -> dict:
    """Retrieve relevant section-aware passages across target documents for M365 Copilot Q&A."""
    sources: list[dict] = []
    coverage: list[dict] = []
    total_chars = 0

    for doc in documents:
        if not doc.get("blocks"):
            coverage.append({"document_id": doc["id"], "status": "empty", "excerpts": 0})
            continue
        ranked = index.task_rank(query, [doc], limit=policy.seeds_per_document)
        seed_ids = [item["id"] for item in ranked]
        if not seed_ids:
            # Fallback to opening blocks so overview/general questions always have document context
            seed_ids = [b["id"] for b in doc["blocks"][: min(4, len(doc["blocks"]))]]
        remaining_budget = max(2000, policy.max_total_characters - total_chars)
        doc_budget = min(policy.max_characters_per_document, remaining_budget)
        expanded = closure(
            doc,
            seed_ids,
            neighbor_radius=policy.neighbor_radius,
            max_blocks=policy.max_blocks_per_document,
            max_characters=doc_budget,
        )
        sources.extend(expanded)
        total_chars += sum(len(s["text"]) for s in expanded)
        coverage.append({
            "document_id": doc["id"],
            "status": "selected" if expanded else "no_excerpts",
            "excerpts": len(expanded),
        })
        if total_chars >= policy.max_total_characters:
            break

    return {
        "mode": "document_qa",
        "case_id": index.data["case_id"],
        "changes": [],
        "documents": [
            {"id": d["id"], "filename": d["filename"], "sha256": d["sha256"], "warnings": d.get("warnings", [])}
            for d in documents
        ],
        "required_document_ids": [d["id"] for d in documents],
        "retrieved_documents": [
            {"id": d["id"], "filename": d["filename"], "role": d["role"]}
            for d in documents
        ],
        "sources": sources,
        "coverage": coverage,
        "missing_references": index.data.get("missing_references", []),
        "retrieval_method": index.retrieval_method,
        "qa_policy": asdict(policy),
    }
