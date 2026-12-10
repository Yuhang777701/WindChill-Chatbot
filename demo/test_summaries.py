from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm import ModelClient, ModelConfig
from summaries import SummaryPolicy, plan_document, run_summary
from test_chat import sample_document


class CopilotSummariesTests(unittest.TestCase):
    def test_single_pass_text_summary_generates_clean_markdown(self):
        doc = sample_document("CC0302_AE", "child", "Sampling plan requires 32 units per lot.")
        client = ModelClient(ModelConfig("synthetic-key"))
        with patch.object(client, "_completion", return_value={
            "title": "Summary of CC0302 AE",
            "markdown": "### Purpose & Scope\n\nDefines lot sampling (32 units per lot).",
            "follow_up_questions": ["Are there exceptions?"],
        }) as comp_mock:
            res = run_summary([doc], client, "Summarize CC0302")
        comp_mock.assert_called_once()
        self.assertIn("32 units", res["answer"]["markdown"])
        self.assertEqual(res["report"]["calls"], 1)

    def test_large_document_uses_parallel_window_map_reduce(self):
        doc = sample_document("BIG_A", "child", "Detailed engineering clause. " * 400)
        doc["blocks"] = [
            {"id": f"P{i:04d}", "style": "Heading1" if i % 4 == 1 else "BodyText", "location": "Body", "text": "Clause text. " * 200}
            for i in range(1, 10)
        ]
        policy = SummaryPolicy(single_pass_characters=3000, window_characters=6000, minimum_unit_characters=1500)
        plan = plan_document(doc, policy)
        self.assertGreater(len(plan["units"]), 1)

        client = ModelClient(ModelConfig("synthetic-key", parallel_batches=4))
        seen = []

        def fake_completion(messages, schema, name, limit, timeout, **kwargs):
            seen.append(name)
            if name == "copilot_summary_window":
                return {"section_summary": "Section covers process controls.", "key_points": ["Control limit defined."]}
            return {
                "title": "Summary of BIG A",
                "markdown": "### Executive Summary\n\nSynthesized across all windows.",
                "follow_up_questions": [],
            }

        with patch.object(client, "_completion", side_effect=fake_completion):
            res = run_summary([doc], client, "Summarize BIG A", policy=policy)
        self.assertIn("copilot_summary_window", seen)
        self.assertEqual(seen[-1], "copilot_summary_synthesis")
        self.assertIn("Synthesized", res["answer"]["markdown"])

    def test_direct_responses_api_file_summary_on_configured_gateway(self):
        doc = sample_document("CC0302_AE", "child", "Body")
        client = ModelClient(ModelConfig(
            "synthetic-key",
            provider="openai",
            base_url="https://models.agents.seagate.com/v1",
            model="azure/gpt-6-luna",
        ))
        with tempfile.TemporaryDirectory() as root:
            fpath = Path(root) / "CC0302_AE.docx"
            fpath.write_bytes(b"PK\x03\x04fake-docx-bytes")
            envelope = {
                "status": "completed",
                "output_text": json.dumps({
                    "title": "Summary of CC0302 AE",
                    "markdown": "### Direct File Summary\n\nComplete summary from attached DOCX.",
                    "follow_up_questions": [],
                }),
                "usage": {"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
            }
            with patch("llm.build_opener") as opener:
                opener.return_value.open.return_value = io.BytesIO(json.dumps(envelope).encode("utf-8"))
                res = run_summary([doc], client, "Summarize file", file_resolver=lambda _d: fpath)
        self.assertEqual(res["report"]["protocol"], "copilot-direct-file-v3")
        self.assertIn("Direct File Summary", res["answer"]["markdown"])


if __name__ == "__main__":
    unittest.main()
