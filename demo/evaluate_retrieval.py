from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import time

from chat import EvidenceIndex
from fixture_case import build as build_historical_case
from llm import ChatError, ModelClient, ModelConfig
from retrieval import HybridEvidenceIndex, SEMANTIC_FLOOR
from storage import SQLiteStore, source_identity
from state_config import state_directory


DEMO = Path(__file__).resolve().parent
DEFAULT_CASES = DEMO / "evaluation" / "smoke_cases.json"
CUTOFFS = (1, 3, 5, 10)
MODES = ("lexical", "semantic", "hybrid")


def load_cases(path: Path) -> dict:
    try:
        definition = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ChatError(f"Evaluation cases could not be read: {error}", 400) from error
    if not isinstance(definition, dict) or definition.get("schema_version") != 1 or not definition.get("cases"):
        raise ChatError("Evaluation requires schema_version=1 and a nonempty cases array.", 400)
    if not isinstance(definition["cases"], list):
        raise ChatError("Evaluation cases must be an array.", 400)
    seen = set()
    for case in definition["cases"]:
        if (
            not isinstance(case, dict) or not isinstance(case.get("id"), str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]+", case["id"]) or case["id"] in seen
        ):
            raise ChatError("Evaluation case IDs must be unique nonempty identifiers.", 400)
        seen.add(case["id"])
        if case.get("task") not in {"qa_smoke", "impact"}:
            raise ChatError(f"{case['id']}: task must be qa_smoke or impact.", 400)
        if not isinstance(case.get("query"), str) or not 0 < len(case["query"].strip()) <= 6000:
            raise ChatError(f"{case['id']}: supply a nonempty retrieval query of at most 6,000 characters.", 400)
        if not isinstance(case.get("target_document_id"), str) or not case["target_document_id"]:
            raise ChatError(f"{case['id']}: target_document_id is required.", 400)
        digest = case.get("source_sha256")
        if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ChatError(f"{case['id']}: source_sha256 must be a lowercase SHA-256 digest.", 400)
        label = case.get("expected_impact_label")
        if label is not None and (not isinstance(label, str) or not label.strip()):
            raise ChatError(f"{case['id']}: expected_impact_label must be a nonempty string or null.", 400)
        parent, change, child = case.get("parent"), case.get("parent_change"), case.get("child")
        if case["task"] == "impact" and not all((parent, change, child)):
            raise ChatError(f"{case['id']}: impact cases need parent versions, change and child.", 400)
        if parent is not None and (
            not isinstance(parent, dict) or not all(isinstance(parent.get(key), str) and parent[key]
                                                    for key in ("number", "old_version", "new_version"))
            or parent["old_version"] == parent["new_version"]
        ):
            raise ChatError(f"{case['id']}: parent needs distinct before/after versions.", 400)
        if change is not None and (
            not isinstance(change, dict)
            or not any(isinstance(change.get(key), str) and change[key].strip() for key in ("text", "change_id"))
        ):
            raise ChatError(f"{case['id']}: parent_change needs text or change_id.", 400)
        if child is not None and (
            not isinstance(child, dict) or not all(isinstance(child.get(key), str) and child[key]
                                                  for key in ("number", "version"))
        ):
            raise ChatError(f"{case['id']}: child needs number and version.", 400)
        expected = case.get("expected")
        if not isinstance(expected, dict):
            raise ChatError(f"{case['id']}: expected evidence labels are required.", 400)
        ids, locations = expected.get("block_ids", []), expected.get("locations", [])
        if (
            not isinstance(ids, list) or not all(isinstance(key, str) and key for key in ids)
            or len(ids) != len(set(ids)) or not isinstance(locations, list) or not (ids or locations)
        ):
            raise ChatError(f"{case['id']}: expected needs unique block_ids or location labels.", 400)
        for location in locations:
            if (
                not isinstance(location, dict) or not location
                or set(location) - {"sheet", "row", "page", "section", "location_contains"}
                or any(not isinstance(value, str) or not value for key, value in location.items()
                       if key in {"sheet", "section", "location_contains"})
                or any(isinstance(value, bool) or not isinstance(value, int) or value < 1
                       for key, value in location.items() if key in {"row", "page"})
            ):
                raise ChatError(f"{case['id']}: invalid expected page/sheet/row/section location.", 400)
    return definition


def expected_blocks(case: dict, document: dict) -> set[str]:
    if case.get("source_sha256") and case["source_sha256"] != document["sha256"]:
        raise ChatError(f"{case['id']}: source hash changed; do not silently reuse relevance labels.", 422)
    child = case.get("child")
    if child:
        identity = source_identity(document)
        if (identity.number, identity.version) != (child["number"], child["version"]):
            raise ChatError(f"{case['id']}: child number/version does not match the target snapshot.", 422)
    expected = set(case["expected"].get("block_ids", []))
    for location in case["expected"].get("locations", []):
        matching = {
            block["id"] for block in document["blocks"]
            if all(
                value in block["location"] if key == "location_contains"
                else block.get("location_metadata", {}).get(key) == value
                for key, value in location.items()
            )
        }
        if not matching:
            raise ChatError(f"{case['id']}: an expected location is absent from the source snapshot.", 422)
        expected.update(matching)
    available = {block["id"] for block in document["blocks"]}
    if not expected or not expected.issubset(available):
        raise ChatError(f"{case['id']}: expected blocks are missing; review the exact snapshot and labels.", 422)
    return expected


def metrics(ranked: list[str], expected: set[str]) -> dict:
    if not expected or len(ranked) != len(set(ranked)):
        raise ChatError("Metrics require nonempty relevance labels and unique ranked block IDs.", 400)
    reciprocal = next((1 / rank for rank, key in enumerate(ranked, 1) if key in expected), 0.0)
    return {
        "recall_at": {str(k): len(set(ranked[:k]) & expected) / len(expected) for k in CUTOFFS},
        "reciprocal_rank": reciprocal,
        "false_positives_at": {str(k): [key for key in ranked[:k] if key not in expected] for k in CUTOFFS},
        "missed_at": {str(k): sorted(expected - set(ranked[:k])) for k in CUTOFFS},
        "ranked_block_ids": ranked[:10],
        "first_relevant_rank": next((rank for rank, key in enumerate(ranked, 1) if key in expected), None),
        "eligible_candidates": len(ranked),
    }


def semantic_rank(index: HybridEvidenceIndex, document: dict, query_vector: list[float]) -> list[str]:
    if (
        len(query_vector) != index.dimensions or not all(math.isfinite(value) for value in query_vector)
        or not any(query_vector)
    ):
        raise ChatError("Evaluation query vector has invalid dimensions or values.", 422)
    ranked = []
    for block in document["blocks"]:
        key = document["id"] + ":" + block["id"]
        vector = index.vectors[index.position_by_key[key]]
        similarity = sum(left * right for left, right in zip(query_vector, vector))
        if similarity >= SEMANTIC_FLOOR:
            ranked.append((similarity, key, block["id"]))
    return [identity for _, _, identity in sorted(ranked, key=lambda row: (-row[0], row[1]))]


def evaluate(
    data: dict, definition: dict, modes: list[str], hybrid: HybridEvidenceIndex | None = None,
    query_vectors: list[list[float]] | None = None,
) -> dict:
    if not definition.get("cases"):
        raise ChatError("Evaluation requires nonempty cases.", 400)
    if not modes or set(modes) - set(MODES) or len(modes) != len(set(modes)):
        raise ChatError("Choose distinct supported evaluation modes.", 400)
    if set(modes) & {"semantic", "hybrid"} and (
        hybrid is None or query_vectors is None or len(query_vectors) != len(definition["cases"])
    ):
        raise ChatError("Semantic/hybrid evaluation requires one real or explicit test query vector per case.", 400)
    lexical = EvidenceIndex(data)
    rows = []
    for position, case in enumerate(definition["cases"]):
        started = time.monotonic()
        document = lexical.documents.get(case["target_document_id"])
        if document is None:
            raise ChatError(f"{case['id']}: target document is not in this corpus.", 422)
        expected = expected_blocks(case, document)
        parent = case.get("parent")
        if parent:
            for role, version in (("old", "old_version"), ("new", "new_version")):
                parent_document = data["parents"].get(role)
                identity = source_identity(parent_document) if parent_document else None
                if identity is None or (identity.number, identity.version) != (parent["number"], parent[version]):
                    raise ChatError(f"{case['id']}: parent versions do not match the corpus.", 422)
        change_id = (case.get("parent_change") or {}).get("change_id")
        if change_id and not any(change["id"] == change_id for change in data["changes"]):
            raise ChatError(f"{case['id']}: parent change ID is not in this corpus.", 422)
        ranked = {}
        if "lexical" in modes:
            ranked["lexical"] = [block["id"] for block in lexical._rank(
                case["query"], [document], None, len(document["blocks"]),
            )]
        if hybrid is not None and query_vectors is not None:
            vector = query_vectors[position]
            if (
                len(vector) != hybrid.dimensions or not all(math.isfinite(value) for value in vector)
                or not any(vector)
            ):
                raise ChatError(f"{case['id']}: query vector has invalid dimensions or values.", 422)
            if "semantic" in modes:
                ranked["semantic"] = semantic_rank(hybrid, document, vector)
            if "hybrid" in modes:
                ranked["hybrid"] = [block["id"] for block in hybrid.rank(
                    case["query"], [document], vector, len(document["blocks"]),
                )]
        rows.append({
            "id": case["id"], "task": case["task"], "query": case["query"],
            "parent": case.get("parent"), "parent_change": case.get("parent_change"),
            "child": case.get("child"), "target_document_id": document["id"],
            "source_sha256": document["sha256"], "expected_block_ids": sorted(expected),
            "expected_impact_label": case.get("expected_impact_label"),
            "modes": {mode: metrics(ranked[mode], expected) for mode in modes},
            "duration_ms": round((time.monotonic() - started) * 1000, 3),
        })
    count = len(rows)
    aggregates = {
        mode: {
            "recall_at": {str(k): sum(row["modes"][mode]["recall_at"][str(k)] for row in rows) / count for k in CUTOFFS},
            "mrr": sum(row["modes"][mode]["reciprocal_rank"] for row in rows) / count,
            "false_positive_counts_at": {
                str(k): sum(len(row["modes"][mode]["false_positives_at"][str(k)]) for row in rows) for k in CUTOFFS
            },
            "cases_missing_at_10": [row["id"] for row in rows if row["modes"][mode]["missed_at"]["10"]],
        } for mode in modes
    }
    return {
        "schema_version": 1, "status": "complete", "corpus_case_id": data["case_id"],
        "case_count": count, "source": definition.get("source", ""),
        "label_quality": definition.get("label_quality", ""),
        "metric_scope": "Seed blocks before neighbor expansion/generation; MRR over all eligible ranked candidates.",
        "limitations": [
            "False positives mean retrieved blocks outside the supplied labels; incomplete smoke labels do not establish true business precision.",
            "This is retrieval evaluation, not routing, generated-answer accuracy or predicted impact-label scoring.",
            "Historical N/AY evidence is not current M/AV evidence. Process-owner relevance labels are still needed.",
        ],
        "aggregates": aggregates, "cases": rows,
    }


def save_report(report: dict, directory: Path) -> Path:
    if not isinstance(report["corpus_case_id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", report["corpus_case_id"]):
        raise ChatError("Report corpus_case_id must be a nonempty filename-safe identifier.", 400)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    path = directory / (stamp + "-" + report["corpus_case_id"] + ".json")
    with path.open("x", encoding="utf-8") as output:
        json.dump({**report, "generated_at": datetime.now(timezone.utc).isoformat()}, output, ensure_ascii=False, indent=2)
        output.write("\n")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate unchanged lexical, semantic and hybrid seed retrieval.")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--snapshot", type=Path, help="Explicit retained case JSON; otherwise use the historical test case.")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--live", action="store_true", help="Authorize embedding requests to the configured endpoint.")
    args = parser.parse_args()
    if not args.live and set(args.modes) & {"semantic", "hybrid"}:
        parser.error("--live is required for semantic/hybrid query embeddings; use --modes lexical for an offline run.")
    started = time.monotonic()
    try:
        directory = state_directory()
        definition = load_cases(args.cases)
        data = json.loads(args.snapshot.read_text(encoding="utf-8")) if args.snapshot else build_historical_case(DEMO.parent, DEMO)
        hybrid = None
        vectors = None
        model = None
        if set(args.modes) & {"semantic", "hybrid"}:
            client = ModelClient(ModelConfig.load(DEMO / ".env"))
            hybrid = HybridEvidenceIndex(
                data, client, directory / "embeddings",
                vector_store=SQLiteStore(directory / "content.sqlite3"),
            )
            vectors = hybrid.embed_queries([case["query"] for case in definition["cases"]])
            model = {"endpoint": client.config.base_url, "name": client.config.embedding_model,
                     "dimensions": client.config.embedding_dimensions}
        report = evaluate(data, definition, args.modes, hybrid, vectors)
        report.update(
            embedding=model, case_definition_sha256=hashlib.sha256(args.cases.read_bytes()).hexdigest(),
            total_duration_ms=round((time.monotonic() - started) * 1000, 3),
            retrieval_configuration={"semantic_floor": SEMANTIC_FLOOR, "fusion": "unchanged production rank method"},
        )
        path = save_report(report, args.output_dir if args.output_dir is not None else directory / "evaluations")
        print(json.dumps({"report": str(path), "case_count": report["case_count"],
                          "aggregates": report["aggregates"]}, ensure_ascii=False, indent=2))
    except (ChatError, OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Evaluation failed: {error}\nNo missing mode was reported as a successful baseline.\n")


if __name__ == "__main__":
    main()
