from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from chat import EvidenceIndex
from evaluate_retrieval import (
    DEFAULT_CASES, MODES, evaluate, expected_blocks, load_cases, metrics, save_report, semantic_rank,
)
from llm import ChatError
from retrieval import HybridEvidenceIndex
from test_storage import embedding_client, stored_case, stored_document


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.document = stored_document("D100", "Temporary process approval.")
        self.document["blocks"].extend([
            {"id": "P0002", "text": "Maximum duration approval.", "location": "Sheet: Review, row 2",
             "location_metadata": {"sheet": "Review", "row": 2}},
            {"id": "P0003", "text": "Unrelated finance.", "location": "Page 3, section Policy",
             "location_metadata": {"page": 3, "section": "Policy"}},
        ])
        self.data = stored_case([self.document], "evaluation-test")
        self.case = {
            "id": "temporary", "task": "qa_smoke", "query": "temporary process approval",
            "target_document_id": "D100_A", "child": {"number": "D100", "version": "A"},
            "source_sha256": self.document["sha256"], "expected": {"block_ids": ["P0001"]},
        }
        self.definition = {"schema_version": 1, "cases": [self.case]}

    def tearDown(self):
        self.temporary.cleanup()

    def write_cases(self, definition):
        path = self.root / "cases.json"
        path.write_text(json.dumps(definition), encoding="utf-8")
        return path

    def test_original_five_smoke_cases_remain_exact(self):
        cases = load_cases(DEFAULT_CASES)["cases"]
        self.assertEqual([(case["query"], case["target_document_id"], case["expected"]["block_ids"]) for case in cases], [
            ("What is the maximum permitted period for a provisional engineering modification?", "ST1126-2_AD", ["P0261"]),
            ("Which end date should be used for a short-lived engineering change?", "ST1126-2_AD", ["P0474"]),
            ("Can a temporary engineering deviation remain active beyond its normal term?", "RQIDC001_AY", ["P0239"]),
            ("May a waiver last a full year?", "RQIDC001_AY", ["P0239"]),
            ("What is the longest time an exception can remain valid?", "RQIDC001_AY", ["P0239"]),
        ])

    def test_metric_math_multiple_labels_and_partial_misses(self):
        result = metrics(["X", "A", "Y", "B"], {"A", "B", "C"})
        self.assertEqual(result["recall_at"], {"1": 0, "3": 1 / 3, "5": 2 / 3, "10": 2 / 3})
        self.assertEqual(result["reciprocal_rank"], 0.5)
        self.assertEqual(result["false_positives_at"]["3"], ["X", "Y"])
        self.assertEqual(result["missed_at"]["10"], ["C"])
        self.assertEqual(result["first_relevant_rank"], 2)

    def test_empty_ranking_and_mrr_beyond_top_ten(self):
        empty = metrics([], {"A"})
        self.assertEqual(empty["reciprocal_rank"], 0)
        self.assertIsNone(empty["first_relevant_rank"])
        self.assertEqual(empty["recall_at"], dict.fromkeys(("1", "3", "5", "10"), 0))
        beyond = metrics([f"X{i}" for i in range(12)] + ["A"], {"A"})
        self.assertEqual(beyond["reciprocal_rank"], 1 / 13)
        self.assertEqual(beyond["recall_at"]["10"], 0)
        self.assertEqual(len(beyond["ranked_block_ids"]), 10)

    def test_duplicate_predictions_and_empty_labels_fail(self):
        for ranked, expected in ((["A", "A"], {"A"}), ([], set())):
            with self.subTest(ranked=ranked), self.assertRaises(ChatError):
                metrics(ranked, expected)

    def test_invalid_case_shapes_are_explicit_errors(self):
        mutations = [
            {"id": 42}, {"id": ""}, {"task": "unknown"}, {"query": " "},
            {"target_document_id": None}, {"source_sha256": "bad"},
            {"expected_impact_label": []}, {"parent": {"number": "P100"}},
            {"parent_change": {}}, {"child": {"number": "D100"}},
            {"expected": {}}, {"expected": {"block_ids": ["P0001", "P0001"]}},
            {"expected": {"locations": [{"row": True}]}},
            {"expected": {"locations": [{"column": 1}]}},
            {"expected": {"locations": [{"page": 0}]}},
            {"task": "impact"},
        ]
        for changes in mutations:
            definition = deepcopy(self.definition)
            definition["cases"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ChatError):
                load_cases(self.write_cases(definition))
        for definition in ([], {"schema_version": 2, "cases": [self.case]},
                           {"schema_version": 1, "cases": []},
                           {"schema_version": 1, "cases": "bad"},
                           {"schema_version": 1, "cases": [self.case, self.case]}):
            with self.subTest(definition=definition), self.assertRaises(ChatError):
                load_cases(self.write_cases(definition))

    def test_unreadable_or_malformed_json_is_explicit(self):
        with self.assertRaisesRegex(ChatError, "could not be read"):
            load_cases(self.root / "missing.json")
        path = self.root / "malformed.json"
        path.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(ChatError, "could not be read"):
            load_cases(path)

    def test_structured_locations_resolve_sheet_row_page_section(self):
        self.case["expected"] = {
            "locations": [{"sheet": "Review", "row": 2}, {"page": 3, "section": "Policy"}],
        }
        self.assertEqual(expected_blocks(self.case, self.document), {"P0002", "P0003"})
        self.case["expected"] = {"locations": [{"location_contains": "row 2"}]}
        self.assertEqual(expected_blocks(self.case, self.document), {"P0002"})
        self.case["expected"] = {"locations": [{"sheet": "Missing"}]}
        with self.assertRaisesRegex(ChatError, "location is absent"):
            expected_blocks(self.case, self.document)

    def test_snapshot_identity_and_missing_block_errors(self):
        for changes, message in (
            ({"source_sha256": "0" * 64}, "source hash changed"),
            ({"child": {"number": "D100", "version": "B"}}, "child number/version"),
            ({"expected": {"block_ids": ["MISSING"]}}, "expected blocks are missing"),
            ({"target_document_id": "MISSING"}, "target document"),
        ):
            definition = deepcopy(self.definition)
            definition["cases"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ChatError, message):
                evaluate(self.data, definition, ["lexical"])

    def test_parent_versions_and_change_id_are_checked(self):
        self.data["parents"] = {"old": stored_document("P100", "Old approval."),
                                "new": stored_document("P100", "New approval.")}
        self.data["parents"]["new"].update(id="P100_B", filename="P100_B.docx")
        self.data["changes"] = [{"id": "CHG-01"}]
        self.case.update(task="impact", parent={"number": "P100", "old_version": "A", "new_version": "B"},
                         parent_change={"change_id": "CHG-01"}, expected_impact_label="needs update")
        definition = load_cases(self.write_cases(self.definition))
        report = evaluate(self.data, definition, ["lexical"])
        self.assertEqual(report["cases"][0]["expected_impact_label"], "needs update")
        self.case["parent_change"]["change_id"] = "CHG-99"
        with self.assertRaisesRegex(ChatError, "change ID"):
            evaluate(self.data, self.definition, ["lexical"])
        self.case["parent"]["old_version"] = "C"
        with self.assertRaisesRegex(ChatError, "parent versions"):
            evaluate(self.data, self.definition, ["lexical"])

    def test_all_modes_match_production_rankers_and_report_contract(self):
        index = HybridEvidenceIndex(self.data, embedding_client(), self.root / "cache")
        vector = index.embed_queries([self.case["query"]])[0]
        before = deepcopy(self.data)
        with patch.object(index, "rank", wraps=index.rank) as rank:
            report = evaluate(self.data, self.definition, list(MODES), index, [vector])
            rank.assert_called_once_with(self.case["query"], [self.document], vector, 3)
        self.assertEqual(self.data, before)
        row = report["cases"][0]["modes"]
        lexical = EvidenceIndex(self.data)._rank(self.case["query"], [self.document], None, 3)
        self.assertEqual(row["lexical"]["ranked_block_ids"], [block["id"] for block in lexical])
        self.assertEqual(row["hybrid"]["ranked_block_ids"],
                         [block["id"] for block in index.rank(self.case["query"], [self.document], vector, 3)])
        self.assertEqual(row["semantic"]["ranked_block_ids"], semantic_rank(index, self.document, vector))
        self.assertEqual(set(report["aggregates"]), set(MODES))
        for mode in MODES:
            aggregate = report["aggregates"][mode]
            self.assertEqual(set(aggregate["recall_at"]), {"1", "3", "5", "10"})
            self.assertEqual(aggregate["mrr"], row[mode]["reciprocal_rank"])
            self.assertEqual(aggregate["false_positive_counts_at"]["10"],
                             len(row[mode]["false_positives_at"]["10"]))

    def test_semantic_floor_ties_and_invalid_query_vectors(self):
        index = HybridEvidenceIndex(self.data, embedding_client(), self.root / "cache")
        index.vectors = [[0.2, math.sqrt(0.96), 0], [0.2, math.sqrt(0.96), 0], [0.19, math.sqrt(1 - 0.19 ** 2), 0]]
        self.assertEqual(semantic_rank(index, self.document, [1, 0, 0]), ["P0001", "P0002"])
        for vector in ([1, 0], [float("nan"), 0, 1], [float("inf"), 0, 1], [0, 0, 0]):
            with self.subTest(vector=vector), self.assertRaisesRegex(ChatError, "invalid dimensions or values"):
                semantic_rank(index, self.document, vector)
            with self.subTest(vector=vector), self.assertRaisesRegex(ChatError, "invalid dimensions or values"):
                evaluate(self.data, self.definition, ["hybrid"], index, [vector])

    def test_invalid_modes_empty_cases_and_missing_embeddings_fail(self):
        for modes in ([], ["unknown"], ["lexical", "lexical"], ["semantic"], ["hybrid"]):
            with self.subTest(modes=modes), self.assertRaises(ChatError):
                evaluate(self.data, self.definition, modes)
        with self.assertRaisesRegex(ChatError, "nonempty"):
            evaluate(self.data, {"cases": []}, ["lexical"])

    def test_new_cases_are_data_only_and_aggregates_include_misses(self):
        other = deepcopy(self.case)
        other.update(id="finance", query="unmatched vocabulary", expected={"block_ids": ["P0003"]})
        self.definition["cases"].append(other)
        definition = load_cases(self.write_cases(self.definition))
        report = evaluate(self.data, definition, ["lexical"])
        self.assertEqual(report["case_count"], 2)
        self.assertEqual(report["aggregates"]["lexical"]["recall_at"]["1"], 0.5)
        self.assertEqual(report["aggregates"]["lexical"]["mrr"], 0.5)
        self.assertEqual(report["aggregates"]["lexical"]["cases_missing_at_10"], ["finance"])

    def test_timestamped_reports_are_persistent_distinct_and_exclude_source_text(self):
        report = evaluate(self.data, self.definition, ["lexical"])
        first = save_report(report, self.root / "reports")
        second = save_report(report, self.root / "reports")
        self.assertNotEqual(first, second)
        saved = json.loads(first.read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "complete")
        self.assertIn("generated_at", saved)
        for block in self.document["blocks"]:
            self.assertNotIn(block["text"], first.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ChatError, "filename-safe"):
            save_report({**report, "corpus_case_id": "..\\invalid"}, self.root)

    def test_offline_cli_and_live_opt_in(self):
        snapshot = self.root / "snapshot.json"
        snapshot.write_text(json.dumps(self.data), encoding="utf-8")
        command = [sys.executable, str(Path(__file__).with_name("evaluate_retrieval.py")),
                   "--cases", str(self.write_cases(self.definition)), "--snapshot", str(snapshot),
                   "--output-dir", str(self.root / "reports")]
        denied = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(denied.returncode, 2)
        self.assertIn("--live is required", denied.stderr)
        completed = subprocess.run(command + ["--modes", "lexical"], capture_output=True, text=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        output = json.loads(completed.stdout)
        self.assertEqual(output["case_count"], 1)
        self.assertTrue(Path(output["report"]).is_file())


if __name__ == "__main__":
    unittest.main()
