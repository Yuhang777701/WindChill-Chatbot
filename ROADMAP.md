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

### 2026-11-19 — 81457273 downstream impact source-scope diagnosis (offline)

The saved 81457273/D0000398107 E.10 impact turn failed with “unavailable source.”
Its first batch had three pairs and succeeded on a second model call; the second
batch failed twice after generating structured responses. The rejected responses
were not retained, so the exact offending source ID cannot be recovered. A
reproducible context defect was confirmed: `scoped_impact_context` limited pairs
and sources but still supplied changes and pair evidence for other batches,
allowing the model to choose out-of-batch changes while the validator saw only
this batch's sources. An existing test also exposed the missing two-pair cap.

Scoped generation now limits changes, pair evidence, child documents and coverage
along with sources, and batches contain at most two pairs. Validation rejects
sibling child citations in pair checks and cross-version citations on child cards;
it no longer silently rewrites unsupported clearance or severity conclusions.
**565/565 Python tests pass** after the change. No new live Windchill/model impact
result was produced; success of all direct downstream children remains unverified.

### Comparison strategy redesign: complete coverage before a document-level answer

The 2 interpreted / 21 pending message was accurate for the first request but
misleading as the headline answer: a single short first batch is not the main
comparison of two full revisions. The UI now displays only progress plus the
original computed diff while any substantive changes remain uninterpreted. The
backend saves and revalidates bounded batch explanations, but returns no batch
claims as the public document-level answer. After all batches pass, a separate
bounded model synthesis groups validated themes; the server binds both original
version sources and validates every substantive change ID exactly once, category
boundaries and citation membership. Synthesis failure leaves prior work reusable
but blocks the final conclusion; one retry is allowed. The browser chains each
single-batch request and the final synthesis, with pause/resume controls, avoiding
one large HTTP request. Raw differences (including uncertain/secondary entries)
remain available and are not equated with distinct business requirements.

Offline 23-change regression requires 12 interpretation requests **plus one
synthesis request**, rather than treating 2/23 as a complete comparison. No live
comparison or service restart was performed; real `81457273` results remain to
be verified. Final offline gate: **559/559 Python tests**, including **24/24**
focused comparison tests. The Node-based frontend regression script could not
run because Node is not installed; browser-isolated rendering checked progress,
synthesis gating and completed-answer display. No live content or final
`81457273` business interpretation has been verified.

### Whole-comparison-first correction (offline follow-up)

The saved `81457273 AA.5 → AB.3` ledger proves the issue was not an infinite loop:
23/23 computed substantive changes had been interpreted across five batches
(2, 3, 7, 6, 5). The final synthesis failed validation twice because its
before/after explanation exceeded an independent **60-word** limit; the result
could never become complete. Each continuation also appended another question
and answer, making progress appear as repeated, unfinished conversations.

Comparison now sends one bounded, original-diff-based whole-document model packet
first, containing exact changed spans and limited nearby context for every
substantive ID. Server-side old/new source binding and complete ID/category
validation remain mandatory. If the packet exceeds 45,000 characters, 40
substantive changes or six categories, the existing bounded fallback groups by
category and performs final synthesis. The redundant 60-word rejection is removed
(1,000-character response schema limit retained). Fallback continuation updates
one saved comparison turn instead of appending repeated user questions. From the
saved real snapshot, the new one-request packet measured **39,903 characters**
for all 23 changes; this measurement involved **no model or Windchill request**.

Final offline validation: **561/561 Python tests passed**, including a one-call
23-change coverage test, a compact-over-budget fallback check, and in-place
continuation. No live model comparison was run and the current OAuth server was
not restarted; the new code takes effect only after a later restart. Numeric
thresholds, table context, and final interpretation quality on the real revisions
remain unverified. Node frontend tests remain unavailable without Node.

### Whole-comparison coverage correction (offline follow-up)

A subsequent real `81457273 AA.5 → AB.3` whole-comparison request reached
Windchill acquisition and model output, but was rejected because the answer
assigned only five of the 23 substantive change IDs. The compact request fitting
within budget did **not** guarantee model coverage. The whole-request transport
now uses an existing structured schema with every substantive CHG ID as a
required `coverage` property, converting model-selected theme indices back to
source-bound groups. If the model still omits an assignment, the server requests
at most one complete replacement with the specific validation error; repeated
omission blocks publication. The outdated 60-word prompt limit was also removed
to align with the actual 1,000-character response schema. Offline regression
simulates a five-of-23 initial response, a complete correction, and persistent
failure. Final offline suite: **563/563 Python tests passed**. No further live
comparison was run or OAuth server restarted.

### Impact pair ordering, recovery and evidence guards (offline follow-up)

- Stable processing priority uses the existing change inventory's disposition/
  threshold classification, then change/document/pair ID; this is not an inferred
  business severity. Batch runs record pair IDs/count, pair and evidence characters,
  attempts, elapsed milliseconds, status and failure code on saved turns.
- Each batch undergoes pair binding and answer validation before its result is
  retained. Retryable failures get one repeat of the failed batch only. On a later
  identical request with unchanged evidence/model identity, saved validated batches
  are revalidated and reused; no completed batch needs to be regenerated.
  A failed turn does not present partial assessments as a complete answer.
- Merged `summary` is a schema-valid string, not an array. Missing cited child
  rules require `insufficient_evidence`; unsupported Critical/High severity labels
  are rejected. Port-bind errors distinguish existing instances; failed worker
  submission releases busy, but a 280s HTTP timeout leaves an active worker busy.
- Offline Python suite: **553/553 passed** (`unittest discover -p 'test_*.py'`,
  `demo/`, 2026-11-18). Focused tests also cover retry/resume and validated
  merged answer shape. `demo/test.txt` lists four case IDs, not executable offline
  integration fixtures for all four; no new live request or server restart was
  performed. End-to-end quality for those four cases and the 280s live limit
  remain unverified; do not infer final downstream dispositions from this run.
  The separate `demo/test_impact_report.cjs` frontend test could not run because
  Node.js is unavailable in this environment (not installed as a project dependency).

### Impact generation batching (full-workflow fix) — 81457273 downstream step

The downstream `document_impact` step worked for small documents (ST1126-2) but
timed out on 81457273 (SLIDER PHOTO INSPECTION) when its joint context was sent
in one call. Root cause: `ImpactPolicy.max_characters` (35k) caps per-pair
selection but is not a global generation budget; all 18 ready pairs / 396
sources / ~114,622 chars of context were batched into a single model call,
exceeding the 100s model timeout (measured ~135s).

Fix — character-budgeted impact batching mirroring the comparison pattern:
- `impact_work.impact_batches(context, policy)` partitions ready pairs by summed
  `budget.pair_characters` into batches of at most `max_characters` (35k),
  handling an oversized single pair when a pair alone exceeds the budget.
- `impact_work.scoped_impact_context(context, pair_ids)` returns a deep-copied
  context limited to one batch's pairs plus their sources and `document_id`s, so
  each batch's schema + prompt only see that batch.
- `llm.complete()` (impact branch) loops over batches, generating each via
  `_completion`, then `impact_work._merge_impact_answers(primary, extra)` unions
  `pair_checks`, merges `parent_changes`/`documents` (deduped by change/document
  id) and concatenates list fields.
- A historical live run proved batching fires, but crashed with
  `TypeError: can only concatenate str (not "list") to str` during merging.
  `_merge_impact_answers` now preserves `summary` as the string required by
  `ANSWER_SCHEMA`, joining batch summaries with newlines. List fields are
  independently normalized. Regression tests cover this and full answer shape.
- `bind_checks` still validates the merged full answer against the full context
  via the compact shared schema, preserving all citation/binding enforcement.

Historical validation: **546/546** at the time of that earlier run. The
subsequent batch-resume/guard changes were validated separately below. No
RAG/retrieval logic changed.

Remaining limitation (documented, out of scope this pass): the live end-to-end
impact turn for 81457273 could not be confirmed. The batched impact turn is
correct under unit/regression evidence, but the full live run (retrieval +
multiple model calls + binding) can exceed the 280s `/api/chat` cap
(`wrs_chat.ask` uses `future.result(timeout=280)`, surfacing as HTTP 504 "WRS is
still processing"), and a Windchill OAuth read failed with HTTP 500 mid-retrieval.
Per instruction, the 280s cap / live validation is left as a documented
limitation, not an architectural change here. The 8501 server also repeatedly
lost its in-memory OAuth token (`msal.TokenCache()`, not persisted) on restart,
and stale server processes can occupy port 8501; `busy=True` after HTTP 504
may mean the background worker has not finished, rather than a stale lock.

### 81457273 live comparison and impact follow-up

The saved AA.5 to AB.3 turn interpreted only CHG-06/07 on its first pass;
the new rework/return thresholds (CHG-09) were waiting. Comparison batch
ordering now prioritizes changed numeric slider-disposition limits over
unchanged thresholds mixed into caption edits. A read-only replay kept all
23 raw differences and started with CHG-09/06. Citation links remain visible
under Before and after / source evidence rather than crowding the key findings.

The live impact request received HTTP 400; the gateway's exact rejection
reason was not retained. The paired impact transport now shares citation and
pair-check schema definitions instead of expanding a schema per document/change
combination. On reconstructed saved evidence (17 ready pairs), the schema
went from 69,210 to 8,733 bytes.

After a restart the downstream request surfaced a local shape rejection:
`unsupported value at pair_checks.PAIR:5a9c26068c137f4ee8dfa10b.child_rule.source_ids[0]`.
Root cause: the model was generated against the compact (shared `#/$defs/source_id`,
whole-session enum) transport schema, but `bind_checks` still validated against the
non-compact per-pair schema, whose `child_rule.source_ids.enum` is only that pair's
sub-set. A child source that is globally valid but not in the specific pair's sub-set
was therefore rejected as "unsupported" despite the transport explicitly allowing it
(and ST1126 only escaped it by using the SN-prefixed sample profile, not the generic
pair-policy path). Fix: `impact_work.schema(compact=True)` now guarantees the shared
`$defs.source_id` enum, and `bind_checks` validates the same compact schema the model
generated against (after expanding `$ref`s for the local structural validator). Pair
binding (exact parent change + child version) is still enforced semantically, so a
genuinely wrong-pair citation is still rejected. Reproduced against the saved 81457273
session: the 17 ready pairs (incl. `PAIR:5a9c26068c137f4ee8dfa10b`, CHG-09) build the
compact schema and pass `bind_checks`. Full regression: 540 Python tests pass. No
retrieval or saved conversation changes. The 8501 backend was restarted to load the
corrected code (previous server predated the edits).

### Approval / revision-history classification made offset-independent

The user reported ST1126-2 key changes dropping from 6 to 4. Root cause: the
classifier's `if offset < 145` gate demoted approval-page/revision-history table
changes to `administrative` based on a raw block index that varies between
extractions. A fresh comparison on the verified profile therefore showed fewer
substantive key-changes than an earlier generic run. Fix: replaced the offset
gate with a content-based `_approval_revision_change` detector that returns a new
substantive `approval` category for approval/signature and revision-history
updates. On the exact ST1126-2 AC/AD snapshot, 6 of the 8 formerly-administrative
changes reclassify to substantive `approval`; the two location-only ones
(CHG-03/05) remain `unclassified` (uncertain). Comparison context and impact
descriptors map `approval` to `substantive`; `approval` stays out of the
searchable set, so downstream retrieval scope is unchanged. All 24 raw
differences, versions, citations and history are preserved.

Validation: full Python suite **537/537**, including updated
`demo/test_demo.py`, `demo/test_chat.py`, `demo/test_library.py` and
`demo/test_wrs.py` expectations reflecting the new categories. Frontend
`test_impact_report.cjs` was not runnable here (no node runtime on PATH); the
rendering code it exercises in `demo/web/app.js` is unchanged. Existing saved
conversations retain their snapshot-built classification; users re-run the
comparison to see the fix take effect.

### Four-document workflow audit: comparison reliability

Fixed failed batches blocking unattempted batches, a fixed citation cap that
rejected server-bound sources for long changes, continuation losing progress
after an intervening comparison, and presentation that hid previously validated
themes or implied zero actual changes. The raw diff, parent identities, and
downstream retrieval policy are unchanged.

Validation: **535 Python tests and 8 frontend tests passed**. Read-only replay
used retained text, synthetic model responses, and lexical-only impact selection:

| Document | Exact pair | Raw differences | Validated substantive IDs (synthetic) | Impact pairs with evidence ready |
|---|---|---:|---:|---:|
| ST1126-2 | AC.4 to AD.9 | 24 | 8 | 8/56 |
| 81440885 | H.3 to J.3 | 131 | 130 | 4/390 |
| 81457273 | AA.5 to AB.3 | 23 | 23 | 17/161 |
| 81453343 | AP.5 only | Not run | Not run | Not run |

No failed or oversized batches in the three clean replays. With a persistent
injected failure on 81457273 CHG-06/07, the next batch reached CHG-09, validated
batches were not regenerated, and only CHG-06/07 remained pending after their
one retry. The original-file and retained-text library indexes contained only
AP.5 for 81453343; the extraction cache contained no entry. Evidence-ready
pairs are not verified downstream findings. Live Windchill/model validation
was not performed for this audit.

### Demo polish: findings, limitations and manual checks

The customer-facing impact report no longer shows internal pair counts, the
full change inventory or the impact continuation button. Important notes are
visible next to the findings; manual checks are derived from recorded evidence
gaps without adding new impact claims. The independent parent comparison
remains the place for the full diff. This presentation change does not modify
retrieval, generation, saved turns, or citation identities.
Validation: 530 Python tests and 3 frontend regression tests passed. The latest
saved ST1126-2 comparison and impact answer rendered successfully offline;
localhost port 8501 served the updated frontend without a restart.

Follow-up: impact reports now state partial scope before presenting findings,
name unfinished parent topics, and label findings for verification rather
than implying document-wide impact. Revision comparison no longer displays
the same key changes in both the batch ledger and the main report.

The impact report now reuses the exact parent comparison's key changes,
shows each child's conclusion in the report body, and ends with recommended
checks. Parent comparison citations retain their original snapshot links.

### 2026-11-16 - Authorized usable-demo hardening and embedding integration

Preserved the pre-existing dirty storage/dedup/S0-S5 work and recorded its starting
patch/hashes outside Git. User explicitly authorized code changes, the existing
company embedding/model services and necessary local tools; the prior round's
eight-call/no-embedding restriction was not reused as a current blocker.

WRS QA/impact now use lazy, shared keyword/vector retrieval with stable original
source mapping. Added safe generation/summary handling, actual-budget admission,
smaller atomic context packages, exact CHGs and validated saved-turn continuation.
Added native XLS and local OCR dependencies, a one-command demo launcher, explicit
large-file capacity, parser-aware snapshot identities and disposable non-synced
preparation metadata. No state/original migration or automatic Git operation.

Final suite: **488/488 passed, 120.804 s**, isolated state/external-network guard.
Actual localhost WRS summary, QA and comparison passed execution/citation checks;
a 134-page PDF QA passed. CHG-20 x RPSGL001 AC.6 returned `review_required` with
both parent sides/child evidence; exact continuation reused one pair with no new
model/embedding call. These are limited engineering acceptance, not accuracy.

Both 81440885 parents/three children now parse. For 81453343, AP.5/ten children
parse; AN.3 and D0000399409 C.6 still return upstream HTTP 500. Missing evidence
and over-budget work remain explicit, never no-impact. Old originals, history,
snapshots, baseline and three source-exact replay controls were preserved.
See [current progress](./docs/PHASE5_PROGRESS.md) and
[implementation report](./docs/PHASE5_IMPLEMENTATION_REPORT.md) for precise
calls, tests, scope and remaining limitations.

### 2026-11-16 Phase 5 final offline gate and S6 decision

Continuous authorized S2-S5 implementation is offline-tested; S0/S1 and existing
storage/deduplication changes remain preserved. S6's evidence gate is evaluated,
but algorithm experiments remain blocked/pending: no task gold labels, no
online-call authorization and no retained identities for roots 81440885,
81453343 or 81457273. No new retrieval algorithm/model/dependency was enabled.

Final related gate: 123/123 (16.692s); full gate **431/431 (96.964s)**,
including 71 new S2-S5 regressions. S6 related storage/evaluation gate: 38/38.
Final per-test timings were saved; the earlier S5 hour-long outlier remains
unexplained, not a claim about application latency. Four synthetic task panels
and summary/comparison retries passed browser smoke with zero page errors.

Summary requests now omit optional temperature without hidden retries, budget
exact adapter JSON-body bytes and invalidate reuse on model/endpoint/prompt-policy
changes. Legacy completion defaults and nine compatible call sites are preserved.
Final read-only audit: 365 protected files unchanged, including 363 actual state
files, 12 originals and frozen evaluation assets; all three old source controls
remain exact. Seven-summary planning: 1,921 blocks / 95,644 characters /
28 windows, batch/single parity, no generation-quality measurement.
Retained impact planning exposes 1 ready / 5 no-candidate / 162
joint-context-budget pending of 168 pairs, zero model-checked. One retained QA
request is blocked for known required-context gaps. These are not quality passes.

See [implementation report](./docs/PHASE5_IMPLEMENTATION_REPORT.md) and
[progress](./docs/PHASE5_PROGRESS.md) for files, limits and pending acceptance.
No live model/embedding/Windchill request, baseline overwrite, migration,
real-state cleanup or commit. Stop after safe offline delivery; online and
business acceptance remain pending.

### 2026-11-16 Phase 5 S5: paired impact work and strict joint source binding

Every requested Parent-change x Child now has explicit readiness/model-check
status. Structural closure binds both applicable parent diff sides/conditions
and the exact child. Missing, reference-only, candidate-free or pending work
cannot establish no impact. Existing assessment values remain unchanged.
WRS bounded mode now admits S4 batches above the old 40-change transport cap and
keeps per-child acquisition failures as missing metadata, never fake originals.
Related 202/202; final new cases 20/20; full offline suite 429/429. The full-gate
wall time was an outlier (3626.051s), not a measured application latency claim;
cause is not inferred. No real service request or business-quality acceptance.
The three proposed roots 81440885, 81453343 and 81457273 have no retained catalog identity;
S6 will remain evidence-gated rather than enable unproven algorithms.

### 2026-11-16 Phase 5 S4: shadow alignment and explicit interpretation scope

Added unique-path/exact-text shadow alignment with ambiguity/reorder/unmatched
events, without replacing the whole-document diff or old CHGs. XLSX remains
physical-row based. Complete computed differences and bounded model batches are
separate; oversized hunks/pending batches are explicit, secondary presentation
is not counted as interpretation, and retry resumes verified prior batch work.
Related 148/148; full offline suite 409/409 (93.482s). Controlled 51-change
coverage is 20 interpreted / 31 pending on the first run, all 51 computed;
not a business explanation-accuracy metric. No online request or state change.
Continue S5; details and changed files in the recovery progress document.

### 2026-11-16 Phase 5 S3: structural QA closure

Application-created services enable a versioned lexical/section QA policy;
legacy selector calls remain stable for saved controls. Every document retains
its own candidate/status ledger. Body/unknown preference does not drop unknown;
section/ancestor/header closure and bounded fallback windows report necessary
omissions. Known incomplete required context blocks definitive model generation.
Production fresh factual follow-ups reselect; explanation-only reuse remains.
Related 207/207; final new cases 14/14; full offline suite 396/396 (100.363s).
No new retrieval algorithm, embedding call, old baseline/CHG/snapshot update or
business-quality claim. Continue S4 under the current execution authority.

### 2026-11-16 Phase 5 S2: independent document summaries

Latest [execution authority](./PHASE5_EXECUTION.md) permits continuous offline
S2-S6, superseding historical per-step confirmation below. S0/S1 were retained,
not repeated; pre-S2 dirty changes and state/baseline hashes were recorded.

Explicit summary routing now uses ordered per-document structure windows,
including all unknown/history roles, with bounded calls/input/output/time,
original quote/source binding, independent failures and successful-unit retry.
Final assembly is deterministic; processing, local generation and final content
retention are distinct. No QA ranker, diff, impact logic or old plan was changed.
Relevant gate 181/181; final new-summary gate 22/22; full offline suite 382/382
(104.082s). Seven real retained documents plan 1,921 blocks / 95,644 characters
in 28 windows; each plan equals its single-document counterpart. This is mapping,
not summary-quality improvement. Three S0 controls remain source-exact. No live
model/embedding/Windchill request, baseline update, migration or commit.
See [progress](./docs/PHASE5_PROGRESS.md) for files, reports, limits and next S3 work.

| Phase | Status | Branch / tag | Notes |
|---|---|---|---|
| 0 Extensibility review | Complete; test gate unblocked | `feature/phase0-extensibility-review` | Design written first. Initial full suite blocked by missing N/AY originals. User-authorized historical block snapshots now preserve every existing assertion; all 261 tests pass. See fixture resolution below. |
| 1 Core refactor | Complete | `feature/phase1-refactor` | Shared acquisition and DOC/DOCX extractor interface; configurable content scope; explicit multi-file content routing; origin-scoped verified evidence on planner, conversation and follow-up paths. Full suite: 269 tests passed. Word blocks, citation anchors and retrieval ranking unchanged. |
| 2 Multi-format extraction | Implemented; real FMEA acceptance pending | `feature/phase2-formats` | Actual-format detection; XLSX row/header evidence and row diff; PDF page evidence/no-text-layer errors; configurable limits; library/UI/MIME/citation support. Full suite: 280 tests pass. Real Word/PDF checked; real Excel and the three named FMEA versions are unavailable locally, so their live extraction/summaries remain unverified. No retrieval ranking changes. |
| 3 Persistent local store | Complete | `feature/phase3-store` | Injectable DocumentStore/VectorStore; SQLite extracted JSON and per-block float32 BLOBs; exact version/source/parser/model identities; reuse across restarts/new case combinations; binary-cache migration, deletion and integrity handling. Full suite: 288 tests pass. No ranking/chunking/embedding-text changes or PostgreSQL dependency; existing WRS lexical-only startup preserved. |
| 4 Evaluation harness | Complete | `feature/phase4-evaluation` | Five original smoke cases migrated to JSON; unchanged lexical/hybrid rankers plus semantic-only evaluation; Recall@1/3/5/10, MRR, label-relative false positives and per-case misses; timestamped reports. Real three-mode baseline retained; full suite: 303 tests pass. See baseline note below. |
| 5 Large-document RAG | Not started | | |
| 6 Output relevance | Not started | | |

### 2026-11-12 execution note

The current user request authorizes Phases 0-4 in sequence without intervening
confirmation, superseding the confirmation waits above for this run only. It also
requires stopping if test failures cannot be fixed. Phase 0's design artifacts
are committed as a blocked review checkpoint, not a claim that the phase gate
passed. Restore the authorized exact originals required by `demo/scenario.json`
and rerun the full suite before starting Phase 1. No test expectations, scenario
versions or RAG/retrieval logic were changed.

### 2026-11-12 fixture identity resolution

The user initially described QPR00029 M / RQIDC001 AV as relabeled N/AY.
Comparison with retained `demo/web/report.json` evidence disproved text identity:
QPR00029 N/M has 147/144 blocks and three differing groups; RQIDC001 AY/AV
has 665/659 blocks and 47 differing groups. AY's tested 365-day extension clause
is absent from AV. No label-only substitution was made.

The user then authorized freezing retained N/AY blocks in `tests/fixtures` and
using them in legacy tests when original DOCX files are missing. The fallback is
test-only and checksum-validated; all original assertions and scenario labels
remain intact. Three separate tests cover current M/AV and fallback isolation,
without imposing the 365-day clause on AV. Full suite: **261 tests passed**.
Production acquisition never substitutes historical snapshots for current files.
Continue Phases 1-4 using this explicit historical test/evaluation baseline;
stop before Phase 5.

### 2026-11-12 Phase 4 baseline and stopping point

Implemented [the evaluation harness](demo/evaluate_retrieval.py) and
[data-driven cases](demo/evaluation/smoke_cases.json). Queries and expected
anchors exactly match the old five smoke cases. Parent/child versions, optional
source hashes, change IDs and expected evidence locations are checked against
the selected corpus. Additional cases require data changes only. Reports retain
expected impact labels for later scoring, but do not claim to evaluate generated
answers or impact decisions.

The [retained baseline](demo/evaluation/baselines/20261112T050852.954625Z-6f2405876dc6c9d48505.json)
ran successfully against the configured Seagate gateway using
`azure/text-embedding-3-small`, 512 dimensions, in 7.826 seconds:

| Mode | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | Label-relative FP@10 |
|---|---:|---:|---:|---:|---:|---:|
| Lexical | 0% | 20% | 40% | 40% | 0.1500 | 22 |
| Semantic | 0% | 40% | 40% | 60% | 0.2579 | 47 |
| Hybrid | 0% | 60% | 60% | 80% | 0.3063 | 46 |

The JSON includes all cutoff false positives and per-case misses. At ten,
lexical misses all three child queries, semantic misses parent end-date and
child temporary-deviation, and hybrid misses only child temporary-deviation
(first relevant rank 18). MRR uses all eligible ranked candidates. Labels are
incomplete developer smoke judgments, not proof of business precision or
accuracy. Historical N/AY relevance is not transferred to current M/AV.

Full suite: **303 tests passed** in 103.341 seconds, including 15 new harness
tests. Architecture and demo guide are updated. Phase 2's real Excel and named
FMEA versions remain unavailable, so live extraction, generated summaries and
business acceptance for those documents are still unverified.

**Stopped before Phase 5.** No production ranking, chunking, threshold, fusion,
embedding-input or reranking changes were made. No merge, tag or push performed.

### 2026-11-12 Phase 3 correction: shared originals and independent deduplication

Live observation identified a missed storage requirement: ordinary new
conversations reused downloaded library bytes but copied them into each case;
first downloads also wrote a per-conversation binary cache. Explicit refresh
bypassed reuse and re-downloaded unchanged versions. A regression reproduced
one download but four stored originals across two conversations.

Corrected acquisition uses the shared library path directly, downloads only
missing exact versions via temporary library staging, and retains one immutable
file per content hash. Catalog identities include environment, document number,
exact version and hash; equal bytes never merge version/provenance records.
Refresh rechecks live metadata/relations without retransmitting an unchanged
library version. Conversations' document snapshots use number/version/hash/block
references to shared historical extracted evidence; old IDs/citations remain
readable, including after deleting active library originals.

Added [hash-based deduplication](demo/deduplicate_state.py), separate from
[state-path migration](demo/state_config.py). `WC_STATE_DIR` defaults to
`C:\wc-state`, outside OneDrive. The optional migration command requires stopped
servers and an empty destination, preserves the old state, and never copies its
case/cache original-file trees. **Relocation alone is not deduplication.**

The actual project dry run found **331 binary instances / 12 distinct hashes**.
Keep 12 verified library originals; **319 exact duplicate candidates** (208 case
and 111 cache), **358,955,038 bytes / 342.33 MiB**, affect eight primary
conversations and 92 snapshot-reference updates. Source identities such as
QPR00029 M.8/M.9 and RPSGL001 AC.3/AC.6 remain separately preserved.
The full report lists exact retained/candidate paths, content hashes, provenance
and affected conversation IDs. **No actual files were deleted, references
rewritten or state migrated; user confirmation is required before cleanup.**

Before approved cleanup, the reviewed file/metadata/catalog fingerprint must
still match. Missing canonical sources are imported first; historical snapshots
and cache manifests are converted to shared references; restored evidence is
verified unchanged. Only the named, hash-verified binary copies may then be
removed. Project inputs, databases, transcripts and unknown files are protected.

Full suite: **316 tests passed** in 111.102 seconds. New tests verify one download,
extraction and stored copy across conversations; old evidence/citation text after
fixture cleanup and restart; separate identities sharing bytes; stale/corrupt
plan rejection; and migration independent of deleting old duplicates.
Architecture and demo guide updated. No retrieval/RAG changes or Phase 5 work.

Additional real-history check: all **92 actual snapshots** were converted and
restored exactly in a temporary shared SQLite database, with zero original-file
copies and no real snapshot edits. The current storage scan includes the three
named FMEA versions that were unavailable at the earlier format checkpoint;
business acceptance/summaries were not re-evaluated here. An unrelated live
conversation metadata change invalidated the initial fingerprint; the final
dry-run report was refreshed with unchanged duplicate counts. Stop the server
and regenerate/review a plan if state changes again before approved cleanup.

### 2026-11-12 approved execution: real deduplication, no path migration

The user confirmed the service was stopped and authorized real cleanup. The
actual state remains the project's `demo/state`, persistently pinned in ignored
`demo/.env.state`; startup does not silently switch to an empty `C:\wc-state`.

Verified 311 file/SQLite backups at
`C:\Users\777701\wc-backups\dedup-20261112-1537`, with manifest, reviewed plan
and tested rollback instructions. Backup canonical originals can reconstruct
all removed copies at their exact paths. A new strict dry run was generated and
matched against the backup before application. Missing/hash/history/environment
errors stop cleanup; persisted references and all candidate hashes are verified
before any binary deletion.

**Actual result:** 319 duplicate binaries removed (358,955,038 bytes / 342.33
MiB); 12 originals remain, zero duplicate groups/candidates and zero pending
snapshot conversions. All containing directories and project inputs were kept.
WRS state logical size decreased from 425,454,318 to 43,349,086 bytes:
382,105,232 bytes / 364.40 MiB net, excluding the separate backup.

All 92 historical/case snapshots restore exactly; eight conversations and 1,350
citation sources verified; all 21 catalog identities/provenance rows and 12
canonical hashes unchanged. Application readers verified 17 historical snapshot
reads across both source environments without network/model calls. Four legacy
windchill13 conversation namespaces were corrected from explicit original
provenance, without mixing old-environment history into dev or changing answers.

Final full suite: **322 tests passed in 86.125 seconds**, after the user closed
an unrelated exclusive lock on the original parent input. Backup/rollback,
missing-file stops, persisted reference integrity, namespace preservation and
local state pinning are covered by regression tests. Architecture and demo
guide updated. The service remains stopped; restart uses the explicit existing
state root. No storage migration or RAG/Phase 5 changes.

### 2026-11-16 Phase 5 S0 only: diagnostics and offline task contracts

The user approved the overall [Phase 5 design](./docs/PHASE5_DESIGN.md) and
authorized S0 only. Before editing, the existing dirty worktree was recorded as
a binary patch plus a SHA-256 manifest outside Git. Existing storage/deduplication
changes were preserved; no files were reverted or committed.

Added context-local task/run diagnostics around existing calls: stage timings
and outcomes, exact environment/document identity, candidate/expansion/final
counts, measurable character/item omissions, actual/configured retrieval policy,
and whitelisted provider usage. Unavailable usage/input-token budgets remain
`unknown`; no estimates, prompts, source text or credentials are logged.
Non-retrieving paths explicitly report retrieval `not_applicable`.
No extra Windchill/model/embedding calls or new dependencies are introduced.

Added a separate summary/QA/comparison/impact case/report contract and a
read-only retained-plan selection replay CLI. Business quality stays `unlabeled`
without judgments and is never inferred from Recall or technical parity.
The seven-document summary failure remains a control: 21 seeds, 28 expanded
blocks, 24 sources, 526 characters, with identical saved IDs/order/text.
Two authorized historical QA controls also preserve source IDs/order/text.
No private originals, conversations, state or retained-input copies enter Git.

An immutability regression exposed re-saving equivalent snapshots with a new
timestamp. Existing snapshot bytes are now reused; conflicting identity stops
without overwrite. Unexpected exceptions cannot add diagnostics to old turns.
This does not change source/reference IDs, deduplication or environment isolation.

Validation: **18 new S0 tests; 226 related tests passed in 37.294 seconds;
340 full-suite tests passed in 89.697 seconds**. External test connections were
blocked; state was isolated. All **363 real retained-state files**, including
**12 shared originals**, match the starting hashes; the old retrieval baseline
SHA-256 remains `f92f75706e7c05732664f45843eceb00f320a85e782a3195b7d2c67ed70d46af`.
Architecture, demo guide and design status updated. No retrieval, summary
selection, diff or impact-decision logic changed; no server restart, online
acceptance, path migration or cleanup occurred. **Stopped after S0; S1-S6 require
confirmation.** Engineering prerequisites for S1 are in place, but business
labels, parser completeness and live endpoint behavior are not certified.

### 2026-11-16 Phase 5 S1 only: independent structural sidecars

User approval is limited to S1; S2-S6 remain unstarted. Recorded a new pre-S1
worktree patch and 409-file hash manifest outside Git, retaining all storage/
deduplication and S0 changes. Added only [structure](./demo/structure.py),
[offline builder](./demo/build_structure.py) and [tests](./demo/test_structure.py);
no existing Python source or assertion was changed, and no files were committed.

Sidecars map immutable block references to evidence-backed outline/path/role and
table/sheet/row/header information. Native DOCX/XLSX metadata is read-only and
must map to the existing representation. Cache identity isolates full source,
parser representation, policy and metadata mode. Character spans are zero-based
Unicode code points with exclusive ends and validated bounds. No first-N
exclusion or keyword-based whole-section revision labeling is used.
DOC/PDF ambiguous structure and unstyled labels remain unknown/candidates.

Seven authorized documents produce 1,921 mapped blocks, 324 outline nodes and
17 unconfirmed label candidates; **1,429 block roles remain unknown**. These
are mapping/count observations, **not structure-classification accuracy**.
FMITW015 Purpose/Scope/Procedure match P0045/P0047/P0085 as candidates only:
DOC hierarchy/body ranges and original visual completeness are not certified.
Private sidecars and reports remain outside state/Git; originals are not copied.

Validation: **20 new tests; 107 related tests passed in 19.311 seconds;
360 full-suite tests passed in 108.924 seconds**. External test network was
blocked and state isolated; new files have no Pylance diagnostics. All seven real
cache entries rebuild byte-identically. S0 summary and both QA controls preserve
final source IDs/order/text (24/526, 3/348, 24/2250 sources/characters).
All **363 real-state files**, **12 shared originals**, old baseline and existing
Python files retain pre-S1 hashes. Docs, architecture and demo guide updated.

No routing, selection, ranking, embedding input, diff, impact, prompt or final
source behavior changed; no online requests, parser replacement/OCR, state
migration, cleanup or restart occurred. **Stopped at S1.** Technical S2
groundwork exists, but unknown regions cannot be excluded as non-body and
business labels/original-file completeness checks remain pending. No summary
quality improvement is claimed.
