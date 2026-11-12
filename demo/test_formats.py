from __future__ import annotations

import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from analysis import compare
from chat import EvidenceIndex, validate_answer
from content_config import ContentPolicy
from documents import detect_format, extract
from library import DocumentLibrary
from llm import ChatError
from test_chat import answer_for
from test_wrs import BASE, FixtureTransport, word_bytes
from wrs import WrsClient, prepare_case


def xlsx_bytes(*, changed: bool = False) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "FMEA"
    sheet.append(["Function", "Failure mode", "Severity", "Action"])
    sheet.append(["Temporary changes", "Duration review", 8 if changed else 7, "Process owner review"])
    sheet.append(["Temporary process", "Approved review", 5 if changed else 4, "Review procedure"])
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def pdf_bytes(texts: list[str], *, encrypted: bool = False) -> bytes:
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        if not text:
            continue
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = stream
    if encrypted:
        writer.encrypt("synthetic-test-only")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class FormatTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_xlsx_fmea_rows_retain_headers_sparse_cells_and_locations(self):
        path = self.root / "FMEA_A.xlsx"
        path.write_bytes(xlsx_bytes())
        document = extract(path, "child")
        row = document["blocks"][1]
        self.assertIn("B (Failure mode): Duration review", row["text"])
        self.assertEqual(row["location_metadata"]["sheet"], "FMEA")
        self.assertEqual(row["location_metadata"]["row"], 2)
        self.assertEqual(row["location_metadata"]["document_number"], "FMEA")
        self.assertEqual(row["location_metadata"]["version"], "A")

    def test_merged_multirow_headers_formulas_and_hidden_rows_are_explicit(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Risk"
        sheet.merge_cells("A1:D1")
        sheet["A1"] = "Failure analysis"
        sheet.merge_cells("A2:B2")
        sheet["A2"] = "Failure"
        sheet.merge_cells("C2:D2")
        sheet["C2"] = "Risk"
        sheet.append(["Function", "Mode", "Severity", "RPN"])
        sheet.append(["Review", "Temporary process", 7, "=C4*2"])
        sheet.row_dimensions[4].hidden = True
        path = self.root / "risk.xlsx"
        workbook.save(path)
        workbook.close()
        document = extract(path, "child")
        row = next(block for block in document["blocks"] if block["location_metadata"]["row"] == 4)
        self.assertIn("Failure > Function", row["text"])
        self.assertIn("Risk > RPN", row["text"])
        self.assertIn("no cached value", row["text"])
        self.assertEqual(document["stats"]["uncached_formulas"], 1)

    def test_format_detection_uses_bytes_not_filename(self):
        path = self.root / "misnamed.docx"
        path.write_bytes(xlsx_bytes())
        self.assertEqual(extract(path, "child")["format"], ".xlsx")
        transport = FixtureTransport()
        transport.bodies["1"] = pdf_bytes(["Temporary changes require review."])
        name, source = WrsClient(BASE, transport).download(transport.documents[0], self.root)
        self.assertEqual(Path(name).suffix, ".pdf")
        self.assertEqual(source["format"], ".pdf")
        self.assertEqual(source["original_filename"], "synthetic.docx")

    def test_pdf_page_locations_and_mixed_no_text_pages(self):
        path = self.root / "procedure.pdf"
        path.write_bytes(pdf_bytes(["Temporary changes require review.", "", "Process owner approval required."]))
        document = extract(path, "parent_new")
        self.assertEqual([b["location_metadata"]["page"] for b in document["blocks"]], [1, 3])
        self.assertEqual(document["stats"]["pages_without_text"], 1)
        self.assertTrue(any("2" in warning and "no readable" in warning for warning in document["warnings"]))

    def test_scanned_or_blank_pdf_reports_missing_text_layer_without_ocr(self):
        path = self.root / "scan.pdf"
        path.write_bytes(pdf_bytes([""]))
        with self.assertRaisesRegex(ValueError, "no readable text layer.*OCR"):
            extract(path, "child")

    def test_encrypted_pdf_is_an_explicit_failure(self):
        path = self.root / "encrypted.pdf"
        path.write_bytes(pdf_bytes(["Restricted"], encrypted=True))
        with self.assertRaisesRegex(ValueError, "Encrypted PDF"):
            extract(path, "child")

    def test_per_format_size_and_package_limits_are_enforced(self):
        limits = {".doc": 1000000, ".docx": 1000000, ".pdf": 1, ".xlsx": 1}
        with patch("documents.POLICY", ContentPolicy(format_bytes=limits)):
            for body in (pdf_bytes(["Review"]), xlsx_bytes()):
                with self.assertRaisesRegex(ValueError, "1-byte limit"):
                    detect_format(body, "misnamed.bin")
        with patch("documents.POLICY", ContentPolicy(max_unpacked_bytes=10)):
            with self.assertRaisesRegex(ValueError, "package limits"):
                detect_format(xlsx_bytes(), "table.xlsx")

    def test_xlsx_changes_are_separate_physical_rows(self):
        documents = []
        for version, changed in (("A", False), ("B", True)):
            path = self.root / (version + ".xlsx")
            path.write_bytes(xlsx_bytes(changed=changed))
            documents.append(extract(path, "parent"))
        changes = compare(*documents, generic=True)
        self.assertEqual(len(changes), 2)
        self.assertTrue(all(len(change["old_blocks"]) == len(change["new_blocks"]) == 1 for change in changes))
        self.assertEqual([change["new_blocks"][0]["location_metadata"]["row"] for change in changes], [2, 3])

    def test_cross_format_comparison_impact_and_citations(self):
        combinations = [
            (word_bytes("Temporary changes require review."), word_bytes("Temporary changes require approved review."), xlsx_bytes()),
            (pdf_bytes(["Temporary changes require review."]), pdf_bytes(["Temporary changes require approved review."]), xlsx_bytes()),
            (xlsx_bytes(), xlsx_bytes(changed=True), pdf_bytes(["Temporary changes require approved duration review."])),
        ]
        for old, new, child in combinations:
            with self.subTest(parent=detect_format(old, "parent"), child=detect_format(child, "child")):
                transport = FixtureTransport()
                transport.bodies = {"1": old, "2": new, "3": child}
                data = prepare_case(WrsClient(BASE, transport), self.root, {
                    "number": "P100", "old_version": "A.1", "new_version": "B.1",
                    "children": [{"number": "D100", "version": "C.1"}],
                }, lambda message: None)
                self.assertTrue(data["changes"])
                context = EvidenceIndex(data).context("Review downstream temporary duration process impact.", plan={
                    "mode": "impact_analysis", "document_ids": [], "change_ids": [],
                    "query": "temporary duration process review", "clarification": "",
                })
                self.assertTrue(any(pair["source_ids"] for pair in context["change_evidence"]))
                self.assertTrue(all(source["location_metadata"] for source in context["sources"]))
                validate_answer(answer_for(context), context)

    def test_pdf_and_excel_enter_library_preview_with_exact_identity(self):
        for body in (xlsx_bytes(), pdf_bytes(["Temporary changes require approved review."])):
            transport = FixtureTransport()
            transport.bodies["3"] = body
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                document = transport.documents[2]
                name, source = WrsClient(BASE, transport).download(document, root)
                library = DocumentLibrary(root / "library", BASE)
                record = library.add(root / name, source, document)
                preview = library.preview(record["id"])
                self.assertEqual(preview["format"], detect_format(body, name))
                self.assertTrue(all(block["location_metadata"]["version"] == "C.1" for block in preview["blocks"]))

    def test_real_supplied_pdf_extracts_citable_text_without_model_calls(self):
        path = Path(__file__).resolve().parent.parent / "target_file" / "WindChill-Connector-Design-Overview.pdf"
        document = extract(path, "reference")
        self.assertEqual(document["format"], ".pdf")
        self.assertGreater(document["text_length"], 1000)
        self.assertTrue(all(block["location_metadata"]["page"] >= 1 for block in document["blocks"]))
