# Windchill Copilot — System Design

| Field | Value |
|---|---|
| Author | Yuhang Gan |
| System | Windchill Copilot |
| Interaction model | Microsoft 365 Copilot-style natural Markdown & document-level references |
| Windchill access | Read-only delegated Microsoft OAuth against `windchilldev` |

## 1. Overview

Windchill Copilot is an engineering document assistant that connects read-only Windchill REST/OData services with deterministic revision diffing, hybrid semantic retrieval, and **Microsoft 365 Copilot-style** natural Markdown generation. It supports:

1. **Windchill metadata & structure exploration** (versions, lifecycle states, direct upstream/downstream relations, and multi-step batch queries);
2. **Document summarization** (direct file input on supported gateways or parallel window map-reduce);
3. **Document Q&A** (section-aware hybrid lexical + semantic retrieval);
4. **Revision comparison** (deterministic diff + structured Before/After Copilot summary); and
5. **Downstream impact analysis** (parent revision changes evaluated against downstream documents in a fast single pass or parallel map-reduce).

## 2. Design Principles

- **M365 Copilot readability over inline anchor clutter:** Answers are written in natural, executive-ready Markdown with tables, impact badges, and document-level reference chips — never cluttered with raw paragraph IDs (`P0001`), internal diff codes, or brittle verbatim-quote validation loops.
- **Deterministic change detection, AI interpretation:** Python computes exact revision diffs and filters cover/stamp noise deterministically; the LLM explains engineering meaning and downstream consequences.
- **Fast single-pass & parallel execution:** Standard 7-document downstream impact analyses complete in a single model call (~15–25s); large document sets scale horizontally via concurrent map-reduce workers.
- **Strict read-only & origin safety:** All Windchill calls are read-only over HTTPS using the signed-in user's OAuth token, isolated into per-account local workspaces.

## 3. Architecture Diagram

```mermaid
flowchart LR
    U[Signed-in Engineer] --> UI[M365 Copilot Web UI]
    UI --> APP[Loopback Server :8501]

    APP --> OAUTH[Delegated Entra OAuth]
    OAUTH --> WRS[Windchill DocMgmt v5 & Structure API]

    WRS --> ACQ[Concurrent File Acquisition]
    ACQ --> EXT[DOC / DOCX / XLS / XLSX / PDF + OCR]
    EXT --> STORE[(SQLite Document & Vector Cache)]

    APP --> ROUTER[Question & Task Router]
    ROUTER --> DIFF[Deterministic Diff & Noise Filter]
    ROUTER --> RET[Hybrid Lexical + Semantic Retrieval]
    STORE --> RET
    DIFF --> GEN[M365 Copilot Markdown Synthesis]
    RET --> GEN
    GEN --> UI
```

## 4. Security & Operational Boundaries

- **Loopback & origin protection:** `app.py` binds to localhost, enforces `Host`, `Origin`, `Sec-Fetch-Site`, and a strict Content Security Policy, and renders Markdown through an XSS-safe HTML-escaping parser.
- **Workspace isolation:** OAuth tokens remain in server memory; local conversations, cached files, and SQLite indexes are stored per account hash under `WC_STATE_DIR`.
- **Single-user PoC scope:** Local cached files are not automatically re-authorized against live Windchill ACL revocations; production multi-user deployment should pair with the centralized permission-filtered knowledge base design.
