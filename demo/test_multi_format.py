from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import compare
from change_inventory import build_inventory
from chat import ChatService, EvidenceIndex
from impact_work import ImpactPolicy, context
from test_chat import mock_model_client


def _doc(number: str, version: str, role: str, blocks: list[dict]) -> dict:
    body = "\n".join(b["text"] for b in blocks)
    digest = hashlib.sha256((number + version + body).encode()).hexdigest()
    return {
        "id": f"{number}_{version}",
        "filename": f"{number}_{version}.docx",
        "role": role,
        "sha256": digest,
        "warnings": [],
        "format": ".docx",
        "extractor_version": "docx-1",
        "provenance": {
            "origin": "https://example.invalid/Windchill",
            "number": number,
            "version": version,
            "object_id": "OR:wt.doc.WTDocument:1",
            "sha256": digest,
        },
        "blocks": [{"id": b["id"], "text": b["text"], "location": b.get("location", "Body"), "style": ""} for b in blocks],
    }


def _block(block_id: str, text: str, location: str = "Body") -> dict:
    return {"id": block_id, "text": text, "location": location}


def _prose_case() -> dict:
    old = _doc("PP", "AC", "parent_old", [
        _block("P0001", "Engineering change process"),
        _block("P0002", "All temporary changes shall be closed within 60 days."),
    ])
    new = _doc("PP", "AD", "parent_new", [
        _block("P0001", "Engineering change process"),
        _block("P0002", "All temporary changes shall be closed within 60 days, except Cloud System up to 365 days."),
    ])
    child = _doc("CD", "A.1", "child", [
        _block("P0001", "An engineering deviation may remain active up to 365 days in qualification."),
    ])
    return {
        "case_id": "p" * 20,
        "parents": {"old": old, "new": new},
        "children": [child],
        "changes": compare(old, new, generic=True),
        "pairs": [],
        "missing_references": [],
        "scenario": {"version_source": "Synthetic", "relationship_source": "Synthetic"},
    }


def _defect_case() -> dict:
    old = _doc("MP", "AB", "parent_old", [
        _block("P0001", "MANUFACTURING PROCESS"),
        _block("P0002", "PATTERN DEFECTS 0.001 Max each", "Table 1 / row 2"),
    ])
    new = _doc("MP", "AC", "parent_new", [
        _block("P0001", "MANUFACTURING PROCESS"),
        _block("P0002", "PATTERN DEFECTS 0.001 Max each Miss 1 Column >= 5 Sliders -> Rework", "Table 1 / row 2"),
    ])
    child = _doc("CD2", "B.1", "child", [
        _block("P0001", "Disposition misses 1 Bar >= 5 Sliders -> Rework", "Table 2 / row 19"),
    ])
    return {
        "case_id": "d" * 20,
        "parents": {"old": old, "new": new},
        "children": [child],
        "changes": compare(old, new, generic=True),
        "pairs": [],
        "missing_references": [],
        "scenario": {"version_source": "Synthetic", "relationship_source": "Synthetic"},
    }


class MultiFormatImpactTests(unittest.TestCase):
    def test_prose_and_defect_table_families_produce_clean_copilot_impact_answers(self):
        for name, data in (("prose", _prose_case()), ("defect_table", _defect_case())):
            with self.subTest(family=name), tempfile.TemporaryDirectory() as root:
                data["change_inventory"] = build_inventory(data["changes"])
                bundle = context(EvidenceIndex(data), data["changes"], data["children"], "Assess impact", ImpactPolicy())
                self.assertGreaterEqual(bundle["impact_context"]["substantive_change_count"], 1)
                self.assertTrue(bundle["impact_context"]["downstream_documents"][0]["excerpts"])

                service = ChatService(data, Path(root), mock_model_client())
                service.impact_policy = ImpactPolicy()
                session = service.store.create()
                turn = service.ask(session["id"], "Assess downstream impact", mode="impact_analysis")["turns"][-1]
                self.assertEqual(turn["status"], "complete")
                self.assertTrue(turn["answer"]["markdown"])
                self.assertNotIn(":P0", turn["answer"]["markdown"])


if __name__ == "__main__":
    unittest.main()
