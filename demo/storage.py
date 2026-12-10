from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import struct
import threading
from typing import Protocol

from llm import ChatError


@dataclass(frozen=True)
class SourceIdentity:
    origin: str
    number: str
    version: str
    sha256: str

    def values(self) -> tuple[str, str, str, str]:
        return self.origin, self.number, self.version, self.sha256


def source_identity(document: dict) -> SourceIdentity:
    source = document.get("provenance", {})
    number, _, version = Path(document["filename"]).stem.rpartition("_")
    return SourceIdentity(
        source.get("origin", "local"), source.get("number", number or Path(document["filename"]).stem),
        source.get("version", version), document["sha256"],
    )


@dataclass(frozen=True)
class DocumentKey:
    source: SourceIdentity
    extractor: str


@dataclass(frozen=True)
class VectorKey:
    source: SourceIdentity
    model: str
    dimensions: int
    block_id: str
    text_sha256: str

    def values(self) -> tuple:
        return (*self.source.values(), self.model, self.dimensions, self.block_id, self.text_sha256)


class DocumentStore(Protocol):
    def get_document(self, key: DocumentKey) -> dict | None: ...
    def put_document(self, key: DocumentKey, document: dict) -> None: ...
    def invalidate(self, origin: str, number: str, version: str) -> None: ...


class VectorStore(Protocol):
    def get_vectors(self, keys: list[VectorKey]) -> dict[VectorKey, list[float]]: ...
    def put_vectors(self, values: dict[VectorKey, list[float]]) -> None: ...


_PATH_LOCKS: dict[Path, threading.RLock] = {}
_PATH_LOCKS_GUARD = threading.Lock()
_SQLITE_IN_CHUNK = 400


def _lock_for_path(path: Path) -> threading.RLock:
    resolved = path.resolve()
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(resolved)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[resolved] = lock
        return lock


class SQLiteStore:
    """Local implementation of both contracts; callers contain no storage SQL."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = _lock_for_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.database() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS extracted_documents (
                    origin TEXT, number TEXT, version TEXT, sha256 TEXT, extractor TEXT,
                    payload TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
                    PRIMARY KEY (origin, number, version, sha256, extractor)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS block_vectors (
                    origin TEXT, number TEXT, version TEXT, sha256 TEXT,
                    model TEXT, dimensions INTEGER, block_id TEXT, text_sha256 TEXT,
                    vector BLOB NOT NULL, vector_sha256 TEXT NOT NULL,
                    PRIMARY KEY (origin, number, version, sha256, model, dimensions, block_id, text_sha256)
                )
            """)

    @contextmanager
    def database(self):
        try:
            with self.lock:
                db = sqlite3.connect(self.path, timeout=30.0)
                try:
                    db.execute("PRAGMA busy_timeout=30000")
                    with db:
                        yield db
                finally:
                    db.close()
        except sqlite3.Error as error:
            raise ChatError("Persistent document/vector storage failed. Check disk space and permissions.", 500) from error

    def get_document(self, key: DocumentKey) -> dict | None:
        with self.database() as db:
            row = db.execute(
                "SELECT payload, payload_sha256 FROM extracted_documents "
                "WHERE origin=? AND number=? AND version=? AND sha256=? AND extractor=?",
                (*key.source.values(), key.extractor),
            ).fetchone()
        if row is None:
            return None
        payload, digest = row
        try:
            if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
                raise ValueError("Invalid extracted-document checksum")
            document = json.loads(payload)
            if document["sha256"] != key.source.sha256 or not isinstance(document["blocks"], list) or not document["blocks"]:
                raise ValueError("Invalid extracted-document identity")
        except (ValueError, KeyError, TypeError) as error:
            raise ChatError("Stored extracted evidence failed integrity validation; no substitute was used.", 500) from error
        return document

    def put_document(self, key: DocumentKey, document: dict) -> None:
        if document["sha256"] != key.source.sha256:
            raise ChatError("Extracted evidence does not match the stored source identity.", 422)
        payload = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
        with self.database() as db:
            db.execute(
                "INSERT OR REPLACE INTO extracted_documents VALUES (?, ?, ?, ?, ?, ?, ?)",
                (*key.source.values(), key.extractor, payload, hashlib.sha256(payload.encode("utf-8")).hexdigest()),
            )

    def get_vectors(self, keys: list[VectorKey]) -> dict[VectorKey, list[float]]:
        if not keys:
            return {}
        grouped: dict[tuple, dict[tuple[str, str], list[VectorKey]]] = {}
        for key in keys:
            prefix = (*key.source.values(), key.model, key.dimensions)
            bucket = grouped.setdefault(prefix, {})
            bucket.setdefault((key.block_id, key.text_sha256), []).append(key)

        result: dict[VectorKey, list[float]] = {}
        with self.database() as db:
            for prefix, wanted_by_pair in grouped.items():
                dimensions = prefix[5]
                unpack_fmt = f"<{dimensions}f"
                expected_bytes = dimensions * 4
                unique_block_ids = list(dict.fromkeys(block_id for block_id, _ in wanted_by_pair))
                for offset in range(0, len(unique_block_ids), _SQLITE_IN_CHUNK):
                    chunk = unique_block_ids[offset:offset + _SQLITE_IN_CHUNK]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = db.execute(
                        "SELECT block_id, text_sha256, vector, vector_sha256 FROM block_vectors "
                        "WHERE origin=? AND number=? AND version=? AND sha256=? AND model=? AND dimensions=? "
                        f"AND block_id IN ({placeholders})",
                        (*prefix, *chunk),
                    ).fetchall()
                    for block_id, text_sha256, raw, digest in rows:
                        matched_keys = wanted_by_pair.get((block_id, text_sha256))
                        if not matched_keys:
                            continue
                        if len(raw) != expected_bytes or hashlib.sha256(raw).hexdigest() != digest:
                            raise ChatError("Stored embedding checksum or dimensions failed validation.", 500)
                        vector = list(struct.unpack(unpack_fmt, raw))
                        if not all(math.isfinite(value) for value in vector) or not any(vector):
                            raise ChatError("Stored embedding contains invalid values.", 500)
                        for matched_key in matched_keys:
                            result[matched_key] = vector
        return result

    def put_vectors(self, values: dict[VectorKey, list[float]]) -> None:
        rows = []
        for key, vector in values.items():
            if len(vector) != key.dimensions or not all(math.isfinite(v) for v in vector) or not any(vector):
                raise ChatError("Cannot persist an invalid embedding vector.", 422)
            raw = struct.pack(f"<{key.dimensions}f", *vector)
            rows.append((*key.values(), raw, hashlib.sha256(raw).hexdigest()))
        with self.database() as db:
            db.executemany("INSERT OR IGNORE INTO block_vectors VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

    def invalidate(self, origin: str, number: str, version: str) -> None:
        with self.database() as db:
            for table in ("extracted_documents", "block_vectors"):
                db.execute(f"DELETE FROM {table} WHERE origin=? AND number=? AND version=?", (origin, number, version))
