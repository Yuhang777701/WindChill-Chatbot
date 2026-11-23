"""Probe: baseline comparison metrics for each test case.

Runs extract -> compare -> change_inventory without touching case-loading in
app.py / analysis.build, so production code and its tests are unaffected.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "demo"))

from documents import extract  # noqa: E402
from analysis import compare  # noqa: E402
from change_inventory import build_inventory  # noqa: E402

CASES = {
    "st1126-2": {
        "old": "ST1126-2_AC.docx", "new": "ST1126-2_AD.docx",
    },
    "81440885": {
        "old": "81440885_H.3.pdf", "new": "81440885_J.3.pdf",
    },
    "81453343": {
        "old": "81453343_AN.4.pdf", "new": "81453343_AP.5.pdf",
    },
    "81457273": {
        "old": "81457273_AA.5.pdf", "new": "81457273_AB.3.pdf",
    },
}


def run_case(case: str, spec: dict) -> dict:
    folder = ROOT / "test_documents" / case
    old = extract(folder / spec["old"], "parent_old")
    new = extract(folder / spec["new"], "parent_new")
    changes = compare(old, new, generic=False)
    inventory = build_inventory(changes)

    cat_counts: dict[str, int] = {}
    for c in changes:
        cat_counts[c["category"]] = cat_counts.get(c["category"], 0) + 1

    inv = inventory["summary"]
    return {
        "case": case,
        "old_format": old["format"], "new_format": new["format"],
        "old_blocks": len(old["blocks"]), "new_blocks": len(new["blocks"]),
        "raw_changes": len(changes),
        "category_counts": cat_counts,
        "inventory": inv,
        "inventory_per_change": len(inventory["per_change"]),
    }


def main() -> None:
    results = []
    for case, spec in CASES.items():
        print(f"\n===== {case} =====", flush=True)
        try:
            r = run_case(case, spec)
            results.append(r)
            print(f"  formats       : {r['old_format']} -> {r['new_format']}")
            print(f"  blocks        : old={r['old_blocks']} new={r['new_blocks']}")
            print(f"  raw_changes   : {r['raw_changes']}")
            print(f"  categories    : {r['category_counts']}")
            print(f"  inventory     : {json.dumps(r['inventory'], ensure_ascii=False)}")
            print(f"  per_change    : {r['inventory_per_change']}")
        except Exception as exc:  # noqa: BLE001
            print(f"  ERROR: {type(exc).__name__}: {exc}", flush=True)

    out = ROOT / "test_documents" / "baseline.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved -> {out}")


if __name__ == "__main__":
    main()