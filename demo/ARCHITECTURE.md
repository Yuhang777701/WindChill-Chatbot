# Windchill Document Chatbot: Current Architecture and Implementation

Updated: 2026-11-23. This document describes the current code, not an as-yet-unimplemented production architecture.

## 2026-11-23: Send the original file directly for single-document summaries

- For a single-document summary, when the model and gateway match, the original saved `.doc`, `.docx`, `.xls`, `.xlsx`, or `.pdf` from the account workspace document library is sent directly to GPT-6 Luna as a single `/responses` file input. Single-document Q&A, multi-document summaries, other models, and formats unsupported by the application still use the existing body-text extraction and text-window flow.
- The original file must be found by exact document number/version in the current WRS workspace, with its origin, object ID, version, SHA-256, and byte count checked again. Local paths supplied by the browser are not accepted, nor are files from another account or substitute versions.
- File summaries do not require the model's quoted passages to match locally parsed text exactly. If a quotation matches a body-text block, the finding still displays a paragraph citation; if it does not match, the finding remains in the summary but has no paragraph citation. An unreadable file or incomplete model response still causes the summary to fail; it does not silently fall back to multiple window requests.
- Currently only the explicitly configured GPT-6 Luna gateway and the five document formats supported by the application are allowed. The existing 20 MiB format policy still limits attachments, but base64 increases request size. Actual gateway support for each format, attachment limits, and behavior with large or complex files remain unverified; synthetic tests of structured Responses requests do not constitute acceptance by the real server.

## 2026-11-11: Integrate OAuth into the main application instead of the everyday browser bridge

- The user chose a single-process, single-port approach: `python .\demo\app.py --wrs-chat` serves chat at `http://localhost:8501/` and receives `form_post` at the registered `/callback`. First stop the standalone OAuth Probe occupying the same port.
- Login starts on the chat page; after corporate login/MFA, the user returns to chat. The authorization code, state, ten-minute validity period, and one-time callback validation from [oauth_probe.py](./oauth_probe.py) are reused. Secret, code, and token are not stored in the frontend.
- [wrs_oauth.py](./wrs_oauth.py) manages a single user's in-memory tokens, MSAL account cache, silent renewal, and logout. Login is required after startup or restart; local logout does not delete sessions/files or sign out of corporate browser SSO.
- At this stage, a SHA-256 workspace key is calculated from the verified Microsoft authority and MSAL `home_account_id`; public status does not return the raw account identifier. Sessions, the library, snapshots, download cache, content store, and retrieval index are each located under `wrs-chat/workspaces/<account-hash>/`. Switching accounts clears in-memory workspace references; logging back in restores that account's history.
- Legacy shared directories have no account ownership, remain unchanged, and are not migrated automatically. Current isolation does not revoke cached access after permissions are downgraded: previously downloaded files remain readable in the same account workspace. Cache permission revalidation/cleanup must be addressed later; this PoC is still not a production multi-user security boundary.
- Current main path: chat UI → restricted model plan → `WrsConversation` → `WrsClient` → `OAuthConnection` → backend HTTPS ****** → WRS JSON / Structure XML / original files → existing version, scope, citation, and integrity checks. Ordinary chat and reuse of existing local sources are preserved.
- DocMgmt defaults to `/Windchill/oauth/servlet/odata/v5/DocMgmt` on the same server; Structure defaults to `/Windchill/oauth/servlet/rest/structure/objects`. Explicit startup arguments can override these same-origin root paths. The document domain version is not guessed from PTC v4, and failures do not trigger attempts to use browser cookies or alternate paths.
- After login, the `Documents` entity set in DocMgmt `$metadata` is checked separately. The UI distinguishes token acquisition from API verification; HTTP 401/403/404, login HTML, and certificate/network errors are reported explicitly. An earlier successful PTC service-directory request cannot substitute for acceptance of actual document reads.
- Pagination, exact version resolution, structure queries, cached-file retrieval, and the budget-wrapped client all use the same explicit API root paths. File provenance records the actual DocMgmt version rather than hard-coding v5.
- Data/XML requests do not follow redirects. File downloads follow at most five redirects, checking the same HTTPS Windchill host and path at every hop; tokens are not forwarded to other hosts. The existing 20 MiB file-size, Word-format, hash, pagination, and task-budget constraints remain.
- The old browser bridge, its cross-origin routes, scripts, and tests have been retired. The original local-file mode remains on 8765 and does not depend on OAuth. Missing historical originals use test snapshots only when `--historical-fixtures` is explicitly specified, with a page notice.
- This remains a trusted, single-user, local-machine PoC, not a production multi-user identity-isolation scheme. The user must validate actual DocMgmt, structure, and file access in an authorized environment; synthetic tests cannot stand in for verification of server-side permissions and API availability.
- Actual acceptance for this change: the user logged into the main application, the page showed `Windchill OAuth connected`, and ST1126-2 metadata and direct downstream documents were queried successfully. A locally persisted session confirmed `metadata`, `tree_list`, and `document_qa` as completed; CC0302 AE.4 file evidence recorded `acquisition=downloaded`, 1,811,685 bytes, and a saved library file. This validates a sample path, not permissions for every object or long-term renewal.
- Testing found that the browser still marked the OAuth 303 return to the home page as cross-site navigation. Only top-level document navigation to the chat home page is now allowed; APIs, login initiation, iframes, and logout still strictly check local origin. Network-free regression tests were added.

The November 9 and earlier sections below record the evolution of the features. Statements there that data is "still fetched through the browser" or that "OAuth has not yet been integrated" do not supersede this section.

## 2026-11-09 Query orchestration upgrade: complete targets and composable steps

- Batch or combined metadata/relationship requests enter `tool_task` and are no longer constrained to a single root document. The model produces one restricted, complete query plan; Python executes every target in each step without another model call per file. "Query seven files separately" and "you choose the order" cannot be reduced to querying only the first file.
- `metadata` and `relations` can be combined into a bounded dataflow of at most four steps, using all initial targets, successful roots from the previous step, roots with nonzero relationship counts, or deduplicated actual child files. Each step queries direct relationships only; it does not execute arbitrary model code, URLs, writes, or automatic unbounded recursion.
- [wrs_tasks.py](./wrs_tasks.py) was added for plan constraints, document groups, per-item targets, budgets, programmatic completion checks, and bounded model summaries. [wrs_chat.py](./wrs_chat.py) reuses existing exact version resolution and the Structure API; comparison, impact, and body-text citation validation were not rewritten.
- A session's `read_task` separately persists targets, exact versions, required steps, successful/failed/pending items, errors, and retrieval times, saving after each completed item. Known targets survive clarification or planning failures rather than depending only on the last four chat turns. Later resumptions retain successes and retry only failed/pending items; once an earlier step recovers, the scope of subsequent filters is recalculated.
- A missing or unauthorized individual item does not block the others. Expired login, initial connection failure, or a budget limit stops the current attempt and preserves remaining targets; unqueried items are not counted as zero, and partial results are not labeled complete.
- Limits are 12 targets per step, four steps per task, and 60 source API requests per attempt, with a 90-second retrieval budget checked between requests; in-flight requests may return later. Pagination and exact-ID batches count toward requests; the initial login check is counted separately. If expanded targets exceed the limit, the complete pending scope is reported explicitly instead of presenting only the first few items as the whole set.
- English task evidence cards display each item's version, status, counts, complete expandable lists, and errors. They persist across reopening sessions, restarting the service, and JSON export. The model receives only bounded summaries; the program checks completion of every step independently and cannot be made to stop early by the model.
- This remains a bounded, composable, result-driven read-only query plan, not an unbounded autonomous Agent. This iteration does not integrate embeddings, advance OAuth, replace the framework, or add a second level of impact analysis. Ordinary relationship-level browsing remains separate from business impact levels.

## 2026-11-09 Phase one: separate execution facts from answers

- Metadata queries and file acquisition for the current request are recorded separately as `execution_evidence`, passed into Q&A, the compact comparison prompt, and impact-analysis context, and saved in the session and JSON export. An English `Execution details` panel shows them independently of whether the model mentions them.
- File acquisition distinguishes downloads actually performed in this request, library reuse, file-cache reuse, and existing snapshots. Explicit refresh bypasses both kinds of file cache; the original acquisition time is not presented as the current download time. A version is marked as the latest visible version only when the exact object queried for metadata in this request matches the analyzed file.
- If download or analysis fails, only completed retrieval steps are confirmed; no successful analysis is returned. Existing snapshots and citations are retained. The indiscriminate "refresh if you need the latest" warning was removed.
- Fixed UI text, progress, and errors are in English; answer bodies, titles, clarifying questions, and model-generated follow-up suggestions switch between Chinese and English according to the current question. Original quotations and server identifiers are not translated.
- This phase does not integrate embeddings, add a second level of impact analysis, introduce an Agent framework, or advance OAuth. Version comparison and first-level impact analysis retain the existing deterministic diff and citation-validation flow.

## 2026-11-09 Update: development environment and API relationship queries

- The default WRS server changed to `windchilldev`, still reusing a logged-in browser session; OAuth was deferred that week and backend token authentication was not introduced.
- `WrsClient` uses DocMgmt v5 and includes `VersionID` in query fields. Numeric iterations and object IDs are read from the current server, not reused from `windchill13` data.
- Page-tree `TREE_READ` and the browser `tree` task were removed. Relationships moved to Structure REST: XML is requested explicitly; node IDs, root IDs, direct paths, usage links, and permission gaps are validated; WRS metadata is then retrieved using the exact OR IDs returned.
- Routing plans gained `root` and `direction`. Any visible document can be a root; the downstream label maps to where-used / `ancestors`, and upstream maps to used documents / `descendants`. This does not automatically imply business impact.
- Each relationship step queries one level of direct relationships. A follow-up asking for a node's child files queries that node as a new root. Combined requests can chain several bounded steps; directions are fetched separately, without an unbounded recursive scan.
- Document Q&A and downloads need not belong to the ST1126-2 list. The nine uploaded original files reflect the current environment's data, not a download allowlist. Objects with no available body can still be queried for metadata/relationships, but body retrieval fails explicitly.
- The library is filtered by server, cache provenance is checked, and session IDs are bound to the server to avoid silently reusing old objects after switching environments. Existing files and snapshots are not deleted.

For the current retrieval path, see the opening section and the [usage guide](./README.md#daily-startup-with-oauth); the old browser retrieval path has been retired.

The earlier local example and November 2 design notes below are retained as historical background. Their fixed ST1126-2 scope, page-tree reads, and old-environment versions do not supersede the updates above.

2026-11-02 chat redesign: the WRS entry point moved to structured model routing instead of forcing every question into one of three flows with keywords. The model can choose ordinary conversation, metadata, Document Tree counts/lists, specified-document Q&A, version comparison, impact analysis, or a follow-up based on the previous answer. Tool results return to the model to compose an answer; Python executes allowlisted read-only operations, validates document numbers/versions/tree scope, and preserves source validation. This is a constrained JSON tool plan; it does not rely on model-generated arbitrary URLs or commands. The browser bridge had not yet been converted into a persistently installed extension.

Execution path: chat UI → `WrsConversation` → model generates a restricted tool plan → Python validates and dispatches → backend `OAuthConnection` reads WRS/Structure APIs or retrieves a specified cached file → `analysis.build` / `ChatService` → model composes final wording → citation/scope validation → local JSON session and snapshot. Ordinary chat skips Windchill; tree and metadata queries do not download bodies; body-text Q&A retrieves only selected files; comparison and impact analysis retrieve the corresponding parent/child documents as needed. Model gateway or WRS failures record the failing stage without fabricating an answer. The code from this iteration still awaited user acceptance in the web UI.

The earlier `--browser-files` manual import and `--wrs` standalone Edge login modes have been retired and are no longer supported paths. Statistics and startup behavior in the original example below assume local mode.

## 1. In one sentence

This is a **read-only, locally document-driven PoC that automatically identifies question types and generates source-backed answers through the corporate model interface**:

- For document content questions, it uses hybrid lexical and semantic retrieval to find relevant paragraphs before answering.
- For parent-document version differences, the program first computes a deterministic diff, then the model groups major changes; the program attaches citations and secondary changes.
- For downstream impact questions, it retrieves evidence within the confirmed child-document scope for each parent change, then the model explains potential impacts.

**Textual changes, candidate evidence, model interpretations, and business confirmation are separate layers. The model does not decide actual parent-child relationships or automatically modify controlled documents.**

## 2. Current file scope and authoritative boundaries

Inputs are fixed by [scenario.json](./scenario.json):

| Role | Current file |
|---|---|
| Old parent version | ST1126-2_AC.docx |
| New parent version | ST1126-2_AD.docx |
| Downstream | 10404100_V, CC0302_AE, D0000153955_AH, FMITW015_D, QPR00029_N, RPSGL001_AC, RQIDC001_AY |

The original local snapshot contains nine files and 4,029 extracted paragraphs. Their version order and downstream list were confirmed by the user. API chat mode separately records live object versions, status, and tree provenance; in WRS, QPR00029 is M.9 and RQIDC001 is AV.4, and the N and AY in local filenames cannot replace those versions.

Currently absent:

- Continuous background synchronization, verification of the complete relationship graph, or lifecycle-based effective-state decisions;
- Automatic discovery of every downstream relationship;
- Multi-user permission filtering, enterprise audit, or approval integration;
- PostgreSQL, pgvector, or a separate vector database.

D2000034047 and D2000034046 are referenced by the new parent document, but their original contents were not supplied. The system can report that references were added; it cannot invent rules in those work instructions.

## 3. Do not confuse the two kinds of "model"

| Location | Current role |
|---|---|
| VS Code coding assistant | Helps developers inspect and write code; switching it does not automatically change this application's configuration |
| Chatbot chat model | Selected by server-side environment variables or local configuration; currently `azure/gpt-4.1-mini` |
| Chatbot embedding model | Currently `azure/text-embedding-3-small`, with 512 dimensions |

The application calls the corporate GenAI gateway at `https://models.agents.seagate.com/v1` using an OpenAI-compatible protocol:

- `/chat/completions`: task routing, answer generation, and one structural/citation correction if needed;
- `/embeddings`: vectorization of paragraphs and retrieval queries.

Actual configuration is read on the server; environment variables take precedence over local files. Credentials are not sent to the browser, saved in sessions, or committed to Git. DeepSeek protocol support also exists, but failures do not automatically switch providers or addresses.

## 4. Overall structure

```text
Original DOCX / DOC + scenario.json
                 |
           documents.py
       Extract paragraphs, locations, file hashes
                 |
            analysis.py
       Deterministic AC/AD diff, classification, baseline pairing
                 |
       +---------+----------------------+
       |                                |
retrieval.py                      Local case snapshot
Lexical index, vector cache       Original text, diff, source metadata
       |                                |
       +---------------+----------------+
                       |
                  app.py
          Local HTTP server / API
                       |
Browser question -> chat.py -> task routing in llm.py
                       |
          Backend validates task, document versions, and change IDs
                       |
       +---------------+----------------+
       |               |                |
   Document Q&A    Parent version     Downstream impact
   Hybrid retrieval comparison       analysis
                   Deterministic diff  Hybrid retrieval per change
       |               |                |
       +---------------+----------------+
                       |
              Model composes answer + backend validates
                       |
           Local JSON session -> English chat UI
```

The application listens on local `127.0.0.1:8765` by default; a development feature instance can use `8766`. This is a local service, not a deployed enterprise web platform.

## 5. Responsibilities of Python and frontend files

| File | Responsibility |
|---|---|
| [documents.py](./documents.py) | Read-only parsing of DOCX XML and legacy DOC text streams; produces paragraph IDs, locations, styles, warnings, and file SHA-256 |
| [analysis.py](./analysis.py) | Paragraph/word-level diff, current-case classification, offline lexical-retrieval baseline, and change-to-child-document pairing |
| [retrieval.py](./retrieval.py) | Binary vector cache, lexical/semantic rank fusion, context adjacent to changes, and candidate-ledger refresh |
| [llm.py](./llm.py) | Server configuration, routing schema, separate version-comparison schema/prompt, general Q&A/impact schema, and model HTTP transport |
| [chat.py](./chat.py) | Orchestrates a Q&A turn, validates routing, assembles evidence, deterministically binds comparison citations, validates answers, and saves sessions |
| [app.py](./app.py) | Startup build, model/index initialization, and local HTTP API and static assets |
| [probe_model.py](./probe_model.py) | Configuration check and model connectivity test with explicit `--live` |
| [evaluate_retrieval.py](./evaluate_retrieval.py) | Five retrieval smoke cases with explicit `--live`; not a business-quality evaluation |
| [test_demo.py](./test_demo.py) | Regression coverage for extraction, diff, scenario, and source anchors |
| [test_chat.py](./test_chat.py) | Regression coverage for routing, comparison, hybrid retrieval, citations, model transport, sessions, and HTTP |
| [web/index.html](./web/index.html) | Page structure, welcome area, input box, and source-text drawer |
| [web/app.js](./web/app.js) | Session API, rendering different answer types, citation navigation, side-by-side comparison, and export |
| [web/style.css](./web/style.css) | Desktop/narrow-screen layouts, diffs, and answer styling |

Dependencies are light: the Python standard library plus `olefile` for parsing legacy DOC. No additional Agent framework or database service was introduced.

## 6. What happens at startup

1. Read the scenario and extract two parent versions and seven child documents.
2. Compute paragraph differences and word-level insertions/deletions, producing `CHG-xx` IDs.
3. Generate the local case snapshot and offline lexical candidate pairings.
4. Initialize the model client according to configuration.
5. If embeddings are enabled, check the vector cache; rebuild it if text or model identity has changed.
6. Refresh the static per-change retrieval ledger, initialize chat, then listen on the local port.

Thus, **startup does not generate chat answers, but may still make embedding requests when hybrid retrieval is enabled**. Even if the paragraph cache hits, the current static-ledger refresh embeds change queries; a completely network-free warm start has not yet been implemented.

If embedding initialization fails, the error is recorded explicitly and status shows lexical mode instead of pretending hybrid retrieval is active. Once hybrid retrieval is enabled, a query-embedding failure in a turn is saved as an explicit error rather than silently producing a substitute conclusion.

`--build-only` builds only the offline lexical snapshot and makes no model requests.

## 7. Entry to a chat turn and follow-ups

The browser sends only the case ID, session ID, and question. Users do not have to choose a Task or Document.

Automatic routing uses:

- The current question;
- The catalog of available document versions and roles;
- Available change IDs, titles, and categories;
- Summaries and scope of the last three successful turns, plus the change IDs corresponding to comparison topics.

Routing returns `mode`, `document_ids`, `change_ids`, a separate retrieval question `query`, and possibly `clarification`. The backend validates ID allowlists, duplicates, task scope, and field types.

| Route | Purpose |
|---|---|
| `document_qa` | Q&A about document content |
| `change_summary` | Comparison of the fixed parent versions |
| `impact_analysis` | Potential downstream impact of parent changes |
| `conversation` | Greetings or ordinary conversation without document retrieval |
| `clarification` | Ask one clarifying question first if a version does not exist or a reference is genuinely ambiguous |

A new explicit question overrides the previous scope. Follow-ups can inherit documents, versions, and changes. Comparison answers also provide subsequent routing with topic titles and their `CHG` associations, not just a vague summary.

Routing and answer generation use the same last three successful turns. History is not unlimited memory; generation limits the length of each turn's summary. Routing errors do not silently fall back to keyword guessing; explicit task and document parameters in the old API remain compatible.

## 8. Path one: parent-version comparison

### 8.1 The program first determines "what changed"

[compare](./analysis.py) uses `difflib.SequenceMatcher` to align sequences of extracted paragraphs; [word_diff](./analysis.py) then marks word and whitespace insertions/deletions within changes.

This is a deterministic text comparison, not a use of RAG to "find" differences between parent documents. RAG is not a substitute at this stage.

The current case yields 24 raw difference blocks:

| Display type | Current count | Source |
|---|---:|---|
| Primary body-text candidates | 8 | 5 requirement, 1 reference, 2 terminology |
| Approval/history | 8 | administrative |
| Editorial/contents | 7 | editorial |
| Requires verification | 1 | unclassified |

**24 is the number of text blocks, not 24 independent business requirements; eight primary candidates do not mean eight confirmed impacts.** Change IDs locate blocks within the current snapshot and are not guaranteed to remain the same across snapshots after document updates.

### 8.2 The model groups only primary body-text candidates

Version comparison has its own `COMPARISON_PROMPT` and dynamic schema; it no longer reuses the downstream-impact report.

The main evidence sent to the comparison model is:

- Parent-version identities and comparison order;
- IDs, types, and old/new source mappings of primary candidates;
- Actual old/new paragraphs associated with those changes;
- Counts of secondary changes and notice of missing referenced files.

The entire approval history, editorial differences, and unrelated adjacent paragraphs are no longer sent, nor are full-text copies repeated for every change. Current primary candidates must be grouped into at most six topics; the topic count is not hard-coded to four, and each CHG is not forced into its own main finding.

For the current case, offline measurements show comparison evidence shrinking from approximately 76,323 to 11,295 characters; the model actually receives eight primary changes and 16 original paragraphs. Sessions still retain all 24 differences and 61 direct sources. These are character counts in the current evidence JSON, not token counts or a general performance guarantee.

The model returns:

```text
title
summary
change_groups[]
  title
  before
  after
  change_ids[]
limitations[]
follow_up_questions[]
```

The model is responsible for concisely describing "before" and "after" and grouping by meaning; it is **not free to choose citations, change classifications, or invent explanations of approval history**. Added references, terminology changes, and requirement changes cannot be mixed into one topic. The backend checks a maximum of 60 whitespace-separated words per side rather than relying on the prompt alone.

### 8.3 The program binds citations and preserves all changes

[bind_comparison_sources](./chat.py) uses the valid change IDs selected by the model to:

1. Bind exact old and new sources for every change in that topic;
2. Generate deterministic secondary groups for administrative, editorial, and unclassified differences;
3. Pass them to [validate_comparison](./chat.py) for completeness checks.

Validation requires:

- Every change in the turn's scope appears exactly once, with no omissions, duplicates, or additions;
- At most six primary topics and at most one group per secondary type;
- Types are not confused, and unclassified differences cannot masquerade as editorial changes;
- Modified items include that change's old and new sources;
- Additions/deletions require only the side that actually exists;
- Citations cannot come from other changes or paragraphs not supplied.

The model request schema does not accept `citations` or `kind`; the program generates them and validates the final result. **This does not arbitrarily patch citations onto a wrong answer: it links selected changes to their deterministic diff sources. Nor does it prove the model's textual interpretation is correct.**

### 8.4 How the UI presents the comparison

By default, it first shows a short overview and primary topics. Each topic presents Before / After side by side, with citations alongside the corresponding version.

Administrative/editorial differences are collapsed by default; unclassified content has a separate prompt to verify the original text. The complete raw diff can always be expanded and is saved with the turn. Reloading history does not regenerate or overwrite old answers.

Legacy sessions still use the old rendering branch; they are not forcibly migrated or deleted.

## 9. Path two: document-content Q&A

The flow is:

```text
Resolve question and follow-up -> confirm document/version scope
-> lexical + semantic candidates -> deduplicate, expand adjacent paragraphs
-> model answers from excerpts -> validate citations
```

If no file is specified, all inputs can be searched. If only the parent document number is given, no version is specified, and history does not resolve it, both versions can be searched with their sources distinguished; one version cannot silently replace the other.

Current retrieval parameters:

- First select the top eight seed paragraphs within scope;
- Expand adjacent paragraphs, up to 24 blocks;
- Total evidence-text budget: 23,000 characters.

Document Q&A does not output a list of parent changes or downstream impact cards. Answers must cite sources when retrieval provides them and explicitly say when evidence is insufficient; "no match found" does not mean the requirement is absent from the document.

## 10. Path three: downstream impact analysis

The deterministic parent diff is retained first, then a separate query is built for each selected change:

```text
User question + old/new text of parent change + necessary adjacent parent paragraphs
                    |
        Search the specified child or the seven confirmed children
                    |
      change_id -> document_id -> source_ids
                    |
          Model explains relevance, potential impact, and insufficient evidence
```

By default, body-text requirement, reference, and terminology changes are analyzed; explicit `CHG-xx` selection is also supported. The model is not forced to analyze every raw difference each time.

Currently, broad-scope retrieval selects the top two candidates per change/document; when downstream scope is explicitly limited, it selects the top three. Candidates are retained round by round so the first change cannot consume the entire budget. The per-child-document evidence budget is 6,500 characters for broad scope and 23,000 for explicitly limited scope.

Each potential impact must:

- Identify the specific parent change;
- Cite the original parent text for that change;
- Cite original child text actually retrieved for that change/child-document pair;
- Include the corresponding change in the parent-change summary.

Every specified child document must be covered, including an explanation for files with insufficient evidence. Broad-scope answers limit each document to at most three major impacts; **this does not mean every candidate has been exhaustively reviewed or formally approved**.

For example, the "60-day default and up to 365-day extension" must be checked against applicability, ECN/PCA, and Cloud System exceptions; comparing the two numbers alone cannot establish a conflict.

## 11. Hybrid retrieval and vector cache

Lexical retrieval excels at numbers, terms, and exact wording; embeddings capture similar meanings expressed differently. Weighted reciprocal-rank fusion currently combines:

- Lexical weight 0.45;
- Semantic weight 0.55;
- Rank constant 60;
- Minimum cosine similarity of 0.2 for semantic candidates.

These are PoC parameters, not parameters proven optimal using a business-labeled dataset.

Normalized float32 paragraph vectors are stored in a local binary file. The cache is bound to the case, endpoint/model/dimensions, paragraph keys, text hashes, and vector checksum. Corruption raises an explicit error; text or identity changes trigger a rebuild.

Paragraphs are currently the main retrieval blocks. DOCX styles and table locations are retained, but **full section-tree retrieval, table semantics, and balanced recall across versions have not yet been implemented**. Expanding adjacent paragraphs is not equivalent to understanding an entire section.

## 12. Validation, call counts, and errors

Automatic Q&A generally routes once and then generates an answer; retrieval also calls embeddings when needed. Clarification uses only the routing result, without an additional answer-model call.

| Stage | Current limit |
|---|---|
| Routing | 30 seconds, at most 1,200 output tokens |
| Query embedding | At most 30 seconds per call; batches of at most 192 items |
| Answer | At most 100 seconds per call; comparison usually 6,500 output tokens |
| Broad-scope impact answer | 10,000 output tokens, with per-card length limits |
| Validation correction | At most once, using the same evidence and model address |
| Browser wait | 290 seconds; not token-by-token streaming |

Invalid structure, scope, or citations may be corrected once; if the second attempt is still invalid, an error is saved. Authentication, quota, network, and gateway errors are not automatically retried or switched to another provider.

Server-side source binding for comparison solves structural association; general Q&A and impact analysis still validate model-output sources. **No form of citation validation replaces item-by-item verification of business facts.**

## 13. Data storage and interfaces

| Data | Storage |
|---|---|
| Original documents | Provided with authorization outside the repository; local input directory is Git-ignored |
| Scenario and explicit versions | [scenario.json](./scenario.json) |
| Extracted original text, diff, baseline ledger | Generated local web snapshot; not committed to Git |
| Vectors | Local private binary cache; not committed to Git |
| Sessions | Local JSON containing model identity, routing, answers, sources, comparison diff, errors, and correction records |
| Credentials | Server-side environment variables or local configuration; not committed to Git |
| Historical manual-review records | Retained in old browser storage; currently no editing, import, or export entry point |

Main endpoints are `/api/status`, `/api/case`, `/api/sessions`, `/api/sessions/{id}`, and `/api/chat`.

The case ID derives from input-file hashes and scenario configuration. Sessions from a different input snapshot cannot masquerade as the current case; the same session also cannot generate two answer turns concurrently. Sessions use temporary-file replacement to avoid leaving half-written JSON on ordinary writes.

Local JSON suffices for the current single-user PoC. A database and deployment design can be developed when multi-user permissions, incremental synchronization, auditing, and concurrent transactions are required; there is no need to copy the entire Windchill relationship graph merely to "use RAG".

## 14. Current UI

- The sidebar retains Chat, Sources, new session, and history.
- The input box does not show Task / Document options.
- There is no longer separate Revision changes or Review coverage navigation.
- The welcome area retains only "Assess the downstream impact" and "Explain the revision changes" entry points.
- The "Review the 60-day exception" and "Ask a document question" entry points were removed, but such questions can still be typed directly.
- A source drawer, paragraph navigation, session/answer JSON export, and narrow-screen display are supported.

Original-text anchors `Pxxxx` are extracted paragraph numbers, not Word page numbers. The source drawer shows the file version, file hash, and extraction limitations.

## 15. Overall checks in this iteration and remaining improvements

Checks in this iteration cover extraction, deterministic diff, routing, retrieval, model protocol, comparison/impact validation, sessions, HTTP endpoints, frontend rendering, and runtime configuration.

Key fixes in this iteration:

1. Version comparison no longer flattens approvers, punctuation, and body-text changes into one list.
2. Comparison uses its own schema, prompt, and frontend layout.
3. Sources are deterministically bound by change ID, with both old and new sides validated.
4. The model groups only primary body-text evidence; secondary differences remain complete without sending the entire approval history to the model.
5. Unclassified differences cannot be silently omitted.
6. Follow-ups receive the mapping from comparison topics to change IDs.
7. Old sessions are preserved; the two welcome cards shown in screenshots were removed.

Explicitly retained PoC limitations:

- `categorize` uses checks for particular sentences and paragraph locations and remains dependent on the current case; it is not a general policy classifier.
- Images, flowcharts, layout, automatic numbering, headers/footers, and scanned documents cannot be compared completely; legacy DOC table structures and layout are also incomplete.
- Hybrid retrieval has not been adequately evaluated with human-labeled business data; vector similarity is not proof of impact.
- There is no section-tree retrieval, independent reranker, streaming output, or task cancellation yet.
- The static ledger is still refreshed at startup; it could later be made on-demand/cached.
- A single-user online WRS retrieval PoC exists; production permission isolation, persistent browser integration, and actual incremental synchronization have not been implemented.

These limitations do not automatically disappear by "switching to a stronger model." This iteration added no new database or Agent framework and did not change the actual chat model.

## 16. Validation and suggested reading

Run from the repository root:

```powershell
python .\demo\app.py --build-only
python -m unittest discover -s .\demo -p 'test*.py' -q
python .\demo\app.py --port 8766
```

Unit tests use synthetic credentials and mocked transport; they do not load real tokens or send model requests. New comparison regressions cover complete grouping, omissions/duplicates, both-sided sources, incorrect classification, unknown sources, single-sided additions/deletions, empty diffs, compact evidence, one correction, and compatibility with old history.

The full test run in that iteration passed 95 tests, and Python compilation checks passed. Tests also cover topic-type separation and the 60-word-per-side limit; this is not a measure of model accuracy on business questions.

Real calls and browser checks are performed separately from unit tests. Checks should include the original question, number of primary topics, complete difference count, old/new citations, original-text drawer, follow-up scope, history restoration, entry cards, and narrow-screen overflow. One successful answer cannot be treated as evidence of business accuracy.

A real corporate model completed the original English question during this iteration, after which separate-topic and length constraints were strengthened. The final real call encountered gateway 429 (rate or quota limit); the model was not switched and results were not fabricated. The final UI was separately verified using an isolated test service labeled `UI TEST ONLY`: all 24 changes were accounted for, secondary groups were collapsed by default, sources could be opened, history could be restored, there was no horizontal overflow on narrow screens, and model text was escaped as text. This offline browser check does not constitute final acceptance of model quality.

The retrieval evaluation script currently contains just five developer-curated questions with locatable sources; historical smoke results were 2/5 for lexical and 4/5 for hybrid retrieval. It is not a human-labeled benchmark for recall/false positives or impact accuracy.

Suggested reading order:

1. [scenario.json](./scenario.json): Confirm scope and versions.
2. [documents.py](./documents.py) and [analysis.py](./analysis.py): Understand sources and deterministic changes.
3. [retrieval.py](./retrieval.py): Understand hybrid retrieval and caching.
4. [chat.py](./chat.py): Understand the three paths, source binding, and validation.
5. [llm.py](./llm.py): Understand what the model receives and what it is allowed to output.
6. [web/app.js](./web/app.js): Understand final presentation and compatibility with history.
