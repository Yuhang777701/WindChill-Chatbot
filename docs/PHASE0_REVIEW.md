# Phase 0: Extensibility review

Date: 2026-11-12. Scope: inspection and design only. The user's execution request
authorizes Phases 0-4 in sequence without additional design confirmation; it does
not authorize Phase 5, retrieval improvements, Windchill writes or fixture substitution.

## Evidence and current limitations

The implementation, not earlier acceptance reports, is the source of truth.
See [ARCHITECTURE.md](./ARCHITECTURE.md) for the current routes and data flow.

| Surface | Current limitation and location | Migration |
|---|---|---|
| Download | `demo/wrs.py`: `WrsClient.download` and `store_file` accept only `.doc`/`.docx`; 20 MiB file limit, 5,000 package entries, 64 MiB uncompressed Word package limit. Selection is based on the filename before content validation. | Phases 1-2: shared acquisition policy, registered extractors, content-based format detection and per-format limits. Retain origin, size, hash and exact-version validation. |
| Extraction | `demo/documents.py`: `extract` dispatches on two suffixes. DOCX produces paragraph anchors and table-cell locations; DOC loses table structure. No XLSX, PDF or OCR. | Phase 1 wraps the existing extractors without changing Word anchors; Phase 2 adds XLSX rows with headers and PDF page/paragraph locations. |
| Acquisition paths | `demo/wrs.py`: `prepare_documents` directly downloads/extracts; `prepare_case` downloads into a temporary scenario and calls `analysis.build`; `demo/library.py`: `preview` extracts separately. | Phase 1 routes all three through the same acquisition/extraction service; local scenario builds reuse its extraction facade. |
| Content scope | `prepare_documents` already accepts 1-12 files; `validate_request` accepts at most ten children; `validate_wrs_plan` and model selection schemas also bound scope. Multi-file content is therefore not universally absent: the routing/task boundary is the main inconsistency. | Phase 1 preserves existing multi-file preparation and makes the content count configurable. Explicitly route multi-file summaries/download-and-explain requests to content QA, not metadata-only tasks. Reject excess scope with its real reason. |
| Tool tasks | `demo/wrs_tasks.py`: metadata/relations only, 12 targets per step, four schema-defined steps, 60 requests, 90 seconds; no original-content tool. | Do not expand the task language unnecessarily. Content requests use the acquisition route; metadata/relations keep their bounded task runner. |
| Relations | `demo/wrs.py`: direct-layer Structure queries, 200 identities/edges and bounded pagination/batching; only supported exact object/revision schemes. | Preserve explicit coverage and failure semantics. No recursive relationship sync or BOM work in Phases 0-4. |
| Follow-ups | `demo/wrs_chat.py`: planner sees four recent successful turns, retained active selections, one current tree and server-owned relation groups. `conversation` runs against `empty_case`; source-free follow-ups also use `empty_case`. `demo/chat.py` supplies three answer digests, not a shared verified fact ledger. | Phase 1 retains verified metadata, relations and content references separately from model prose and injects that evidence into planning and every answer route. Keep origin/version/time/snapshot identity and explicit freshness; do not turn historical evidence into a live claim. |
| Persistence | `DocumentLibrary` already has SQLite metadata, immutable originals, source hashes and deletion tombstones. `CachedClient` reuses library files and JSON download caches. The claim that every question downloads again is not true for all existing paths. Extracted blocks are recomputed when preparing a new case/preview. | Phase 3 builds on the existing catalog rather than replacing deletion/import behavior. Add a document-store interface for extracted representations keyed by origin, number, exact version, source hash and extractor version. |
| Embeddings | `demo/retrieval.py`: case/model-keyed binary cache. A new combination of previously acquired files can cause another embedding build. | Phase 3 adds a vector-store interface with per-block text hash, endpoint/model/dimension identity and SQLite BLOB values. Preserve embedding text, ranking, thresholds, tie-breaking and query embeddings. |
| Comparison | `analysis.compare`: deterministic flat block sequence diff. Generic WRS comparisons have a 40-change cap; sample-specific classifications require verified parent hashes. Comparison responses allow six themes and 60 words per before/after side. | Keep Word/PDF diff behavior. Phase 2 adds row-aware XLSX comparison using stable sheet/row identity; this is format support, not Phase 5 section-aware diffing. Retain complete raw changes and citation validation. |
| Retrieval/context | `analysis.rank_evidence`, `chat.EvidenceIndex`, `retrieval.HybridEvidenceIndex`: flat blocks; fixed candidate/context budgets; 192-text embedding batches, semantic floor 0.2 and weighted reciprocal-rank fusion (0.45 lexical / 0.55 semantic, denominator 60). Overview sampling and neighbor expansion already exist. | Inventory only. Phases 1-4 must not change tokenization, ranking, chunking for existing formats, budgets, fusion, reranking or hierarchy. |
| Model/HTTP | `demo/llm.py`, `demo/chat.py`, `demo/wrs_chat.py`, `demo/app.py`: bounded question/output/history sizes, transport timeouts, one validated correction, single active WRS answer, loopback-only HTTP service. | Preserve these safety/transport contracts. Acquisition failures must distinguish missing content, unsupported format, oversize, permission, missing revision and no text layer. |
| Evaluation | `demo/evaluate_retrieval.py`: five Python tuples, expected text phrases, lexical/hybrid top-eight hit/recall only; requires live embeddings and does not persist reports. | Phase 4 moves labels into JSON, adds semantic-only evaluation, Recall@1/3/5/10, MRR, label-relative false positives and per-case misses, timestamped reports and repeatable run metadata. |
| Local fixtures | `demo/scenario.json` and legacy tests pin exact revisions, including QPR00029 N and RQIDC001 AY; visible supplied children include QPR00029 M and RQIDC001 AV. | Never substitute versions or weaken tests. Run the full suite at every phase gate; stop if exact inputs cannot be restored from authorized originals. |

This inventory includes intended bounded behavior, not just defects. Moving a
limit into configuration does not imply removing it or silently truncating scope.
Protocol/schema constraints and security validation remain explicit contracts.

## Target architecture

```text
validated route / local scenario / library preview
                 |
         ContentAcquisition
       resolve exact identity
       consult DocumentStore
       reuse authorized original or download
       validate source, actual format and size
                 |
         Extractor registry
          DOC / DOCX / XLSX / PDF
                 |
       citable document + blocks
                 |
     existing comparison and retrieval
                 |
       validated cited model answer
                 |
   shared verified evidence + pinned snapshots
```

### Acquisition and extractor contracts (Phases 1-2)

- A content policy owns supported formats, max document count and per-format
  size/package limits. Existing transport safety bounds remain in force; raising
  a content limit must not bypass transport enforcement.
- Each extractor implements the same file-to-blocks contract. The registry owns
  dispatch; routes do not branch on formats. The compatibility `documents.extract`
  facade preserves current callers and Word output/anchors.
- A document retains filename, source hash/bytes, role, number, exact version,
  origin and extraction warnings. Each block retains a stable ID, text and
  human-readable location, plus structured location metadata where applicable.
- XLSX uses sheet/row IDs and column header context, including sparse cells,
  merged/multi-row headers and FMEA-like tables. Formula values must be described
  honestly when cached results are absent. Macros/external links never execute.
- PDF uses page/paragraph IDs, rejects encrypted/unreadable content explicitly
  and distinguishes an image-only/no-text-layer document from missing content.
  OCR, image interpretation and layout reconstruction remain out of scope.
- Multi-file acquisition records per-file outcomes; no successful global answer
  may imply a failed file was read. Preserve completed acquisition evidence if
  a later file fails.
- Cross-format impact uses the existing parent-change queries and child
  retrieval over the common block contract. Format support does not authorize
  new ranking or Phase 5 contextual chunk headers for Word/PDF.

### Verified evidence continuity (Phase 1)

- Store program-verified facts independently of generated answer summaries.
  Keys include origin, document/object identity and exact version; relation
  evidence also includes root, direction, timestamp and coverage.
- Retain content references to immutable snapshots and their block IDs. Supply
  relevant verified facts to conversation and follow-up routes as well as QA,
  comparisons and impact analysis.
- Refresh appends/replaces current verified facts without rewriting historical
  citations. A deleted library file cannot be resurrected through this ledger;
  explicit historical follow-ups remain distinguishable from new acquisition.
- Do not infer relationships from library membership, state from prose or
  current permissions/latest version from a historical download.

### Storage contracts (Phase 3)

- `DocumentStore`: load/store an extracted representation by source identity,
  hash and extractor version; invalidate associated data on library deletion.
- `VectorStore`: load/store original normalized embedding vectors by model
  endpoint, model name, dimensions, block identity and text hash.
- Implement both using SQLite now, keeping SQL inside the implementations.
  Callers use interfaces so PostgreSQL/pgvector can be added later without
  changing them. Do not introduce a PostgreSQL service or dependency.
- Preserve original-file integrity checks, origin scoping, ambiguity rejection,
  tombstones, cache import rules and historical snapshots.
- Ingest once per exact version and source/extractor/model identity. Reuse
  blocks and document vectors across conversations, restarts and changed case
  combinations. Query embeddings remain query-specific.
- Existing-format chunks stay identical to current blocks. Persistence is not
  permission to implement Phase 5 chunking or retrieval changes.

### Evaluation contract (Phase 4)

- Versioned JSON cases include ID, parent document and before/after versions,
  change ID/text, child document/version, expected block IDs/locations and
  optional impact label. Existing five QA smoke cases retain their original
  queries and source-checked labels; mark their non-impact provenance honestly.
- Evaluate existing lexical and hybrid paths without modifying ranking.
  Semantic-only evaluation scores the same stored normalized vectors and
  semantic floor; it is an evaluation adapter, not a production route change.
- Report mean Recall@1/3/5/10 and reciprocal rank, per-case ranked IDs and
  misses, and false positives relative to the supplied labels. Incomplete
  smoke labels do not establish true business precision or false-positive rates.
- Save timestamped reports with case/source hashes, embedding identity,
  configuration, timings and limitations. Do not fabricate semantic/hybrid
  metrics if live embedding access fails. Keep private source text out of commits.
- New cases require data changes only. The initial five cases are a developer
  regression baseline, not a business-user-approved impact benchmark.

## Ordered migration and acceptance gates

| Phase | Depends on | Implementation and exact acceptance |
|---|---|---|
| 0 | Existing code and exact fixtures | Write this review and the current architecture first. Run all tests; record blockers. Design continuation is authorized by the user's current instruction. |
| 1 | Phase 0 and passing tests | Shared acquisition/extractor interface; configurable content scope; explicit multi-file content routing; verified evidence on all routes. Test multiple downstream contents and metadata/relation/content continuity, including conversation. Preserve Word anchors and all prior tests. |
| 2 | Phase 1 | Detect actual formats; XLSX/PDF extractors; row diff and cross-format impact; per-format limits and honest no-text-layer errors. Test synthetic edge cases plus authorized real Word, PDF, Excel and the three named FMEA versions. Report unavailable real inputs/access rather than claiming acceptance. |
| 3 | Phase 2 | Storage interfaces and SQLite blocks/vectors integrated with library/cache/deletion semantics. Spy on download, extraction and embedding calls: repeated same-version questions, restarts and new file combinations must reuse stored data; changed versions/hashes/models must not alias. |
| 4 | Phase 3 | JSON cases, metrics and timestamped harness output. Verify metric math with deterministic tests; run a baseline with existing five smoke cases and report actual mode/model/limitations. Stop before Phase 5. |

For each completed phase, update architecture, demo guide and roadmap progress,
run the entire existing and new test suite, then create a phase-specific branch
and a `Phase N: <short summary>` commit. Branches form an ordered stack; do not
merge into `main` or tag releases on the user's behalf. An unfixable test failure
stops execution before the next phase; it is not a reason to skip tests.

## Phase 0 validation result and stop

The final **unmodified** unittest discovery run completed in 62.265 seconds:
201 tests executed and passed, zero assertion failures, and five class setup
errors. Discovery contains 258 tests; 57 could not execute because their class
setup requires the missing exact scenario original `QPR00029_N.docx`.
The affected classes are `test_chat.ComparisonTests`, `GroundingTests`,
`HttpTests`, `SessionTests`, and `test_demo.ActualCaseTests`.

An input inventory also confirms `RQIDC001_AY.docx` is absent. Available inputs
are QPR00029 M and RQIDC001 AV; the saved library has QPR00029 M.8/M.9 and
RQIDC001 AV.4, not the required revisions. The documented `app.py --build-only`
command independently fails on the missing QPR00029 N original. No fixture,
scenario, expected citation or test was changed to hide this mismatch.

The first sandboxed full-suite attempts stalled during Playwright's asyncio
socket-pair startup. A diagnostic run with a five-second default socket timeout
completed, but that override also timed out the bridge's intentional 25-second
long poll. That diagnostic timeout is not a product defect: all 13 bridge tests
subsequently passed with unmodified socket settings, and the final full-suite
run completed without that override or any browser skips.

Per the user's stop-on-unfixable-test-failure instruction, Phase 0's design
deliverables are written but its validation gate is blocked. Phases 1-4 have not
started. No baseline metrics have been produced and no RAG/retrieval code has
changed. Continuation requires authorized exact QPR00029 N and RQIDC001 AY
originals in the scenario input folder, followed by a passing full suite.

### Authorized resolution: separate historical and current baselines

The user subsequently requested a comparison and authorized a test-only frozen
text baseline rather than relabeling nonidentical content. The retained report
does contain N/AY evidence. Comparison with actual M/AV yielded:

| Historical -> current | Old/new blocks | Differing groups | Text equality |
|---|---|---|---|
| QPR00029 N -> M | 147 / 144 | 3 | No |
| RQIDC001 AY -> AV | 665 / 659 | 47 | No; AV lacks the tested 365-day clause |

Historical text SHA-256 values (newline-joined block texts) are
`dbd52fd76f0fbb6a9cc5498014387e11b80afea08578a2a0bb049c62df87e295`
(QPR00029 N) and
`2b7d8d73feb73c24ce5527c6ade9b41b4487783adc1d5fa74c817a7719673c59`
(RQIDC001 AY). The snapshots preserve original document hashes as historical
metadata, not as claims that original DOCX bytes are present.

`tests/fixtures` now holds those extracted documents with provenance and text
checksums. `demo/fixture_case.py` supplies them only to legacy tests and only for
the two exact missing originals. The current local application also allows their
validated snapshots only with an explicit `--historical-fixtures` opt-in; normal
startup requires actual files and the live WRS path never uses test fixtures.
No pre-existing assertion, scenario version or production extraction behavior is
changed. New tests cover M/AV independently.
The full suite passes 261 tests, unblocking continuation. Evaluation of the
original five smoke cases must retain this historical evidence identity rather
than labeling them as current M/AV business evidence.
