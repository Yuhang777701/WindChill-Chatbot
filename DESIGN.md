# Windchill Impact Copilot — Design Document

| Field | Value |
|---|---|
| Author | Yuhang Gan |
| Status | Draft for review |
| Last updated | 2026-11-18 |
| System | Windchill Impact Copilot |
| Primary deployment | Trusted single-user local development/demo |
| Windchill access | Read-only, user-delegated OAuth against the configured development environment |

> **Review note:** This document describes the current implementation first. Proposed enterprise connector and multi-user security controls are explicitly marked as **future state** and are not presented as completed functionality.

## 1. Executive summary

Windchill Impact Copilot is a local, evidence-grounded assistant for engineering documents. It combines read-only Windchill access, multi-format content extraction, deterministic revision diffing, hybrid retrieval, and constrained LLM generation to support four main tasks:

1. document summarization;
2. document question answering;
3. revision comparison; and
4. parent-to-child downstream impact analysis.

The application resolves exact Windchill document identities and versions, acquires only the content needed for the current task, preserves immutable source blocks, and validates every generated citation against the supplied evidence. Revision changes are computed deterministically; the model interprets those changes but does not invent or discover the diff.

The current application is a **limited single-user development PoC**, not a production multi-user authorization boundary. User-delegated OAuth restricts live Windchill reads to what the signed-in account can access, but downloaded originals and derived evidence remain in a local shared library and are not automatically re-authorized on every offline reuse. Production deployment therefore requires chunk-level ACL enforcement and revocation handling before multiple users can share an index or cache.

## 2. Goals and non-goals

### 2.1 Goals

- Answer questions about exact, visible Windchill document versions with inspectable evidence.
- Summarize each requested document independently and report partial, failed, or pending coverage honestly.
- Compare two revisions using a complete deterministic raw diff plus bounded model interpretation.
- Assess potential downstream impact using evidence from both the parent change and the exact child document.
- Support DOC, DOCX, XLS, XLSX, and PDF primary content through a common acquisition/extraction contract.
- Reuse validated originals, extracted blocks, vectors, task progress, and historical citations without rewriting prior evidence.
- Keep all Windchill operations read-only.
- Fail explicitly on missing permission, identity ambiguity, unsupported content, exhausted budgets, and incomplete evidence.

### 2.2 Non-goals in the current implementation

- Windchill writes, approvals, publishing, notifications, or object modification.
- Production multi-user identity isolation or a shared authorization-aware vector index.
- Full relationship synchronization, BOM expansion, or recursive unbounded graph traversal.
- PostgreSQL/pgvector deployment.
- Universal section alignment, hierarchical retrieval, reranking, or GraphRAG.
- Guaranteed OCR or visual/layout understanding for all scanned documents.
- Automatic business approval of generated impact conclusions.

## 3. System context

```mermaid
flowchart LR
    U[Signed-in user] --> UI[Local chat and document library UI]
    UI --> APP[Loopback application server]

    APP --> OAUTH[Backend OAuth session]
    OAUTH --> WRS[Windchill DocMgmt v5 and Structure APIs]

    APP --> ACQ[Content acquisition]
    WRS --> ACQ
    ACQ --> EXT[Extractor registry]
    EXT --> EVID[Immutable citable blocks]

    APP --> ROUTER[Constrained task router]
    ROUTER --> TASKS[Summary / QA / comparison / impact]
    EVID --> TASKS
    TASKS --> RET[Lexical and semantic retrieval]
    RET --> GEN[Constrained LLM generation]
    GEN --> VAL[Source, scope, and citation validation]
    VAL --> UI

    EVID --> STORE[(SQLite document/vector store)]
    ACQ --> LIB[(Shared immutable original library)]
    VAL --> SESS[(Conversation, task, and snapshot history)]
```

### 3.1 Trust boundaries

1. **Browser to local server:** the browser uses the loopback application only. Secrets and OAuth tokens are not exposed to frontend assets.
2. **Local server to Windchill:** the backend uses the signed-in user's OAuth session and explicit configured HTTPS origins.
3. **Local server to model/embedding service:** only bounded prompts, selected evidence, and embedding text required by the task are sent to the configured approved service.
4. **Local persistence:** original files, extracted evidence, vectors, snapshots, and conversation history are stored under the configured private state directory.

## 4. Current architecture

### 4.1 Layered view

| Layer | Main components | Responsibility |
|---|---|---|
| Presentation | `demo/web/`, `demo/app.py` | Chat, task evidence, document library, source viewer, OAuth callback, local APIs |
| Orchestration | `demo/wrs_chat.py`, `demo/wrs_tasks.py`, `demo/chat.py` | Route requests, validate plans, execute bounded tasks, persist progress, validate generated answers |
| Windchill integration | `demo/wrs.py`, `demo/wrs_oauth.py` | Read-only metadata, version, structure, and primary-content access with exact identity checks |
| Acquisition and extraction | `demo/content.py`, `demo/content_config.py`, `demo/documents.py`, `demo/formats.py`, `demo/local_ocr.py` | Reuse/download exact originals, validate bytes, detect formats, extract citable blocks and warnings |
| Analysis | `demo/analysis.py`, `demo/structure.py`, `demo/comparison_work.py`, `demo/impact_work.py` | Deterministic diff, derived structure, resumable comparison interpretation, pairwise impact work |
| Retrieval | `demo/retrieval.py`, `demo/qa_structure.py` | Lexical scoring, embeddings, reciprocal-rank fusion, structural context closure |
| Model access | `demo/llm.py` | Server-only configuration, constrained routing/answer schemas, embeddings, transport and source binding |
| Persistence | `demo/storage.py`, `demo/library.py`, state JSON | Extracted documents, vectors, immutable originals, task ledgers, pinned evidence snapshots |
| Evaluation | `demo/evaluate_retrieval.py`, task/summary evaluators | Repeatable retrieval/task checks, source/version validation, saved metrics and diagnostics |

### 4.2 Runtime modes

#### WRS OAuth mode — normal demo path

- Runs on the registered loopback port.
- The user completes company sign-in and MFA.
- OAuth tokens remain in backend memory and are renewed silently when possible.
- Metadata and relationship requests do not download primary content.
- Content is acquired only for tasks that require document text.
- Live answers retain exact origin, object identity, version, acquisition, and source evidence.

#### Local-file mode — compatibility/demo path

- Builds a case from a pinned scenario and exact local originals.
- Does not discover live relationships.
- Uses the same extraction, evidence, retrieval, generation, and citation-validation pipeline.

## 5. End-to-end request workflow

```mermaid
sequenceDiagram
    participant User
    participant UI
    participant App
    participant Router
    participant WRS as Windchill APIs
    participant Store as Library/Stores
    participant Retrieval
    participant LLM

    User->>UI: Ask a natural-language question
    UI->>App: POST chat request
    App->>Router: Bounded history + verified evidence
    Router-->>App: Structured task plan
    App->>App: Validate operation, root, versions, direction, and scope

    alt metadata or relationship task
        App->>WRS: Read exact metadata/direct relation layer
        WRS-->>App: Accessible results + coverage
    else content task
        App->>WRS: Resolve exact visible version
        App->>Store: Reuse authorized exact original if available
        opt original is not available
            App->>WRS: Download primary content
            WRS-->>App: Bytes + metadata
            App->>Store: Validate and retain immutable original
        end
        App->>Retrieval: Select bounded original-mapped evidence
        Retrieval-->>App: Ranked evidence + omissions
    end

    App->>LLM: Constrained prompt + authorized evidence
    LLM-->>App: Structured answer
    App->>App: Validate citations, versions, scope, and task-specific invariants
    App-->>UI: Answer + sources + coverage + execution facts
```

### 5.1 Routing and plan validation

The model proposes a JSON-schema-constrained plan. Python remains authoritative and validates:

- supported operation;
- exact root document number;
- document/version scope;
- upstream/downstream direction;
- change IDs;
- maximum targets, steps, API requests, content documents, and evidence budget; and
- absence of model-supplied URLs, shell commands, arbitrary code, or write actions.

Clarification is returned when the requested version or scope cannot be resolved safely. Routing failure is visible; the system does not silently switch to an unrelated heuristic task.

### 5.2 Metadata and relationship tasks

- DocMgmt v5 supplies metadata, exact version IDs, and primary content.
- The Structure API supplies direct relation XML.
- Each relationship operation reads one direct layer only.
- In the UI, **downstream** means where-used/ancestors and **upstream** means used documents/descendants.
- Relationship and metadata results are program-computed evidence, not paragraph citations.
- A relationship record does not prove that primary content exists or can be downloaded.

### 5.3 Content acquisition and extraction

```mermaid
flowchart TD
    A[Exact document identity and version] --> B{Reusable original exists?}
    B -- Yes --> C[Verify origin, object, version, size, and SHA-256]
    B -- No --> D[Read-only Windchill download]
    D --> E[Validate same origin, HTTPS path, redirects, bytes, and declared size]
    E --> F[Retain one immutable original by content hash]
    C --> G[Detect actual format from bytes/package]
    F --> G
    G --> H{Extractor registry}
    H --> I[DOC/DOCX paragraphs]
    H --> J[XLS/XLSX sheet and physical-row blocks]
    H --> K[PDF page/paragraph blocks]
    K --> L[Optional bounded local OCR when needed]
    I --> M[Citable blocks + warnings + representation identity]
    J --> M
    L --> M
```

Each extracted document retains exact source identity, version, filename, byte count, hash, extractor policy, warnings, and immutable blocks. Each block has a stable ID, original text, and location metadata such as paragraph, page, sheet, or physical row. Derived structure is a sidecar and never overwrites the original block text, ID, order, or hash.

## 6. Task designs

### 6.1 Document summary

1. Route explicitly to `document_summary`.
2. Process every requested document independently.
3. Include all retained structural roles, including unknown regions.
4. Pack small units and split long blocks into original-mapped bounded windows.
5. Validate every generated claim against an exact quote and original source ID.
6. Assemble the final document summary deterministically; generated intermediate summaries are never treated as source evidence.
7. Report per-document status: complete, partial, failed, or pending, with the reason.

A “complete” status means all retained text planned for the task was processed; it does not prove extraction completeness, semantic completeness, or business correctness.

### 6.2 Document question answering

1. Build lexical and semantic candidates only for the exact selected document versions.
2. Prefer headings/body/unknown content while preserving an independent lexical control set.
3. Add reliable ancestor headings and mapped table headers.
4. Use conservative original-order windows when structure is uncertain.
5. Admit required context atomically. If required context cannot fit, return insufficient evidence rather than a definitive answer.
6. Record lower-ranked omitted candidates as provisional coverage.

### 6.3 Revision comparison

1. Resolve an ordered pair of exact revisions/iterations.
2. Compute the complete deterministic block/row diff.
3. Create section/text shadow alignment without replacing the authoritative raw diff.
4. Send bounded substantive groups for model interpretation.
5. Preserve ambiguous matches, moves, reorderings, unattempted batches, and failures explicitly.
6. Require both old and new citations for replacements; additions/deletions cite the existing side.
7. Keep all raw differences available even if model interpretation is incomplete.

### 6.4 Downstream impact analysis

Impact analysis operates on explicit **Parent change × Child document** work items.

```mermaid
flowchart LR
    DIFF[Deterministic parent diff] --> CHG[Selected CHG-nn]
    CHG --> PQ[Parent old/new + conditions]
    CHILD[Exact child version] --> RET[Hybrid child candidate retrieval]
    RET --> CQ[Child clauses + headings/table context]
    PQ --> PAIR[Joint evidence group]
    CQ --> PAIR
    PAIR --> CHECK{Required evidence complete?}
    CHECK -- No --> PEND[Pending / insufficient evidence]
    CHECK -- Yes --> MODEL[Bounded model assessment]
    MODEL --> VALID[Validate exact parent and child citations]
    VALID --> OUT[Review-required result + recommended checks]
```

Key invariants:

- Similarity finds candidates; it does not prove impact or conflict.
- A conclusion must bind the exact parent old/new evidence and the exact child document/version.
- Evidence from a different child, environment, version, or change cannot satisfy the pair.
- “No candidates,” “not processed,” “partial,” and “insufficient evidence” cannot be converted into “no impact.”
- Saved validated pair work may be resumed only when request, policy, source identities, content hashes, model identity, and scope still match.

## 7. Retrieval and RAG design

### 7.1 Retrieval pipeline

```mermaid
flowchart TD
    Q[Task query or individual parent change] --> L[Lexical ranking]
    Q --> QE[Query embedding]
    DOC[Exact selected document blocks] --> W[1,600-character windows / 200 overlap]
    W --> DE[Stored document embeddings]
    QE --> S[Semantic ranking]
    DE --> S
    L --> RRF[Weighted reciprocal-rank fusion]
    S --> RRF
    RRF --> MAP[Map hits back to unchanged original blocks]
    MAP --> CTX[Section/header/nearby context closure]
    CTX --> BUDGET[Atomic evidence-budget admission]
    BUDGET --> GEN[Constrained generation]
    GEN --> CV[Citation and scope validation]
```

### 7.2 Current retrieval policy

- Lexical evidence uses token overlap and corpus term statistics.
- Semantic evidence uses normalized embeddings.
- Hybrid ranking uses reciprocal-rank fusion with lexical weight 0.45, semantic weight 0.55, denominator 60, and semantic floor 0.2.
- The configured embedding representation uses 512 dimensions.
- Long document blocks and long queries are windowed; hits map back to complete unchanged original blocks before citation and structural context selection.
- Document vectors are stored by source identity, content hash, block identity, model/endpoint identity, dimensions, and window policy.
- Query vectors are task-local.
- Embedding failure fails the task explicitly; it does not silently claim a hybrid result using lexical-only retrieval.

### 7.3 Evidence and answer validation

Before a result is saved as successful, the application checks:

- every citation exists in the current evidence bundle;
- cited blocks belong to the correct origin, document, and exact version;
- requested document coverage is represented or explicitly reported missing;
- replacement comparisons have both sides;
- impact conclusions cite the selected parent change and their own child evidence;
- generated claims do not substitute another document or version; and
- coverage and pending work are not presented as complete.

The model may receive one bounded correction request when local validation fails. Authentication, quota, connection, and unresolved evidence failures do not receive a fabricated success response.

## 8. Persistence and data model

| Data | Current storage | Key behavior |
|---|---|---|
| Immutable originals | Shared library files named by SHA-256 | One reusable original per exact provenance/content identity; different versions remain distinct |
| Original catalog | SQLite document library | Origin-scoped object/version identity, provenance, deletion markers, preview metadata |
| Extracted documents | SQLite `DocumentStore` | Source/extractor/representation identity; immutable citable blocks |
| Embeddings | SQLite/BLOB `VectorStore` | Partitioned by source, text hash, model, endpoint, dimensions, and window policy |
| Conversations/tasks | JSON under the configured state root | Turns, task progress, failures, execution evidence, resumable ledgers |
| Source snapshots | Pinned references to retained documents/blocks | Historical citations remain valid without rewriting old answers |
| Credentials | Process environment and ignored local configuration | Never stored in browser assets, prompts, or repository commits |

The application currently needs no PostgreSQL service. Storage callers use interfaces so a later PostgreSQL/pgvector implementation can be added without changing the acquisition, task, or citation contracts.

## 9. Security and access control

### 9.1 Current controls

| Control | Current behavior |
|---|---|
| User authentication | Company OAuth sign-in and MFA; backend-only token state |
| Windchill authorization | Live reads use the signed-in user's delegated access; forbidden/inaccessible items fail explicitly |
| Transport | Explicit configured HTTPS origins; validated same-origin redirects and Windchill paths; tokens never forwarded to another host |
| Windchill operations | Read-only metadata, structure, and primary-content access |
| Model secrets | Server-side only; never sent to the browser or included in prompts |
| Evidence isolation | Exact origin, object, version, hash, and block identity checks prevent cross-environment/version substitution |
| Failure policy | Authentication, authorization, incomplete pagination, ambiguous identity, and integrity failures are visible errors |

### 9.2 Current security boundary and gap

The current application is a **trusted single-user local service**. It is not a production multi-user security boundary.

The live Windchill request is permission-aware because it uses the current user's delegated session. However, once an authorized original is downloaded, the shared local library can support offline Q&A and comparison without a new live permission check. Library membership therefore proves only that the content was authorized at acquisition time; it does not prove current authorization after a role change or revocation.

Consequences:

- Do not share one current state directory across users with different access rights.
- Protect the local state directory according to the source documents' classification and retention rules.
- Do not claim that local semantic retrieval provides real-time ACL enforcement.
- A permission revocation is not guaranteed to invalidate a previously downloaded local copy automatically.

### 9.3 Required ACL validation for the current PoC

Use two approved Windchill test accounts with intentionally different visibility. For the same document numbers and queries, verify:

1. metadata lookup;
2. direct structure count and list;
3. primary-content download;
4. document Q&A;
5. semantic/hybrid retrieval;
6. comparison and impact analysis;
7. citation/source preview;
8. cached/library reuse after sign-out and account switch; and
9. behavior after permission removal.

**Pass criteria:** the limited account must not receive unauthorized document titles, numbers, counts, snippets, citations, source previews, cached answers, or relationship-derived disclosure. Any cross-account reuse from the shared local library is a release blocker for multi-user use.

### 9.4 Future enterprise security design — not yet implemented

The enterprise connector design should resolve each Windchill document ACL into a `users_allowed` principal set, store it with every indexed chunk, and apply security trimming inside Azure AI Search before retrieval.

```mermaid
flowchart LR
    U[User + corporate SSO] --> QS[Query service]
    QS --> P[Resolve user UPN and groups]
    P --> F[Build mandatory ACL filter]
    F --> SEARCH[Azure AI Search]
    IDX[Chunks with users_allowed] --> SEARCH
    SEARCH --> AUTH[Authorized chunks only]
    AUTH --> LLM[LLM receives authorized evidence only]
    LLM --> ANS[Answer and authorized citations]
```

Required future controls:

- Chunk-level `users_allowed` filtering at search time, not client-side post-filtering.
- `users_allowed` configured as filterable and non-retrievable.
- Deny-by-default behavior when identity mapping or permission evidence is missing/expired.
- ACL enforcement across content, titles, relationships, counts, citations, caches, logs, and conversation history.
- A permission reconciler for ACL drift plus a documented maximum revocation window.
- Cache and vector partitioning/invalidation that cannot bypass ACL changes.
- Production multi-user session isolation and auditable access decisions.

## 10. Reliability, limits, and failure semantics

### 10.1 Important configured limits

- Content tasks: 1–12 exact document versions.
- Comparison: up to ten children; generic comparison raw-difference safeguards remain bounded.
- Structure results: one direct layer with bounded pagination and at most 200 returned edges/identities.
- Composable read tasks: at most 12 targets per step, four steps, 60 API requests, and a 90-second retrieval budget checked between requests.
- File protection: per-format size, package-entry, decompressed-size, page, pixel, and OCR limits.
- Model calls, source counts, characters, output tokens, elapsed time, and correction attempts are bounded by task.

Limits are configuration and safety contracts, not permission to truncate silently. When required evidence cannot fit, the result must state pending or insufficient evidence.

### 10.2 Explicit failure classes

- authentication or interaction required;
- authorization denied;
- document/version not found or ambiguous;
- incomplete pagination or relationship resolution;
- content missing or unsupported actual format;
- byte count/hash/identity mismatch;
- encrypted or unreadable content;
- no readable PDF text and OCR unavailable/exhausted;
- required evidence cannot fit the task budget;
- embedding/model transport failure;
- generated answer fails source or task validation; and
- stale saved work no longer matches the current exact snapshot.

## 11. Deployment and configuration

### 11.1 Current demo deployment

- Python 3.10+ local process.
- Loopback-only HTTP server.
- Company OAuth callback on the registered local port.
- Approved company model and embedding endpoints configured through ignored environment files.
- SQLite and immutable files under `WC_STATE_DIR`.
- Optional local Tesseract OCR; no image is sent to an additional external OCR service.
- No private originals, real credentials, or conversation history are committed to the repository.

### 11.2 Operational startup

1. Stop any existing instance using the registered port.
2. Start the normal WRS demo with the provided launcher or `demo/app.py --wrs-chat`.
3. Sign in with the company account and complete MFA.
4. Confirm both authentication and DocMgmt access checks.
5. Run a known metadata/relationship query before content analysis.
6. Keep the state directory private and stop the process when the demo is complete.

## 12. Validation status

The latest project records report:

- 488 automated tests passing with zero failures/errors in the final isolated regression run;
- live execution of summary, hybrid QA, revision comparison, and bounded impact workflows;
- successful processing of a real 134-page PDF through bounded retrieval;
- preservation checks for historical originals, source IDs, source order, and source text; and
- browser smoke coverage for the four task panels and source navigation.

These results validate engineering behavior, transport, evidence mapping, and regression safety. They do **not** establish business accuracy for every generated conclusion. Business quality remains unlabeled and requires process-owner review against known historical changes.

### 12.1 Recommended acceptance matrix

| Area | Acceptance evidence | Status |
|---|---|---|
| OAuth and read-only Windchill access | Known metadata, relation, and primary-content reads | Limited live validation completed |
| Multi-format extraction | Word, Excel, PDF, optional bounded OCR | Engineering validation completed; visual/spreadsheet completeness still requires review |
| Summary | Per-document coverage and exact source claims | Limited live validation completed |
| QA | Hybrid retrieval with original-block citations | Limited live validation completed |
| Comparison | Complete deterministic diff plus bounded interpretation | Limited live validation completed |
| Impact | Exact parent-change × child evidence binding | Limited live validation completed; business judgment not approved |
| ACL isolation | Different-permission user/account tests, cache/revocation tests | Required before multi-user use |
| Enterprise index security | Chunk-level security trimming and permission reconciliation | Future state |

## 13. Known limitations and risks

1. **Authorization freshness:** locally retained content is not re-authorized on every offline use.
2. **Single-user boundary:** current state, cache, and session design must not be treated as multi-user isolation.
3. **Retrieval coverage:** hybrid retrieval and bounded context can miss relevant evidence; a miss is not proof of no impact.
4. **Structure uncertainty:** DOC and some PDF regions cannot reliably establish heading hierarchy or complete layout.
5. **Visual content:** images, drawings, merged layouts, and some scanned pages may be incomplete even with bounded OCR.
6. **Spreadsheet semantics:** physical-row comparison is not business-key alignment; formulas and external links are not executed.
7. **Relationship scope:** structure queries are direct-layer and bounded, not a complete recursive dependency graph.
8. **Model judgment:** citation correctness proves traceability, not semantic or business correctness.
9. **Performance:** large multi-document comparisons/impact analyses may require multiple resumable batches.
10. **Source-system failures:** some primary-content reads can fail in Windchill even when metadata exists; these remain explicit failures.

## 14. Future evolution

### Near term

- Complete limited-account ACL and cache-switch testing.
- Add process-owner labels for representative QA, comparison, and impact cases.
- Expand evaluation beyond developer smoke cases with stable document/version and block-level judgments.
- Add clearer reviewer-facing coverage metrics for checked, pending, insufficient, and failed scopes.

### Enterprise path

- Deploy the Windchill connector with explicit service-to-service authentication and auditable secret management.
- Resolve effective document ACLs and attach `users_allowed` to every indexed chunk.
- Enforce query-time security trimming in Azure AI Search.
- Implement content delta synchronization and a separate permission reconciler.
- Define cache invalidation and revocation behavior across originals, vectors, answers, and citations.
- Add production multi-user session isolation, monitoring, retention, and operational runbooks.

### Retrieval improvements only after labeled evidence

- hierarchical section-to-block retrieval;
- contextual embedding headers;
- reranking;
- business-key-aware spreadsheet alignment; and
- relationship/reference pre-filtering.

Each change should alter one main variable at a time and be compared with the retained lexical, semantic, and hybrid baselines.

## 15. Review checklist

- [ ] Current implementation and future connector design are not confused.
- [ ] The live Windchill path is confirmed read-only.
- [ ] Exact document/version identity is preserved end to end.
- [ ] Every content answer maps to original evidence blocks.
- [ ] Deterministic diff remains authoritative for revision changes.
- [ ] Impact conclusions require both parent and child evidence.
- [ ] Missing/partial evidence cannot produce a “no impact” clearance.
- [ ] Local library and cache security boundaries are accepted for the demo.
- [ ] Two-account ACL and revocation tests are completed before multi-user use.
- [ ] Business owners review representative generated conclusions.

