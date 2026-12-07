from __future__ import annotations

from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

from openpyxl import Workbook
from build_structure import retained_structures
from chat import EvidenceIndex
from documents import extract
from llm import ChatError, ModelClient, ModelConfig
from structure import StructureCache, StructurePolicy, build_structure, digest, structure_metrics, validate_structure
import test_diagnostics
import test_format_support
import test_formats


NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def paragraph(text: str, style: str = "", outline: int | None = None) -> str:
    properties = (f'<w:pStyle w:val="{escape(style)}"/>' if style else "")
    if outline is not None:
        properties += f'<w:outlineLvl w:val="{outline}"/>'
    return f"<w:p><w:pPr>{properties}</w:pPr><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def package(body: str, styles: str = "") -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{NAMESPACE}"><w:body>{body}</w:body></w:document>')
        archive.writestr("word/styles.xml", f'<w:styles xmlns:w="{NAMESPACE}">{styles}</w:styles>')
    return output.getvalue()


class StructureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def docx(self, body: str, styles: str = "") -> tuple[dict, Path]:
        path = self.root / "SYN_A.docx"
        path.write_bytes(package(body, styles))
        doc = extract(path, "child")
        doc["provenance"] = {"origin": "https://example.invalid/Windchill", "number": "SYN",
                             "version": "A.1", "object_id": "OR:wt.doc.WTDocument:1"}
        return doc, path

    def test_long_cover_is_bounded_by_structure_not_first_n_blocks(self):
        doc, path = self.docx(paragraph("Approval page", "Heading1")
                              + "".join(paragraph("Authorized signature") for _ in range(80))
                              + paragraph("Purpose", "Heading1") + paragraph("Perform the required checks."))
        before = deepcopy(doc)
        view = build_structure(doc, original=path)
        self.assertEqual([b["role"]["value"] for b in view["blocks"]], ["approval_cover"] * 81 + ["body"] * 2)
        self.assertEqual(view["sections"][0]["block_refs"][-1]["block_id"], "P0081")
        self.assertEqual(doc, before)

    def test_long_revision_history_stops_at_next_structural_heading(self):
        doc, path = self.docx(paragraph("Revision History", "Heading1")
                              + "".join(paragraph(f"Change record {i}") for i in range(100))
                              + paragraph("Procedure", "Heading1") + paragraph("Use the approved revision."))
        view = build_structure(doc, original=path)
        self.assertEqual(structure_metrics(view)["roles"]["revision_history"], 101)
        self.assertEqual(view["blocks"][-1]["role"]["value"], "body")

    def test_revision_mentions_do_not_classify_a_whole_section(self):
        doc, path = self.docx(paragraph("Procedure", "Heading1")
                              + paragraph("Read the revision history before implementing the revision.")
                              + paragraph("Revision requirements", "Heading2") + paragraph("Review exceptions."))
        view = build_structure(doc, original=path)
        self.assertTrue(all(b["role"]["value"] == "body" for b in view["blocks"]))
        self.assertEqual(view["sections"][1]["path"], ["SEC:P0001", "SEC:P0003"])

    def test_duplicate_titles_have_distinct_ids_and_paths(self):
        doc, path = self.docx(paragraph("Purpose", "Heading1") + paragraph("Scope", "Heading2")
                              + paragraph("Purpose", "Heading1") + paragraph("Scope", "Heading2"))
        view = build_structure(doc, original=path)
        self.assertEqual(len(view["sections"]), 4)
        self.assertNotEqual(view["sections"][1]["path"], view["sections"][3]["path"])
        self.assertEqual(view["sections"][0]["block_refs"][-1]["block_id"], "P0002")

    def test_style_inheritance_and_explicit_outline_are_read_only(self):
        styles = '<w:style w:styleId="Custom"><w:basedOn w:val="Root"/></w:style><w:style w:styleId="Root"><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>'
        doc, path = self.docx(paragraph("Purpose", "Custom") + paragraph("Scope", outline=2), styles)
        before = path.read_bytes()
        view = build_structure(doc, original=path)
        self.assertEqual([s["level"] for s in view["sections"]], [2, 3])
        self.assertEqual(view["sections"][0]["hierarchy_status"], "partial")
        self.assertEqual(view["sections"][0]["evidence"][0]["kind"], "style_outline")
        self.assertEqual(path.read_bytes(), before)

    def test_toc_style_does_not_create_body_sections(self):
        doc, path = self.docx(paragraph("Purpose", "TOC1") + paragraph("Procedure", "Heading1") + paragraph("Follow the procedure."))
        view = build_structure(doc, original=path)
        self.assertEqual(view["blocks"][0]["role"]["value"], "table_of_contents")
        self.assertEqual(len(view["sections"]), 1)
        self.assertEqual(view["sections"][0]["heading_ref"]["block_id"], "P0002")

    def test_no_headings_stays_unknown_without_positional_exclusion(self):
        doc, path = self.docx("".join(paragraph(f"Ordinary paragraph {i} mentions revision.") for i in range(45)))
        view = build_structure(doc, original=path)
        self.assertEqual(structure_metrics(view)["unknown_role_blocks"], 45)
        self.assertEqual(view["sections"], [])
        self.assertEqual(len(view["blocks"]), len(doc["blocks"]))

    def test_unstyled_labels_are_candidates_not_invented_sections(self):
        doc, path = self.docx(paragraph("Purpose") + paragraph("Check requirements.") + paragraph("Scope"))
        view = build_structure(doc, original=path)
        self.assertEqual(view["sections"], [])
        self.assertEqual(len(view["heading_candidates"]), 2)
        self.assertTrue(all(b["role"]["value"] == "unknown" for b in view["blocks"]))

    def test_docx_explicit_multirow_headers_map_by_grid_overlap(self):
        def cell(text, width=1):
            return f'<w:tc><w:tcPr><w:gridSpan w:val="{width}"/></w:tcPr>{paragraph(text)}</w:tc>'
        body = ('<w:tbl><w:tr><w:trPr><w:tblHeader/></w:trPr>' + cell("Controls", 2) + '</w:tr>'
                + '<w:tr><w:trPr><w:tblHeader/></w:trPr>' + cell("Action") + cell("Risk") + '</w:tr>'
                + '<w:tr>' + cell("Review") + cell("Seven") + '</w:tr></w:tbl>')
        doc, path = self.docx(body)
        view = build_structure(doc, original=path)
        self.assertEqual([r["block_id"] for r in view["blocks"][3]["table"]["header_refs"]], ["P0001", "P0002"])
        self.assertEqual([r["block_id"] for r in view["blocks"][4]["table"]["header_refs"]], ["P0001", "P0003"])
        self.assertEqual(view["blocks"][3]["table"]["header_status"], "explicit")

    def test_docx_without_native_headers_does_not_guess_first_row(self):
        doc, path = self.docx("<w:tbl><w:tr><w:tc>" + paragraph("Approval") + "</w:tc></w:tr></w:tbl>")
        view = build_structure(doc, original=path)
        self.assertEqual(view["blocks"][0]["table"]["header_status"], "unknown")
        self.assertEqual(view["blocks"][0]["table"]["header_refs"], [])

    def test_excel_multirow_headers_reference_retained_physical_rows(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Risk"
        sheet.merge_cells("A1:D1")
        sheet["A1"] = "Failure analysis"
        sheet.merge_cells("A2:B2")
        sheet["A2"] = "Failure"
        sheet.merge_cells("C2:D2")
        sheet["C2"] = "Risk"
        sheet.append(["Function", "Mode", "Severity", "Action"])
        sheet.append(["Review", "Temporary process", 7, "Owner"])
        path = self.root / "SYN_A.xlsx"
        workbook.save(path)
        workbook.close()
        doc = extract(path, "child")
        before = path.read_bytes()
        view = build_structure(doc, original=path)
        table = view["blocks"][-1]["table"]
        self.assertEqual(table["sheet"], "Risk")
        self.assertEqual(table["row"], 4)
        self.assertEqual([r["block_id"] for r in table["columns"]["B"]["header_refs"]], ["S001-R000002", "S001-R000003"])
        self.assertEqual(table["header_status"], "inferred")
        self.assertEqual(view["blocks"][0]["ref"]["block_id"], "S001-R000001")
        self.assertEqual(path.read_bytes(), before)

    def test_legacy_xls_uses_retained_sheet_rows_without_guessing_headers(self):
        path = self.root / "SYN_A.xls"
        path.write_bytes(test_format_support.xls_bytes())
        doc = extract(path, "child")
        view = build_structure(doc)
        row = view["blocks"][-1]
        self.assertEqual(doc["format"], ".xls")
        self.assertEqual(row["table"]["sheet"], "Risk")
        self.assertEqual(row["table"]["sheet_index"], 1)
        self.assertEqual(row["table"]["row"], 3)
        self.assertEqual(row["table"]["header_status"], "unknown")
        self.assertEqual(row["table_status"], "mapped")
        self.assertIn("Legacy XLS uses retained physical sheet/row text only", " ".join(view["limitations"]))
        validate_structure(view, doc)

    def test_repeated_excel_header_values_remain_ambiguous(self):
        workbook = Workbook()
        workbook.active.append(["Action", "Owner"])
        workbook.active.append(["Action", "Someone"])
        path = self.root / "SYN_A.xlsx"
        workbook.save(path)
        workbook.close()
        view = build_structure(extract(path, "child"), original=path)
        self.assertEqual(view["blocks"][-1]["table"]["columns"]["A"]["status"], "unknown")
        self.assertEqual(view["blocks"][-1]["table"]["columns"]["A"]["header_refs"], [])

    def test_doc_and_pdf_low_confidence_labels_do_not_invent_hierarchy(self):
        doc = test_diagnostics.document("SYN", "A", "child")
        doc["format"], doc["extractor_version"] = ".doc", "doc-1"
        view = build_structure(doc)
        self.assertEqual(view["sections"], [])
        self.assertTrue(any(c["label"] == "purpose" and c["status"] == "unknown" for c in view["heading_candidates"]))
        self.assertTrue(all(b["role"]["value"] == "unknown" and b["table_status"] == "unknown" for b in view["blocks"]))
        path = self.root / "SYN_A.pdf"
        path.write_bytes(test_formats.pdf_bytes(["PURPOSE", "SCOPE", "PROCEDURE"]))
        view = build_structure(extract(path, "child"), original=path)
        self.assertEqual(len(view["heading_candidates"]), 3)
        self.assertEqual(view["sections"], [])
        self.assertTrue(all(c["level"] is None for c in view["heading_candidates"]))

    def test_character_offsets_are_unicode_code_points_and_bounds_are_checked(self):
        doc, path = self.docx(paragraph("Purpose", "Heading1") + paragraph("A\U0001f600B"))
        view = build_structure(doc, original=path)
        self.assertEqual(view["blocks"][1]["ref"]["end"], 3)
        bad = deepcopy(view)
        bad["sections"][0]["heading_ref"]["end"] = 10000
        with self.assertRaisesRegex(ChatError, "boundaries"):
            validate_structure(bad, doc)
        bad = deepcopy(view)
        bad["blocks"][1]["section_path"] = []
        with self.assertRaisesRegex(ChatError, "path"):
            validate_structure(bad, doc)
        bad = deepcopy(view)
        bad["sections"][0]["parent_id"] = "missing"
        with self.assertRaisesRegex(ChatError, "ancestry"):
            validate_structure(bad, doc)

    def test_native_mismatch_or_bad_original_hash_stops(self):
        doc, path = self.docx(paragraph("Purpose", "Heading1"))
        wrong = deepcopy(doc)
        wrong["blocks"][0]["text"] = "A different retained representation."
        with self.assertRaisesRegex(ChatError, "exactly match"):
            build_structure(wrong, original=path)
        path.write_bytes(b"wrong")
        with self.assertRaisesRegex(ChatError, "checksum"):
            build_structure(doc, original=path)

    def test_deterministic_rebuild_preserves_source_and_cache_bytes(self):
        doc, path = self.docx(paragraph("Purpose", "Heading1") + paragraph("Ordinary text."))
        before, original = deepcopy(doc), path.read_bytes()
        cache = StructureCache(self.root / "derived")
        first = cache.get_or_build(doc, original=path)
        saved = next(cache.directory.glob("*.json")).read_bytes()
        self.assertEqual(first, cache.get_or_build(doc, original=path))
        self.assertEqual(first, cache.get_or_build(doc, original=path, rebuild=True))
        self.assertEqual(next(cache.directory.glob("*.json")).read_bytes(), saved)
        self.assertEqual(doc, before)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual([p.suffix for p in cache.directory.iterdir()], [".json"])

    def test_policy_environment_version_object_and_representation_are_isolated(self):
        doc, path = self.docx(paragraph("Purpose", "Heading1"))
        cache = StructureCache(self.root / "derived")
        keys = {cache.get_or_build(doc)["cache_key"], cache.get_or_build(doc, original=path)["cache_key"],
                cache.get_or_build(doc, policy=StructurePolicy("structure-v2"))["cache_key"]}
        for field, value in (("origin", "https://other.invalid/Windchill"), ("version", "B.1"), ("object_id", "OR:wt.doc.WTDocument:2")):
            other = deepcopy(doc)
            other["provenance"][field] = value
            keys.add(cache.get_or_build(other)["cache_key"])
        other = deepcopy(doc)
        other["extractor_version"] = "docx-2"
        keys.add(cache.get_or_build(other)["cache_key"])
        other = deepcopy(doc)
        other["blocks"][0]["style"] = "Normal"
        keys.add(cache.get_or_build(other)["cache_key"])
        self.assertEqual(len(keys), 8)
        self.assertEqual(len(list(cache.directory.glob("*.json"))), 8)

    def test_corrupt_cache_fails_explicitly_and_rebuild_is_opt_in(self):
        doc, path = self.docx(paragraph("Purpose", "Heading1"))
        cache = StructureCache(self.root / "derived")
        view = cache.get_or_build(doc, original=path)
        target = cache.directory / (view["cache_key"] + ".json")
        saved = json.loads(target.read_text())
        saved["view"]["blocks"][0]["ref"]["end"] = 99999
        saved["sha256"] = digest(saved["view"])
        target.write_text(json.dumps(saved))
        with self.assertRaises(ChatError):
            cache.get_or_build(doc, original=path)
        self.assertEqual(cache.get_or_build(doc, original=path, rebuild=True), view)
        path.write_bytes(b"modified")
        with self.assertRaisesRegex(ChatError, "checksum"):
            cache.get_or_build(doc, original=path)

    def test_all_four_answer_contexts_and_model_requests_stay_unchanged(self):
        data = test_diagnostics.case_data()
        before = deepcopy(data)
        client = ModelClient(ModelConfig("synthetic-secret", provider="openai", base_url="https://example.invalid/v1"))
        for task in ("summary", "qa", "comparison", "impact"):
            with self.subTest(task=task), patch("llm.build_opener") as opener:
                opener.return_value.open.side_effect = [io.BytesIO(test_diagnostics.provider_response()), io.BytesIO(test_diagnostics.provider_response())]
                question, plan = test_diagnostics.plan_for_task(data, task)
                expected = EvidenceIndex(data).context(question, plan=plan)
                client.complete(expected, [], question)
                first = opener.return_value.open.call_args
                with patch("structure.detect_format", side_effect=AssertionError("No originals were requested")):
                    for doc in [*data["parents"].values(), *data["children"]]:
                        StructureCache(self.root / "derived").get_or_build(doc)
                actual = EvidenceIndex(data).context(question, plan=plan)
                client.complete(actual, [], question)
                second = opener.return_value.open.call_args
                self.assertEqual(actual, expected)
                self.assertEqual(first.args[0].data, second.args[0].data)
                self.assertEqual(first.args[0].headers, second.args[0].headers)
                self.assertEqual(first.kwargs, second.kwargs)
                self.assertEqual(opener.return_value.open.call_count, 2)
        self.assertEqual(data, before)

    def test_invalid_duplicate_blocks_and_private_cache_paths_are_rejected(self):
        doc, _ = self.docx(paragraph("Purpose", "Heading1"))
        doc["blocks"].append(deepcopy(doc["blocks"][0]))
        with self.assertRaisesRegex(ChatError, "Duplicate"):
            build_structure(doc)
        doc["blocks"].pop()
        doc["format"] = ".html"
        with self.assertRaisesRegex(ChatError, "Unsupported"):
            build_structure(doc)
        with self.assertRaisesRegex(ChatError, "outside"):
            retained_structures(self.root, "1" * 32, "2" * 32, self.root / "derived")
        self.assertFalse((self.root / "derived").exists())


if __name__ == "__main__":
    unittest.main()
