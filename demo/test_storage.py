from __future__ import annotations

from copy import deepcopy
from contextlib import closing
from dataclasses import replace
import hashlib
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from content import extract_document
from documents import extract
from library import DocumentLibrary
from llm import ChatError, ModelClient, ModelConfig
from retrieval import HybridEvidenceIndex
from storage import DocumentKey, SQLiteStore, VectorKey, source_identity
from test_wrs import BASE, FixtureTransport, word_bytes
from wrs import prepare_documents
from wrs_chat import CachedClient


def stored_document(number: str, text: str) -> dict:
    return {
        "id": number + "_A", "filename": number + "_A.docx", "role": "child",
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "blocks": [{"id": "P0001", "text": text, "location": "Body", "style": ""}],
    }


def stored_case(documents: list[dict], identity: str) -> dict:
    return {"case_id": identity, "parents": {}, "children": documents, "changes": [], "pairs": []}


def embedding_client() -> Mock:
    client = Mock(spec=ModelClient)
    client.config = ModelConfig(
        "synthetic-only", provider="openai", base_url="https://example.test/v1",
        embedding_model="unit-embedding", embedding_dimensions=3,
    )

    def embed(texts):
        vectors = []
        for text in texts:
            values = list(hashlib.sha256(text.encode()).digest()[:client.config.embedding_dimensions])
            norm = math.sqrt(sum(value * value for value in values))
            vectors.append([value / norm for value in values])
        return vectors

    client.embed.side_effect = embed
    return client


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = SQLiteStore(self.root / "content.sqlite3")

    def tearDown(self):
        self.temporary.cleanup()

    def test_extract_once_across_restart_and_keep_current_role(self):
        path = self.root / "D100_A.docx"
        path.write_bytes(word_bytes("Temporary process review."))
        with patch("content.extract", wraps=extract) as extraction:
            first = extract_document(path, "parent_old", self.store)
            second = extract_document(path, "child", SQLiteStore(self.store.path))
            self.assertEqual(extraction.call_count, 1)
        self.assertEqual(first["blocks"], second["blocks"])
        self.assertEqual(second["role"], "child")
        path.write_bytes(word_bytes("Changed temporary process review."))
        with patch("content.extract", wraps=extract) as extraction:
            changed = extract_document(path, "child", self.store)
            self.assertEqual(extraction.call_count, 1)
        self.assertNotEqual(first["sha256"], changed["sha256"])

    def test_saved_version_does_not_redownload_or_reextract_in_new_case(self):
        transport = FixtureTransport()
        library = DocumentLibrary(self.root / "library", BASE)
        document = transport.documents[2]
        selection = [{"number": "D100", "version": "C.1"}]
        with patch("content.extract", wraps=extract) as extraction:
            for attempt in range(2):
                client = CachedClient(BASE, transport, self.root / "cache", [document],
                                      DocumentLibrary(library.directory, BASE))
                data = prepare_documents(client, self.root / "cases", selection, "P100", lambda message: None)
                self.assertEqual(data["children"][0]["provenance"]["version"], "C.1")
            self.assertEqual(extraction.call_count, 1)
        self.assertEqual(sum(binary for _, binary in transport.calls), 1)

    def test_corrupt_extracted_evidence_is_an_error_not_an_extraction_fallback(self):
        path = self.root / "D100_A.docx"
        path.write_bytes(word_bytes("Verified process review."))
        extract_document(path, "child", self.store)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE extracted_documents SET payload='corrupt'")
        with patch("content.extract", wraps=extract) as extraction:
            with self.assertRaisesRegex(ChatError, "integrity"):
                extract_document(path, "child", self.store)
            extraction.assert_not_called()

    def test_vectors_reuse_across_case_combinations_and_restart(self):
        first = stored_document("D100", "Temporary process review.")
        second = stored_document("D200", "Duration approval requirement.")
        client = embedding_client()
        initial = HybridEvidenceIndex(stored_case([first], "a" * 20), client, self.root / "cache-a", vector_store=self.store)
        self.assertEqual(client.embed.call_args.args[0], [first["blocks"][0]["text"]])
        client.embed.reset_mock()
        combined = HybridEvidenceIndex(
            stored_case([first, second], "b" * 20), client, self.root / "cache-b",
            vector_store=SQLiteStore(self.store.path),
        )
        self.assertEqual(client.embed.call_args.args[0], [second["blocks"][0]["text"]])
        self.assertEqual(initial.vectors[0], combined.vectors[0])
        client.embed.reset_mock()
        HybridEvidenceIndex(stored_case([first, second], "c" * 20), client, self.root / "cache-c", vector_store=self.store)
        client.embed.assert_not_called()
        combined.embed_queries(["temporary process"])
        combined.embed_queries(["temporary process"])
        self.assertEqual(client.embed.call_count, 2)

    def test_model_version_and_text_changes_do_not_alias_stored_vectors(self):
        document = stored_document("D100", "Temporary process review.")
        client = embedding_client()
        HybridEvidenceIndex(stored_case([document], "a" * 20), client, self.root / "a", vector_store=self.store)
        for offset, kind in enumerate(("text", "version", "model"), 1):
            changed = deepcopy(document)
            if kind == "text":
                changed["blocks"][0]["text"] = "Updated temporary process."
            elif kind == "version":
                changed.update(id="D100_B", filename="D100_B.docx")
            else:
                client.config = replace(client.config, embedding_model="another-model")
            client.embed.reset_mock()
            HybridEvidenceIndex(stored_case([changed], str(offset) * 20), client, self.root / str(offset), vector_store=self.store)
            self.assertEqual(client.embed.call_count, 1)

    def test_existing_binary_cache_migrates_without_embedding_or_ranking_changes(self):
        document = stored_document("D100", "Temporary process approval review.")
        data = stored_case([document], "a" * 20)
        client = embedding_client()
        baseline = HybridEvidenceIndex(data, client, self.root / "cache")
        client.embed.reset_mock()
        migrated = HybridEvidenceIndex(data, client, self.root / "cache", vector_store=self.store)
        client.embed.assert_not_called()
        self.assertEqual(baseline.vector_bytes, migrated.vector_bytes)
        self.assertEqual(len(self.store.get_vectors(migrated.storage_keys)), 1)
        vector = list(baseline.vectors[0])
        self.assertEqual(baseline.rank("temporary approval review", [document], vector, 10),
                         migrated.rank("temporary approval review", [document], vector, 10))

    def test_corrupt_vector_is_explicit_and_never_reembedded_silently(self):
        document = stored_document("D100", "Temporary process review.")
        client = embedding_client()
        data = stored_case([document], "a" * 20)
        HybridEvidenceIndex(data, client, self.root / "a", vector_store=self.store)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("UPDATE block_vectors SET vector=?", (b"bad",))
        client.embed.reset_mock()
        with self.assertRaisesRegex(ChatError, "checksum or dimensions"):
            HybridEvidenceIndex(data, client, self.root / "b", vector_store=self.store)
        client.embed.assert_not_called()

    def test_library_delete_invalidates_blocks_vectors_but_not_other_version(self):
        transport = FixtureTransport()
        client = CachedClient(BASE, transport, self.root / "cache", transport.documents,
                              DocumentLibrary(self.root / "library", BASE))
        data = prepare_documents(client, self.root / "cases", [{"number": "D100", "version": "C.1"}],
                                 "P100", lambda message: None)
        document = data["children"][0]
        library = client.library
        store = SQLiteStore(library.directory / "library.sqlite3")
        key = DocumentKey(source_identity(document), "test-parser")
        other = deepcopy(document)
        other["provenance"]["version"] = "C.2"
        other_key = DocumentKey(source_identity(other), "test-parser")
        store.put_document(key, document)
        store.put_document(other_key, other)
        vector = VectorKey(key.source, "test-model", 3, "P0001", "text-hash")
        store.put_vectors({vector: [1.0, 0.0, 0.0]})
        record = library.select("D100", "C.1")
        library.delete(record["id"])
        self.assertIsNone(store.get_document(key))
        self.assertIsNotNone(store.get_document(other_key))
        self.assertEqual(store.get_vectors([vector]), {})

    def test_sqlite_store_shares_path_lock_and_batches_large_vector_reads(self):
        from storage import SourceIdentity
        second_store = SQLiteStore(self.store.path)
        self.assertIs(self.store.lock, second_store.lock)
        source = SourceIdentity("local", "D900", "A.1", "f" * 64)
        keys = [VectorKey(source, "model-x", 4, f"P{i:04d}", f"h{i:04d}") for i in range(450)]
        self.store.put_vectors({key: [float(idx + 1), 0.5, 0.25, 0.125] for idx, key in enumerate(keys)})
        statements: list[str] = []
        real_connect = sqlite3.connect

        def traced_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        with unittest.mock.patch("storage.sqlite3.connect", side_effect=traced_connect):
            loaded = second_store.get_vectors(keys)
        selects = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
        self.assertEqual(len(loaded), 450)
        self.assertEqual(loaded[keys[-1]], [450.0, 0.5, 0.25, 0.125])
        # 450 keys in chunks of 400 -> 2 batched SELECT statements instead of 450 N+1 queries.
        self.assertEqual(len(selects), 2)
