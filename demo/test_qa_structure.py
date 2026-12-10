from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from chat import EvidenceIndex
from llm import ChatError
from qa_structure import QAPolicy, closure, select
from test_chat import sample_case


class CopilotQAStructureTests(unittest.TestCase):
    def test_closure_includes_section_heading_and_neighbors(self):
        data = sample_case()
        doc = data["parents"]["new"]
        expanded = closure(doc, ["P0002"], neighbor_radius=1)
        ids = [item["anchor"] for item in expanded]
        self.assertIn("P0001", ids)
        self.assertIn("P0002", ids)

    def test_select_falls_back_to_opening_blocks_when_lexical_has_no_exact_match(self):
        data = sample_case()
        idx = EvidenceIndex(data)
        ctx = select(idx, [data["children"][0]], "general overview question")
        self.assertEqual(ctx["mode"], "document_qa")
        self.assertTrue(ctx["sources"])
        self.assertNotIn("qa_blocked", ctx)

    def test_invalid_qa_policy_rejected(self):
        with self.assertRaises(ChatError):
            QAPolicy(seeds_per_document=0)


if __name__ == "__main__":
    unittest.main()
