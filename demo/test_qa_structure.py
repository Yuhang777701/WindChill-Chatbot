from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from chat import ChatService, EvidenceIndex, validate_answer
from documents import extract
from llm import ChatError, ModelConfig
from qa_structure import QAPolicy, closure, insufficient_answer, select
from structure import build_structure
from test_chat import answer_for, mock_model_client
from test_diagnostics import case_data
from test_structure import package, paragraph
import test_wrs_chat as wrs_tests


class QAStructureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def doc(self, body):
        path = self.root / "SYN_A.docx"
        path.write_bytes(package(body))
        document = extract(path, "child")
        document["provenance"] = {"origin": "https://example.invalid", "number": "SYN",
                                   "version": "A.1", "object_id": "OR:wt.doc.WTDocument:123"}
        return document, build_structure(document, original=path)

    def data(self, document):
        data = case_data()
        data["children"] = [document]
        return data

    def test_section_localization_overrides_history_only_lexical_hits(self):
        doc, view = self.doc(paragraph("Revision History", "Heading1")
                             + paragraph("Procedure extension procedure extension procedure extension.")
                             + paragraph("Procedure", "Heading1") + paragraph("Approved requests require a supervisor.")
                             + paragraph("Except emergencies, authorization must precede work."))
        context = select(EvidenceIndex(self.data(doc)), [doc], "procedure extension", views={doc["id"]: view})
        self.assertIn("P0004", [s["anchor"] for s in context["sources"]])
        self.assertIn("P0005", [s["anchor"] for s in context["sources"]])
        self.assertIn("P0002", context["coverage"][0]["lexical_top8_control"])

    def test_same_section_closure_keeps_late_exception_definition_and_negation(self):
        doc, view = self.doc(paragraph("Procedure", "Heading1")
                             + paragraph("A temporary extension requires review.")
                             + paragraph("Other mandatory steps.")
                             + paragraph("Definition: an emergency is an unplanned event.")
                             + paragraph("Do not extend unless the director approves."))
        result = closure(doc, "P0002", view)
        self.assertEqual(result["block_ids"], [f"P{i:04d}" for i in range(1, 6)])
        self.assertEqual(result["structure_completeness"], "mapped_section")

    def test_unknown_structure_retains_bounded_window_without_claiming_completeness(self):
        doc, _ = self.doc("".join(paragraph(f"Ordinary body clause {i}") for i in range(12)))
        view = build_structure(doc)
        result = closure(doc, "P0006", view, 2)
        self.assertEqual(result["block_ids"], ["P0004", "P0005", "P0006", "P0007", "P0008"])
        self.assertEqual(result["structure_completeness"], "unknown_bounded_window")

    def test_duplicate_titles_do_not_collapse_disjoint_clauses(self):
        doc, view = self.doc(paragraph("Purpose", "Heading1") + paragraph("First purpose applies to local units.")
                             + paragraph("Purpose", "Heading1") + paragraph("Second purpose has a different exception."))
        context = select(EvidenceIndex(self.data(doc)), [doc], "purpose", views={doc["id"]: view})
        self.assertTrue(context["coverage"][0]["multiple_heading_matches"])
        self.assertEqual([s["anchor"] for s in context["sources"]], [f"P{i:04d}" for i in range(1, 5)])

    def test_historical_request_may_select_revision_history(self):
        doc, view = self.doc(paragraph("Revision History", "Heading1") + paragraph("A new extension requirement was added.")
                             + paragraph("Purpose", "Heading1") + paragraph("Perform daily inspections."))
        context = select(EvidenceIndex(self.data(doc)), [doc], "revision history", views={doc["id"]: view})
        self.assertIn("P0002", [s["anchor"] for s in context["sources"]])

    def test_heading_seed_limit_is_explicit_not_a_silent_complete_scope(self):
        doc, view = self.doc("".join(paragraph("Purpose", "Heading1") + paragraph(f"Purpose details {i}.")
                                     for i in range(12)))
        context = select(EvidenceIndex(self.data(doc)), [doc], "purpose", views={doc["id"]: view})
        self.assertEqual(len(context["coverage"][0]["unselected_heading_targets"]), 4)
        self.assertEqual(context["coverage"][0]["status"], "partial")
        self.assertTrue(context["qa_blocked"])

    def test_budget_missing_required_context_blocks_definitive_answer(self):
        doc, view = self.doc(paragraph("Purpose", "Heading1") + paragraph("Perform daily inspections.")
                             + paragraph("Except a qualified director may authorize an alternative."))
        context = select(EvidenceIndex(self.data(doc)), [doc], "purpose", QAPolicy(max_characters=35),
                         views={doc["id"]: view})
        self.assertTrue(context["qa_blocked"])
        self.assertEqual(context["coverage"][0]["status"], "partial")
        self.assertIn("P0003", context["coverage"][0]["necessary_context_missing"])
        validate_answer(insufficient_answer(context), context)
        with self.assertRaises(ChatError):
            validate_answer(answer_for(context), context)

    def test_every_requested_document_has_status_when_global_budget_is_small(self):
        data = case_data()
        docs = data["children"]
        context = select(EvidenceIndex(data), docs, "maintenance requirements", QAPolicy(max_characters=100))
        self.assertEqual([c["document_id"] for c in context["coverage"]], [d["id"] for d in docs])
        self.assertTrue(context["qa_blocked"])
        self.assertTrue(any(c["status"] == "partial" for c in context["coverage"]))

    def test_no_candidates_is_not_a_negative_business_conclusion(self):
        data = case_data()
        context = select(EvidenceIndex(data), data["children"], "zzzzzz qqqqq")
        self.assertTrue(all(c["status"] == "no_candidates" for c in context["coverage"]))
        self.assertTrue(context["qa_blocked"])
        self.assertNotIn("no impact", insufficient_answer(context)["summary"].lower())

    def test_native_table_header_closure_carries_all_header_rows(self):
        from openpyxl import Workbook
        path = self.root / "SYN_A.xlsx"
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Measurements", "", ""])
        sheet.append(["ID", "Minimum", "Maximum"])
        sheet.append(["C1", 1, 4])
        workbook.save(path)
        workbook.close()
        doc = extract(path, "child")
        doc["provenance"] = {"origin": "https://example.invalid", "number": "SYN", "version": "A.1"}
        view = build_structure(doc, original=path)
        row = view["blocks"][-1]
        result = closure(doc, row["ref"]["block_id"], view, radius=0)
        self.assertTrue(set(r["block_id"] for r in row["table"]["header_refs"]).issubset(result["block_ids"]))
        self.assertGreater(len(result["block_ids"]), 1)

    def test_wrong_source_structure_fails_instead_of_substituting(self):
        doc, view = self.doc(paragraph("Purpose", "Heading1") + paragraph("Perform daily inspections."))
        changed = deepcopy(doc)
        changed["provenance"]["origin"] = "https://different.invalid"
        with self.assertRaises(ChatError):
            select(EvidenceIndex(self.data(changed)), [changed], "purpose", views={changed["id"]: view})

    def test_legacy_selector_is_unchanged_unless_policy_is_explicit(self):
        data = case_data()
        plan = {"mode": "document_qa", "document_ids": [data["children"][0]["id"]],
                "change_ids": [], "query": "maintenance requirements", "clarification": ""}
        index = EvidenceIndex(data)
        old = index.context("maintenance requirements", plan=plan)
        new = index.context("maintenance requirements", plan=plan, qa_policy=QAPolicy())
        self.assertNotIn("qa_policy", old)
        self.assertIn("qa_policy", new)
        self.assertEqual(old, index.context("maintenance requirements", plan=plan))

    def test_blocked_qa_does_not_make_an_answer_model_call(self):
        data = case_data()
        client = mock_model_client()
        client.config = ModelConfig("synthetic-test-only")
        service = ChatService(data, self.root / "sessions", client)
        service.qa_policy = QAPolicy(max_characters=1)
        session = service.store.create()
        plan = {"mode": "document_qa", "document_ids": [data["children"][0]["id"]],
                "change_ids": [], "query": "maintenance requirements", "clarification": ""}
        result = service.ask(session["id"], "maintenance requirements", plan=plan)
        self.assertFalse(client.complete.called)
        self.assertIn("No definitive answer", result["turns"][-1]["answer"]["summary"])

    def test_new_factual_followup_retrieves_instead_of_reusing_previous_sources(self):
        browser = wrs_tests.FakeBrowser(wrs_tests.BASE)
        client = mock_model_client()
        client.config = ModelConfig("synthetic-test-only")
        client.complete.side_effect = lambda context, history, question: answer_for(context)
        def factory(data):
            service = ChatService(data, self.root / "inner", client)
            service.qa_policy = QAPolicy()
            return service
        workspace = wrs_tests.WrsConversation(wrs_tests.BASE, self.root / "wrs", factory,
                                             lambda base: browser, fresh_qa_followups=True)
        try:
            session = workspace.store.create()
            first = wrs_tests.plan_for("document_qa", [{"number": "D100", "version": ""}], query="temporary changes")
            with patch.object(client, "plan", return_value=first):
                workspace.ask(session["id"], "What temporary changes apply?")
            follow = wrs_tests.plan_for("follow_up", query="purpose scope")
            with patch.object(client, "plan", return_value=follow):
                result = workspace.ask(session["id"], "Find the purpose and scope section.")
            turn = result["turns"][-1]
            self.assertEqual(turn["mode"], "document_qa")
            self.assertIn("structural QA", turn["retrieval_method"])
            self.assertNotIn("Retained evidence", turn["retrieval_method"])
        finally:
            workspace.close()


if __name__ == "__main__":
    unittest.main()
