from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from analysis import compare
from chat import ChatService, EvidenceIndex, validate_answer
from documents import extract
from impact_work import (ImpactPolicy, _merge_impact_answers, _technical_query,
                         bind_checks, context, finish, for_model, impact_batches,
                         insufficient_answer, reconcile_batch_coverage, scoped_impact_context)
from llm import ChatError, ModelClient, ModelConfig
from test_chat import answer_for
from test_comparison_work import many_changes
from test_diagnostics import case_data
from test_format_support import xls_bytes
from test_wrs import BASE, FixtureTransport, WrsClient
from wrs import prepare_case


def checked_answer(bundle, history=None, question=""):
    answer = answer_for(bundle)
    answer["pair_checks"] = {
        row["id"]: {
            "status": "checked", "reason": "Synthetic processing check; product/process/unit applicability reconciled, not business clearance.",
            "impact_level": "medium",
            "parent_change": {"old_requirement": "Prior supplied clause.",
                              "new_requirement": "Updated supplied clause."},
            "child_rule": {"quoted_rule": "Current child clause.", "source_ids": [row["source_ids"][0]]},
            "comparability": {"scope_match": True, "note": "Same product/process/defect applicability."},
            "relationship": "potential_dependency", "recommendation": "Review and verify.",
            "citations": [*[key for ids in row["required_parent_sources"].values() for key in ids],
                          row["source_ids"][0]],
        }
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

    def test_legacy_xls_child_can_enter_downstream_impact_work(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "D100_A.1.xls"
            path.write_bytes(xls_bytes())
            child = extract(path, "child")
        child["provenance"] = {
            **self.data["children"][0]["provenance"],
            "sha256": child["sha256"],
        }
        bundle = context(self.index, self.data["changes"], [child], "maintenance requirements")
        self.assertEqual(len(bundle["impact_work"]["pairs"]), len(self.data["changes"]))
        self.assertTrue(all(pair["document_id"] == child["id"] for pair in bundle["impact_work"]["pairs"]))

    def test_missing_child_text_keeps_its_work_items(self):
        self.data["children"][0]["blocks"] = []
        bundle = self.bundle()
        self.assertEqual(bundle["impact_work"]["pairs"][0]["status"], "missing_content")
        self.assertEqual(len(bundle["required_document_ids"]), 7)

    def test_budget_pending_does_not_disappear_or_become_no_impact(self):
        bundle = self.bundle(ImpactPolicy(max_ready_pairs=1))
        self.assertEqual([p["status"] for p in bundle["impact_work"]["pairs"]], ["ready"] + ["deferred"] * 6)
        bad = checked_answer(bundle)
        bad["documents"][1]["assessment"] = "no_direct_conflict_found"
        with self.assertRaises(ChatError):
            bind_checks(bad, bundle)

    def test_joint_source_and_character_budgets_are_atomic(self):
        for policy in (ImpactPolicy(max_sources_per_pair=2), ImpactPolicy(max_characters_per_pair=1),
                       ImpactPolicy(max_run_characters=1, max_characters=1, max_characters_per_pair=1),
                       ImpactPolicy(max_sources=1)):
            bundle = self.bundle(policy)
            self.assertTrue(bundle["impact_blocked"])
            self.assertTrue(all(p["status"] == "deferred" for p in bundle["impact_work"]["pairs"]))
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

    def test_pair_check_rejects_extra_sibling_sources(self):
        bundle = self.bundle()
        pair, sibling = bundle["impact_work"]["pairs"][:2]
        self.assertNotEqual(pair["document_id"], sibling["document_id"])
        for field in ("citations", "child_rule"):
            answer = checked_answer(bundle)
            target = answer["pair_checks"][pair["id"]]
            if field == "citations":
                target["citations"].append(sibling["source_ids"][0])
            else:
                target["child_rule"]["source_ids"].append(sibling["source_ids"][0])
            with self.subTest(field=field), self.assertRaisesRegex(ChatError, "own child|own parent"):
                bind_checks(answer, bundle)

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

    def test_model_scope_slimes_sources_to_the_fields_the_model_can_read_and_cite(self):
        bundle = self.bundle()
        sources = bundle["sources"]
        self.assertTrue(sources, "test needs source objects to slim")
        self.assertTrue(any("provenance" in source or "location_metadata" in source for source in sources),
                        "fixture sources should carry heavy metadata for this assertion")
        model = for_model(scoped_impact_context(bundle, [
            pair["id"] for pair in bundle["impact_work"]["pairs"] if pair["status"] == "ready"
        ]))
        for source in model["sources"]:
            self.assertEqual(set(source.keys()), {"id", "document_id", "text"})
        self.assertEqual({s["id"] for s in model["sources"]},
                         {s["id"] for s in sources if s["id"] in {_["id"] for _ in model["sources"]}})
        # The parent bundle keeps the full metadata for validation/snapshot use.
        self.assertTrue(any("provenance" in source or "location_metadata" in source for source in bundle["sources"]))

    def test_model_transport_requires_pair_checks_without_changing_assessment_labels(self):
        bundle = self.bundle()
        client = ModelClient(ModelConfig("synthetic-test-only"))
        def scoped_reply(messages, output_schema, kind, limit, timeout):
            ids = list(output_schema["properties"]["pair_checks"]["properties"])
            return checked_answer(scoped_impact_context(bundle, ids))
        with patch.object(client, "_completion", side_effect=scoped_reply) as completion:
            client.complete(bundle, [], "Assess")
        output_schema = completion.call_args.args[1]
        self.assertIn("pair_checks", output_schema["required"])
        self.assertLessEqual(len(output_schema["properties"]["pair_checks"]["required"]), 2)
        pair_rules = output_schema["properties"]["pair_checks"]["properties"].values()
        self.assertTrue(all(rule == {"$ref": "#/$defs/pair_check"} for rule in pair_rules))
        doc = output_schema["properties"]["documents"]["items"]
        self.assertEqual(set(doc["properties"]["assessment"]["enum"]),
                         {"review_required", "no_direct_conflict_found", "insufficient_evidence"})

    def test_paired_impact_schema_does_not_repeat_source_ids_for_each_pair(self):
        import json
        bundle = self.bundle()
        client = ModelClient(ModelConfig("synthetic-test-only"))
        bundle["bind_impact_citations"] = True
        def scoped_reply(messages, output_schema, kind, limit, timeout):
            ids = list(output_schema["properties"]["pair_checks"]["properties"])
            response = checked_answer(scoped_impact_context(bundle, ids))
            for doc in response["documents"]:
                for impact in doc["potential_impacts"]:
                    impact.pop("citations", None)
            return response
        with patch.object(client, "_completion", side_effect=scoped_reply) as completion:
            client.complete(bundle, [], "Assess")
        output_schema = completion.call_args.args[1]
        source_id = output_schema["$defs"]["source_id"]["enum"][0]
        self.assertEqual(json.dumps(output_schema).count(json.dumps(source_id)), 1)
        impact = output_schema["properties"]["documents"]["items"]["properties"]["potential_impacts"]["items"]
        self.assertNotIn("citations", impact["required"])

    def test_paired_impact_rejects_mixed_version_document_citations_locally(self):
        bundle = self.bundle()
        answer = bind_checks(checked_answer(bundle), bundle)
        parent = next(source["id"] for source in bundle["sources"] if source["role"] == "parent_new")
        for add_wrong_source in (
            lambda doc: doc["citations"].append(parent),
            lambda doc: doc["relevant_areas"].append(
                {"text": "Other source", "citations": [doc["citations"][0], parent]}
            ),
        ):
            wrong = deepcopy(answer)
            add_wrong_source(wrong["documents"][0])
            with self.assertRaisesRegex(ChatError, "only their own downstream version"):
                validate_answer(wrong, bundle)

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

    def test_chat_validates_scoped_batches_and_persists_resumable_work(self):
        with tempfile.TemporaryDirectory() as root:
            client = ModelClient(ModelConfig("synthetic-test-only"))
            service = ChatService(self.data, Path(root), client)
            service.impact_policy = ImpactPolicy(max_pairs_per_batch=1)
            question = "maintenance requirements"
            bundle = service.index.context(question, mode="impact_analysis",
                                           impact_policy=service.impact_policy)
            attempts = []

            def generate(messages, output_schema, kind, limit, timeout):
                ids = list(output_schema["properties"]["pair_checks"]["properties"])
                attempts.extend(ids)
                return checked_answer(scoped_impact_context(bundle, ids))

            with patch.object(client, "_completion", side_effect=generate):
                session_id = service.store.create()["id"]
                turn = service.ask(session_id, question, mode="impact_analysis")["turns"][-1]
            self.assertEqual(turn["status"], "complete")
            self.assertGreater(len(turn["impact_batch_runs"]), 1)
            self.assertEqual(set(attempts), {pair["id"] for pair in bundle["impact_work"]["pairs"]
                                             if pair["status"] == "ready"})
            self.assertEqual(turn["impact_work"]["model_processed_pairs"], len(attempts))
            self.assertNotIn("pair_checks", turn["answer"])
            self.assertTrue(turn["impact_batch_progress"]["results"])

    def test_chat_retries_failed_pair_without_losing_prior_validated_batches(self):
        with tempfile.TemporaryDirectory() as root:
            client = ModelClient(ModelConfig("synthetic-test-only"))
            service = ChatService(self.data, Path(root), client)
            service.impact_policy = ImpactPolicy(max_pairs_per_batch=1)
            question = "maintenance requirements"
            bundle = service.index.context(question, mode="impact_analysis",
                                           impact_policy=service.impact_policy)
            fail_id = impact_batches(bundle, service.impact_policy)[0][1][0]
            attempted = []
            reject = [True]

            def generate(messages, output_schema, kind, limit, timeout):
                ids = list(output_schema["properties"]["pair_checks"]["properties"])
                attempted.extend(ids)
                if reject[0] and fail_id in ids:
                    raise ChatError("temporary failure", 503)
                scoped = scoped_impact_context(bundle, ids)
                answer = checked_answer(scoped)
                if fail_id not in ids:
                    pair = next(pair for pair in scoped["impact_work"]["pairs"] if pair["id"] in ids)
                    core = [source for side in pair["required_parent_sources"].values() for source in side]
                    answer["parent_changes"] = [{"change_id": pair["change_id"],
                                                  "summary": "Synthetic changed rule.", "citations": core}]
                    doc = next(doc for doc in answer["documents"] if doc["document_id"] == pair["document_id"])
                    doc["assessment"] = "review_required"
                    doc["potential_impacts"] = [{
                        "change_id": pair["change_id"], "title": "Synthetic review",
                        "reason": "Synthetic joint evidence test.",
                        "recommended_action": "Request business review.",
                        "citations": [*core, pair["source_ids"][0]],
                    }]
                return answer

            with patch.object(client, "_completion", side_effect=generate):
                session_id = service.store.create()["id"]
                first = service.ask(session_id, question, mode="impact_analysis")["turns"][-1]
                self.assertEqual(first["status"], "complete")
                self.assertTrue(any(run["status"] == "failed" for run in first["impact_batch_runs"]))
                validated = first["impact_work"]["model_processed_pairs"]
                self.assertGreater(validated, 0)
                reject[0] = False
                attempted.clear()
                second = service.ask(session_id, question, mode="impact_analysis")["turns"][-1]
            self.assertEqual(second["status"], "complete")
            self.assertEqual(attempted, [fail_id])
            self.assertEqual(second["impact_work"]["model_processed_pairs"], validated + 1)
            self.assertNotIn("pair_checks", second["answer"])
            retained_impacts = [impact for doc in second["answer"]["documents"]
                                for impact in doc["potential_impacts"]]
            self.assertEqual(len(retained_impacts), validated)
            self.assertTrue(any(doc["assessment"] == "review_required"
                                for doc in second["answer"]["documents"]))
            self.assertTrue(any(run["status"] == "reused" for run in second["impact_batch_runs"]),
                            (first.get("impact_batch_progress", {}).get("request_key"),
                             second.get("impact_batch_progress", {}).get("request_key"),
                             [(run["status"], run.get("failure_reason")) for run in second["impact_batch_runs"]]))

    def test_impact_discloses_unfinished_parent_comparison(self):
        with tempfile.TemporaryDirectory() as root:
            client = Mock(config=ModelConfig("synthetic-test-only"),
                          complete=Mock(side_effect=checked_answer))
            service = ChatService(self.data, Path(root), client)
            service.impact_policy = ImpactPolicy()
            session = service.store.create()
            session["turns"].append({
                "status": "complete", "question": "Compare", "mode": "change_summary",
                "answer": {"summary": "Comparison pending.", "change_groups": []},
                "comparison_work": {"computed_change_ids": [c["id"] for c in self.data["changes"]],
                                    "pending_ids": [self.data["changes"][0]["id"]], "complete": False},
            })
            service.store.save(session)
            result = service.ask(session["id"], "maintenance requirements", mode="impact_analysis")
            limitations = result["turns"][-1]["answer"]["limitations"]
            self.assertTrue(any("Parent comparison has 1 uninterpreted" in item for item in limitations))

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

    def test_scale_depth_gate_keeps_small_set_deep_and_large_set_shallow(self):
        # Default gate (depth_gate_min_pairs=16) is inactive for this small
        # downstream set: every requested pair is deep model-graded.
        small = self.bundle()
        self.assertGreater(small["impact_work"]["ready_pairs"], 0)
        modelable = [p for p in small["impact_work"]["pairs"]
                     if p["status"] in {"ready", "skipped_for_depth"}]
        self.assertTrue(modelable)
        self.assertTrue(all(p["status"] == "ready" for p in modelable))

        # Force the gate active (depth_gate_min_pairs=2): changes at/above
        # min_depth_priority become shallow (bookkept, not model-graded) with a
        # manual-review annex.
        gate = self.bundle(ImpactPolicy(depth_gate_min_pairs=2))
        self.assertEqual(gate["impact_work"]["ready_pairs"], 0)
        skipped = [p for p in gate["impact_work"]["pairs"]
                   if p["status"] == "skipped_for_depth"]
        self.assertTrue(skipped)
        self.assertTrue(all(p["model_status"] == "not_executed" for p in skipped))
        self.assertTrue(gate["impact_work"]["shallow_review"])
        self.assertTrue(gate["impact_work"]["shallow_documents"])
        # Shallow pairs must never be claimed as model-clearance.
        for p in skipped:
            self.assertEqual(p.get("status"), "skipped_for_depth")

    def test_parallel_batches_stay_concurrent_deterministic_and_complete(self):
        with tempfile.TemporaryDirectory() as root:
            client = ModelClient(ModelConfig("synthetic-test-only"))
            # parallel_batches default (3) drives several batches concurrently.
            service = ChatService(self.data, Path(root), client)
            # One pair per batch forces several batches so the parallel driver runs.
            service.impact_policy = ImpactPolicy(max_pairs_per_batch=1)
            question = "maintenance requirements"
            bundle = service.index.context(question, mode="impact_analysis",
                                           impact_policy=service.impact_policy)
            ready = [p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"]
            self.assertGreater(len(ready), 1)
            lock = threading.Lock()
            in_flight = 0
            peak = 0
            done_ids = []
            sleep = 0.05

            def generate(messages, output_schema, kind, limit, timeout):
                nonlocal in_flight, peak
                ids = list(output_schema["properties"]["pair_checks"]["properties"])
                with lock:
                    in_flight += 1
                    peak = max(peak, in_flight)
                try:
                    time.sleep(sleep)
                    scoped = scoped_impact_context(bundle, ids)
                    answer = checked_answer(scoped)
                    with lock:
                        done_ids.extend(ids)
                    return answer
                finally:
                    with lock:
                        in_flight -= 1

            with patch.object(client, "_completion", side_effect=generate):
                session_id = service.store.create()["id"]
                turn = service.ask(session_id, question, mode="impact_analysis")["turns"][-1]
            self.assertEqual(turn["status"], "complete")
            # Overlapping model calls prove the batches ran concurrently.
            self.assertGreater(peak, 1)
            # Every ready pair was model-graded exactly once, regardless of order.
            self.assertEqual(len(done_ids), len(ready))
            self.assertEqual(set(done_ids), set(ready))
            # Batch runs are recorded in submission order and all completed.
            runs = turn["impact_batch_runs"]
            self.assertEqual([r["batch"] for r in runs], list(range(1, len(ready) + 1)))
            self.assertTrue(all(r["status"] == "completed" for r in runs))
            # The persisted answer is the deterministic merge of every batch.
            self.assertEqual(turn["impact_work"]["model_processed_pairs"], len(ready))

    def test_concurrent_batches_do_not_mutate_shared_context_while_workers_read(self):
        import impact_work

        def make_hook(real, n_batches):
            # Each worker must align at a barrier before reading the shared context so all
            # batches' reads overlap. We size the worker pool to admit every batch at once
            # (parallel_batches >= #batches), so the barrier over all batches releases exactly
            # once and every worker participates in that single wave. Barred = the worker that
            # completes the barrier (the last to arrive); it records how many batch results the
            # DRIVER has already applied to the shared context immediately before its own read.
            # The fixed driver waits for every worker, so "applied_before_last_read" is always
            # 0. The old driver applied each completed batch between future.result() calls
            # while sibling workers were still inside their read (deepcopy of context), which
            # surfaced as "dictionary changed size during iteration" on real large impact sets.
            barrier = threading.Barrier(n_batches)
            arrivals = 0
            arrivals_lock = threading.Lock()
            recorded = {}

            def hook(context, pair_ids):
                nonlocal arrivals
                with arrivals_lock:
                    arrivals += 1
                    am_last = arrivals == n_batches
                barrier.wait()
                if am_last:
                    time.sleep(0.05)  # stay inside the read window of the other workers
                    recorded["applied_before_last_read"] = len(context.get("impact_batch_runs", []) or [])
                return real(context, pair_ids)

            hook.recorded = recorded
            return hook

        with tempfile.TemporaryDirectory() as root:
            import math
            service = ChatService(self.data, Path(root), ModelClient(ModelConfig("synthetic-test-only")))
            service.impact_policy = ImpactPolicy(max_pairs_per_batch=1)
            question = "maintenance requirements"
            bundle = service.index.context(question, mode="impact_analysis",
                                           impact_policy=service.impact_policy)
            ready = [p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"]
            self.assertGreater(len(ready), 1)
            # Race test uses a pool of every batch (parallel_batches >= #batches) so all
            # batches run in one concurrent wave; barrier size = #batches releases exactly once.
            pool_size = math.ceil(len(ready) / 1)  # batches == ready-pair count (1 pair/batch)
            client = service.client
            client.config = ModelConfig("synthetic-test-only", parallel_batches=pool_size)
            bundle = service.index.context(question, mode="impact_analysis",
                                           impact_policy=service.impact_policy)
            ready = [p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"]
            real_scoped = impact_work.scoped_impact_context
            hook = make_hook(real_scoped, pool_size)

            def generate(messages, output_schema, kind, limit, timeout):
                ids = list(output_schema["properties"]["pair_checks"]["properties"])
                scoped = real_scoped(bundle, ids)
                return checked_answer(scoped)

            with patch.object(client, "_completion", side_effect=generate):
                with patch.object(impact_work, "scoped_impact_context", side_effect=hook):
                    session_id = service.store.create()["id"]
                    turn = service.ask(session_id, question, mode="impact_analysis")["turns"][-1]
            self.assertEqual(turn["status"], "complete")
            self.assertEqual(hook.recorded.get("applied_before_last_read"), 0)

class TechnicalRetrievalTests(unittest.TestCase):
    """Iteration 2: unit-scoped queries target the current Child rule."""

    def _inventory(self, unit_categories):
        from change_inventory import build_inventory
        change = {
            "id": "CHG-99", "operation": "replace", "category": "content",
            "title": "Extracted text change", "action": "", "old_text": "old",
            "new_text": "Miss 1 Column >= 5 Sliders -> Rework  Chemical stain IRC >= 5 Sliders -> Rework",
            "old_blocks": [], "new_blocks": [], "diff": {},
        }
        return build_inventory([change]), ["CHG-99"]

    def test_technical_change_yields_unit_query(self):
        data = case_data()
        change = {"id": "CHG-04", "category": "content",
                  "new_text": "Defect mode >= 5 Sliders -> Rework", "old_text": "Defect mode"}
        units = [{"id": "CHG-04#D1", "parent_change_id": "CHG-04", "category": "disposition_rule",
                  "new_text": "Defect mode >= 5 Sliders -> Rework", "old_text": "", "coverage": "analyzed"}]
        data["change_inventory"] = {"per_change": [
            {"change_id": "CHG-04", "units": units}]}
        query = _technical_query(data, change, "maintenance requirements")
        self.assertIsNotNone(query)
        self.assertIn("rework", query)
        self.assertIn("slider", query)

    def test_change_without_technical_units_keeps_whole_hunk_fallback(self):
        # No inventory entry -> None so impact_work falls back to change_query.
        data = case_data()
        change = {"id": "CHG-99", "category": "content", "new_text": "x", "old_text": ""}
        self.assertIsNone(_technical_query(data, change, "q"))

    def test_later_technical_change_is_admitted_before_cover_under_budget(self):
        from change_inventory import build_inventory
        data = case_data()
        for side, revision in (("old", "A"), ("new", "B")):
            blocks = data["parents"][side]["blocks"]
            blocks[0]["text"] = "Revision: " + revision + " Seagate Internal"
            blocks[7]["text"] = (
                "Defect mode >= 15 Sliders -> Rework" if side == "old"
                else "Defect mode >= 5 Sliders -> Rework"
            )
        data["changes"] = compare(*data["parents"].values(), generic=True)
        data["change_inventory"] = build_inventory(data["changes"])
        child = data["children"][0]
        child["blocks"][7]["text"] = "Defect mode >= 15 Sliders -> Rework"
        index = EvidenceIndex(data)
        index.task_rank = Mock(return_value=[{**child["blocks"][7], "score": 1.0}])
        bundle = context(index, data["changes"], [child],
                         "downstream impact", ImpactPolicy(max_ready_pairs=1))
        ready = [p for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"]
        self.assertEqual([p["change_id"] for p in ready], ["CHG-02"])
        self.assertEqual(bundle["impact_work"]["requested_pairs"], 2)

    def test_priority5_furniture_changes_are_deferred_for_manual_review_not_modeled(self):
        from change_inventory import build_inventory, change_priority
        data = case_data()
        for side, revision in (("old", "A"), ("new", "B")):
            blocks = data["parents"][side]["blocks"]
            # cover-page printout furniture (matches NOISE_TOKEN_HINTS -> priority 5)
            blocks[0]["text"] = (
                "No Describing Parts Printed on: 01 Jan 2020 at 00:00 GMT+08:00; "
                "Released (Prod Rel); " + revision + ".1; SEAGATE INTERNAL (Low Risk)"
            )
            # genuine rule change (no noise hint -> priority 3)
            blocks[7]["text"] = (
                "Defect mode >= 15 Sliders -> Rework" if side == "old"
                else "Defect mode >= 5 Sliders -> Rework"
            )
        data["changes"] = compare(*data["parents"].values(), generic=True)
        data["change_inventory"] = build_inventory(data["changes"])
        child = data["children"][0]
        child["blocks"][7]["text"] = "Defect mode >= 5 Sliders -> Rework"
        index = EvidenceIndex(data)
        index.task_rank = Mock(return_value=[{**child["blocks"][7], "score": 1.0}])
        bundle = context(index, data["changes"], [child], "downstream impact")

        by_change = {}
        for row in bundle["impact_work"]["pairs"]:
            by_change.setdefault(row["change_id"], []).append(row)
        for change in data["changes"]:
            prio = change_priority(change, data["change_inventory"])
            rows = by_change.get(change["id"], [])
            if prio == 5:
                self.assertTrue(rows, f"{change['id']} should still be bookkept")
                for row in rows:
                    self.assertEqual(row["status"], "deferred")
                    self.assertEqual(row["reason"], "priority_5_noise_manual_review")
                    self.assertEqual(row["model_status"], "not_executed")
            else:
                self.assertNotIn(
                    "priority_5_noise_manual_review",
                    {row.get("reason") for row in rows},
                    f"{change['id']} is priority {prio} and must not be furniture-deferred",
                )
        # priority-5 changes surface in the manual-review annex
        annex = {item["change_id"] for item in bundle["deferred_noise"]}
        furniture = next(c for c in data["changes"]
                         if "Printed on:" in c.get("new_text", "") or "Printed on:" in c.get("old_text", ""))
        self.assertEqual(change_priority(furniture, data["change_inventory"]), 5)
        self.assertIn(furniture["id"], annex)
        # a genuine defect-rule change (defect_threshold, priority 0) is not
        # treated as furniture noise and is not deferred for manual review
        rule = next(c for c in data["changes"] if "Defect mode" in c.get("new_text", ""))
        self.assertEqual(change_priority(rule, data["change_inventory"]), 0)
        self.assertNotIn(rule["id"], annex)

    def test_body_rule_outranks_history_even_when_hybrid_seed_ranks_it_lower(self):
        data = case_data()
        child = data["children"][0]
        child["blocks"][0]["text"] = "Revision history: updated maintenance requirements"
        child["blocks"][7]["text"] = "Maintenance requirements shall be approved every 60 calendar days."
        index = EvidenceIndex(data)
        index.task_rank = Mock(return_value=[
            {**child["blocks"][0], "score": 1.0},
            {**child["blocks"][7], "score": 0.9},
        ])
        bundle = context(index, data["changes"], [child], "maintenance requirements",
                         ImpactPolicy(candidates_per_pair=1))
        own = bundle["impact_work"]["pairs"][0]["source_ids"]
        self.assertIn(child["id"] + ":P0008", own)
        self.assertNotIn(child["id"] + ":P0001", own)

    def test_compact_parent_context_fits_without_dropping_exception(self):
        data = case_data()
        for side in ("old", "new"):
            doc = data["parents"][side]
            doc["blocks"] = [
                {"id": f"P{i:04d}", "style": "Heading1" if i == 1 else "BodyText",
                 "location": "Body",
                 "text": "Procedure" if i == 1 else "Routine operating instruction."}
                for i in range(1, 17)
            ]
            doc["blocks"][7]["text"] = (
                "Temporary changes shall expire after 60 calendar days."
                if side == "old" else
                "Temporary changes shall expire after the selected duration."
            )
            doc["blocks"][-1]["text"] = "Except Cloud System, approval is required."
        data["changes"] = compare(*data["parents"].values(), generic=True)
        child = data["children"][0]
        child["blocks"] = [child["blocks"][7]]
        bundle = context(EvidenceIndex(data), data["changes"], [child],
                         "temporary changes maintenance requirements")
        self.assertFalse(bundle["impact_blocked"])
        for side in ("old", "new"):
            self.assertIn(data["parents"][side]["id"] + ":P0016",
                          {s["id"] for s in bundle["sources"]})
        self.assertNotEqual(bundle["impact_work"]["pairs"][0]["context_completeness"], "mapped_section")



    def test_unit_targeted_retrieval_reaches_child_defect_clause(self):
        from change_inventory import build_inventory
        data = case_data()
        # Parent change must reference real diffed blocks.
        parents = data["parents"]
        parents["old"]["blocks"][5] = {"id": "P0006", "style": "", "location": "Body",
                                       "text": "Defect mode old threshold"}
        parents["new"]["blocks"][5] = {"id": "P0006", "style": "", "location": "Body",
                                       "text": "Defect mode Miss 1 Column >= 5 Sliders -> Rework"}
        change = compare(*parents.values(), generic=True)[0]
        child = data["children"][0]
        child["blocks"] = child["blocks"] + [{
            "id": "PDEF1", "style": "", "location": "Body",
            "text": "Defect mode Miss 1 Column >= 5 Sliders -> Rework Chemical stain IRC >= 5 Sliders -> Rework",
        }]
        data["changes"] = [change]
        data["change_inventory"] = build_inventory([change])
        index = EvidenceIndex(data)
        bundle = context(index, data["changes"], [child], "maintenance requirements")
        pair = bundle["impact_work"]["pairs"][0]
        self.assertEqual(pair["status"], "ready")
        self.assertEqual(pair["retrieval_target"], "technical_units")
        self.assertTrue(any("PDEF1" in sid for sid in pair["source_ids"]),
                        pair["source_ids"])




class JudgmentContractTests(unittest.TestCase):
    """Iteration 3: relationship is judged on scope, not on numbers alone."""

    def setUp(self):
        self.data = case_data()
        self.index = EvidenceIndex(self.data)
        self.bundle = context(self.index, self.data["changes"], self.data["children"],
                              "maintenance requirements")

    def test_conflict_with_matching_scope_is_allowed(self):
        check = checked_answer(self.bundle)
        pair = self.bundle["impact_work"]["pairs"][0]
        c = check["pair_checks"][pair["id"]]
        c["relationship"] = "conflict"
        c["comparability"]["scope_match"] = True
        c["reason"] = "Same product/process/defect scope; child limit conflicts."
        stripped = bind_checks(check, self.bundle)
        validate_answer(stripped, self.bundle)

    def test_number_mismatch_alone_is_not_a_conflict(self):
        # Parent >=15 vs child >=5 with a differing scope must not be a bare conflict.
        check = checked_answer(self.bundle)
        pair = self.bundle["impact_work"]["pairs"][0]
        c = check["pair_checks"][pair["id"]]
        c["relationship"] = "conflict"
        c["comparability"]["scope_match"] = False
        c["reason"] = "Limits differ by count."
        with self.assertRaises(ChatError):
            bind_checks(check, self.bundle)

    def test_conflict_requires_a_cited_child_rule(self):
        check = checked_answer(self.bundle)
        pair = self.bundle["impact_work"]["pairs"][0]
        c = check["pair_checks"][pair["id"]]
        c["relationship"] = "no_conflict_found"
        c["child_rule"]["source_ids"] = []
        with self.assertRaises(ChatError):
            bind_checks(check, self.bundle)

    def test_missing_child_content_stays_insufficient_not_no_impact(self):
        # A pair with no child rule available cannot be cleared as no-conflict.
        check = checked_answer(self.bundle)
        pair = self.bundle["impact_work"]["pairs"][0]
        c = check["pair_checks"][pair["id"]]
        c["relationship"] = "no_conflict_found"
        c["status"] = "checked"
        c["child_rule"]["source_ids"] = []
        with self.assertRaises(ChatError):
            bind_checks(check, self.bundle)


class ImpactBatchingTests(unittest.TestCase):
    """Iteration: character-budgeted impact generation for large ready-pair sets."""

    def setUp(self):
        self.data = case_data()
        self.index = EvidenceIndex(self.data)
        self.bundle = context(self.index, self.data["changes"], self.data["children"],
                              "maintenance requirements")

    def _pairs(self):
        return self.bundle["impact_work"]["pairs"]

    def test_bounded_batches_when_under_character_budget(self):
        policy = ImpactPolicy()
        batches, oversized = impact_batches(self.bundle, policy)
        ids = {p["id"] for p in self._pairs() if p["status"] == "ready"}
        self.assertTrue(all(0 < len(batch) <= policy.max_pairs_per_batch for batch in batches))
        self.assertEqual({pair_id for batch in batches for pair_id in batch}, ids)
        self.assertEqual(oversized, [])

    def test_multiple_batches_when_over_budget_cover_all_ready_pairs(self):
        bundle = deepcopy(self.bundle)
        for pair in bundle["impact_work"]["pairs"]:
            pair["budget"]["pair_characters"] = 20000
        batches, oversized = impact_batches(bundle, ImpactPolicy())  # 35k budget, 20k/pair -> 2 per batch
        covered = {pid for batch in batches for pid in batch}
        self.assertEqual(set(covered), {p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"})
        self.assertGreater(len(batches), 1)
        self.assertTrue(all(len(batch) >= 1 for batch in batches))

    def test_over_budget_single_pair_is_reported_oversized_not_batched(self):
        bundle = deepcopy(self.bundle)
        solo = bundle["impact_work"]["pairs"][0]
        child_source = solo["source_ids"][0]
        next(source for source in bundle["sources"] if source["id"] == child_source)["text"] = "x" * 40000
        batches, oversized = impact_batches(bundle, ImpactPolicy())
        self.assertEqual([row["pair_id"] for row in oversized], [solo["id"]])
        self.assertEqual(oversized[0]["reason"], "single_pair_budget")
        self.assertGreater(oversized[0]["required_characters"], oversized[0]["maximum_characters"])
        self.assertNotIn(solo["id"], {pid for batch in batches for pid in batch})

    def test_scoped_context_contains_only_the_batchs_pairs(self):
        bundles = {p["id"] for p in self._pairs() if p["status"] == "ready"}
        pick = sorted(bundles)[:2]
        scoped = scoped_impact_context(self.bundle, pick)
        self.assertEqual({p["id"] for p in scoped["impact_work"]["pairs"]}, set(pick))
        required = {p.get("document_id") for p in self._pairs() if p["id"] in pick}
        self.assertEqual(set(scoped["required_document_ids"]).issubset(required), True)
        change_ids = {p["change_id"] for p in self._pairs() if p["id"] in pick}
        self.assertEqual({c["id"] for c in scoped["changes"]}, change_ids)
        self.assertEqual({(e["change_id"], e["document_id"]) for e in scoped["change_evidence"]},
                         {(p["change_id"], p["document_id"]) for p in self._pairs() if p["id"] in pick})
        self.assertEqual({d["id"] for d in scoped["documents"]}, required)
        self.assertEqual({c["document_id"] for c in scoped["coverage"]}, required)
        self.assertTrue(all(set(c["source_ids"]).issubset({s["id"] for s in scoped["sources"]})
                            for c in scoped["coverage"]))
        self.assertEqual({c["id"] for c in scoped["impact_work"]["parent_changes"]}, change_ids)
        self.assertEqual(scoped["impact_work"]["requested_pairs"], len(pick))
        self.assertTrue(all(set(c[side + "_sources"]).issubset({s["id"] for s in scoped["sources"]})
                            for c in scoped["changes"] for side in ("old", "new")))

    def test_merge_impact_answers_unions_checks_and_dedups_impacts(self):
        pair_ids = [p["id"] for p in self._pairs() if p["status"] == "ready"]
        shared_doc = pair_ids[0]
        first = {
            "pair_checks": {pair_ids[0]: {"status": "checked", "reason": "a"}},
            "parent_changes": [{"change_id": "C1", "citations": ["x"], "affected_areas": []}],
            "documents": [{"document_id": shared_doc, "potential_impacts": [{"change_id": "C1"}], "relevant_areas": ["r"]}],
            "summary": ["one"],
        }
        second = {
            "pair_checks": {pair_ids[1]: {"status": "checked", "reason": "b"}},
            "parent_changes": [{"change_id": "C1", "citations": ["y"], "affected_areas": []}],
            "documents": [{"document_id": shared_doc, "potential_impacts": [{"change_id": "C1"}], "relevant_areas": []}],
            "summary": ["two"],
        }
        merged = _merge_impact_answers(first, second)
        self.assertEqual(set(merged["pair_checks"]), {pair_ids[0], pair_ids[1]})
        self.assertEqual(merged["parent_changes"][0]["citations"], ["x", "y"])
        self.assertEqual(merged["documents"][0]["potential_impacts"], [{"change_id": "C1"}])
        self.assertIsInstance(merged["summary"], str)
        self.assertIn("validated", merged["summary"].lower())

    def test_merge_impact_answers_preserves_schema_string_summary(self):
        # The final ANSWER_SCHEMA requires a string summary, even across batches.
        first = {"summary": "Single-line summary.", "limitations": None,
                 "pair_checks": {}, "parent_changes": [], "documents": []}
        second = {"summary": ["More notes."], "limitations": "One limit.",
                  "pair_checks": {}, "parent_changes": [], "documents": []}
        merged = _merge_impact_answers(first, second)
        self.assertIsInstance(merged["summary"], str)
        self.assertIn("validated", merged["summary"].lower())
        self.assertEqual(merged["limitations"], ["One limit."])

    def test_complete_batches_impact_generation_and_merges_all_pairs(self):
        from llm import ModelClient, ModelConfig
        bundle = deepcopy(self.bundle)
        # Inflate each pair's character budget so the default 35k generation budget
        # forces the impact turn into multiple scoped completions.
        for pair in bundle["impact_work"]["pairs"]:
            pair["budget"]["pair_characters"] = 20000
        ctx = {
            **deepcopy(bundle),
            "mode": "impact_analysis",
            "impact_policy": asdict(ImpactPolicy()),
            "bind_impact_citations": False,
        }
        calls = []

        def fake_completion(messages, schema, reply_kind, limit, timeout):
            checks = {
                pid: {"status": "checked"}
                for pid in schema["properties"]["pair_checks"]["properties"]
            }
            calls.append(checks)
            return checked_answer(scoped_impact_context(bundle, list(checks)))

        client = ModelClient(ModelConfig("test-only"))
        with patch.object(client, "_completion", side_effect=fake_completion):
            answer = client.complete(ctx, [], "Assess.")
        ready = {p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"}
        self.assertGreater(len(calls), 1, "large ready-pair set must batch into several completions")
        self.assertEqual({pid for per_batch in calls for pid in per_batch}, ready)
        self.assertEqual(set(answer["pair_checks"]), ready)
        self.assertTrue(all(run["status"] == "completed" for run in ctx["impact_batch_runs"]))
        self.assertEqual([run["attempts"] for run in ctx["impact_batch_runs"]], [1] * len(calls))
        self.assertTrue(all(run["pair_count"] and run["pair_characters"] and
                            run["evidence_characters"] and run["elapsed_ms"] >= 0
                            for run in ctx["impact_batch_runs"]))

    def test_batches_are_priority_ordered_and_stable(self):
        # Batching is deterministic and preserves change-priority ordering:
        # higher-priority changes are graded (and cited) before lower-priority
        # ones. Runs are grouped only by count/character budget, not document.
        bundle = deepcopy(self.bundle)
        pair = bundle["impact_work"]["pairs"][0]
        change_id = pair["change_id"]
        other = deepcopy(pair)
        other.update(id="reference-pair", change_id="AAA")
        bundle["impact_work"]["pairs"].append(other)
        bundle["changes"].append({"id": "AAA", "category": "reference", "old_text": "", "new_text": ""})
        bundle["changes"] = [change for change in bundle["changes"] if change["id"] != change_id] + [
            {"id": change_id, "category": "requirement", "old_text": "reject", "new_text": "rework"}]
        batches = impact_batches(bundle, ImpactPolicy())[0]
        self.assertEqual(batches, impact_batches(bundle, ImpactPolicy())[0], "batching must be deterministic")
        # requirement change precedes reference change within the same document
        flat = [pid for batch in batches for pid in batch]
        self.assertLess(flat.index(pair["id"]), flat.index(other["id"]))

    def test_batch_never_mixes_parent_changes(self):
        # Two ready changes must never be packed into the same batch. Mixing
        # parent changes multiplies the parent-diff context and provokes the
        # cross-pair citation failures that previously forced a pathological
        # ~11-attempt retry/salvage spiral (e.g. ST1126 batch3, 357s).
        bundle = deepcopy(self.bundle)
        for item in bundle["impact_work"]["pairs"]:
            item["budget"]["pair_characters"] = 1000
        first = bundle["impact_work"]["pairs"][0]
        other = deepcopy(first)
        other.update(id="second-change-pair", change_id="CHG-BB",
                     status="ready", model_status="pending")
        bundle["impact_work"]["pairs"].append(other)
        bundle["changes"].append({"id": "CHG-BB", "category": "requirement",
                                  "title": "Second test change",
                                  "old_text": "old", "new_text": "new"})
        batches, oversized = impact_batches(bundle, ImpactPolicy())
        self.assertEqual(oversized, [])
        for batch in batches:
            changes = {p["change_id"] for p in bundle["impact_work"]["pairs"]
                       if p["id"] in set(batch)}
            self.assertLessEqual(len(changes), 1, f"batch mixes parent changes: {changes}")
        covered = {pid for batch in batches for pid in batch}
        self.assertEqual(
            covered,
            {p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"},
        )

    def test_retry_only_failed_batch_keeps_earlier_result(self):
        from llm import ModelClient, ModelConfig
        bundle = deepcopy(self.bundle)
        for pair in bundle["impact_work"]["pairs"]:
            pair["budget"]["pair_characters"] = 20000
        ctx = {**deepcopy(bundle), "mode": "impact_analysis", "impact_policy": asdict(ImpactPolicy()),
               "bind_impact_citations": False}
        seen = []
        def fake(messages, schema, kind, limit, timeout):
            ids = tuple(schema["properties"]["pair_checks"]["properties"])
            seen.append(ids)
            if len(seen) == 2:
                raise ChatError("temporary failure", 503)
            return checked_answer(scoped_impact_context(bundle, list(ids)))
        client = ModelClient(ModelConfig("test-only"))
        with patch.object(client, "_completion", side_effect=fake):
            answer = client.complete(ctx, [], "Assess.")
        self.assertEqual(seen[1], seen[2])
        self.assertNotEqual(seen[0], seen[1])
        self.assertEqual(set(answer["pair_checks"]),
                         {p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"})
        self.assertEqual(ctx["impact_batch_runs"][1]["attempts"], 2)

    def test_multi_pair_batch_failure_salvages_valid_single_pairs(self):
        from llm import ModelClient, ModelConfig
        bundle = deepcopy(self.bundle)
        for pair in bundle["impact_work"]["pairs"]:
            pair["budget"]["pair_characters"] = 20000
        ctx = {**deepcopy(bundle), "mode": "impact_analysis", "impact_policy": asdict(ImpactPolicy()),
               "bind_impact_citations": False, "parallel_batches": 1}
        ready = [p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"]
        self.assertGreater(len(ready), 1)
        # The first multi-pair attempt keeps producing an invalid answer so the whole
        # batch exhausts its retries and falls back to per-pair salvage. Single-pair
        # re-analysis then succeeds for every pair.
        def fake(messages, schema, kind, limit, timeout):
            ids = list(schema["properties"]["pair_checks"]["properties"])
            if len(ids) > 1:
                raise ChatError("Document assessments may cite only their own downstream version.", 422)
            return checked_answer(scoped_impact_context(bundle, ids))
        client = ModelClient(ModelConfig("test-only"))
        with patch.object(client, "_completion", side_effect=fake):
            answer = client.complete(ctx, [], "Assess.")
        self.assertEqual(set(answer["pair_checks"]), set(ready))
        salvaged = [run for run in ctx["impact_batch_runs"] if run.get("salvaged_batch")]
        self.assertTrue(salvaged, "the multi-pair batch should have been salvaged into single pairs")
        self.assertEqual(ctx["impact_batch_runs"][0]["status"], "completed")

    def test_citation_mismatch_retry_names_exact_pair_sources(self):
        from llm import ModelClient, ModelConfig
        bundle = deepcopy(self.bundle)
        for pair in bundle["impact_work"]["pairs"]:
            pair["budget"]["pair_characters"] = 20000
        ctx = {**deepcopy(bundle), "mode": "impact_analysis", "impact_policy": asdict(ImpactPolicy()),
               "bind_impact_citations": False}
        prompts = []
        def fake(messages, schema, kind, limit, timeout):
            ids = list(schema["properties"]["pair_checks"]["properties"])
            prompts.append(messages)
            scoped = scoped_impact_context(bundle, ids)
            answer = checked_answer(scoped)
            if len(prompts) == 1:
                answer["pair_checks"][ids[0]]["citations"] = scoped["impact_work"]["pairs"][0]["source_ids"]
            return answer
        client = ModelClient(ModelConfig("test-only"))
        with patch.object(client, "_completion", side_effect=fake):
            answer = client.complete(ctx, [], "Assess.")
        self.assertEqual(len(prompts[1]), len(prompts[0]) + 1)
        self.assertIn(bundle["impact_work"]["pairs"][0]["parent_source_ids"][0], prompts[1][-1]["content"])
        self.assertEqual(ctx["impact_batch_runs"][0]["attempts"], 2)
        self.assertEqual(set(answer["pair_checks"]),
                         {p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"})

    def test_resume_reuses_validated_batches_after_failure(self):
        bundle = deepcopy(self.bundle)
        for pair in bundle["impact_work"]["pairs"]:
            pair["budget"]["pair_characters"] = 20000
        ctx = {**deepcopy(bundle), "mode": "impact_analysis", "impact_policy": asdict(ImpactPolicy()),
               "bind_impact_citations": False}
        client = ModelClient(ModelConfig("test-only"))
        seen = []
        def fail_after_first(messages, schema, kind, limit, timeout):
            ids = list(schema["properties"]["pair_checks"]["properties"])
            seen.append(ids)
            if len(seen) > 1:
                raise ChatError("temporary failure", 503)
            return checked_answer(scoped_impact_context(bundle, ids))
        with patch.object(client, "_completion", side_effect=fail_after_first):
            partial = client.complete(ctx, [], "Assess.")
        self.assertIn("Partial downstream assessment", partial["summary"])
        self.assertEqual(set(partial["pair_checks"]), set(seen[0]))
        checked = reconcile_batch_coverage(partial, ctx)
        validate_answer(checked, ctx)
        ledger = finish(ctx)
        self.assertEqual(ledger["model_processed_pairs"], len(seen[0]))
        self.assertTrue(any(pair["status"] == "ready" for pair in ledger["pairs"]))
        self.assertTrue(all(doc["assessment"] != "no_direct_conflict_found" for doc in checked["documents"]))
        self.assertEqual(len(ctx["impact_batch_results"]), 1)
        self.assertEqual(ctx["impact_batch_runs"][0]["status"], "completed")
        self.assertEqual(ctx["impact_batch_runs"][1]["status"], "failed")
        self.assertEqual(ctx["impact_batch_runs"][1]["failure_code"], "generation_failed")
        resumed = {**deepcopy(bundle), "mode": "impact_analysis", "impact_policy": asdict(ImpactPolicy()),
                   "bind_impact_citations": False,
                   "previous_impact_batches": deepcopy(ctx["impact_batch_results"])}
        calls = []
        def complete_remaining(messages, schema, kind, limit, timeout):
            ids = list(schema["properties"]["pair_checks"]["properties"])
            calls.append(ids)
            return checked_answer(scoped_impact_context(bundle, ids))
        with patch.object(client, "_completion", side_effect=complete_remaining):
            answer = client.complete(resumed, [], "Assess.")
        self.assertIn(resumed["impact_batch_runs"][0]["status"], {"reused", "completed"})
        if resumed["impact_batch_runs"][0]["status"] == "reused":
            self.assertNotIn(seen[0], calls)
        else:
            self.assertIn(seen[0], calls)
        self.assertEqual(set(answer["pair_checks"]),
                         {p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"})

    def test_scoped_answers_merge_into_valid_full_answer(self):
        bundle = deepcopy(self.bundle)
        for pair in bundle["impact_work"]["pairs"]:
            pair["budget"]["pair_characters"] = 20000
        batches, _ = impact_batches(bundle, ImpactPolicy())
        parts = [checked_answer(scoped_impact_context(bundle, ids)) for ids in batches]
        for ids, part in zip(batches, parts):
            scoped = scoped_impact_context(bundle, ids)
            validate_answer(bind_checks(deepcopy(part), scoped), {**scoped, "mode": "impact_analysis"})
        combined = parts[0]
        for part in parts[1:]:
            combined = _merge_impact_answers(combined, part)
        combined = bind_checks(combined, bundle)
        validate_answer(combined, {**bundle, "mode": "impact_analysis"})
        self.assertIsInstance(combined["summary"], str)

    def test_merge_caps_top_level_citations_below_schema_max(self):
        # Regression for "too many items at answer.citations": unioning top-level
        # citations across many scoped batches used to exceed the response schema's
        # default maxItems (40), failing the whole merged impact turn. The merge
        # must bound the aggregated citation lists while preserving per-document detail.
        from impact_work import _MAX_MERGED_CITATIONS
        bundle = deepcopy(self.bundle)
        base = checked_answer(bundle)
        base["pair_checks"] = {}
        base["documents"] = []
        base["parent_changes"] = []
        # Fabricate 50 top-level citations split across two answers so their union
        # would exceed the cap without the fix.
        citations_a = [f"src-{i}" for i in range(0, 30)]
        citations_b = [f"src-{i}" for i in range(20, 50)]
        first = {**deepcopy(base), "citations": citations_a}
        second = {**deepcopy(base), "citations": citations_b}
        merged = _merge_impact_answers(first, second)
        # The cross-batch union of 50 unique citations is capped below the schema limit.
        self.assertGreater(len(set(citations_a + citations_b)), _MAX_MERGED_CITATIONS)
        self.assertLessEqual(len(merged["citations"]), _MAX_MERGED_CITATIONS)
        self.assertEqual(len(merged["citations"]), len(set(merged["citations"])))

    def test_missing_child_rule_and_unfounded_severity_are_rejected(self):
        answer = checked_answer(self.bundle)
        key = next(iter(answer["pair_checks"]))
        answer["pair_checks"][key]["child_rule"]["source_ids"] = []
        with self.assertRaisesRegex(ChatError, "insufficient_evidence"):
            bind_checks(answer, self.bundle)
        answer = checked_answer(self.bundle)
        answer["pair_checks"][key]["relationship"] = "insufficient_evidence"
        with self.assertRaisesRegex(ChatError, "must agree"):
            bind_checks(answer, self.bundle)
        # Prose severity is normalized, not rejected; severity must use impact_level.
        answer = checked_answer(self.bundle)
        answer["summary"] = "Critical impact to downstream product."
        stripped = bind_checks(deepcopy(answer), self.bundle)
        validate_answer(stripped, self.bundle)
        self.assertTrue(any(
            "impact_level" in w for w in self.bundle["impact_validation_warnings"]
        ))
        self.assertNotIn("Critical impact", stripped["summary"])
        # A checked result must carry a real level, never 'none'.
        answer = checked_answer(self.bundle)
        answer["pair_checks"][key]["impact_level"] = "none"
        with self.assertRaisesRegex(ChatError, "level"):
            bind_checks(answer, self.bundle)
        # An invalid level is rejected.
        answer = checked_answer(self.bundle)
        answer["pair_checks"][key]["impact_level"] = "critical!"
        with self.assertRaises(ChatError):
            bind_checks(answer, self.bundle)

    def test_streaming_on_batch_publishes_each_completed_batch_snapshot(self):
        # The impact driver streams per-batch snapshots through ModelClient.on_batch so a
        # running job can show incremental results while sibling batches still work.
        with tempfile.TemporaryDirectory() as root:
            client = ModelClient(ModelConfig("synthetic-test-only"))
            service = ChatService(self.data, Path(root), client)
            service.impact_policy = ImpactPolicy(max_pairs_per_batch=1)
            question = "maintenance requirements"
            bundle = service.index.context(question, mode="impact_analysis",
                                           impact_policy=service.impact_policy)
            ready = [p["id"] for p in bundle["impact_work"]["pairs"] if p["status"] == "ready"]
            self.assertGreater(len(ready), 1)

            def generate(messages, output_schema, kind, limit, timeout):
                ids = list(output_schema["properties"]["pair_checks"]["properties"])
                scoped = scoped_impact_context(bundle, ids)
                return checked_answer(scoped)

            published = []
            service.on_batch = lambda batch, snap: published.append((batch, snap))
            with patch.object(client, "_completion", side_effect=generate):
                session_id = service.store.create()["id"]
                turn = service.ask(session_id, question, mode="impact_analysis")["turns"][-1]
            self.assertEqual(turn["status"], "complete")
            # One snapshot per batch, in batch order, each snapshot serializable to the UI.
            self.assertEqual(len(published), len(ready))
            self.assertEqual(sorted(b for b, _ in published), list(range(1, len(ready) + 1)))
            seen = set()
            for batch, snap in published:
                self.assertEqual(snap["batch"], batch)
                self.assertEqual(snap["status"], "completed")
                self.assertEqual(snap["pair_count"], 1)
                self.assertIsInstance(snap["pairs"], list)
                self.assertEqual(len(snap["pairs"]), 1)
                seen.add(snap["pairs"][0]["pair_id"])
            self.assertEqual(seen, set(ready))


if __name__ == "__main__":
    unittest.main()
