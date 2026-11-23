# Windchill Chatbot – Requirements & Roadmap

> **For the coding agent:** Read this file, `demo/README.md` and `docs/ARCHITECTURE.md` (if it exists) before any work.
> The code is the source of truth. If `docs/ARCHITECTURE.md` does not exist yet, create it in Phase 0 from the current code.
> Work **one phase at a time, in order**. For each phase: inspect the code, propose a plan,
> and **wait for my confirmation before editing**. Do not start the next phase until I say so.

---

## 1. Long-term vision

The chatbot must eventually analyze **all Windchill document types** (Word, Excel, PDF, and more later)
across **many documents** and documents with **hundreds of pages**, for:

1. Document Q&A
2. Revision comparison (old vs new version of a document)
3. **Parent → child impact analysis** (main business goal): when a parent document gets a new revision,
   identify which downstream child documents / sections / rows may be affected, with evidence,
   so child owners can be notified and review them.

The output must be **relevant, evidence-based, and measurable** (we must be able to prove quality with metrics).

---

## 2. Design principles (apply to every change)

- **Limits are configuration, not architecture.** File types, size limits, document counts, top-K, etc.
  live in config, never hard-coded in routing or business logic.
- **One content-acquisition layer.** Every route that needs document content uses the same layer.
- **Pluggable extractors.** New formats are added by implementing one extractor interface,
  never by special-casing formats in routing.
- **Citable blocks.** Every extractor outputs blocks with location metadata
  (document number, version, section / sheet / row / page, block ID) so all answers can cite evidence.
- **Storage behind an interface.** Callers never write SQL directly; storage is swappable.
- **Clear failure reasons.** When something is unsupported, say the real reason
  (format, size, permission, missing revision) instead of a generic refusal.
- **Context continuity.** Verified evidence from earlier turns must be available to later turns;
  follow-ups must not contradict already-verified results.
- **Parent change detection stays deterministic.** Use diffing to find changes; the LLM interprets
  and classifies them, it does not "search" for them.
- **Read-only toward Windchill.** Never modify, publish, or approve Windchill data.
- **No secrets in code or in the repo.** Use `.env` (git-ignored).
- **Keep existing tests passing.** Add tests for every new behavior.
- **Update `docs/ARCHITECTURE.md` and `demo/README.md`** at the end of each phase.

---

## 3. Known problems to fix

| # | Problem | Observed example |
|---|---|---|
| P1 | Limitations are hard-coded in routing/logic | Word-only, single-document content paths |
| P2 | Acquisition supports DOC/DOCX only | Real Windchill documents are a mix of **Excel, PDF and Word** (confirmed). Downstream FMEA docs of 81440885 J.3 cannot be read |
| P3 | Multi-document content requests are rejected | "Can these 3 files be downloaded and what does each say?" was routed to `tool_task`, which only supports metadata/relations |
| P4 | Follow-up turns lose context | Bot later said it could not confirm the downstream relation / metadata it had verified in previous turns |
| P5 | Documents are downloaded on every question | No persistent local store of extracted blocks and embeddings |
| P6 | Retrieval is flat paragraph-level | No section/row awareness, no hierarchical retrieval, no reranker; untested on hundreds of pages |
| P7 | Quality is not measurable | Only 5 developer smoke cases; no repeatable evaluation |

---

## 4. Phases

### Phase 0 – Extensibility review (design only, no code)

- List every hard-coded limitation and where it lives.
- Propose the target architecture covering sections 2 and 3: acquisition layer, extractor interface,
  shared evidence store across turns, storage interface, and how all routes reuse them.
- Propose small, testable migration steps and their dependencies.
- Write the review to `docs/PHASE0_REVIEW.md`.
- Create `docs/ARCHITECTURE.md` describing the **current** system (modules, routes, data flow, limits), based on the code.

**Done when:** I have reviewed and confirmed the design.

### Phase 1 – Core refactor (fixes P1, P3, P4)

- Introduce the unified content-acquisition layer and the extractor interface; move the existing
  DOC/DOCX logic behind it.
- Multi-document content requests (e.g. "summarize each of these 3 documents") acquire content
  per document, bounded by a configurable max document count.
- Shared evidence store: verified metadata, relations, and content evidence from earlier turns are
  passed to follow-up turns (including the conversation route).
- Unsupported cases return the real reason.

**Done when:** existing tests pass; asking for the content of several downstream documents works;
follow-up questions no longer contradict earlier verified results.

### Phase 2 – Multi-format extraction (fixes P2)

Real documents are confirmed to include **Excel, PDF and Word**, so all three must be first-class.
Detect the actual format of each document's primary content before extraction; do not assume Word.

- **XLSX extractor:** blocks per sheet / row (or logical row groups), keeping header context
  (column names) in each block so rows are understandable on their own. Must handle FMEA-style tables.
- **PDF extractor:** blocks per page / paragraph, with page numbers.
- Revision comparison and impact analysis must work with these formats (row-level diff for Excel).
- Configurable size limits per format.

- Cross-format impact analysis must work (e.g. Word or PDF parent → Excel child).
- Scanned/image-only PDFs: report clearly that no text layer exists (OCR is out of scope for now).

**Done when:** at least one real Excel, one PDF and one Word document can each be read, summarized
with citations, and used in impact analysis – including the 3 downstream FMEA documents of 81440885 J.3
(D2000050524 A.5, D2000050811 A.4, D0000463883 B.9).

### Phase 3 – Persistent local store (fixes P5)

- Define storage interfaces (e.g. `DocumentStore`, `VectorStore`).
- Implement them with **SQLite now** (embeddings may be stored as BLOBs and searched with numpy).
- Design so a **PostgreSQL + pgvector** implementation can be added later **without changing callers**
  (PostgreSQL is not available yet – do not depend on it).
- Ingest once: download → extract → chunk → embed → store, keyed by document number + version.
  Re-use stored data on later questions; re-ingest only when the version changes.

**Done when:** asking about the same document version twice does not download or re-embed it.

### Phase 4 – Evaluation harness (fixes P7)

- Eval case format (JSON or YAML): parent document + versions, parent change (text or change ID),
  child document, expected relevant child block IDs / sections / rows, and optionally expected impact label.
- Migrate the existing 5 smoke cases into this format.
- Script that runs lexical-only, semantic-only, and hybrid retrieval (and later reranked retrieval)
  and reports **Recall@1/3/5/10, MRR**, false positives, and per-case misses.
- Results saved to timestamped files so runs can be compared.
- New cases can be added without code changes (cases will be labeled with a business user).
- Add an "Evaluation" section to `demo/README.md`.

**Done when:** one command produces a baseline report for the current retrieval.

### Phase 5 – Large-document RAG (fixes P6)

Implement **one improvement at a time** and compare each against the baseline with the harness:

1. **Structure-aware chunking:** section/heading tree for Word/PDF, sheet/row for Excel.
2. **Contextual headers:** prefix each chunk with `document > section path` (or `sheet > columns`) before embedding.
3. **Section-aware parent diff:** align old/new versions by section first, then diff inside sections;
   skip unchanged sections (e.g. by hash) so hundreds of pages stay fast.
4. **Hierarchical retrieval:** retrieve candidate sections first, then blocks inside them;
   return the surrounding section as context (small-to-big).
5. **Reranker:** rerank the hybrid top 30–50 candidates down to top N.
6. **Pre-filtering children:** use Windchill relations and explicit references / key entities
   (numbers, part numbers, requirement IDs) before semantic retrieval.

Also record runtime and token usage on large documents.

**Done when:** each improvement has before/after metrics, and the pipeline runs on a document with hundreds of pages.

### Phase 6 – Output relevance

- Structured impact types: `conflict / needs update / reference only / no impact / insufficient evidence`.
- Ranked results (High / Medium / Low) combining retrieval score, explicit references, entity matches,
  and LLM severity; show High by default, others collapsed.
- Each impact card shows: child document → section/page/row → parent change → impact type → reason → evidence from both sides.
- A coverage note: how many children/sections were checked and where evidence was insufficient.
- Optional self-verification step: check that each conclusion is supported by the cited text.

**Done when:** impact output on real documents is ranked, cited, and states its coverage.

---

## 5. Out of scope for now (do not implement unless I ask)

- Switching to PostgreSQL + pgvector (only keep the interface ready)
- Relationship sync (event-driven or scheduled)
- BOM expansion and "Described By" documents
- Any write action to Windchill

---

## 6. Working rules for the agent

1. One phase at a time; propose a plan first and wait for confirmation.
2. Keep changes small and testable; do not refactor unrelated code.
3. Git: work on a feature branch per phase (e.g. `feature/phase1-refactor`); I merge into `main` and tag stable versions.
   `main` must always be demo-ready.
4. Run the tests before saying a phase is done, and report what was tested.
5. At the end of each phase, update `docs/ARCHITECTURE.md`, `demo/README.md`, and the progress log below.
6. If something in this file is unclear or conflicts with the code, ask instead of guessing.

---

## 7. Progress log

### Current status (2026-11-19)

Phases 0–4 implemented; Phase 5 diagnostic and task scaffolding implemented. Historical phase-by-phase notes were removed from this working roadmap; Git history retains them. Current regression results and remaining live-validation limits are in [demo/README.md](demo/README.md).

81440885's saved H.3 → J.3 comparison has 131 computed differences, 6 interpreted and 124 pending; older saved progress lacked can_continue. The UI now offers continuation for pending legacy batches. Multi-batch impact analysis retains only validated results after individual batch failure and labels the assessment partial. Tests for comparison, evidence binding and partial impact remain necessary; obsolete progress assertions were updated, not deleted wholesale. The complete offline suite passed **565/565** tests; the 73 focused comparison/impact tests also passed. Earlier full-suite Windows temporary-file permission failure passed on rerun. A fresh live 81440885 comparison and 81457273 downstream impact acceptance are still required; upstream OAuth HTTP 500 cannot be resolved by offline checks.

### 81457273 comparison-side validation (2026-11-19)

A saved AA.5 → AB.3 comparison failed after a successful, schema-valid whole-document model response because a separate 60-word-per-side validator contradicted the prompt and 1,000-character response schema. Removed that redundant word cap; schema length, complete change coverage, category separation and old/new source binding remain enforced. **108 focused chat/comparison tests passed**. After Windchill sign-in, live re-analysis on the restarted port-8501 service succeeded: AA.5 → AB.3, 23/23 changes interpreted, 0 pending, `whole_compact` complete. The browser renders the full comparison and all 23 original differences. This verifies the request path and structural evidence checks, not business accuracy.


### Open Layout retargeting + M/AV relabeling (2026-11-19)

Legacy flat `parent_document` / `child_document` folders were removed. The repository now resolves sources
from `test_documents/<case_dir>` (parents) and `test_documents/<case_dir>/children` (children), keyed by the
`case_dir` field added to [demo/scenario.json](demo/scenario.json). Code paths updated in
[analysis.py](demo/analysis.py), [app.py](demo/app.py), [fixture_case.py](demo/fixture_case.py); the legacy
WRS bridge paths and historical `cases/<id>/` bookkeeping were intentionally left under `root/parent_document` /
`child_document` because WRS downloads into temp dirs and bypasses folder resolution via `extracted=`.

QPR00029 M / RQIDC001 AV are the same documents as the re-uploaded QPR00029 N / RQIDC001 AY: only the revision
labels changed in Windchill. Fixtures, scenario versions and test expectations now use M and AV. Note one genuine
content finding: the downloaded RQIDC001 AV text says all DA are temporary with a 90-day PCA / 60-day ECN maximum
life and has no "365 days" clause, whereas the frozen AY extraction said "extended up to 365 days". Per decision,
the real AV content (90/60-day rule, ECN) is authoritative and test expectations were updated accordingly; the
N/AY texts remain only in the opt-in `--historical-fixtures` fallback.

Full offline suite passes **561/561** (test_chat.py now 82/82 after relabeling). `test_documents/` holds the 24
authentic originals (left uncommitted); `demo/peizhi.json` local provider config left uncommitted.


### Decouple parent version literals from chat.py (2026-11-20)

[chat.py](demo/chat.py) no longer hardcodes the ST1126-2 parent revisions AC / AD. The
`mentioned()` guard now derives `known_revisions` and `rev_old` / `rev_new` from the actual
`parents["old"]` / `parents["new"]` `id` suffixes, so any case with letter-revision parents is
handled by the same code and the fallback error message is generic. Full offline suite passes
**561/561** after the change.

### Reduce PDF page-stamp flood in impact analysis; defer noise for manual review (2026-11-20)

Two changes focused on the four test documents (st1126-2, 81440885, 81453343, 81457273):

- **Fixed approval over-classification root cause** in `analysis._approval_revision_change()`:
  the greedy role regex `\b(?:Engineering|Process|PDG|Quality|QA)\s+\w+\b` matched `Process No:` /
  `Process Title:` on every PDF page header, driving ~126 false `approval` changes on 81440885.
  It now requires an actual role word after the department.
- **`impact_work` defers page-furniture / revision-stamp changes away from the model** instead of
  dropping them: any change with `change_priority(change, inventory) == 5` (text matches
  `NOISE_TOKEN_HINTS` or a revision-history pattern) gets its pairs marked
  `status="deferred"` / `reason="priority_5_noise_manual_review"` (`model_status="not_executed"`)
  and is surfaced for human review in a new `deferred_noise` annex. Every raw CHG id stays in the
  ledger and `requested_pairs`; nothing is silently deleted. Genuine changes (priority `0`–`3`)
  still reach the model.

Demonstrated effect on the real PDFs (generic comparison profile): 81440885 130 → ~10 model-reachable
(120 deferred), 81453343 48 → ~18, 81457273 23 → ~14. ST1126-2 (verified profile) has **no**
priority-5 reachable changes, so its genuine `uncertain` location differences still reach the model
unchanged.

Design note: a blanket "drop all priority-5" would have wrongly discarded 81440885's genuine Revision
History change (CHG-02) and a "drop no-technical-unit" rule would have removed ST1126's real location
additions — both are preserved and flagged instead. Full offline suite passes **562/562** (added
`test_priority5_furniture_changes_are_deferred_for_manual_review_not_modeled`).

### Library-driven case redesign, Phase A/B: discovery + dynamic routing (2026-11-20)

The preset `scenario.json` mechanism is being replaced with a **document-driven** chatbot: the
document library (`test_documents/<case_dir>/`) is the full candidate pool and each chat question
dynamically resolves which case/document is in scope, so a single conversation can freely switch
cases instead of being bound to one scenario.

**Phase A — library discovery** ([library_discovery.py](demo/library_discovery.py),
[test_library_discovery.py](demo/test_library_discovery.py)): scans each `test_documents/<case_dir>`
to discover parent versions + children, derives a scenario via `to_scenario()` (auto-detects the
`verified_st1126_ac_ad` profile for ST1126 AC/AD and `generic` otherwise, plus `version_source` /
`relationship_source` metadata), and orders versions with a letter-dominant `version_key()`
(`A=1..Z=26`; a numeric `.N` suffix is only a minor tie-break and never a dominant factor).

**Phase B — registry + per-request routing** ([case_registry.py](demo/case_registry.py),
[case_router.py](demo/case_router.py) and their tests):
- `CaseRegistry` owns every discovered case, lazily builds + caches each case's `analysis.build()`
  payload on first use, and resolves "which case does this question reference" by matching
  document numbers across all cases. Unambiguous matches win; a number shared by several cases
  returns the current/active case to avoid silent misrouting.
- `CaseRouter` wraps a flat, case-agnostic session store so one conversation can switch cases:
  each `ask()` resolves the target case, lazily loads/builds that case's `ChatService` via a
  `per_case_service_factory` (sharing the model client, vector store, and policies per state_dir),
  and records the per-turn `case_id` into the stored history.
- [app.py](demo/app.py) now builds the router for the default local-file mode and routes
  `/api/sessions`, `/api/chat` and `/api/case` through it when discovery is available, relaxing the
  old hard 409 "source snapshot changed" guard. Without discovery the handler keeps its previous
  single-case behavior unchanged.

Per-turn `case_id` was added to [chat.py](demo/chat.py) `ChatService.ask` so the history records
which case each question was answered under. **Full offline suite passes 589/589** (562 prior +
8 registry, 10 router, 9 library-discovery tests). `test_documents/` authentic originals remain
uncommitted. Scenario file itself is still present for backward compatibility and will be removed
when API backfill + cleanup lands (next phase).


### Structured impact levels for downstream documents (2026-11-20)

Business asked for a severity grading per downstream file (critical / high /
medium / conditional / low / none) alongside what changed and a recommended
action, instead of prose-only severity labels that were previously suppressed.

- [impact_work.py](demo/impact_work.py): `_check_schema` now requires a
  structured `impact_level` enum on every pair check, and `_validate_pair_check`
  enforces consistency: a `checked` pair must carry a real level (never `none`),
  an `insufficient_evidence` pair must be `none`, and an unknown value is
  rejected. `_neutralize_unsupported_severity` no longer hard-rejects prose
  Critical/High wording; it normalizes redundant prose but never touches the
  `impact_level` enum itself, and `bind_checks` records a validation warning
  instead of failing the whole batch. `relationship` remains in the schema as a
  corroborating label; the impact judgment now lives primarily in `impact_level`.
- [llm.py](demo/llm.py): the impact prompt now instructs the model to populate
  `impact_level` and to assign severity only through that field, never in prose.
- [web/app.js](demo/web/app.js): each downstream document renders a colored
  `impact-level-tag` (highest severity across its pairs), and docs sort by level
  descending so the highest-impact files appear first. [web/style.css](demo/web/style.css)
  adds the six severity colors.
- Tests updated (synthetic pair checks carry `impact_level`) plus new assertions
  for level/status consistency. Full offline suite passes 589/589.

### Scale-triggered depth gate for large downstream impact sets (2026-11-20)

A live ST1126-2 AC → AD question waited on `azure/gpt-6-luna` for 200+ seconds and
hit the ~290s browser `/api/chat` timeout. Root cause: impact pairs =
`changes × children`, and every priority-`0`–`4` pair was model-graded serially
within one request (default 2 pairs/batch, 30k chars). For large downstream sets
this exploded past the model's 100s single-call and the request's 290s ceiling.

Fix: a **scale-triggered depth gate** in [impact_work.py](demo/impact_work.py).
`requested_pair_count = len(changes) × (children + unavailable)`; when it reaches
`ImpactPolicy.depth_gate_min_pairs` (default 16), changes at or above
`ImpactPolicy.min_depth_priority` (default 2) are recorded `skipped_for_depth` /
`shallow_depth_needs_manual_review` and are **not model-graded**. They stay fully
bookkept in the ledger and are surfaced in the `shallow_review` annex (per-change
reason plus affected documents from `shallow_documents`), so a shallow pair is
never claimed as `no_direct_conflict_found` (`reconcile_batch_coverage` includes
`skipped_for_depth` as incomplete). Below the gate every requested pair is deep
model-graded. Frontend (`web/app.js`) detects shallow-only sets, shows a
`shallowNote`, and renders the manual-review annex.

- New test `test_scale_depth_gate_keeps_small_set_deep_and_large_set_shallow`
  in [test_impact_work.py](demo/test_impact_work.py): default gate inactive for a
  small set (all ready), and `depth_gate_min_pairs=2` correctly makes the set
  shallow with a populated annex. Full offline suite passes 590/590. Version
  comparison code was not modified.

### Comparison path defers page-furniture priority-5 changes for a direct answer (2026-11-20)

Live reports on the two large unverified PDFs (81440885 H.3?J.3 and 81453343) kept returning
"18 substantive differences interpreted; 112 not interpreted" / "13 interpreted; 35 not
interpreted" followed by a "Continue comparison" prompt instead of a whole-document answer. The
root cause: the comparison/summary path ran the model over **every** `kind == "substantive"` change,
including the 120+ near-identical per-page print/stamp blocks. The impact path already deferred
`change_priority == 5` page furniture away from the model; the comparison path did not.

- [comparison_work.py](demo/comparison_work.py): `interpret()` now computes
  `change_priority(change, inventory) == 5` for substantive changes and **defers** those page
  furniture / revision-stamp differs into a `deferred_noise` annex (kept in the ledger, never sent
  to the model for interpretation), mirroring `impact_work`. Genuine priority-0..3 changes still
  run through batching / whole-compact / synthesis exactly as before. The report gains a
  `deferred_noise` list and the answer gains a limitation note counting deferred differences, and
  `computed_changes` still reports the full raw difference count.
- Net effect: 81440885-type PDFs complete in one pass over only the ~10 real content changes and
  issue a direct answer instead of an endless continuation; genuine revision-history content
  (e.g. 81440885 CHG-02) is preserved in the deferred annex for manual review, never dropped.
- ST1126-2 (verified profile) has no priority-5 reachable changes, so its genuine `uncertain`
  location differences are unaffected.
- Added `test_revision_stamp_is_deferred_and_technical_change_is_interpreted_directly` (replaces
  the old "cover change stays pending" expectation, which encoded the pre-deferral behavior). Full
  offline suite passes 589/589.

### Stage 1: concurrent impact batches (2026-11-20)

The multi-batch downstream-analysis model loop that actually runs (the one inside
ModelClient in [llm.py](demo/llm.py), reached via the conversation path) executed every
scoped batch serially, so total analysis time was batches x per-batch latency, routinely
pushing single impact requests toward the browser/server timeouts. It now submits all
batches to a ThreadPoolExecutor bounded by `ModelConfig.parallel_batches` (env
`IMPACT_PARALLEL_BATCHES`, default 3) and applies validated results deterministically in
submission order; per-batch retry, the citation-correction pass, `finish()`/`apply_batch_work`
and partial-answer fault isolation are preserved. `impact_work.run_impact_batches` is a
separate, currently-unused driver and was not changed. Version-comparison code
([comparison_work.py](demo/comparison_work.py)) is untouched. Added a concurrency test in
[test_impact_work.py](demo/test_impact_work.py) asserting overlapping calls (peak > 1),
every ready pair graded exactly once, and submission-order batch records. Committed as
d842250. Full offline suite passes 591/591.

### Stage 2: async downstream-analysis jobs (2026-11-20)

For the conversational WRS/OAuth mode (the port-8501 path used in production), the real
remaining wait was the synchronous `WrsConversation.ask` `future.result(timeout=280)`
server gate hit before the browser timeout. Stage 2 decouples that wait:

- [wrs_chat.py](demo/wrs_chat.py): refactored `ask` into a shared `_submit` helper; the
  synchronous `ask` (used by tests and non-conversational callers) keeps returning the
  session, while new `WrsConversation.ask_async` returns `{accepted, job_id}` **immediately**
  and `WrsConversation.job(job_id)` returns `running` / `done`(with the saved session) /
  `error`. The single-worker busy guard still rejects duplicate submissions; finished job
  results are retained for `JOB_RETENTION_SECONDS` (600s) then pruned.
- [app.py](demo/app.py): routes `GET /api/impact/jobs/<id>` to `conversation.job`, and the
  WRS `POST /api/chat` now calls `ask_async` (returns `{accepted, job_id}`).
- [web/app.js](demo/web/app.js): when `/api/chat` returns an accepted job, the frontend
  polls `GET /api/impact/jobs/<id>` every 2.5s (showing the live worker message in the
  thinking line) until `done`, then renders the returned session; a job `error` flows into
  the existing error-turn handling. No timeout relaxation was needed because the request
  returns immediately and polling uses a short timeout.
- Version-comparison code is unchanged. Tests in [test_wrs_chat.py](demo/test_wrs_chat.py)
  cover: submit-failure clears busy, invalid continue_turn rejected pre-submit, unknown
  job is 404, accepted-then-completed returns the full session (and clears busy), duplicate
  submit rejected while running, and a failed job reports `error` without crashing. The
  Playwright browser UI test (three turns + API sources) exercises the real polling path.
  Full offline suite passes 600/600.

### Stage 3: shrink the impact evidence bundle and salvage failing batches (2026-11-22)

A fresh ST1126-2 AC → AD impact run completed in ~217 s (was 516.9 s and failed with
"too many items at answer.citations" before the earlier citation-cap fix), but two of
nine concurrent batches still failed on model hallucinations and every batch shipped a
~150 KB evidence payload. Two targeted fixes:

- **[impact_work.py](demo/impact_work.py) — `for_model` slims `sources` for the model
  prompt.** Per-source metadata (`provenance`, `location_metadata`, `sha256`, `anchor`,
  `location`, `role`, `filename`) outweighed the actual text (~280 KB metadata vs ~32 KB
  text), and the response schema / citation binding only need a source's `id`,
  `document_id` and `text`. `for_model` now sends only those three fields to the model,
  cutting each batch's evidence bundle from ~150 KB to ~26–61 KB (~65% smaller) in the
  live ST1126-2 run. Validation and citation binding still run against the untrimmed
  scoped context; only the prompt payload is slimmer.
- **[llm.py](demo/llm.py) — single-pair salvage fallback in the batch driver.** When a
  multi-pair batch still exhausts its retries and fails, the worker re-analyses each
  pair on its own (worker-local; it never mutates the shared context) and returns the
  validated survivors. A genuinely hallucinating pair is confined instead of pulling
  down several valid siblings.

Live ST1126-2 fresh runs after the fix: **9/9 batches complete (0 failed) on two
consecutive runs** (217 s and 181 s), reproducible `10404100_V.4` → `review_required`,
evidence bundle ~65% smaller, and no "too many items" hard failure. Residual `2
response_invalid` pairs (best run had 0) are honest partial coverage flagged in
`limitations`, not a batch failure. Generation is still dominated by model reasoning
latency on `azure/gpt-6-luna`; the A/B work made the outcome reliable rather than
chip-away the model's ~180 s inference floor. Added tests
(`test_model_scope_slimes_sources…`, `test_multi_pair_batch_failure_salvages_valid_single_pairs`)
and run the full offline suite: 600/600.

### Stage 4: incremental impact-batch streaming (2026-11-22)

Goal: eliminate the "empty 2-minute wait" ? customers should see per-document verdicts
as each impact batch finishes, not a blank spinner until the whole ~180 s analysis
returns. The impact driver already ran batches concurrently in a
`ThreadPoolExecutor`; the change surfaces each completed batch to the browser during
the poll instead of blocking until all batches finish.

- **[llm.py](demo/llm.py) ? per-batch publish callback.** Each batch `Future` gets an
  `add_done_callback(publish)` that builds a read-only, JSON-serializable snapshot
  `{batch, pair_count, status, pairs:[{pair_id, document_id, change_id, status,
  model_status, impact_level, reason}], salvaged_batch}` (or `{batch, status:
  "failed", failure_reason}`) and hands it to `ModelClient.on_batch` (a new instance
  attribute, `None` by default). The reducer only reads the worker's local future
  result, so it never races sibling workers on the shared parent context.
- **[chat.py](demo/chat.py) ? forward the callback.** `ChatService.on_batch`
  (instance attribute) is assigned onto `client.on_batch` before the `complete` call
  in the impact branch, so the service layer can drive streaming from above without
  changing `ask()`/`complete()` signatures (which would break dozens of mock-based
  tests).
- **[wrs_chat.py](demo/wrs_chat.py) ? job progress for the poll.** `ask_async` creates
  the job record with an empty `future`, attaches the worker via `_submit(...,
  on_batch=on_batch)`, then stores the returned future back under the lock. The inner
  `on_batch` folds each snapshot into `job["progress"]`, hoists `batches_total`, and
  updates the running message. `job()` returns `{progress, batches_total}` in the
  `running` response (with an empty-progress guard for the pre-attach window) instead
  of only a message, so the poll can render partial results.
- **[web/app.js](demo/web/app.js) + [style.css](demo/web/style.css) ? progress only,
  final answer on completion.** During analysis the `#live-impact-progress` block shows
  only a thin progress bar and "Analyzing downstream impact N/total batches?". No
  per-document verdict chips are shown mid-run: the complete, validated answer is
  rendered once via `renderAnswer()` after the poll sees `status === "done"`, so the
  customer gets a clean final result rather than partial-batch noise. Text is English
  to satisfy the `test_application_chrome_is_english` contract. Frontend only reads
  the poll JSON; no RAG / retrieval logic changed.

**Live validation (4 files, real Windchill + `azure/gpt-6-luna`):**

| File | Result | Streaming |
|------|--------|-----------|
| st1126-2 | done, 9/9 batches completed, 0 failed | yes ? 1/9 at ~85 s, 2/9 ~88 s, 3/9 ~94 s, ... done ~185 s |
| 81457273 | done, 8/8 batches completed, 0 failed | yes ? 1/8 at ~99 s, content streams to ~195 s |
| 81440885 | done, batches completed incrementally | yes ? batches streamed at ~175-181 s |
| 81453343 | done (job) but turn errored | ? |

`81453343` failed with the pre-existing `Unsupported retained format for structural
mapping` (a `structure.build_structure` 422 raised when a downstream document is not
`.docx/.doc/.xlsx/.pdf`), not a streaming defect, and once with a Windchill OAuth 401
token expiry mid-session (resolved by re-sign-in; the run then errored on the format
limitation). Both are upstream/data constraints outside this change.

Added
[test_impact_work.py](demo/test_impact_work.py)::`test_streaming_on_batch_publishes_each_completed_batch_snapshot`
which drives the real `complete` batch driver through `service.on_batch` and asserts
one snapshot per ready pair, in batch order, each with the UI-facing fields. Full
offline suite passes **601/601** (the two Chromium browser tests and one storage test
can intermittently fail under heavy suite load on Windows file-locking; all pass in
isolation and in a clean run).

### Single-change impact batching + embedding prefilter ruling (2026-11-22)

**Embedding / lexical prefilter ruled out (data-backed).** The user asked whether
local embeddings could safely drop the >90% of impact calls that return
`insufficient_evidence` ("none"). An offline experiment against the real ST1126
baseline restored each child's evidence from the library by reference and compared
change-technical-unit text vs child evidence for the 46 model-judged `none` pairs
and the 3 `checked` pairs. The two classes are inseparable: `none` token-Jaccard
ranges 0.030-0.143 (mean 0.068) and `checked` 0.084-0.097, fully inside the `none`
range; containment for `checked` (0.160-0.250) is *below* the `none` mean (0.271).
Because every `none` pair shares real tokens (retrieval only feeds relevant blocks)
and embedding cosine similarity is a superset of lexical overlap, no threshold can
separate them. A "semantically irrelevant" prefilter is not safe; `none` is a
genuine semantic judgment required for correctness, not waste.

**Root cause of the ~357s batch-3 stall (also in this log).** ST1126's 9 batches ran
8-way concurrent; 8 completed in one attempt (~60s each). Batch 3 alone cost 357s /
11 attempts: a 6-pair batch mixing parent changes CHG-14 + CHG-15 across 5 documents
(~30k chars, the largest batch) kept tripping cross-pair citation 422s, forcing
repeated full-batch regeneration then per-pair salvage.

**Fix: single-change batch grouping.** [impact_work.py](demo/impact_work.py) now
scopes each batch to exactly one `change_id` (sorted by change priority, then change,
then document). Mixing parent changes multiplies the parent-diff context and makes
cross-pair citation ambiguity far more likely; isolating each change removes the
root cause of the retry/salvage spiral. Batches of the same change still run in
parallel, so more-but-smaller batches add no wall-clock. Added
[test_impact_work.py](demo/test_impact_work.py)::`test_batch_never_mixes_parent_changes`
to lock this in. Full suite **602/602** passes.

**Loading evaluation (no global change).** Under single-change grouping the char
budget (`max_characters=30000`), not `max_pairs_per_batch`, is the binding
constraint: 7-pair changes split into 2 batches (6+1). Raising `max_pairs` to 8 cuts
14->11 calls (~21%) but changes the global default and several suite expectations;
left as an opt-in policy knob for 7-pair-per-change cases rather than a default
change.

