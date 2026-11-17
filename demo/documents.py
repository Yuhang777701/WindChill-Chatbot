"""Local, text-only extraction. No macros, external links or network requests."""

from __future__ import annotations

import hashlib
import io
import re
import struct
import zipfile
from pathlib import Path
from typing import Protocol
from xml.etree import ElementTree as ET

from content_config import POLICY
from formats import PdfExtractor, XlsExtractor, XlsxExtractor

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def paragraph_text(element: ET.Element) -> str:
    parts: list[str] = []

    def collect(node: ET.Element) -> None:
        if node is not element and node.tag in {W + "p", W + "del", W + "moveFrom"}:
            return
        if node.tag == W + "t":
            parts.append(node.text or "")
        elif node.tag in {W + "tab", W + "br", W + "cr"}:
            parts.append(" ")
        else:
            for child in node:
                collect(child)

    collect(element)
    return normalize("".join(parts))


def extract_docx(path: Path) -> tuple[list[dict[str, str]], list[str], dict[str, int]]:
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        media_count = sum(name.startswith("word/media/") for name in archive.namelist())
        auxiliary = [
            name for name in archive.namelist()
            if re.fullmatch(r"word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml", name)
        ]
    body = root.find(W + "body")
    if body is None:
        raise ValueError(f"{path.name}: document body is missing")
    blocks: list[dict[str, str]] = []
    table_number = 0

    def walk(node: ET.Element, context: str = "Body") -> None:
        nonlocal table_number
        if node.tag in {W + "del", W + "moveFrom"}:
            return
        if node.tag == W + "tbl":
            table_number += 1
            number = table_number
            for row_number, row in enumerate(node.findall(W + "tr"), 1):
                for cell_number, cell in enumerate(row.findall(W + "tc"), 1):
                    walk(cell, f"Table {number} / row {row_number} / cell {cell_number}")
            return
        if node.tag == W + "txbxContent":
            context += " / text box"
        if node.tag == W + "p":
            text = paragraph_text(node)
            if text:
                style = node.find(f"{W}pPr/{W}pStyle")
                blocks.append({
                    "id": f"P{len(blocks) + 1:04d}",
                    "text": text,
                    "location": context,
                    "style": "" if style is None else style.get(W + "val", ""),
                })
        for child in node:
            walk(child, context)

    walk(body)
    warnings = [
        "Anchors identify extracted paragraphs, not Word page numbers. Automatic numbering, layout and images are not compared.",
        "Only extracted text is checked. A retrieval miss does not establish that there is no impact.",
    ]
    if media_count:
        warnings.append(f"The package contains {media_count} media files. OCR and visual comparison have not been performed.")
    if auxiliary:
        warnings.append("Headers, footers, footnotes and endnotes are excluded from the body comparison.")
    tracked = len(root.findall(".//" + W + "ins")) + len(root.findall(".//" + W + "del"))
    if tracked:
        warnings.append("Tracked changes exist. Inserted text is included and deleted text excluded; verify this view in Word.")
    return blocks, warnings, {"media": media_count, "tables": table_number}


def display_fields(text: str) -> str:
    output: list[str] = []
    fields: list[bool] = []
    for char in text:
        if char == "\x13":
            fields.append(False)
        elif char == "\x14" and fields:
            fields[-1] = True
        elif char == "\x15" and fields:
            fields.pop()
        elif all(fields):
            output.append(char)
    return "".join(output)


def extract_doc(path: Path) -> tuple[list[dict[str, str]], list[str], dict[str, int]]:
    import olefile

    with olefile.OleFileIO(str(path)) as archive:
        word = archive.openstream("WordDocument").read()
        if len(word) < 34 or struct.unpack_from("<H", word)[0] != 0xA5EC:
            raise ValueError(f"{path.name}: unsupported Word binary header")
        flags = struct.unpack_from("<H", word, 10)[0]
        if flags & 0x0100:
            raise ValueError(f"{path.name}: encrypted DOC is not supported")
        table_name = "1Table" if flags & 0x0200 else "0Table"
        table = archive.openstream(table_name).read()
        csw = struct.unpack_from("<H", word, 32)[0]
        cslw_offset = 34 + csw * 2
        cslw = struct.unpack_from("<H", word, cslw_offset)[0]
        lw_start = cslw_offset + 2
        main_length = struct.unpack_from("<I", word, lw_start + 12)[0]
        pair_count_offset = lw_start + cslw * 4
        pair_count = struct.unpack_from("<H", word, pair_count_offset)[0]
        if pair_count <= 33:
            raise ValueError(f"{path.name}: unsupported DOC piece-table format")
        clx_offset, clx_size = struct.unpack_from(
            "<II", word, pair_count_offset + 2 + 33 * 8
        )
        clx = table[clx_offset:clx_offset + clx_size]
        position = 0
        while position < len(clx) and clx[position] == 1:
            position += 3 + struct.unpack_from("<H", clx, position + 1)[0]
        if position >= len(clx) or clx[position] != 2:
            raise ValueError(f"{path.name}: DOC text piece table was not found")
        size = struct.unpack_from("<I", clx, position + 1)[0]
        piece_table = clx[position + 5:position + 5 + size]
        if len(piece_table) != size or size < 4 or (size - 4) % 12:
            raise ValueError(f"{path.name}: invalid DOC text piece table")
        count = (size - 4) // 12
        boundaries = struct.unpack_from(f"<{count + 1}I", piece_table)
        pieces: list[str] = []
        for index in range(count):
            start, end = boundaries[index:index + 2]
            if end < start:
                raise ValueError(f"{path.name}: unordered DOC text boundaries")
            length = min(end, main_length) - start
            if length <= 0:
                continue
            encoded_offset = struct.unpack_from(
                "<I", piece_table, (count + 1) * 4 + index * 8 + 2
            )[0]
            compressed = bool(encoded_offset & 0x40000000)
            offset = encoded_offset & 0x3FFFFFFF
            if compressed:
                offset //= 2
            byte_count = length if compressed else length * 2
            raw = word[offset:offset + byte_count]
            if len(raw) != byte_count:
                raise ValueError(f"{path.name}: truncated DOC text piece")
            pieces.append(raw.decode("cp1252" if compressed else "utf-16-le", errors="strict"))
    text = display_fields("".join(pieces))
    blocks = []
    for line in re.split(r"[\r\n\x07\x0b\x0c]+", text):
        clean = normalize(re.sub(r"[\x00-\x08\x0e-\x1f]", "", line))
        if clean:
            blocks.append({
                "id": f"P{len(blocks) + 1:04d}", "text": clean,
                "location": "DOC main text stream (table structure and automatic numbering not preserved)", "style": "",
            })
    warnings = [
        "Legacy DOC extracted from the Word binary main text stream; macros and external links are never executed.",
        "Headers, footers, images and separate text boxes are not read. Table structure, automatic numbering and formatting are not preserved; manual verification is required.",
        "Anchors are not Word page numbers. A retrieval miss does not establish that there is no impact.",
    ]
    return blocks, warnings, {"media": -1, "tables": -1}


class Extractor(Protocol):
    version: str
    signature: bytes
    package_member: str
    media_type: str
    @property
    def cache_identity(self) -> str: ...

    def extract(self, path: Path) -> tuple[list[dict], list[str], dict[str, int]]: ...


class DocxExtractor:
    version = "docx-1"
    cache_identity = version
    signature = b"PK"
    package_member = "word/document.xml"
    media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    def extract(self, path: Path) -> tuple[list[dict], list[str], dict[str, int]]:
        return extract_docx(path)


class DocExtractor:
    version = "doc-1"
    cache_identity = version
    signature = bytes.fromhex("d0cf11e0a1b11ae1")
    package_member = ""
    media_type = "application/msword"

    def extract(self, path: Path) -> tuple[list[dict], list[str], dict[str, int]]:
        return extract_doc(path)


EXTRACTORS: dict[str, Extractor] = {
    ".docx": DocxExtractor(), ".doc": DocExtractor(), ".xlsx": XlsxExtractor(),
    ".xls": XlsExtractor(), ".pdf": PdfExtractor(),
}


def detect_format(source: bytes, filename: str, *, strict_package: bool = False) -> str:
    names: set[str] = set()
    if source.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(source)) as archive:
                entries = archive.infolist()
                if len(entries) > POLICY.max_package_entries or sum(item.file_size for item in entries) > POLICY.max_unpacked_bytes:
                    raise ValueError("Unpacked document exceeds configured package limits.")
                if any(item.flag_bits & 1 for item in entries):
                    raise ValueError("Encrypted document packages are not supported.")
                names = set(archive.namelist())
                if strict_package and ("[Content_Types].xml" not in names or archive.testzip()):
                    raise ValueError("The package is not valid DOCX/XLSX content.")
        except (zipfile.BadZipFile, NotImplementedError) as error:
            raise ValueError("The document package is invalid or uses unsupported compression.") from error
    ole_extension = ""
    if source.startswith(DocExtractor.signature):
        import olefile

        try:
            archive = olefile.OleFileIO(io.BytesIO(source))
        except (OSError, ValueError, struct.error) as error:
            # Acquisition historically accepts signature-only DOC; extraction
            # still validates the container and Word streams before reading text.
            if strict_package and Path(filename).suffix.lower() == ".doc":
                ole_extension = ".doc"
            else:
                raise ValueError("Invalid OLE document container.") from error
        else:
            with archive:
                is_doc = archive.exists("WordDocument")
                is_xls = archive.exists("Workbook") or archive.exists("Book")
                if is_doc == is_xls:
                    raise ValueError("OLE content is neither an unambiguous DOC nor XLS document.")
                ole_extension = ".doc" if is_doc else ".xls"
    matches = [
        extension for extension, extractor in EXTRACTORS.items()
        if source.startswith(extractor.signature)
        and (not extractor.package_member or extractor.package_member in names)
        and (not ole_extension or extension == ole_extension)
    ]
    if len(matches) != 1:
        raise ValueError(f"Unsupported or invalid document format: {filename}")
    extension = matches[0]
    limit = POLICY.format_bytes[extension]
    if len(source) > limit:
        raise ValueError(f"{extension} content exceeds the configured {limit}-byte limit.")
    return extension


def extract(path: Path, role: str) -> dict:
    source = path.read_bytes()
    extension = detect_format(source, path.name)
    extractor = EXTRACTORS.get(extension)
    if extractor is None:
        raise ValueError(f"Unsupported document format {extension or '(none)'}: {path.name}")
    blocks, warnings, stats = extractor.extract(path)
    if not blocks:
        raise ValueError(f"No text extracted from {path.name}")
    number, _, version = path.stem.rpartition("_")
    for block in blocks:
        block["location_metadata"] = {
            **block.get("location_metadata", {}), "document_number": number or path.stem,
            "version": version, "block_id": block["id"], "location": block["location"],
        }
    return {
        "id": path.stem, "filename": path.name, "role": role,
        "sha256": hashlib.sha256(source).hexdigest(),
        "bytes": len(source), "blocks": blocks, "warnings": warnings,
        "stats": stats, "text_length": sum(len(block["text"]) for block in blocks),
        "format": extension, "extractor_version": extractor.version,
    }
