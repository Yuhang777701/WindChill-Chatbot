# Windchill chatbot architecture

Last updated: 2026-11-12, Phase 4. This document describes the **current
implementation**, not the proposed system. The migration design is in
[PHASE0_REVIEW.md](./PHASE0_REVIEW.md). Phase 5 has not been started.

## Entry points and modules

| Module | Current responsibility |
|---|---|
| `demo/app.py` | Loopback HTTP server, local scenario build, static UI, chat/session/source/library APIs, OAuth callbacks and WRS startup. |
| `demo/documents.py` | Local DOCX XML and binary DOC text extraction, immutable paragraph anchors, locations, warnings and hashes. |
| `demo/formats.py` | XLSX sheet/row evidence with header context, and PDF page/paragraph text extraction. |
| `demo/content.py`, `demo/content_config.py` | Shared per-document acquisition and explicit extraction failures; configurable content scope and limits. |
| `demo/evidence.py` | Origin-scoped program-verified metadata, relations and content retained independently of bounded model history. |
| `demo/storage.py` | Injectable document/vector store interfaces and SQLite implementations with source/model/text identities and checksummed JSON/BLOB payloads. |
| `demo/analysis.py` | Local scenario loading, deterministic paragraph diff, verified-sample classification, generic change candidates and lexical review ledger. |
| `demo/chat.py` | Evidence selection, query context, source/citation/coverage validation, one bounded answer correction and JSON conversation storage. |
| `demo/retrieval.py` | Binary embedding cache, lexical/semantic reciprocal-rank fusion, query embeddings and per-change child candidates. |
| `demo/llm.py` | Server-only model configuration, constrained routing/answer schemas, approved configured transport, embeddings and source binding. |
| `demo/wrs.py` | Read-only DocMgmt/Structure requests, exact version resolution, primary-file validation and dynamic QA/comparison case preparation. |
| `demo/wrs_chat.py` | WRS conversation orchestration, lazy connection, retained root/tree/selections, original-file cache/library reuse, pinned snapshots and execution facts. |
| `demo/wrs_tasks.py` | Bounded composable metadata/relation plans, persisted per-target progress, explicit errors and resumable tasks. |
| `demo/library.py` | SQLite original-file catalog, checksum-verified immutable files, preview extraction, selection and persistent deletion markers. |
| `demo/wrs_oauth.py`, `demo/oauth_probe.py` | Backend OAuth session, token renewal, validated same-origin read transport and optional standalone diagnostic. |
| `demo/wrs_bridge.py`, `demo/wrs_bridge.js` | Historical browser bridge and regression coverage; not the normal OAuth chat startup. |
| `demo/web/` | Chat, comparison/task evidence, library and citation-source UI. |
| `demo/evaluate_retrieval.py`, `demo/evaluation/` | Data-driven lexical/semantic/hybrid seed-retrieval evaluation, exact source/version checks, timestamped metrics and retained baseline. Live embedding opt-in remains explicit. |

## Modes and routes

### Local-file mode

`python .\demo\app.py` builds the case from `demo/scenario.json` and exact files
under `parent_document` and `child_document`, then serves port 8765. The scenario
pins ST1126-2 AC/AD and seven children. It does not discover live relationships.
`--build-only` creates the generated report without serving HTTP.

```text
scenario + exact original files
  -> documents.extract
  -> analysis.build (diff + lexical candidate ledger)
  -> EvidenceIndex / optional HybridEvidenceIndex
  -> ChatService (route, retrieve, generate, validate)
  -> JSON conversation + browser source citations
```

Extraction does not execute macros or follow document links. Model processing is
not offline: selected excerpts and recent history go to the explicitly configured
model endpoint. Embeddings also send paragraph text when enabled.

### WRS OAuth mode

`python .\demo\app.py --wrs-chat` serves the registered localhost port 8501.
The user signs in/MFA through the company account flow. Backend memory holds
tokens; no attached Windchill tab is needed. DocMgmt and Structure roots are
explicitly configured; there is no endpoint/version/cookie fallback.

```text
question + retained selections/tree + bounded recent history
  -> model JSON plan -> Python validation
  -> WrsConversation dispatch
       conversation / clarification
       metadata / version_check
       tree_count / tree_list
       tool_task (metadata and relations only)
       document_qa
       change_summary / impact_analysis
       follow_up (previous successful answer's retained evidence)
  -> ChatService generation and validation
  -> WRS conversation + pinned source snapshot
```

- Metadata and relations do not download primary files.
- Downstream means where-used / Structure `ancestors`; upstream means used
  documents / `descendants`. Each query reads one direct layer.
- Exact identities and versions are resolved in the configured origin.
  Default comparisons select the latest two distinct letter revisions and the
  latest visible numeric iteration in each, not two numeric iterations of one
  letter revision. Explicit ordered pairs are supported.
- Multi-root metadata/relations dispatch to the read-task runner. Its supported
  tools do not include content acquisition.
- `prepare_documents` can already acquire several exact files for QA.
  `prepare_case` stages two parents and optional children, writes a scenario and
  reuses `analysis.build`. Both now acquire through `ContentAcquisition` and the
  `Extractor` registry; acquired blocks are passed into the build without a
  second extraction. Local builds and library previews use the same extraction
  facade and registry. Word block text and IDs remain unchanged.
- `CachedClient` first reuses saved library originals, then validated download
  cache files, otherwise downloads from Windchill. Explicit refresh bypasses
  reuse. Library-only QA/comparison can work without a live connection.
- Content analysis calls the same `ChatService` citation validators as local
  mode. WRS answers also retain program-computed acquisition/version evidence.

## Persistence and evidence

| Data | Current store |
|---|---|
| Original scenario inputs | Private root-level parent/child folders. |
| Local report and browser case data | Generated, Git-ignored `demo/web/report.json` and `data.js`. |
| Local conversation turns | Git-ignored `demo/state/sessions/*.json`. |
| Embeddings | Existing binary caches plus per-document/block SQLite vectors in `demo/state/content.sqlite3`. |
| WRS conversations and analysis sessions | Git-ignored `demo/state/wrs-chat` JSON files. |
| WRS original-file catalog | SQLite `library/library.sqlite3`, scoped by origin; SQL is inside `DocumentLibrary`. |
| WRS immutable originals | `library/files/<sha256>.<suffix>` with exact provenance. |
| Download caches and source snapshots | Per-conversation cache manifests/case folders and immutable snapshot JSON. |
| Credentials | Git-ignored `.env` files/process environment; never browser assets or commits. |

Library deletion removes the selected catalog entry and an unreferenced original,
and writes an origin/object tombstone that prevents old caches from resurrecting
it. Historical answers keep their source snapshots. Library membership is not
proof of a Windchill relationship or a current live permission check.

`DocumentStore` and `VectorStore` now isolate extracted evidence and vectors from
callers. Local builds use `state/content.sqlite3`; WRS acquisition/previews use
additional tables in the existing library SQLite database. Original files,
catalog metadata, tombstones and historical JSON snapshots retain their existing
contracts. No PostgreSQL dependency or server is required.

Continuity currently relies on root/tree/selection context, server-owned relation
groups, task records, pinned snapshots and bounded successful-answer history.
`VerifiedEvidence` now retains successful program tool results, structural
evidence, version metadata and cited content, separately from model answers.
It migrates earlier successful turns on first use and supplies all answer modes
and the planner with an origin-scoped historical evidence bundle. Its 24,000
character model-context budget reports omitted records without deleting stored
facts. Historical knowledge is not represented as a live refresh. Conversation
routes still use an empty retrieval case but no longer lose verified facts.

## Blocks, diffs and retrieval

DOCX blocks have `Pxxxx` paragraph IDs, text, style and body/table-cell/text-box
locations. These IDs are not Word page numbers. DOC extracts the main text
stream but does not preserve table structure or automatic numbering. Both carry
explicit image/layout/auxiliary-content limitations.

`analysis.compare` diffs the ordered block texts deterministically. Only the
SHA-256-verified sample pair receives its original case-specific classifications;
other WRS pairs receive generic change candidates, not prefilled impact claims.
The model interprets/classifies supplied differences; it does not discover them.

Lexical evidence uses token overlap and corpus term statistics. Hybrid evidence
uses the existing normalized embedding vectors, semantic floor 0.2 and weighted
reciprocal-rank fusion (0.45 lexical, 0.55 semantic; denominator 60). Overview
sampling, nearby context and per-change child queries are implemented already.
There is no hierarchical retrieval or reranker. A retrieval miss never proves
no impact. Citations prove source linkage, not business correctness.

## Current bounds and explicit failures

- DOC, DOCX, XLSX and PDF primary files, selected by actual bytes/package members
  rather than the filename. Default 20 MiB per format, 5,000 package entries
  and 64 MiB uncompressed package bound; all are startup configuration.
- QA preparation: 1-12 exact versions; comparison request: at most ten children;
  generic WRS comparison: at most 40 raw differences.
- Structure queries: direct-layer accessible scope, bounded pagination and
  metadata batches, at most 200 returned edges/identities.
- Read tasks: 12 targets per step, up to four steps, 60 API requests and
  90-second retrieval budget checked between requests.
- Model and UI context/output budgets, timeouts and one correction attempt are
  bounded; WRS permits one active answer at a time.
- No OCR, universal section alignment, relationship sync,
  PostgreSQL service, multi-user permission system or Windchill write operation.

Version ambiguity, missing content, invalid hashes/sizes, unsupported formats,
authentication/authorization, incomplete pagination and transport failures remain
visible errors rather than substitute versions or success-shaped answers.

## Validation and phase status

The full test command is:

```powershell
& '.\.venv\Scripts\python.exe' -m unittest discover -s .\demo -p 'test*.py'
```

The VS Code test runner discovered zero tests in this session, so validation uses
the repository's documented unittest discovery command instead. Several legacy
suites require every exact scenario original, including QPR00029 N and RQIDC001
AY. Available QPR00029 M and RQIDC001 AV are not valid replacements.

Phase 0 writes the design and this current-state architecture first. Full-suite
results and any continuation blocker are recorded in the roadmap and demo guide.
No Phase 5 retrieval changes are authorized by the current task.

Phase 0's initial unmodified full-suite run on 2026-11-12 executed **201 passing tests**
in 62.265 seconds, with **five class setup errors** (zero assertion failures).
Those setup errors prevent 57 of the 258 discovered tests from running because
`QPR00029_N.docx` is missing. `RQIDC001_AY.docx` is also absent from the input
inventory and is not present at that revision in the saved library. The local
build fails on the same missing QPR00029 N input. All 13 historical bridge tests
passed separately without a diagnostic socket timeout override.

### Historical fixture resolution (2026-11-12)

The retained report contains the old N/AY extracted blocks. They do not match
current M/AV: QPR00029 has three differing groups (147 versus 144 blocks);
RQIDC001 has 47 (665 versus 659), including substantive procedural wording.
The tested 365-day clause exists in retained AY but not current AV.

The user authorized freezing N/AY extracted documents as checksummed JSON
under `tests/fixtures`. `demo/fixture_case.py` is test-only: legacy test builds
use a snapshot only if the exact original is absent; existing assertions and
the historical scenario are unchanged. Production `documents.extract`, WRS
acquisition and local startup never substitute these snapshots. Separate new
tests cover the actual current M/AV files without asserting AY's 365-day clause.

The resulting full suite passes **261 tests**. Phase 0's test gate is unblocked;
Phases 1-4 and the baseline may proceed. No retrieval code changed in resolving
this fixture issue.

## Phase 1 validation and configuration

The full suite passes **269 tests**, including three downstream-content
acquisitions in one QA request, verified metadata/relation/content continuity
beyond recent-turn history, conversation/source-free follow-ups, explicit
configuration errors and unchanged Word paragraph anchors.

`WC_MAX_CONTENT_DOCUMENTS` (default 12), `WC_MAX_IMPACT_CHILDREN` (10),
`WC_MAX_DOC_BYTES` / `WC_MAX_DOCX_BYTES` (20 MiB),
`WC_MAX_PACKAGE_ENTRIES` (5,000), `WC_MAX_UNPACKED_BYTES` (64 MiB) and
`WC_MAX_COMPARISON_CHANGES` (40) are positive-integer startup configuration.
Read-task limits remain independent. Multi-file summaries/download-and-explain
requests explicitly use content QA, never the metadata-only task tool.
No retrieval ranking, tokenization, Word chunking or diff classification changed.

## Phase 2: multi-format evidence

The extractor contract now includes signatures/package members, media types and
extractor versions. Transport validation, content preparation, library storage,
original-file downloads and previews use the registry. Misleading filename
extensions are corrected after byte-based detection; original filename, byte
count and SHA-256 remain in provenance. No error page is accepted as content.

XLSX blocks retain sheet name/index and physical row, plus column labels
(including merged/multi-row headers) in every row's text. Title banners are
skipped for header selection, not removed from evidence. Sparse, hidden and
formula cells are explicit; formulas and external links never execute. Missing
cached formula results are labeled, not invented. Excel comparisons align by
sheet name and physical row and emit separate row-level deterministic changes.
This is not key-column row alignment or Phase 5 section-aware diffing.

PDF blocks retain page and paragraph numbers. Image-only/blank documents fail
with a no-readable-text-layer/OCR-out-of-scope reason; missing-text pages in
mixed PDFs and encrypted PDFs are also explicit. Citation exports, model context,
library previews and UI source labels preserve the format-specific location.

Additional settings: `WC_MAX_XLSX_BYTES`, `WC_MAX_PDF_BYTES` (20 MiB each),
`WC_XLSX_HEADER_ROWS` (1, with merged-header handling),
`WC_MAX_SHEET_ROWS` (100,000), `WC_MAX_SHEET_COLUMNS` (1,024) and
`WC_MAX_PDF_PAGES` (2,000). Complex FMEA layouts still need source-owner review.

Full suite: **280 tests pass**, including Word/PDF parent -> XLSX child and XLSX
parent -> PDF child impact evidence, row diffs, actual-format detection,
formula/header cases, library reuse/previews, no-text PDFs and per-format limits.
Real supplied Word extraction and a real supplied PDF pass. No real XLSX or
copies of D2000050524 A.5, D2000050811 A.4 and D0000463883 B.9 are available
locally; their live extraction, generated summaries and business acceptance
remain unverified. Synthetic coverage is not claimed as that real-data gate.

## Phase 3: persistent ingestion

The shared extractor consults `DocumentStore` using origin, document number,
exact version, source SHA-256 and extractor/configuration identity. It reuses
stored blocks across cases, previews and restarts, while keeping the current
role and acquisition provenance. Changed bytes/version or parser settings do
not alias prior representations. Original-file hashes and actual format/size
validation still occur; cached text is never substituted for an invalid original.

`HybridEvidenceIndex` accepts a `VectorStore` without changing ranking. Its
existing binary cache remains readable and migrates verified float32 vectors
without re-embedding. New case combinations load individual stored vectors and
embed only missing blocks. Keys include source identity, endpoint/model,
dimensions, block ID and text hash. No headers, chunking, thresholds, fusion,
tie-breaks or query-embedding behavior changed. WRS startup's existing
`semantic=False` remains unchanged; persistence does not silently enable RAG.

The implementation stores extracted JSON and float32 embedding BLOBs with
checksums. Corruption fails explicitly rather than triggering silent replacement.
Library deletion invalidates that version's extracted blocks/vectors before
removing its entry; other versions and historical snapshots survive. Existing
download-cache tombstones continue preventing resurrection.

Interfaces are injectable at acquisition/build, library and retrieval boundaries,
so a future PostgreSQL/pgvector implementation can replace the storage backend
without changing business callers. SQL remains inside store implementations.
Full suite: **288 tests pass**, including restart/case-combination reuse,
zero repeat source downloads/extractions/document embeddings, identity
invalidation, deletion, corruption and byte-identical/rank-identical migration.

## Phase 4: evaluation baseline

[The harness](../demo/evaluate_retrieval.py) loads schema-versioned JSON cases.
The [default five cases](../demo/evaluation/smoke_cases.json) preserve every
original smoke query and its source-checked block labels. Each case identifies
the target document, supplied retrieval query, expected block IDs and/or
sheet/row/page/section/location labels. Impact cases require parent number and
before/after versions, parent change text or change ID, and child number/version;
an expected impact label may be recorded but is not scored. QA smoke cases may
omit impact context. The harness verifies supplied source hashes, parent/child
versions, change IDs and relevance-anchor availability against the corpus.

The default corpus explicitly uses the historical test/developer-evaluation
loader, with checksummed N/AY blocks only when exact originals are unavailable.
This does not make production acquisition fall back to historical text.
`--snapshot` selects an explicit retained case; `--cases` adds labels without
Python changes. Labels must correspond to that exact snapshot, not current
M/AV content or similarly named versions.

Lexical and hybrid evaluation call the existing production rankers unchanged.
Semantic-only evaluation is an adapter over the same block/query vectors,
dot-product ordering and 0.2 semantic floor. No production retrieval behavior,
chunking, embedding input, threshold, fusion weight or reranker was changed.
`--live` authorizes configured embedding requests (not chat generation);
`--modes lexical` is offline. WRS startup remains lexical-only as before.

For each mode, reports include macro Recall@1/3/5/10, MRR over all eligible
ranked candidates, top-ten IDs, first relevant rank, label-relative false
positives at each cutoff, and per-case misses. Reports retain corpus/source and
case-definition hashes, embedding endpoint/model/dimensions, timing, configuration
and limitations. They contain no document excerpts or credentials. New runs
write exclusive timestamped JSON files under `demo/state/evaluations` by default;
one selected baseline is retained in version control.

The [2026-11-12 baseline](../demo/evaluation/baselines/20261112T050852.954625Z-6f2405876dc6c9d48505.json)
used `azure/text-embedding-3-small`, 512 dimensions, on the configured Seagate
gateway; total runtime was 7.826 seconds including corpus loading and embeddings.

| Mode | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | Label-relative FP@10 |
|---|---:|---:|---:|---:|---:|---:|
| Lexical | 0% | 20% | 40% | 40% | 0.1500 | 22 |
| Semantic | 0% | 40% | 40% | 60% | 0.2579 | 47 |
| Hybrid | 0% | 60% | 60% | 80% | 0.3063 | 46 |

Hybrid's temporary-deviation case remains missed at ten (first relevant rank
18); no ranking adjustment was made to hide it. These are five incomplete
developer relevance labels, not business precision, routing, answer accuracy or
impact correctness. Process-owner labeling and real Excel/FMEA acceptance
remain outstanding. Full suite: **303 tests pass** in 103.341 seconds, including
15 evaluation tests covering metric math, malformed cases, exact source/version
checks, structured locations, production-ranker parity, persistent reports and
offline/live CLI boundaries.
