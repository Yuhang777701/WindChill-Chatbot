# Windchill Impact Copilot

A local, English-language chatbot for **ST1126-2 AC → AD** and seven user-confirmed downstream documents. The interface uses a restrained Copilot-inspired layout, not Microsoft branding.

For a Chinese explanation of the architecture, Python modules, revision comparison and downstream impact analysis, see [当前架构与实现说明](./ARCHITECTURE.zh-CN.md).

The original documents stay unchanged. Local Python code extracts evidence and compares revisions. When a question is sent, selected excerpts and recent conversation context are sent to the configured model. This is **not an offline model**.

## Quick start

Python 3.10+ is required. From the project root:

The repository does not include the original business documents, generated source-text snapshots, conversation history or real credentials. Obtain the inputs through an authorized channel and place them in the root-level `parent_document` and `child_document` folders using the filenames in [`scenario.json`](./scenario.json). All scenario inputs are required to build the case and run the real-file regression tests.

```powershell
python -m pip install -r .\demo\requirements.txt --index-url https://pypi.tuna.tsinghua.edu.cn/simple
python .\demo\app.py
```

Open <http://127.0.0.1:8765>. The server only listens on the local loopback interface. Stop it with Ctrl+C in its terminal. Use `--port 8766` if the default port is occupied.

The model connection uses Python's standard library: no OpenAI SDK, new frontend package or CDN is required. The existing `olefile` dependency is only for the legacy `.doc` file.

## Seagate GenAI configuration

The project configuration uses Seagate's GenAI Tier1/Tier2 gateway and the documented `azure/gpt-4.1-mini` model. `MODEL_PROVIDER=openai` selects the **OpenAI-compatible protocol**, not the company issuing the token. The explicit `OPENAI_BASE_URL` below sends requests to Seagate, not OpenAI's public endpoint.

Create a GenAI Tier1/Tier2 token yourself in [Seagate Copilot Profile](https://copilot.seagate.com/org/settings/profile) under **GenAI Models Tier1/Tier2 > API Management**. Configure [`.env`](./.env):

```dotenv
MODEL_PROVIDER=openai
OPENAI_BASE_URL=https://models.agents.seagate.com/v1
OPENAI_MODEL=azure/gpt-4.1-mini
OPENAI_EMBEDDING_MODEL=azure/text-embedding-3-small
OPENAI_API_KEY=replace_with_your_key
```

`OPENAI_API_KEY` holds the Seagate-issued token in this configuration. Do not substitute a CodeAssist token or a DeepSeek/OpenAI public-service key. The GenAI and CodeAssist services have different endpoints, tokens and intended uses.

See [`.env.example`](./.env.example). **Keep your actual key private. Do not copy it into chat, frontend code, screenshots or a commit.** Follow the current company [authentication guidance](https://devdocs.agents.seagate.com/genai-models/getting-started/authentication/) and approved application uses. Run live checks only with authorization; the token stays server-side and never enters model prompts. Automated unit tests use synthetic tokens with mocked model transport.

The first application startup with `OPENAI_EMBEDDING_MODEL` enabled sends the extracted paragraphs from all nine supplied documents to the configured embeddings endpoint. This builds a local binary vector cache under `demo/state/embeddings`; the cache contains vectors and identifiers, not paragraph text. Each question also sends its retrieval query to that endpoint. If company policy or model access does not permit embeddings, set `OPENAI_EMBEDDING_MODEL=` to disable them; the interface reports that it is using lexical-only retrieval instead. Restart the server after changing `.env`. Environment variables take precedence over `.env`; remove old provider/base URL overrides before starting. Remote endpoints must use HTTPS and TLS certificate verification stays enabled. Redirects are rejected.

Requests follow the [Chat Completions contract](https://devdocs.agents.seagate.com/genai-models/api/chat-completions/): `/v1/chat/completions`, bearer authentication, `max_completion_tokens` and strict JSON-schema output. Python also validates response shape, source IDs, requested document coverage, and parent/child citation linkage before saving a successful turn. Errors never trigger an automatic switch to another endpoint or a canned success answer.

Greetings deliberately send no document excerpts. Their schema leaves evidence-backed sections empty, so a welcome message does not need invented citations. General suggestions belong in follow-up questions. The UI labels these replies **Conversation**, not grounded analysis, and hides empty source lists.

Document questions and change-impact analyses use separate retrieval paths. Document Q&A searches the selected file(s), or all nine files when none are specified, and returns cited answers without impact cards. Impact analysis keeps the deterministic AC → AD diff, embeds each substantive parent change as its own search query, and retrieves candidate excerpts from the user-confirmed downstream set. Lexical and semantic rankings are merged; each generated impact must name a `CHG-xx` and cite both that change's parent text and its own child document. Similarity identifies candidates only; it is not proof of impact or conflict. Change-summary questions use the deterministic diff directly. The review matrix is refreshed with per-change hybrid candidates when the vector cache is ready.

Revision comparisons now have a separate prompt, schema and renderer. The model receives only substantive old/new evidence, groups it into at most six themes, keeps reference/terminology/requirement categories separate, and contrasts Before / After in at most 60 words per side. The server binds exact sources from the selected change IDs, adds deterministic administrative/editorial/uncertain groups, and verifies that every scoped raw change appears exactly once. Replacements must retain both old and new sources; additions/deletions retain the side that exists. Secondary changes are collapsed, uncertain text has a verification notice, and all raw diffs remain inspectable. Source binding establishes structural traceability, not semantic correctness. Older saved answers remain readable.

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

For this single-user, nine-file prototype, folders and JSON are sufficient:

| Data | Location |
|---|---|
| Original Word files | Parent and child document folders outside the demo |
| Scope and explicit file versions | [scenario.json](./scenario.json) |
| Extracted paragraphs, hashes, diffs and retrieval coverage | Generated `web/report.json` and `web/data.js` |
| Embedding vectors | Private local binary cache at `state/embeddings/`; rebuilt if the case or model changes |
| Conversations, evidence snapshots, generated answers and failures | Private `state/sessions/*.json` |
| Legacy human review decisions | Existing browser local storage is preserved; no current editing/import/export UI |
| Model credentials | Server-only `.env` or process environment |

Generated files and credentials are ignored by [`.gitignore`](./.gitignore). They are not served as public static paths. The browser obtains authorized local API data from the Python server; there is no file upload to an arbitrary host. This prototype has no multi-user authentication, so do not expose it on a shared network.

Consider PostgreSQL later for multiple users, concurrent edits, production permissions, incremental Windchill synchronization, structured reporting and audit requirements. `pgvector` is optional and only needed if PostgreSQL is chosen for vector retrieval. It is not required merely because the application is a chatbot.

## Evidence and coverage boundaries

- AC → AD order and the seven downstream relationships come from the user. Link types, depth, lifecycle state, version selection and completeness outside that set have not been verified through an API.
- Paragraph-level diff is deterministic; change categories are case-specific, not a universal workflow classifier.
- Chat evidence retrieval uses lexical ranking plus embeddings when the configured model is available. The first run indexes all extracted paragraphs locally; an explicit lexical-only mode remains available. Retrieval can still miss relevant excerpts, and no-match is not proof of no impact.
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

To compare lexical and hybrid top-eight seed retrieval using five source-checked developer smoke cases:

```powershell
python .\demo\evaluate_retrieval.py --live
```

This command makes real embedding requests, not chat-generation requests. In the initial check, lexical retrieval found the expected seed in 2/5 cases and hybrid retrieval in 4/5. One miss is intentionally retained. This small, developer-curated set is **not** a human-labelled evaluation of precision, false positives, or business impact correctness; expand it with process-owner labels before making quality claims.

Provider tests cover the Seagate gateway's request URL, model, token-limit parameter, schema mode, and explicit failures without endpoint fallback. They do not use the real `.env` token. The welcome screen now retains only the downstream-impact and revision-comparison cards; the 60-day example and document-question cards are removed, without removing those conversational capabilities.

The citation fix passed **36 targeted grounding, provider, session and HTTP tests**. Regressions cover evidence-free greeting schemas, source-ID constraints, document-specific citations, one validated correction, rejection after a second invalid answer, and no retry on transport errors. The authorized live checks described above are separate from fixture-based tests.

The current full suite passed **95 tests**, including cache checksums/invalidation, exact-version routing, per-change impact citations, grouped comparison coverage, independent theme categories, exact word limits, deterministic source binding, one bounded correction and legacy-history compatibility. Historical real calls verified scoped Q&A, targeted and seven-document impact, and revision summaries; these are connectivity/source-linkage checks, not business-accuracy guarantees. The current comparison implementation also has a separately authorized live browser check using the user's original parent-version question.

The final live acceptance call was blocked by gateway HTTP 429 (rate/quota), so it is not reported as a final model-quality pass. An isolated, explicitly labeled UI fixture verified the final comparison renderer, full change accounting, source navigation, history restoration, QA/impact rendering, error display and narrow-screen layout without live model requests.

VS Code command palette → **Tasks: Run Task**:

- `Windchill demo: start`
- `Windchill demo: validate`
- `Windchill chatbot: model smoke test`

The chat UI needs the running Python server; opening the HTML through `file://` is not supported.

## Main implementation files

- [documents.py](./documents.py): read-only DOCX/DOC extraction.
- [analysis.py](./analysis.py): parent diff and baseline evidence ledger.
- [retrieval.py](./retrieval.py): local binary embedding cache, lexical/semantic rank fusion and per-change candidates.
- [evaluate_retrieval.py](./evaluate_retrieval.py): explicit live retrieval smoke comparison.
- [chat.py](./chat.py): query context, citation validation and local conversation files.
- [llm.py](./llm.py): server-only configuration and model requests.
- [app.py](./app.py): localhost HTTP API and static UI.
- [web/](./web/): English conversation interface, source drawer and in-chat deterministic change comparison.

Next, run the greeting-only connection check yourself, then have a process owner assess an actual impact answer against a known historical change. Only after that should this prototype be expanded to live Windchill relationships or production storage.
