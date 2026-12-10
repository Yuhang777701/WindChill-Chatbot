# Windchill Copilot: Architecture and Implementation

This document describes the current implementation of **Windchill Copilot** under `demo/`.

## 1. Design Philosophy: Microsoft 365 Copilot Style

Windchill Copilot separates **deterministic engineering data retrieval** from **natural Copilot synthesis**:

1. **Deterministic Windchill & Document Layer (Python):**
   - Resolves exact Windchill document numbers, versions, states, and `ancestors` / `descendants` Structure relations via read-only OAuth APIs.
   - Downloads and parses `.doc`, `.docx`, `.xls`, `.xlsx`, and `.pdf` files, verifying byte sizes and SHA-256 checksums.
   - Computes parent revision diffs deterministically (`analysis.py`) and filters out cover-page / print-stamp furniture (`change_inventory.py`).
   - Retrieves relevant downstream and Q&A passages via hybrid lexical + semantic reciprocal-rank fusion (`retrieval.py`, `qa_structure.py`).
2. **Natural M365 Copilot Generation Layer (`llm.py`, `impact_engine.py`, `comparison_work.py`, `summaries.py`):**
   - Generates clean, executive-ready Markdown (`COPILOT_SCHEMA`: `title`, `markdown`, `follow_up_questions`) with **no inline paragraph anchor IDs (`P0001`) or citation-policing retry loops**.
   - Attaches deterministic **document-level reference chips** (`referenced_documents`: document number + version) at the bottom of responses so users can preview any source document in one click.

## 2. End-to-End Request Flow

```text
Browser (http://localhost:8501)
   |
   v
app.py (LocalHandler: Host/Origin/CSP checks, OAuth /login & /callback, async job polling)
   |
   v
wrs_chat.py (WrsConversation: account workspace isolation, routing, WRS metadata/tree/library)
   |
   +--> Metadata / Version Check / Structure Tree / Batch Read Task (wrs.py, wrs_tasks.py)
   |
   +--> Document Content Tasks (chat.py -> ChatService)
          |-- Document Q&A        -> qa_structure.py + llm.py (single pass)
          |-- Document Summary    -> summaries.py (direct /responses file or parallel window map-reduce)
          |-- Revision Comparison -> comparison_work.py (single pass or parallel chunk map-reduce)
          |-- Impact Analysis     -> impact_work.py + impact_engine.py (single pass <=8 docs, parallel map-reduce >8 docs)
```

## 3. Module Responsibilities

| Module | Responsibility |
|---|---|
| [app.py](./app.py) | Loopback HTTP server, security headers, OAuth `/login` and `/callback`, session/chat/job/library endpoints |
| [wrs_oauth.py](./wrs_oauth.py), [oauth_probe.py](./oauth_probe.py) | Delegated Microsoft Entra OAuth sign-in, in-memory token cache, silent renewal, and account workspace hashing |
| [wrs.py](./wrs.py), [wrs_tasks.py](./wrs_tasks.py) | Read-only DocMgmt v5 OData, Structure `ancestors`/`descendants` queries, concurrent child acquisition, and multi-step batch tasks |
| [wrs_chat.py](./wrs_chat.py) | Conversational Windchill routing, per-account workspace activation, snapshot caching, and async background impact jobs |
| [documents.py](./documents.py), [formats.py](./formats.py), [local_ocr.py](./local_ocr.py), [vision_pdf.py](./vision_pdf.py) | Pluggable text extraction for `.doc`, `.docx`, `.xls`, `.xlsx`, and `.pdf`, Windchill watermark/stamp stripping, and `pypdfium2` multimodal diagram/flowchart page rendering |
| [storage.py](./storage.py), [library.py](./library.py) | Thread-safe SQLite store (`content.sqlite3`) with batched `IN` vector reads and immutable per-account Document Library |
| [analysis.py](./analysis.py), [change_inventory.py](./change_inventory.py), [structure.py](./structure.py) | Deterministic paragraph/word diffing, heading/section detection, and change-priority noise filtering |
| [retrieval.py](./retrieval.py), [qa_structure.py](./qa_structure.py) | Hybrid lexical + semantic retrieval (`LazyHybridEvidenceIndex`) and section-aware passage expansion |
| [llm.py](./llm.py) | Model configuration, question/task routing schemas, `COPILOT_SCHEMA` Markdown contract, embeddings, and HTTP transport |
| [impact_work.py](./impact_work.py), [impact_engine.py](./impact_engine.py) | Substantive parent-change filtering, body-prioritized downstream excerpt selection, single-pass and parallel map-reduce Copilot impact synthesis |
| [comparison_work.py](./comparison_work.py) | Compact Before/After substantive diff builder and single-turn Copilot revision comparison generator |
| [summaries.py](./summaries.py) | Direct `/responses` file summaries and parallel section-window map-reduce document summaries |
| [chat.py](./chat.py) | Turn orchestration, deterministic document-level reference chip attachment, session persistence, and diagnostics |
| [web/index.html](./web/index.html), [web/app.js](./web/app.js), [web/style.css](./web/style.css) | M365 Copilot chat UI, XSS-safe Markdown & badge-table renderer, Document Library, and text preview drawer |

## 4. Fast Downstream Impact Analysis

Previously, impact analysis evaluated a Cartesian `Parent-Change × Child` ledger across dozens of multi-pair JSON validation batches, taking 5–9 minutes per run. The current M365 Copilot pipeline eliminates that bottleneck:

1. **Noise-free parent diff:** Cover-page print timestamps and purely editorial/administrative updates are separated deterministically so only substantive requirement, threshold, disposition, terminology, and reference changes drive downstream search.
2. **Body-first downstream retrieval:** Each downstream document receives a compact, deduplicated excerpt bundle (~4.2 KB max) prioritizing operative body clauses and section headings over revision-history rows.
3. **Single-pass or parallel map-reduce synthesis:**
   - **Standard trees (≤ 8 downstream documents, ≤ 56 KB context):** Completed in **one LLM call** (~12–25 seconds), returning an executive summary, a Markdown impact overview table (`High` / `Medium` / `Low` / `No Direct Impact` / `Needs Manual Check`), detailed explanations for affected documents, and recommended next steps.
   - **Large trees (> 8 downstream documents):** Downstream documents are evaluated concurrently across worker threads (`ThreadPoolExecutor`) with live batch progress updates, followed by one synthesis call.
