# Windchill chatbot architecture

Last updated: 2026-11-16, authorized demo engineering and limited live acceptance complete.
This document describes the **current
implementation**, not the proposed system. The migration design is in
[PHASE0_REVIEW.md](./PHASE0_REVIEW.md). Phase 5 S0-S5 are implemented;
S6's original gate was evaluated; subsequent user approval explicitly permits
the existing configured embedding path in normal WRS tasks and local format
tools. The final suite has **488 passing tests** (120.804 s runner time);
the historical offline checkpoint had 431. Actual WRS summary, hybrid QA,
comparison, bounded joint impact and saved-turn reuse were exercised, including
a real 134-page PDF. Business quality is unlabelled, not an accuracy claim.
See [execution progress](./PHASE5_PROGRESS.md) and
[implementation report](./PHASE5_IMPLEMENTATION_REPORT.md) for current gates.
Historical checkpoint results below describe their original authorization.

## Entry points and modules

| Module | Current responsibility |
|---|---|
| `demo/app.py` | Loopback HTTP server, local scenario build, static UI, chat/session/source/library APIs, OAuth callbacks and WRS startup. |
| `demo/documents.py` | Local DOCX XML and binary DOC text extraction, immutable paragraph anchors, locations, warnings and hashes. |
| `demo/formats.py` | XLS/XLSX sheet/row evidence with header context; native PDF and optional local original-mapped OCR. |
| `demo/local_ocr.py` | Bounded local Tesseract subprocess, raster/image limits, OCR identity and explicit visual-gap/failure reporting. |
| `demo/content.py`, `demo/content_config.py` | Shared per-document acquisition and explicit extraction failures; configurable content scope and limits. |
| `demo/evidence.py` | Origin-scoped program-verified metadata, relations and content retained independently of bounded model history. |
| `demo/storage.py` | Injectable document/vector store interfaces and SQLite implementations with source/model/text identities and checksummed JSON/BLOB payloads. |
| `demo/state_config.py`, `demo/deduplicate_state.py` | Configurable state root, separate non-destructive migration, and read-only hash-based cleanup plans with explicit approved application. |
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
| `demo/diagnostics.py` | Context-local, metadata-only observation of existing task stages and model requests; diagnostics attach only to new turns. |
| `demo/evaluate_tasks.py`, `demo/task_evaluation/` | Separate four-task case/report contract and read-only retained-plan selection replay; no automatic business-quality pass. |
| `demo/structure.py`, `demo/build_structure.py` | Reconstructable structure sidecars and explicit read-only retained-input builder. S2 consumes retained-block structure without changing originals or existing cached sidecars. |
| `demo/summaries.py`, `demo/evaluate_summaries.py` | Explicit `document_summary` task, original-mapped windows, bounded independent generation and deterministic claim assembly; read-only batch/single planning evaluation. |
| `demo/qa_structure.py` | Versioned hybrid/section QA selection, atomic ancestor/header context, conservative unknown windows and explicit per-document insufficiency. |
| `demo/comparison_work.py` | Separate deterministic section/text shadow alignment and resumable bounded interpretation ledger; original full diff and CHGs remain authoritative. |
| `demo/impact_work.py` | Exact Parent-change x Child readiness/model-check ledger with joint original evidence and conservative missing/pending/insufficient states. |

### S5 joint impact scope

Application services enable `impact-joint-v2`. WRS uses lazy hybrid ranking for
up to three candidates/pair; S3 closure adds parent old/new conditions and child
section/header context. Every requested pair has a state. Source/version/origin
checks reject foreign evidence. A replacement conclusion/check requires both
applicable changed parent sides and that pair's exact child, not just surrounding
text or another child's relevant clause. Citations prove identity, not semantics.

Budgets admit 24 ready pairs, 32 sources/pair / 96 total, 22,000 text characters
per pair / 35,000 unique total. Missing required joint context makes a pair
pending; it is not clipped and called checked. Explicit `pair_checks` are a
transport-only requirement removed from the legacy answer object after validation;
the separate saved ledger records them. Selected evidence is never auto-marked
model-checked. Incomplete/candidate-free/reference-only work cannot support
`no_direct_conflict_found`. Existing assessment values and UI cards remain.

The paired impact transport and its local validation use the **same compact
schema** (shared `#/$defs/source_id` enum plus one `#/$defs/pair_check`), so a
model citation that is valid for the served transport is never rejected by local
validation for merely belonging to a sibling pair's subset. `impact_work.schema`
guarantees the shared enum and `bind_checks` expands the `$ref`s before shape
validation (the local validator has no `$ref` support). Pair binding — exact
parent change plus that pair's exact child/version — is still enforced
semantically in `bind_checks`, so a genuinely wrong-pair or wrong-version
citation is still rejected.

Impact generation is **character-budgeted** so a large document's ready pairs are
not sent as one oversized model call (which exceeded the 100s model timeout on
81457273: 18 pairs / 396 sources / ~114,622 chars in a single
`document_impact` call). `impact_work.impact_batches(context, policy)` partitions
ready pairs by summed `budget.pair_characters` into batches of at most
`ImpactPolicy.max_characters` (35k) and two pairs;
`impact_work.scoped_impact_context` deep-copies the context to that batch's
pairs, changes, change evidence, documents, coverage and sources. Pair checks
and child cards reject citations from sibling pairs or other child versions. `llm.complete`'s
impact branch prioritizes disposition/threshold changes before stable ID ties.
Each batch is independently bound and validated, retried once for retryable
model/validation errors, and recorded with pair IDs/count, character counts,
attempts, status, failure code and elapsed milliseconds. Validated batch answers
are saved on the conversation turn even if a later batch fails; identical
request/evidence/model identities can reuse them after revalidation. The merger
`impact_work._merge_impact_answers` joins pair checks, changes and child cards;
`summary` stays a string as required by `ANSWER_SCHEMA`. `bind_checks` still
validates the merged full answer against the full compact-schema context; absent
cited child rules cannot yield checked relationships and unsupported severity
labels are rejected. A 280s HTTP timeout does not clear the still-running worker's
busy flag; worker submission failures do clear it. No retrieval code changed.

Context closure includes ancestor headings and explicit directly mapped ancestor
qualifications, not every descendant body of every ancestor. A small leaf section
is included whole; large or unknown sections use bounded original-order context,
preserving detected exceptions/negative qualifications and mapped table headers.
Such windows are provisional, not proof that all necessary conditions were found.
Child candidate groups are admitted atomically with both parent sides. A group
that cannot fit is recorded, never clipped and presented as complete. Omitted
candidate groups and provisional context cannot support a no-conflict clearance.
The numerical source/character budgets above were not increased.

WRS forwards explicit `CHG-nn` scope. Explicit parent old/new selections can
accompany child selections. Repeating an identical task advances past previously
validated pairs, keyed by policy, complete original/structure identities, change
data, question, model endpoint/name and unavailable targets. Reused checks must
still bind canonical parent core and exact child citations. They are labeled as
previous work, not new model processing; old turns and citations are not rewritten.
Changing scope/model/policy does not silently reuse the old ledger.

For guaranteed continuation, WRS `POST /api/chat` accepts the saved
`continue_turn_id` with the identical question. It checks same conversation,
successful supported task (summary/comparison/impact), current exact snapshot and
retained versions; stale scope returns an explicit conflict. The saved plan
skips language-model routing. UI continuation/retry buttons send this action;
a fresh natural-language repeat is not guaranteed to route identically.
Actual impact continuation reused one checked pair in 0.547 s with zero new
generation/embedding calls.

The production WRS bounded-analysis flag also enables S4 input beyond the old
40-change model limit and isolates non-permission child acquisition failures.
Missing targets are saved separately as metadata with content hash unknown;
no placeholder original or immutable block is invented. Parent acquisition,
authentication, permission and identity collisions remain fatal. Legacy direct
preparation defaults preserve the original behavior.

### S4 comparison scope

Shadow alignment uses unique paths, then unique exact region text; ambiguity,
relative-order inversions, exact relocations and unmatched ranges are explicit.
All references map to unchanged blocks. DOC/PDF unknown structure and parser
visual gaps remain unknown. XLSX retains physical-row comparison, no business key.

Application services keep the full deterministic diff and unchanged original
source blocks. Before considering batching, the model receives one whole-comparison
packet containing all substantive change IDs, titles, exact changed spans, short
adjacent text, and the two version identities. No changed span is clipped; if the
serialized evidence exceeds 45,000 characters, exceeds 40 substantive changes,
or has more than six categories, the one-request path is not used. This is a
character budget, not a token or model-latency guarantee. Original source IDs
are bound locally after generation; the structured whole-document transport requires
a `coverage` key for every substantive change ID and converts theme indices to ID
groups. Server validation checks every ID once, category separation, and old/new
evidence membership. A missing coverage key triggers at most one corrected full
response; persistent omission blocks publication. The model does not read
all unchanged clause/table text in this compact path, so contextual semantic
claims still require source review. The 1,000-character schema limit replaces the
independent 60-word side limit that blocked the saved 23-change final synthesis.

Only above the whole-request budget does category-grouped bounded interpretation
run (20 changes / 18,000 unique source characters per request). The continuation
reuses the exact question and source snapshot, revalidates prior batch answers,
and updates the same logical comparison turn. It prioritizes unattempted groups,
retries each failed group once, then performs one bounded cross-group synthesis.
The browser can pause/resume this fallback without duplicating user question
bubbles. Until complete validation, it shows only progress and the raw diff;
overlarge or failed work remains explicitly pending, not a completed conclusion.
The configured model timeout and 280-second HTTP limit still apply per request.

### S3 structured QA policy

Application service creation enables `qa-structure-v2`. Legacy public selector
calls without a policy still reproduce saved plans. In WRS, per document, keep
40 hybrid candidates and an independently computed eight-item lexical
control, then at most eight heading/body/unknown-preferred seeds. Reliable
section ancestors and mapped headers are included; unreliable regions use
original-order radius-three windows without claiming complete section context.
Unknown is never a role filter. Limits are 12,000 characters/document,
23,000 total and 64 sources; required omissions and unselected heading targets
are listed. A known missing required closure returns deterministic insufficiency
without an answer-model call. Semantic correctness of closure remains unlabeled.

The application WRS constructor enables conservative fresh-content follow-ups:
unless the request is a narrow explanation/rephrasing of the old answer without
new body/section/condition requests, it routes through current QA selection.
Original acquisition still reuses the shared library. Direct compatibility
constructors retain the previous behavior unless explicitly opted in.

### S2 summary execution

New router plans explicitly select `document_summary`; saved `document_qa` plans
continue to use their old selection path. S2 includes every retained role,
including unknown and potentially misclassified history. Small structural units
are packed together; long blocks split into exact Unicode-code-point spans.
Windows are bounded at 10,000 characters, not one call per section.

Scheduling is round-robin across documents, preserving each document's window
order. Defaults: 32 calls total / 8 per document; serialized adapter JSON-body input
512,000 bytes total / 128,000 per document / 32,000 per call; 1,000 output tokens
per call / 32,000 reserved total; 180 seconds total / 60 per document / 30 request
timeout. Admission checks stop new calls; an in-flight HTTP timeout is not remote
cancellation or an exact wall-clock guarantee. Provider-side tokenization and
hidden input overhead remain unknown. Summary requests omit optional temperature
and allow no extra compatibility/correction retry inside this call budget.
The adapter measures exact request-body bytes, including provider-specific schema
injection; custom clients without that capability report estimated bytes, not
exact tokens. HTTP headers and provider-internal overhead are not measured.

Each claim requires an exact quote in its current window and the original source
ID. The final per-document assembly does not call another model or use a generated
summary as source evidence. Its 18,000-character limit has an explicit omitted
claim ledger. Metadata/extraction/model failures are per-document; authentication,
permission and snapshot collision errors still stop. Retrying an identical task
revalidates/reuses successful units of unchanged exact sources, without editing
the old turn. Provider/model, hashed endpoint, prompt and temperature policy
also participate in reuse identity. Legacy completion defaults remain unchanged.
The shared acquisition layer still owns original-file reuse.

Planned text, text sent to processing, text with a validated local response, and
final claim retention are separate counters. `complete` describes retained-text
processing only, not extraction completeness, semantic support or key-topic
coverage. Administrative-only results remain partial; missing fields are not
asserted absent from the source. Summary/impact business quality stays unlabeled.

### Historical S6 gate and verified limits

At the offline checkpoint no new chunk/vector policy, semantic/hybrid experiment,
reranker or model was enabled. The proposed roots 81440885, 81453343 and 81457273 had no retained
catalog identity; task business labels and online-call approval are missing.
Historical retrieval metrics do not establish current summary/impact quality.

Final retained-input audits preserved all 363 state files, 12 originals and old
evaluation assets. Seven-summary planning covers 95,644 retained characters;
generation/semantic retention remain pending/unlabeled. One retained QA request
hits known context omissions and blocks generation. A retained 168-pair impact
plan has 162 joint-context-budget pending items, five no-candidate and one ready,
none model-checked. These were explicit checkpoint limitations, not silently complete
answers or proof that a different retrieval algorithm would fix them.
Subsequent Dev inventory and authorized implementation supersede the old
availability/authorization gate; see the latest progress entry and validation
report. The historical control and baseline are retained, not overwritten.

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
- `CachedClient` returns the validated shared library original path directly.
  Missing exact versions download into temporary library staging and are
  retained once by content hash. New WRS cases do not retain original-file
  copies; their transient analysis folders are removed on completion. Legacy
  cache import remains supported. Refresh rechecks metadata/relations but reuses
  an unchanged exact version. Library-only QA/comparison can work offline.
- Content analysis calls the same `ChatService` citation validators as local
  mode. WRS answers also retain program-computed acquisition/version evidence.

## Persistence and evidence

| Data | Current store |
|---|---|
| Original scenario inputs | Private root-level parent/child folders. |
| Local report and browser case data | Generated, Git-ignored `demo/web/report.json` and `data.js`. |
| Local conversation turns | `sessions/*.json` under the configured state root. |
| Embeddings | Binary caches and per-document/block SQLite vectors in `content.sqlite3` under that root. |
| WRS conversations and analysis sessions | `wrs-chat` JSON files under that root. |
| WRS original-file catalog | SQLite `library/library.sqlite3`, scoped by origin; SQL is inside `DocumentLibrary`. |
| WRS immutable originals | `library/files/<sha256>.<suffix>` with exact provenance. |
| Source snapshots | Snapshot document references (number/version/hash/block IDs/role), backed by checksummed `retained_documents` in the shared library database. Legacy full snapshots remain readable. |
| Legacy download caches/cases | Read-only planning identifies exact duplicate binaries; approved cleanup updates manifests/snapshot references before removing only the named copies. No new production WRS file copies are written there. |
| Credentials | Git-ignored `.env` files/process environment; never browser assets or commits. |

Library deletion removes the selected catalog entry and an unreferenced original,
and writes an origin/object tombstone that prevents old caches from resurrecting
it. Historical answers keep their source snapshots. Library membership is not
proof of a Windchill relationship or a current live permission check.

`WC_STATE_DIR` selects one absolute state root, defaulting to `C:\wc-state` on
Windows or `~/.wc-state` elsewhere only when neither the process environment nor
project-local ignored `.env.state` specifies it. This installation is pinned to
its existing project state, without migration. App acquisition, session
storage, vector caches and default evaluation reports use it. Existing state is
not automatically moved. The separate migration utility requires an empty
destination and stopped-server confirmation, uses SQLite backups, copies
catalog originals and necessary history, and does not copy old case/cache binary
trees or delete the source. Moving directories is not deduplication.

`DocumentStore` and `VectorStore` now isolate extracted evidence and vectors from
callers. Local builds use `<state-root>/content.sqlite3`; WRS acquisition/previews use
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

New WRS snapshot identities include the full parsed/derived representation
(excluding creation time), not just original-file hashes and scenario metadata.
The same original can therefore have a new parser-policy snapshot without
colliding with or rewriting an older retained representation. Historical IDs
are not migrated; an actual content-address collision still fails explicitly.

DOCX blocks have `Pxxxx` paragraph IDs, text, style and body/table-cell/text-box
locations. These IDs are not Word page numbers. DOC extracts the main text
stream but does not preserve table structure or automatic numbering. Both carry
explicit image/layout/auxiliary-content limitations.

`analysis.compare` diffs the ordered block texts deterministically. Only the
SHA-256-verified sample pair receives its original case-specific classifications;
other WRS pairs receive generic change candidates, not prefilled impact claims.
The model interprets/classifies supplied differences; it does not discover them.

Comparison batch priority can promote changed numerical disposition limits
without changing raw IDs, classifications, or retrieval. The paired-impact
provider schema shares source, change-ID, and check definitions to avoid
expanding an output schema per change/child combination. Local validation
remains authoritative for coverage, exact document/version ownership, and
both applicable parent sides.

Approval/signature and revision-history table updates are classified as the
substantive `approval` category by content detection (`_approval_revision_change`)
rather than demoted to `administrative` by a raw block offset. The offset gate
was removed because the same physical change lands at a different block index
depending on extraction. `approval` changes are `substantive` for comparison
context and impact descriptors but stay outside the searchable
`{requirement, reference, terminology, content}` set, so downstream retrieval
scope is unchanged.

Lexical evidence uses token overlap and corpus term statistics. Hybrid evidence
uses the existing normalized embedding vectors, semantic floor 0.2 and weighted
reciprocal-rank fusion (0.45 lexical, 0.55 semantic; denominator 60). Overview
sampling, nearby context and per-change child queries are implemented already.
There is no hierarchical retrieval or reranker. A retrieval miss never proves
no impact. Citations prove source linkage, not business correctness.

Normal WRS QA/impact now constructs a lazy hybrid ranker: routing, metadata,
summary and comparison do not build vectors. Only exact selected task documents
are indexed. Long blocks use 1,600-character embedding windows with 200-character
overlap; retrieval hits map back to the unchanged complete original block and
citation ID before structural context selection. Long change queries use the
same bounded windows and normalized vector-sum pooling; no query suffix is
silently discarded. Batches contain at most 192 embedding inputs. The existing
512-dimension configured model, fusion weights and semantic floor are unchanged;
no reranker or GraphRAG is introduced.

Original/block text hash, complete source identity, embedding endpoint/model/
dimensions and window policy partition vector storage. Restarting or combining
documents reuses existing vectors. Query vectors are task-local memory only.
Configured lazy retrieval is distinguished from the last task's actual retrieval.
An embedding failure explicitly fails that task; it is not presented as a
successful hybrid answer backed by an undisclosed lexical substitution.

QA admits complete primary/explicit-heading context groups atomically.
Lower-ranked optional groups that cannot fit are recorded as unreviewed and make
the scope provisional; they do not prevent answering an already complete primary
window in a long PDF. A primary or explicitly requested heading group that
cannot fit still blocks a definitive answer. The evidence budget is unchanged,
and optional-group omission does not establish exhaustive coverage.

The impact renderer reuses substantive comparison groups from a preceding turn
only when both ordered parent identities match by environment, number, version
and content hash. Comparison citations open the comparison snapshot rather than
the impact snapshot. The saved pair ledger still distinguishes not assessed
from insufficient evidence and partial review; per-document conclusions precede
recommended checks. Original model text and detailed evidence limits remain
expandable, and saved turns and exports are unchanged.

Comparison interpretation preserves validated batches and attempts unvisited
batches before retrying failures. One completion is allowed per turn, with at
most two attempts per batch within the same request ledger. Failures retain a
stage and error summary; they do not count as interpretations. Server-bound
comparison citations are bounded by the associated change sources, not an
arbitrary count; both-side provenance and group membership are still validated.

Shared-library preparation creates only disposable metadata in the OS temporary
directory, avoiding OneDrive locking of long-lived empty preparation folders.
Originals, vectors, snapshots and conversations remain in the pinned state
location. This is not a migration or a second original-file cache.

## Current bounds and explicit failures

- DOC, DOCX, XLS, XLSX and PDF primary files, selected by actual bytes/package members
  rather than the filename. Default 20 MiB per format, 5,000 package entries
  and 64 MiB uncompressed package bound; all are startup configuration.
  The demo launcher explicitly sets DOCX/XLS original-file capacity to 32 MiB for
  the authorized 22,326,908-byte DOCX and 21,239,296-byte XLS; other defaults stand.
- QA preparation: 1-12 exact versions; comparison request: at most ten children;
  generic WRS comparison: at most 40 raw differences.
- Structure queries: direct-layer accessible scope, bounded pagination and
  metadata batches, at most 200 returned edges/identities.
- Read tasks: 12 targets per step, up to four steps, 60 API requests and
  90-second retrieval budget checked between requests.
- Model and UI context/output budgets, timeouts and one correction attempt are
  bounded; WRS permits one active answer at a time.
- No universal section alignment, relationship sync,
  PostgreSQL service, multi-user permission system or Windchill write operation.

### Local format supplementation

Legacy OLE XLS is read-only through xlrd: physical sheet/row anchors and cached
values, no macros/formula evaluation. Native PDF remains `pdf-1`. Optional local
Tesseract/pypdfium2/Pillow extraction has separate `pdf-ocr-2` identity; old
representations are not rewritten. `WC_PDF_OCR_MIN_NATIVE_CHARS` defaults to 200
non-whitespace characters, preventing native-rich logo pages from needlessly
exhausting OCR pixels. Image-only pages take priority. Optional OCR exhaustion
retains native blocks with explicit visual-gap warnings; unextractable image-only
pages and required failures are not invented as complete text.

OCR defaults: English, 150 DPI/max 300, 50 pages, 16 million pixels/page,
80 million total, 30 seconds/page, four million OCR characters. The launcher
enables installed Tesseract unless explicitly overridden. No OCR image is sent
to a new external service. A 61-page synthetic mixed-file run retained native
pages 1-60 and OCR-mapped page 61. A 200-page native-text regression is not proof
of complete processing for a 200-page scan.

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
That Phase 0 authorization did not include Phase 5 retrieval changes; the later
Phase 5 authorization and current policies are recorded at the top of this file.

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

## Phase 2: multi-format evidence (historical checkpoint)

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

At that checkpoint, PDF blocks retained page and paragraph numbers. Image-only/blank documents failed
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
tie-breaks or query-embedding behavior changed at the Phase 3 checkpoint. WRS
was then lexical-only; the subsequently authorized lazy WRS hybrid path above
is explicit, not an incidental effect of adding persistence.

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
`--modes lexical` is offline. This describes the frozen Phase 4 harness;
normal WRS now has the separately documented lazy hybrid path.

For each mode, reports include macro Recall@1/3/5/10, MRR over all eligible
ranked candidates, top-ten IDs, first relevant rank, label-relative false
positives at each cutoff, and per-case misses. Reports retain corpus/source and
case-definition hashes, embedding endpoint/model/dimensions, timing, configuration
and limitations. They contain no document excerpts or credentials. New runs
write exclusive timestamped JSON files under `<state-root>/evaluations` by default;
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

## Shared-original correction and cleanup gate

Live inspection exposed a Phase 3 gap: extraction/vector reuse was implemented,
but the old cached client still copied library originals into every case. First
downloads also populated a conversation-specific binary cache, and refresh
retransferred unchanged versions. A two-conversation reproduction had one
download but four persistent file copies.

Shared-library acquisition now retains one file by content hash while preserving
distinct origin/number/version/hash catalog records. Exact original paths are
used by extraction; document snapshots are references to shared immutable
historical extracted records, which survive active catalog deletion. Transcript
answer/citation excerpts are not original-file copies and remain intact.

Deduplication is independent of migration. The dry-run plan hashes actual
library/cache/case originals, maps source provenance and affected conversation
snapshots, protects unknown/input files and records a stale-plan fingerprint.
Approved application must validate canonical sources, preserve identities,
convert historical snapshots and cache manifests, verify restored evidence is
unchanged, then remove only the reviewed binary duplicates. No real deletion is
authorized or performed by generating a report.

The read-only 2026-11-12 scan found 331 instances of 12 content hashes: 12
verified shared originals and 319 duplicate candidates (208 case / 111 cache),
342.33 MiB, affecting eight conversations and 92 snapshot conversions. All
source-version aliases remain separate metadata records. The actual state has
not been migrated or cleaned.

Full suite: **316 tests pass** in 111.102 seconds. Tests prove one transfer,
extraction and stored original across conversations; historical snapshot/citation
text after temporary-fixture cleanup and restart; byte-identical but distinct
version identity retention; stale/corrupt-plan rejection; protected originals;
and migration separated from source cleanup. Production ranking, chunking and
embedding text were unchanged at that storage checkpoint; Phase 5 was unstarted.

All 92 actual historical snapshots were additionally converted and exactly
restored in a temporary shared database with no original-file copies or changes
to real history. The live directory now contains the three named FMEA versions;
this storage validation does not certify their generated summaries or business
acceptance. Live metadata changed during inspection, so the final dry-run plan
was refreshed; a changed fingerprint still blocks any future application.

## Approved real deduplication and rollback

With the server stopped and explicit user authorization, 319 hash-verified
binary copies were removed, leaving 12 originals and zero duplicate groups.
Canonical hashes and all 21 origin/number/version/provenance catalog rows are
unchanged. No whole directory or project input was deleted.

Before writes, 311 backup files/SQLite images were verified. Backup manifests
include one canonical original per hash and exact duplicate paths, permitting
rollback to reconstruct duplicates without storing 319 redundant backup bodies.
The utility requires a matching, valid backup for application and validates
missing files, source hashes, snapshot ownership, provenance/citations and
source environments. After reference conversion it verifies persisted snapshots
and every deletion candidate before any unlink. Rollback restores the backed-up
SQLite/JSON and verifies the prior full-state fingerprint.

All 92 snapshots restored exactly; eight conversations/1,350 citation sources
passed validation. Four old unscoped windchill13 conversations were correctly
assigned their original environment namespace. Readers for each source origin
verified 17 historical snapshot reads after reopen, without network/model calls;
dev history does not absorb old-environment conversations.

State stays at the existing project `demo/state`, pinned by ignored `.env.state`.
The private backup/audit/rollback files are under
`C:\Users\777701\wc-backups\dedup-20261112-1537`. Source WRS storage decreased
from 425,454,318 to 43,349,086 logical bytes (364.40 MiB net); 342.33 MiB of that
was removed binary copies. Separate backup storage is excluded from these
source-directory figures. Final full suite: 322 tests pass in 86.125 seconds.
No storage relocation, RAG changes or server restart was performed.

## Phase 5 S0: non-behavioral observation and task evaluation

The S0-only approval covered [S0 in the Phase 5 design](./PHASE5_DESIGN.md#s0建立可重放输入阶段诊断与任务评估契约),
not S1-S6 at that checkpoint. The WRS worker and local ChatService establish a ContextVar-scoped
task/run; nested calls share it, unrelated requests do not. Existing routing,
source resolution, acquisition/download/parsing, diff, ranking/expansion,
selection, generation, transport and citation validation report inclusive spans.
Failures are rethrown unchanged; only exception classes enter diagnostics.
There is no telemetry service, external dependency, new retry or extra request.

New-turn diagnostics retain exact origin/number/version/hash/object identities,
existing source IDs, scanned/eligible/seed/expanded/final counts, character/item
limits and determinable omissions. Actual ranking calls are distinct from the
configured lexical/hybrid mode; overview/comparison paths report retrieval as
`not_applicable`. Unexecuted stages remain `not_executed`, not zero-time successes.
The report includes the existing content policy, chunk unit, selected-document
filter, lexical eligibility and, when observable, embedding dimensions/floor/fusion.
Unknown injected-ranker configuration remains `unknown` and cannot break a task.

Only existing provider-supplied token counts are observed. Missing usage is
`unknown`; partial missing counters are null/unknown. No estimates or tokenizer
are introduced. Total input-token budget, network/provider latency breakdown,
parser visual completeness and unannotated business quality remain unmeasured.
Prompts, raw content, credentials, headers and exception messages are excluded;
the explicit redacted export also removes source/document/environment identities.

The independent four-task contract records summary coverage/support, QA
correctness/conditions, comparison alignment/coverage, and impact correctness/
misses/dual evidence. Unlabeled metrics cannot pass. Read-only replay uses the
original saved plan, checksum/block-verified references and original origin;
it never invokes routing, embedding, parsing, diff, generation or validation.
It refuses inconsistent inputs/live WALs and checks full state inventories.
Existing Phase 4 cases, retrieval configuration and baseline are untouched.

Immutability guards reuse an equivalent existing snapshot without rewriting its
timestamp, reject collisions without overwrite, and never attach an in-flight
diagnostic to an older turn on unexpected errors. These guards do not rewrite
any historical state or change shared-original/reference identities.

Validation: 18 new S0 regressions; related suite 226/226, full suite 340/340.
Four synthetic tasks preserve entire source contexts and model-request business
parameters with observation enabled/disabled, including transport/embedding and
the existing temperature compatibility retry. Two WRS conversations retain one
download/original and unchanged historical snapshot/conversation bytes.
Three authorized retained controls reproduce source IDs/order/text, including
the unfixed seven-document summary failure (21/28/24 blocks; 526 characters).
The pre-S0 363-file real-state inventory, all 12 originals and old baseline hash
are unchanged. No online acceptance, path migration, cleanup or S1 work occurred.

## Phase 5 S1: immutable blocks plus a reconstructable sidecar

Only three new Python files were added: structure implementation, explicit
offline builder and synthetic regression tests. No existing Python file was
modified, including S0 hooks, parsers, shared storage, deduplication and answer
orchestration. The builder reuses S0's origin/checksum/block-verified read-only
retained-input loader; it does not instantiate a live library or modify its DB.
Cache/report paths are explicit and must be outside real state and Git.

The sidecar identity contains exact source origin/number/version/SHA/object ID
and document ID, parser version plus exact blocks/metadata representation digest,
structure policy version/rules digest, and retained-only versus verified-native
metadata mode. Unknown historical parser settings are not guessed. Policy,
version, representation, metadata mode and environment changes have separate
keys. Derived cache corruption fails rather than silently falling back; rebuilds
are deterministic and affect only derived JSON.

Each immutable block has its original citation ID, full-block character reference,
section path, role/confidence/evidence and table mapping/status. Section IDs are
anchored to heading block IDs, so duplicate titles remain separate; missing
outline ancestors are marked partial. All references use zero-based Unicode
code-point offsets with exclusive ends, not byte or UTF-16 offsets. Validators
check identities, ordered coverage, bounds, contiguous section ranges, hierarchy
and header references. Mapping all retained blocks is not proof of correct roles
or complete original-file extraction.

DOCX native supplement reads XML without writing originals, uses the existing
paragraph-text helper and verifies all retained text/style/location entries.
It resolves direct/inherited outline levels and explicit repeated table headers
with grid-column overlap. Exact structural titles establish semantic region
roles; explicit semantic styles classify individual blocks only. Untyped labels
remain low-confidence candidates/uncertain boundaries. No positional exclusion,
lexical-substring region labeling or source selection is introduced.

XLSX preserves physical sheet/row projections and maps retained header captions
through unique ordered native/merged-cell matches back to original row blocks.
Ambiguity is unknown, and table identity is not invented where absent or
ambiguous. DOC/PDF retain low-confidence label candidates only; table/visual
recovery, OCR and conversion were outside S1 scope (later optional OCR is described
above). Native images, auxiliary Word
streams and numbering are not reconstructed.

Validation: 20 new synthetic tests, 107/107 related tests, 360/360 full suite;
three new files have no Pylance diagnostics. Seven authorized real sidecars
rebuild with identical cache bytes, without mutating parsed inputs. Three S0
controls retain IDs/order/text and unchanged model requests are tested on four
synthetic task contexts. All 363 real-state files, 12 originals, old baseline
and existing Python sources match the pre-S1 manifest.

Observed retained scope: 1,921 blocks, 324 outline nodes, 17 unconfirmed label
candidates, 1,429 unknown roles; classification quality remains unlabeled.
FMITW015 Purpose/Scope/Procedure are candidates at P0045/P0047/P0085, not recovered
DOC hierarchy or certified body ranges. S2 requires explicit handling of unknown
regions and business verification. S1 does not change current summaries.
