# Phase 5 execution progress

Execution authority: [PHASE5_EXECUTION.md](../PHASE5_EXECUTION.md), with the
latest user instruction to continue S2-S6 without intermediate confirmation.
The original S2-S5 execution was offline-only. A later explicit user instruction
authorized the bounded Dev/model validation recorded below: eight generation
attempts maximum, no embedding, business-code edit or S6 experiment.

## Current round: authorized demo hardening (completed engineering/limited live acceptance)

The user subsequently authorized implementation, the existing company model and
embedding endpoint, and necessary local format/OCR dependencies. The preceding
eight-attempt/no-embedding authorization was limited to that earlier round; it
does not govern this implementation. No automatic commit, migration, Windchill
write, new external document-upload service or model switch is authorized.

The existing dirty storage, deduplication and S0-S5 work was recorded in a
session-only starting hash manifest and patch before editing. This round adds
lazy, exact-document hybrid retrieval to WRS QA/impact; bounded original-mapped
embedding windows; smaller conservative context packages; exact change filters
and persisted impact continuation. Generation and local format hardening are
validated independently and together.

- Final full offline suite: **488/488 passed, 120.804 seconds** (123.119 seconds
  including runner setup), with external networking blocked and temporary state.
  Existing assertions were not edited.
- Actual normal localhost WRS API: FMITW015 summary complete (6,115 characters,
  two windows, 16 validated claims); hybrid body QA complete; ST1126-2 comparison
  complete with explicit interpreted scope. CHG-10/reference-only control remains
  insufficient, not a no-impact result.
- Additional actual **134-page PDF QA** completed in 23.312 seconds, 32 selected
  original sources. CHG-20 x RPSGL001 AC.6 completed in 52.369 seconds with
  26 joint sources, both changed parent sides and a `review_required` result.
  That is not a gold-label business-quality pass.
- A real repeat initially rerouted to metadata work. Continuation is now a
  validated saved-turn action, not another language-model guess. Exact owned
  question/snapshot/mode/version checks precede reuse. Actual continuation:
  **0.547 seconds, one reused pair, zero new model processing, zero generation
  or embedding requests**. The browser continuation action also succeeded.
- Shared preparation now parses 9/9 ST1126-2 items; 5/5 81440885 items (both PDF
  parents and all three Excel children); and 11/13 81453343 items (AP.5 plus ten
  of eleven children). AN.3 and D0000399409 C.6 primary reads still return Dev
  HTTP 500 after retry; no substitute original/absence conclusion was invented.
- Real format blockers found and fixed: synced empty preparation-folder cleanup,
  20-MiB defaults below two authorized files (explicit 32-MiB launcher profile),
  and OCR mistakenly supplementing native-rich logo pages. OCR now preserves
  native text, prioritizes image-only pages and warns about unverified optional
  visuals. A real 61-page synthetic mixed-PDF test retained 60 native pages and
  OCR-mapped only scanned page 61. The default native parser identity is unchanged.
- Across this engineering round, including preliminary/failed experiments:
  **23 generation + 12 embedding requests**, 340,538 provider-reported aggregate
  tokens; zero requests with unknown usage. This is not a currency-cost figure.
  No new model/service or Windchill write.
- Final integrity: of 411 pre-existing protected state/evaluation files, only
  the two expected SQLite cache/catalog databases changed. Original 12 binaries,
  old history/snapshot JSON and old baseline retain their hashes; all three
  saved source ID/order/text controls replay exactly. Library now has 25 exact
  identities/25 physical originals; all 13 new originals are only in the shared
  library, none in conversation/case folders.
- Browser DOM smoke: rendered actual PDF QA/joint impact/continuation cards,
  zero error cards; citation viewer opened all 541 retained J.3 blocks. Pointer
  stability checks were limited by the narrow integrated-browser viewport;
  app DOM event handlers and actual API actions were exercised.
- No migration, deletion of real state, commit, merge or push. Existing dirty
  storage/dedup/S0-S5 work remains. Start with `demo/start_demo.ps1`; current
  responsive application is at `http://localhost:8501/`.

Remaining boundaries: business quality has no gold-label accuracy; visual
coverage/Excel embedded pictures need original-file review; full 200-page
scanned-document OCR is not accepted by the 200-page native-PDF synthetic test;
large mandatory impact packages can still be explicitly pending. Eleven-child
full-impact acquisition still requires explicit batches within existing limits.

## Previous round: pending diagnosis and limited live validation

See [validation report](./PHASE5_VALIDATION_REPORT.md) for precise data, triggers,
calls, timing, evidence sufficiency and limitations.

- Dev confirms all three roots. Selected exact pairs: ST1126-2 AC.4 -> AD.9;
  user-confirmed 81440885 H.3 -> J.3 and 81453343 AN.3 -> AP.5.
  Their new versions return seven / three / eleven direct children.
  Missing local parents were not interpreted as missing Dev data.
- Exact 162-pending distribution: 50 source-count-only and 112 simultaneous
  source/character single-pair limit failures; zero character-only/global/
  call/time first triggers. Ancestor-body closure, not duplicate original files,
  expands one parent block into up to 410 per side. Impact resume is not wired;
  WRS also does not forward an explicit selected change filter.
- User approved restarting the old November-13 process through a temporary
  same-app hard request guard. Real WRS HTTP summary consumed four attempts:
  route 400/retry plus two windows. Both windows returned HTTP 200 but failed
  generation checks; **zero valid summary claims**, despite outer turn complete.
- User then approved reduced-entry validation for the remaining tasks:
  actual `ChatService.ask(plan=...)`, not full WRS routing acceptance.
  Comparison: two attempts, 24 computed / eight substantive interpreted /
  16 secondary not model-interpreted. Impact: two attempts, one pair checked,
  but Child evidence is a reference entry; final `insufficient_evidence`.
- Total **8/8 generation HTTP attempts**, including three compatibility 400s.
  No embedding, merge, correction or extra retry beyond the cap. Reported token
  subtotal 42,437; three 400 usages unknown. No quality/accuracy rate claimed.
- Code/evaluation unchanged; 12 originals unchanged; old history JSON unchanged;
  three replay controls exact. The library SQLite file changed during normal
  startup/cache/parse use; five new validation state files were appended.
  No migration, cleanup or commit. Validation server stopped.
- Stop here. Suggested minimum fixes, not implemented: safe generation-error
  metadata, smaller justified closure, exact impact scope/resume and native
  total-attempt control/provider-compatible temperature. Summary still fails;
  no evidence-sufficient business impact determination was obtained.

## Starting point

- Branch `feature/phase4-evaluation`, HEAD `c610f2747a8cdf0ef063e49abfd32ba6bd461b49`.
- Existing storage/deduplication and S0/S1 changes are dirty and must be retained.
- A pre-S2 worktree patch and source/docs/web/state/evaluation SHA-256 manifest
  are saved outside Git in the current session files.
- No automatic commit, merge, reset, push, cleanup or path migration.

| Step | Implemented | Tested | Online validated | Business validated |
|---|---|---|---|---|
| S0 diagnostics/contracts | yes, retained | 340-test historical gate | pending | unlabeled |
| S1 independent structures | yes, retained | 360-test gate | not required for local structure | unlabeled |
| S2 document summaries | yes | 382-test gate | real WRS attempted; document failed | unlabeled |
| S3 structured QA | yes | 396-test gate | pending | unlabeled |
| S4 shadow alignment | yes | 409-test gate | limited content-service comparison passed; WRS pending | unlabeled |
| S5 paired impact evidence | yes | 429-test gate | one content-service pair checked; insufficient evidence | unlabeled |
| S6 retrieval experiment gate | decision recorded; experiments blocked/pending | 38 related; final 431-test gate | pending | unlabeled |

## S2 result

Implemented explicit summary routing and independent bounded per-document windows.
Unknown/misclassified content stays in scope. Separate planned/processed evidence,
validated local generation, final claim retention and unmeasured semantic quality.
Preserve legacy plans/baselines and verify non-summary paths separately.

- New: `demo/summaries.py`, `demo/evaluate_summaries.py`, `demo/test_summaries.py`.
- Extended: `demo/chat.py`, `demo/llm.py`, `demo/diagnostics.py`, `demo/wrs.py`,
  `demo/wrs_chat.py`, `demo/web/app.js`; relevant docs updated.
- Related gate: 181 tests, 36.066s (before two additional WRS cases);
  final new-summary gate: 22 tests, 1.022s.
- Full offline gate: 382 tests, 104.082s. Socket guard permits loopback fixtures
  only; no real service request.
- Retained seven-document plan: 1,921 blocks / 95,644 characters / 28 windows,
  all mapped, zero excluded. Each batch plan equals the same document alone.
  Generation and semantic coverage are pending/unlabeled, not measured here.
- Saved seven-summary and both historical QA controls still replay with exact
  source ID/order/text. All reports are in session files outside Git:
  `s2-summary-planning.json`, `s2-old-summary-control.json`,
  `s2-old-qa-one-control.json`, `s2-old-qa-two-control.json`.
- WRS synthetic regressions verify one binary download/copy across two
  conversations, no snapshot rewrite, successful-unit reuse and explicit failed
  target status. Unknown roles do not exclude text; cover-only claims stay partial.
- Node is unavailable; no dependency was installed. Final browser execution
  validation passed against synthetic summary/QA/comparison/impact fixtures.

## S3 result

New `demo/qa_structure.py`, `demo/test_qa_structure.py`; extended `demo/chat.py`,
`demo/llm.py`, `demo/app.py`, `demo/wrs_chat.py`, `demo/web/app.js`.

- Application-created services explicitly enable `qa-structure-v1`.
  Direct `EvidenceIndex.context` / `ChatService` callers default to legacy for
  saved-plan compatibility; opt in with `qa_policy=QAPolicy()`.
- Same lexical scorer: 40 candidates and at most eight seeds per document,
  heading localization and conservative body/unknown preference; raw lexical
  Top-8 retained as control. No embedding/reranker algorithm enabled.
- Mapped section/ancestor and header closure; unknown fallback radius three.
  12,000 characters/document, 23,000 global, 64 sources. Omitted required
  context or heading targets block definitive generation, not silently vanish.
- Provisional structure/header completeness remains explicitly unknown.
  Multi-document status is displayed independently of model prose.
- Production WRS fresh factual follow-ups reselect evidence; narrow explanations
  may reuse cited historical sources. Standalone legacy constructors remain
  compatible unless `fresh_qa_followups=True`.
- Related gate: 207 tests / 28.959s; final new-case gate: 14 / 0.614s.
  Full offline gate: 396 / 100.363s, with non-loopback socket guard.
- Existing selectors/old baseline were not replaced. Business interpretation of
  conditions/exceptions and real-model answer quality remain unlabeled/pending.

## S4 result

New `demo/comparison_work.py`, `demo/test_comparison_work.py`; extended
`demo/chat.py`, `demo/app.py`, `demo/web/app.js`.

- Shadow region matching uses unique paths, then unique exact text; duplicate
  paths/content remain explicit ambiguity rather than positional guesses.
  Exact relative reorders and uniquely relocated text are reported. This never
  replaces `analysis.compare`, old CHGs or XLSX physical-row diff.
- All legacy computed changes remain in the turn. Model interpretation has a
  separate resumable ledger: at most one new logical completion/run, 20 changes
  and 18,000 unique source-text characters/batch. Existing transport timeout,
  output cap and compatibility retry remain unchanged and observed.
- Oversized single hunks remain pending, not truncated. Secondary server-rendered
  groups are explicitly not counted as model interpretation.
- Application services enable this policy; legacy direct constructors remain
  unchanged. Retry revalidates/reuses old batch answers for the exact request.
- Related gate: 148 tests / 14.735s. Full offline gate: 409 / 93.482s.
  The controlled 51-change case computes all 51, interprets 20 in the first
  run, and exposes 31 pending; three runs cover 51. These are engineering
  coverage figures, not semantic alignment or explanation accuracy.
- No baseline, raw parser, stored state or old CHG was changed.

## S5 result

New `demo/impact_work.py`, `demo/test_impact_work.py`; extended `demo/chat.py`,
`demo/llm.py`, `demo/app.py`, `demo/wrs.py`, `demo/wrs_chat.py`, `demo/web/app.js`.

- Exact Parent-change x Child ledger: ready evidence is not a model check.
  Every ready pair requires an explicit checked/insufficient response with exact
  child and both applicable original parent diff sides. Parent conditions and
  child context reuse S3 closure; unknown hierarchy remains provisional.
- No candidates, reference-only evidence, missing content and budgets remain
  distinct states. They cannot clear a child. Existing three assessment values
  remain unchanged; no Phase 6 label taxonomy was introduced.
- Defaults: three lexical candidates/pair, 24 ready pairs/run, 32 sources/pair,
  96 total sources, 22,000 characters/pair, 35,000 total unique text characters.
  Model processing still uses the existing bounded completion/correction path.
- Application WRS `bounded_analysis=True` admits the S4 batching path upstream
  of the legacy 40-change transport rejection, without changing direct legacy
  callers. This integration gap was found and tested during S5.
- The same flag permits per-child acquisition failures without discarding the
  successfully computed parent diff. Missing targets are metadata, not fake
  originals/blocks/hashes. Permission/authentication/collision failures still stop.
- Related gate: 202 / 43.740s; final new-case gate: 20 / 0.221s.
  Full offline gate: 429 / 3626.051s. This wall time is an outlier versus earlier
  gates and is not an application latency measurement; final validation will
  capture per-test timing rather than infer a cause.
- Synthetic bindings prove engineering scope, not semantic impact correctness.
  No live model/embedding/Windchill request was made.

## S6 decision and final validation

The three proposed business roots 81440885, 81453343 and 81457273 have no retained
document identity in the read-only local catalog. No business labels or online
approval exist. The gate was evaluated; new algorithm experiments remain
blocked/pending, not implemented or quality-accepted. Retained QA context
blocking and impact budget omissions are not proof that embeddings or reranking
would help. Existing lexical production policy and old evaluation remain.

- S6 related gate: 38 tests / 4.190s (`test_evaluation`, `test_storage`,
  `test_library`).
- Final transport hardening: summary omits optional temperature and disables
  hidden compatibility retries. Actual adapter JSON-body bytes, including
  DeepSeek schema injection, enforce input budgets. Fake/custom clients without
  that measurement explicitly report an estimate. Provider/model, endpoint hash,
  prompt hash and temperature policy join the successful-unit reuse identity.
  Legacy completion defaults are unchanged; all nine call sites are compatible.
- Final related gate: 123 tests / 16.692s; full offline gate: **431 / 96.964s**.
  All external sockets are rejected by the session runner; loopback fixtures
  are allowed. Per-test timing was retained. The earlier S5 3626.051s outlier
  remains unexplained, not silently replaced or attributed to application speed.
- Browser smoke: summary, QA scope, comparison scope, impact work and both
  summary/comparison retry controls rendered; zero page errors. Synthetic server
  was stopped. This is not a real-model or real-Windchill UI acceptance.
- Final read-only audit: 365 protected files unchanged, including 363 actual
  state files, 12 shared originals and old evaluation assets; state inventory
  unchanged. Three old selection controls remain source-ID/order/text exact.
- Seven-document summary: 1,921 blocks / 95,644 characters / 28 planned windows,
  zero exclusions, batch/single plans identical. No generated-summary quality
  was measured. Retained QA selections: 9 sources / 672 characters, and 64 /
  5,427; the latter correctly blocks generation for known required-context gaps.
- Retained comparison: 24 legacy changes, 24 shadow events, 47 aligned regions,
  two ambiguity observations; no real-model interpretation. Retained impact:
  24 changes x seven children = 168 pairs; one ready, five no-candidate,
  **162 pending for joint-context budget**, zero model-checked. This substantial
  incomplete scope is visible, not impact clearance or quality acceptance.
- Private reports remain outside Git in session files:
  `phase5-retained-audit-final.json`, `phase5-final-test-timings.json`,
  `s6-related-timings.json`. Earlier reports and the frozen baseline remain.

## Earlier offline delivery / stopping point

See [implementation report](./PHASE5_IMPLEMENTATION_REPORT.md) for precise
changed files, defaults, rollback boundaries and minimum live validation needing
approval. No commit, migration, real-state cleanup or real external request.
All safe offline implementation and validation are complete. Stop here;
online and business acceptance, missing inputs and S6 experiments remain pending.

S1 retained facts: 1,921 mapped blocks, 1,429 unknown roles; FMITW015's three
labels are candidates only. These are not classification accuracy measurements.
Do not redo S0/S1 or use unknown as a content exclusion.
