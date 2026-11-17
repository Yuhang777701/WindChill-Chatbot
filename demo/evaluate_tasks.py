from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from chat import EvidenceIndex
from diagnostics import capture, redact
from llm import ChatError


QUALITY_FIELDS = {
    "summary": ("topic_coverage", "factual_support", "conditions", "body_history_separation", "usefulness"),
    "qa": ("correctness", "completeness", "conditions", "citation_support", "appropriate_abstention"),
    "comparison": ("alignment", "change_coverage", "interpretation"),
    "impact": ("decision_correctness", "critical_misses", "dual_evidence_support", "actionability"),
}


def task_case(identity: str, task: str, source: dict) -> dict:
    if not isinstance(task, str) or task not in QUALITY_FIELDS:
        raise ChatError("Task evaluation supports summary, qa, comparison and impact only.", 400)
    return {
        "schema_version": 1, "id": identity, "task": task, "input": source,
        "quality_labels": {name: {"status": "unlabeled"} for name in QUALITY_FIELDS[task]},
    }


def validate_case(case: dict) -> None:
    if (
        not isinstance(case, dict) or case.get("schema_version") != 1
        or not isinstance(case.get("task"), str) or case["task"] not in QUALITY_FIELDS
        or not isinstance(case.get("id"), str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", case["id"])
        or not isinstance(case.get("input"), dict)
    ):
        raise ChatError("Invalid task evaluation case.", 400)
    labels = case.get("quality_labels")
    if not isinstance(labels, dict) or set(labels) != set(QUALITY_FIELDS[case["task"]]):
        raise ChatError("Task evaluation requires an explicit label status for each quality field.", 400)
    for label in labels.values():
        if (not isinstance(label, dict) or not isinstance(label.get("status"), str)
                or label["status"] not in {"unlabeled", "labeled"}):
            raise ChatError("Quality labels must be explicitly unlabeled or labeled.", 400)
        if label["status"] == "labeled" and "expected" not in label:
            raise ChatError("A labeled quality field requires an expected judgment.", 400)


def task_report(case: dict, diagnostic: dict, source_parity: bool) -> dict:
    validate_case(case)
    if case["task"] != diagnostic["task"]:
        raise ChatError("The case task differs from the observed task.", 422)
    metrics = {
        name: {"status": "unlabeled" if value["status"] == "unlabeled" else "not_evaluated"}
        for name, value in case["quality_labels"].items()
    }
    return {
        "schema_version": 1, "case_id": case["id"], "task": case["task"],
        "status": "replayed" if source_parity else "parity_mismatch",
        "source_parity": {"ids_order_text_equal": source_parity},
        "model_request_parity": {"status": "not_executed", "reason": "Offline replay makes no model requests."},
        "quality": {
            "status": "unlabeled" if all(value["status"] == "unlabeled" for value in metrics.values()) else "not_evaluated",
            "metrics": metrics,
        },
        "diagnostics": diagnostic,
    }


def inventory(directory: Path) -> dict[str, str]:
    return {
        str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*")) if path.is_file()
    }


def retained_input(directory: Path, session_id: str, turn_id: str) -> tuple[dict, dict, str]:
    if not re.fullmatch(r"[a-f0-9]{32}", session_id) or not re.fullmatch(r"[a-f0-9]{32}", turn_id):
        raise ChatError("Select exact saved session and turn IDs.", 400)
    session = json.loads((directory / "conversations" / (session_id + ".json")).read_text(encoding="utf-8"))
    turns = [turn for turn in session["turns"] if turn["id"] == turn_id]
    if len(turns) != 1 or turns[0]["status"] != "complete" or "plan" not in turns[0]:
        raise ChatError("Replay needs one successful retained content turn and its saved plan.", 422)
    turn = turns[0]
    snapshot_id = turn.get("snapshot_id", "")
    if not re.fullmatch(r"[a-f0-9]{20}", snapshot_id):
        raise ChatError("The selected turn has no valid owned snapshot.", 422)
    origins = {source.get("provenance", {}).get("origin") for source in turn["sources"]}
    if len(origins) != 1 or None in origins:
        raise ChatError("Replay requires an unambiguous original source environment.", 422)
    origin = origins.pop()
    if session.get("verified_evidence", {}).get("origin", origin) != origin:
        raise ChatError("Saved evidence and conversation environments disagree.", 422)
    data = json.loads((directory / "snapshots" / (snapshot_id + ".json")).read_text(encoding="utf-8"))
    database = directory / "library" / "library.sqlite3"
    if any(path.stat().st_size for path in database.parent.glob("*-wal")):
        raise ChatError("Read-only immutable replay requires a checkpointed library without a live WAL.", 409)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        def restore(reference: dict) -> dict:
            if "document_ref" not in reference:
                document = reference
            else:
                row = db.execute("SELECT payload FROM retained_documents WHERE id=? AND origin=?",
                                 (reference["document_ref"], origin)).fetchone()
                if row is None or hashlib.sha256(row[0].encode("utf-8")).hexdigest() != reference["document_ref"]:
                    raise ChatError("Missing or corrupt historical document; no substitution was made.", 422)
                document = json.loads(row[0])
                if (
                    reference["block_ids"] != [block["id"] for block in document["blocks"]]
                    or reference["sha256"] != document["sha256"]
                    or (reference["number"], reference["version"]) !=
                    (document["provenance"]["number"], document["provenance"]["version"])
                ):
                    raise ChatError("Historical source/block identity mismatch.", 422)
                document["role"] = reference["role"]
            if document.get("provenance", {}).get("origin") != origin:
                raise ChatError("The historical document belongs to another environment.", 422)
            return document
        data["parents"] = {key: restore(doc) for key, doc in data["parents"].items()}
        data["children"] = [restore(doc) for doc in data["children"]]
    return data, turn, origin


def replay(directory: Path, session_id: str, turn_id: str) -> dict:
    directory = directory.resolve()
    before = inventory(directory)
    data, turn, origin = retained_input(directory, session_id, turn_id)
    if "hybrid" in turn.get("retrieval_method", "").lower():
        raise ChatError("This offline replay does not rebuild hybrid vectors or make embedding requests.", 422)
    with capture("offline_retained_selection_replay", origin) as trace:
        context = EvidenceIndex(data).context(turn["question"], plan=turn["plan"])
        same = [(source["id"], source["text"]) for source in context["sources"]] == [
            (source["id"], source["text"]) for source in turn["sources"]
        ]
        case = task_case("retained-" + turn_id, trace.task, {
            "environment": origin, "session_id": session_id, "turn_id": turn_id,
            "snapshot_id": turn["snapshot_id"],
        })
        report = task_report(case, trace.report(), same)
    if before != inventory(directory):
        raise ChatError("Retained inputs changed during replay; no stable result can be certified.", 409)
    report["input_integrity"] = {"status": "unchanged", "files_checked": len(before)}
    report["replay_scope"] = {
        "saved_plan": True, "selection_recomputed": True, "routing_reexecuted": False,
        "download_or_parse_reexecuted": False, "diff_recomputed": False,
        "model_or_embedding_calls": 0, "citation_validation_reexecuted": False,
    }
    return report


def save_report(report: dict, path: Path, directory: Path) -> None:
    path, directory = path.resolve(), directory.resolve()
    if path.is_relative_to(directory):
        raise ChatError("Write new replay reports outside the retained state directory.", 400)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only task evidence replay; no model, embedding or Windchill requests.")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--turn", required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--redact", action="store_true", help="Remove real document/environment/source identities from the report.")
    args = parser.parse_args()
    try:
        if args.report.resolve().is_relative_to(args.directory.resolve()):
            raise ChatError("Reports must be outside the retained state directory.", 400)
        report = replay(args.directory, args.session, args.turn)
        if args.redact:
            report["diagnostics"] = redact(report["diagnostics"])
            report["case_id"] = "redacted-retained-summary" if report["task"] == "summary" else "redacted-retained-task"
        save_report(report, args.report, args.directory)
        print(json.dumps({"report": str(args.report), "status": report["status"],
                          "task": report["task"], "quality": report["quality"]["status"]}))
        if report["status"] == "parity_mismatch":
            parser.exit(2, "Evidence parity mismatch; the report records a failed regression, not a quality pass.\n")
    except (ChatError, OSError, ValueError, KeyError, sqlite3.Error) as error:
        reason = str(error) if isinstance(error, ChatError) else f"Invalid or unreadable retained input ({type(error).__name__})."
        parser.exit(1, f"Task replay failed: {reason} No successful report was substituted.\n")


if __name__ == "__main__":
    main()
