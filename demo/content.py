from __future__ import annotations

from pathlib import Path
import hashlib
import struct
from typing import Protocol
from xml.etree import ElementTree as ET
import zipfile

from content_config import POLICY
from documents import EXTRACTORS, detect_format, extract
from llm import ChatError
from storage import DocumentKey, DocumentStore, source_identity


class ContentSource(Protocol):
    document_store: DocumentStore | None

    def download(self, document: dict, directory: Path) -> tuple[str, dict]: ...


def extract_document(
    path: Path, role: str, store: DocumentStore | None = None, provenance: dict | None = None,
) -> dict:
    body = path.read_bytes()
    extension = detect_format(body, path.name)
    identity = source_identity({
        "filename": path.name, "sha256": hashlib.sha256(body).hexdigest(),
        "provenance": provenance or {},
    })
    key = DocumentKey(identity, EXTRACTORS[extension].cache_identity)
    result = store.get_document(key) if store else None
    if result is None:
        result = extract(path, role)
        if provenance:
            result.update(id=identity.number + "_" + identity.version,
                          filename=identity.number + "_" + identity.version + extension)
            for block in result["blocks"]:
                block["location_metadata"].update(document_number=identity.number, version=identity.version)
        if store:
            store.put_document(key, result)
    result["role"] = role
    if provenance:
        result["provenance"] = provenance
    return result


class ContentAcquisition:
    def __init__(self, source: ContentSource):
        self.source = source

    def acquire(self, document: dict, directory: Path, role: str) -> dict:
        name, provenance = self.source.download(document, directory)
        try:
            result = extract_document(directory / name, role, self.source.document_store, provenance)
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
