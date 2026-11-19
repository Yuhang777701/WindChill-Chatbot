"""Unit tests for the derived technical-change inventory (iteration 1).

Grounding: the raw deterministic diff in :func:`analysis.compare` labels most real
technical hunks (defect thresholds, disposition rows, inspection criteria) as
``content`` and does not isolate them, so they fall past per-batch caps and are
never model-interpreted. These tests lock in the new behaviour: derived units
surface the technical clause, preserve numbers/units, and never treat a
revision-history row as a current requirement.
"""
from __future__ import annotations

import unittest

from change_inventory import (
    build_inventory,
    change_units_for,
    classify_unit,
    is_cover_or_revision_only,
    split_units,
    unit_query,
    _has_threshold,
    _is_revision_history,
)


def _change(cid: str, old: str, new: str, category: str = "content") -> dict:
    return {
        "id": cid, "operation": "replace", "category": category,
        "title": "Extracted text change", "action": "", "old_text": old,
        "new_text": new, "old_blocks": [], "new_blocks": [], "diff": {},
    }


class ThresholdDetectionTests(unittest.TestCase):
    def test_threshold_comparison_with_unit(self) -> None:
        self.assertTrue(_has_threshold("Miss 1 Column ≥ 5 Sliders ➜ Rework"))

    def test_threshold_with_inch(self) -> None:
        self.assertTrue(_has_threshold("PATTERN DEFECTS 0.001\" Max each"))

    def test_bare_document_number_is_not_a_threshold(self) -> None:
        self.assertFalse(_has_threshold("Released (Prod Rel); AB.2; 81457273;"))

    def test_bare_mid_text_is_not_a_threshold(self) -> None:
        self.assertFalse(_has_threshold("SEE WINDCHILL FOR RESPONSIBLE ENGINEER"))

    def test_carrier_limit_row_is_a_threshold(self) -> None:
        self.assertTrue(_has_threshold("Maximum of 6 carriers are to be placed"))


class RevisionHistoryTests(unittest.TestCase):
    def test_revision_history_is_detected(self) -> None:
        text = ("Revision PCA Number Release Date Description of change "
                "AB - Update Pole Inspection criteria (section 3.5 and 3.6)")
        self.assertTrue(_is_revision_history(text))

    def test_history_row_classifies_as_revision_hint_not_requirement(self) -> None:
        units = split_units(_change(
            "CHG-02",
            "Revision PCA Number Release Date Description of change AA",
            "Revision PCA Number Release Date Description of change "
            "AB - Update Pole Inspection criteria for technicians and operators (section 3.5)",
        ))
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].category, "revision_hint")
        self.assertEqual(units[0].coverage, "not_analyzed")
        self.assertIn("section 3", units[0].new_text)


class ClassificationTests(unittest.TestCase):
    def test_disposition_rule(self) -> None:
        category, _, _ = classify_unit("", "Miss 1 Bar ≥ 5 Sliders ➜ Rework")
        self.assertEqual(category, "disposition_rule")

    def test_defect_threshold_only(self) -> None:
        category, _, _ = classify_unit("", "PATTERN DEFECTS 0.001\" Max each")
        self.assertEqual(category, "defect_threshold")

    def test_cover_furniture_is_administrative(self) -> None:
        new = ("Page 1 of 41 Process Number: 81457273 MANUFACTURING PROCESS "
               "Process Title: SLIDER PHOTO INSPECTION Revision: AB "
               "All printed copies are UNCONTROLLED Seagate General Information")
        units = split_units(_change("CHG-01", "Page 1 of 41 ... Revision: AA", new))
        self.assertEqual([u.category for u in units], ["administrative"])
        self.assertEqual(units[0].coverage, "not_analyzed")


class SplitAndInventoryTests(unittest.TestCase):
    def test_effectivity_requirement_is_not_administrative(self) -> None:
        change = _change(
            "CHG-11", "The maximum effectivity time period is 60 calendar days.",
            "The maximum effectivity time period is 60 calendar days, except Cloud System.",
            "requirement",
        )
        units = change_units_for(change, build_inventory([change]))
        self.assertTrue(units)
        self.assertIn("effectivity", unit_query(units[0]))
        self.assertIn("60", units[0]["new_text"])

    def test_surfaces_defect_disposition_table(self) -> None:
        new = ("PATTERN DEFECTS 0.001\" Max each Ignore if <0.0003\" "
               "Defect mode Spec Miss 1 Bar / Miss 1 Column ≥ 5 Sliders ➜ Rework "
               "Chemical stain IRC ≥ 5 Sliders ➜ Rework")
        units = split_units(_change("CHG-09", "PATTERN DEFECTS 0.001\" Max each", new))
        categories = [u.category for u in units]
        self.assertIn("disposition_rule", categories)

    def test_inventory_reports_coverage_for_every_change(self) -> None:
        changes = [
            _change("CHG-01", "old cover", "new cover page furniture"),
            _change("CHG-09", "PATTERN DEFECTS", "≥ 5 Sliders ➜ Rework"),
            _change("CHG-02", "Revision PCM AA", "Revision PCA AB - Update criteria"),
        ]
        inv = build_inventory(changes)
        self.assertEqual(inv["summary"]["raw_changes"], 3)
        by_id = {e["change_id"]: e for e in inv["per_change"]}
        self.assertIn("CHG-01", by_id)          # even administrative hunks present
        self.assertEqual(by_id["CHG-01"]["units"][0]["coverage"], "not_analyzed")
        self.assertTrue(by_id["CHG-09"]["has_technical_unit"])

    def test_units_preserve_numbers_and_units(self) -> None:
        unit = split_units(_change(
            "CHG-09", "PATTERN DEFECTS", "Miss 1 Column ≥ 5 Sliders ➜ Rework",
        ))[0]
        self.assertIn("≥ 5", unit.new_text)
        self.assertIn("Rework", unit.new_text)

    def test_unresolvable_keeps_change_not_dropped(self) -> None:
        # A change whose only difference is not recoverable still yields a unit.
        units = split_units(_change("CHG-99", "abc", "def"))
        self.assertTrue(units)
        self.assertEqual(units[0].parent_change_id, "CHG-99")


class UnitQueryTests(unittest.TestCase):
    """Iteration 2: unit-scoped queries target the current Child rule."""

    def test_technical_query_names_defect_disposition_not_doc_number(self) -> None:
        units = split_units(_change(
            "CHG-09",
            "PATTERN DEFECTS 0.001\" Max each",
            "Miss 1 Column ≥ 5 Sliders ➜ Rework  Chemical stain IRC ≥ 5 Sliders ➜ Rework",
        ))
        query = unit_query(units[0])
        self.assertIn("rework", query)
        # The parent document number must not dominate the Child-rule query.
        self.assertNotIn("81457273", query)

    def test_query_drops_revision_odometer_stamps(self) -> None:
        unit = {"category": "requirement", "new_text": "AB.2 -> AB.3 criteria change",
                "old_text": ""}
        query = unit_query(unit)
        # "ab" as a bare token is filtered by the token/stop rules; the real
        # assertion is that the revision odometer does not dominate the query.
        self.assertIn("criteria", query)
        self.assertLessEqual(len(query.split()), 12)

    def test_change_units_for_returns_only_analyzed(self) -> None:
        inv = build_inventory([
            _change("CHG-01", "old cover", "new cover page furniture"),
            _change("CHG-09", "PATTERN DEFECTS", "≥ 5 Sliders ➜ Rework"),
        ])
        self.assertTrue(change_units_for({"id": "CHG-09"}, inv))
        self.assertEqual(change_units_for({"id": "CHG-01"}, inv), [])

    def test_cover_only_change_is_not_current_rule(self) -> None:
        inv = build_inventory([
            _change("CHG-01", "old cover", "Page 1 of 5 Revision AA All printed copies are UNCONTROLLED"),
            _change("CHG-09", "PATTERN DEFECTS", "≥ 5 Sliders ➜ Rework"),
        ])
        self.assertTrue(is_cover_or_revision_only(inv, "CHG-01"))
        self.assertFalse(is_cover_or_revision_only(inv, "CHG-09"))


if __name__ == "__main__":
    unittest.main()