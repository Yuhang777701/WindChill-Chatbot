from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm import ChatError, ModelClient, ModelConfig
from summaries import SummaryPolicy, run_summary
from test_chat import sample_document


class CopilotSummaryReliabilityTests(unittest.TestCase):
    def test_multi_document_summary_combines_documents_in_parallel(self):
        docs = [
            sample_document("D100_A", "child", "First spec rules."),
            sample_document("D200_B", "child", "Second spec rules."),
        ]
        client = ModelClient(ModelConfig("synthetic-key", parallel_batches=2))
        with patch.object(client, "_completion", return_value={
            "title": "Combined Summary",
            "markdown": "### D100 A\n- First spec.\n\n### D200 B\n- Second spec.",
            "follow_up_questions": [],
        }) as comp_mock:
            res = run_summary(docs, client, "Summarize both documents")
        self.assertEqual(comp_mock.call_count, 3)  # 2 per-doc + 1 combined synthesis
        self.assertEqual(len(res["report"]["documents"]), 2)
        self.assertIn("D100 A", res["answer"]["markdown"])

    def test_empty_documents_and_failures_report_cleanly(self):
        client = ModelClient(ModelConfig("synthetic-key"))
        res = run_summary(
            [],
            client,
            "Summarize missing doc",
            failures=[{"number": "D404", "version": "A.1", "reason": "Primary file missing."}],
        )
        self.assertEqual(res["report"]["calls"], 0)
        self.assertTrue(any("D404" in note for note in res["answer"]["limitations"]))

    def test_invalid_summary_policy_rejected(self):
        with self.assertRaises(ChatError):
            SummaryPolicy(window_characters=0)


if __name__ == "__main__":
    unittest.main()
