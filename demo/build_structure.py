from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sqlite3
from xml.etree import ElementTree as ET
import zipfile

from evaluate_tasks import inventory, retained_input
from llm import ChatError
from structure import StructureCache, StructurePolicy, structure_metrics


def retained_structures(directory: Path, session_id: str, turn_id: str, cache: Path,
                        policy: StructurePolicy = StructurePolicy()) -> dict:
    directory, cache = directory.resolve(), cache.resolve()
    repository = Path(__file__).resolve().parent.parent
    if cache.is_relative_to(directory) or cache.is_relative_to(repository):
        raise ChatError("S1 private derived caches must be outside retained state and the Git workspace.", 400)
    before = inventory(directory)
    data, _, origin = retained_input(directory, session_id, turn_id)
    store = StructureCache(cache)
    reports = []
    for document in [*data["parents"].values(), *data["children"]]:
        if not re.fullmatch(r"[a-f0-9]{64}", document["sha256"]) or document["format"] not in {".docx", ".doc", ".xlsx", ".pdf"}:
            raise ChatError("Invalid retained original identity; no replacement was used.", 422)
        original = directory / "library" / "files" / (document["sha256"] + document["format"])
        view = store.get_or_build(document, original=original, policy=policy)
        reports.append({
            "number": view["identity"]["source"]["number"], "version": view["identity"]["source"]["version"],
            "cache_key": view["cache_key"], **structure_metrics(view), "limitations": view["limitations"],
        })
    if before != inventory(directory):
        raise ChatError("Retained inputs changed; structural analysis cannot be certified.", 409)
    return {"schema_version": 1, "policy": policy.version, "environment": origin,
            "documents": reports, "input_integrity": {"status": "unchanged", "files_checked": len(before)},
            "classification_quality": "unlabeled",
            "scope": "Independent derived views only; no routing, retrieval, model, embedding, diff or Windchill calls."}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build independent S1 structural sidecars from an authorized retained turn.")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--turn", required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        report_path = args.report.resolve()
        if report_path.is_relative_to(args.directory.resolve()) or report_path.is_relative_to(Path(__file__).resolve().parent.parent):
            raise ChatError("Private S1 reports must be outside retained state and Git.", 400)
        if report_path.exists():
            raise ChatError("Choose a new report filename; existing reports are not overwritten.", 409)
        report = retained_structures(args.directory, args.session, args.turn, args.cache)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        with report_path.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write("\n")
        print(json.dumps({"report": str(report_path), "documents": len(report["documents"]), "quality": report["classification_quality"]}))
    except (ChatError, OSError, ValueError, KeyError, sqlite3.Error, ET.ParseError, zipfile.BadZipFile) as error:
        message = str(error) if isinstance(error, ChatError) else f"Structure input/cache failed ({type(error).__name__}); no substitute was used."
        parser.exit(1, message + "\n")


if __name__ == "__main__":
    main()
