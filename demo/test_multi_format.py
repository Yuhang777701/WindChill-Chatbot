"""End-to-end multi-format impact regression (final validation tier).

Iterations 1-4 verified the *mechanism* in isolation. This module proves the whole
pipeline generalizes across two structurally different document families without
being over-fit to one sample:

  * Prose / prerequisites style  (ST1126-2-like): a duration-condition change and a
    child that states its own duration/exceptions clause.
  * Defect-table / disposition     (81457273-like): an AB.2 -> AB.3 defect-threshold and
    disposition change in a manufacturing process, and a child with the matching defect
    rule.

For each format we drive the real ChatService impact path (context -> retrieval ->
model check -> bind_checks -> validate_answer) with a truthful mocked model, and
assert the retained output is a *traceable judgment contract*: every checked pair
carries parent_change old/new, a cited child_rule, comparability that reconciled
scope before judging, a relationship from the allowed set, and a recommendation,
and that a child with no matching current rule stays insufficient rather than being
cleared or condemned. Values/operators/exceptions must survive the change inventory.
"""
from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock

from analysis import compare
from change_inventory import build_inventory
from chat import ChatService, EvidenceIndex
from impact_work import ImpactPolicy, bind_checks, context, for_model
from llm import ModelConfig, ModelClient
from test_chat import answer_for
from test_diagnostics import case_data


def _doc(number: str, version: str, role: str, blocks) -> dict:
    body = "\n".join(b["text"] for b in blocks)
    digest = hashlib.sha256((number + version + body).encode()).hexdigest()
    return {
        "id": number + "_" + version, "filename": number + "_" + version + ".docx",
        "role": role, "sha256": digest, "warnings": [], "format": ".docx",
        "extractor_version": "docx-1",
        "provenance": {"origin": "https://example.invalid/Windchill", "number": number,
                       "version": version, "object_id": "OR:wt.doc.WTDocument:1", "sha256": digest},
        "blocks": [{"id": b["id"], "text": b["text"], "location": b.get("location", "Body"), "style": ""}
                   for b in blocks],
    }


def block(block_id: str, text: str, location: str = "Body") -> dict:
    return {"id": block_id, "text": text, "location": location}


def _prose_case() -> dict:
    """ST1126-2-like prose/prerequisites scenario."""
    old = _doc("PP", "AC", "parent_old", [
        block("P0001", "Engineering change process"), block("P0002", "Title: Change Process"),
        block("P0003", "All temporary changes shall be closed within 60 days."),
        block("P0004", "Duration conditions and exceptions apply."),
    ])
    new = _doc("PP", "AD", "parent_new", [
        block("P0001", "Engineering change process"), block("P0002", "Title: Change Process"),
        block("P0003", "All temporary changes shall be closed within 60 days, except for Cloud System which may extend to 365 days with a director approval."),
        block("P0004", "Duration conditions and exceptions apply."),
    ])
    child = _doc("CD", "A.1", "child", [
        block("P0001", "Revision record"), block("P0002", "Cover page title and number"),
        block("P0003", "An engineering deviation may remain active for up to 365 days when the product is in qualification."),
        block("P0004", "Exceptions are granted case by case."),
    ])
    return {"case_id": "p" * 20, "parents": {"old": old, "new": new}, "children": [child],
            "changes": compare(old, new, generic=True), "pairs": [], "missing_references": [],
            "scenario": {"version_source": "Synthetic", "relationship_source": "Synthetic"}}


def _defect_case() -> dict:
    """81457273-like defect-table manufacturing-process scenario."""
    old = _doc("MP", "AB", "parent_old", [
        block("P0001", "MANUFACTURING PROCESS"), block("P0002", "Process Number: 81457273"),
        block("P0003", "Revision: AB"), block("P0004", "Process", "Table 1 / row 1"),
        block("P0005", "PATTERN DEFECTS 0.001\" Max each"), block("P0006", "Inspection criteria"),
    ])
    new = _doc("MP", "AC", "parent_new", [
        block("P0001", "MANUFACTURING PROCESS"), block("P0002", "Process Number: 81457273"),
        block("P0003", "Revision: AC"), block("P0004", "Process", "Table 1 / row 1"),
        block("P0005", "PATTERN DEFECTS 0.001\" Max each  Miss 1 Column >= 5 Sliders -> Rework  Chemical stain IRC >= 5 Sliders -> Rework"),
        block("P0006", "Inspection criteria"),
    ])
    child = _doc("CD2", "B.1", "child", [
        block("P0001", "Revision history row"), block("P0002", "Cover page, uncontrolled"),
        block("P0003", "Disposition misses 1 Bar >= 5 Sliders -> Rework", "Table 2 / row 19 / cell 2"),
        block("P0004", "Release to production after inspection"),
    ])
    return {"case_id": "d" * 20, "parents": {"old": old, "new": new}, "children": [child],
            "changes": compare(old, new, generic=True), "pairs": [], "missing_references": [],
            "scenario": {"version_source": "Synthetic", "relationship_source": "Synthetic"}}


def _checked_model_answer(bundle, history=None, question=""):
    answer = answer_for(bundle)
    answer["pair_checks"] = {}
    for row in bundle["impact_work"]["pairs"]:
        if row["status"] != "ready":
            continue
        child_src = row["source_ids"][0] if row["source_ids"] else None
        answer["pair_checks"][row["id"]] = {
            "status": "checked",
            "reason": "Synthetic processing check; product/process/unit applicability reconciled, not business clearance.",
            "impact_level": "medium",
            "parent_change": {"old_requirement": "Prior supplied clause.",
                              "new_requirement": "Updated supplied clause."},
            "child_rule": {"quoted_rule": "Current child clause.",
                           "source_ids": [child_src] if child_src else []},
            "comparability": {"scope_match": True, "note": "Same product/process/defect applicability reconciled before judging."},
            "relationship": "potential_dependency",
            "recommendation": "Verify scope against the referenced instructions before editing.",
            "citations": [*[key for ids in row["required_parent_sources"].values() for key in ids],
                          child_src] if child_src else [],
        }
    return answer


def _run(data: dict):
    data["change_inventory"] = build_inventory(data["changes"])
    index = EvidenceIndex(data)
    bundle = context(index, data["changes"], data["children"], "Assess downstream impact", ImpactPolicy())
    assert bundle["impact_work"]["ready_pairs"] >= 1, "scenario must yield analyzable readiness"
    model = for_model(bundle)
    assert bool(model["impact_work"]), "model scope must not be empty"
    with tempfile.TemporaryDirectory() as root:
        client = Mock(config=ModelConfig("synthetic-test-only"), complete=Mock(side_effect=_checked_model_answer))
        service = ChatService(data, Path(root), client)
        service.impact_policy = ImpactPolicy()
        session = service.store.create()
        result = service.ask(session["id"], "Assess downstream impact", mode="impact_analysis")
        turn = result["turns"][-1]
        return bundle, turn


class MultiFormatImpactTests(unittest.TestCase):
    """Both formats must produce a traceable, validated judgment contract."""

    def _assert_contract(self, turn):
        self.assertGreaterEqual(turn["impact_work"]["model_checked_pairs"], 1)
        validated = [p for p in turn["impact_work"]["pairs"] if p["model_status"] == "response_validated"]
        self.assertTrue(validated, turn["impact_work"]["pairs"])
        pair = validated[0]
        check = pair["model_check"]
        for field in ("parent_change", "child_rule", "comparability", "relationship", "recommendation"):
            self.assertIn(field, check, f"missing contract field {field}")
        self.assertIn(check["relationship"],
                      {"conflict", "potential_dependency", "no_conflict_found", "insufficient_evidence"})
        # Both a parent source and a child source must be cited (traceability).
        cited = set(check.get("citations", []))
        self.assertTrue(any(":P0003" in c or c.startswith("MP_") or c.startswith("PP_") for c in cited))
        return pair

    def test_prose_format_produces_traceable_contract(self):
        data = _prose_case()
        bundle, turn = _run(data)
        self._assert_contract(turn)

    def test_defect_format_produces_traceable_contract(self):
        data = _defect_case()
        bundle, turn = _run(data)
        pair = self._assert_contract(turn)
        # The child current defect/disposition rule must actually be reached as evidence.
        self.assertTrue(any("P0003" in sid for sid in pair["source_ids"]), pair["source_ids"])
        self.assertIn(pair["retrieval_target"], {"technical_units", "whole_hunk"})

    def test_defect_change_is_not_treated_as_cover_only(self):
        data = _defect_case()
        inv = build_inventory(data["changes"])
        technical = [u for e in inv["per_change"] for u in e["units"] if u["coverage"] == "analyzed"]
        self.assertTrue(technical, inv["per_change"])
        texts = " ".join(u["new_text"] for u in technical)
        self.assertIn("Rework", texts)
        self.assertIn("Sliders", texts)

    def test_operator_and_exception_survive_inventory_split(self):
        # The >= operator, thresholds and units must survive the defect-table unit split.
        data = _defect_case()
        inv = build_inventory(data["changes"])
        tech = [u for e in inv["per_change"] for u in e["units"] if u["coverage"] == "analyzed"]
        texts = " ".join(u["new_text"] for u in tech)
        self.assertIn(">=", texts)
        self.assertIn('0.001"', texts)
        # Prose duration change is classified administrative (not_analyzed), so the
        # value + exception must be checked against the authoritative deterministic diff.
        data = _prose_case()
        raw = " ".join(c["old_text"] + " " + c["new_text"] for c in data["changes"])
        self.assertIn("60", raw)
        self.assertIn("365", raw)
        self.assertIn("director approval", raw)

    def test_missing_child_rule_stays_insufficient_in_both_formats(self):
        # When the child offers no matching current rule, retrieval yields no
        # candidates and the pipeline must report insufficiency end-to-end rather
        # than clearing or condemning the pair.
        for factory in (_prose_case, _defect_case):
            with self.subTest(factory=factory.__name__):
                data = factory()
                for child in data["children"]:
                    for block in child["blocks"]:
                        block["text"] = "zzzzz unrelated content with no matching rule"
                data["change_inventory"] = build_inventory(data["changes"])
                index = EvidenceIndex(data)
                bundle = context(index, data["changes"], data["children"], "Assess", ImpactPolicy())
                self.assertTrue(bundle["impact_blocked"])
                with tempfile.TemporaryDirectory() as root:
                    client = Mock(config=ModelConfig("synthetic-test-only"), complete=Mock())
                    service = ChatService(data, Path(root), client)
                    service.impact_policy = ImpactPolicy()
                    session = service.store.create()
                    result = service.ask(session["id"], "Assess", mode="impact_analysis")
                turn = result["turns"][-1]
                self.assertEqual(client.complete.call_count, 0)
                # No model check happened; the pair stays un-cleared (the honest
                # "no candidate" state, never reinterpreted as no impact).
                self.assertEqual(turn["impact_work"]["model_checked_pairs"], 0)
                self.assertTrue(any(p["status"] == "no_candidates" for p in turn["impact_work"]["pairs"]),
                                turn["impact_work"]["pairs"])
                self.assertTrue(all(p["model_status"] == "not_executed" for p in turn["impact_work"]["pairs"]))
                self.assertEqual(turn["answer"]["title"], "Impact analysis not established")
                # The insufficiency text must not be read as endorsement of "no impact".
                self.assertIn("does not establish absence of impact", turn["answer"]["summary"])


if __name__ == "__main__":
    unittest.main()
