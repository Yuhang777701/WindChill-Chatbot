from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from analysis import compare
from chat import ChatService, EvidenceIndex
from comparison_work import ComparisonPolicy, interpret, shadow
from documents import extract
from llm import ChatError, ModelConfig
from test_diagnostics import case_data
from test_structure import package, paragraph


def answer(context, history, question):
    ids = [c["id"] for c in context["changes"] if c["kind"] == "substantive"]
    return {"title": "Synthetic comparison", "summary": "Only supplied test changes.",
            "change_groups": [{"title": "Rules", "before": "Original wording.", "after": "Updated wording.",
                               "change_ids": ids}] if ids else [],
            "limitations": [], "follow_up_questions": []}


def many_changes(count=51):
    data = case_data()
    old, new = data["parents"]["old"], data["parents"]["new"]
    for doc, word in ((old, "before"), (new, "after")):
        doc["blocks"] = []
        for i in range(count):
            doc["blocks"].extend([
                {"id": f"P{i * 2 + 1:04d}", "text": f"{word} distinct requirement {i}", "location": "Body", "style": ""},
                {"id": f"P{i * 2 + 2:04d}", "text": f"Unchanged anchor {i}", "location": "Body", "style": ""},
            ])
    data["changes"] = compare(old, new, generic=True)
    return data


class ComparisonWorkTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def pair(self, old_text, new_text):
        result = []
        for revision, text, role in (("A", old_text, "parent_old"), ("B", new_text, "parent_new")):
            path = self.root / ("SYN_" + revision + ".docx")
            path.write_bytes(package(text))
            doc = extract(path, role)
            doc["provenance"] = {"origin": "https://example.invalid", "number": "SYN", "version": revision + ".1"}
            result.append(doc)
        return result

    def context(self, data):
        return EvidenceIndex(data).context("Compare", mode="change_summary")

    def model(self):
        return Mock(config=ModelConfig("synthetic-test-only"), complete=Mock(side_effect=answer))

    def test_controlled_insert_delete_replace_events_are_mapped(self):
        old, new = self.pair(paragraph("Purpose", "Heading1") + paragraph("Old rule") + paragraph("Keep"),
                             paragraph("Purpose", "Heading1") + paragraph("New rule") + paragraph("Keep") + paragraph("Added"))
        frozen = deepcopy((old, new))
        report = shadow(old, new)
        self.assertEqual({e["operation"] for e in report["events"]}, {"replace", "insert"})
        self.assertEqual((old, new), frozen)
        self.assertFalse(report["default_diff_replaced"])
        self.assertEqual(report, shadow(old, new))
        for side, doc in (("old_refs", old), ("new_refs", new)):
            by_id = {b["id"]: b for b in doc["blocks"]}
            for event in report["events"]:
                for ref in event[side]:
                    self.assertEqual(by_id[ref["block_id"]]["text"][ref["start"]:ref["end"]],
                                     by_id[ref["block_id"]]["text"])

    def test_section_reordering_is_not_silently_an_unchanged_document(self):
        a = paragraph("Purpose", "Heading1") + paragraph("Inspect every day.")
        b = paragraph("Scope", "Heading1") + paragraph("Local units only.")
        report = shadow(*self.pair(a + b, b + a))
        self.assertTrue(any(e["operation"] == "reordered" for e in report["events"]))
        self.assertTrue(all(r["status"] == "reordered_exact" for r in report["aligned"]))

    def test_new_section_before_existing_is_not_a_false_move(self):
        a = paragraph("Purpose", "Heading1") + paragraph("Inspect every day.")
        b = paragraph("Scope", "Heading1") + paragraph("Local units only.")
        report = shadow(*self.pair(a, b + a))
        self.assertFalse(any(e["operation"] == "reordered" for e in report["events"]))
        self.assertTrue(any(e["operation"] == "unmatched_new" for e in report["events"]))

    def test_duplicate_identical_titles_and_text_stay_ambiguous(self):
        a = paragraph("Purpose", "Heading1") + paragraph("Identical requirement.")
        report = shadow(*self.pair(a + a, a + a))
        self.assertTrue(report["ambiguities"])
        self.assertFalse(report["aligned"])

    def test_unique_exact_paragraph_move_has_explicit_relocation_event(self):
        report = shadow(*self.pair(paragraph("First") + paragraph("Moved") + paragraph("Last"),
                                  paragraph("Moved") + paragraph("First") + paragraph("Last")))
        self.assertIn("exact_text_relocation", {e["operation"] for e in report["events"]})

    def test_shadow_identity_separates_environments(self):
        old, new = self.pair(paragraph("Old"), paragraph("New"))
        one = shadow(old, new)
        old["provenance"]["origin"] = new["provenance"]["origin"] = "https://other.invalid"
        two = shadow(old, new)
        self.assertNotEqual(one["events"][0]["id"], two["events"][0]["id"])

    def test_more_than_forty_changes_are_computed_but_only_one_bounded_batch_interpreted(self):
        data = many_changes()
        original = deepcopy(data)
        context = self.context(data)
        model = self.model()
        generated, report, checked = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(report["computed_changes"], 51)
        self.assertEqual(len(report["model_interpreted_ids"]), 20)
        self.assertEqual(len(report["pending_ids"]), 31)
        self.assertEqual(len(checked["changes"]), 20)
        self.assertEqual(model.complete.call_count, 1)
        self.assertEqual(data, original)
        self.assertTrue(generated["change_groups"])

    def test_retry_resumes_next_batch_without_changing_previous_reports(self):
        context = self.context(many_changes())
        model = self.model()
        _, first, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        before = deepcopy(first)
        _, second, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy(), previous=first)
        self.assertEqual(first, before)
        self.assertEqual(len(second["model_interpreted_ids"]), 40)
        self.assertEqual(len(second["pending_ids"]), 11)
        _, third, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy(), previous=second)
        self.assertEqual(len(third["model_interpreted_ids"]), 51)
        self.assertFalse(third["pending_ids"])
        self.assertEqual(model.complete.call_count, 3)

    def test_long_hunk_is_pending_not_silently_truncated(self):
        context = self.context(many_changes(1))
        context["sources"][0]["text"] = "Very long original clause." * 3000
        model = self.model()
        _, report, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(report["pending_ids"], ["CHG-01"])
        self.assertEqual(report["oversized"][0]["reason"], "single_hunk_source_budget")
        self.assertFalse(model.complete.called)
        self.assertGreater(len(context["sources"][0]["text"]), 18000)

    def test_model_failure_leaves_full_computed_scope_and_explicit_failed_batch(self):
        context = self.context(many_changes(2))
        model = self.model()
        model.complete.side_effect = ChatError("Synthetic failure")
        _, report, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(report["computed_changes"], 2)
        self.assertEqual(report["batches"][0]["status"], "failed")
        self.assertEqual(len(report["pending_ids"]), 2)

    def test_secondary_presentation_is_not_counted_as_model_interpretation(self):
        context = self.context(case_data())
        context["changes"][0]["kind"] = "administrative"
        _, report, _ = interpret(context, self.model(), [], "Compare", policy=ComparisonPolicy())
        self.assertIn(context["changes"][0]["id"], report["secondary_raw_not_model_interpreted"])
        self.assertNotIn(context["changes"][0]["id"], report["model_interpreted_ids"])

    def test_xlsx_physical_row_diff_remains_the_same(self):
        data = many_changes(2)
        old, new = data["parents"].values()
        for doc in (old, new):
            doc["format"] = ".xlsx"
            for row, block in enumerate(doc["blocks"], 1):
                block["location_metadata"] = {"sheet": "Sheet", "sheet_index": 0, "row": row}
        before = compare(old, new, generic=True)
        shadow(old, new)
        self.assertEqual(compare(old, new, generic=True), before)

    def test_chat_keeps_all_legacy_changes_and_adds_separate_interpretation_scope(self):
        data = many_changes()
        model = self.model()
        service = ChatService(data, self.root / "sessions", model)
        service.comparison_policy = ComparisonPolicy()
        session = service.store.create()
        result = service.ask(session["id"], "Compare", mode="change_summary")
        turn = result["turns"][-1]
        self.assertEqual(len(turn["revision_changes"]), 51)
        self.assertEqual(len(turn["comparison_work"]["pending_ids"]), 31)
        self.assertIn("comparison_shadow", turn)
        self.assertEqual(model.complete.call_count, 1)


if __name__ == "__main__":
    unittest.main()
