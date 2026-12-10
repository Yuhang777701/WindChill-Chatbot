# Windchill Copilot — Technical Architecture Overview

See [demo/README.md](../demo/README.md) for quick-start instructions and [demo/ARCHITECTURE.md](../demo/ARCHITECTURE.md) for detailed module walkthroughs.

## Core Modules (`demo/`)

| Module | Role |
|---|---|
| `app.py` | Local HTTP server, security headers, OAuth `/login` & `/callback`, chat/job/library endpoints |
| `wrs_oauth.py`, `oauth_probe.py` | Delegated Microsoft OAuth session management and standalone connectivity probe |
| `wrs.py`, `wrs_tasks.py`, `wrs_chat.py` | Windchill DocMgmt v5 + Structure API client, composable batch queries, and workspace chat orchestrator |
| `documents.py`, `formats.py`, `local_ocr.py`, `vision_pdf.py`, `content.py` | Multi-format extraction (`.doc`, `.docx`, `.xls`, `.xlsx`, `.pdf`), Windchill watermark stripping, and multimodal PDF diagram/flowchart rendering |
| `storage.py`, `library.py`, `deduplicate_state.py` | SQLite extracted-document and batched vector store, plus per-account Document Library |
| `analysis.py`, `structure.py`, `change_inventory.py` | Deterministic revision diffing, section structure detection, and cover/stamp noise filtering |
| `retrieval.py`, `qa_structure.py` | Hybrid lexical/semantic retrieval and section-aware passage expansion |
| `llm.py` | Routing schemas, M365 Copilot Markdown response contract (`COPILOT_SCHEMA`), embeddings, and HTTP transport |
| `impact_work.py`, `impact_engine.py` | Downstream impact excerpt builder and single-pass / parallel map-reduce Copilot impact engine |
| `comparison_work.py` | Compact Before/After diff builder and single-turn Copilot revision comparison engine |
| `summaries.py` | Direct `/responses` file summary and parallel window map-reduce document summarizer |
| `chat.py`, `diagnostics.py` | Turn orchestration, document reference chips, session persistence, and thread-safe stage diagnostics |
| `web/` | M365 Copilot chat interface, XSS-safe Markdown & badge-table renderer, and Document Library UI |
