from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from content import ContentAcquisition
from content_config import ContentPolicy
from documents import EXTRACTORS, extract
from evidence import VerifiedEvidence
from llm import ChatError
from test_wrs import BASE, FixtureTransport, word_bytes
from wrs import WrsClient, prepare_documents


class ContentTests(unittest.TestCase):
    def test_existing_word_extractor_contract_keeps_paragraph_anchors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "word.docx"
            path.write_bytes(word_bytes("A verifiable temporary process requirement."))
            document = extract(path, "child")
            self.assertEqual(document["blocks"][0]["id"], "P0001")
            self.assertEqual(document["blocks"][0]["text"], "A verifiable temporary process requirement.")
            self.assertTrue({".doc", ".docx"}.issubset(EXTRACTORS))

    def test_configured_document_limit_is_shared_by_acquisition(self):
        with patch("content.POLICY", ContentPolicy(max_documents=2)):
            ContentAcquisition.check_count(2)
            with self.assertRaisesRegex(ChatError, "one and 2"):
                ContentAcquisition.check_count(3)

    def test_invalid_configuration_is_not_silently_defaulted(self):
        with patch.dict("os.environ", {"WC_MAX_CONTENT_DOCUMENTS": "zero"}):
            with self.assertRaisesRegex(ValueError, "positive integer"):
                ContentPolicy.load()

    def test_multi_document_preparation_uses_shared_extraction(self):
        transport = FixtureTransport()
        with tempfile.TemporaryDirectory() as directory:
            data = prepare_documents(WrsClient(BASE, transport), Path(directory), [
                {"number": row["Number"], "version": row["Version"]} for row in transport.documents
            ], "P100", lambda message: None)
            self.assertEqual(len(data["parents"]) + len(data["children"]), 3)
            self.assertEqual(sum(binary for _, binary in transport.calls), 3)
            self.assertTrue(all(doc["blocks"] for doc in [*data["parents"].values(), *data["children"]]))

    def test_evidence_persists_beyond_answer_history_and_rejects_other_origin(self):
        session = {}
        ledger = VerifiedEvidence(session, BASE)
        ledger.retain({"status": "complete", "tool_evidence": {
            "records": [{"number": "D100", "version": "C.1"}],
        }})
        ledger.retain({"status": "error", "tool_evidence": {"records": [{"number": "INVALID"}]}})
        restored = VerifiedEvidence(deepcopy(session), BASE).context()
        self.assertEqual(len(restored["records"]), 1)
        self.assertEqual(restored["records"][0]["value"]["records"][0]["number"], "D100")
        with self.assertRaisesRegex(ChatError, "another Windchill origin"):
            VerifiedEvidence(session, "https://different.test/Windchill")

    def test_evidence_budget_reports_omissions_without_erasing_retained_facts(self):
        session = {}
        ledger = VerifiedEvidence(session, BASE)
        ledger.retain({"status": "complete", "tool_evidence": {"text": "x" * 30000}})
        self.assertEqual(ledger.context()["omitted_records"], 1)
        self.assertEqual(len(ledger.records), 1)
