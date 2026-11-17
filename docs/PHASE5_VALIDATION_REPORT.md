# Phase 5: live validation and retained pending diagnosis

## Latest authorized demo acceptance (2026-11-16)

The later user instruction authorized implementation, company embeddings/model
calls and necessary local tools. It supersedes the earlier round's eight-attempt/
no-embedding restriction, without authorizing Windchill writes or a model switch.
The historical round below is preserved as a dated control, not current status.

Normal entry: `http://localhost:8501/`, `POST /api/chat`; actual WRS router/service,
Dev read-only acquisition and configured company model. No helper-only acceptance.
The normal WRS factory uses lazy hybrid RRF with
`azure/text-embedding-3-small`/512 dimensions: exact version/origin filters,
1,600-character windows/200 overlap and unchanged original citation mapping.
Generation remains the existing `azure/gpt-6-luna` company service.

| Task | Actual execution | Evidence / scope |
|---|---|---|
| FMITW015 D.6 summary | complete, 51.981 s | Two local summaries; 6,115/6,115 retained characters processed; 16 validated claims. Purpose/scope/body present; not a semantic-completeness percentage |
| FMITW015 D.6 QA | complete, 15.352 s | Actual embedding query, 40 hybrid candidates, 37 selected original blocks |
| ST1126-2 AC.4 -> AD.9 comparison | complete, 69.286 s | 24 deterministic changes: 18 model-interpreted, six secondary raw changes not interpreted; 61 sources |
| CHG-10 x FMITW015 D.6 | executed, 34.270 s; insufficient evidence | 27 sources; child reference-entry evidence cannot establish an operating requirement, no clearance |
| 81440885 J.3 QA | complete, 23.312 s | Real 134-page PDF/541 blocks; 32 selected sources, provisional bounded context |
| CHG-20 x RPSGL001 AC.6 | checked, 52.369 s; `review_required` | 26 sources/3,628 characters; validated references to both changed parent sides and child body |
| Exact saved-turn continuation | complete, 0.547 s | One reused check, zero newly processed, zero generation/embedding requests |

The CHG-20 model check binds original parent old/new P0669 and child P0084/P0086.
It flags a possible timing dependency but does not demonstrate a direct link.
Citation/identity checks pass; no gold label exists for semantic/business
correctness. A complete execution, sufficient supplied evidence, a validated
reference and a correct business decision are separate claims.

The first four runs used nine generation/two embedding requests. The whole
engineering round, including preliminary/failed attempts, used **23 generation/
12 embedding requests**, **340,538 provider-reported aggregate tokens**; all
35 requests reported usage. This is not a currency estimate. Private retained
diagnostics contain stage timings, request finish metadata, actual policy/config
and failures; no raw originals/credentials were added to ordinary diagnostic logs.

Final regression: **488/488 passed, 120.804 s** runner time /123.119 s including
setup, isolated temporary state with external network blocked. Browser DOM smoke
rendered the actual QA/impact/continuation cards, opened the PDF source viewer and
exercised the continuation button; no error cards. Pointer-level stability checks
were limited by the narrow integrated-browser viewport.

### Data readiness after real acquisition

| Exact group | Result |
|---|---|
| ST1126-2 AC.4 / AD.9 + seven direct children | 9/9 acquired and parsed |
| 81440885 H.3 / J.3 + three direct children | 5/5 acquired and parsed; parents 138/134 PDF pages; three Excel children |
| 81453343 AN.3 / AP.5 + eleven direct children | 11/13 acquired and parsed: AP.5 55-page PDF + ten children; AN.3 DOCX and D0000399409 C.6 XLS still return Dev HTTP 500 |

These are exact visible Dev records, not local-fixture availability guesses.
Two other XLS children parse read-only, as do all eight PDF children. No invented
replacement is used for the two 500s. Eleven children require explicit batches
within the existing ten-child analysis bound.

Failures discovered during hardening were retained, then fixed minimally:
reasoning-summary output compatibility, parser-representation snapshot collision,
OneDrive temporary metadata cleanup, two original files above old 20-MiB defaults,
optional logo OCR exhausting total pixels, and language-model rerouting on a
natural-language repeat. The exact saved-turn action now freezes scope and skips
routing. Initial PowerShell questions corrupted to literal question marks are
excluded from Chinese acceptance; final Chinese requests came from UTF-8 source.

Old bounds are not erased: mandatory CHG-11 parent context already fills 32
source slots, so its child check remains pending rather than no impact. A real
200-page native synthetic parse is not acceptance of 200 scanned pages; default
OCR allows 50 pages, and visual/Excel embedded-object completeness is unverified.

Integrity: all old originals/history/snapshot JSON/baseline hashes unchanged;
three source-exact controls match. Of 411 old state/evaluation files only the
two expected SQLite caches/catalogs changed. There are now 25 shared identities/
25 originals, 13 newly acquired only in the shared library, no conversation copies.
No migration, real-state cleanup or automatic Git operation.

The [implementation report](./PHASE5_IMPLEMENTATION_REPORT.md) lists the code
surfaces and final acceptance details; [progress](./PHASE5_PROGRESS.md) records
the current completed engineering scope.

---

## Historical previous round: bounded pending diagnosis and validation

Date: 2026-11-16. This follows the earlier
[offline implementation report](./PHASE5_IMPLEMENTATION_REPORT.md), not a new
implementation step or S6 experiment. [Progress](./PHASE5_PROGRESS.md) records
the current stopping point.

The user authorized the existing Dev read-only transport and configured model,
then explicitly approved restarting the old application with a temporary
eight-attempt transport guard. No business code, policy budget, ranking,
judgment rule, model or endpoint was changed.

## 1. Three groups: live versions, exact children and preparation

All metadata below was queried from
`https://windchilldev.seagate.com/Windchill`, through the existing OAuth
DocMgmt v5 and Structure transport. Collections passed the repository's
pagination/count checks. Relations are the returned accessible **direct**
API-default relations, not a recursive or permission-independent inventory.
Local absence was not treated as Dev absence.

| Parent | Visible versions | Selected old -> new | New-parent direct children | Preparation |
|---|---:|---|---:|---|
| ST1126-2 | 19 | AC.4 -> AD.9, retained selection confirmed live | 7 | Both DOCX parents and all seven children reused from shared library, hashes verified, parsed |
| 81440885 | 9 | H.3 -> J.3, explicitly confirmed by user | 3 | Both parents are PDF by live primary metadata; not downloaded/parsed this round. Three retained children parsed from shared originals |
| 81453343 | 39 | AN.3 -> AP.5, explicitly confirmed by user | 11 | Old primary DOCX, new primary PDF. Parent/child primary metadata available; originals not acquired or parsed this round |

Visible version labels, without implying lifecycle or numeric/letter ordering:

- ST1126-2: F.1, G.1, H.2, J.3, K.6, L.2, M.2, N.3, P.2, R.2, T.2,
  U.2, V.2, W.4, Y.2, AA.3, AB.2, AC.4, AD.9.
- 81440885: A.1, B.2, C.3, D.2, E.8, F.2, G.3, H.3, J.3.
- 81453343: 33.1, 34.1, 35.1, 36.1, 37.1; A.2, B.1, C.1, D.1, E.1,
  F.1, G.1, H.1, J.1, K.1, L.1, M.1, N.1, P.1, R.1, T.1, U.1, V.1,
  W.1, Y.1, AA.1, AB.1, AC.1, AD.1, AE.1, AF.1, AG.2, AH.1, AJ.1,
  AK.1, AL.10, AM.2, AN.3, AP.5.

### Exact children and format/parse status

| New Parent | Child | Primary extension / detected retained format | Acquisition / parsing |
|---|---|---|---|
| ST1126-2 AD.9 | 10404100 V.4 | DOCX / DOCX | shared original, parsed: 182 blocks |
| ST1126-2 AD.9 | CC0302 AE.4 | DOCX / DOCX | shared original, parsed: 228 |
| ST1126-2 AD.9 | D0000153955 AH.3 | DOCX / DOCX | shared original, parsed: 381 |
| ST1126-2 AD.9 | FMITW015 D.6 | DOC / DOC | shared original, parsed: 121 |
| ST1126-2 AD.9 | QPR00029 M.8 | DOCX / DOCX | shared original, parsed: 144 |
| ST1126-2 AD.9 | RPSGL001 AC.6 | DOCX / DOCX | shared original, parsed: 206 |
| ST1126-2 AD.9 | RQIDC001 AV.4 | DOCX / DOCX | shared original, parsed: 659 |
| 81440885 J.3 | D2000050524 A.5 | XLSM / XLSX-family | shared original, parsed: 1,271 |
| 81440885 J.3 | D2000050811 A.4 | XLSM / XLSX-family | shared original, parsed: 1,458 |
| 81440885 J.3 | D0000463883 B.9 | XLSM / XLSX-family | shared original, parsed: 109 |
| 81453343 AP.5 | D0000399403 E.8 | PDF / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399407 D.8 | XLS / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399408 C.8 | XLS / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399409 C.6 | XLS / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399411 D.8 | PDF / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399415 D.7 | PDF / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399416 E.3 | PDF / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399417 C.9 | PDF / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000399418 E.7 | PDF / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000453377 B.9 | PDF / not detected | not acquired; parse unknown |
| 81453343 AP.5 | D0000460095 B.12 | PDF / not detected | not acquired; parse unknown |

ST1126-2 parents have 1,050 / 1,049 retained blocks. The XLSM-named retained
files were identified by bytes as the existing XLSX-family parser representation;
no converter was added or macro executed. Parse success does not certify visual
content, multirow header interpretation or business completeness.

The three unacquired XLS-named files have not been byte-inspected; an extension
alone does not establish their actual format. Legacy binary XLS, if confirmed,
is outside the current registered parsers. Eleven children also exceed the
existing ten-child / twelve-total-document full-impact preparation limits.
Any later validation of this group must use explicitly bounded child scope,
not silently drop a child or raise the limits here.

Private exact object IDs, primary metadata and live query times are in the
session reports `p5-dev-inventory.json`, `p5-selected-pairs.json` and
`p5-shared-parse-status.json`. There were **zero new binary downloads**.

## 2. Exact explanation of the 162 pending pairs

The historical control was reproduced read-only: ST1126-2 AC.4 -> AD.9,
24 changes x seven children = 168 pairs. Policy remains `impact-joint-v1`:
32 sources and 22,000 text characters/pair; 96 sources and 35,000 unique
characters/run; 24 ready pairs/run; three lexical candidates and radius-three
unknown windows.

Instrumentation observed the actual locals immediately before the existing
budget predicates, without modifying selection or budget values.

| First trigger | Count |
|---|---:|
| Single-pair source count >32, characters <=22,000 | **50** |
| Single-pair source count >32 and characters >22,000 | **112** |
| Single-pair characters only | 0 |
| Global source/character budget | 0 |
| Ready-pair count limit | 0 |
| Model-call or elapsed-time limit | 0 |
| Other pending first trigger | 0 |
| Total pending | **162** |

“Necessary context did not fit” describes these same 162 single-pair failures;
it is not another category to add to the total. These pairs were rejected before
model generation. The other six pairs are five no-candidate plus one ready.
Rejected packages contain 33-1,161 sources and 1,462-101,985 text characters.
Only 27 sources / 1,305 characters were actually admitted.

### Confirmed mechanism, with redacted representative cases

- [closure](../demo/qa_structure.py#L39) unions **every ancestor section's full
  block range**, not merely ancestor titles or a local requirement unit.
  The largest ancestor dominates that union.
- For CHG-16 x D0000153955 AH.3, one core block on each parent side expands to
  410 old + 410 new blocks. Each seed has four ancestor nodes spanning
  410 / 365 / 317 / 244 blocks. Three child seeds expand to 341 of 381 child
  blocks. The resulting 1,161-source / 101,985-character package exceeds both
  single-pair limits.
- A smaller case, CHG-10 x 10404100 V.4, expands two new-parent core blocks to
  16 blocks plus 17 child blocks: 33 sources / 2,515 characters. It fails only
  the 32-source limit, despite being far below the character limit.
- No complete 1,050/1,049-block parent was included by these measured closures.
  The implementation does not attach the entire 24-change diff to every pair.
  It does over-expand ancestor bodies, including broad surrounding regions.
  This does not prove that every surrounding clause is semantically unnecessary.
- Source-ID dictionaries and set unions already deduplicate overlapping seeds
  within a pair and reused sources across admitted pairs. The issue is not
  duplicate physical originals or duplicate IDs consuming the pair count.
  Parent core text can also appear in its change descriptor, but that is not
  the dominant 410-block expansion.

### Real-path batching and recovery

- Comparison batching is wired through
  [ChatService.ask](../demo/chat.py#L928) ->
  [interpret](../demo/comparison_work.py#L138), including previous-work lookup
  for the same request key. This round did not spend another live call to test
  recovery; earlier synthetic retry results remain offline evidence only.
- Impact has a saved work ledger but **no previous-impact cursor/check reuse**
  input to [context](../demo/impact_work.py#L39). It starts from the first change
  on every run. Read-only repeated selection produced exactly the same ready pair.
- [WRS analysis dispatch](../demo/wrs_chat.py#L472) sets inner `change_ids=[]`;
  a requested one-change scope is not forwarded as an explicit change filter.
  The limited impact validation below therefore needed the separately approved
  explicit content-service plan. A ledger is not resumable execution.

No budget was enlarged, required condition removed or judgment rule changed.

## 3. Three real validation outcomes and evidence

### Configuration, request budget and entry boundary

- Existing provider `openai`, model `azure/gpt-6-luna`, endpoint
  `https://models.agents.seagate.com/v1`; configured answer timeout 100s.
  No model/service switch. WRS is lexical-only; no embedding call.
- The old 8501 process began on November 13, before the new code. With explicit
  user approval, it was replaced temporarily by the same application's normal
  `app.main --wrs-chat` entry, same pinned state and OAuth configuration.
- A session-only transport observer reserved every HTTP generation attempt
  **before** forwarding. It persisted the count, rejected embeddings and
  enforced eight total attempts, including 400s/retries/corrections. Offline
  checks verified the ninth-attempt block and byte-preserving observer behavior.
  No application file was edited.
- Initial full-WRS estimate: seven normal requests, up to fourteen with all
  compatibility/correction paths. The actual first task used four. The user then
  explicitly approved reducing the remaining two tasks to
  `app.create_service(semantic=False) -> ChatService.ask(plan=...)`, with exact
  scopes, zero model routing and at most two attempts each. These are real
  production content-service executions, **not full WRS/HTTP acceptance**.
- Final count: **8/8 HTTP attempts**, three HTTP 400 temperature rejections and
  five HTTP 200 responses. Zero correction calls, merge calls, embedding calls
  or ninth requests. The eight-attempt allowance is exhausted.

Each route/comparison/impact logical call first sent temperature 0.2; the
existing compatibility retry removed it after a 400 and succeeded. Summary
windows already omit temperature and did not retry.

| Task | Actual entry and scope | Attempts | Elapsed | Engineering result |
|---|---|---:|---:|---|
| Child body summary | Actual `POST /api/chat` -> WRS -> summary; FMITW015 D.6, two windows / all 6,115 retained characters | 4: route rejection + retry + two windows | 29.349s | **Failed summary**: both windows failed adapter/generation checks; zero validated claims |
| Parent comparison | User-approved explicit content-service plan; AC.4 -> AD.9 | 2: rejection + retry | 29.953s | Successful bounded model interpretation and citation validation |
| One impact pair | User-approved explicit content-service plan; CHG-10 x FMITW015 D.6 | 2: rejection + retry | 25.617s | Successful one-pair execution/check; result **insufficient_evidence**, not a confirmed impact |

The summary's outer turn is `complete` and HTTP status is 200, but the
per-document status is `failed`; it must not be reported as a successful summary.

### Stage measurements and provider usage

Inclusive spans overlap and must not be summed:

| Task | Selected measured spans |
|---|---|
| Summary | route 3,841.312ms; acquisition 18.792ms; summary generation 25,423.018ms; four model transports 29,244.976ms; parsing/download not applicable because reused |
| Comparison | selection 1.469ms; generation 29,588.364ms; transports 29,578.900ms; citation validation 0.284ms |
| Impact | retrieval 0.835ms; context expansion 226.643ms; selection 525.634ms; generation 25,079.865ms; transports 25,067.857ms; citation validation 0.154ms |

Comparison/impact reused retained blocks and the precomputed diff: acquisition,
parsing and diff were not executed in those content-service runs. Fine-grained
Dev metadata request durations were not captured; they are unknown.

| Actual attempt | Result | Prompt / completion / total tokens |
|---|---|---|
| 1 route | HTTP 400 | unknown |
| 2 route retry | HTTP 200, valid route | 2,149 / 148 / 2,297 |
| 3 summary window | HTTP 200, application generation failure | 6,702 / 1,000 / 7,702 |
| 4 summary window | HTTP 200, application generation failure | 3,104 / 1,000 / 4,104 |
| 5 comparison | HTTP 400 | unknown |
| 6 comparison retry | HTTP 200, finish `stop` | 9,477 / 2,310 / 11,787 |
| 7 impact | HTTP 400 | unknown |
| 8 impact retry | HTTP 200, finish `stop` | 14,808 / 1,739 / 16,547 |

Reported subtotal is 36,240 prompt / 6,197 completion / 42,437 total tokens.
This excludes the three unknown-usage 400 responses; it is not a full billing
claim. Comparison reports 1,492 reasoning tokens, impact 851, within their
completion counts.

Summary's two HTTP bodies total 31,147 input bytes. Both outputs used their full
1,000-token cap, but finish reason, content length and reasoning-token breakdown
were not captured for those two attempts. Failure is localized to the generation
adapter, before quote validation, not acquisition/parsing or summary selection.
Output truncation/reasoning-budget exhaustion is a **hypothesis**, not a confirmed
root cause. No extra request was made to guess or retry it.

### Evidence sufficiency, source support and business limits

- **Summary:** all retained text entered processing, but zero locally validated
  summary and zero final claims. No supported summary is available. The DOC
  parser's known visual/structural gaps remain.
- **Comparison:** 24 deterministic changes retained; eight substantive changes
  interpreted in five model themes; 16 secondary changes are server-presented,
  **not model-interpreted**. Substantive pending is zero, not “all 24 explained.”
  The saved bundle has 61 sources / 11,423 characters. Selected old/new blocks
  and their explanations were reviewed privately: the eight changed-text
  descriptions are supported within those excerpts. This is a limited source
  check, not an independent gold-standard accuracy measurement.
  Evidence anchors include P0201/P0202 for the insertion and matched old/new
  P0261, P0469, P0474, P0482, P0629, P0669 and P0875.
- **Impact:** exactly one requested/checked pair; 27 sources / 1,305 characters,
  including 16 new-parent blocks and 11 of 121 Child blocks. The parent change
  is an insertion, so old-side core is legitimately not applicable, not a
  missing replacement clause. Parent P0201/P0202 and Child P0060 are the accepted
  citations. Private review confirms that the Child hit is a related-document
  entry, not an operative applicability requirement. The model conservatively
  returned `insufficient_evidence`, no potential impact and no clearance.
  Thus **an evidence-sufficient business impact determination was not achieved**.
  `model_checked_pairs=1` is not evidence completeness or impact correctness.

Owners still need to confirm comparison meaning/applicability and actual Child
requirements/conditions. Referenced-content and DOC visual gaps remain. No
accuracy rate is claimed, and no unanswered scope is labeled “no impact.”

## 4. Minimum next fixes and stopping boundary

Suggestions only; none was implemented:

1. **Make failure reasons observable before changing budgets.** Persist safe
   provider finish reason, reasoning-token usage, content length and adapter
   error code; distinguish transport success from usable generation. Recheck
   one summary window only after approval. Do not silently enlarge its output
   budget based on this unverified truncation hypothesis.
2. **Fix closure granularity, not the 32/22,000 caps first.** Retain ancestor
   headings and a justified local requirement/condition/header closure instead
   of every ancestor's full body. Required conditions that cannot be safely
   included must remain pending. Add per-pair measured counters and distinct
   source-count/character/global reasons, plus condition/exception regressions.
   Never assume all 410 surrounding blocks are irrelevant and delete them.
3. **Wire exact impact scope and recovery.** Forward selected change IDs through
   WRS and reuse validated pair work only for the exact parent/child/environment/
   policy identity. Retry must advance rather than repeat the same first ready
   pair. This does not solve intrinsically oversized closures by itself.
4. **Avoid predictable compatibility waste and expose a native run cap.**
   A versioned provider-compatible temperature policy could avoid the observed
   three 400s, with legacy/provider regressions. Integrate the existing transport
   observation point with a real total-attempt admission guard before broader
   validation; no model switch or new service is needed.
5. **Keep the remaining groups explicitly pending.** Next data-only step is
   shared-library acquisition and parsing of the confirmed parent versions,
   plus byte detection of the XLS-named files. Choose bounded Child scope for
   the eleven-child group. Do not infer parser support from a filename or
   enable an S6 algorithm to conceal missing inputs.

### Integrity and operational state

- Business-code/web/evaluation hashes: unchanged. Old baseline unchanged.
- Of 363 pre-existing state files, only `library/library.sqlite3` changed across
  restart/normal cache/parse use. No row-level before snapshot was captured, so
  this report does not claim that every database row is byte-identical.
  Every other pre-existing file, including historical conversation/snapshot
  JSON and all 12 originals, retains its hash.
- Five new state files are the new summary conversation/snapshot/analysis turn
  and comparison/impact analysis sessions. No original copy or download was
  added. Three historical source-ID/order/text controls still replay exactly.
- Actual state remains the project `demo/state`, pinned by the existing startup
  setting. No migration, deletion, automatic commit, merge or push.
- The temporary validation server has been stopped; no background generation
  remains. Normal user startup from the repository root is:

  ```powershell
  & '.\.venv\Scripts\python.exe' '.\demo\app.py' --wrs-chat
  ```

  Normal company sign-in is required again. This normal command is not the
  temporary round-limited validator; no further online work was started.

Private reports remain outside Git in session files:
`p5-dev-inventory.json`, `p5-pending-diagnosis.json`,
`p5-live-call-estimate.json`, `p5-live-generation-ledger.json`,
`p5-online-summary.json`, `p5-online-comparison.json`, `p5-online-impact.json`,
`p5-live-final-integrity.json` and the private source-review record.
No private original text, model output or conversation is copied into this
version-controlled report.

No business code changed, so the 431-test offline suite was not rerun or
represented as a new result. Session-only guard/observer checks passed. Stop
here: summary failed, comparison passed only its stated scope, and impact was
correctly withheld for insufficient evidence. No S6 experiment was started.
