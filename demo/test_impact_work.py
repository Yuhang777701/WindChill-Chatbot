from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from analysis import compare
from chat import ChatService, EvidenceIndex, validate_answer
from impact_work import ImpactPolicy, bind_checks, context, finish, for_model, insufficient_answer
from llm import ChatError, ModelClient, ModelConfig
from test_chat import answer_for
from test_comparison_work import many_changes
from test_diagnostics import case_data
from test_wrs import BASE, FixtureTransport, WrsClient
from wrs import prepare_case


def checked_answer(bundle, history=None, question=""):
    answer = answer_for(bundle)
    answer["pair_checks"] = {
        row["id"]: {"status": "checked", "reason": "Synthetic processing check, not business clearance.",
                    "citations": [*[key for ids in row["required_parent_sources"].values() for key in ids],
                                  row["source_ids"][0]]}
        for row in bundle["impact_work"]["pairs"] if row["status"] == "ready"
    }
    return answer


class ImpactWorkTests(unittest.TestCase):
    def setUp(self):
        self.data = case_data()
        self.index = EvidenceIndex(self.data)

    def bundle(self, policy=ImpactPolicy(), children=None):
        return context(self.index, self.data["changes"], self.data["children"] if children is None else children,
                       "maintenance requirements", policy)

    def test_every_requested_pair_has_status_separate_from_model_processing(self):
        before = deepcopy(self.data)
        bundle = self.bundle()
        work = bundle["impact_work"]
        self.assertEqual(len(work["pairs"]), len(self.data["changes"]) * 7)
        self.assertTrue(all(p["status"] == "ready" for p in work["pairs"]))
        self.assertTrue(all(p["model_status"] == "not_executed" for p in work["pairs"]))
        self.assertEqual(work["model_checked_pairs"], 0)
        self.assertEqual(self.data, before)

    def test_both_parent_versions_and_late_parent_exception_are_in_evidence(self):
        for parent in self.data["parents"].values():
            parent["blocks"][-1]["text"] = "Except Cloud System, a director must approve."
        self.data["changes"] = compare(*self.data["parents"].values(), generic=True)
        bundle = self.bundle()
        for role in ("parent_old", "parent_new"):
            self.assertTrue(any("Except Cloud System" in s["text"] for s in bundle["sources"] if s["role"] == role))
        pair = bundle["impact_work"]["pairs"][0]
        self.assertEqual(set(pair["required_parent_sources"]), {"old", "new"})
        self.assertEqual(pair["parent_context_completeness"]["new"], "provisional")

    def test_no_candidates_is_explicit_and_never_clearance(self):
        for child in self.data["children"]:
            for block in child["blocks"]:
                block["text"] = "zzzzz unrelated"
        bundle = self.bundle()
        self.assertTrue(bundle["impact_blocked"])
        self.assertTrue(all(p["status"] == "no_candidates" for p in bundle["impact_work"]["pairs"]))
        validate_answer(insufficient_answer(bundle), bundle)
        bad = insufficient_answer(bundle)
        bad["pair_checks"] = {}
        bad["documents"][0]["assessment"] = "no_direct_conflict_found"
        with self.assertRaises(ChatError):
            bind_checks(bad, bundle)

    def test_missing_child_text_keeps_its_work_items(self):
        self.data["children"][0]["blocks"] = []
        bundle = self.bundle()
        self.assertEqual(bundle["impact_work"]["pairs"][0]["status"], "missing_content")
        self.assertEqual(len(bundle["required_document_ids"]), 7)

    def test_budget_pending_does_not_disappear_or_become_no_impact(self):
        bundle = self.bundle(ImpactPolicy(max_ready_pairs=1))
        self.assertEqual([p["status"] for p in bundle["impact_work"]["pairs"]], ["ready"] + ["pending"] * 6)
        bad = checked_answer(bundle)
        bad["documents"][1]["assessment"] = "no_direct_conflict_found"
        with self.assertRaises(ChatError):
            bind_checks(bad, bundle)

    def test_joint_source_and_character_budgets_are_atomic(self):
        for policy in (ImpactPolicy(max_sources_per_pair=2), ImpactPolicy(max_characters_per_pair=1),
                       ImpactPolicy(max_characters=1), ImpactPolicy(max_sources=1)):
            bundle = self.bundle(policy)
            self.assertTrue(bundle["impact_blocked"])
            self.assertTrue(all(p["status"] == "pending" for p in bundle["impact_work"]["pairs"]))
            self.assertEqual(bundle["sources"], [])

    def test_reference_only_candidate_cannot_support_a_child_assessment(self):
        child = self.data["children"][0]
        child["blocks"] = [{**child["blocks"][0], "text": "Refer to P100."}]
        bundle = context(self.index, self.data["changes"], [child], "refer P100")
        self.assertEqual(bundle["impact_work"]["pairs"][0]["status"], "reference_only")
        self.assertTrue(bundle["impact_blocked"])

    def test_wrong_environment_is_rejected(self):
        self.data["children"][0]["provenance"]["origin"] = "https://other.invalid"
        with self.assertRaises(ChatError):
            self.bundle()

    def test_wrong_child_or_version_citation_is_rejected(self):
        bundle = self.bundle()
        for kind in ("child", "version", "parent_side"):
            bad = checked_answer(bundle)
            row = bundle["impact_work"]["pairs"][0]
            check = bad["pair_checks"][row["id"]]
            if kind == "child":
                check["citations"][-1] = bundle["impact_work"]["pairs"][1]["source_ids"][0]
            elif kind == "version":
                check["citations"][-1] = "D100_Z.9:P0001"
            else:
                check["citations"] = [row["required_parent_sources"]["new"][0], row["source_ids"][0]]
            with self.subTest(kind=kind), self.assertRaises(ChatError):
                bind_checks(bad, bundle)

    def test_selected_evidence_is_not_counted_as_a_model_check(self):
        bundle = self.bundle()
        self.assertEqual(finish(bundle)["model_checked_pairs"], 0)
        stripped = bind_checks(checked_answer(bundle), bundle)
        validate_answer(stripped, bundle)
        self.assertEqual(finish(bundle)["model_checked_pairs"], 7)
        self.assertNotIn("pair_checks", stripped)
        self.assertEqual(finish(bundle)["business_quality"], "unlabeled")

    def test_missing_pair_check_is_not_inferred_from_its_selected_sources(self):
        bundle = self.bundle()
        bad = checked_answer(bundle)
        bad["pair_checks"].pop(next(iter(bad["pair_checks"])))
        with self.assertRaises(ChatError):
            bind_checks(bad, bundle)

    def test_potential_impact_itself_requires_both_parent_sides_and_exact_child(self):
        bundle = self.bundle()
        pair = bundle["impact_work"]["pairs"][0]
        reply = checked_answer(bundle)
        core = [key for ids in pair["required_parent_sources"].values() for key in ids]
        reply["parent_changes"] = [{"change_id": pair["change_id"], "summary": "Synthetic changed rule.",
                                    "citations": core}]
        doc = reply["documents"][0]
        doc["assessment"] = "review_required"
        doc["potential_impacts"] = [{
            "change_id": pair["change_id"], "title": "Synthetic review", "reason": "Synthetic joint evidence test.",
            "recommended_action": "Request business review.", "citations": [*core, pair["source_ids"][0]],
        }]
        stripped = bind_checks(reply, bundle)
        validate_answer(stripped, bundle)
        for citations in (
            [pair["required_parent_sources"]["new"][0], pair["source_ids"][0]],
            [*core, bundle["impact_work"]["pairs"][1]["source_ids"][0]],
            [*core, "D100_Z.9:P0001"],
        ):
            bad = deepcopy(stripped)
            bad["documents"][0]["potential_impacts"][0]["citations"] = citations
            with self.assertRaises(ChatError):
                validate_answer(bad, bundle)

    def test_one_checked_change_cannot_clear_a_child_with_another_change_pending(self):
        self.data = many_changes(2)
        self.index = EvidenceIndex(self.data)
        bundle = self.bundle(ImpactPolicy(max_ready_pairs=1))
        reply = checked_answer(bundle)
        reply["documents"][0]["assessment"] = "no_direct_conflict_found"
        with self.assertRaises(ChatError):
            bind_checks(reply, bundle)

    def test_pair_identity_is_independent_of_other_requested_children(self):
        batch = self.bundle()["impact_work"]["pairs"][0]["id"]
        single = self.bundle(children=self.data["children"][:1])["impact_work"]["pairs"][0]["id"]
        self.assertEqual(batch, single)

    def test_model_scope_omits_large_pending_ledger_but_preserves_full_saved_work(self):
        bundle = self.bundle(ImpactPolicy(max_ready_pairs=1))
        model = for_model(bundle)
        self.assertEqual(len(model["impact_work"]["ready_pairs"]), 1)
        self.assertNotIn("pairs", model["impact_work"])
        self.assertEqual(len(bundle["impact_work"]["pairs"]), 7)

    def test_model_transport_requires_pair_checks_without_changing_assessment_labels(self):
        bundle = self.bundle()
        client = ModelClient(ModelConfig("synthetic-test-only"))
        with patch.object(client, "_completion", return_value=checked_answer(bundle)) as completion:
            client.complete(bundle, [], "Assess")
        output_schema = completion.call_args.args[1]
        self.assertIn("pair_checks", output_schema["required"])
        self.assertEqual(len(output_schema["properties"]["pair_checks"]["required"]), 7)
        for doc in output_schema["properties"]["documents"]["items"]["anyOf"]:
            self.assertTrue(set(doc["properties"]["assessment"]["enum"]).issubset(
                {"review_required", "no_direct_conflict_found", "insufficient_evidence"}))

    def test_chat_persists_checked_pairs_only_after_answer_validation(self):
        with tempfile.TemporaryDirectory() as root:
            client = Mock(config=ModelConfig("synthetic-test-only"), complete=Mock(side_effect=checked_answer))
            service = ChatService(self.data, Path(root), client)
            service.impact_policy = ImpactPolicy()
            session = service.store.create()
            result = service.ask(session["id"], "maintenance requirements", mode="impact_analysis")
            turn = result["turns"][-1]
            self.assertEqual(turn["impact_work"]["model_checked_pairs"], 7)
            self.assertEqual(client.complete.call_count, 1)

    def test_missing_acquisition_metadata_gets_pairs_without_a_fake_original_hash(self):
        self.data["children"] = []
        self.data["missing_children"] = [{"number": "MISSING", "version": "C.1", "stage": "acquisition_parsing"}]
        self.index = EvidenceIndex(self.data)
        bundle = self.bundle()
        self.assertEqual(bundle["impact_work"]["requested_pairs"], 1)
        self.assertEqual(bundle["impact_work"]["pairs"][0]["status"], "missing_content")
        self.assertEqual(bundle["documents"][0]["sha256"], "unknown")
        self.assertEqual(bundle["sources"], [])
        validate_answer(insufficient_answer(bundle), bundle)

    def test_wrs_partial_child_failure_does_not_discard_successful_parent_diff(self):
        with tempfile.TemporaryDirectory() as root:
            transport = FixtureTransport()
            transport.fail_file = "3"
            data = prepare_case(WrsClient(BASE, transport), Path(root), {
                "number": "P100", "old_version": "A.1", "new_version": "B.1",
                "children": [{"number": "D100", "version": "C.1"}],
            }, lambda message: None, allow_partial_children=True, allow_batched_changes=True)
            self.assertEqual(len(data["changes"]), 1)
            self.assertEqual(data["children"], [])
            self.assertEqual(data["missing_children"][0]["number"], "D100")
            bundle = context(EvidenceIndex(data), data["changes"], [], "Assess")
            self.assertEqual(bundle["impact_work"]["requested_pairs"], 1)
            self.assertEqual(bundle["impact_work"]["pairs"][0]["status"], "missing_content")

    def test_wrs_new_batched_path_keeps_more_than_forty_diffs_upstream(self):
        with tempfile.TemporaryDirectory() as root:
            transport = FixtureTransport()
            with patch("wrs.build", return_value=many_changes()):
                data = prepare_case(WrsClient(BASE, transport), Path(root), {
                    "number": "P100", "old_version": "A.1", "new_version": "B.1", "children": [],
                }, lambda message: None, allow_batched_changes=True)
            self.assertEqual(len(data["changes"]), 51)


if __name__ == "__main__":
    unittest.main()
