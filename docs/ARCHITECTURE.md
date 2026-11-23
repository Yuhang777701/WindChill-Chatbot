# Windchill chatbot architecture

This document describes the current implementation. See the [demo guide](../demo/README.md)
for setup and the [roadmap](../ROADMAP.md) for current progress. Synthetic tests
verify source binding and partial results, but do not certify business accuracy or
live Windchill availability.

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
| `demo/library_discovery.py` | Scans `test_documents/<case_dir>/` for parent versions + children; derives a runnable scenario (`verified_st1126_ac_ad` / `generic`) and letter-dominant `version_key()` ordering. |
| `demo/case_registry.py` | Lazy, cached case registry; resolves which discovered case a question references and builds each case's analysis payload on first use. |
| `demo/case_router.py` | Cross-case conversation router over a flat session store; reroutes each question to the target case's `ChatService` and records the per-turn `case_id`. |
| `demo/chat.py` | Evidence selection, query context, source/citation/coverage validation, one bounded answer correction and JSON conversation storage. |
| `demo/retrieval.py` | Binary embedding cache, lexical/semantic reciprocal-rank fusion, query embeddings and per-change child candidates. |
| `demo/llm.py` | Server-only model configuration, constrained routing/answer schemas, approved configured transport, embeddings and source binding. |
| `demo/wrs.py` | Read-only DocMgmt/Structure requests, exact version resolution, primary-file validation and dynamic QA/comparison case preparation. |
| `demo/wrs_chat.py` | WRS conversation orchestration, lazy connection, retained root/tree/selections, original-file cache/library reuse, pinned snapshots and execution facts. |
| `demo/wrs_tasks.py` | Bounded composable metadata/relation plans, persisted per-target progress, explicit errors and resumable tasks. |
| `demo/library.py` | SQLite original-file catalog, checksum-verified immutable files, preview extraction, selection and persistent deletion markers. |
| `demo/wrs_oauth.py`, `demo/oauth_probe.py` | Backend OAuth session, token renewal, validated same-origin read transport and optional standalone diagnostic. |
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
ready pairs into batches scoped to exactly one parent change (`change_id`),
respecting `ImpactPolicy.max_pairs_per_batch` (6 by default) and
`ImpactPolicy.max_characters` (30k by default). Single-change scoping prevents
the cross-pair citation 422s that a mixed-change batch (e.g. ST1126 batch 3,
~11 attempts / ~357s) kept tripping; batches of one change still run in
parallel so the extra-but-smaller batches add no wall-clock.
`impact_work.scoped_impact_context` deep-copies the context to that batch's
pairs, changes, change evidence, documents, coverage and sources. Pair checks
and child cards reject citations from sibling pairs or other child versions. `llm.complete`'s
impact branch prioritizes disposition/threshold changes before stable ID ties.
Each batch is independently bound and validated, retried once for retryable
model/validation errors, and recorded with pair IDs/count, character counts,
attempts, status, failure code and elapsed milliseconds. To keep each prompt
small, `impact_work.for_model` sends the model only each source's `id`,
`document_id` and `text` (the response schema and citation binding need nothing
else), while the untrimmed scoped context remains the single source of truth for
validation and citation binding. If a multi-pair batch still exhausts its retries,
the worker fallback re-analyses each pair on its own (worker-local, in the batch
driver of `llm.py`) and keeps the validated survivors, so one genuinely failing
pair no longer pulls down its valid siblings. Validated batch answers
are saved on the conversation turn even if a later batch fails; identical
request/evidence/model identities can reuse them after scoped revalidation. The
retained pair sources are reconstructed from the same document versions on resume;
validated child sources remain mapped to their original parent-change pair, including
when a saved potential impact is revalidated across turns. When no new model check
is ready, the retained-work notice cites the saved version's original evidence.
`impact_work.apply_batch_work` records validated pair checks in the full work
ledger. The merger `impact_work._merge_impact_answers` joins pair checks, changes
and child cards; `summary` stays a string as required by `ANSWER_SCHEMA`.
The final answer is checked for source membership and incomplete-pair clearance,
not rebound to an incompatible whole-context pair schema after scoped validation.
Absent cited child rules cannot yield checked relationships. An incomplete prior
parent comparison is disclosed as an impact-scope limitation. The batches are run
**concurrently** with deterministic in-order result application: `llm.py` submits
every batch to a `ThreadPoolExecutor` bounded by `ModelConfig.parallel_batches`
(env `IMPACT_PARALLEL_BATCHES`, default 3) and applies validated results in
submission order, so overlapping model calls compress wall-clock time while
bookkeeping, order and per-batch fault isolation stay identical to the serial run.
No retrieval code changed.

Business impact output grades every downstream file with a single structured
`impact_level` enum (critical / high / medium / conditional / low / none), so
each downstream file maps to a severity, what changed, and a recommended action.
Every pair check carries `impact_level`; local validation enforces consistency —
a `checked` pair must carry a real level (never `none`), an
`insufficient_evidence` pair must be `none`, and an unknown value is rejected.
Prose severity words are normalized rather than hard-failing the batch, and the
`relationship` label remains as corroboration while the judgment lives in
`impact_level`. The renderer shows a colored tag per downstream document
(highest severity across its pairs) and sorts documents by impact level
descending.

Page-furniture / revision-stamp hunks inside a parent change are kept in the
change ledger and inventory but are **not sent to the model**: `impact_work`
flags any change whose `change_priority(change, inventory)` is `5` (its text
matches `NOISE_TOKEN_HINTS` or a revision-history pattern) at the pair level,
so its pairs carry `status="deferred"` / `reason="priority_5_noise_manual_review"`
and `model_status="not_executed"`. They remain counted in `requested_pairs` and
the ledger, and are surfaced for human review in the `deferred_noise` annex
(change id, title, category, old/new text) — never silently dropped. Genuine
changes (disposition/threshold/requirement/terminology, priority `0`–`3`) still
reach the model, and verified-ST1126 profiles (which have no priority-`5` reachable
changes) are unaffected. This sharply reduces the PDF page-stamp flood (e.g.
81440885: 121 of 131 raw changes deferred, ~130 → ~9 model-reachable) while
preserving the audit contract that every raw CHG id is represented.

`ImpactPolicy` adds a **scale-triggered depth gate** for large downstream sets.
`requested_pair_count = len(changes) × (children + unavailable)`; when it reaches
`ImpactPolicy.depth_gate_min_pairs` (default 16), changes at or above
`ImpactPolicy.min_depth_priority` (default 2) are recorded `status="skipped_for_depth"`
with `reason="shallow_depth_needs_manual_review"` and `model_status="not_executed"`
instead of being model-graded. They stay fully bookkept in the ledger and are
surfaced in the `shallow_review` annex (per change: reason plus the affected
documents from `shallow_documents`), so they are **never claimed as no-impact** —
`reconcile_batch_coverage` prevents a purely shallow pair from yielding
`no_direct_conflict_found`. Small downstream sets (below the gate) deep-grade every
ready pair for accuracy. This keeps single-request impact answers fast for the
large ST1126-style pair explosion (e.g. hundreds of child files) that previously
pushed the model request past the ~290s HTTP timeout.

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

Comparison shares the impact path's noise handling: substantive changes whose
`change_priority(change, inventory)` is `5` (page furniture / revision-stamp differs,
e.g. `Printed on:`, `Page N of M`, `Revision:`) are excluded from the interpretation
scope and collected into the report's `deferred_noise` annex (retained in the ledger,
reviewed manually, never silently dropped). `computed_changes` still reports the full
raw difference count, while `pending_ids` / `model_interpreted_ids` cover only the
model-reachable changes, so page-stamp-heavy PDFs (e.g. 81440885, where ~121 of 131
raw changes are stamp noise) finish with a direct, whole-document answer instead of an
endless "N not interpreted" continuation. Genuine priority-0..3 changes are unaffected.
The configured model timeout still applies per model call. In WRS/OAuth mode the
conversation no longer blocks on the HTTP request: `WrsConversation.ask_async`
submits the worker and returns `{accepted, job_id}` immediately; the browser
polls `GET /api/impact/jobs/<job_id>` (status `running`/`done`/`error`) until the
worker's saved session is ready. The single-worker busy guard still rejects
duplicate submissions, and finished job results are retained for
`JOB_RETENTION_SECONDS` (600s) before being pruned.

**Incremental batch streaming.** The impact driver publishes a serializable
per-batch snapshot the moment each batch's thread completes, so the server can track
analysis progress. `ModelClient.complete` attaches a per-`Future` `add_done_callback`
`publish` reducer (worker-local, read-only over the deep-copied parent context) that
invokes `ModelClient.on_batch(batch, snapshot)`. Each snapshot carries `{batch,
pair_count, status, pairs:[{pair_id, document_id, change_id, status, model_status,
impact_level, reason}], salvaged_batch}` for a completed batch, or `{batch, status:
"failed", failure_reason}` on rejection. `ChatService.on_batch` forwards to
`client.on_batch`; `WrsConversation._run_analysis` sets `service.on_batch` from the
job's `_submit(... on_batch=...)`, and `ask_async`'s inner `on_batch` writes the
snapshot into the job record's `progress` list (guarding `batches_total` and the
running completion message) under the lock. `WrsConversation.job()` returns the
accumulated `progress` plus `batches_total` in the `running` response (and an empty
guard if the future has not yet been attached).

**Front-end shows progress only; the answer is rendered once on completion.** The
poll loop reads `job.progress` only to drive a thin progress bar and an "Analyzing
downstream impact N/total batches…" line inside the thinking block, refreshed on each
2.5 s poll. No partial per-document verdicts are shown mid-run: the complete,
validated answer is rendered a single time via `renderAnswer()` after the poll sees
`status === "done"`. This gives the customer a clean final result instead of
partial-batch noise, while still signalling that work is in progress (a live ST1126-2
run showed the progress bar advancing from the first batch wave, well before the whole
~180 s analysis finished).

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

`python .\demo\app.py` builds the default case from `demo/scenario.json` (which pins
ST1126-2 AC/AD) and exact files under `test_documents/<case_dir>` and
`test_documents/<case_dir>/children`, then serves port 8765. When the document
library is present, the **CaseRouter** additionally discovers every case under
`test_documents/`, builds a lazy `CaseRegistry` over them, and lets a single
conversation switch cases: each question is resolved to a case by document number
and answered by that case's own `ChatService` (built via a shared
`per_case_service_factory`). `--build-only` creates the generated report without
serving HTTP.

```text
demo/scenario.json -> default case
  -> documents.extract
  -> analysis.build (diff + lexical candidate ledger)
  -> EvidenceIndex / optional HybridEvidenceIndex
  -> CaseRegistry (discover test_documents/*) + CaseRouter (per-request routing)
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
- `POST /api/chat` in this mode is asynchronous: it returns `{accepted, job_id}`
  and the result is fetched via `GET /api/impact/jobs/<job_id>`, so a large
  downstream analysis no longer ties up the browser on a 280s synchronous wait.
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
| Local report and browser case data | Generated, Git-ignored `demo/web/report.json`; the UI reads the in-memory case through `/api/case`, without a duplicate JavaScript export. Local historical fixture substitution requires the explicit `--historical-fixtures` flag and is labelled in the case data/UI. |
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

## Current validation and limits

Python regression tests cover extraction, WRS task execution, source binding, resumable version comparisons and scoped downstream impact. When a comparison is unfinished, its saved batches remain available but no whole-document conclusion is published. Impact batches are independently checked against child/version and both applicable parent sides; only validated pair findings survive a failed batch, and pending/deferred pairs prevent downstream clearance. Live Windchill OAuth HTTP 500 remains an upstream read failure; offline tests do not certify live access.
