from __future__ import annotations

import argparse
from pathlib import Path

from evaluate_tasks import inventory, retained_input, save_report
from llm import ChatError
from summaries import SummaryPolicy, plan_document


def evaluate(directory: Path, session_id: str, turn_id: str, policy: SummaryPolicy = SummaryPolicy()) -> dict:
    directory = directory.resolve()
    before = inventory(directory)
    data, turn, _ = retained_input(directory, session_id, turn_id)
    all_docs = {d["id"]: d for d in [*data["parents"].values(), *data["children"]]}
    selected = turn["plan"]["document_ids"] or list(all_docs)
    documents = [all_docs[key] for key in selected]
    batch = [plan_document(d, policy) for d in documents]
    metrics = []
    for doc, plan in zip(documents, batch):
        single = plan_document(doc, policy)
        spans = [s for u in plan["units"] for s in u["spans"]]
        for block in doc["blocks"]:
            own = [s for s in spans if s["ref"]["block_id"] == block["id"]]
            cursor = 0
            for span in own:
                if span["ref"]["start"] != cursor:
                    raise ChatError("Summary planned mapping is not contiguous.", 422)
                cursor = span["ref"]["end"]
            if cursor != len(block["text"]) or "".join(s["text"] for s in own) != block["text"]:
                raise ChatError("Summary planned mapping omitted or changed retained text.", 422)
        metrics.append({
            "number": doc["provenance"]["number"], "version": doc["provenance"]["version"],
            "blocks": plan["blocks"], "characters": plan["characters"], "windows": len(plan["units"]),
            "excluded_blocks": plan["excluded_blocks"], "all_characters_mapped": True,
            "batch_and_single_plan_identical": plan == single,
            "generation": "pending", "final_key_content_retention": "unlabeled",
        })
    if before != inventory(directory):
        raise ChatError("Retained inputs changed during summary planning evaluation.", 409)
    return {"schema_version": 1, "task": "summary", "policy": batch[0]["policy"] if batch else {},
            "documents": metrics, "input_integrity": {"status": "unchanged", "files_checked": len(before)},
            "scope": "Planning only. No claims about generated summaries or semantic coverage.",
            "windchill_calls": 0, "model_calls": 0, "embedding_calls": 0,
            "old_summary_control": {"sources": len(turn["sources"]),
                                    "characters": sum(len(s["text"]) for s in turn["sources"])},
            "online_validation": "pending", "business_quality": "unlabeled"}


def main():
    parser = argparse.ArgumentParser(description="Read-only batch/single summary window coverage; no generation.")
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--session", required=True)
    parser.add_argument("--turn", required=True)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    report_path = args.report.resolve()
    if report_path.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ChatError("Save private retained-input evaluation reports outside Git.", 400)
    save_report(evaluate(args.directory, args.session, args.turn), args.report, args.directory)


if __name__ == "__main__":
    main()
