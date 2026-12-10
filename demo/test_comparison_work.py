from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import compare
from comparison_work import ComparisonPolicy, build_comparison_context, generate_comparison_answer
from llm import ModelClient, ModelConfig
from test_chat import sample_case


class CopilotComparisonTests(unittest.TestCase):
    def test_single_pass_comparison_produces_clean_copilot_markdown(self):
        data = sample_case()
        comp_ctx = build_comparison_context(data, data["changes"])
        self.assertEqual(comp_ctx["substantive_count"], 1)
        client = ModelClient(ModelConfig("synthetic-key"))
        with patch.object(client, "_completion", return_value={
            "title": "ST1126-2 (AC → AD)",
            "markdown": "### Overview\n\nTemporary deviation duration changed from **60 days** to **30 days**.",
            "follow_up_questions": ["How does this affect downstream files?"],
        }) as comp_mock:
            ans = generate_comparison_answer(
                client,
                {"comparison_context": comp_ctx},
                [],
                "What changed between AC and AD?",
            )
        comp_mock.assert_called_once()
        self.assertIn("30 days", ans["markdown"])
        self.assertNotIn("citations", ans)

    def test_editorial_only_diff_returns_instant_copilot_summary_without_model_call(self):
        data = sample_case()
        editorial_changes = [{**ch, "category": "editorial"} for ch in data["changes"]]
        comp_ctx = build_comparison_context(data, editorial_changes)
        self.assertEqual(comp_ctx["substantive_count"], 0)
        client = ModelClient(ModelConfig("synthetic-key"))
        with patch.object(client, "_completion") as comp_mock:
            ans = generate_comparison_answer(client, {"comparison_context": comp_ctx}, [], "Compare")
        comp_mock.assert_not_called()
        self.assertIn("No substantive requirement", ans["markdown"])

    def test_large_diff_uses_parallel_chunk_map_reduce_in_single_turn(self):
        data = sample_case()
        many = []
        for idx in range(20):
            many.append({
                "id": f"CHG-{idx:02d}",
                "title": f"Section {idx} rule",
                "category": "requirement",
                "operation": "replace",
                "old_text": f"Threshold {idx} is 100 units. " * 25,
                "new_text": f"Threshold {idx} is 50 units. " * 25,
            })
        comp_ctx = build_comparison_context(data, many, ComparisonPolicy(single_pass_characters=2000, changes_per_chunk=8))
        client = ModelClient(ModelConfig("synthetic-key", parallel_batches=4))
        calls = []

        def fake_completion(messages, schema, name, limit, timeout, **kwargs):
            calls.append(name)
            if name == "copilot_comparison_chunk":
                return {
                    "themes": [{
                        "topic": "Threshold reduction",
                        "category": "requirement",
                        "before_summary": "100 units",
                        "after_summary": "50 units",
                    }]
                }
            return {
                "title": "Complete Revision Summary",
                "markdown": "### Key Substantive Changes\n\nAll thresholds changed from 100 to 50 units.",
                "follow_up_questions": [],
            }

        with patch("comparison_work.ComparisonPolicy", return_value=ComparisonPolicy(single_pass_characters=2000, changes_per_chunk=8)):
            with patch.object(client, "_completion", side_effect=fake_completion):
                ans = generate_comparison_answer(client, {"comparison_context": comp_ctx}, [], "Compare all changes")

        self.assertEqual(calls.count("copilot_comparison_chunk"), 3)
        self.assertEqual(calls[-1], "copilot_comparison_synthesis")
        self.assertIn("50 units", ans["markdown"])


if __name__ == "__main__":
    unittest.main()
