# Windchill Impact Copilot

A local, English-language Windchill document chatbot. WRS chat queries any visible document's metadata and API relations; the original local-file case remains **ST1126-2 AC → AD** and seven downstream documents. The interface uses a restrained Copilot-inspired layout, not Microsoft branding.

For a Chinese explanation of the architecture, Python modules, revision comparison and downstream impact analysis, see [当前架构与实现说明](./ARCHITECTURE.zh-CN.md).

## Roadmap execution status (2026-11-16)

Phase 0's code-based [extensibility review](../docs/PHASE0_REVIEW.md) and
[current architecture](../docs/ARCHITECTURE.md) are written. The design covers
unified acquisition, pluggable extraction, verified turn evidence, SQLite storage
interfaces and evaluation, without changing production code or retrieval.

The initial test gate failed because the original QPR00029 N / RQIDC001 AY files
are absent. Comparing retained extracted text established that the current M/AV
files are **not identical**: QPR00029 has 147 versus 144 blocks (three differing
groups); RQIDC001 has 665 versus 659 (47 groups). In particular, AY's tested
365-day extension clause is not in AV. They were not silently relabeled.

At the user's request, historical N/AY blocks are now frozen under
[`tests/fixtures`](../tests/fixtures). The test-only [fixture loader](./fixture_case.py)
uses those checksum-validated snapshots only when the exact original is missing.
Every pre-existing assertion and the historical scenario remain unchanged.
Separate current-environment tests verify M/AV extraction and AV's actual DA
Request wording, without asserting a 365-day clause. **All 261 tests passed**
after this change. Production extraction never uses historical test fallbacks;
the original local-file startup still needs its exact scenario files.

Phases 1-4 are implemented. After the shared-original storage correction, the
full suite passed **322 tests**; Phase 5 S0 passed **340 tests**, and S1
independent structural sidecars passed **360 tests**. S2 independent summaries
passed **382 tests**, including 22 new summary regressions. S3 structured QA
passed **396 tests**, including 14 new closure/follow-up regressions. S4 shadow
comparison passed **409 tests**, including 13 new comparison regressions. S5
paired impact evidence passed **429 tests**, including 20 new regressions.
Final transport hardening adds two summary regressions: **431/431 tests pass
in 96.964 seconds**; all 71 new S2-S5 tests pass. Synthetic browser smoke covers
the four task panels and summary/comparison retries without page errors.
The paired impact transport and its local validation now share one compact
schema (single `#/$defs/source_id` enum + `#/$defs/pair_check`); `bind_checks`
expands the refs for the local structural validator and still enforces exact
parent-change/child binding semantically. This resolved a live 81457273
`unsupported value at pair_checks...child_rule.source_ids[0]` rejection on the
generic pair-policy path (ST1126's SN-sampled profile was unaffected). Full
suite: **540 Python tests pass**. Phase 2's real
Excel/FMEA business acceptance remains pending as described below. Phase 4's
three-mode baseline is saved in [Evaluation](#evaluation). Phase 5 S0-S5 are
implemented offline at that checkpoint; S6's original gate and its then-missing
evidence/authorization are recorded under
[the execution instructions](../PHASE5_EXECUTION.md).
See [current progress](../docs/PHASE5_PROGRESS.md); online/business acceptance
is separate from unit-test completion. The
[implementation report](../docs/PHASE5_IMPLEMENTATION_REPORT.md) records limits,
retained-input results, precise changed files and live acceptance still required.
Historical acceptance results below are not claims of current business accuracy.

### Authorized demo hardening

**Current offline gate: 563/563 Python tests pass.** Earlier real localhost WRS
acceptance covers summary, hybrid QA, comparison and a joint-evidence impact
review. This supersedes the historical offline-only status above, not its facts.

Impact generation uses **character-budgeted batching** so that large documents do
not exceed the model timeout: ready pairs are partitioned by summed
`budget.pair_characters` into batches of at most `ImpactPolicy.max_characters`
(35k) and two pairs. Each batch exposes only its selected changes, pair evidence,
child documents, coverage and sources to the model; citations to other pairs or
child versions are rejected. Each batch is generated as a scoped `_completion`
call, and the per-batch answers are merged (`impact_work._merge_impact_answers`), keeping the schema's
`summary` a string. Disposition/threshold pairs run first (priority is not severity).
Each batch records IDs, count, evidence/pair characters, attempts, elapsed time and
status. Retryable generation/validation failures get one retry on that batch only;
validated batch responses are retained in the conversation turn on failure and
reused for the same request/evidence/model identity after revalidation. The merged
answer still passes `bind_checks` and final answer validation; missing cited child
rules must be insufficient_evidence, and unsupported Critical/High claims are
rejected. An HTTP 504 can still leave the worker running; wait for its status to
clear rather than resubmitting. See [impact_work.py](./impact_work.py) and the
ROADMAP progress log. RAG/retrieval logic is unchanged.

Known live limitation: on 81457273 the full downstream impact turn (retrieval +
multiple batched model calls + binding) can exceed the 280s `/api/chat` cap in
`wrs_chat.ask` (`future.result(timeout=280)`, surfacing as HTTP 504 "WRS is still
processing"), and a Windchill OAuth read returned HTTP 500 mid-retrieval. The
batching fix is validated by unit/regression tests; the end-to-end live impact for
this specific document is not yet confirmed. Restarting the server also drops the
in-memory MSAL token (requires sign-in again), and stale server processes can
hold port 8501; `busy=True` after an HTTP timeout may indicate the worker is still running.

The user's subsequent implementation approval includes the existing company
embedding service and necessary local parsing/OCR tools. Normal WRS QA and
Parent-change/Child candidate retrieval now use **lazy keyword + embedding hybrid
retrieval**, not the previous forced lexical-only factory. Routing, metadata,
whole-document summary and deterministic comparison do not trigger document
embedding. Startup/status distinguish configured retrieval from actual task use.
Embedding failure is explicit; it does not silently become a lexical-only answer.

Long original blocks are embedded through 1,600-character windows (200-character
overlap), mapped back to the unchanged original block/citation before evidence
selection. Vectors are shared by exact source/model/text/policy identity and reused
across conversations/restarts; no conversation original copies are introduced.
A 200-page PDF is parsed page-by-page, indexed through bounded windows, and queried
through selected evidence rather than sent whole to the model. Whole-document
summary instead processes ordered windows with explicit call/time/output bounds;
unfinished windows remain partial/pending and can be retried. These mechanisms do
not certify complete extraction, OCR accuracy or semantic summary completeness.

Impact context no longer copies every ancestor section body. It preserves mapped
headings, whole small leaf sections, detected qualifications and headers; large/
unknown windows remain provisional. Complete candidate groups must fit both
parent sides and child context together. Budgets have not been increased.
The impact panel's continuation button repeats the **same question/scope**,
reuses exact validated earlier checks and admits unfinished pairs. Items whose
mandatory evidence cannot fit remain pending, not "no impact"; narrow explicit
child/change scope when needed. Old answers and citations remain historical.
Continuation is an explicit saved-turn API/UI action; it verifies the identical
question and current exact scope and skips model routing. A fresh natural-language
repeat may route differently.

| Demonstration already executed through the normal application | Result |
|---|---|
| FMITW015 D.6 whole-document summary | 51.981 s; two generated windows, 6,115 retained characters processed, 16 validated claims including body; semantic completeness unlabelled |
| 81440885 J.3 targeted QA | 23.312 s; real 134-page PDF, actual hybrid retrieval, 32 original sources; bounded/provisional context |
| ST1126-2 AC.4 -> AD.9 comparison | 69.286 s; 24 deterministic changes, 18 model-interpreted, six secondary changes not interpreted |
| Only CHG-20 x RPSGL001 AC.6 | 52.369 s; both parent sides and child body; `review_required`, not an automatically certified business conclusion |
| Continue the saved impact task | 0.547 s; one reused check, zero new generation/embedding calls |

Suggested narrow demo prompts (enter directly in the browser):

- `Summarize document FMITW015 D.6, including purpose, scope, procedure, conditions and exceptions.`
- `What is the stated purpose in document 81440885 J.3? Answer only this question using the document.`
- `Compare ST1126-2 AC.4 and AD.9.`
- `Analyze only CHG-20 from ST1126-2 AC.4 to AD.9 against child RPSGL001 AC.6.`

For the last task, use the continuation button to retain exact scope. The prompt
examples are guidance, not a guarantee of a particular stochastic router answer.
Original successful Chinese requests/results remain in private retained sessions.

Data readiness: ST1126-2 parents/seven children and 81440885 parents/three children
all parse. For 81453343, AP.5 and ten children parse, but AN.3 and
D0000399409 C.6 still return upstream Dev HTTP 500. The full eleven-child group
needs explicit bounded batches. Do not present either failed read or unprocessed
budget work as "no impact". Details:
[live validation](../docs/PHASE5_VALIDATION_REPORT.md).

### Unified content acquisition and continuity

New whole-document summary routing uses explicit `document_summary`, not the
metadata-only runner or old overview sampling. Targeted download-and-explain
questions retain content QA; old saved QA plans remain replayable.
QA and comparison/impact preparation share [content.py](./content.py) and the
DOC/DOCX extractor registry; existing Word text and citation anchors are unchanged.
Extraction errors identify the selected document and actual failure.

Summaries keep unknown content in original-mapped windows. Each target has a
processing status and unfinished-window reasons; body, history and administrative
claims are displayed separately. Retry reuses unchanged successful units. The
export includes the ledger. Processing `complete` is **not** a certificate of
semantic completeness; topic retention remains unlabeled. Limits and timeout
semantics are documented in [architecture](../docs/ARCHITECTURE.md#s2-summary-execution).
Summary input budgets measure actual adapter JSON-body bytes, not tokens;
summary calls use provider-default temperature without a hidden retry. Successful
unit reuse also checks provider/model, endpoint hash and prompt policy.
The new [offline evaluator](./evaluate_summaries.py) checks batch/single planned
coverage only and writes private reports outside Git. It makes no model calls.

Application QA now uses the [versioned structural policy](./qa_structure.py):
hybrid candidates plus section/ancestor/header context, or bounded
unknown windows. Every selected document has visible status. Necessary context
that exceeds budget produces explicit insufficiency instead of a definitive
model answer. Fresh body/section follow-ups reselect evidence; explanation-only
follow-ups may reuse the old answer. Structure completeness and answer business
correctness remain distinct; no reranker or model switch is introduced.

Comparison keeps every original deterministic change. New shadow alignment is
diagnostic only; duplicate/moved/unmatched sections are not silently assumed
equivalent. The browser shows computed versus model-interpreted scope, pending
work and prior batch explanations. One bounded batch is interpreted per run;
retry advances to the next without rewriting old turns. Oversized hunks remain
pending. XLSX still uses physical rows, not an inferred business key.

Paired impact generation sends a compact shared response schema; exact
document/version and pair-specific citations are validated by the server.
In comparison reports, changed numeric slider-disposition limits are
prioritized for interpretation. Before/after citations and the complete raw
diff remain available on demand, separate from the key findings.

Impact analysis now records each Parent-change × Child pair: evidence ready,
explicitly model-checked, missing content, no candidates, reference only or
budget pending. Both parent versions/conditions and exact child clauses are
bound before a conclusion is accepted. The visible work ledger is separate from
the unchanged assessment values. Missing/unprocessed evidence is not no impact;
valid source IDs are not a certificate of business judgment accuracy.

Verified metadata, relations and cited content persist independently of recent
answer summaries and are supplied to conversation and follow-up routes too.
These records retain their historical identity/time: they do not prove a new
download, current permission or latest live version. The model evidence budget
reports omissions rather than treating omitted facts as unverified/absent.

Optional positive-integer process environment settings, loaded at startup:
`WC_MAX_CONTENT_DOCUMENTS` (12), `WC_MAX_IMPACT_CHILDREN` (10),
`WC_MAX_DOC_BYTES` / `WC_MAX_DOCX_BYTES` (20 MiB),
`WC_MAX_PACKAGE_ENTRIES` (5,000), `WC_MAX_UNPACKED_BYTES` (64 MiB),
and `WC_MAX_COMPARISON_CHANGES` (40). Read-only metadata task budgets are
independent. Malformed configuration fails explicitly. Restart after changes.
The 40-change setting still guards legacy direct preparation. Application-created
bounded analysis retains all changes and uses the separate 20-change
interpretation batch, leaving oversized or unprocessed work visibly pending.

Final retained-input checks leave the three historical source controls exact
and all 363 actual state files, 12 shared originals and frozen evaluation assets
unchanged. Seven-summary planning now includes all 1,921 retained blocks /
95,644 characters in 28 windows, with batch/single selection parity. No real
summary was generated in this implementation round. On the retained impact
control, only one of 168 pairs is evidence-ready; five have no lexical candidates
and 162 exceed the joint-context budget. None is model-checked or cleared.
One of the two retained QA requests is blocked for known missing required
context. These limitations need explicit validation, not an accuracy claim.

### Word, Excel and PDF evidence

Actual content bytes select the extractor, not an assumed Word extension.
DOC/DOCX retain their existing paragraph text/anchors. XLSX produces sheet/row
blocks with column names, including merged-header context for FMEA-style tables.
Sparse and hidden rows remain inspectable; formulas/external links never execute
and missing cached formula results are labeled. PDF evidence cites actual
page/paragraph locations. Legacy binary XLS is detected by its OLE workbook
stream and parsed read-only with sheet/physical-row anchors. Neither XLS nor XLSX
executes macros, formulas or external links; cached values do not prove freshness.
Encrypted/unsupported files fail explicitly.

Optional **local** PDF OCR uses Tesseract plus pypdfium2/Pillow; document images
are not uploaded to an OCR service. Set `WC_PDF_OCR=1` and, when needed,
`WC_TESSERACT_CMD` to the local executable. Missing tools/languages, timeouts,
unreadable pages and exhausted bounds are explicit, not invented text.
Defaults: English, 150 DPI (maximum 300), 50 OCR pages, 16 million pixels/page,
80 million total, 30 seconds/page and four million OCR text characters.
OCR evidence is a separate parser-policy representation; historical native
blocks/citations remain unchanged. OCR accuracy and visual completeness need
verification against the original.
Policy `pdf-ocr-2` prefers native text with at least 200 non-whitespace characters
(`WC_PDF_OCR_MIN_NATIVE_CHARS`), prioritizes image-only pages and retains native
blocks with explicit visual-gap warnings if optional OCR cannot fit. Native
`pdf-1` is unchanged. The 50-page OCR bound means a 200-page all-scan PDF is not
silently treated as fully processed.

Revision comparison and impact preparation accept all registered formats,
including Word/PDF parents with Excel children. Excel changes are deterministic
per sheet/physical row, not inferred by the model. Library previews and original
downloads use the registered format list and retain their real source locations.

Additional startup settings: `WC_MAX_XLSX_BYTES` / `WC_MAX_PDF_BYTES` (20 MiB),
`WC_XLSX_HEADER_ROWS` (1; merged headers are also recognized),
`WC_MAX_SHEET_ROWS` (100,000), `WC_MAX_SHEET_COLUMNS` (1,024),
`WC_MAX_PDF_PAGES` (2,000). Verify complex header detection against the original.

Real Word and PDF inputs were extracted in tests, and synthetic cross-format
cases pass. At the Phase 2 checkpoint, no real Excel sample or authorized local
copy of D2000050524 A.5, D2000050811 A.4 or D0000463883 B.9 was available. The
later live storage scan now includes all three exact FMEA versions. Their
generated summaries and business acceptance have **not been revalidated** in
this storage correction; file availability alone is not acceptance.

The original documents stay unchanged. Local Python code extracts evidence and compares revisions. When a question is sent, selected excerpts and recent conversation context are sent to the configured model. This is **not an offline model**.

## Quick start

For the normal Windchill demo, from the repository root run:

```powershell
.\demo\start_demo.ps1
```

Open <http://localhost:8501/> and use **Sign in with company account**.
The launcher uses the existing virtual environment, configured company model/
embedding endpoint and pinned shared state. It automatically enables local OCR
when it finds Tesseract, while honoring explicit OCR environment settings.
Its explicit demo capacity profile permits 32 MiB DOCX/XLS originals, because
the authorized 81453343 AN.3 DOCX and D0000399407 D.8 XLS exceed the ordinary
20 MiB defaults. Other format limits and QA/impact evidence budgets are unchanged;
explicit user environment limits take precedence.
Stop the existing demo before starting another instance on port 8501.
No private originals or credentials are bundled with the repository.

If dependencies are missing, install the existing manifest using the company's
approved Python package index. Optional local OCR on Windows can be installed
with `winget install --id UB-Mannheim.TesseractOCR --exact --source winget`.
The launcher does not install software or silently switch model/state paths.
Shared-state preparation uses disposable OS temporary metadata folders instead
of synced empty case folders; original files and retained state are not moved.

Original local-file mode (not the normal WRS demo):

Python 3.10+ is required. From the project root:

The repository does not include original business documents, conversation history or real credentials. The explicitly frozen historical N/AY test fixtures are the exception for retained extracted source text. Obtain the original inputs through an authorized channel and place them in the root-level `parent_document` and `child_document` folders using the filenames in [`scenario.json`](./scenario.json). Production local startup requires every exact scenario original; legacy tests and developer evaluation alone may use the historical fallback described above.

```powershell
python -m pip install -r .\demo\requirements.txt --index-url https://pypi.tuna.tsinghua.edu.cn/simple
python .\demo\app.py
```

Open <http://127.0.0.1:8765>. The server only listens on the local loopback interface. Stop it with Ctrl+C in its terminal. Use `--port 8766` if the default port is occupied.

The model connection uses Python's standard library: no OpenAI SDK, new frontend package or CDN is required. `olefile` supports legacy `.doc` files. Playwright is used by browser-backed tests. `--wrs-chat` uses backend OAuth reads;
it does not require an attached Windchill tab, connector script or browser extension.

## WRS chat (controlled-tool PoC)

### Daily startup with OAuth

Stop any standalone OAuth probe first: it uses the same registered port.
From the project root in ordinary PowerShell (not the Python `>>>` prompt), run:

```powershell
& '.\.venv\Scripts\python.exe' '.\demo\app.py' --wrs-chat
```

Open <http://localhost:8501/> and click **Sign in with company account**.
Complete company sign-in/MFA yourself. The form-post callback is handled by the
same main program at `http://localhost:8501/callback`, then returns to the chat.
The header separately reports sign-in and DocMgmt API verification; a token
alone or the previously verified PTC service index is not proof of document access.
After successful verification, ask about metadata, upstream/downstream relations,
Word content, revision comparisons or downstream impacts. No Windchill browser
tab needs to stay open.

The main program loads the existing Git-ignored OAuth configuration described
below; model credentials still come from the separate model configuration.
OAuth WRS chat requires the approved `windchilldev` server and port 8501.
The original local-file mode remains on port 8765 and does not require OAuth.
The former `--wrs-chat --port 8767` bridge startup is no longer the normal path.

Tokens, account cache and pending login state remain in backend memory. MSAL
silently renews an expiring access token when possible; interaction-required
errors ask for sign-in again rather than switching to cookies or another source.
**Sign out locally** removes this process's OAuth state; it does not sign out
your company browser session or delete local files/history. Restarting also
requires sign-in again. Stop with Ctrl+C.

Backend reads default to these explicit same-origin roots:

- DocMgmt: `https://windchilldev.seagate.com/Windchill/oauth/servlet/odata/v5/DocMgmt`
- Structure: `https://windchilldev.seagate.com/Windchill/oauth/servlet/rest/structure/objects`

PTC v4 is a separate domain; its version does not select DocMgmt's version.
If the administrator confirms different roots, pass `--docmgmt-url` and/or
`--structure-url` explicitly. `--oauth-config` selects another local config file.
No endpoint/version fallback or browser bridge is tried on failure. HTTP 401,
403, 404, HTML sign-in responses and network/certificate failures are reported
explicitly. Real OAuth document/structure/content access must be verified
against the configured environment; successful synthetic tests do not establish it.

Metadata and XML redirects are rejected. Primary-file downloads may follow at
most five redirects, only after validating the exact same HTTPS Windchill origin
and `/Windchill/` path at every hop. Tokens are never forwarded to another host.
The default per-format 20 MiB file, exact-size/hash, version, pagination, task-budget
and retained-source checks still apply. This remains a trusted single-user
local development service, not a production multi-user authentication boundary.

On 2026-11-11, the user completed the main-program OAuth login and reported
successful ST1126-2 metadata and direct-downstream queries. The persisted
conversation confirms completed `metadata`, `tree_list` and `document_qa` turns;
the last records a fresh CC0302 AE.4 download (`acquisition=downloaded`,
1,811,685 bytes, saved to the library). This validates those sample paths, not
every document, lifecycle permission or long-running token-renewal scenario.
The OAuth return navigation also has a regression check: only top-level chat
shell navigation may arrive cross-site; API reads, login initiation, iframe
loads and logout retain the local-origin checks.

### Standalone OAuth verification

The optional [OAuth probe](./oauth_probe.py) is now only a separate diagnostic;
do not run it alongside OAuth chat on port 8501. Both reuse the same validated
authorization-code session logic. It uses the mentor-approved
`windchilldev` server and the registered `http://localhost:8501/callback`.
It binds only to IPv4 loopback on port 8501. The callback uses `form_post`, so
authorization codes are not placed in the callback URL. Tokens and pending
authentication state remain in process memory; request targets and callback
contents are not logged. This is a single-user development check, not a
production or multi-user login service.

Store local credentials in `api_meeting/.env.oauth.local` (Git-ignored).
The current connection settings and their existing aliases are:

| Current key | Existing alias | Purpose |
|---|---|---|
| `WC_CLIENT_ID` | `WINDCHILL_OAUTH_CLIENT_ID` | Application client ID |
| `WC_CLIENT_SECRET` | `WINDCHILL_OAUTH_CLIENT_SECRET` | Backend-only client secret |
| `WC_AUTHORIZE_URL` | `WINDCHILL_OAUTH_AUTHORIZATION_URL` | Tenant authorization endpoint |
| `WC_TOKEN_URL` | `WINDCHILL_OAUTH_TOKEN_URL` | Same tenant's token endpoint |
| `WC_DELEGATED_SCOPE` | `WINDCHILL_OAUTH_SCOPE` | Full delegated `WINDCHILL_READ` scope |
| `WC_LOCAL_REDIRECT_URI` | `WINDCHILL_OAUTH_REDIRECT_URI` | `http://localhost:8501/callback` |
| `WC_API_BASE_URL` | `WINDCHILL_API_ROOT` | Optional, explicitly selected API root |
| `WC_BASE_URL` | `WINDCHILL_BASE_URL` | Optional; defaults to the approved `windchilldev` environment |

The loader also accepts the supplied `Client ID=...` and `Client Secret=...`
credential labels without rewriting the file; standard `WC_*` keys are preferred
for compatibility with other dotenv tools. UTF-8 files with or without a BOM work.
Environment variables take precedence across both naming styles. Conflicting
aliases in the same source are rejected without printing their values.

Both `api://.../WINDCHILL_READ` and `https://.../WINDCHILL_READ` scope formats are
accepted. Use the exact resource URI supplied by the administrator, not one
constructed from the client ID. `WC_SCOPE` (the `.default` reference) is not used
instead of the explicit delegated scope. `WC_REDIRECT_URI` is the Windchill
server callback reference, not the application's localhost callback.
The configuration check prints only the effective scope, authority, API root,
callback, source file and names of environment overrides, never the secret.
The local page also displays the effective scope, authority and callback.
Restart the process after changing code, configuration or environment variables;
the probe does not hot-reload them.

Run in a company-approved ordinary terminal from the repository root:

```powershell
python -m pip install -r .\demo\requirements-oauth.txt
python -m unittest discover -s .\demo -p test_oauth_probe.py
python .\demo\oauth_probe.py --check-config
python .\demo\oauth_probe.py
```

Open <http://localhost:8501/> and click **Sign in with company account**.
Complete company sign-in/MFA yourself. The result distinguishes acquiring an
access token from successfully reading API JSON and document metadata.
For a DocMgmt root, only ST1126-2 metadata is requested; the displayed results
cover one response page and explicitly report pagination. For the configured
PTC root, only its OData service index is requested, not document metadata.
No document downloads, model calls or Windchill writes are performed.
Stop with Ctrl+C to discard the in-memory authentication state.

The default API root is the previously browser-tested
`https://windchilldev.seagate.com/Windchill/servlet/odata/v5/DocMgmt`.
Browser access does not prove that this path accepts an OAuth access token.
If it redirects to sign-in, the probe fails explicitly without forwarding the
token. Confirm the supported OAuth API entry with the administrator.
`WINDCHILL_API_ROOT` can explicitly select
`https://windchilldev.seagate.com/Windchill/oauth/servlet/odata/v5/DocMgmt`
if that route is confirmed; it is not automatically tried or claimed verified.
The supplied
`https://windchilldev.seagate.com/Windchill/oauth/servlet/odata/v4/PTC`
root is also accepted and checked directly as a service index. The probe does
not append `/Documents` to PTC, guess another domain/version, or follow service
entry URLs. Successful PTC JSON does not prove access to DocMgmt or ST1126-2.
TLS verification stays enabled. Use the organization's approved package source
and certificate/proxy configuration rather than disabling security checks.
Do not share the configuration file, callback form, codes or tokens; only report
the probe's sanitized status or error code. Agent-side runtime checks and the
live browser login are separate: successful tests and configuration validation
do not prove token acquisition. If sandbox network policy blocks agent access
to localhost, allow localhost in the approved sandbox policy or complete the
login in your own browser; do not disable TLS or sandbox protections.

`invalid_resource (AADSTS500011)` means Entra cannot find the requested resource
principal in the configured tenant. Ask the administrator to verify the API's
Application ID URI, full delegated scope, tenant, service-principal provisioning
and consent. Do not guess a different resource, tenant or grant type. This error
occurs before the Windchill metadata request. An error received in the
authorization callback is reported separately from an error during token exchange.

### Development-server chat and API relations

The chat UI routes natural-language questions with a structured model plan. It supports ordinary conversation without Windchill access, metadata, upstream/downstream relation count/list, exact-version Word Q&A, comparison, downstream impact, and follow-ups. Python validates the proposed operation, root document number, direction and parameters before dispatch; tool results are returned to the model for natural-language composition.

Customer-facing answers show document numbers and versions, conclusions, key changes and inspectable source citations. Execution logs, server URLs, API endpoint labels, checksums, file-transfer/cache details and raw retrieval timestamps are not rendered in answer panels or source previews. These verification records remain saved internally; retrieval and integrity checks are unchanged. Material scope limits, incomplete results and actual errors remain visible in plain language.

The server is `https://windchilldev.seagate.com/Windchill`. The main program now
performs backend OAuth requests rather than fetching through a signed-in tab.
DocMgmt **v5** provides metadata, `VersionID` and primary content; Structure REST
provides relation XML. See the [OAuth startup](#daily-startup-with-oauth) and its
real-server verification boundary above.

Default comparisons select the latest two distinct **letter revisions**, then the latest visible numeric iteration in each; numeric iteration changes alone are not new major revisions. Explicit comparisons can select two versions of the same document in the requested order. IDs, iterations and states are always resolved in the configured environment; old-environment versions and local filenames are not substituted.

A direct request such as `list the recent 2 versions of 81457273` uses the named document as the only root and refreshes its Windchill version metadata without asking the model to select a document. This uses the same latest-two-major-revisions rule; it does not download the files. Other phrasings and multi-document requests still use the normal routing and validation.

Revision comparison now tries **one whole-document interpretation first**. It sends all substantive change IDs, titles and exact changed spans with nearby text in a bounded 45,000-character evidence packet; unmodified source blocks remain local. The whole-document response schema now requires a `coverage` assignment for **each** substantive change ID; the server converts those assignments to groups, binds citations from the original old/new snapshot, and rejects missing/duplicate IDs, mixed categories, or incorrect source membership. If coverage is incomplete, it requests at most one full replacement with the validator feedback; a second omission remains an explicit error, never a partial conclusion. Changed spans are never clipped to fit the packet; if all changes do not fit (or there are more than 40), it falls back to category-grouped bounded batches and a final synthesis. The 60-word-per-side validator that rejected an otherwise schema-bounded final synthesis was removed; the existing 1,000-character schema limit still applies. If a batch is needed, continuation updates the **same comparison turn** rather than adding another copy of the question; the browser offers pause/resume. Until all batches and synthesis pass validation, only progress and the original deterministic diff are shown. Failed or oversized changes are never reported as interpreted. Compact changed-span context is not the full clause or table: verify material scope/exception claims against the expandable original diff and cited source before relying on them. This redesign has only been validated offline; the live `81457273 AA.5 → AB.3` answer has not been re-run.

Relation queries no longer click or scrape Document Tree. `WrsClient.tree()` requests Structure XML using the verified `VersionID`, validates direct paths/root/link IDs and access-rights flags, then queries the returned exact OR IDs through WRS to obtain number, version and state. UI **downstream** means where-used (`ancestors`); **upstream** means used documents (`descendants`). These labels describe the structural query, not universal business impact. The response records both UI and API directions, root version, source, time and coverage.

Count answers receive a bounded preview of up to 12 related document identities, with an explicit completeness flag; the full relation result remains saved. A metadata follow-up on a related document also receives the retained relation's root, direction and retrieval time, matched by exact object ID, number and version in the same server environment. API endpoint naming is not presented as a direction conflict, and metadata alone never establishes a relationship.

Each relation tool step reads **one direct layer**. Ask about a returned document to explore the next layer, or explicitly request a composed query; no automatic unbounded recursive scan is performed. Changing root or direction triggers the corresponding API query. Metadata and relation queries do not download files. Relation queries have a 200-edge limit and exact metadata lookup has bounded batching/pagination; incomplete or unresolved-access results fail explicitly instead of pretending to be complete. Results describe returned accessible direct relations under the API's version configuration, not a full permission-independent tree.

```powershell
python .\demo\app.py --wrs-chat
```

Open <http://localhost:8501/>. Use the sign-in button on the chat page. The
[OAuth transport](./wrs_oauth.py) handles read-only requests and token renewal;
it does not export passwords or cookies. The old [in-page connector](./wrs_bridge.js)
and bridge tests are retained for historical regression coverage, but normal
startup does not enable its routes or instantiate a browser bridge.

Examples:

- "ST1126-2 的下游有几个？分别是什么版本？"
- "它的上游呢？" (same root, opposite direction)
- "QPR00029 的子文件有哪些？" (new root, next layer)
- "D0000456752 的版本和状态是什么？"
- "比较 ST1126-2 的 AC 和 AD。" (resolve actual iterations here)
- "下载并解释 CC0302。" (Word acquisition on demand)

All visible document numbers may be queried and their DOC, DOCX, XLSX or PDF primary content downloaded if it exists and is authorized. The **nine uploaded sample files are not a download allowlist or capacity limit**. A relationship or metadata record may exist without primary content: downloading that record fails explicitly while relations remain queryable. Unsupported actual formats, configured size/scope limits and no-text PDFs report their real reason.

Files and conversations persist under `WC_STATE_DIR`, selected from the process
environment first, then the Git-ignored project-local `.env.state`. Only an
unconfigured installation defaults to `C:\wc-state` on Windows. This installation
is explicitly pinned to the existing `demo/state`; no migration was performed.
WRS data is under
`wrs-chat` in that root. The library filters by source server, and conversation
identities include the server. Switching environments does not reuse old-server
identities or files; previous data is not deleted. Historical citations remain
pinned. Existing project state is not automatically moved or deleted; see
[Shared originals, deduplication and state paths](#shared-originals-deduplication-and-state-paths).

#### Phase one: execution facts and language

Document Q&A, comparison and direct-downstream analysis persist `execution_evidence` separately from the model's prose. The English **Execution details** panel displays current-request metadata checks, exact versions, acquisition method, original acquisition time, byte count and SHA-256. Answer/conversation JSON exports retain the same evidence.

- `downloaded` means the original was transferred in this request; `library`, `cache` and `snapshot` mean an existing copy was reused. A retained file's acquisition timestamp is not presented as a new download.
- Explicit refresh rechecks live metadata/relations, but does not retransmit an
  unchanged exact version already in the shared library. Changed versions are
  acquired separately; a deleted version must be reacquired. A file is labelled
  latest-visible only when its exact object matches this request's metadata
  query; an explicitly requested historical version is not promoted to latest.
- The model receives these execution facts, including in compact comparison prompts. It must not contradict a successful refresh by claiming it is unverified or asking for the same refresh again. No unconditional stale-data warning is added to a fresh result.
- Acquisition failures retain completed original-file operations and their evidence, but produce no successful analysis. Saved snapshots and earlier citations are preserved.
- Fixed UI labels, progress and errors are English. Answer prose, titles, clarification questions and model-generated follow-up suggestions follow the question's Chinese/English language. Original quotations and server-returned identifiers/states remain unchanged. Language detection currently uses Chinese-character presence, not general multilingual detection.
- Comparison still uses deterministic text differences. Impact analysis still checks only the selected direct downstream scope; embeddings, second-layer impact analysis, OAuth and orchestration frameworks are unchanged in this phase.

#### Composable metadata and relation tasks

The router can now choose `tool_task`, rather than forcing multiple documents into a single-root operation. A second constrained planning call describes a complete document scope and up to four composable `metadata` / `relations` steps. Python executes each batch, resolves result-dependent targets and verifies completion; it does not ask the model to schedule every individual file.

- "Count the direct downstream files for **each** of these seven documents" queries all seven pinned versions. "You decide" delegates order, not permission to shrink the scope.
- Steps may reuse earlier roots, select only roots with a nonzero direct count, or deduplicate earlier children and query those exact versions. For example: count all seven, then list the downstream files only for nonempty roots.
- Server-owned document groups and `read_task` persist independently of the four-turn language-model history. Known scopes also survive clarification or failed planning. A task records its goal, exact targets, required steps, successes, pending targets, item errors, source timestamps and API request count after every operation.
- A missing/forbidden document fails individually while other targets continue. Authentication expiry, a connection failure before execution, or a work-budget limit stops the attempt and retains pending work. Ask to continue an unfinished task to retry only failed/pending operations; successful data remain pinned and are not represented as a fresh query.
- The English task evidence card displays program-computed completion and all per-document results. Requested full lists are expandable and included in answer exports. Model context contains bounded summaries, not unlimited child lists; any shortened fields remain available in the evidence card/export.
- Limits are **12 targets per step, 4 steps, 60 source API requests per attempt**, plus a **90-second retrieval budget checked between requests** (an in-flight request may finish later). Pagination and exact-ID batches consume the API budget; the browser's initial sign-in check is separate. An expanded scope above the limit is reported, never silently truncated.
- Repeated identical steps, forward references/cycles, unknown tools, arbitrary URLs/code, writes and original-content requests are rejected. There is no model-controlled "finish early": every planned operation must have a successful result for a task to be complete.

This is a finite, model-authored read plan with result-dependent execution, not an unrestricted autonomous agent. Existing revision comparison, first-layer impact analysis, file acquisition, citation checking and their limits are unchanged. Browsing another relationship layer does **not** perform another layer of impact analysis. No framework migration, embeddings or OAuth work is included.

Run the API/bridge/library and browser-UI regression tests without the historical business-document fixture set:

```powershell
Set-Location .\demo
python -m unittest test_oauth_probe test_wrs_oauth test_wrs test_wrs_chat test_wrs_bridge test_library test_wrs_tasks test_chat.RoutingTransportTests
```

The older `test_chat.SessionTests` and `ComparisonTests` require every exact input named in `scenario.json`, including `QPR00029_N.docx`; a differently versioned file is not a valid substitute.

Read-only development-server acceptance checks on 2026-11-09:

- ST1126-2 AD.9 returned seven direct downstream documents through `ancestors`.
- Following QPR00029 M.8 returned three direct downstream documents, then six direct upstream documents through `descendants`. The conversation retained the new root and changed direction correctly.
- CC0302 AE.4 primary content was acquired through DocMgmt v5, extracted for cited Q&A and persisted in the Document Library. The saved original was 1,811,685 bytes and passed SHA-256 verification.
- Phase-one acceptance repeated the CC0302 refresh in Chinese: the answer acknowledged the current metadata check and new download. An English follow-up explicitly reused the library copy and reported that no live refresh occurred.
- A fresh ST1126-2 AC.4-to-AD.9 comparison generated source-backed groups with exact old/new citations. The subsequent first-layer impact run produced seven downstream assessments, using the two parent versions and seven downstream originals; all nine saved files passed checksum verification. These are potential-impact assessments, not approved business changes.
- The phase-one focused suite (`test_wrs`, `test_wrs_chat`, `test_wrs_bridge`, `test_library` and `test_chat.RoutingTransportTests`) passed all 86 tests, including browser-backed checks.
- Composable-task live acceptance queried all seven supplied versions in one request: RPSGL001 AC.6 → 10, RQIDC001 AV.4 → 39, FMITW015 D.6 → 0, QPR00029 M.8 → 3, D0000153955 AH.3 → 11, CC0302 AE.4 → 0, and 10404100 V.4 → 0 direct downstream documents. The task recorded 7/7 successful operations and 22 source API requests, with no original-content downloads.
- A Chinese follow-up composed counting all seven with listing only the four nonempty roots: 11/11 operations across two steps, with 63 per-root list entries available in the evidence card. These entries are not a deduplicated recursive total. Server restart and page reload retained the tasks, progress and lists; the same composed query also succeeded after restart.
- The expanded focused suite passed all 106 tests, including 20 read-task tests covering complete scope, result-dependent steps, exact versions, item failures, authentication stops, budgets, resume/restart, bounded model context, original metadata timestamps and the browser evidence tables.

These are observed examples, not hardcoded IDs, versions, counts or a full-library completeness claim. A disconnected local bridge does not by itself mean the Windchill login expired; reconnect and check WRS before asking the user to sign in again.

Use the delete button beside a recent conversation to permanently delete that conversation and its saved chat history from local storage. Deletion requires confirmation.

### Shared Document Library

The **Document Library** replaces the WRS Sources snapshot page. All WRS conversations
share downloaded Word, Excel and PDF files: search by name, number or version; preview extracted text;
download the original file; or draft a question using **Ask**. Select two saved versions
of the same document to draft a comparison. The question is editable before sending.
Preview uses a reading layout with paragraphs, recognized headings and reconstructed tables;
search highlights matching text and keeps matching tables intact. Technical paragraph anchors
remain in chat citation views. Word pagination, merged cells, images and automatic numbering
are not reproduced; use the original download for complete formatting.

The local SQLite catalog is stored in `state/wrs-chat/library/library.sqlite3`; immutable,
SHA-256-checked original files are stored under `state/wrs-chat/library/files/`. No extra
database service or Python dependency is needed. Existing per-conversation download-cache
manifests are imported on startup without deleting old caches or evidence snapshots.
The same origin, object and file hash produce one library entry. Different saved versions
remain separate; ambiguous contents for the same object/version are rejected, not substituted.

Saved file Q&A and two-version comparison can use the library across new conversations
and server restarts without a Windchill connection. An omitted version means the latest
**saved** letter revision/iteration, not the latest live version. Live version checks,
explicit refreshes and downstream-tree discovery still require Windchill. Library membership
does not establish a downstream relationship. Deleting a conversation does not delete library
files; existing answers retain their original evidence snapshots and citation anchors.
**Delete** removes one selected library entry after confirmation, not the Windchill document.
An unreferenced library original is removed; historical case files and chat snapshots remain.
A persistent SQLite deletion marker prevents old download caches from being imported or reused.
Requesting that version again requires a successful Windchill download, which registers the
file again. The cache-invalidation marker remains, so other old caches cannot resurrect stale
contents on a later restart. The newly saved library entry is reusable normally.
New document requests cannot silently reuse a deleted version's
old chat snapshot; explicit follow-ups can still explain their historical cited evidence.
Deletion is rejected while an answer is running. There is no bulk-delete operation.

Comparisons begin with a plain-language overview and thematic explanations. Before/after
wording, the complete deterministic diff and scope notes are available on demand inside chat,
not on the library page. The library stores local authorized copies, not a live permission
mirror; protect the local folder according to the original files' access and retention rules.

The model plan is a JSON-schema-constrained action selection, not native arbitrary function execution. The application validates the root number, exact versions and upstream/downstream direction; there is no model-supplied URL, shell command or write operation. Tool results include scope and query time. Document answers retain retrieval and citation checks; metadata/relation facts are program-computed, not paragraph citations.

Only the exact SHA-256-verified ST1126-2 AC/AD parent pair reuses the original sample classifier. Its 24 raw differences remain visible: six approval, seven editorial, one reference, five requirement, two terminology and three unclassified. Approval/signature or revision-history table changes are classified as substantive "approval" by content detection, not demoted by a raw block offset. Other bytes or major revisions use generic text-change candidates. Dynamic children never receive the old sample's prefilled impact hints; absent referenced instructions remain explicit evidence gaps.

Previous live testing retrieved AC.4, AD.9 and all seven tree children using `azure/gpt-4.1-mini`. That validated the earlier fixed-flow PoC, not this conversational tool router. The new router and natural-language tool-result synthesis are pending the user's web acceptance. The model is currently configured as `azure/gpt-6-luna`; changing the model does not itself guarantee better factual interpretation.

This verifies acquisition, classification, coverage and source navigation, **not factual accuracy of every model sentence**. A generated comparison grouped a factory/CRB exception with a duration exception and overstated what an absent referenced instruction establishes. Process-owner review and the original paragraphs remain necessary; do not interpret an exception reference alone as proof of a particular permitted duration or a confirmed downstream conflict.

The earlier `--browser-files`, `--wrs-bundle` and standalone `--wrs` experiments have been retired. The supported WRS path documented here is the conversational `--wrs-chat` mode above; the separate legacy modes are no longer available.

For server-side authentication questions and verification limits, see the [WRS API reference](../WINDCHILL-WRS-API.md) and the [administrator authentication questions](../WINDCHILL-WRS-SERVER-AUTH-QUESTIONS.zh-CN.md).

## Seagate GenAI configuration

The project configuration uses Seagate's GenAI Tier1/Tier2 gateway and `azure/gpt-6-luna`. On 2026-11-02, this exact model ID was confirmed in the gateway catalog and passed a live strict JSON-schema check using the application's existing transport. Earlier validation results mentioning `azure/gpt-4.1-mini` are historical, not evidence of the new model's analysis quality. `MODEL_PROVIDER=openai` selects the **OpenAI-compatible protocol**, not the company issuing the token. The explicit `OPENAI_BASE_URL` below sends requests to Seagate, not OpenAI's public endpoint.

Create a GenAI Tier1/Tier2 token yourself in [Seagate Copilot Profile](https://copilot.seagate.com/org/settings/profile) under **GenAI Models Tier1/Tier2 > API Management**. Configure [`.env`](./.env):

```dotenv
MODEL_PROVIDER=openai
OPENAI_BASE_URL=https://models.agents.seagate.com/v1
OPENAI_MODEL=azure/gpt-6-luna
OPENAI_EMBEDDING_MODEL=azure/text-embedding-3-small
OPENAI_API_KEY=replace_with_your_key
```

`OPENAI_API_KEY` holds the Seagate-issued token in this configuration. Do not substitute a CodeAssist token or a DeepSeek/OpenAI public-service key. The GenAI and CodeAssist services have different endpoints, tokens and intended uses.

See [`.env.example`](./.env.example). **Keep your actual key private. Do not copy it into chat, frontend code, screenshots or a commit.** Follow the current company [authentication guidance](https://devdocs.agents.seagate.com/genai-models/getting-started/authentication/) and approved application uses. Run live checks only with authorization; the token stays server-side and never enters model prompts. Automated unit tests use synthetic tokens with mocked model transport.

In original local-file mode, the first startup with `OPENAI_EMBEDDING_MODEL` enabled indexes all nine supplied documents. In normal WRS mode, startup makes no embedding requests: the first QA/impact task indexes only its exact selected documents, through bounded original-mapped windows. Shared vectors are reused; a retrieval query is embedded only when that task actually retrieves. Binary caches contain vectors and identifiers, not paragraph text. If embeddings are explicitly disabled with `OPENAI_EMBEDDING_MODEL=`, the interface reports lexical-only configuration. A configured embedding service failing during a task is an explicit error, not silent fallback. Restart the server after changing `.env` in local-file mode. WRS chat reads analysis configuration per question. Environment variables take precedence over `.env`; remove old provider/base URL overrides before starting. Remote endpoints must use HTTPS and TLS certificate verification stays enabled. Redirects are rejected.

Requests follow the [Chat Completions contract](https://devdocs.agents.seagate.com/genai-models/api/chat-completions/): `/v1/chat/completions`, bearer authentication, `max_completion_tokens` and strict JSON-schema output. Python also validates response shape, source IDs, requested document coverage, and parent/child citation linkage before saving a successful turn. Errors never trigger an automatic switch to another endpoint or a canned success answer.

If the configured model explicitly rejects the non-default temperature and supports only its default, the client retries that request once without a `temperature` field. Other request errors remain visible and are not retried.

Greetings deliberately send no document excerpts. Their schema leaves evidence-backed sections empty, so a welcome message does not need invented citations. General suggestions belong in follow-up questions. The UI labels these replies **Conversation**, not grounded analysis, and hides empty source lists.

Follow-up chips are phrased as questions the user can send, rather than assistant offers such as "Would you like help…". In WRS chat, conversational replies display two fixed entry questions about ST1126-2 downstream files and recent updates. This also applies when displaying saved conversations, without rewriting their stored answers. Other replies retain their contextual model-generated follow-ups.

Document overview questions such as "What is CC0302 about?" select representative extracted paragraphs without requiring lexical matches. Selection includes opening paragraphs, purpose/scope passages with following context, and samples across the document, within the existing evidence budget. Specific clause questions retain their normal retrieval path. Overview evidence remains a selection, not an exhaustive full-document review.

Document questions and change-impact analyses use separate retrieval paths. Document Q&A searches the selected file(s), or all nine files when none are specified, and returns cited answers without impact cards. Impact analysis keeps the deterministic AC → AD diff, embeds each substantive parent change as its own search query, and retrieves candidate excerpts from the user-confirmed downstream set. Lexical and semantic rankings are merged; each generated impact must name a `CHG-xx` and cite both that change's parent text and its own child document. Similarity identifies candidates only; it is not proof of impact or conflict. Change-summary questions use the deterministic diff directly. The review matrix is refreshed with per-change hybrid candidates when the vector cache is ready.

The customer-facing impact report shows **Parent document key changes**, **Downstream impact by document**, and **Recommended checks and next steps**, in that order. The first section reuses all key changes from the preceding saved comparison of the exact same parent versions, with the original citations. Without a matching comparison it labels available diff topics as such, not as interpreted changes. Each downstream document shows its judgement tag and keeps detailed evidence expandable; the verbose conclusion paragraph is not repeated per document. Partial assessments name the changes still awaiting checks and do not imply no impact. Internal ledgers and the JSON export are unchanged. Frontend regression checks can run with `node --test .\demo\test_impact_report.cjs` from the repository root.

Revision comparisons now have a separate prompt, schema and renderer. The model receives only substantive old/new evidence, groups it into at most six themes, keeps reference/terminology/requirement categories separate, and contrasts Before / After in at most 60 words per side. Added or removed named document references must be identified by their exact document number and title from the cited text, not just counted. The server binds exact sources from the selected change IDs, adds deterministic administrative/editorial/uncertain groups, and verifies that every scoped raw change appears exactly once. Replacements must retain both old and new sources; additions/deletions retain the side that exists. The UI shows only the **key changes** count, followed by **Inspect all N text differences**, without a coverage fraction. There is no separate Other changes panel: administrative/editorial differences remain in the full diff and exported data. Uncertain text retains its verification notice. Source binding establishes structural traceability, not semantic correctness. Older saved answers remain readable.

The response schema restricts citations to the current evidence bundle and each downstream document's relevant areas to that document's own excerpts. Document recommendations require nonempty citations. If an answer fails local validation, the same model can receive **one** correction request containing the validation feedback and unchanged evidence. The replacement must pass all checks; otherwise the turn remains an explicit error. Authentication, quota and connection failures are not automatically retried. Correction diagnostics are saved in `validation_errors` and successful corrections are labeled in the UI. An automatic turn uses one routing call (30-second timeout), then at most two answer calls; a clarification needs only the routing call. The browser allows 290 seconds for routing, retrieval and completion. Embedding requests have a 30-second timeout. Multi-document overviews use a larger output budget and prioritize at most three supported impacts per document; this is not exhaustive clearance.

### Optional direct providers

Only use direct providers if approved for the documents being processed. To use DeepSeek's public API, explicitly set `MODEL_PROVIDER=deepseek`, `DEEPSEEK_API_KEY` to a **DeepSeek-issued** key, `DEEPSEEK_MODEL=deepseek-chat` and `DEEPSEEK_BASE_URL=https://api.deepseek.com`. Its JSON-object mode includes the full schema in the prompt and retains local validation. OpenAI variables are never reused for DeepSeek.

Direct OpenAI access requires replacing the base URL with `https://api.openai.com/v1`, the model with `gpt-4.1-mini`, **and the token with an OpenAI-issued key**. Changing only the URL would send the wrong service's token. Without an explicit `MODEL_PROVIDER`, the legacy default remains DeepSeek; use all settings in the template rather than relying on that default.

### Connection checks

```powershell
# Run only in your approved environment with authorization for live calls.
# Load configuration without making a model request or printing the key:
python .\demo\probe_model.py --diagnose

# Test with a greeting and NO internal document text:
python .\demo\probe_model.py --live
```

A missing key, authentication failure, insufficient balance, unreachable endpoint, timeout, malformed answer, unavailable source citation or omitted requested document is shown as an error. It is not replaced with a canned impact assessment. A configured model indicator does not establish that the endpoint has been contacted successfully.

**Framework-only use:** you can start the server without a key, browse sources and draft questions. Sending a model question stays disabled until credentials are configured. Deterministic diffs are still built locally; their conversational presentation requires a successful revision-summary turn. Without embeddings, available text retrieval is explicitly lexical-only.

With explicit user authorization, real calls through the Seagate gateway using `azure/gpt-4.1-mini` verified greetings, the RQIDC001_AY 60/365-day question, and a seven-document follow-up. The final targeted and broad answers passed source validation without correction in approximately 11 and 25 seconds respectively. Seven document cards rendered, citations opened actual source paragraphs, and successful turns persisted locally. This verifies connectivity, response structure and source linkage, **not the semantic correctness of every recommendation or a confirmed business conflict**. Process-owner review is still required. Offline tests remain synthetic and do not load the real token.

## Suggested demo flow

Ask naturally: there are no Task or Document selectors. A model routing call interprets the question and the last three successful turns, returning a task, exact document/version IDs, optional `CHG-xx` IDs and a standalone retrieval query. The server validates this plan against the supplied snapshot before retrieval. A new explicit question overrides earlier scope; genuinely unresolved references or unavailable versions produce a short clarification. Routing failures remain visible errors, not silent heuristic fallbacks. Answers identify the searched files. Legacy explicit API task/document parameters remain available for compatibility.

1. Ask naturally, for example:

   > How does ST1126-2 AD affect the default 60-day duration and extensions up to 365 days in RQIDC001_AY?

2. Read the executive summary and the per-document assessment:
   - Relevant areas
   - Potential impacts
   - Recommended actions
   - Conclusion
3. Click a numbered citation to open the document evidence panel. `Pxxxx` identifies an extracted paragraph, **not a Word page number**.
4. Ask a follow-up, or request analysis of all seven downstream documents.
5. Ask what changed between AC and AD. Inspect the expandable, deterministic old/new text differences directly inside the chat answer. **Sources** remains a separate navigation item.
6. Export a conversation as JSON for handover. The former review-coverage screen and manual-review controls are removed; existing browser review records are left untouched.

The 60/365-day example is a **scope question, not an established conflict**. The parent adds a Cloud System exception; the relevant child states a default and a case-by-case extension. Instructions D2000034047 and D2000034046 were not supplied, so their rules cannot be invented.

The uploaded answer references informed the section structure, but their unrelated FMEA examples are not used as evidence for this case.

## Storage: no PostgreSQL required now

SQLite persists extracted documents and per-block vectors behind injectable
[storage interfaces](./storage.py). WRS original bytes live only in the shared
library. Snapshot documents contain references to shared historical extracted
evidence; answer/citation excerpts remain in conversation history. No additional
database service is required. Paths below are relative to `WC_STATE_DIR` unless
they identify a project input or generated browser file:

| Data | Location |
|---|---|
| Original Word files | Parent and child document folders outside the demo |
| Scope and explicit file versions | [scenario.json](./scenario.json) |
| Extracted paragraphs, hashes, diffs and retrieval coverage | Generated `web/report.json` and `web/data.js` |
| Embedding vectors | Private local binary cache at `embeddings/`; manifest invalidates when the case or model changes |
| Reusable local extracted documents and per-block vectors | `content.sqlite3`; exact source/version, parser and endpoint/model/text identities |
| Reusable WRS extracted blocks and historical document references | Tables in `wrs-chat/library/library.sqlite3`, shared by acquisition, preview and retained snapshots |
| WRS downloaded originals | `wrs-chat/library/files/<sha256>.<format>`; one content-addressed copy |
| Local conversations, generated answers and failures | Private `sessions/*.json` |
| WRS conversations and snapshot document references | Private `wrs-chat/conversations` and `wrs-chat/snapshots` JSON |
| Legacy human review decisions | Existing browser local storage is preserved; no current editing/import/export UI |
| Model credentials | Server-only `.env` or process environment |

Generated files and credentials are ignored by [`.gitignore`](./.gitignore). They are not served as public static paths. The browser obtains authorized local API data from the Python server; there is no file upload to an arbitrary host. This prototype has no multi-user authentication, so do not expose it on a shared network.

The catalog preserves all source
environments, document numbers and exact version identities even when several
identities share identical bytes.

Repeated questions/new cases reuse exact saved originals and extracted blocks.
When hybrid retrieval is enabled, new document combinations reuse stored float32
vectors and embed only missing blocks; existing binary caches migrate without
re-embedding or ranking changes. Query embeddings remain query-specific.
Changed versions, bytes, parser settings, models or block text cannot alias old
data. Library deletion invalidates associated stored blocks/vectors without
deleting historical citation snapshots. Corrupt stored evidence fails explicitly.
The Phase 3 checkpoint kept WRS lexical-only; the later authorized demo work
explicitly enables lazy WRS hybrid retrieval as described above. Phase 3 passed 288
tests; the approved cleanup and reference/rollback checks below pass 322 tests.

## Shared originals, deduplication and state paths

The live-observed duplication was a storage bug, not merely OneDrive syncing.
The old first acquisition wrote a case copy, a conversation-specific cache
copy, and a library original. Ordinary new conversations reused library bytes
without another binary request, but wrote another case copy. Explicit refresh
also bypassed reuse and downloaded unchanged versions again.

The corrected [cached client](./wrs_chat.py) returns the existing library path
directly to extraction. Missing exact versions download through a temporary
library staging directory into one immutable content-addressed original;
completed acquisitions leave no case/cache original copies. Library lookup
requires matching environment, document number, exact version and object
identity; conflicting identities or checksums fail explicitly. Refresh checks
metadata but reuses unchanged versions. It does not claim a new file transfer
or a new acquisition timestamp.

Snapshot document records retain number, version, source hash, block IDs, role
and a shared historical-document reference. Exact extracted representations are
stored once in the library database, independently of deleting an original from
the active catalog. Old snapshot IDs, citation anchors and answer text remain
valid. Legacy full-document snapshots remain readable until converted.

### 1. Dry-run deduplication, without moving state

Stop active requests while generating a plan intended for later application.
From the project root, examine the existing project state without changing it:

```powershell
& '.\.venv\Scripts\python.exe' .\demo\deduplicate_state.py --directory .\demo\state\wrs-chat --report .\wc-dedup-dry-run.json
```

The command defaults to dry run and exclusively creates the named report; it
does not delete originals or update the catalog/history. The report uses actual
SHA-256 content, source manifests, catalog identities and conversation snapshot
references. It lists retained originals, exact candidate paths, unknown/protected
files, affected conversation IDs/paths, snapshot updates and estimated savings.

The 2026-11-12 project scan found **331 file instances / 12 content hashes**:
12 verified library originals, 208 case copies and 111 cache copies. There are
**319 cleanup candidates / 342.33 MiB**, affecting eight primary conversations
and 92 snapshot reference updates. Same-content aliases such as QPR00029
M.8/M.9 and RPSGL001 AC.3/AC.6 keep separate identity/provenance records.
This was the initial dry run, not deletion authorization. Approved real cleanup
has since removed the 319 copies; see the execution record below.

Only after reviewing the plan, explicitly approving cleanup and stopping the
server may the reviewed plan be applied:

```powershell
& '.\.venv\Scripts\python.exe' .\demo\deduplicate_state.py --report .\wc-dedup-dry-run.json --apply --backup-dir 'C:\Users\777701\wc-backups\new-dedup-backup' --server-stopped
```

Application rejects changed file/metadata/catalog fingerprints. It first
validates/imports canonical originals, preserves every origin/number/version/hash
record, converts snapshots to shared document/block references and cache
manifests to library references, and verifies that historical snapshots restore
unchanged. Only then are the exact hash-verified binary duplicates removed.
Unknown files, catalog originals, databases, transcript JSON and project input
folders are not deletion candidates. Do not recursively delete cache/case
folders: their source manifests and historical metadata are retained.

Application requires a verified backup. A backup can first be made separately
using `--backup-only --backup-dir <new directory> --report <fresh plan>
--server-stopped`; application reuses it only if the live directory/fingerprint
and all backup checksums match. SQLite backup/integrity checks, original-byte
backups and metadata manifests provide exact rollback without separately backing
up hundreds of identical binary copies.

Missing originals, mismatched hashes, missing snapshots, ambiguous source
environments and changed citations stop the operation. Persisted snapshot
restoration and all candidate hashes are verified before any binary deletion.
Legacy unscoped conversations are assigned their proven original environment's
namespace; they are never relabeled as current-environment conversations.

### 2. Optional path migration, separately

Set the root in the PowerShell process before starting the application:

```powershell
$env:WC_STATE_DIR = (Resolve-Path '.\demo\state').Path
& '.\.venv\Scripts\python.exe' .\demo\app.py --wrs-chat
```

`WC_STATE_DIR` must be a nonempty absolute path. The process environment overrides
the same key in Git-ignored `demo/.env.state`, which currently preserves the
existing project state. If neither specifies it, Windows defaults to
`C:\wc-state`; other platforms use `~/.wc-state`. It controls local/WRS sessions,
the shared WRS library, extracted/vector stores, embedding caches and default
evaluation output. It does not relocate scenario originals, credentials or
generated browser assets. Restart after changing the environment.

After stopping the server, an optional separate migration command is:

```powershell
& '.\.venv\Scripts\python.exe' .\demo\state_config.py --migrate-from .\demo\state --to C:\wc-state --server-stopped
```

The destination must be empty and separate. Migration uses SQLite backups,
copies only catalog originals and needed history/vector/report data, imports
missing valid cache versions without copying the cache/case trees, and converts
legacy document snapshots to shared references. It never removes the source
state. **Migration does not clean the old project duplicates and is not a
substitute for the independently reviewed deduplication operation.** Verify
migrated history before considering any later removal of old state.

Validation: **316 tests passed in 111.102 seconds**. The cross-conversation
regression proves one binary download, one extraction and one stored original.
Cleanup tests use temporary fixtures only and verify historical evidence/citation
text after duplicate removal and restart, separate-version identity preservation,
protected inputs, stale-plan rejection and independent migration.
All 92 real historical snapshots from the dry run were also exactly converted
and restored in a temporary shared database without copying any original files
or modifying real history. Live metadata changed during inspection, so the
final plan was refreshed; stop the server and regenerate the plan if state
changes before approval/application.

### Approved real cleanup (2026-11-12)

The user confirmed the server was stopped and authorized real deduplication,
but not state relocation. The active root remains:

`C:\Users\777701\OneDrive - Seagate Technology\Desktop\project\demo\state`

After backup, a newly generated strict dry run was checked again rather than
reusing the earlier candidate list. The operation removed **319 original-file
copies / 358,955,038 bytes (342.33 MiB)**. The WRS directory now has **12
original files, zero duplicate groups/candidates and zero pending snapshot
conversions**. Its total logical size decreased from 425,454,318 to 43,349,086
bytes: **382,105,232 bytes / 364.40 MiB net**, including metadata compaction.
Backups occupy a separate private directory and are not included in that
source-directory reduction.

All 92 historical/case snapshots restored exactly, eight conversations and
1,350 citation sources passed validation, and all 21 catalog identity/provenance
rows and 12 canonical original hashes are unchanged. Reopening the application
conversation reader verified 17 historical snapshot reads across the dev and
windchill13 environments without network/model requests. Four legacy windchill13
conversation namespaces were corrected using their original source environment;
no content, citations or other conversation fields were changed. Environment
isolation is preserved: old-server history is not mixed into the dev session list.

The verified backup is
`C:\Users\777701\wc-backups\dedup-20261112-1537`; it contains 311 file/database
backups, the reviewed plan, manifest, cleanup result, post-cleanup audit and
`ROLLBACK.md`. With the server stopped, rollback is:

```powershell
& '.\.venv\Scripts\python.exe' '.\demo\deduplicate_state.py' --restore-backup 'C:\Users\777701\wc-backups\dedup-20261112-1537' --server-stopped
```

Rollback restores metadata/SQLite and reconstructs the exact 319 duplicate
paths from canonical backups, then verifies the original fingerprint. It was
tested on fixtures; it was not executed on the cleaned live directory.

Exact restart command, without changing storage locations:

```powershell
Set-Location -LiteralPath 'C:\Users\777701\OneDrive - Seagate Technology\Desktop\project'
$env:WC_STATE_DIR = 'C:\Users\777701\OneDrive - Seagate Technology\Desktop\project\demo\state'
& '.\.venv\Scripts\python.exe' '.\demo\app.py' --wrs-chat
```

The service remains stopped. Final full suite: **322 tests passed in 86.125
seconds** after the user released an unrelated exclusive lock on the original
parent input. No project inputs, retained library originals or whole directories
were deleted. No RAG/ranking changes.

Consider PostgreSQL later for multiple users, concurrent edits, production permissions, incremental Windchill synchronization, structured reporting and audit requirements. `pgvector` is optional and only needed if PostgreSQL is chosen for vector retrieval. It is not required merely because the application is a chatbot.

## Evidence and coverage boundaries

- AC → AD order and the seven downstream relationships come from the user. Link types, depth, lifecycle state, version selection and completeness outside that set have not been verified through an API.
- Paragraph-level diff is deterministic; change categories are case-specific, not a universal workflow classifier.
- Chat evidence retrieval uses lexical ranking plus embeddings when configured. Normal WRS indexes only exact task-selected versions lazily; original local-file mode indexes its supplied corpus at startup. Explicitly disabled embeddings are labeled lexical-only. Retrieval can still miss relevant excerpts, and no-match is not proof of no impact.
- A targeted question can include more context for that document. Broad impact questions require a separate result for all seven documents. Greetings send no document excerpts.
- Model answers concern selected excerpts. The 168-pair ledger covers **24 text differences × 7 files**, not exhaustive semantic review of every paragraph.
- No matching excerpt does not mean no impact. A cited source does not prove that the interpretation is correct; a business owner must review it.
- Images, OCR, diagram changes, layout, automatic numbering, headers, footers, footnotes and endnotes are not fully assessed. DOC extraction has additional table/textbox limits shown in the source panel.
- The model must distinguish ECN from PCA, applicability from wording, and operative requirements from revision history.
- Nothing is automatically updated, published, approved or written back to Windchill.
- Conversation and report exports contain source text. Handle them according to the original documents' access and retention requirements.

## Validation and VS Code tasks

```powershell
python .\demo\app.py --build-only
python -m unittest discover -s .\demo -p 'test*.py' -v
```

Focused tests cover real document extraction, parent diffs, citation integrity, complete requested coverage, provider-specific configuration, DeepSeek JSON mode, conversation persistence, explicit error handling, and local API restrictions. They do not measure business accuracy of a live model.

The Phase 4 full suite passed **303 tests** in 103.341 seconds. Fifteen new
evaluation tests cover metric arithmetic, invalid cases, source/version checks,
structured evidence locations, unchanged production ranking, persistent reports
and the offline/live command boundary. See [Evaluation](#evaluation) for the
separate embedding-only baseline.

Provider tests cover the Seagate gateway's request URL, model, token-limit parameter, schema mode, and explicit failures without endpoint fallback. They do not use the real `.env` token. The welcome screen now retains only the downstream-impact and revision-comparison cards; the 60-day example and document-question cards are removed, without removing those conversational capabilities.

The citation fix passed **36 targeted grounding, provider, session and HTTP tests**. Regressions cover evidence-free greeting schemas, source-ID constraints, document-specific citations, one validated correction, rejection after a second invalid answer, and no retry on transport errors. The authorized live checks described above are separate from fixture-based tests.

At the earlier citation checkpoint, the suite passed **95 tests**, including cache checksums/invalidation, exact-version routing, per-change impact citations, grouped comparison coverage, independent theme categories, exact word limits, deterministic source binding, one bounded correction and legacy-history compatibility. Historical real calls verified scoped Q&A, targeted and seven-document impact, and revision summaries; these are connectivity/source-linkage checks, not business-accuracy guarantees. The current comparison implementation also has a separately authorized live browser check using the user's original parent-version question.

The final live acceptance call was blocked by gateway HTTP 429 (rate/quota), so it is not reported as a final model-quality pass. An isolated, explicitly labeled UI fixture verified the final comparison renderer, full change accounting, source navigation, history restoration, QA/impact rendering, error display and narrow-screen layout without live model requests.

VS Code command palette → **Tasks: Run Task**:

- `Windchill demo: start`
- `Windchill demo: validate`
- `Windchill chatbot: model smoke test`

The chat UI needs the running Python server; opening the HTML through `file://` is not supported.

## Evaluation

From the repository root, one command evaluates lexical-only, semantic-only and
the **unchanged production hybrid ranker**, then saves a timestamped JSON report:

```powershell
& '.\.venv\Scripts\python.exe' .\demo\evaluate_retrieval.py --live
```

`--live` permits document/query embedding requests to the configured endpoint in
the server-only `.env`; there are no chat-generation or Windchill requests.
Stored block vectors are reused through the Phase 3 store. The default corpus is
the historical local scenario with the explicitly authorized frozen N/AY test
fallback, **not current M/AV evidence**. Production loading is unchanged.

For an offline lexical report:

```powershell
& '.\.venv\Scripts\python.exe' .\demo\evaluate_retrieval.py --modes lexical
```

Reports default to `evaluations` under the configured state root, currently
the existing `demo/state`. `--output-dir` changes
the destination. Each exclusive timestamped file contains Recall@1/3/5/10, MRR,
label-relative false-positive IDs/counts, per-case misses, top-ten IDs, first
relevant rank, source/case-definition hashes, model identity, timing and caveats.
MRR includes relevant hits beyond ten; recall does not count unreturned labels.
Reports contain no document excerpts or credentials. Failure is explicit: a
failed or missing mode is never presented as a completed baseline.

### Case data

The [five migrated smoke cases](./evaluation/smoke_cases.json) retain the
original queries and exact relevance anchors. Add or edit JSON cases without
changing Python:

```powershell
& '.\.venv\Scripts\python.exe' .\demo\evaluate_retrieval.py --live --cases .\my-cases.json --snapshot .\my-retained-case.json
```

`--snapshot` accepts a retained case containing the normal `case_id`, `parents`,
`children` and `changes` structure; it does not fetch new documents. The case
file contains `schema_version: 1` and a nonempty `cases` array. Example:

```json
{
  "schema_version": 1,
  "cases": [{
    "id": "duration-impact",
    "task": "impact",
    "parent": {"number": "P100", "old_version": "A", "new_version": "B"},
    "parent_change": {"change_id": "CHG-01"},
    "child": {"number": "D100", "version": "A"},
    "target_document_id": "D100_A",
    "query": "temporary process maximum duration",
    "expected": {"block_ids": ["P0001"]},
    "expected_impact_label": "needs update"
  }]
}
```

IDs must be unique filename-safe identifiers. Use `parent_change.text` instead
of `change_id` for a supplied change description. Optional `source_sha256` pins
the original bytes' recorded hash. Relevant evidence may instead/additionally
use `expected.locations`, for example `{"sheet": "FMEA", "row": 12}`,
`{"page": 3}`, `{"section": "Policy"}` or `{"location_contains": "6.3.3"}`.
Combined location fields must match the same block; separate locations are
unioned. All expected anchors/locations must exist in the exact snapshot.
`task: "qa_smoke"` permits cases without parent/change context. Expected impact
labels are retained for future evaluation, **not predicted or scored now**.

### Retained baseline (2026-11-12)

[Full JSON baseline](./evaluation/baselines/20261112T050852.954625Z-6f2405876dc6c9d48505.json):
five cases, `azure/text-embedding-3-small`, 512 dimensions, configured Seagate
gateway, 7.826 seconds total including corpus loading and embeddings.

| Mode | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | Label-relative FP@10 |
|---|---:|---:|---:|---:|---:|---:|
| Lexical | 0% | 20% | 40% | 40% | 0.1500 | 22 |
| Semantic | 0% | 40% | 40% | 60% | 0.2579 | 47 |
| Hybrid | 0% | 60% | 60% | 80% | 0.3063 | 46 |

Label-relative false positives at cutoffs 1/3/5/10 total **4/9/14/22** lexical,
**5/13/23/47** semantic and **5/12/22/46** hybrid. These mean blocks outside
the supplied labels, not proven irrelevant business evidence.

At ten, lexical misses all three child cases; semantic misses the parent
effectivity-end-date and child temporary-deviation cases; hybrid misses only
child temporary-deviation (the relevant block ranks 18). The miss is retained,
not fixed by a Phase 5 ranking change. This measures seed retrieval before
neighbor expansion/generation, not routing, generated answers or business
impact correctness. Five incomplete developer labels do not establish precision
or general accuracy; expand them with process-owner judgments and real FMEA
examples before making quality claims. No chunking, ranking, thresholds, fusion,
embedding text or reranking was changed.

## Phase 5 S0: diagnostics and offline task replay

[Diagnostics](./diagnostics.py) adds a context-local observer to existing calls.
New turns contain `diagnostics` with independent task/run IDs, exact environment,
number, version, original hash and object identity; stage timings/statuses;
ranking, expansion and final-source counts; character budgets and measurable
omissions; and actual/configured retrieval policy. No prompt, question, source
text, credential, authorization header or raw exception message is added to this
diagnostic object. Document identities are still sensitive metadata: redact
before sharing. Existing business turn/source content is not a diagnostic export.

- Stages distinguish `success`, `failed`, `not_executed` and `not_applicable`.
  Overview summaries, comparisons and metadata-only answers explicitly mark
  retrieval `not_applicable`; configured embeddings do not prove a retrieval call.
- Timings are inclusive and nested, not additive. Retries retain their attempt
  count and failed-attempt count; they do not create new retry policies.
- Provider token counts are `reported` only when supplied; absent usage is
  `unknown`, and missing individual counters are null/unknown. No token estimates
  are made. The total input-token budget remains `unknown`, not a guessed limit.
- Lexical/hybrid eligibility, Top-K, seed/neighbor expansion and character/item
  caps remain unchanged. No extra model, embedding or Windchill calls are made.

[Task evaluation](./evaluate_tasks.py) is separate from the Phase 4 retrieval
harness. [Synthetic format examples](./task_evaluation/cases.example.json) cover
summary, QA, comparison and impact with task-specific quality fields. Unannotated
fields remain `unlabeled`; even supplied judgments remain `not_evaluated` until an
appropriate scorer or business review is provided. Retrieval Recall is not a
summary/impact quality score. The examples describe contracts, not live cases or
a new corpus runner.

To replay one authorized saved turn from the project root, substitute its exact
IDs and choose a new output file outside retained state and Git:

```powershell
& '.\.venv\Scripts\python.exe' '.\demo\evaluate_tasks.py' `
  --directory '.\demo\state\wrs-chat' `
  --session '<32-hex-existing-session-id>' `
  --turn '<32-hex-existing-turn-id>' `
  --report "$env:TEMP\wc-s0-redacted-report.json" --redact
```

This only rehydrates verified historical references and recomputes selection
from the saved plan. It does not reroute, download, parse, recompute diff, generate
an answer or rerun citation validation. It opens SQLite read-only/immutable,
refuses a live WAL or inconsistent identity, and refuses hybrid-vector rebuilding.
Before/after inventories must match. Reports are exclusive-create; a parity
mismatch is recorded with exit code 2, not presented as a quality pass.
The existing state path/pin is unchanged; this command does not migrate state.

Validation: **18 new S0 tests**, **226 related tests passed in 37.294 seconds**,
then **340 full-suite tests passed in 89.697 seconds** with external network
connections denied and test state isolated. The authorized seven-document
summary failure and two historical QA turns reproduced the saved source
IDs/order/text. The summary still has 21 seeds, 28 expanded blocks, 24 final
sources and 526 text characters; it is deliberately not fixed in S0.
All 363 retained-state files, 12 shared originals and the old retrieval baseline
remain byte-identical to the pre-S0 inventory. Private inputs/reports are not
added to Git.

The new immutability regression also exposed repeated writes of an existing
snapshot's `generated_at`. Equivalent snapshots now reuse the existing bytes;
an identity collision stops explicitly without overwriting history. Unexpected
errors cannot attach a new diagnostic to a previous turn. No deduplication
identity, source ID, environment partition or selection algorithm is changed.

## Phase 5 S1: independent derived structure, not a new answering strategy

[Structure views](./structure.py) map existing immutable blocks to outline
sections/paths, content roles and table/sheet/row/header associations. They are
**not imported or consumed by routing, selection, ranking, embedding, diff,
impact, prompts or final sources**. The only entry point is the explicit
[offline builder](./build_structure.py); there is no automatic production write
or path migration.

- DOCX uses retained styles/locations first. An optional checksum-verified
  original supplies style inheritance, outline levels, repeated table-header
  flags and grid overlap. Its complete paragraph text/style/location sequence
  must exactly match retained blocks before metadata can be used.
- Roles are `body`, `revision_history`, `approval_cover`, `table_of_contents`,
  `references` or `unknown`. Each inference records its evidence. Only exact
  standalone labels on structural headings establish semantic section roles;
  explicit semantic styles apply to individual blocks. There is no first-N
  exclusion or substring-based revision-history region. Ambiguous unstyled
  labels remain candidates, not invented sections or reliable boundaries.
- XLSX keeps physical rows, including banners. Header associations verify the
  existing embedded header projection against unique ordered native/merged cell
  values and point back to retained row blocks. Repeated/ambiguous labels remain
  unknown. They do not prove a business table boundary or data-row role.
- DOC/PDF standalone Purpose/Scope/Procedure labels are low-confidence candidates
  only. Hierarchy and semantic regions remain unknown; no DOC table recovery,
  OCR, conversion, parser replacement or visual completeness claim is made.

Cache keys include exact source origin/number/version/hash/object/document ID,
parser version, an exact representation digest, structure policy version/rules
and whether verified original metadata was available. Task roles do not redefine
source identity. Historical parser options that were not saved remain unknown.
Different environments/versions/policies cannot share a cache entry. Corrupt
entries fail explicitly; `StructureCache.get_or_build(..., rebuild=True)` is an
explicit derived-only rebuild, not an original-file rewrite.

All ranges reference existing block IDs. Character offsets use **zero-based
Python Unicode code points, start inclusive/end exclusive**, relative to the
unchanged block text, not bytes or UTF-16 units. This version maps whole blocks;
Unicode bounds, section ranges, ancestry, ordering and header references are
validated. Unknown structure never removes a block.

To build authorized retained views, substitute exact IDs and keep private
outputs outside both retained state and the Git workspace:

```powershell
& '.\.venv\Scripts\python.exe' '.\demo\build_structure.py' `
  --directory '.\demo\state\wrs-chat' `
  --session '<32-hex-existing-session-id>' `
  --turn '<32-hex-existing-turn-id>' `
  --cache "$env:TEMP\wc-s1-structure-cache" `
  --report "$env:TEMP\wc-s1-structure-report.json"
```

Sidecars can contain private heading text; do not commit them. The aggregate
report omits raw body text and uses `classification_quality: unlabeled`.
`confirmed_sections` counts mapped outline/style nodes, **not business-verified
chapter accuracy**; `unknown_role_blocks` counts unclassified blocks.
`unknown_table_header_blocks` counts mapped tables without reliable headers;
`unrecoverable_table_structure_blocks` separately records DOC/PDF blocks whose
table structure itself is unknown. A zero in the first field does not prove
there are no tables.

Validation: **20 new tests**, **107 related tests passed in 19.311 seconds**,
then **360 full-suite tests passed in 108.924 seconds**, with external network
blocked and test state isolated. Seven actual views rebuild byte-identically.
The three S0 controls retain identical source IDs/order/text: summary 24/526
sources/characters, QA 3/348 and QA 24/2250. All existing Python code, 363
real-state files, 12 originals and old evaluation assets retain their pre-S1
hashes. No private originals/conversations/sidecars are added to Git.

All 1,921 retained blocks map back, but 1,429 roles remain unknown. In particular,
FMITW015 P0045/P0047/P0085 match Purpose/Scope/Procedure as textual candidates;
its 121-block DOC representation does not establish heading levels, ranges or
complete Word content. At the S1 checkpoint S2-S6 had not started. The subsequent
authorized S2-S5 implementation is recorded at the top of this guide; unknown
regions remain in scope and business review/labels are still needed.
**No real-summary quality improvement is claimed by the offline tests.**

## Main implementation files

- [documents.py](./documents.py): read-only DOCX/DOC extraction.
- [structure.py](./structure.py), [build_structure.py](./build_structure.py): independent opt-in structure sidecars and authorized offline reporting.
- [analysis.py](./analysis.py): parent diff and baseline evidence ledger.
- [retrieval.py](./retrieval.py): local binary embedding cache, lexical/semantic rank fusion and per-change candidates.
- [evaluate_retrieval.py](./evaluate_retrieval.py): data-driven three-mode evaluation and timestamped reports.
- [evaluation/smoke_cases.json](./evaluation/smoke_cases.json): versioned relevance labels for the five historical smoke queries.
- [deduplicate_state.py](./deduplicate_state.py): read-only hash-based plans and explicitly approved reference-safe duplicate cleanup.
- [state_config.py](./state_config.py): configurable state root and separate non-destructive migration.
- [chat.py](./chat.py): query context, citation validation and local conversation files.
- [llm.py](./llm.py): server-only configuration and model requests.
- [app.py](./app.py): localhost HTTP API and static UI.
- [web/](./web/): English conversation interface, source drawer and in-chat deterministic change comparison.

Next, run the greeting-only connection check yourself, then have a process owner assess an actual impact answer against a known historical change. Only after that should this prototype be expanded to live Windchill relationships or production storage.
