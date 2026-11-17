from __future__ import annotations

from contextlib import contextmanager
import hashlib
import io
from pathlib import Path
import shutil
import struct
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from content_config import ContentPolicy
from documents import EXTRACTORS, detect_format, extract
from formats import PdfExtractor, XlsExtractor
from local_ocr import ocr_diagnostics, recognize_page


@contextmanager
def fixture_directory():
    root = Path.cwd() / (".format-fixture-" + uuid4().hex)
    root.mkdir()
    try:
        yield root
    finally:
        shutil.rmtree(root)


def compound_bytes(stream_name: str, stream: bytes) -> bytes:
    stream = stream.ljust(4096, b"\x00")
    if len(stream) != 4096:
        raise ValueError("Synthetic stream must fit eight sectors.")
    end, free = 0xFFFFFFFE, 0xFFFFFFFF
    header = bytearray(512)
    header[:8] = bytes.fromhex("d0cf11e0a1b11ae1")
    struct.pack_into("<HHHHH", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIIIIIIII", header, 40, 0, 1, 0, 0, 4096, end, 0, end, 0)
    struct.pack_into("<109I", header, 76, 9, *([free] * 108))

    def entry(name, kind, start, size, child=free):
        body = bytearray(128)
        name_bytes = (name + "\0").encode("utf-16-le")
        body[:len(name_bytes)] = name_bytes
        struct.pack_into("<HBBIII", body, 64, len(name_bytes), kind, 1, free, free, child)
        struct.pack_into("<IQ", body, 116, start, size)
        return body

    directory = entry("Root Entry", 5, end, 0, 1) + entry(stream_name, 2, 1, 4096)
    directory += bytes(512 - len(directory))
    fat = struct.pack("<128I", end, 2, 3, 4, 5, 6, 7, 8, end, 0xFFFFFFFD, *([free] * 118))
    return bytes(header + directory + stream + fat)


def xls_bytes() -> bytes:
    def record(kind, data=b""):
        return struct.pack("<HH", kind, len(data)) + data

    def bof(kind):
        return record(0x0809, struct.pack("<HHHHII", 0x0600, kind, 0x0DBB, 1996, 0, 6))

    strings = ["Function", "Risk", "Result", "Review", "Temporary process", "Hidden evidence"]
    sst = struct.pack("<II", len(strings), len(strings)) + b"".join(
        struct.pack("<H", len(value)) + b"\x00" + value.encode("ascii") for value in strings
    )
    prefix = bof(5) + record(0x42, struct.pack("<H", 1200)) + record(0x22, b"\x00\x00") + record(0xE0, bytes(20))
    bounds = record(0x85, struct.pack("<IBBB", 0, 1, 0, 4) + b"\x00Risk")
    trailer = record(0xFC, sst) + record(0x0A)
    offset = len(prefix + bounds + trailer)
    bounds = record(0x85, struct.pack("<IBBB", offset, 1, 0, 4) + b"\x00Risk")
    sheet = bof(0x10) + record(0x200, struct.pack("<IIHHH", 0, 3, 0, 3, 0))
    for row, col, string_index in ((0, 0, 0), (0, 1, 1), (0, 2, 2), (1, 0, 3), (1, 1, 4), (2, 0, 5)):
        sheet += record(0xFD, struct.pack("<HHHI", row, col, 0, string_index))
    sheet += record(0x06, struct.pack("<HHHdHIH", 1, 2, 0, 6.0, 0, 0, 3) + b"\x1e\x06\x00")
    sheet += record(0x0A)
    return compound_bytes("Workbook", prefix + bounds + trailer + sheet)


def pdf_bytes(texts: list[str], image_pages: set[int] | None = None) -> bytes:
    writer = PdfWriter()
    for number, text in enumerate(texts, 1):
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        resources = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        content = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET" if text else ""
        if number in (image_pages or set()):
            image = DecodedStreamObject()
            image.set_data(b"\xff")
            image.update({
                NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(1), NameObject("/Height"): NumberObject(1),
                NameObject("/ColorSpace"): NameObject("/DeviceGray"), NameObject("/BitsPerComponent"): NumberObject(8),
            })
            resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Im1"): image})
            content += " q 100 0 0 100 100 100 cm /Im1 Do Q"
        page[NameObject("/Resources")] = resources
        stream = DecodedStreamObject()
        stream.set_data(content.encode("ascii"))
        page[NameObject("/Contents")] = stream
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


class LegacyXlsTests(unittest.TestCase):
    def test_real_biff_values_locations_and_cached_formula(self):
        with fixture_directory() as root:
            path = root / "FMEA_A.xls"
            body = xls_bytes()
            path.write_bytes(body)
            result = extract(path, "child")
            self.assertEqual(result["format"], ".xls")
            self.assertEqual(result["extractor_version"], "xls-1")
            self.assertEqual(result["sha256"], hashlib.sha256(body).hexdigest())
            self.assertEqual([block["id"] for block in result["blocks"]], ["S001-R000001", "S001-R000002", "S001-R000003"])
            self.assertIn("C (Result): 6.0", result["blocks"][1]["text"])
            self.assertEqual(result["blocks"][1]["location_metadata"]["row"], 2)
            self.assertIn("Hidden evidence", result["blocks"][2]["text"])
            self.assertTrue(any("stale or empty" in warning for warning in result["warnings"]))
            self.assertTrue(any("never executed" in warning for warning in result["warnings"]))

    def test_ole_detection_uses_streams_not_suffix(self):
        self.assertEqual(detect_format(xls_bytes(), "misnamed.doc"), ".xls")
        self.assertEqual(detect_format(compound_bytes("Book", b"legacy"), "misnamed.pdf"), ".xls")
        self.assertEqual(detect_format(compound_bytes("WordDocument", b"doc"), "misnamed.xls"), ".doc")
        with self.assertRaisesRegex(ValueError, "OLE"):
            detect_format(compound_bytes("PowerPoint Document", b"slides"), "fake.xls")
        with self.assertRaisesRegex(ValueError, "OLE"):
            detect_format(bytes.fromhex("d0cf11e0a1b11ae1") + b"corrupt", "fake.doc")

    def test_xls_limits_and_original_cache_versions(self):
        self.assertEqual(EXTRACTORS[".doc"].cache_identity, "doc-1")
        self.assertEqual(EXTRACTORS[".docx"].cache_identity, "docx-1")
        self.assertEqual(EXTRACTORS[".xlsx"].cache_identity, "xlsx-1:1:100000:1024")
        self.assertEqual(PdfExtractor().cache_identity, "pdf-1:2000")
        with fixture_directory() as root:
            path = root / "risk.xls"
            path.write_bytes(xls_bytes())
            for policy in (ContentPolicy(max_sheet_rows=1), ContentPolicy(max_sheet_columns=1), ContentPolicy(max_xls_cells=1)):
                with patch("formats.POLICY", policy), self.assertRaisesRegex(ValueError, "limit"):
                    XlsExtractor().extract(path)
        with patch("documents.POLICY", ContentPolicy(format_bytes={".xls": 1})), self.assertRaisesRegex(ValueError, "1-byte limit"):
            detect_format(xls_bytes(), "risk.xls")

    def test_acquisition_preserves_legacy_doc_signature_admission_only(self):
        body = XlsExtractor.signature + bytes(512)
        self.assertEqual(detect_format(body, "legacy.doc", strict_package=True), ".doc")
        for filename, strict in (("legacy.doc", False), ("unknown.xls", True), ("unknown.bin", True)):
            with self.subTest(filename=filename, strict=strict), self.assertRaisesRegex(ValueError, "OLE"):
                detect_format(body, filename, strict_package=strict)
        self.assertEqual(detect_format(xls_bytes(), "misnamed.doc", strict_package=True), ".xls")
        with self.assertRaisesRegex(ValueError, "OLE"):
            detect_format(compound_bytes("PowerPoint Document", b"slides"), "legacy.doc", strict_package=True)


class PdfFormatSupportTests(unittest.TestCase):
    def test_200_pages_native_mapping_and_limit_without_embedding(self):
        with fixture_directory() as root:
            path = root / "large.pdf"
            path.write_bytes(pdf_bytes([f"Authorized synthetic page {page}" for page in range(1, 201)]))
            result = extract(path, "child")
            self.assertEqual(result["stats"], {"pages": 200, "pages_without_text": 0})
            self.assertEqual(len(result["blocks"]), 200)
            self.assertEqual([b["location_metadata"]["page"] for b in result["blocks"]], list(range(1, 201)))
            self.assertEqual(result["blocks"][-1]["id"], "PG0200-P0001")
            self.assertEqual(result["extractor_version"], "pdf-1")
            with patch("formats.POLICY", ContentPolicy(max_pdf_pages=199)), self.assertRaisesRegex(ValueError, "page limit"):
                PdfExtractor().extract(path)

    def test_mixed_image_pages_warn_without_changing_native_blocks(self):
        with fixture_directory() as root:
            path = root / "mixed.pdf"
            path.write_bytes(pdf_bytes(["Native layer", "", "Third page"], {1, 2}))
            result = extract(path, "child")
            self.assertEqual([b["id"] for b in result["blocks"]], ["PG0001-P0001", "PG0003-P0001"])
            self.assertTrue(any("mixed text/image" in warning and "1, 2" in warning for warning in result["warnings"]))

    def test_ocr_separate_version_anchors_and_missing_engine(self):
        with fixture_directory() as root:
            path = root / "mixed.pdf"
            path.write_bytes(pdf_bytes(["Native", ""], {1, 2}))
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True)), patch("local_ocr.recognize_page", return_value=("OCR scan evidence", 100)) as ocr:
                result = extract(path, "child")
                self.assertEqual(result["extractor_version"], "pdf-ocr-2")
                self.assertEqual([b["id"] for b in result["blocks"]], ["PG0001-P0001", "PG0001-OCR0001", "PG0002-OCR0001"])
                self.assertEqual(ocr.call_count, 2)
                self.assertEqual(result["stats"]["pages"], 2)
            with patch("local_ocr._executable", return_value=None):
                diagnostics = ocr_diagnostics()
                self.assertFalse(diagnostics["available"])
                with patch("formats.POLICY", ContentPolicy(pdf_ocr=True)), self.assertRaisesRegex(ValueError, "missing.*Tesseract"):
                    PdfExtractor().extract(path)

    def test_ocr_limits_blank_results_and_timeout_are_not_success(self):
        with fixture_directory() as root:
            path = root / "scan.pdf"
            path.write_bytes(pdf_bytes(["", ""], {1, 2}))
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True, max_ocr_pages=1)), patch("local_ocr.recognize_page", return_value=("text", 100)):
                with self.assertRaisesRegex(ValueError, "OCR page limit"):
                    PdfExtractor().extract(path)
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True)), patch("local_ocr.recognize_page", return_value=("", 100)):
                with self.assertRaisesRegex(ValueError, "OCR returned no readable"):
                    PdfExtractor().extract(path)
            available = {"available": True, "detail": "synthetic engine", "executable": "tesseract", "language": "eng"}
            with patch("local_ocr.ocr_diagnostics", return_value=available):
                with self.assertRaisesRegex(ValueError, "pixel limit"):
                    recognize_page(path, 1, ContentPolicy(max_ocr_page_pixels=1), 100)
                with patch("local_ocr.subprocess.run", side_effect=subprocess.TimeoutExpired("synthetic", 1)):
                    with self.assertRaisesRegex(ValueError, "timeout"):
                        recognize_page(path, 1, ContentPolicy(), 80_000_000)

    def test_native_block_bytes_stay_stable_when_ocr_enabled(self):
        with fixture_directory() as root:
            path = root / "native.pdf"
            path.write_bytes(pdf_bytes(["Same original native evidence"]))
            original = extract(path, "child")
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True)):
                revised = extract(path, "child")
            self.assertEqual(original["blocks"], revised["blocks"])
            self.assertEqual(original["sha256"], revised["sha256"])
            self.assertEqual(original["extractor_version"], "pdf-1")
            self.assertEqual(revised["extractor_version"], "pdf-ocr-2")

    def test_60_native_pages_with_images_do_not_consume_ocr_budget(self):
        with fixture_directory() as root:
            path = root / "native-logos.pdf"
            text = "Authorized native procedure text and review evidence. " * 8
            path.write_bytes(pdf_bytes([f"Page {page}. {text}" for page in range(1, 61)], set(range(1, 61))))
            original = extract(path, "child")
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True, max_ocr_pages=1, max_ocr_page_pixels=1, max_ocr_total_pixels=1)), patch(
                "local_ocr.recognize_page", side_effect=AssertionError("Native logos must not trigger OCR")
            ) as ocr:
                result = extract(path, "child")
            ocr.assert_not_called()
            self.assertEqual(original["blocks"], result["blocks"])
            self.assertEqual(result["stats"]["pages"], 60)
            self.assertEqual(result["stats"]["ocr_pages"], 0)
            self.assertEqual(result["stats"]["pages_with_unverified_visuals"], 60)
            self.assertTrue(any("complete image coverage is not claimed" in warning for warning in result["warnings"]))
            self.assertEqual(result["blocks"][-1]["id"], "PG0060-P0001")

    def test_optional_ocr_budget_exhaustion_preserves_all_60_native_pages(self):
        with fixture_directory() as root:
            path = root / "mixed.pdf"
            path.write_bytes(pdf_bytes(["Sparse native evidence"] * 60, set(range(1, 61))))
            original = extract(path, "child")
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True, max_ocr_pages=1)), patch(
                "local_ocr.recognize_page", return_value=("Optional OCR supplement", 100)
            ) as ocr:
                result = extract(path, "child")
            self.assertEqual(ocr.call_count, 1)
            self.assertEqual([block for block in result["blocks"] if "-OCR" not in block["id"]], original["blocks"])
            self.assertEqual(result["stats"]["pages"], 60)
            self.assertEqual(result["stats"]["ocr_pages"], 1)
            self.assertEqual(result["stats"]["pages_with_unverified_visuals"], 59)
            self.assertTrue(any("OCR page limit" in warning and "native text retained" in warning for warning in result["warnings"]))

    def test_required_scan_ocr_is_prioritized_and_empty_scan_is_not_hidden(self):
        with fixture_directory() as root:
            path = root / "mixed.pdf"
            path.write_bytes(pdf_bytes(["Sparse native evidence", ""], {1, 2}))
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True, max_ocr_pages=1)), patch(
                "local_ocr.recognize_page", return_value=("Required scanned evidence", 100)
            ) as ocr:
                result = extract(path, "child")
            self.assertEqual(ocr.call_args.args[1], 2)
            self.assertEqual([block["id"] for block in result["blocks"]], ["PG0001-P0001", "PG0002-OCR0001"])
            with patch("formats.POLICY", ContentPolicy(pdf_ocr=True)), patch("local_ocr.recognize_page", return_value=("", 100)):
                with self.assertRaisesRegex(ValueError, "OCR returned no readable"):
                    extract(path, "child")

    def test_ocr_configuration_validation(self):
        with patch.dict("os.environ", {"WC_PDF_OCR": "true", "WC_PDF_OCR_LANGUAGE": "eng", "WC_PDF_OCR_DPI": "999"}):
            policy = ContentPolicy.load()
            self.assertTrue(policy.pdf_ocr)
            self.assertEqual(policy.pdf_ocr_dpi, 300)
        for key, value in (("WC_PDF_OCR", "maybe"), ("WC_PDF_OCR_LANGUAGE", "../bad"), ("WC_MAX_OCR_PAGES", "0")):
            with patch.dict("os.environ", {key: value}), self.assertRaises(ValueError):
                ContentPolicy.load()


if __name__ == "__main__":
    unittest.main()
