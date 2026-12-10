# Windchill Copilot — Roadmap & Evolution

## 1. Vision

Deliver a fast, **Microsoft 365 Copilot-grade** assistant for Windchill engineering documents across Word (`.doc`, `.docx`), Excel (`.xls`, `.xlsx`), and PDF (native text + OCR), supporting:

1. **Windchill structure & metadata discovery**
2. **Document Q&A and whole-document summarization**
3. **Deterministic parent revision comparison**
4. **Fast parent → child downstream impact analysis**

## 2. Completed Milestones

- **Phase 1 — Unified acquisition & multi-document routing:** Shared content acquisition layer, configurable limits, per-account workspace library, and composable multi-step Windchill metadata/relation tasks.
- **Phase 2 — Multi-format extraction:** Support for `.doc`, `.docx`, `.xls`, `.xlsx`, and `.pdf` (including opt-in local Tesseract OCR for scanned pages).
- **Phase 3 — Persistent SQLite cache & lazy hybrid retrieval:** Checksum-verified SQLite storage (`content.sqlite3`) with batched `IN` vector lookups and task-scoped lazy embeddings.
- **Phase 4 — Retrieval & task evaluation harness:** Offline retrieval benchmarks and stage-level `RunDiagnostics` instrumentation.
- **Phase 5 — Microsoft 365 Copilot UX & fast synthesis architecture:**
  - Replaced slow, brittle paragraph-anchor (`P0001` / `pair_checks` / verbatim-quote) validation loops with natural **M365 Copilot Markdown** generation (`COPILOT_SCHEMA`) and clean document-level reference chips.
  - Reduced standard downstream impact analysis from 11+ retry-heavy batches (~6–9 minutes) to a **single-pass synthesis** (~15–25 seconds) for ≤ 8 downstream documents and **parallel map-reduce** for larger trees.
  - Upgraded the web UI with XSS-safe Markdown + badge-table rendering, copy/export actions, and concurrent child acquisition.

## 3. Next Steps (Centralized Knowledge Base)

- Migrate on-demand workspace extraction/embedding onto a centralized PostgreSQL + `pgvector` knowledge base with Windchill security-envelope filtering.
- Support optional background impact pre-computation and owner notifications when new parent revisions are released.
