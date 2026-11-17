from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import struct
import threading
from xml.etree import ElementTree as ET
import zipfile

from content import extract_document
from documents import EXTRACTORS, detect_format
from llm import ChatError
from storage import DocumentStore, SQLiteStore, source_identity
from wrs import MAX_FILE_BYTES, latest_major_versions


FILENAME_PATTERN = (r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}(?:"
                    + "|".join(re.escape(suffix) for suffix in EXTRACTORS) + ")")


class DocumentLibrary:
    """Local immutable file versions shared by all WRS conversations."""

    def __init__(self, directory: Path, origin: str, *, content_store: DocumentStore | None = None):
        directory = directory.resolve()
        self.directory = directory
        self.origin = origin
        self.lock = threading.RLock()
        (directory / "files").mkdir(parents=True, exist_ok=True)
        self.content_store = content_store if content_store is not None else SQLiteStore(directory / "library.sqlite3")
        with self.database() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, origin TEXT NOT NULL, number TEXT NOT NULL,
                    version TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
                    provenance TEXT NOT NULL, document TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS deleted_objects (
                    origin TEXT NOT NULL, object_id TEXT NOT NULL,
                    PRIMARY KEY (origin, object_id)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS retained_documents (
                    id TEXT PRIMARY KEY, origin TEXT NOT NULL, payload TEXT NOT NULL
                )
            """)

    @contextmanager
    def database(self):
        try:
            with self.lock:
                db = sqlite3.connect(self.directory / "library.sqlite3")
                db.row_factory = sqlite3.Row
                try:
                    with db:
                        yield db
                finally:
                    db.close()
        except sqlite3.Error as error:
            raise ChatError("The local document library could not be read or updated. Check disk space and permissions.", 500) from error

    def add(self, path: Path, provenance: dict, document: dict) -> dict:
        body = path.read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        try:
            if detect_format(body, path.name) != path.suffix.lower():
                raise ValueError("Saved filename does not match the actual content format.")
        except ValueError as error:
            raise ChatError(f"Source format validation failed: {error}", 422) from error
        if (
            provenance.get("origin") != self.origin or digest != provenance.get("sha256")
            or len(body) != provenance.get("bytes") or not 0 < len(body) <= MAX_FILE_BYTES
            or document.get("ID") != provenance.get("object_id")
            or document.get("Number") != provenance.get("number")
            or document.get("Version") != provenance.get("version")
            or path.suffix.lower() not in EXTRACTORS
        ):
            raise ChatError("A downloaded source failed document-library identity or checksum validation.", 422)
        if not re.fullmatch(FILENAME_PATTERN, path.name):
            raise ChatError("The downloaded source has an invalid library filename.", 422)
        identity = hashlib.sha256(
            f"{self.origin}\n{document['Number']}\n{document['Version']}\n{digest}".encode(),
        ).hexdigest()
        target = self.directory / "files" / (digest + path.suffix.lower())
        with self.database() as db:
            existing = db.execute(
                "SELECT id FROM documents WHERE origin=? AND number=? AND version=? AND sha256=?",
                (self.origin, document["Number"], document["Version"], digest),
            ).fetchone()
            if existing:
                identity = existing["id"]
            if target.exists():
                if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                    raise ChatError("A saved library file failed checksum validation.", 422)
            else:
                temporary = target.with_suffix(".tmp")
                temporary.write_bytes(body)
                temporary.replace(target)
            db.execute(
                "INSERT OR IGNORE INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (identity, self.origin, document["Number"], document["Version"], path.name,
                 digest, json.dumps(provenance), json.dumps(document)),
            )
        return self.get(identity)

    def reference_document(self, document: dict) -> dict:
        source = source_identity(document)
        ids = [block["id"] for block in document["blocks"]]
        if (
            source.origin != self.origin or source.sha256 != document["provenance"]["sha256"]
            or not ids or len(ids) != len(set(ids))
        ):
            raise ChatError("Historical document evidence failed source identity validation.", 422)
        payload = json.dumps({key: value for key, value in document.items() if key != "role"},
                             ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        identity = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with self.database() as db:
            db.execute("INSERT OR IGNORE INTO retained_documents VALUES (?, ?, ?)",
                       (identity, self.origin, payload))
        return {
            "document_ref": identity, "number": source.number, "version": source.version,
            "sha256": source.sha256, "block_ids": ids, "role": document["role"],
        }

    def restore_document(self, reference: dict) -> dict:
        try:
            identity = reference["document_ref"]
            if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity):
                raise ValueError("Invalid document reference")
            with self.database() as db:
                row = db.execute("SELECT payload FROM retained_documents WHERE id=? AND origin=?",
                                 (identity, self.origin)).fetchone()
            if row is None or hashlib.sha256(row["payload"].encode("utf-8")).hexdigest() != identity:
                raise ValueError("Missing or corrupt retained document")
            document = json.loads(row["payload"])
            source = source_identity(document)
            if (
                (source.number, source.version, source.sha256) !=
                (reference["number"], reference["version"], reference["sha256"])
                or reference["block_ids"] != [block["id"] for block in document["blocks"]]
            ):
                raise ValueError("Invalid source/block identity")
            document["role"] = reference["role"]
            return document
        except (KeyError, ValueError, TypeError) as error:
            raise ChatError("The retained document reference failed integrity validation. No source was substituted.", 500) from error

    def reference_case(self, data: dict) -> dict:
        result = deepcopy(data)
        result["parents"] = {key: self.reference_document(doc) for key, doc in data["parents"].items()}
        result["children"] = [self.reference_document(doc) for doc in data["children"]]
        return result

    def restore_case(self, data: dict) -> dict:
        result = deepcopy(data)
        result["parents"] = {
            key: self.restore_document(doc) if "document_ref" in doc else doc
            for key, doc in data["parents"].items()
        }
        result["children"] = [self.restore_document(doc) if "document_ref" in doc else doc for doc in data["children"]]
        return result

    def cache_invalidated(self, object_id: str) -> bool:
        with self.database() as db:
            return db.execute(
                "SELECT 1 FROM deleted_objects WHERE origin = ? AND object_id = ?",
                (self.origin, object_id),
            ).fetchone() is not None

    def is_deleted(self, object_id: str) -> bool:
        return self.cache_invalidated(object_id) and not any(
            record["document"]["ID"] == object_id for record in self.list()
        )

    def delete(self, identity: str) -> None:
        with self.database() as db:
            record = self.get(identity)
            source = record["provenance"]
            self.content_store.invalidate(self.origin, source["number"], source["version"])
            db.execute("INSERT OR IGNORE INTO deleted_objects VALUES (?, ?)",
                       (self.origin, record["document"]["ID"]))
            db.execute("DELETE FROM documents WHERE id = ? AND origin = ?", (identity, self.origin))
            if db.execute("SELECT 1 FROM documents WHERE sha256 = ?", (source["sha256"],)).fetchone() is None:
                path = self.directory / "files" / (source["sha256"] + Path(record["filename"]).suffix)
                path.unlink(missing_ok=True)

    def list(self) -> list[dict]:
        with self.database() as db:
            rows = db.execute(
                "SELECT * FROM documents WHERE origin = ? ORDER BY number, version", (self.origin,),
            ).fetchall()
        return [self.record(row) for row in rows]

    @staticmethod
    def record(row) -> dict:
        try:
            provenance = json.loads(row["provenance"])
            document = json.loads(row["document"])
            if (
                not isinstance(provenance, dict) or not isinstance(document, dict)
                or not re.fullmatch(r"[a-f0-9]{64}", provenance.get("sha256", ""))
                or not re.fullmatch(FILENAME_PATTERN, row["filename"])
            ):
                raise ValueError("Invalid library record")
        except (ValueError, TypeError) as error:
            raise ChatError("A document-library record is invalid. No source was substituted.", 500) from error
        return {
            "id": row["id"], "filename": row["filename"],
            "provenance": provenance, "document": document,
        }

    def get(self, identity: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{64}", identity):
            raise ChatError("Invalid library file ID.", 400)
        with self.database() as db:
            row = db.execute("SELECT * FROM documents WHERE id = ? AND origin = ?", (identity, self.origin)).fetchone()
        if row is None:
            raise ChatError("Library file not found.", 404)
        return self.record(row)

    def file(self, identity: str) -> tuple[dict, Path]:
        record = self.get(identity)
        source = record["provenance"]
        path = self.directory / "files" / (source["sha256"] + Path(record["filename"]).suffix)
        try:
            body = path.read_bytes()
        except OSError as error:
            raise ChatError("The saved library file is unavailable. Reacquire this exact version from Windchill.", 500) from error
        if hashlib.sha256(body).hexdigest() != source["sha256"] or len(body) != source["bytes"]:
            raise ChatError("The saved library file failed checksum validation. No substitute file was returned.", 422)
        return record, path

    def preview(self, identity: str) -> dict:
        record, path = self.file(identity)
        try:
            doc = extract_document(path, "library", self.content_store, record["provenance"])
        except (ValueError, ET.ParseError, struct.error, zipfile.BadZipFile) as error:
            raise ChatError(f"The saved content could not be previewed: {error}", 422) from error
        doc.update(id=identity, filename=record["filename"], provenance=record["provenance"])
        for block in doc["blocks"]:
            block["location_metadata"].update(
                document_number=record["provenance"]["number"], version=record["provenance"]["version"],
            )
        return doc

    def select(self, number: str, version: str = "") -> dict | None:
        records = [row for row in self.list() if row["document"]["Number"].upper() == number.upper()]
        if version:
            records = [row for row in records if (
                row["document"]["Version"] == version if "." in version
                else row["document"].get("Revision") == version
            )]
        if not records:
            return None
        latest = latest_major_versions([row["document"] for row in records], records[0]["document"]["Number"])[-1]
        matches = [row for row in records if row["document"]["ID"] == latest["ID"]]
        if len(matches) != 1:
            raise ChatError("Multiple saved contents exist for this document version. Specify and verify the source before analysis.", 409)
        return matches[0]

    def import_cache(self, directory: Path) -> None:
        for manifest in sorted(directory.glob("*/*/source.json")):
            try:
                cached = json.loads(manifest.read_text(encoding="utf-8"))
                source = cached["provenance"]
                name = cached["filename"]
                if not isinstance(name, str) or Path(name).name != name:
                    raise ValueError("Invalid retained filename")
                if source["origin"] != self.origin:
                    continue
                if self.cache_invalidated(source["object_id"]):
                    continue
                if cached.get("library_id"):
                    record, _ = self.file(cached["library_id"])
                    if (
                        record["provenance"]["sha256"] != source["sha256"]
                        or record["document"]["ID"] != source["object_id"]
                        or record["provenance"]["version"] != source["version"]
                    ):
                        raise ValueError("Invalid shared-library cache reference")
                    continue
                document = {
                    "ID": source["object_id"], "Number": source["number"],
                    "Version": source["version"], "Revision": source["revision"],
                    "MasterID": source.get("master_id", ""), "Name": source.get("name", ""),
                    "State": source.get("state", {}),
                }
                self.add(manifest.parent / name, source, document)
            except (KeyError, ValueError, TypeError) as error:
                raise ChatError("An existing downloaded-file cache could not be imported into the library.", 422) from error
