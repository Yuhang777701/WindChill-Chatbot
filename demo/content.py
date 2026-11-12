from __future__ import annotations

from pathlib import Path
import struct
from typing import Protocol
from xml.etree import ElementTree as ET
import zipfile

from content_config import POLICY
from documents import extract
from llm import ChatError


class ContentSource(Protocol):
    def download(self, document: dict, directory: Path) -> tuple[str, dict]: ...


class ContentAcquisition:
    def __init__(self, source: ContentSource):
        self.source = source

    def acquire(self, document: dict, directory: Path, role: str) -> dict:
        name, provenance = self.source.download(document, directory)
        try:
            result = extract(directory / name, role)
        except (ValueError, KeyError, ET.ParseError, struct.error, zipfile.BadZipFile) as error:
            raise ChatError(
                f"{document['Number']} {document['Version']}: content extraction failed: {error}", 422,
            ) from error
        result["provenance"] = provenance
        return result

    @staticmethod
    def check_count(count: int) -> None:
        if not 1 <= count <= POLICY.max_documents:
            raise ChatError(f"Select between one and {POLICY.max_documents} exact document versions.", 422)
