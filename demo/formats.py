from __future__ import annotations

from datetime import date, datetime
import io
from pathlib import Path
import re

from content_config import POLICY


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
    version = "pdf-1"
    signature = b"%PDF-"
    package_member = ""
    media_type = "application/pdf"

    @property
    def cache_identity(self) -> str:
        return f"{self.version}:{POLICY.max_pdf_pages}"

    def extract(self, path: Path) -> tuple[list[dict], list[str], dict[str, int]]:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        blocks = []
        no_text_pages = []
        try:
            reader = PdfReader(path)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDF content is not supported; obtain an authorized unencrypted copy.")
            if len(reader.pages) > POLICY.max_pdf_pages:
                raise ValueError("PDF exceeds the configured page limit.")
            for page_number, page in enumerate(reader.pages, 1):
                text = page.extract_text() or ""
                paragraphs = [re.sub(r"\s+", " ", part).strip() for part in re.split(r"\n\s*\n", text)]
                paragraphs = [part for part in paragraphs if part]
                if not paragraphs:
                    no_text_pages.append(page_number)
                for paragraph, text in enumerate(paragraphs, 1):
                    blocks.append({
                        "id": f"PG{page_number:04d}-P{paragraph:04d}", "text": text,
                        "location": f"Page {page_number} / paragraph {paragraph}", "style": "",
                        "location_metadata": {"page": page_number, "paragraph": paragraph},
                    })
            pages = len(reader.pages)
        except PdfReadError as error:
            raise ValueError(f"PDF text could not be read: {error}") from error
        if not blocks:
            raise ValueError("PDF has no readable text layer (scanned/image-only or blank); OCR is out of scope.")
        warnings = ["PDF text is extracted per page/paragraph; reading order, tables and diagrams require original-file verification. OCR is not performed."]
        if no_text_pages:
            warnings.append("Pages with no readable text layer (not OCR checked): " + ", ".join(map(str, no_text_pages)))
        return blocks, warnings, {"pages": pages, "pages_without_text": len(no_text_pages)}
