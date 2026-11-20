from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import categorize, compare, query_for, rank_evidence, word_diff
from documents import display_fields, extract, extract_docx
from fixture_case import build, historical_extract

DEMO = Path(__file__).resolve().parent
ROOT = DEMO.parent
ST1126_CHILDREN = ROOT / "test_documents" / "st1126-2" / "children"


class ExtractionTests(unittest.TestCase):
    def test_tables_nested_textboxes_and_deleted_text(self) -> None:
        xml = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
        <w:body><w:p><w:r><w:t>main</w:t></w:r>
        <w:del><w:r><w:delText>deleted</w:delText></w:r></w:del>
        <w:r><w:pict><w:txbxContent><w:p><w:r><w:t>textbox</w:t></w:r></w:p>
        </w:txbxContent></w:pict></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        </w:body></w:document>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.docx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", xml)
                archive.writestr("word/media/image1.png", b"test")
            blocks, warnings, stats = extract_docx(path)
        self.assertEqual([block["text"] for block in blocks], ["main", "textbox", "cell"])
        self.assertIn("text box", blocks[1]["location"])
        self.assertIn("row 1 / cell 1", blocks[2]["location"])
        self.assertEqual(stats, {"media": 1, "tables": 1})
        self.assertTrue(any("Tracked changes" in warning for warning in warnings))

    def test_doc_fields_keep_results_not_instructions(self) -> None:
        self.assertEqual(display_fields("a\x13REF hidden\x14shown\x15b"), "ashownb")
        self.assertEqual(display_fields("x\x13HIDDEN\x15y"), "xy")
        self.assertEqual(
            display_fields("\x13OUTER\x14a\x13INNER\x14b\x15c\x15"), "abc"
        )

    def test_actual_legacy_doc_contains_main_text(self) -> None:
        document = extract(ST1126_CHILDREN / "FMITW015_D.doc", "child")
        text = "\n".join(block["text"] for block in document["blocks"])
        self.assertIn("MAINTENANCE MANAGEMENT", text)
        self.assertIn("ST1126-2 Seascape Change Process", text)
        self.assertGreater(len(document["blocks"]), 100)
        self.assertTrue(any("not read" in warning for warning in document["warnings"]))

    def test_unsupported_format_raises(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            path.write_text("test", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                extract(path, "child")


class CurrentEnvironmentTests(unittest.TestCase):
    def test_current_m_av_files_extract_their_own_content(self) -> None:
        for identity in ("QPR00029_M", "RQIDC001_AV"):
            with self.subTest(identity=identity):
                document = extract(ST1126_CHILDREN / (identity + ".docx"), "child")
                self.assertEqual(document["id"], identity)
                self.assertEqual(document["filename"], identity + ".docx")
                self.assertGreater(document["text_length"], 1000)
                self.assertEqual(len(document["blocks"]), len({b["id"] for b in document["blocks"]}))
                self.assertTrue(all(b["text"] and b["location"] for b in document["blocks"]))

    def test_av_deviation_request_is_grounded_in_current_file(self) -> None:
        document = extract(ST1126_CHILDREN / "RQIDC001_AV.docx", "child")
        self.assertTrue(any("The initiator shall create a DA Request" in b["text"] for b in document["blocks"]))

    def test_historical_fallback_is_exact_and_test_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "child_document" / "RQIDC001_AY.docx"
            document = historical_extract(path, "child", root)
            self.assertEqual(document["id"], "RQIDC001_AY")
            with self.assertRaises(FileNotFoundError):
                historical_extract(path.with_name("UNAVAILABLE_A.docx"), "child", root)
            with self.assertRaises(FileNotFoundError):
                extract(path, "child")


class DiffTests(unittest.TestCase):
    def test_diff_reconstructs_both_inputs(self) -> None:
        old, new = "Maximum 60 days.\nNext line", "Maximum selected days.\nNext line"
        result = word_diff(old, new)
        self.assertEqual("".join(part["text"] for part in result["old"]), old)
        self.assertEqual("".join(part["text"] for part in result["new"]), new)
        self.assertTrue(any(part["kind"] == "insert" for part in result["new"]))

    def test_history_is_not_classified_as_a_requirement(self) -> None:
        # A genuine revision-history description row is substantive "approval",
        # never demoted to administrative by a raw offset nor misread as a body
        # requirement. Prior logic used `offset < 145` to demote it; that gate
        # varied with extraction and has been replaced by content detection.
        self.assertEqual(categorize("AC", "All temporary changes shall have Cloud System", 30)[0], "requirement")
        self.assertEqual(
            categorize("AC", "AD\nUpdate approvers removing WB Lim & Ket Polachan", 3)[0], "approval",
        )

    def test_editorial_punctuation(self) -> None:
        self.assertEqual(categorize("e.g. checkin", "e.g., check in", 300)[0], "editorial")

    def test_insertion_keeps_empty_old_side(self) -> None:
        changes = compare(
            {"blocks": []},
            {"blocks": [{"id": "P0001", "text": "new", "location": "body"}]},
        )
        self.assertEqual(changes[0]["old_blocks"], [])
        self.assertEqual(changes[0]["new_text"], "new")

    def test_unrelated_child_does_not_get_a_candidate(self) -> None:
        document = {"blocks": [{"id": "P0001", "text": "Clean the optical lens"}]}
        self.assertEqual(
            rank_evidence(["effectivity", "duration"], document, document["blocks"]), []
        )


class ActualCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = build(ROOT, DEMO)

    def test_all_nine_inputs_and_all_pairs_are_present(self) -> None:
        self.assertEqual(len(self.data["children"]), 7)
        self.assertEqual(self.data["parents"]["new"]["filename"], "ST1126-2_AD.docx")
        self.assertEqual(len(self.data["pairs"]), len(self.data["changes"]) * 7)
        self.assertEqual(len({pair["id"] for pair in self.data["pairs"]}), len(self.data["pairs"]))
        for document in [*self.data["parents"].values(), *self.data["children"]]:
            self.assertEqual(len(document["sha256"]), 64)
            self.assertGreater(document["text_length"], 1000)

    def test_required_parent_changes_are_found_in_body(self) -> None:
        categories = [change["category"] for change in self.data["changes"]]
        self.assertEqual(categories.count("requirement"), 5)
        self.assertEqual(categories.count("reference"), 1)
        self.assertEqual(categories.count("terminology"), 2)
        self.assertTrue(any(
            "selected duration" in change["new_text"]
            and change["category"] == "requirement" for change in self.data["changes"]
        ))

    def test_every_evidence_quote_has_an_exact_source_anchor(self) -> None:
        docs = {doc["id"]: doc for doc in self.data["children"]}
        for pair in self.data["pairs"]:
            blocks = {block["id"]: block for block in docs[pair["document_id"]]["blocks"]}
            self.assertIn(pair["status"], {"candidate", "no_match", "manual"})
            for evidence in pair["evidence"]:
                self.assertEqual(blocks[evidence["id"]]["text"], evidence["text"])
                self.assertGreater(evidence["score"], 0)

    def test_da_maximum_life_is_retrieved_for_temporary_change(self) -> None:
        change = next(
            item for item in self.data["changes"]
            if "All temporary changes shall" in item["new_text"]
        )
        pair = next(
            item for item in self.data["pairs"]
            if item["change_id"] == change["id"] and item["document_id"] == "RQIDC001_AV"
        )
        self.assertTrue(query_for(change))
        self.assertTrue(any(
            "90 days" in block["text"] and "60 days" in block["text"] and "ECN" in block["text"]
            for block in pair["evidence"]
        ))

    def test_missing_references_are_not_treated_as_loaded(self) -> None:
        self.assertEqual(self.data["missing_references"], ["D2000034047", "D2000034046"])
        insight = self.data["insights"][0]
        self.assertEqual(insight["document_id"], "RQIDC001_AV")
        self.assertIn("not a confirmed conflict", insight["text"])

    def test_generated_report_matches_inputs(self) -> None:
        report = json.loads((DEMO / "web" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["case_id"], self.data["case_id"])
        self.assertEqual(len(report["pairs"]), len(self.data["pairs"]))


if __name__ == "__main__":
    unittest.main()
