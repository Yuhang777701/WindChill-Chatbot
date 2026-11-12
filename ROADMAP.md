# Windchill Chatbot – Requirements & Roadmap

> **For the coding agent:** Read this file, `demo/README.md` and `docs/ARCHITECTURE.md` (if it exists) before any work.
> The code is the source of truth. If `docs/ARCHITECTURE.md` does not exist yet, create it in Phase 0 from the current code.
> Work **one phase at a time, in order**. For each phase: inspect the code, propose a plan,
> and **wait for my confirmation before editing**. Do not start the next phase until I say so.

---

## 1. Long-term vision

The chatbot must eventually analyze **all Windchill document types** (Word, Excel, PDF, and more later)
across **many documents** and documents with **hundreds of pages**, for:

1. Document Q&A
2. Revision comparison (old vs new version of a document)
3. **Parent → child impact analysis** (main business goal): when a parent document gets a new revision,
   identify which downstream child documents / sections / rows may be affected, with evidence,
   so child owners can be notified and review them.

The output must be **relevant, evidence-based, and measurable** (we must be able to prove quality with metrics).

---

## 2. Design principles (apply to every change)

- **Limits are configuration, not architecture.** File types, size limits, document counts, top-K, etc.
  live in config, never hard-coded in routing or business logic.
- **One content-acquisition layer.** Every route that needs document content uses the same layer.
- **Pluggable extractors.** New formats are added by implementing one extractor interface,
  never by special-casing formats in routing.
- **Citable blocks.** Every extractor outputs blocks with location metadata
  (document number, version, section / sheet / row / page, block ID) so all answers can cite evidence.
- **Storage behind an interface.** Callers never write SQL directly; storage is swappable.
- **Clear failure reasons.** When something is unsupported, say the real reason
  (format, size, permission, missing revision) instead of a generic refusal.
- **Context continuity.** Verified evidence from earlier turns must be available to later turns;
  follow-ups must not contradict already-verified results.
- **Parent change detection stays deterministic.** Use diffing to find changes; the LLM interprets
  and classifies them, it does not "search" for them.
- **Read-only toward Windchill.** Never modify, publish, or approve Windchill data.
- **No secrets in code or in the repo.** Use `.env` (git-ignored).
- **Keep existing tests passing.** Add tests for every new behavior.
- **Update `docs/ARCHITECTURE.md` and `demo/README.md`** at the end of each phase.

---

## 3. Known problems to fix

| # | Problem | Observed example |
|---|---|---|
| P1 | Limitations are hard-coded in routing/logic | Word-only, single-document content paths |
| P2 | Acquisition supports DOC/DOCX only | Real Windchill documents are a mix of **Excel, PDF and Word** (confirmed). Downstream FMEA docs of 81440885 J.3 cannot be read |
| P3 | Multi-document content requests are rejected | "Can these 3 files be downloaded and what does each say?" was routed to `tool_task`, which only supports metadata/relations |
| P4 | Follow-up turns lose context | Bot later said it could not confirm the downstream relation / metadata it had verified in previous turns |
| P5 | Documents are downloaded on every question | No persistent local store of extracted blocks and embeddings |
| P6 | Retrieval is flat paragraph-level | No section/row awareness, no hierarchical retrieval, no reranker; untested on hundreds of pages |
| P7 | Quality is not measurable | Only 5 developer smoke cases; no repeatable evaluation |

---

## 4. Phases

### Phase 0 – Extensibility review (design only, no code)

- List every hard-coded limitation and where it lives.
- Propose the target architecture covering sections 2 and 3: acquisition layer, extractor interface,
  shared evidence store across turns, storage interface, and how all routes reuse them.
- Propose small, testable migration steps and their dependencies.
- Write the review to `docs/PHASE0_REVIEW.md`.
- Create `docs/ARCHITECTURE.md` describing the **current** system (modules, routes, data flow, limits), based on the code.

**Done when:** I have reviewed and confirmed the design.

### Phase 1 – Core refactor (fixes P1, P3, P4)

- Introduce the unified content-acquisition layer and the extractor interface; move the existing
  DOC/DOCX logic behind it.
- Multi-document content requests (e.g. "summarize each of these 3 documents") acquire content
  per document, bounded by a configurable max document count.
- Shared evidence store: verified metadata, relations, and content evidence from earlier turns are
  passed to follow-up turns (including the conversation route).
- Unsupported cases return the real reason.

**Done when:** existing tests pass; asking for the content of several downstream documents works;
follow-up questions no longer contradict earlier verified results.

### Phase 2 – Multi-format extraction (fixes P2)

Real documents are confirmed to include **Excel, PDF and Word**, so all three must be first-class.
Detect the actual format of each document's primary content before extraction; do not assume Word.

- **XLSX extractor:** blocks per sheet / row (or logical row groups), keeping header context
  (column names) in each block so rows are understandable on their own. Must handle FMEA-style tables.
- **PDF extractor:** blocks per page / paragraph, with page numbers.
- Revision comparison and impact analysis must work with these formats (row-level diff for Excel).
- Configurable size limits per format.

- Cross-format impact analysis must work (e.g. Word or PDF parent → Excel child).
- Scanned/image-only PDFs: report clearly that no text layer exists (OCR is out of scope for now).

**Done when:** at least one real Excel, one PDF and one Word document can each be read, summarized
with citations, and used in impact analysis – including the 3 downstream FMEA documents of 81440885 J.3
(D2000050524 A.5, D2000050811 A.4, D0000463883 B.9).

### Phase 3 – Persistent local store (fixes P5)

- Define storage interfaces (e.g. `DocumentStore`, `VectorStore`).
- Implement them with **SQLite now** (embeddings may be stored as BLOBs and searched with numpy).
- Design so a **PostgreSQL + pgvector** implementation can be added later **without changing callers**
  (PostgreSQL is not available yet – do not depend on it).
- Ingest once: download → extract → chunk → embed → store, keyed by document number + version.
  Re-use stored data on later questions; re-ingest only when the version changes.

**Done when:** asking about the same document version twice does not download or re-embed it.

### Phase 4 – Evaluation harness (fixes P7)

- Eval case format (JSON or YAML): parent document + versions, parent change (text or change ID),
  child document, expected relevant child block IDs / sections / rows, and optionally expected impact label.
- Migrate the existing 5 smoke cases into this format.
- Script that runs lexical-only, semantic-only, and hybrid retrieval (and later reranked retrieval)
  and reports **Recall@1/3/5/10, MRR**, false positives, and per-case misses.
- Results saved to timestamped files so runs can be compared.
- New cases can be added without code changes (cases will be labeled with a business user).
- Add an "Evaluation" section to `demo/README.md`.

**Done when:** one command produces a baseline report for the current retrieval.

### Phase 5 – Large-document RAG (fixes P6)

Implement **one improvement at a time** and compare each against the baseline with the harness:

1. **Structure-aware chunking:** section/heading tree for Word/PDF, sheet/row for Excel.
2. **Contextual headers:** prefix each chunk with `document > section path` (or `sheet > columns`) before embedding.
3. **Section-aware parent diff:** align old/new versions by section first, then diff inside sections;
   skip unchanged sections (e.g. by hash) so hundreds of pages stay fast.
4. **Hierarchical retrieval:** retrieve candidate sections first, then blocks inside them;
   return the surrounding section as context (small-to-big).
5. **Reranker:** rerank the hybrid top 30–50 candidates down to top N.
6. **Pre-filtering children:** use Windchill relations and explicit references / key entities
   (numbers, part numbers, requirement IDs) before semantic retrieval.

Also record runtime and token usage on large documents.

**Done when:** each improvement has before/after metrics, and the pipeline runs on a document with hundreds of pages.

### Phase 6 – Output relevance

- Structured impact types: `conflict / needs update / reference only / no impact / insufficient evidence`.
- Ranked results (High / Medium / Low) combining retrieval score, explicit references, entity matches,
  and LLM severity; show High by default, others collapsed.
- Each impact card shows: child document → section/page/row → parent change → impact type → reason → evidence from both sides.
- A coverage note: how many children/sections were checked and where evidence was insufficient.
- Optional self-verification step: check that each conclusion is supported by the cited text.

**Done when:** impact output on real documents is ranked, cited, and states its coverage.

---

## 5. Out of scope for now (do not implement unless I ask)

- Switching to PostgreSQL + pgvector (only keep the interface ready)
- Relationship sync (event-driven or scheduled)
- BOM expansion and "Described By" documents
- Any write action to Windchill

---

## 6. Working rules for the agent

1. One phase at a time; propose a plan first and wait for confirmation.
2. Keep changes small and testable; do not refactor unrelated code.
3. Git: work on a feature branch per phase (e.g. `feature/phase1-refactor`); I merge into `main` and tag stable versions.
   `main` must always be demo-ready.
4. Run the tests before saying a phase is done, and report what was tested.
5. At the end of each phase, update `docs/ARCHITECTURE.md`, `demo/README.md`, and the progress log below.
6. If something in this file is unclear or conflicts with the code, ask instead of guessing.

---

## 7. Progress log

| Phase | Status | Branch / tag | Notes |
|---|---|---|---|
| 0 Extensibility review | Complete; test gate unblocked | `feature/phase0-extensibility-review` | Design written first. Initial full suite blocked by missing N/AY originals. User-authorized historical block snapshots now preserve every existing assertion; all 261 tests pass. See fixture resolution below. |
| 1 Core refactor | Complete | `feature/phase1-refactor` | Shared acquisition and DOC/DOCX extractor interface; configurable content scope; explicit multi-file content routing; origin-scoped verified evidence on planner, conversation and follow-up paths. Full suite: 269 tests passed. Word blocks, citation anchors and retrieval ranking unchanged. |
| 2 Multi-format extraction | Implemented; real FMEA acceptance pending | `feature/phase2-formats` | Actual-format detection; XLSX row/header evidence and row diff; PDF page evidence/no-text-layer errors; configurable limits; library/UI/MIME/citation support. Full suite: 280 tests pass. Real Word/PDF checked; real Excel and the three named FMEA versions are unavailable locally, so their live extraction/summaries remain unverified. No retrieval ranking changes. |
| 3 Persistent local store | Complete | `feature/phase3-store` | Injectable DocumentStore/VectorStore; SQLite extracted JSON and per-block float32 BLOBs; exact version/source/parser/model identities; reuse across restarts/new case combinations; binary-cache migration, deletion and integrity handling. Full suite: 288 tests pass. No ranking/chunking/embedding-text changes or PostgreSQL dependency; existing WRS lexical-only startup preserved. |
| 4 Evaluation harness | Complete | `feature/phase4-evaluation` | Five original smoke cases migrated to JSON; unchanged lexical/hybrid rankers plus semantic-only evaluation; Recall@1/3/5/10, MRR, label-relative false positives and per-case misses; timestamped reports. Real three-mode baseline retained; full suite: 303 tests pass. See baseline note below. |
| 5 Large-document RAG | Not started | | |
| 6 Output relevance | Not started | | |

### 2026-11-12 execution note

The current user request authorizes Phases 0-4 in sequence without intervening
confirmation, superseding the confirmation waits above for this run only. It also
requires stopping if test failures cannot be fixed. Phase 0's design artifacts
are committed as a blocked review checkpoint, not a claim that the phase gate
passed. Restore the authorized exact originals required by `demo/scenario.json`
and rerun the full suite before starting Phase 1. No test expectations, scenario
versions or RAG/retrieval logic were changed.

### 2026-11-12 fixture identity resolution

The user initially described QPR00029 M / RQIDC001 AV as relabeled N/AY.
Comparison with retained `demo/web/report.json` evidence disproved text identity:
QPR00029 N/M has 147/144 blocks and three differing groups; RQIDC001 AY/AV
has 665/659 blocks and 47 differing groups. AY's tested 365-day extension clause
is absent from AV. No label-only substitution was made.

The user then authorized freezing retained N/AY blocks in `tests/fixtures` and
using them in legacy tests when original DOCX files are missing. The fallback is
test-only and checksum-validated; all original assertions and scenario labels
remain intact. Three separate tests cover current M/AV and fallback isolation,
without imposing the 365-day clause on AV. Full suite: **261 tests passed**.
Production acquisition never substitutes historical snapshots for current files.
Continue Phases 1-4 using this explicit historical test/evaluation baseline;
stop before Phase 5.

### 2026-11-12 Phase 4 baseline and stopping point

Implemented [the evaluation harness](demo/evaluate_retrieval.py) and
[data-driven cases](demo/evaluation/smoke_cases.json). Queries and expected
anchors exactly match the old five smoke cases. Parent/child versions, optional
source hashes, change IDs and expected evidence locations are checked against
the selected corpus. Additional cases require data changes only. Reports retain
expected impact labels for later scoring, but do not claim to evaluate generated
answers or impact decisions.

The [retained baseline](demo/evaluation/baselines/20261112T050852.954625Z-6f2405876dc6c9d48505.json)
ran successfully against the configured Seagate gateway using
`azure/text-embedding-3-small`, 512 dimensions, in 7.826 seconds:

| Mode | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | Label-relative FP@10 |
|---|---:|---:|---:|---:|---:|---:|
| Lexical | 0% | 20% | 40% | 40% | 0.1500 | 22 |
| Semantic | 0% | 40% | 40% | 60% | 0.2579 | 47 |
| Hybrid | 0% | 60% | 60% | 80% | 0.3063 | 46 |

The JSON includes all cutoff false positives and per-case misses. At ten,
lexical misses all three child queries, semantic misses parent end-date and
child temporary-deviation, and hybrid misses only child temporary-deviation
(first relevant rank 18). MRR uses all eligible ranked candidates. Labels are
incomplete developer smoke judgments, not proof of business precision or
accuracy. Historical N/AY relevance is not transferred to current M/AV.

Full suite: **303 tests passed** in 103.341 seconds, including 15 new harness
tests. Architecture and demo guide are updated. Phase 2's real Excel and named
FMEA versions remain unavailable, so live extraction, generated summaries and
business acceptance for those documents are still unverified.

**Stopped before Phase 5.** No production ranking, chunking, threshold, fusion,
embedding-input or reranking changes were made. No merge, tag or push performed.
