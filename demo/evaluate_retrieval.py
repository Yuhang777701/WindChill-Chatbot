from __future__ import annotations

import argparse
import json
from pathlib import Path

from analysis import build
from chat import EvidenceIndex
from llm import ChatError, ModelClient, ModelConfig
from retrieval import HybridEvidenceIndex


DEMO = Path(__file__).resolve().parent
# Source-checked smoke cases, not a human-approved business relevance benchmark.
CASES = [
    ("ST1126-2_AD", "What is the maximum permitted period for a provisional engineering modification?",
     "All temporary changes shall"),
    ("ST1126-2_AD", "Which end date should be used for a short-lived engineering change?",
     "*Effectivity End Date:"),
    ("RQIDC001_AY", "Can a temporary engineering deviation remain active beyond its normal term?",
     "365 days"),
    ("RQIDC001_AY", "May a waiver last a full year?", "365 days"),
    ("RQIDC001_AY", "What is the longest time an exception can remain valid?", "365 days"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare lexical/hybrid seed retrieval on source-checked smoke cases.")
    parser.add_argument("--live", action="store_true", help="Authorize embedding requests to the configured endpoint.")
    args = parser.parse_args()
    if not args.live:
        parser.error("--live is required; this evaluation makes real embedding requests.")
    data = build(DEMO.parent, DEMO)
    lexical = EvidenceIndex(data)
    try:
        client = ModelClient(ModelConfig.load(DEMO / ".env"))
        hybrid = HybridEvidenceIndex(data, client, DEMO / "state" / "embeddings")
        vectors = hybrid.embed_queries([query for _, query, _ in CASES])
        rows = []
        for (document_id, query, phrase), vector in zip(CASES, vectors):
            document = lexical.documents[document_id]
            expected = {block["id"] for block in document["blocks"] if phrase in block["text"]}
            if not expected:
                raise ChatError("An evaluation source clause is missing; re-label the cases for this snapshot.")
            ranked = {
                "lexical": lexical._rank(query, [document], None, 8),
                "hybrid": hybrid.rank(query, [document], vector, 8),
            }
            rows.append({
                "document_id": document_id, "question": query,
                "expected_anchors": sorted(expected),
                **{
                    name: {
                        "anchors": [block["id"] for block in blocks],
                        "hit_at_8": bool(expected & {block["id"] for block in blocks}),
                        "recall_at_8": len(expected & {block["id"] for block in blocks}) / len(expected),
                    }
                    for name, blocks in ranked.items()
                },
            })
        print(json.dumps({
            "case_id": data["case_id"], "model": client.config.embedding_model,
            "metric": "Top-eight seed paragraphs, before neighbor expansion.",
            "limitations": "Small developer-curated smoke set, not human relevance labels, precision, or business correctness.",
            "cases": rows,
            "hit_rate_at_8": {
                name: sum(row[name]["hit_at_8"] for row in rows) / len(rows)
                for name in ("lexical", "hybrid")
            },
        }, ensure_ascii=False, indent=2))
    except ChatError as error:
        parser.exit(1, f"Evaluation failed: {error}\n")


if __name__ == "__main__":
    main()
