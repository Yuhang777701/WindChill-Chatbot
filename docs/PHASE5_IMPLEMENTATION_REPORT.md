# Phase 5 implementation report

Date: 2026-11-16. Authority: [execution instructions](../PHASE5_EXECUTION.md)
and [approved design](./PHASE5_DESIGN.md).
Recovery entry: [progress](./PHASE5_PROGRESS.md).

This report preserves the earlier offline delivery. Subsequent user-authorized
Dev inventory, exact pending diagnosis and eight-attempt real validation are
recorded separately in [validation report](./PHASE5_VALIDATION_REPORT.md).
Those results include a failed summary and an insufficient-evidence impact
result; they do not upgrade this historical table to full online acceptance.

## Authorized demo hardening and real application acceptance

The user later authorized implementation, the existing company embedding/model
services, and necessary local tools. The old eight-generation/no-embedding limit
was specific to its previous round. No model switch, Windchill write, state
migration, cleanup, commit, merge or push was performed.

Implemented since that checkpoint:

- Normal WRS QA/impact now use lazy keyword/vector RRF retrieval with the existing
  configured `azure/text-embedding-3-small`, 512 dimensions. Document embeddings
  are scoped to exact selected versions, original-mapped and shared across cases.
- Long blocks and queries use bounded 1,600-character windows/200-character
  overlap; query windows are pooled, not silently truncated. Public source text,
  order and IDs remain original.
- QA/impact context no longer unions whole ancestor bodies. Required context
  groups are atomic; optional candidate omissions are explicit and provisional.
  Necessary parent/child evidence that cannot fit remains pending.
- Impact forwards exact CHGs and resumes identical validated work without
  regenerating successful pairs or rewriting earlier turns.
- Generation records safe finish/content/reasoning/usage metadata; the configured
  gateway/model avoids its known unsupported temperature request. Native
  generation admission defaults to 64 attempts per task, including routing and
  retries. Reasoning-summary windows reserve 4,000 output tokens/55 seconds each
  within unchanged aggregate 32,000-token/180-second limits.
- Native XLS support and optional local PDF OCR were added. Installed locally:
  xlrd 2.0.2, pypdfium2 4.30.0, Pillow 12.0.0 and Tesseract 5.4.0.20240606.
  A real synthetic image-only PDF produced mapped OCR evidence; synthetic
  200-page native-PDF parsing/mapping and bounded long-document QA regressions pass.
- Parser-aware WRS snapshot identities avoid collision with older representations.
  Shared preparation uses disposable OS temporary metadata folders rather than
  OneDrive-locked empty case folders; original/state paths remain pinned.
- The one-command launcher enables available local OCR and explicitly configures
  32 MiB DOCX/XLS capacity for the authorized files exceeding ordinary 20 MiB.

Actual four-task acceptance used normal `POST /api/chat` at
`http://localhost:8501/`, real model routing and the approved Dev environment:

| Task | Actual execution | Scope and evidence |
|---|---|---|
| FMITW015 D.6 summary | complete, 51.981 s | Two generated windows; all 6,115 retained characters processed; 16 validated claims/sources, including purpose, scope, main, conditions, exceptions and separate history. Semantic completeness remains unlabeled. |
| FMITW015 D.6 QA | complete, 15.352 s | Real embedding query; 40 hybrid candidates, 37 selected original blocks; body Purpose/Scope anchors included. Stored document vectors reused. |
| ST1126-2 AC.4 -> AD.9 comparison | complete, 69.286 s | 24 deterministic changes, 61 supplied sources; 18 model-interpreted, six secondary raw changes not model-interpreted, zero pending primary changes. Not full business acceptance. |
| CHG-10 x FMITW015 D.6 | executed, 34.270 s; insufficient evidence | 27 sources; explicit validated insufficient-evidence response. Change is an insertion and Child citation is a reference entry, not an operating requirement; no impact clearance claimed. |

These four runs made nine generation requests and two embedding requests, all
successful with provider usage/finish metadata. Additional preliminary/continuation
requests and data preparation are recorded separately in the private session
ledger and final validation update; these counts do not purport to be all calls
made during engineering.

Initial PowerShell-inline Chinese requests were discovered to contain literal
question marks from shell input encoding; they are not valid Chinese-routing
acceptance. Final acceptance executed UTF-8 Python source containing the actual
Chinese question. Its whole-document summary routed to `document_summary`.
The routing prompt also now explicitly distinguishes whole-document intent with
requested output headings from a selective-section QA request.

### Final additional acceptance and regression gate

| Actual WRS/API task | Result | Boundary |
|---|---|---|
| 81440885 J.3 PDF QA | complete, 23.312 s; 32 original sources from the 134-page/541-block PDF | Real keyword/vector retrieval; context is provisional bounded windows, not complete coverage of all pages or visuals |
| ST1126-2 CHG-20 x RPSGL001 AC.6 | checked, 52.369 s; 26 joint sources, 3,628 unique text characters; `review_required` | Citations bind both parent changed blocks and child body; possible timing dependency is not established business impact |
| Exact saved-turn impact continuation | complete, 0.547 s; one reused pair, zero newly processed pairs | Zero generation/embedding requests; earlier validated response is retained, not counted as new checking |

Saved-turn continuation is wired through `continue_turn_id` on the real chat
API and the UI buttons for summary/comparison/impact. It verifies ownership,
question, supported mode and current exact snapshot before freezing the old
plan; it does not ask the model to reroute. Wrong question/session or stale scope
fails explicitly. An earlier natural-language repeat routed to a metadata task,
which is why the explicit action was necessary.

Final full suite: **488 tests, zero failures/errors, 120.804 seconds** runner
time (123.119 seconds including setup), temporary isolated state and external
network blocked. This includes lazy hybrid mapping/cache isolation, real service
embedding execution, large-query pooling, atomic context admission, snapshot
identity, shared preparation, exact-scope continuation, native XLS, real
synthetic OCR and generation/summary failure/reuse regressions.

Browser DOM smoke rendered four actual answer panels with zero error panels,
opened the J.3 citation viewer containing 541 retained blocks and exercised the
saved-turn continuation button. The integrated browser's narrow/off-screen
sidebar and pointer-stability waits limited pointer-level checks; DOM event
handlers/API actions were exercised. No additional generation was needed.

### Final real data and integrity

All acquisitions use the existing Dev read-only transport and shared library:

| Selected group | Parsed exact items | Remaining acquisition failure |
|---|---:|---|
| ST1126-2 AC.4 -> AD.9 + seven direct children | 9/9 | none |
| 81440885 H.3 -> J.3 + three direct children | 5/5 | none; PDF parents have 138 / 134 pages |
| 81453343 AN.3 -> AP.5 + eleven direct children | 11/13 | AN.3 DOCX and D0000399409 C.6 XLS primary reads return Dev HTTP 500 after retry |

AP.5 is a parsed 55-page PDF; two other binary XLS children and all eight PDF
children parse. A 500 is neither a missing Dev record nor a parser success.
The eleven-child group still needs explicit bounded analysis batches.

Native-rich PDF pages previously consumed optional OCR pixels on logos. Policy
`pdf-ocr-2` now prefers native text with configurable minimum 200 non-whitespace
characters, prioritizes image-only pages and preserves native blocks with visual
gap warnings if optional OCR cannot fit. A real 61-page synthetic mixed file
retained 60 native pages and OCR-mapped only page 61. This does not certify
all-image 200-page OCR under the default 50-OCR-page limit. Native `pdf-1` stays
unchanged; no historical parse/snapshot is rewritten.

Across all this round's engineering calls, including preliminary/failed task
experiments: **23 generation + 12 embedding requests**, **340,538 aggregate
provider-reported tokens** and zero unknown-usage requests. This sums endpoint
usage, not monetary cost or success-only acceptance usage. Stage times, actual
configuration, usages and failures are retained in private session diagnostics;
no private original text, credentials or conversations were added to Git.

Final hash audit covers 411 pre-existing state/evaluation files: only the two
expected SQLite catalog/vector databases changed. The 12 old original binaries,
old history/snapshot JSON and old baseline keep their hashes. Three historical
source ID/order/text replays match exactly. The library now has 25 identities and
25 physical originals; all 13 new originals are only in the shared library, with
no new conversation originals. Existing dirty work remains uncommitted.

This is a usable limited demo, not all-document/business acceptance. Mandatory
evidence that cannot fit still stays pending; CHG-11 has 32 parent context sources
and cannot fit a child under the unchanged pair-source cap. Missing evidence is
never converted to no impact. Business quality remains `unlabeled`, and visual/
spreadsheet completeness needs source review. No new model, reranker, GraphRAG,
Windchill write or state migration was introduced. The historical offline
delivery below remains unchanged.

### This round's file boundary

The starting dirty patch/hash manifest is private. Existing S0-S5/storage files
not listed here were preserved, not reimplemented or reverted.

- Modified implementation: `demo/app.py`, `demo/chat.py`,
  `demo/content_config.py`, `demo/diagnostics.py`, `demo/documents.py`,
  `demo/formats.py`, `demo/impact_work.py`, `demo/library.py`, `demo/llm.py`,
  `demo/qa_structure.py`, `demo/retrieval.py`, `demo/summaries.py`, `demo/wrs.py`,
  `demo/wrs_chat.py`, `demo/web/app.js`, `demo/requirements.txt`.
- New implementation/startup: `demo/local_ocr.py`, `demo/start_demo.ps1`.
- New tests: `demo/test_demo_hardening.py`, `demo/test_format_support.py`,
  `demo/test_generation_reliability.py`, `demo/test_summary_reliability.py`.
- Updated related documentation: this report, `PHASE5_PROGRESS.md`,
  `PHASE5_VALIDATION_REPORT.md`, `ARCHITECTURE.md`, `../demo/README.md`,
  `../ROADMAP.md`.
- Launcher PowerShell parsing passed; final homepage, actual served `app.js`
  and status API each returned HTTP 200. No private state was staged in Git.

## Historical offline delivery: boundary and independent acceptance states

S0/S1 were inspected and retained, not implemented again. S2-S5 engineering
and safe offline checks are complete. S6's decision is recorded, but algorithm
experiments are **blocked/pending**, not passed. No real Windchill, LLM or
embedding call was made. Online acceptance is `pending`; unannotated business
quality is `unlabeled`, never an automatic pass.

| Step | Implemented | Tested | Online-validated | Business-validated |
|---|---|---|---|---|
| S0 diagnostics/contracts | retained | historical 340-test gate; final regression pass | pending | unlabeled |
| S1 derived structures | retained | historical 360-test gate; final regression pass | local mapping checked, not visual completeness | unlabeled |
| S2 summaries | yes | 24 new tests; 382-test step gate, final 431 | pending | unlabeled |
| S3 structured QA | yes | 14 new tests; 396-test step gate, final 431 | pending | unlabeled |
| S4 shadow comparison/batching | yes | 13 new tests; 409-test step gate, final 431 | pending | unlabeled |
| S5 joint impact | yes | 20 new tests; 429-test step gate, final 431 | pending | unlabeled |
| S6 algorithm experiment | gate decision only; experiments blocked/pending | 38 related tests; final 431 | pending; no authorization | unlabeled; no gold labels |

No new dependency, model, OCR/conversion tool, monitoring platform, PostgreSQL,
BOM operation, Windchill write, migration or real-state cleanup was introduced.
No commit/merge/push was performed. Existing storage/deduplication/S0/S1 changes
remain dirty and preserved.

## 2. Implemented behavior and limits

### S2: independent, bounded summaries

- Explicit `document_summary` routing; saved QA plans retain their old replay
  semantics. Unknown, low-confidence and potentially misclassified history text
  is retained, not filtered to body-only.
- Original-order mapped windows merge short units and split long units/blocks.
  Spans use zero-based Unicode code-point offsets `[start, end)`. Every quote
  binds to the original block/source; generated summaries never become sources.
- Round-robin scheduling and separate complete/partial/failed/pending states
  prevent one failed document from silently removing another target.
  Authentication, permissions and identity/snapshot collisions still stop.
- Distinct measurements: planned text, sent-for-processing text, text with a
  validated local model response, final retained claims and omissions.
  `complete` is not a semantic/extraction completeness certificate.
  Administrative-only output is partial. Missing categories mean not established
  from generated claims, not necessarily absent from the original.
- Final claim assembly is deterministic, without a second synthesis call.
  Retry revalidates/reuses successful units of unchanged exact documents.
  Reuse also checks question/language, structure/summary policy, provider/model,
  endpoint hash, prompt hash and temperature policy.
- Defaults: 10,000-character windows, short-unit packing target 2,500;
  32 calls/run and eight/document; input 512,000 bytes/run, 128,000/document,
  32,000/request; 1,000 output tokens/call, 32,000 reserved/run;
  180 seconds/run, 60/document and 30/request; final claims 18,000 characters/doc.
- Input budgets use the actual serialized adapter JSON body, including
  provider-specific schema injection. Custom clients without the pure size
  method report estimated bytes. These are not tokenizer counts or HTTP-header/
  provider-internal overhead measurements.
- Summary requests omit optional temperature and have no hidden compatibility
  or correction retry. Legacy requests keep their old defaults.
  Time limits stop admission and expose overruns; they are not hard remote
  cancellation or a guarantee that every planned window fits one run.

### S3: structured QA on the existing lexical scorer

- Explicit application opt-in to `qa-structure-v1`: 40 lexical candidates/doc,
  at most eight seeds/doc, with raw lexical Top-8 retained as control.
  Heading localization and conservative body/unknown preference do not discard
  unknown content. No new embedding/reranking algorithm is enabled.
- Original section/ancestor and table-header closure; unreliable structure uses
  original-order radius-three windows with provisional completeness.
- Budgets: 12,000 characters/doc, 23,000 global, 64 sources.
  Known omitted required context or heading targets block definitive generation.
  Every selected document has visible status.
- Production fresh factual/body/section follow-ups reselect evidence; narrow
  explanation-only requests may reuse the prior answer.
  QA acquisition remains generally fail-fast upstream; do not infer summary's
  per-document acquisition recovery for every QA path.

### S4: shadow alignment, complete raw diff, bounded explanations

- Independent shadow matches unique section paths, then unique exact text.
  Duplicate/ambiguous regions, relative reorders, unique exact relocations and
  unmatched ranges are explicit, not guessed by positional zip.
- Original full deterministic diff, historical CHGs and XLSX physical-row
  comparison remain authoritative. Shadow alignment does not replace them.
- Separate ledger for computed/interpreted/failed/pending changes. One new
  logical completion/run, at most 20 changes and 18,000 unique original
  source-text characters/batch. Existing configured output/timeout and bounded
  transport compatibility retry remain.
- Oversized single hunks remain pending, not truncated. Retry revalidates prior
  batch answers before advancing. Secondary server presentation is not counted
  as model interpretation. Production bounded preparation admits more than the
  old 40-change guard; direct legacy callers still keep that guard.

### S5: Parent-change x Child joint evidence

- Each requested pair has evidence-readiness and separate explicit model-check
  states. Parent old/new changed clauses, parent conditions and exact child
  context bind to original environment/version/block identities.
- Three lexical candidates/pair; at most 24 ready pairs/run, 32 sources/pair,
  96 total sources, 22,000 characters/pair and 35,000 unique characters/run.
  Context does not silently clip to manufacture a completed check.
- Every ready pair requires a validated `checked`/`insufficient_evidence`
  response. Checks and impact claims require the applicable old/new parent core
  clauses plus the correct child. Selected evidence alone is not model-checked.
- No candidates, reference-only evidence, missing content and pending work
  cannot clear a child. Existing assessment values remain unchanged; this is
  not the later Phase 6 label taxonomy.
- Non-permission child acquisition failures are independent missing metadata,
  not fake originals/blocks/hashes. Parent/authentication/permission/collision
  failures remain fatal.

## 3. Comparable offline observations, with denominators

Only authorized retained inputs were read. No new answers were generated.
Private reports, conversation identities and raw text remain outside Git.

### Seven-document summary control

The old saved failed-selection control remains 24 sources / 526 opening
characters. The new **planning** path covers:

| Exact document | Original blocks | Retained characters | Planned windows |
|---|---:|---:|---:|
| 10404100 V.4 | 182 | 10,636 | 3 |
| RPSGL001 AC.6 | 206 | 13,234 | 5 |
| D0000153955 AH.3 | 381 | 22,328 | 4 |
| FMITW015 D.6 | 121 | 6,115 | 2 |
| CC0302 AE.4 | 228 | 9,457 | 3 |
| RQIDC001 AV.4 | 659 | 21,673 | 7 |
| QPR00029 M.8 | 144 | 12,201 | 4 |
| Total | 1,921 | 95,644 | 28 |

All seven batch plans equal their single-document plans, with zero excluded
blocks and all retained characters mapped. This compares **content selection**,
not completed generation or improved summary quality. Actual calls, successful
local summaries, final key-topic retention, time/cost and business usefulness
still need approved online evaluation and owner labels.

S1's 1,429 unknown roles remain uncertain. FMITW015 Purpose/Scope/Procedure
labels at P0045/P0047/P0085 remain low-confidence textual candidates, not reliable
section ranges or proof that all DOC visual content was extracted. Its complete
retained text is now in the summary plan, not automatically a valid summary.

### QA, comparison and impact controls

| Measurement | Old/control | New safe offline observation | What it does not prove |
|---|---|---|---|
| Old summary + two QA replay | sources/chars 24/526, 3/348, 24/2,250 | all three retain exact source ID/order/text | new-model request or answer quality |
| QA selection 1 | 3 sources / 348 chars | 9 / 672; no known required-context block | correct answer/complete semantic context |
| QA selection 2 | 24 / 2,250 | 64 / 5,427; generation blocked for known context gaps | larger evidence is automatically better |
| Retained comparison shadow | 24 legacy computed changes | 24 shadow events, 47 aligned regions, two ambiguity observations; zero model interpretation | 24 correct semantic change explanations |
| Controlled comparison regression | 51 computed changes | first run 20 interpreted / 31 pending; three mock runs cover 51 | real business explanation accuracy |
| Retained impact planning | 24 changes x seven children = 168 pairs | one ready, five no-candidate, 162 joint-context-budget pending; zero model-checked | any child has been cleared or impact judgment improved |

The impact control is substantially incomplete: only 1/168 evidence-ready,
with 1,305 unique source-text characters admitted. The 162 budget-pending items
are an explicit limitation of conservative closure/budgets on this input, not a
recall score or evidence that a different model/reranker is needed. Likewise,
the blocked QA request is safer insufficiency, not successful question answering.

Task quality (summary topic coverage/support, QA correctness/conditions,
semantic alignment, and pair-level impact correctness) remains `unlabeled`.
Historical five-case retrieval Recall/MRR is not reused as a task-quality score.

## 4. Validation and preservation

| Gate | Result |
|---|---|
| S2 full | 382 passed / 104.082s |
| S3 full | 396 passed / 100.363s |
| S4 full | 409 passed / 93.482s |
| S5 full | 429 passed / 3626.051s |
| S6 related evaluation/storage/library | 38 passed / 4.190s |
| Final related summaries/chat/diagnostics | 123 passed / 16.692s |
| Final full | **431 passed / 96.964s**, including 71 new S2-S5 tests |

The S5 full-gate duration is an unexplained outlier. Final per-test timing was
captured: the slowest loopback bridge test took 25.535s, followed by browser tests
at 12.352s, 8.879s and 8.064s. These are test timings, not application p50/p95
or a demonstrated explanation for the earlier outlier.

Validation uses repository `unittest` discovery through a session runner that
rejects non-loopback sockets and isolates test state. The VS Code test runner
did not discover these tests; it is not counted as a pass. Standard discovery:

```powershell
& '.\.venv\Scripts\python.exe' -m unittest discover -s .\demo -p 'test*.py'
```

Final focused modules were `test_summaries test_chat test_diagnostics`.
S6 focused modules were `test_evaluation test_storage test_library`.
Tests cover unknown/misclassified roles, late body, long covers/history/blocks,
7/12 documents, single-target failure, bounded retries/budgets, required QA
conditions/headers, >40 changes, ambiguity/movement, wrong child/version,
reference-only/no-candidate impact and missing-child acquisition.

Pylance found no errors/warnings in the four new primary modules or the final
summary transport; all nine `_completion` call sites are signature-compatible.
Synthetic browser smoke rendered summary, QA scope, comparison scope and impact
work plus summary/comparison retries with zero page errors. Its local server was
stopped. No Node installation or new browser dependency was required.

Final post-suite hash/inventory audit: **365 protected files unchanged**,
including all **363 actual state files**, **12 shared originals** and frozen
evaluation assets. No extra real-state files or original copies were created.
Historical snapshots and citations are unchanged. Shared original reuse,
environment isolation and immutable history also pass synthetic regressions.
The frozen old baseline SHA-256 remains:
`f92f75706e7c05732664f45843eceb00f320a85e782a3195b7d2c67ed70d46af`.

Private evidence is retained in the session files directory, not committed:
`s2-preexisting-worktree.patch`, `s2-preexisting-manifest.json`,
`phase5-retained-audit-final.json`, `phase5-final-test-timings.json`,
`s6-related-timings.json` and the earlier append-only control/planning reports.

## 5. S6 decision, defaults and rollback boundaries

No retained catalog identity exists for proposed roots 81440885, 81453343 or
81457273. This does not claim their children are all absent, nor that inaccessible
documents do not exist. Current labels cannot establish an algorithmic recall
gap, and live requests are not approved.

Therefore no new structural chunk/vector representation, contextual-header
embedding, hybrid/semantic experiment, hierarchy, reranker or model is enabled.
Existing retrieval code/configuration and frozen baseline remain. If a new
vector experiment is later approved, chunk policy, model/dimension and actual
embedding-text hash must join its identity; no new vectors were activated here.

Application factories explicitly enable structured QA, comparison batching,
joint impact and WRS fresh-follow-up/bounded-analysis flags. Direct legacy
constructors/selectors retain their old defaults. New summary routing is enabled;
old saved QA plans still replay exactly. There is no single environment switch
that safely reverts all new behavior.

The worktree was already dirty. Do **not** `reset`, `clean`, restore entire mixed
files or delete state to roll back. Compare the pre-S2 manifest/patch and remove
only confirmed S2-S5 hunks/new modules. Disabling application policy opt-ins and
the two WRS flags restores their legacy paths, not the independent summary route;
summary rollback also needs coordinated route/dispatch/UI changes. Keep new
saved outputs viewable and preserve every old snapshot/original/source ID.
If hunks cannot be safely separated from storage/S0/S1, stop for review.

## 6. Minimum live/business acceptance needing approval

No online action was started. Before any such work, approve the purpose, exact
documents/environment, model endpoint and bounded request budget:

1. Reuse the seven authorized originals for new-summary generation, then compare
   each document alone versus batch. Record planned/sent/local-generated/final
   content separately, partial states, quote binding, actual usage or unknown,
   calls and latency. Owners label purpose/scope/process/conditions/exceptions,
   history separation, factual support and usefulness.
2. Run the two retained QA questions and representative condition/header/new-body
   follow-ups. Confirm intended refusal for the known context gap before any
   separately approved policy adjustment. Owners assess answer completeness.
3. Use an authorized exact parent pair and selected children for comparison and
   impact. Verify pending scopes, retries, old/new/child evidence and conservative
   assessments. Label semantic alignment, missed impacts and false alarms; do
   not substitute citation legality or candidate recall.
4. If the three proposed roots are still desired, separately authorize read-only
   acquisition of accessible exact versions/children. Missing inputs remain
   pending; do not silently substitute other roots or document versions.

Only after fixed-corpus/query/scope/budget task evaluation demonstrates a specific
recall gap should one S6 variable be tested, with a new appended report and
business/cost assessment. No mandatory model change, GraphRAG or reranker.

## 7. This execution's file scope

New implementation/tests:
[summaries.py](../demo/summaries.py),
[evaluate_summaries.py](../demo/evaluate_summaries.py),
[test_summaries.py](../demo/test_summaries.py),
[qa_structure.py](../demo/qa_structure.py),
[test_qa_structure.py](../demo/test_qa_structure.py),
[comparison_work.py](../demo/comparison_work.py),
[test_comparison_work.py](../demo/test_comparison_work.py),
[impact_work.py](../demo/impact_work.py),
[test_impact_work.py](../demo/test_impact_work.py).

Extended integration files, some already dirty before this execution:
[app.py](../demo/app.py), [chat.py](../demo/chat.py),
[diagnostics.py](../demo/diagnostics.py), [llm.py](../demo/llm.py),
[wrs.py](../demo/wrs.py), [wrs_chat.py](../demo/wrs_chat.py),
[web/app.js](../demo/web/app.js).

Related documentation:
[progress](./PHASE5_PROGRESS.md), this report,
[design](./PHASE5_DESIGN.md), [architecture](./ARCHITECTURE.md),
[demo guide](../demo/README.md), [roadmap](../ROADMAP.md).
The execution instructions already existed and were not rewritten.

Pre-existing storage/parser/retrieval/test changes outside this list were not
reverted, overwritten or claimed as new work. No old test assertion or baseline
was changed. File lists are not authorization to commit all dirty files.

**Stop here after safe offline delivery. Online and business acceptance, missing
inputs and S6 experiments remain pending.**
