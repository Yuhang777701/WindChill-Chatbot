from __future__ import annotations

from dataclasses import dataclass, field
import os


@dataclass(frozen=True)
class ContentPolicy:
    max_documents: int = 12
    max_children: int = 10
    format_bytes: dict[str, int] = field(default_factory=lambda: {
        ".doc": 20 * 1024 * 1024, ".docx": 20 * 1024 * 1024,
        ".xlsx": 20 * 1024 * 1024, ".xls": 20 * 1024 * 1024,
        ".pdf": 20 * 1024 * 1024,
    })
    max_package_entries: int = 5000
    max_unpacked_bytes: int = 64 * 1024 * 1024
    max_changes: int = 40
    xlsx_header_rows: int = 1
    max_sheet_rows: int = 100000
    max_sheet_columns: int = 1024
    max_pdf_pages: int = 2000
    xls_header_rows: int = 1
    max_xls_sheets: int = 128
    max_xls_cells: int = 2_000_000
    # OCR is local and opt-in; enabling it uses a separate parser/cache version.
    pdf_ocr: bool = False
    pdf_ocr_language: str = "eng"
    pdf_ocr_dpi: int = 150
    pdf_ocr_min_native_chars: int = 200
    max_ocr_pages: int = 50
    max_ocr_page_pixels: int = 16_000_000
    max_ocr_total_pixels: int = 80_000_000
    ocr_timeout_seconds: int = 30
    max_pdf_text_chars: int = 4_000_000

    @classmethod
    def load(cls) -> ContentPolicy:
        def positive(name: str, default: int) -> int:
            raw = os.environ.get(name, str(default))
            try:
                value = int(raw)
            except ValueError as error:
                raise ValueError(f"{name} must be a positive integer.") from error
            if value <= 0:
                raise ValueError(f"{name} must be a positive integer.")
            return value

        defaults = cls()
        ocr = os.environ.get("WC_PDF_OCR", "0").lower().strip()
        if ocr not in {"0", "1", "false", "true"}:
            raise ValueError("WC_PDF_OCR must be 0/1 or false/true.")
        language = os.environ.get("WC_PDF_OCR_LANGUAGE", defaults.pdf_ocr_language).strip()
        if not language or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_+" for char in language):
            raise ValueError("WC_PDF_OCR_LANGUAGE must contain local Tesseract language identifiers, e.g. eng.")
        return cls(
            max_documents=positive("WC_MAX_CONTENT_DOCUMENTS", defaults.max_documents),
            max_children=positive("WC_MAX_IMPACT_CHILDREN", defaults.max_children),
            format_bytes={
                extension: positive("WC_MAX_" + extension[1:].upper() + "_BYTES", size)
                for extension, size in defaults.format_bytes.items()
            },
            max_package_entries=positive("WC_MAX_PACKAGE_ENTRIES", defaults.max_package_entries),
            max_unpacked_bytes=positive("WC_MAX_UNPACKED_BYTES", defaults.max_unpacked_bytes),
            max_changes=positive("WC_MAX_COMPARISON_CHANGES", defaults.max_changes),
            xlsx_header_rows=positive("WC_XLSX_HEADER_ROWS", defaults.xlsx_header_rows),
            max_sheet_rows=positive("WC_MAX_SHEET_ROWS", defaults.max_sheet_rows),
            max_sheet_columns=positive("WC_MAX_SHEET_COLUMNS", defaults.max_sheet_columns),
            max_pdf_pages=positive("WC_MAX_PDF_PAGES", defaults.max_pdf_pages),
            xls_header_rows=positive("WC_XLS_HEADER_ROWS", defaults.xls_header_rows),
            max_xls_sheets=positive("WC_MAX_XLS_SHEETS", defaults.max_xls_sheets),
            max_xls_cells=positive("WC_MAX_XLS_CELLS", defaults.max_xls_cells),
            pdf_ocr=ocr in {"1", "true"},
            pdf_ocr_language=language,
            pdf_ocr_dpi=min(300, positive("WC_PDF_OCR_DPI", defaults.pdf_ocr_dpi)),
            pdf_ocr_min_native_chars=positive("WC_PDF_OCR_MIN_NATIVE_CHARS", defaults.pdf_ocr_min_native_chars),
            max_ocr_pages=positive("WC_MAX_OCR_PAGES", defaults.max_ocr_pages),
            max_ocr_page_pixels=positive("WC_MAX_OCR_PAGE_PIXELS", defaults.max_ocr_page_pixels),
            max_ocr_total_pixels=positive("WC_MAX_OCR_TOTAL_PIXELS", defaults.max_ocr_total_pixels),
            ocr_timeout_seconds=positive("WC_OCR_TIMEOUT_SECONDS", defaults.ocr_timeout_seconds),
            max_pdf_text_chars=positive("WC_MAX_PDF_TEXT_CHARS", defaults.max_pdf_text_chars),
        )


POLICY = ContentPolicy.load()
