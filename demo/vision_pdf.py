from __future__ import annotations

import base64
from collections.abc import Callable
import io
import logging
import math
from pathlib import Path
import re
from typing import Any

logging.getLogger("pypdf").setLevel(logging.ERROR)


_PRINTED_ON_RE = re.compile(
    r"Printed on:\s*\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}\s+at\s+\d{1,2}:\d{2}\s+GMT[^\n]*",
    re.I,
)
_UNCONTROLLED_RE = re.compile(
    r"All printed copies are UNCONTROLLED(?:\s*#?\s*Seagate\s+(?:Internal|General Information)(?:\s*\([^)\n]*\))?)?",
    re.I,
)
_NO_DESCRIBING_RE = re.compile(r"\bNo Describing Parts\b", re.I)
_RUNNING_MPI_HEADER_RE = re.compile(
    r"Page\s+\d+\s+of\s+\d+\s+Process Number:\s*\S+\s+MANUFACTURING PROCESS\s+"
    r"Process Title:[^\n]+?Revision:\s*[A-Z0-9.]+",
    re.I | re.S,
)


def strip_windchill_furniture(text: str, *, page_number: int | None = None) -> str:
    """Strip Windchill controlled print stamps, watermarks, and repeated running headers."""
    if not text:
        return ""
    cleaned = _PRINTED_ON_RE.sub("", text)
    cleaned = _UNCONTROLLED_RE.sub("", cleaned)
    cleaned = _NO_DESCRIBING_RE.sub("", cleaned)
    if page_number is None or page_number > 1:
        cleaned = _RUNNING_MPI_HEADER_RE.sub("", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _doc_label(document: dict) -> str:
    prov = document.get("provenance") or {}
    if prov.get("number") and prov.get("version"):
        return f"{prov['number']} {prov['version']}"
    return document.get("filename") or document.get("id", "Document")


def _page_has_diagram_image(page: Any, net_text_chars: int) -> bool:
    """Distinguish real embedded diagrams/flowcharts from small header logos."""
    resources = page.get("/Resources") or {}
    if hasattr(resources, "get_object"):
        resources = resources.get_object()
    objects = resources.get("/XObject") or {}
    if hasattr(objects, "get_object"):
        objects = objects.get_object()

    has_any_visual = False
    for raw_obj in objects.values():
        try:
            obj = raw_obj.get_object() if hasattr(raw_obj, "get_object") else raw_obj
            subtype = obj.get("/Subtype")
        except Exception:
            continue
        if subtype == "/Image":
            has_any_visual = True
            width = int(obj.get("/Width") or 0)
            height = int(obj.get("/Height") or 0)
            # Seagate header logos are typically ~362x120 or ~706x241 (height < 260).
            # Embedded flowcharts, tables, and visual-aid diagrams exceed 260px height and 90k pixels.
            if height >= 260 and width >= 300 and (width * height) >= 90_000:
                return True
        elif subtype == "/Form":
            has_any_visual = True

    if not has_any_visual and page.get_contents() is not None:
        try:
            if any(op == b"INLINE IMAGE" for _, op in page.get_contents().operations):
                return True
        except Exception:
            pass

    return has_any_visual and net_text_chars < 80


def render_pdf_page_png_data_url(pdf_path: Path, page_number: int, *, max_dim: int = 1600) -> str | None:
    """Render a 1-based PDF page to an optimized PNG data URL using pypdfium2 and Pillow."""
    try:
        import pypdfium2 as pdfium
        from PIL import Image
    except ImportError:
        return None

    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            if not 1 <= page_number <= len(doc):
                return None
            page = doc[page_number - 1]
            try:
                width, height = page.get_size()
                if width <= 0 or height <= 0:
                    return None
                scale = min(2.2, max_dim / max(width, height))
                scale = max(1.2, scale)
                if math.ceil(width * scale) * math.ceil(height * scale) > 12_000_000:
                    scale = math.sqrt(12_000_000 / (width * height))
                bitmap = page.render(scale=scale)
                try:
                    pil_img = bitmap.to_pil()
                    try:
                        if max(pil_img.size) > max_dim:
                            pil_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        pil_img.save(buf, format="PNG", optimize=True)
                        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
                        return f"data:image/png;base64,{encoded}"
                    finally:
                        pil_img.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            doc.close()
    except Exception:
        return None


def detect_visual_pdf_pages(
    document: dict,
    pdf_path: Path,
    *,
    max_pages_per_doc: int = 4,
    max_net_chars_for_diagram_page: int = 320,
) -> list[int]:
    """Identify PDF pages whose primary engineering content is an embedded diagram/flowchart image."""
    if document.get("format", Path(document.get("filename", "")).suffix.lower()) != ".pdf":
        return []
    if not pdf_path.is_file():
        return []
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(pdf_path))
    except Exception:
        return []

    chars_by_page: dict[int, int] = {}
    ocr_pages: set[int] = set()
    for block in document.get("blocks") or []:
        meta = block.get("location_metadata") or {}
        pno = meta.get("page")
        if not isinstance(pno, int):
            continue
        if meta.get("ocr"):
            ocr_pages.add(pno)
        cleaned = strip_windchill_furniture(block.get("text", ""), page_number=pno)
        chars_by_page[pno] = chars_by_page.get(pno, 0) + len(cleaned)

    selected: list[int] = []
    for pno, page in enumerate(reader.pages, 1):
        if pno in ocr_pages and chars_by_page.get(pno, 0) >= 200:
            continue
        net_chars = chars_by_page.get(pno)
        if net_chars is None:
            raw_txt = page.extract_text() or ""
            net_chars = len(strip_windchill_furniture(raw_txt, page_number=pno))
        if net_chars < max_net_chars_for_diagram_page and _page_has_diagram_image(page, net_chars):
            selected.append(pno)
            if len(selected) >= max_pages_per_doc:
                break
    return selected


def collect_visual_page_images(
    documents: list[dict],
    file_resolver: Callable[[dict], Path | None] | None,
    *,
    max_pages_per_doc: int = 3,
    max_total_images: int = 8,
) -> list[dict]:
    """Render visual/flowchart PDF pages across target documents for multimodal LLM inspection."""
    if file_resolver is None:
        return []
    attachments: list[dict] = []
    for doc in documents:
        if len(attachments) >= max_total_images:
            break
        ext = doc.get("format") or Path(doc.get("filename", "")).suffix.lower()
        if ext != ".pdf":
            continue
        try:
            pdf_path = file_resolver(doc)
        except Exception:
            pdf_path = None
        if pdf_path is None or not pdf_path.is_file():
            continue
        pages = detect_visual_pdf_pages(
            doc,
            pdf_path,
            max_pages_per_doc=min(max_pages_per_doc, max_total_images - len(attachments)),
        )
        label = _doc_label(doc)
        for pno in pages:
            data_url = render_pdf_page_png_data_url(pdf_path, pno)
            if data_url:
                attachments.append({
                    "document_id": doc["id"],
                    "document": label,
                    "page": pno,
                    "data_url": data_url,
                })
                if len(attachments) >= max_total_images:
                    break
    return attachments
