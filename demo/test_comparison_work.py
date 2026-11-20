from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from analysis import compare
from chat import ChatService, EvidenceIndex, bind_comparison_sources, validate_comparison
from comparison_work import ComparisonPolicy, batches, interpret, shadow
from documents import extract
from llm import ChatError, ModelClient, ModelConfig, comparison_coverage_schema, response_schema
from test_diagnostics import case_data
from test_structure import package, paragraph


def answer(context, history, question):
    ids = [c["id"] for c in context["changes"] if c["kind"] == "substantive"]
    return {"title": "Synthetic comparison", "summary": "Only supplied test changes.",
            "change_groups": [{"title": "Rules", "before": "Original wording.", "after": "Updated wording.",
                               "change_ids": ids}] if ids else [],
            "limitations": [], "follow_up_questions": []}


def synthetic_synthesis(context, themes, question):
    grouped = {}
    for theme in themes:
        grouped.setdefault(theme["category"], []).extend(theme["change_ids"])
    return {"title": "Synthetic full comparison", "summary": "All validated themes are represented.",
            "change_groups": [{"title": category + " rules", "before": "Original wording.",
                               "after": "Updated wording.", "change_ids": ids[start:start + 40]}
                              for category, ids in grouped.items() for start in range(0, len(ids), 40)],
            "limitations": [], "follow_up_questions": []}


def coverage_transport(answer):
    return {**{key: value for key, value in answer.items() if key != "change_groups"},
            "change_groups": [{key: value for key, value in group.items() if key != "change_ids"}
                              for group in answer["change_groups"]],
            "coverage": {identity: str(index)
                         for index, group in enumerate(answer["change_groups"], 1)
                         for identity in group["change_ids"]}}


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
        return Mock(config=ModelConfig("synthetic-test-only"), complete=Mock(side_effect=answer),
                    synthesize_comparison=Mock(side_effect=synthetic_synthesis))

    def test_large_comparison_preserves_every_raw_id_through_batches_and_synthesis(self):
        context = self.context(many_changes(130))
        report = None
        for _ in range(12):
            final, report, validated_scope = interpret(
                context, self.model(), [], "Compare", policy=ComparisonPolicy(), previous=report)
            if report["complete"]:
                break
        self.assertTrue(report["complete"])
        self.assertEqual(len(report["computed_change_ids"]), 130)
        self.assertEqual(len(report["model_interpreted_ids"]), 130)
        self.assertFalse(report["pending_ids"])
        self.assertGreater(len(report["batches"]), 1)
        validate_comparison(final, validated_scope)

    def test_independent_requirements_are_not_forced_into_six_themes(self):
        context = self.context(many_changes(8))
        changes = [change for change in context["changes"] if change["kind"] == "substantive"]
        groups = [{"title": change["id"], "before": "Original distinct rule.",
                   "after": "Updated distinct rule.", "change_ids": [change["id"]]}
                  for change in changes]
        raw = {"title": "Distinct requirements", "summary": "Each changed rule is separately mapped.",
               "change_groups": groups, "limitations": [], "follow_up_questions": []}
        self.assertEqual(response_schema(context)["properties"]["change_groups"]["maxItems"], 8)
        self.assertEqual(len(comparison_coverage_schema(context)["properties"]["coverage"]["properties"]), 8)
        bound = bind_comparison_sources(raw, context)
        validate_comparison(bound, context)
        self.assertEqual(len(bound["change_groups"]), 8)

    def test_new_numeric_disposition_precedes_unchanged_threshold_and_caption_edit(self):
        changes = [
            {"id": "CHG-01", "kind": "substantive", "category": "content",
             "old_text": "Figure 1. Reject if >15 sliders are out of alignment.",
             "new_text": "Figure 1 Inspection Path. Reject if >15 sliders are out of alignment."},
            {"id": "CHG-02", "kind": "substantive", "category": "content",
             "old_text": "DEFECT LIMITS",
             "new_text": "DEFECT LIMITS\nScratch >= 5 sliders -> Rework Photo"},
        ]
        for change in changes:
            change.update(old_sources=[], new_sources=[])
        planned, pending = batches({"changes": changes, "sources": []},
                                   ComparisonPolicy(changes_per_batch=1))
        self.assertEqual(planned, [["CHG-02"], ["CHG-01"]])
        self.assertFalse(pending)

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

    def test_no_substantive_changes_has_a_complete_non_model_answer(self):
        context = self.context(many_changes(1))
        for change in context["changes"]:
            change["kind"] = "editorial"
        model = self.model()
        result, report, checked = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertTrue(report["complete"])
        self.assertEqual(report["synthesis"]["status"], "not_required")
        self.assertIn("No substantive", result["summary"])
        self.assertTrue(all(group["kind"] == "editorial" for group in result["change_groups"]))
        self.assertEqual(checked, context)
        model.complete.assert_not_called()
        model.synthesize_comparison.assert_not_called()

    def test_more_than_forty_changes_are_computed_but_only_one_bounded_batch_interpreted(self):
        data = many_changes()
        original = deepcopy(data)
        context = self.context(data)
        model = self.model()
        generated, report, checked = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(report["computed_changes"], 51)
        self.assertEqual(len(report["model_interpreted_ids"]), 20, report["batches"])
        self.assertEqual(len(report["pending_ids"]), 31)
        self.assertEqual(len(checked["changes"]), 0, "Only progress is validated as the public answer")
        self.assertEqual(model.complete.call_count, 1)
        self.assertEqual(data, original)
        self.assertFalse(generated["change_groups"], "A partial batch must not be shown as a whole-document conclusion")
        self.assertFalse(report["complete"])

    def test_revision_stamp_is_deferred_and_technical_change_is_interpreted_directly(self):
        data = many_changes(2)
        data["parents"]["old"]["blocks"][0]["text"] = "Revision: A Seagate Internal"
        data["parents"]["new"]["blocks"][0]["text"] = "Revision: B Seagate General Information"
        data["parents"]["old"]["blocks"][2]["text"] = "Temporary changes shall expire after 60 days."
        data["parents"]["new"]["blocks"][2]["text"] = "Temporary changes shall expire after the selected duration."
        data["changes"] = compare(*data["parents"].values(), generic=True)
        generated, report, _ = interpret(
            self.context(data), self.model(), [], "Compare", policy=ComparisonPolicy(changes_per_batch=1),
        )
        # CHG-01 is a revision-stamp (page furniture) block: it is classified priority 5
        # and deferred for manual review, not queued for model interpretation.
        self.assertEqual(report["model_interpreted_ids"], ["CHG-02"])
        self.assertEqual(report["pending_ids"], [])
        self.assertEqual([entry["change_id"] for entry in report["deferred_noise"]], ["CHG-01"])
        self.assertEqual(report["deferred_noise"][0]["reason"], "priority_5_noise_manual_review")
        self.assertTrue(report["complete"])
        self.assertFalse(generated["summary"].startswith("Comparison in progress:"), generated["summary"])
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
        interim, third, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy(), previous=second)
        self.assertFalse(third["pending_ids"])
        self.assertFalse(third["complete"], "A final synthesis is still required")
        self.assertFalse(interim["change_groups"])
        final_answer, final, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy(), previous=third)
        self.assertTrue(final_answer["summary"].startswith("Comparison complete:"))
        self.assertTrue(final["complete"])
        self.assertEqual(len(final["model_interpreted_ids"]), 51)
        self.assertEqual(model.complete.call_count, 3)
        model.synthesize_comparison.assert_called_once()

    def test_twenty_three_changes_finish_across_bounded_continuations(self):
        context = self.context(many_changes(23))
        model = self.model()
        previous = None
        for _ in range(13):
            generated, previous, _ = interpret(context, model, [], "Compare",
                                               policy=ComparisonPolicy(changes_per_batch=2), previous=previous)
            if not previous["can_continue"]:
                break
        self.assertEqual(len(previous["model_interpreted_ids"]), 23)
        self.assertFalse(previous["pending_ids"])
        self.assertEqual(model.complete.call_count, 12)
        model.synthesize_comparison.assert_called_once()
        self.assertTrue(previous["complete"])
        self.assertIn("all 23 substantive differences", generated["summary"])

    def test_compact_whole_comparison_covers_all_changes_in_one_model_call(self):
        context = self.context(many_changes(23))
        model = ModelClient(ModelConfig("synthetic-test-only"))
        themes = [{"change_ids": [change["id"]], "category": change["category"]}
                  for change in context["changes"] if change["kind"] == "substantive"]
        result = synthetic_synthesis(context, themes, "Compare")
        with patch.object(model, "_completion", return_value=coverage_transport(result)) as call:
            answer_out, report, checked = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(call.call_count, 1)
        self.assertEqual(report["strategy"], "whole_compact")
        self.assertEqual(len(report["model_interpreted_ids"]), 23)
        self.assertTrue(report["complete"])
        self.assertEqual(checked, context)
        self.assertEqual(answer_out["change_groups"][0]["kind"], "substantive")
        messages, schema = call.call_args.args[:2]
        self.assertEqual(set(schema["properties"]["coverage"]["required"]),
                         set(report["model_interpreted_ids"]))
        self.assertNotIn("change_ids", schema["properties"]["change_groups"]["items"]["properties"])
        payload = json.loads(messages[1]["content"].split("\n", 1)[1])
        self.assertLess(len(messages[1]["content"]), 45000)
        self.assertEqual(len(payload["changes"]), 23)
        self.assertNotIn("sources", payload)
        self.assertIn("⟦", payload["changes"][0]["new_changed_spans"])
        for item in payload["changes"]:
            for side in ("old", "new"):
                for span in context["comparison_diffs"][item["id"]][side]:
                    if span["kind"] != "equal":
                        self.assertIn(f"⟦{span['text']}⟧", item[f"{side}_changed_spans"])
        with patch.object(model, "_completion") as skipped:
            self.assertIsNone(model.complete_comparison(context, "Compare", character_budget=10))
        skipped.assert_not_called()

    def test_incomplete_whole_comparison_gets_one_complete_correction(self):
        context = self.context(many_changes(23))
        model = ModelClient(ModelConfig("synthetic-test-only"))
        changes = [change for change in context["changes"] if change["kind"] == "substantive"]
        initial = coverage_transport(synthetic_synthesis(context, [
            {"category": changes[0]["category"], "change_ids": [change["id"] for change in changes[:5]]}
        ], "Compare"))
        complete = coverage_transport(synthetic_synthesis(context, [
            {"category": changes[0]["category"], "change_ids": [change["id"] for change in changes]}
        ], "Compare"))
        with patch.object(model, "_completion", side_effect=[initial, complete]) as call:
            result, report, checked = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(call.call_count, 2)
        self.assertTrue(report["complete"])
        self.assertTrue(report["coverage_repaired"])
        self.assertEqual(set(result["change_groups"][0]["change_ids"]),
                         {change["id"] for change in changes})
        self.assertEqual(checked, context)
        self.assertIn("complete replacement", call.call_args.args[0][-1]["content"])
        self.assertIn("CHG-23", call.call_args.args[0][-1]["content"])

    def test_incomplete_whole_comparison_stays_unpublished_after_one_correction(self):
        context = self.context(many_changes(23))
        model = ModelClient(ModelConfig("synthetic-test-only"))
        changes = [change for change in context["changes"] if change["kind"] == "substantive"]
        incomplete = coverage_transport(synthetic_synthesis(context, [
            {"category": changes[0]["category"], "change_ids": [change["id"] for change in changes[:5]]}
        ], "Compare"))
        with patch.object(model, "_completion", return_value=incomplete) as call:
            with self.assertRaisesRegex(ChatError, "did not assign every supplied change"):
                interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(call.call_count, 2)

    def test_synthesis_transport_uses_bounded_validated_themes_not_full_sources(self):
        context = self.context(many_changes(3))
        model = ModelClient(ModelConfig("synthetic-test-only"))
        themes = [{"change_ids": [c["id"]], "category": c["category"],
                   "title": "Checked theme", "before": "Earlier rule", "after": "Later rule"}
                  for c in context["changes"] if c["kind"] == "substantive"]
        with patch.object(model, "_completion", return_value=synthetic_synthesis(context, themes, "Compare")) as call:
            model.synthesize_comparison(context, themes, "Compare")
        messages, schema = call.call_args.args[:2]
        payload = json.loads(messages[1]["content"].split("\n", 1)[1])
        self.assertNotIn("sources", payload)
        self.assertEqual(payload["validated_batch_themes"], themes)
        self.assertEqual(set(schema["properties"]["change_groups"]["items"]["properties"]["change_ids"]["items"]["enum"]),
                         {c["id"] for c in context["changes"] if c["kind"] == "substantive"})

    def test_final_synthesis_failure_does_not_publish_partial_conclusion(self):
        context = self.context(many_changes(3))
        model = self.model()
        model.synthesize_comparison.side_effect = ChatError("Synthesis unavailable", 503)
        report = None
        for _ in range(3):
            answer_out, report, checked = interpret(context, model, [], "Compare",
                                                    policy=ComparisonPolicy(changes_per_batch=2), previous=report)
        self.assertEqual(len(report["model_interpreted_ids"]), 3)
        self.assertFalse(report["complete"])
        self.assertEqual(report["synthesis"]["status"], "failed")
        self.assertTrue(report["can_continue"])
        self.assertFalse(answer_out["change_groups"])
        self.assertEqual(checked["changes"], [])
        _, exhausted, _ = interpret(context, model, [], "Compare",
                                    policy=ComparisonPolicy(changes_per_batch=2), previous=report)
        self.assertFalse(exhausted["can_continue"])
        self.assertEqual(model.complete.call_count, 2)

    def test_failed_synthesis_retry_reuses_interpreted_batches(self):
        context = self.context(many_changes(3))
        model = self.model()
        good = model.synthesize_comparison.side_effect
        attempts = []
        def once(ctx, themes, question):
            attempts.append(len(themes))
            if len(attempts) == 1:
                raise ChatError("Temporary synthesis failure", 503)
            return good(ctx, themes, question)
        model.synthesize_comparison.side_effect = once
        report = None
        for _ in range(4):
            result, report, _ = interpret(context, model, [], "Compare",
                                          policy=ComparisonPolicy(changes_per_batch=2), previous=report)
        self.assertTrue(report["complete"])
        self.assertEqual(model.complete.call_count, 2)
        self.assertEqual(len(attempts), 2)
        self.assertIn("Comparison complete:", result["summary"])

    def test_final_synthesis_rejects_missing_or_cross_category_coverage(self):
        context = self.context(many_changes(3))
        model = self.model()
        model.synthesize_comparison.side_effect = lambda ctx, themes, question: {
            **synthetic_synthesis(ctx, themes, question), "change_groups": [
                {"title": "Incomplete", "before": "Original wording.",
                 "after": "Updated wording.", "change_ids": [ctx["changes"][0]["id"]]}],
        }
        report = None
        for _ in range(3):
            answer_out, report, _ = interpret(context, model, [], "Compare",
                                              policy=ComparisonPolicy(changes_per_batch=2), previous=report)
        self.assertEqual(report["synthesis"]["status"], "failed")
        self.assertEqual(report["synthesis"]["error_stage"], "comparison_validation")
        self.assertFalse(report["complete"])
        self.assertFalse(answer_out["change_groups"])

    def test_long_hunk_is_pending_not_silently_truncated(self):
        context = self.context(many_changes(1))
        context["sources"][0]["text"] = "Very long original clause." * 3000
        model = self.model()
        _, report, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(report["pending_ids"], ["CHG-01"])
        self.assertEqual(report["oversized"][0]["reason"], "single_hunk_source_budget")
        self.assertFalse(model.complete.called)
        self.assertGreater(len(context["sources"][0]["text"]), 18000)

    def test_long_batch_binds_all_original_sources_without_fixed_citation_cap(self):
        context = self.context(many_changes(20))
        change = context["changes"][0]
        original = next(source for source in context["sources"] if source["id"] == change["old_sources"][0])
        for i in range(5):
            source_id = f"{original['id']}-extra-{i}"
            change["old_sources"].append(source_id)
            context["sources"].append({**original, "id": source_id})
        generated, report, _ = interpret(context, self.model(), [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(len(report["model_interpreted_ids"]), 20, report["batches"])
        expected = {source_id for item in context["changes"] for side in ("old_sources", "new_sources")
                    for source_id in item[side]}
        self.assertGreater(len(expected), 40)
        self.assertEqual(set(generated["change_groups"][0]["citations"]), expected)

    def test_model_failure_leaves_full_computed_scope_and_explicit_failed_batch(self):
        context = self.context(many_changes(2))
        model = self.model()
        model.complete.side_effect = ChatError("Synthetic failure")
        _, report, _ = interpret(context, model, [], "Compare", policy=ComparisonPolicy())
        self.assertEqual(report["computed_changes"], 2)
        self.assertEqual(report["batches"][0]["status"], "failed")
        self.assertEqual(len(report["pending_ids"]), 2)

    def test_failed_batch_does_not_block_unattempted_batches_or_retry_forever(self):
        context = self.context(many_changes(3))
        model = self.model()
        complete = model.complete.side_effect
        attempted = []

        def sometimes_fails(checked, history, question):
            ids = [change["id"] for change in checked["changes"]]
            attempted.extend(ids)
            if ids == ["CHG-01"]:
                raise ChatError("Synthetic failure")
            return complete(checked, history, question)

        model.complete.side_effect = sometimes_fails
        report = None
        for _ in range(5):
            _, report, _ = interpret(context, model, [], "Compare",
                                     policy=ComparisonPolicy(changes_per_batch=1), previous=report)
        self.assertEqual(attempted, ["CHG-01", "CHG-02", "CHG-03", "CHG-01"])
        self.assertEqual(report["model_interpreted_ids"], ["CHG-02", "CHG-03"])
        self.assertEqual(report["pending_ids"], ["CHG-01"])
        self.assertFalse(report["can_continue"])
        self.assertEqual(report["batches"][0]["error_stage"], "model_response")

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

    def test_chat_resumes_matching_request_after_an_intervening_comparison(self):
        model = self.model()
        service = ChatService(many_changes(3), self.root / "sessions", model)
        service.comparison_policy = ComparisonPolicy(changes_per_batch=1)
        session_id = service.store.create()["id"]
        reports = [
            service.ask(session_id, question, mode="change_summary")["turns"][-1]["comparison_work"]
            for question in ("Compare", "Compare the revisions", "Compare")
        ]
        self.assertNotEqual(reports[0]["request_key"], reports[1]["request_key"])
        self.assertEqual(reports[0]["request_key"], reports[2]["request_key"])
        self.assertEqual(reports[2]["model_interpreted_ids"], ["CHG-01", "CHG-02"])
        self.assertEqual(model.complete.call_count, 3)


if __name__ == "__main__":
    unittest.main()
