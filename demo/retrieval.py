from __future__ import annotations

import hashlib
import json
import math
import struct
from collections import Counter
from pathlib import Path
from typing import Any

from analysis import tokens
from diagnostics import CURRENT
from llm import ChatError, ModelClient
from storage import VectorKey, VectorStore, source_identity


MAGIC = b"WCRAG1\n"
BATCH_SIZE = 192
SEMANTIC_FLOOR = 0.2


def change_neighbors(data: dict, change: dict) -> list[tuple[dict, dict]]:
    neighbors = []
    for version in ("old", "new"):
        document = data["parents"][version]
        changed_ids = {block["id"] for block in change[f"{version}_blocks"]}
        positions = [index for index, block in enumerate(document["blocks"]) if block["id"] in changed_ids]
        if positions:
            for index in (min(positions) - 1, max(positions) + 1):
                if 0 <= index < len(document["blocks"]):
                    neighbors.append((document, document["blocks"][index]))
    return neighbors


def change_query(data: dict, change: dict) -> str:
    return "\n".join([
        f"Parent change {change['id']}: {change['title']}",
        change["action"], "Previous wording: " + change["old_text"],
        "Updated wording: " + change["new_text"],
        *[f"Adjacent {doc['id']} context: {block['text']}" for doc, block in change_neighbors(data, change)],
    ])


class HybridEvidenceIndex:
    def __init__(
        self, data: dict, client: ModelClient, cache_dir: Path, *, vector_store: VectorStore | None = None,
        chunk_characters: int = 0,
    ):
        if client.config.provider != "openai" or not client.config.embedding_model:
            raise ChatError("Configure an approved OpenAI-compatible embedding model to enable hybrid retrieval.")
        if isinstance(chunk_characters, bool) or not isinstance(chunk_characters, int) \
                or chunk_characters < 0 or 0 < chunk_characters <= 200:
            raise ChatError("Embedding windows must exceed the 200-character overlap.", 400)
        self.data = data
        self.client = client
        self.documents = {
            doc["id"]: doc for doc in [*data["parents"].values(), *data["children"]]
        }
        originals = [
            (doc["id"], block)
            for doc in self.documents.values()
            for block in doc["blocks"]
        ]
        self.originals = {f"{document_id}:{block['id']}": block for document_id, block in originals}
        self.chunk_characters = chunk_characters
        self.blocks = []
        self.original_keys = []
        for document_id, block in originals:
            step = max(1, chunk_characters - 200) if chunk_characters else max(1, len(block["text"]))
            for start in range(0, max(1, len(block["text"])), step):
                text = block["text"][start:start + chunk_characters] if chunk_characters else block["text"]
                chunk = {**block, "text": text}
                if chunk_characters:
                    chunk["id"] = block["id"] + f"@{start}:{start + len(text)}"
                self.blocks.append((document_id, chunk))
                self.original_keys.append(f"{document_id}:{block['id']}")
                if not chunk_characters or start + len(text) >= len(block["text"]):
                    break
        self.keys = [f"{document_id}:{block['id']}" for document_id, block in self.blocks]
        self.blocks_by_document = {
            doc_id: [block for owner, block in self.blocks if owner == doc_id] for doc_id in self.documents
        }
        self.hashes = [
            hashlib.sha256(block["text"].encode("utf-8")).hexdigest()
            for _, block in self.blocks
        ]
        self.position_by_key = {key: position for position, key in enumerate(self.keys)}
        counts = Counter(
            term for _, block in self.blocks for term in set(tokens(block["text"]))
        )
        self.idf = {
            term: math.log(1 + (len(self.blocks) + 1) / (count + 1))
            for term, count in counts.items()
        }
        self.dimensions = client.config.embedding_dimensions
        identity = f"{client.config.base_url}|{client.config.embedding_model}|{self.dimensions}"
        if chunk_characters:
            identity += f"|block-window-v1:{chunk_characters}:overlap200"
        self.vector_store = vector_store
        self.storage_keys = [
            VectorKey(source_identity(self.documents[document_id]), identity, self.dimensions, block["id"], text_hash)
            for (document_id, block), text_hash in zip(self.blocks, self.hashes)
        ] if vector_store is not None else []
        model_key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
        self.cache_path = cache_dir / f"{data['case_id']}-{model_key}.bin"
        self.vector_bytes = self._load_or_build_cache()
        self.vectors = list(struct.iter_unpack(f"<{self.dimensions}f", self.vector_bytes))
        if any(not all(math.isfinite(value) for value in vector) or not any(vector) for vector in self.vectors):
            raise ChatError("The local embedding cache contains invalid vectors. Remove that cache file and restart.")
        self.frequencies = [Counter(tokens(block["text"])) for _, block in self.blocks]

    def _header(self) -> dict[str, Any]:
        return {
            "version": 1,
            "case_id": self.data["case_id"],
            "model": self.client.config.embedding_model,
            "endpoint": self.client.config.base_url,
            "dimensions": self.dimensions,
            "keys": self.keys,
            "text_sha256": self.hashes,
        }

    def _load_or_build_cache(self) -> bytes:
        if self.cache_path.exists():
            try:
                raw = self.cache_path.read_bytes()
            except OSError:
                raise ChatError("Could not read the local embedding cache; check its file permissions.") from None
            if not raw.startswith(MAGIC) or len(raw) < len(MAGIC) + 4:
                raise ChatError("The local embedding cache is corrupt. Remove that cache file and restart.")
            header_length = struct.unpack_from(">I", raw, len(MAGIC))[0]
            start = len(MAGIC) + 4
            if header_length > 16_000_000 or start + header_length > len(raw):
                raise ChatError("The local embedding cache header is invalid. Remove that cache file and restart.")
            try:
                header = json.loads(raw[start:start + header_length])
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ChatError("The local embedding cache header is corrupt. Remove that cache file and restart.") from None
            vectors = raw[start + header_length:]
            expected_size = len(self.blocks) * self.dimensions * 4
            checksum = header.pop("vector_sha256", None) if isinstance(header, dict) else None
            if header == self._header():
                if len(vectors) != expected_size or checksum != hashlib.sha256(vectors).hexdigest():
                    raise ChatError("The local embedding cache checksum failed. Remove that cache file and restart.")
                if self.vector_store:
                    stored = self.vector_store.get_vectors(self.storage_keys)
                    self.vector_store.put_vectors({
                        key: list(vector) for key, vector in zip(
                            self.storage_keys, struct.iter_unpack(f"<{self.dimensions}f", vectors),
                        ) if key not in stored
                    })
                return vectors
        return self._build_cache()

    def _build_cache(self) -> bytes:
        cached = self.vector_store.get_vectors(self.storage_keys) if self.vector_store else {}
        stored = {position: cached[key] for position, key in enumerate(self.storage_keys) if key in cached}
        missing = [position for position in range(len(self.blocks)) if position not in stored]
        fresh = {}
        for offset in range(0, len(missing), BATCH_SIZE):
            positions = missing[offset:offset + BATCH_SIZE]
            batch = self.client.embed([self.blocks[position][1]["text"] for position in positions])
            if len(batch) != len(positions):
                raise ChatError("The embedding provider returned an incomplete batch.")
            for position, vector in zip(positions, batch):
                if len(vector) != self.dimensions:
                    raise ChatError("The embedding provider returned an unexpected vector dimension.")
                fresh[position] = vector
        if self.vector_store:
            self.vector_store.put_vectors({self.storage_keys[position]: vector for position, vector in fresh.items()})
        stored.update(fresh)
        vectors = b"".join(struct.pack(f"<{self.dimensions}f", *stored[position]) for position in range(len(self.blocks)))
        metadata = {**self._header(), "vector_sha256": hashlib.sha256(vectors).hexdigest()}
        header = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        payload = MAGIC + struct.pack(">I", len(header)) + header + vectors
        temporary = self.cache_path.with_suffix(".tmp")
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(payload)
            temporary.replace(self.cache_path)
        except OSError:
            raise ChatError("Could not save the local embedding cache; check disk access and permissions.") from None
        return bytes(vectors)

    def embed_queries(self, queries: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for offset in range(0, len(queries), BATCH_SIZE):
            vectors.extend(self.client.embed(queries[offset:offset + BATCH_SIZE]))
        return vectors

    def rank(
        self,
        query: str,
        documents: list[dict],
        query_vector: list[float],
        limit: int,
    ) -> list[dict]:
        terms = set(tokens(query))
        lexical = []
        semantic = []
        for document in documents:
            for block in self.blocks_by_document[document["id"]]:
                key = f"{document['id']}:{block['id']}"
                position = self.position_by_key[key]
                frequency = self.frequencies[position]
                hits = sorted(terms & frequency.keys())
                score = sum(
                    self.idf.get(term, 0)
                    * (frequency[term] / (frequency[term] + 0.6 + len(frequency) / 160))
                    for term in hits
                )
                if hits and (
                    len(hits) >= 2
                    or any(term.startswith("d2000") or term == "effectivity" for term in hits)
                ):
                    if len(block["text"]) > 1800:
                        score *= 0.6
                    lexical.append((score, key, block, hits))
                passage_vector = self.vectors[position]
                similarity = sum(left * right for left, right in zip(query_vector, passage_vector))
                if similarity >= SEMANTIC_FLOOR:
                    semantic.append((similarity, key, block, hits))

        lexical.sort(key=lambda item: (-item[0], item[1]))
        semantic.sort(key=lambda item: (-item[0], item[1]))
        lexical_ranks = {item[1]: rank for rank, item in enumerate(lexical, 1)}
        semantic_ranks = {item[1]: rank for rank, item in enumerate(semantic, 1)}
        lexical_by_key = {item[1]: item for item in lexical}
        semantic_by_key = {item[1]: item for item in semantic}
        by_key = {item[1]: item for item in lexical}
        by_key.update({item[1]: item for item in semantic})
        ranked = []
        for key in by_key:
            lexical_rank = lexical_ranks.get(key)
            semantic_rank = semantic_ranks.get(key)
            score = (
                (0.45 / (60 + lexical_rank) if lexical_rank else 0)
                + (0.55 / (60 + semantic_rank) if semantic_rank else 0)
            )
            item = by_key[key]
            semantic_score = semantic_by_key.get(key, (0.0,))[0]
            matched_terms = item[3]
            ranked.append({
                **item[2],
                "document_id": key.split(":", 1)[0],
                "score": round(score, 6),
                "lexical_score": round(lexical_by_key.get(key, (0.0,))[0], 3),
                "semantic_score": round(semantic_score, 4),
                "matched_terms": matched_terms,
                "retrieval_method": "hybrid",
            })
        if (trace := CURRENT.get()) is not None:
            trace.candidates(sum(len(doc["blocks"]) for doc in documents), len(ranked),
                             min(limit, len(ranked)), limit, "hybrid")
        ordered = sorted(ranked, key=lambda item: (-item["score"], item["id"]))
        if not self.chunk_characters:
            return ordered[:limit]
        mapped = {}
        for item in ordered:
            position = self.position_by_key[item["document_id"] + ":" + item["id"]]
            key = self.original_keys[position]
            if key not in mapped:
                mapped[key] = {**item, **self.originals[key],
                               "matched_chunk": item["id"], "retrieval_method": "hybrid"}
            if len(mapped) >= limit:
                break
        return list(mapped.values())

    def refresh_review_pairs(self) -> None:
        changes = self.data["changes"]
        queries = [change_query(self.data, change) for change in changes]
        vectors = self.embed_queries(queries)
        children = self.data["children"]
        for change, query, vector in zip(changes, queries, vectors):
            for child in children:
                pair_id = f"{change['id']}::{child['id']}"
                pair = next(pair for pair in self.data["pairs"] if pair["id"] == pair_id)
                evidence = self.rank(query, [child], vector, 3)
                pair["evidence"] = evidence
                pair["status"] = (
                    "candidate" if evidence else "no_match"
                ) if change["category"] in {"requirement", "reference", "terminology", "content"} else "manual"
                pair["retrieval_method"] = "hybrid"


class LazyHybridEvidenceIndex(HybridEvidenceIndex):
    """Build vectors only for a task's exact selected documents."""

    def __init__(self, data: dict, client: ModelClient, cache_dir: Path, *, vector_store: VectorStore):
        self.data, self.client, self.cache_dir, self.vector_store = data, client, cache_dir, vector_store
        self.dimensions = client.config.embedding_dimensions
        self.scopes: dict[tuple[str, ...], HybridEvidenceIndex] = {}
        self.query_vectors: dict[str, list[float]] = {}
        self.chunk_policy = "block-window-v1:1600:overlap200"

    def embed_queries(self, queries: list[str]) -> list[list[float]]:
        missing = list(dict.fromkeys(q for q in queries if q not in self.query_vectors))
        windows = [[query[start:start + 1600] for start in range(0, len(query), 1400)
                    if start == 0 or start + 200 < len(query)] or [query] for query in missing]
        flat = [text for parts in windows for text in parts]
        embedded = []
        for offset in range(0, len(flat), BATCH_SIZE):
            batch = flat[offset:offset + BATCH_SIZE]
            vectors = self.client.embed(batch)
            if len(vectors) != len(batch):
                raise ChatError("The embedding provider returned an incomplete query batch.")
            embedded.extend(vectors)
        position = 0
        for query, parts in zip(missing, windows):
            vectors = embedded[position:position + len(parts)]
            position += len(parts)
            combined = [sum(vector[i] for vector in vectors) for i in range(self.dimensions)]
            norm = math.sqrt(sum(value * value for value in combined))
            if not math.isfinite(norm) or not norm:
                raise ChatError("The embedding provider returned an invalid pooled query vector.")
            self.query_vectors[query] = [value / norm for value in combined]
        return [self.query_vectors[q] for q in queries]

    def rank(self, query: str, documents: list[dict], query_vector: list[float], limit: int) -> list[dict]:
        scope = tuple(sorted(d["id"] for d in documents))
        if scope not in self.scopes:
            identity = hashlib.sha256(json.dumps([
                as_document_identity(d) for d in documents
            ], sort_keys=True).encode()).hexdigest()[:20]
            data = {**self.data, "case_id": identity, "parents": {}, "children": documents}
            self.scopes[scope] = HybridEvidenceIndex(
                data, self.client, self.cache_dir, vector_store=self.vector_store, chunk_characters=1600,
            )
        return self.scopes[scope].rank(query, documents, query_vector, limit)


def as_document_identity(document: dict) -> list:
    source = source_identity(document)
    return [*source.values(), [(b["id"], hashlib.sha256(b["text"].encode()).hexdigest())
                              for b in document["blocks"]]]
