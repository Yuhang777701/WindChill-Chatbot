# Windchill Copilot

An enterprise engineering document assistant styled like **Microsoft 365 Copilot**. Connect to Windchill via company Microsoft OAuth to explore document metadata and upstream/downstream relationships, summarize specifications, compare revisions, and assess parent-to-child downstream impact in clean, natural Markdown.

For a full walkthrough of the architecture and Python modules, see [Architecture and Implementation](./ARCHITECTURE.md) and the [WRS API Integration Reference](../WINDCHILL-WRS-API.md).

## Key capabilities

- **Microsoft 365 Copilot experience:** Responses are delivered in crisp, readable Markdown (executive summaries, structured tables with impact-level badges, clear bullet points, and clickable follow-up suggestions) with document-level reference chips rather than cluttered inline paragraph citations.
- **Fast single-pass & parallel impact analysis:** Substantive parent revision changes are computed deterministically (filtering out cover-page and print-stamp noise), paired with hybrid lexical/semantic retrieval across downstream documents, and synthesized in a **single LLM pass** for standard trees (≤ 8 downstream files) or **parallel map-reduce** for large downstream trees.
- **Multi-format & multimodal PDF vision support:** Extracts `.doc`, `.docx`, `.xls`, `.xlsx`, and `.pdf`, strips Windchill print-stamp watermarks, and automatically renders embedded PDF flowchart/diagram pages (such as Reaction Plans and Visual Aids) via `pypdfium2` so multimodal models inspect diagrams directly without requiring local Tesseract OCR.
- **Direct file summaries:** On the configured GPT-6 Luna gateway, single-document summaries can send the saved `.doc`, `.docx`, `.xls`, `.xlsx`, or `.pdf` directly through the `/responses` API; other models and multi-document summaries use parallel section-window map-reduce.
- **Read-only Windchill OAuth & per-account workspaces:** Uses delegated Microsoft OAuth on `http://localhost:8501/` against `windchilldev`, isolating conversations, cached files, snapshots, and vector indexes per signed-in account.

## Quick start (Windchill OAuth mode)

From the repository root in PowerShell, run:

```powershell
.\demo\start_demo.ps1
```

Open <http://localhost:8501/> and click **Sign in with company account**.

Required local configuration files (Git-ignored):

1. `demo/.env` — Model and embedding endpoint configuration (copy from [`demo/.env.example`](./.env.example)).
2. `api_meeting/.env.oauth.local` — Delegated Microsoft Entra / Windchill OAuth client configuration (`WC_CLIENT_ID`, `WC_CLIENT_SECRET`, `WINDCHILL_OAUTH_AUTH_URL`, `WINDCHILL_OAUTH_TOKEN_URL`, `WINDCHILL_OAUTH_SCOPE`). Pass `--oauth-config <path>` to `demo/app.py` if stored elsewhere.

Optional local OCR on Windows can be installed with:

```powershell
winget install --id UB-Mannheim.TesseractOCR --exact --source winget
```

`start_demo.ps1` automatically detects Tesseract and enables local OCR when available, while permitting up to 32 MiB `.docx` / `.xls` files for large engineering specifications.

## Local-file demo mode (offline / no Windchill OAuth)

Python 3.10+ is required. Place authorized scenario files under `test_documents/<case_dir>` and `test_documents/<case_dir>/children` matching [`scenario.json`](./scenario.json) (or pass `--historical-fixtures` for synthetic local snapshots):

```powershell
python -m pip install -r .\demo\requirements.txt
python .\demo\app.py
```

Open <http://127.0.0.1:8765>.

## Example prompts

- `"What is the impact of ST1126-2's latest revision changes on its downstream documents?"`
- `"What changed between ST1126-2 AC and AD? Summarize the key substantive changes."`
- `"How many direct downstream documents does ST1126-2 have, and what are their versions?"`
- `"What about its upstream documents?"`
- `"What are the version and lifecycle state of D0000456752?"`
- `"Summarize CC0302."`

## Running tests

From the repository root:

```powershell
Set-Location .\demo
..\.venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"
```
