"""Optional, local-only PDF OCR. No network calls, shell commands or persistent files."""

from __future__ import annotations

import importlib.util
import io
import math
import os
from pathlib import Path
import shutil
import subprocess

from content_config import ContentPolicy


def _executable() -> str | None:
    configured = os.environ.get("WC_TESSERACT_CMD", "").strip()
    if configured:
        return shutil.which(configured)
    found = shutil.which("tesseract")
    if found:
        return found
    for folder in ("ProgramFiles", "ProgramFiles(x86)"):
        root = os.environ.get(folder)
        if root:
            candidate = Path(root) / "Tesseract-OCR" / "tesseract.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def ocr_diagnostics(language: str = "eng") -> dict[str, str | bool]:
    missing = [module for module in ("pypdfium2", "PIL") if importlib.util.find_spec(module) is None]
    command = _executable()
    if command is None:
        missing.append("Tesseract executable (install locally or set WC_TESSERACT_CMD)")
    if missing:
        return {"available": False, "detail": "Local OCR missing: " + ", ".join(missing)}
    try:
        version = subprocess.run([command, "--version"], capture_output=True, timeout=5, check=True).stdout.decode(errors="replace").splitlines()[0]
        result = subprocess.run([command, "--list-langs"], capture_output=True, timeout=5, check=True)
        installed = set(result.stdout.decode(errors="replace").splitlines()[1:])
        absent = set(language.split("+")) - installed
        if absent:
            return {"available": False, "detail": "Local OCR missing language data: " + ", ".join(sorted(absent))}
        return {"available": True, "detail": version, "executable": str(command), "language": language}
    except (OSError, subprocess.SubprocessError, IndexError) as error:
        return {"available": False, "detail": f"Local OCR engine check failed: {error}"}


def recognize_page(path: Path, page_number: int, policy: ContentPolicy, remaining_pixels: int) -> tuple[str, int]:
    diagnostics = ocr_diagnostics(policy.pdf_ocr_language)
    if not diagnostics["available"]:
        raise ValueError(str(diagnostics["detail"]) + "; no OCR success or complete image coverage is claimed.")
    import pypdfium2 as pdfium

    try:
        document = pdfium.PdfDocument(str(path))
        try:
            page = document[page_number - 1]
            try:
                scale = min(policy.pdf_ocr_dpi, 300) / 72
                width, height = page.get_size()
                pixels = math.ceil(width * scale) * math.ceil(height * scale)
                if pixels > policy.max_ocr_page_pixels or pixels > remaining_pixels:
                    raise ValueError(f"Page {page_number}: configured OCR pixel limit exceeded before rendering.")
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    try:
                        buffer = io.BytesIO()
                        image.save(buffer, format="PNG")
                        png = buffer.getvalue()
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            document.close()
        command = str(diagnostics["executable"])
        result = subprocess.run(
            [command, "stdin", "stdout", "-l", policy.pdf_ocr_language, "--dpi", str(min(policy.pdf_ocr_dpi, 300))],
            input=png, capture_output=True, timeout=policy.ocr_timeout_seconds, check=False,
        )
        if result.returncode:
            raise ValueError(f"Page {page_number}: local OCR failed (exit {result.returncode}); no complete image coverage is claimed.")
        if len(result.stdout) > policy.max_pdf_text_chars * 4:
            raise ValueError("Local OCR output exceeds the configured character limit.")
        return result.stdout.decode("utf-8", errors="replace"), pixels
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"Page {page_number}: local OCR exceeded its configured timeout.") from error
    except OSError as error:
        raise ValueError(f"Page {page_number}: local OCR could not run: {error}") from error
