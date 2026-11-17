from __future__ import annotations

from datetime import date, datetime
import io
from pathlib import Path
import re

from content_config import POLICY


class XlsExtractor:
    """Read stored BIFF values only; xlrd never calculates formulas or runs VBA."""

    version = "xls-1"
    signature = bytes.fromhex("d0cf11e0a1b11ae1")
    package_member = ""
    media_type = "application/vnd.ms-excel"

    @property
    def cache_identity(self) -> str:
        return f"{self.version}:{POLICY.xls_header_rows}:{POLICY.max_sheet_rows}:{POLICY.max_sheet_columns}:{POLICY.max_xls_sheets}:{POLICY.max_xls_cells}"

    def extract(self, path: Path) -> tuple[list[dict], list[str], dict[str, int]]:
        try:
            import xlrd
        except ImportError as error:
            raise ValueError("Legacy XLS reader is missing: install demo/requirements.txt (xlrd).") from error
        try:
            workbook = xlrd.open_workbook(
                file_contents=path.read_bytes(), on_demand=True, ragged_rows=True,
                logfile=io.StringIO(),
            )
        except xlrd.XLRDError as error:
            raise ValueError(f"Legacy XLS could not be read (invalid/encrypted or unsupported workbook): {error}") from error
        blocks = []
        cells_read = 0
        try:
            if workbook.nsheets > POLICY.max_xls_sheets:
                raise ValueError("XLS exceeds the configured sheet limit.")
            for sheet_index in range(workbook.nsheets):
                sheet = workbook.sheet_by_index(sheet_index)
                if sheet.nrows > POLICY.max_sheet_rows or sheet.ncols > POLICY.max_sheet_columns:
                    raise ValueError(f"Sheet {sheet.name}: dimensions exceed the configured row/column limits.")
                cells_read += sheet.nrows * sheet.ncols
                if cells_read > POLICY.max_xls_cells:
                    raise ValueError("XLS exceeds the configured cumulative cell limit.")

                def value_at(row: int, column: int) -> str:
                    if column >= sheet.row_len(row):
                        return ""
                    cell = sheet.cell(row, column)
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        return ""
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            return xlrd.xldate_as_datetime(cell.value, workbook.datemode).isoformat()
                        except (ValueError, OverflowError):
                            return f"[invalid stored Excel date: {cell.value}]"
                    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        return str(bool(cell.value))
                    if cell.ctype == xlrd.XL_CELL_ERROR:
                        return "[stored Excel error: " + xlrd.error_text_from_code.get(cell.value, str(cell.value)) + "]"
                    return " ".join(str(cell.value).split())

                from openpyxl.utils import get_column_letter
                headers = [
                    " > ".join(filter(None, (value_at(row, col) for row in range(min(POLICY.xls_header_rows, sheet.nrows)))))
                    or get_column_letter(col + 1)
                    for col in range(sheet.ncols)
                ]
                for row in range(sheet.nrows):
                    cells = []
                    for col in range(sheet.row_len(row)):
                        value = value_at(row, col)
                        if value:
                            cells.append(f"{get_column_letter(col + 1)} ({headers[col]}): {value}")
                    if cells:
                        blocks.append({
                            "id": f"S{sheet_index + 1:03d}-R{row + 1:06d}",
                            "text": sheet.name + " | " + " | ".join(cells),
                            "location": f"Sheet {sheet.name} / row {row + 1}", "style": "",
                            "location_metadata": {"sheet": sheet.name, "sheet_index": sheet_index + 1, "row": row + 1},
                        })
                workbook.unload_sheet(sheet_index)
            return blocks, [
                "Legacy binary XLS is read locally per physical sheet/row; macros, formulas and external links are never executed.",
                "Only stored values are available: formula caches can be stale or empty; expressions and the distinction between blank cells and missing formula results are unavailable. Recalculate in an authorized spreadsheet application if needed.",
                "Hidden sheets/rows are included. Charts, images, merged layout and formatting are not interpreted; verify complex tables against the original.",
                "WC_XLS_HEADER_ROWS controls physical header rows; header text is not inferred as evidence outside its original row.",
            ], {"sheets": workbook.nsheets, "rows": len(blocks), "cells_inspected": cells_read}
        finally:
            workbook.release_resources()


class XlsxExtractor:
    version = "xlsx-1"
    signature = b"PK"
    package_member = "xl/workbook.xml"
    media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @property
    def cache_identity(self) -> str:
        return f"{self.version}:{POLICY.xlsx_header_rows}:{POLICY.max_sheet_rows}:{POLICY.max_sheet_columns}"

    def extract(self, path: Path) -> tuple[list[dict], list[str], dict[str, int]]:
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter
        from openpyxl.utils.exceptions import InvalidFileException

        body = path.read_bytes()
        try:
            workbook = load_workbook(io.BytesIO(body), data_only=True, keep_links=False)
            formulas = load_workbook(io.BytesIO(body), data_only=False, keep_links=False)
        except InvalidFileException as error:
            raise ValueError(f"XLSX workbook could not be read: {error}") from error
        blocks = []
        missing_values = 0
        try:
            for sheet_index, sheet in enumerate(workbook.worksheets, 1):
                if sheet.max_row > POLICY.max_sheet_rows or sheet.max_column > POLICY.max_sheet_columns:
                    raise ValueError(f"Sheet {sheet.title}: dimensions exceed the configured row/column limits.")
                rows = list(sheet.iter_rows(values_only=True))
                populated = [
                    i for i, row in enumerate(rows)
                    if any(value is not None for value in row)
                    or any(formulas[sheet.title].cell(i + 1, col).data_type == "f" for col in range(1, len(row) + 1))
                ]
                if not populated:
                    continue
                first = populated[0]
                # Skip a merged title banner, not rows of actual evidence.
                while first + 1 < len(rows) and len({v for v in rows[first] if v is not None}) == 1:
                    following = next((i for i in populated if i > first), None)
                    if following is None or sum(v is not None for v in rows[following]) <= 1:
                        break
                    first = following
                header_end = min(first + POLICY.xlsx_header_rows, len(rows))
                for merged in sheet.merged_cells.ranges:
                    if merged.min_row == first + 1:
                        header_end = min(len(rows), max(
                            header_end, merged.max_row,
                            first + 2 if merged.max_col - merged.min_col + 1 < sheet.max_column
                            and merged.max_col > merged.min_col else first + 1,
                        ))
                headers = []
                for column in range(1, sheet.max_column + 1):
                    labels = []
                    for row in range(first + 1, header_end + 1):
                        value = sheet.cell(row, column).value
                        if value is None:
                            merged = next((r for r in sheet.merged_cells.ranges if r.min_row <= row <= r.max_row
                                           and r.min_col <= column <= r.max_col), None)
                            if merged:
                                value = sheet.cell(merged.min_row, merged.min_col).value
                        if value is not None and str(value) not in labels:
                            labels.append(str(value))
                    headers.append(" > ".join(labels) or get_column_letter(column))
                for row_index, values in enumerate(rows, 1):
                    cells = []
                    for column_index, value in enumerate(values, 1):
                        formula = formulas[sheet.title].cell(row_index, column_index)
                        if value is None and formula.data_type == "f":
                            value = "[formula has no cached value: " + str(formula.value) + "]"
                            missing_values += 1
                        if value is None:
                            continue
                        text = value.isoformat() if isinstance(value, (date, datetime)) else str(value)
                        cells.append(f"{get_column_letter(column_index)} ({headers[column_index - 1]}): {' '.join(text.split())}")
                    if cells:
                        blocks.append({
                            "id": f"S{sheet_index:03d}-R{row_index:06d}",
                            "text": f"{sheet.title} | " + " | ".join(cells),
                            "location": f"Sheet {sheet.title} / row {row_index}", "style": "",
                            "location_metadata": {"sheet": sheet.title, "sheet_index": sheet_index, "row": row_index},
                        })
            warnings = [
                "XLSX evidence is extracted per physical sheet/row with column headers; merged header values are carried forward.",
                "Header detection skips title banners; WC_XLSX_HEADER_ROWS controls additional header rows. Verify complex table layouts against the original.",
                "Formulas and external links are never executed. Hidden sheets/rows are included; charts, images and macros are not interpreted.",
            ]
            if missing_values:
                warnings.append(f"{missing_values} formula cells have no cached value; expressions are shown, not computed results.")
            return blocks, warnings, {"sheets": len(workbook.worksheets), "rows": len(blocks), "uncached_formulas": missing_values}
        finally:
            workbook.close()
            formulas.close()


class PdfExtractor:
    signature = b"%PDF-"
    package_member = ""
    media_type = "application/pdf"

    @property
    def version(self) -> str:
        return "pdf-ocr-2" if POLICY.pdf_ocr else "pdf-1"

    @property
    def cache_identity(self) -> str:
        identity = f"{self.version}:{POLICY.max_pdf_pages}"
        if POLICY.pdf_ocr:
            from local_ocr import ocr_diagnostics
            diagnostic = ocr_diagnostics(POLICY.pdf_ocr_language)
            identity += ":" + repr((
                POLICY.pdf_ocr_language, POLICY.pdf_ocr_dpi, POLICY.max_ocr_pages,
                POLICY.max_ocr_page_pixels, POLICY.max_ocr_total_pixels,
                POLICY.ocr_timeout_seconds, POLICY.max_pdf_text_chars,
                POLICY.pdf_ocr_min_native_chars, diagnostic,
            ))
        return identity

    def extract(self, path: Path) -> tuple[list[dict], list[str], dict[str, int]]:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        page_blocks = {}
        no_text_pages = []
        image_pages = []
        ocr_pages = []
        ocr_warnings = []
        required_ocr = []
        optional_ocr = []
        unverified_visual_pages = []
        text_chars = 0
        rendered_pixels = 0
        try:
            reader = PdfReader(path)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDF content is not supported; obtain an authorized unencrypted copy.")
            if len(reader.pages) > POLICY.max_pdf_pages:
                raise ValueError("PDF exceeds the configured page limit.")
            for page_number, page in enumerate(reader.pages, 1):
                page_blocks[page_number] = []
                resources = page.get("/Resources") or {}
                if hasattr(resources, "get_object"):
                    resources = resources.get_object()
                objects = resources.get("/XObject") or {}
                if hasattr(objects, "get_object"):
                    objects = objects.get_object()
                has_images = any(obj.get_object().get("/Subtype") in {"/Image", "/Form"} for obj in objects.values())
                # Inline images are not listed in /XObject.
                if not has_images and page.get_contents() is not None:
                    has_images = any(operator == b"INLINE IMAGE" for _, operator in page.get_contents().operations)
                if has_images:
                    image_pages.append(page_number)
                text = page.extract_text() or ""
                text_chars += len(text)
                if text_chars > POLICY.max_pdf_text_chars:
                    raise ValueError("PDF exceeds the configured extracted-text character limit.")
                paragraphs = [re.sub(r"\s+", " ", part).strip() for part in re.split(r"\n\s*\n", text)]
                paragraphs = [part for part in paragraphs if part]
                if not paragraphs:
                    no_text_pages.append(page_number)
                for paragraph, text in enumerate(paragraphs, 1):
                    page_blocks[page_number].append({
                        "id": f"PG{page_number:04d}-P{paragraph:04d}", "text": text,
                        "location": f"Page {page_number} / paragraph {paragraph}", "style": "",
                        "location_metadata": {"page": page_number, "paragraph": paragraph},
                    })
                if POLICY.pdf_ocr:
                    if not paragraphs:
                        required_ocr.append(page_number)
                    elif has_images:
                        # Native character count is a routing heuristic, not
                        # evidence that a logo/chart/image has no missing text.
                        if sum(map(len, paragraphs)) >= POLICY.pdf_ocr_min_native_chars:
                            unverified_visual_pages.append(page_number)
                        else:
                            optional_ocr.append(page_number)
            pages = len(reader.pages)
        except PdfReadError as error:
            raise ValueError(f"PDF text could not be read: {error}") from error
        if POLICY.pdf_ocr:
            from local_ocr import recognize_page

            attempts = 0
            optional_stopped = False
            # Budget mandatory image-only pages first. Optional supplements
            # cannot consume space reserved for the complete native text layer.
            for page_number, required in [(number, True) for number in required_ocr] + [(number, False) for number in optional_ocr]:
                if not required and optional_stopped:
                    unverified_visual_pages.append(page_number)
                    continue
                try:
                    if attempts >= POLICY.max_ocr_pages:
                        raise ValueError("PDF exceeds the configured OCR page limit.")
                    attempts += 1
                    ocr_text, pixels = recognize_page(path, page_number, POLICY, POLICY.max_ocr_total_pixels - rendered_pixels)
                    rendered_pixels += pixels
                    if not ocr_text.strip():
                        raise ValueError(f"Page {page_number}: local OCR returned no readable text; image content remains unverified.")
                    if text_chars + len(ocr_text) > POLICY.max_pdf_text_chars:
                        raise ValueError("PDF exceeds the configured extracted-text character limit.")
                except ValueError as error:
                    if required:
                        raise
                    unverified_visual_pages.append(page_number)
                    ocr_warnings.append(f"Page {page_number}: optional OCR supplement unavailable ({error}); native text retained, image content remains unverified.")
                    optional_stopped = True
                    continue
                text_chars += len(ocr_text)
                ocr_pages.append(page_number)
                page_blocks[page_number].append({
                    "id": f"PG{page_number:04d}-OCR0001",
                    "text": " ".join(ocr_text.split()),
                    "location": f"Page {page_number} / local OCR", "style": "",
                    "location_metadata": {"page": page_number, "ocr": True, "engine": "tesseract", "language": POLICY.pdf_ocr_language},
                })
        blocks = [block for page in page_blocks.values() for block in page]
        if not blocks:
            from local_ocr import ocr_diagnostics
            raise ValueError(
                "PDF has no readable text layer (scanned/image-only or blank). "
                + ("Local OCR returned no readable text." if POLICY.pdf_ocr else "OCR is disabled; set WC_PDF_OCR=1. ")
                + str(ocr_diagnostics(POLICY.pdf_ocr_language))
            )
        warnings = ["PDF text is extracted per page/paragraph; reading order, tables and diagrams require original-file verification. OCR is not performed."]
        if POLICY.pdf_ocr:
            warnings = [
                "PDF native text keeps its original page/paragraph anchors. Local Tesseract OCR has separate OCR anchors; mixed pages may contain duplicate text.",
                "OCR can misread text, numbers, layout and tables. All OCR evidence requires verification against the original; no scripts or document actions are executed.",
                f"OCR is required for pages without native text and optional for image/form pages with fewer than {POLICY.pdf_ocr_min_native_chars} native characters. This routing heuristic does not establish visual completeness.",
            ]
        if no_text_pages:
            warnings.append("Pages with no readable text layer (not OCR checked): " + ", ".join(map(str, no_text_pages)))
            if POLICY.pdf_ocr:
                warnings[-1] = "Pages without native text (local OCR attempted): " + ", ".join(map(str, no_text_pages))
        if image_pages and not POLICY.pdf_ocr:
            from local_ocr import ocr_diagnostics
            warnings.append("Pages containing images/forms, including mixed text/image content, were not OCR checked: " + ", ".join(map(str, image_pages)) + ". " + str(ocr_diagnostics(POLICY.pdf_ocr_language)))
        warnings.extend(ocr_warnings)
        if unverified_visual_pages:
            warnings.append(
                "Pages with native text and images/forms not OCR checked: "
                + ", ".join(map(str, sorted(unverified_visual_pages)))
                + ". Native text retained; visual content remains unverified; complete image coverage is not claimed."
            )
        if POLICY.pdf_ocr:
            return blocks, warnings, {
                "pages": pages, "pages_without_text": len(no_text_pages),
                "ocr_pages": len(ocr_pages), "ocr_pixels": rendered_pixels,
                "pages_with_unverified_visuals": len(unverified_visual_pages),
            }
        return blocks, warnings, {"pages": pages, "pages_without_text": len(no_text_pages)}
