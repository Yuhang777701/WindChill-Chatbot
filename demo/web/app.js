"use strict";

(() => {
  const $ = (selector) => document.querySelector(selector);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
  const icon = (name, className = "") => `<svg class="${className}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const categoryNames = {
    requirement: "Requirement", reference: "Reference", terminology: "Terminology",
    editorial: "Editorial", administrative: "Approvals / history", unclassified: "Manual classification"
  };
  const assessments = {
    review_required: "Review required",
    no_direct_conflict_found: "No direct conflict in excerpts",
    insufficient_evidence: "Insufficient evidence"
  };
  const pairStatuses = {candidate: "Candidate", no_match: "No match", manual: "Manual check"};
  const reviewNames = {
    pending: "Not reviewed", potential: "Possibly affected", confirmed: "Recommend an update",
    not_applicable: "Not applicable / no update", insufficient: "Insufficient evidence"
  };
  const focus = (change) => ["requirement", "reference", "terminology"].includes(change.category);
  let data, status, documents = [], documentsById = new Map(), sessions = [];
  let active = null, busy = false, pending = null, view = "chat";
  let reviews = {}, reviewStorageKey = "", reviewPairId = "";
  let sourceId = "", sourceAnchor = "", sourceQuery = "";
  let selectedCategory = "focus";
  const activeKey = "windchill-impact-active-chat";

  function notice(message, error = false) {
    $("#notice").textContent = message;
    $("#notice").classList.toggle("error", error);
    $("#notice").hidden = false;
  }
  async function api(path, body) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), path === "/api/chat" ? 250000 : 15000);
    try {
      const response = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        headers: body === undefined ? {} : {"Content-Type": "application/json"},
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal
      });
      const text = await response.text();
      let result;
      try { result = JSON.parse(text); }
      catch { throw new Error("The local server returned an invalid response. Check its terminal and restart if needed."); }
      if (!response.ok) throw new Error(result.error || `Request failed (HTTP ${response.status}).`);
      return result;
    } catch (error) {
      if (error.name === "AbortError") throw new Error("The request timed out. The server may still finish; reopen this conversation before retrying.");
      if (error instanceof TypeError) throw new Error("Cannot reach the local server. Start demo\\app.py and reload this page.");
      throw error;
    } finally { clearTimeout(timer); }
  }
  function saveActiveId(id) {
    try {
      if (id) localStorage.setItem(activeKey, id);
      else localStorage.removeItem(activeKey);
    } catch { notice("This browser cannot remember the active conversation. Conversations are still saved in the local server folder.", true); }
  }
  function updateSend() {
    $("#send").disabled = busy || !data || !status?.ready || !$("#question").value.trim();
    $("#new-chat").disabled = busy;
    $("#question-mode").disabled = busy;
    $("#question-document").disabled = busy;
    $("#export-chat").disabled = !active?.turns?.length || busy;
    document.querySelectorAll(".starter,.follow-up,.recent-chat").forEach((button) => { button.disabled = busy; });
  }
  function scrollConversation() {
    if (view === "chat") requestAnimationFrame(() => $("#chat-form").scrollIntoView({block: "end", behavior: "smooth"}));
  }
  function showView(name) {
    view = name;
    for (const candidate of ["chat", "documents", "changes", "coverage"]) {
      $(`#${candidate}-view`).hidden = candidate !== name;
    }
    document.querySelectorAll(".nav").forEach((button) => button.classList.toggle("active", button.dataset.view === name));
    $("#view-name").textContent = {chat: "Chat", documents: "Sources", changes: "Revision changes", coverage: "Review coverage"}[name];
    $("#sidebar").classList.remove("mobile-open");
    if (!data) return;
    if (name === "documents") renderDocuments();
    if (name === "changes") renderChanges();
    if (name === "coverage") renderCoverage();
  }
  function renderRecent() {
    $("#recent-chats").innerHTML = sessions.length ? sessions.map((session) =>
      `<button class="recent-chat ${active?.id === session.id ? "selected" : ""}" data-session="${esc(session.id)}" title="${esc(session.title)}">${esc(session.title)}</button>`
    ).join("") : '<p class="sidebar-empty">Your conversations will appear here.</p>';
    updateSend();
  }
  async function refreshSessions() {
    const result = await api("/api/sessions");
    sessions = result.sessions;
    renderRecent();
  }
  async function loadSession(id) {
    if (busy) return;
    try {
      active = await api(`/api/sessions/${id}`);
      const lastTurn = active.turns.at(-1);
      $("#question-mode").value = lastTurn?.requested_mode || "auto";
      $("#question-document").value = lastTurn?.selected_document_id || "";
      saveActiveId(id);
      pending = null;
      showView("chat"); renderChat(); renderRecent();
    } catch (error) { notice(error.message, true); }
  }
  function newConversation() {
    if (busy) return;
    active = null; pending = null; saveActiveId(null);
    $("#question").value = "";
    $("#question-mode").value = "auto";
    $("#question-document").value = "";
    $("#notice").hidden = true;
    showView("chat"); renderChat(); renderRecent();
    $("#question").focus();
    window.scrollTo({top: 0, behavior: "smooth"});
  }
  function citationRenderer(turn) {
    const sourceById = new Map(turn.sources.map((source) => [source.id, source]));
    const numbers = new Map();
    function citations(ids) {
      return `<span class="citations">${ids.map((id) => {
        const source = sourceById.get(id);
        if (!source) return "";
        if (!numbers.has(id)) numbers.set(id, numbers.size + 1);
        return `<button class="citation" data-source="${esc(source.document_id)}" data-anchor="${esc(source.anchor)}" title="${esc(source.filename)} · ${esc(source.anchor)}" aria-label="Source ${numbers.get(id)}: ${esc(source.filename)}, paragraph ${esc(source.anchor)}">${numbers.get(id)}</button>`;
      }).join("")}</span>`;
    }
    function sourceList() {
      if (!numbers.size) return "";
      return `<details class="sources-list"><summary>${numbers.size} cited paragraphs · inspect source evidence</summary><div class="source-list-items">${[...numbers].map(([id, number]) => {
        const source = sourceById.get(id);
        return `<button class="source-list-item" data-source="${esc(source.document_id)}" data-anchor="${esc(source.anchor)}"><b class="citation">${number}</b><span>${esc(source.filename)}<small>${esc(source.anchor)} · extracted paragraph, not a page number</small></span></button>`;
      }).join("")}</div></details>`;
    }
    return {citations, sourceList};
  }
  function renderAnswer(turn) {
    const answer = turn.answer;
    const {citations, sourceList} = citationRenderer(turn);
    const summaryCitations = citations(answer.citations);
    const changes = answer.parent_changes.length ? `<h3 class="section-heading">${icon("compare")}Key parent changes</h3>${answer.parent_changes.map((change) =>
      `<div class="parent-change"><span class="change-code">${esc(change.change_id)}</span>${esc(change.summary)}${citations(change.citations)}</div>`
    ).join("")}` : "";
    const docs = answer.documents.map((doc) =>
      `<details class="impact-document" open><summary><span class="doc-symbol">${icon("file")}</span><span class="impact-document-title"><strong>Impact on ${esc(doc.document_id)}</strong><small>Supplied downstream revision · evidence-based review</small></span><span class="assessment-tag ${esc(doc.assessment)}">${esc(assessments[doc.assessment])}</span>${icon("chevron", "doc-chevron")}</summary><div class="document-detail"><p class="document-overview">${esc(doc.overview)}${citations(doc.citations)}</p><h4 class="document-section-title"><span class="tiny-square"></span>Relevant areas</h4>${doc.relevant_areas.length ? `<ul class="grounded-list">${doc.relevant_areas.map((area) => `<li>${esc(area.text)}${citations(area.citations)}</li>`).join("")}</ul>` : '<p class="document-overview">No sufficiently relevant clause was established in the selected excerpts.</p>'}<h4 class="document-section-title"><span class="tiny-square amber"></span>Potential impacts</h4>${doc.potential_impacts.length ? doc.potential_impacts.map((impact, index) =>
        `<section class="potential-impact"><h4>${index + 1}. ${esc(impact.title)} <span class="change-code">${esc(impact.change_id)}</span></h4><p>${esc(impact.reason)}${citations(impact.citations)}</p><p class="action-line"><strong>Recommended action:</strong> ${esc(impact.recommended_action)}</p></section>`
      ).join("") : '<p class="document-overview">No specific impact is asserted from the available evidence. This is not an exhaustive clearance.</p>'}<div class="conclusion"><strong>Conclusion</strong>${esc(doc.conclusion)}${citations(doc.citations)}</div></div></details>`
    ).join("");
    const actions = answer.recommended_actions.length ? `<h3 class="section-heading">${icon("check")}Recommended next steps</h3><ol class="grounded-list">${answer.recommended_actions.map((action) => `<li>${esc(action.text)}${citations(action.citations)}</li>`).join("")}</ol>` : "";
    const limitations = answer.limitations.length ? `<aside class="limitations"><strong>What this answer cannot establish</strong><ul>${answer.limitations.map((limitation) => `<li>${esc(limitation)}</li>`).join("")}</ul></aside>` : "";
    const followUps = answer.follow_up_questions.slice(0, 3).map((question) => `<button class="follow-up" data-prompt="${esc(question)}">${esc(question)} ↗</button>`).join("");
    const sourceSummary = sourceList();
    const correctionNote = turn.validation_errors?.length ? "<span>Evidence check corrected on retry</span>" : "";
    const body = `<h2>${esc(answer.title)}</h2><p class="answer-summary">${esc(answer.summary)}${summaryCitations}</p>${changes}${docs}${actions}${limitations}${sourceSummary}<div class="answer-tools"><span>Generated with ${esc(turn.model)} · ${(turn.duration_ms / 1000).toFixed(1)}s</span>${correctionNote}<span>Saved locally</span><button class="text-button" data-export-turn="${esc(turn.id)}">Export answer</button></div><div class="follow-ups">${followUps}</div>`;
    const modeLabel = {
      document_qa: "Document Q&A",
      impact_analysis: "Impact analysis",
      change_summary: "Revision summary",
      conversation: "Conversation"
    }[turn.mode] || "Document answer";
    const retrievalLabel = turn.mode === "change_summary" ? "Deterministic diff" :
      turn.retrieval_method?.toLowerCase().includes("hybrid") ? "Hybrid retrieval" :
        turn.mode === "conversation" ? "" : "Lexical retrieval";
    const evidenceLabel = turn.mode === "conversation" ? "Conversation" :
      `${modeLabel}${retrievalLabel ? ` · ${retrievalLabel}` : ""}`;
    const scope = turn.retrieved_documents?.length
      ? `<details class="retrieval-details"><summary>Search scope: ${turn.retrieved_documents.length} document versions</summary>${turn.retrieved_documents.map((doc) => esc(doc.filename)).join(" · ")}<p>${esc(turn.retrieval_method)}</p></details>` : "";
    return `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot<span class="model-tag">${esc(evidenceLabel)}</span></div><div class="answer-body">${body}${scope}</div></article>`;
  }
  function renderChat() {
    const turns = active?.turns || [];
    const hasMessages = turns.length > 0 || pending;
    $("#welcome").hidden = Boolean(hasMessages);
    $("#messages").hidden = !hasMessages;
    $("#chat-view").classList.toggle("in-conversation", Boolean(hasMessages));
    $("#messages").innerHTML = turns.map((turn) =>
      `<div class="user-message"><div class="user-bubble">${esc(turn.question)}</div></div>${turn.status === "complete" ? renderAnswer(turn) :
        `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot</div><div class="turn-error"><p>${esc(turn.error)}</p><p>No generated impact conclusion was substituted.</p><button class="text-button" data-prompt="${esc(turn.question)}">Retry this question</button></div></article>`}`
    ).join("") + (pending ? `<div class="user-message"><div class="user-bubble">${esc(pending.question)}</div></div><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot</div><div class="thinking" role="status"><span class="thinking-dots"><i></i><i></i><i></i></span><div>Waiting for ${esc(status.model)}<small id="thinking-time">Retrieving evidence and requesting a model response…</small></div></div>` : "");
    updateSend();
  }
  async function sendQuestion(question) {
    if (busy || !data) return;
    question = question.trim();
    if (!question || question.length > 6000) { notice("Enter a question between 1 and 6,000 characters.", true); return; }
    if (!status?.ready) {
      $("#question").value = question;
      notice(`Question drafted; nothing was sent. ${status?.error || "Model setup is pending."}`, true);
      updateSend();
      return;
    }
    busy = true;
    const submittedAt = Date.now();
    pending = {question};
    $("#question").value = ""; $("#notice").hidden = true;
    showView("chat"); renderChat(); scrollConversation();
    const timer = setInterval(() => {
      if ($("#thinking-time")) $("#thinking-time").textContent = `${Math.round((Date.now() - submittedAt) / 1000)}s elapsed · The model is still processing.`;
    }, 1000);
    try {
      if (!active?.id) {
        active = await api("/api/sessions", {case_id: data.case_id});
        saveActiveId(active.id);
      }
      active = await api("/api/chat", {
        case_id: data.case_id, session_id: active.id, question,
        mode: $("#question-mode").value, document_id: $("#question-document").value
      });
      pending = null;
      await refreshSessions();
      $("#model-dot").className = "status-dot ready";
    } catch (error) {
      const failedId = active?.id;
      if (failedId) {
        try { active = await api(`/api/sessions/${failedId}`); }
        catch (loadError) { notice(`Could not reload the saved conversation: ${loadError.message}`, true); }
      }
      const last = active?.turns?.at(-1);
      if (!last || last.question !== question || last.status !== "error") {
        if (!active) active = {id: null, turns: []};
        active.turns.push({id: `unsaved-${Date.now()}`, question, status: "error", error: error.message, unsaved: true});
      }
      pending = null;
      $("#question").value = question;
      $("#model-dot").className = "status-dot error";
      notice(error.message, true);
      try { await refreshSessions(); }
      catch (listError) { notice(`${error.message} Conversation list: ${listError.message}`, true); }
    } finally {
      busy = false; clearInterval(timer); renderChat(); renderRecent(); scrollConversation();
    }
  }
  function exportFile(value, filename) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: "application/json;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url; link.download = filename; document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function viewHeading(eyebrow, title, description) {
    return `<section class="view-heading"><span class="eyebrow">${esc(eyebrow)}</span><h1>${esc(title)}</h1><p>${esc(description)}</p></section>`;
  }
  function renderDocuments() {
    $("#documents-view").innerHTML = viewHeading("YOUR EVIDENCE SET", "A small workspace. A traceable answer.", "The supplied files are the source snapshot for this prototype. AC is the previous parent revision; AD is the updated revision. Downstream membership was confirmed by the user, not fetched from Windchill.") +
      `<div class="file-grid">${documents.map((doc) => `<article class="file-card"><div class="file-card-header"><span class="doc-symbol">${icon("file")}</span><div><h2>${esc(doc.filename)}</h2><small>${doc.role === "parent_old" ? "Parent · previous revision" : doc.role === "parent_new" ? "Parent · updated revision" : "Downstream document"}</small></div></div><div class="file-stats"><span>${doc.blocks.length} paragraphs</span><span>${(doc.text_length / 1000).toFixed(1)}k characters</span><span>${Math.round(doc.bytes / 1024)} KB</span></div><p>${esc(doc.warnings[0])}</p><button class="text-button" data-source="${esc(doc.id)}">Explore extracted text →</button></article>`).join("")}</div><aside class="info-panel"><strong>Two referenced instructions are missing</strong><br>${esc(data.missing_references.join(" and "))} were not supplied. Their requirements cannot be inferred. Images, diagrams, automatic numbering and some auxiliary content are not covered by the text extraction.</aside><aside class="info-panel"><strong>No database is required for this prototype.</strong><br>Source files stay in the parent_document and child_document folders. Extracted evidence and conversation JSON files are stored locally. The API key is read by the Python server and is never sent to this browser. Sending a question transmits selected excerpts and conversation context to the configured model endpoint.</aside>`;
  }
  function renderChanges() {
    const filtered = data.changes.filter((change) => selectedCategory === "all" ||
      (selectedCategory === "focus" ? focus(change) : change.category === selectedCategory));
    $("#changes-view").innerHTML = viewHeading("VERSION-AWARE COMPARISON", "From AC to AD.", "Inspect the actual parent text differences before interpreting downstream impact. Paragraph anchors are extraction IDs, not Word page numbers. Editorial and approval-history changes remain visible.") +
      `<div class="toolbar"><span>${filtered.length} of ${data.changes.length} text changes</span><label>Show <select id="category-filter"><option value="focus">Requirements, references & terminology</option><option value="all">All text changes</option>${Object.entries(categoryNames).map(([key, name]) => `<option value="${key}">${esc(name)}</option>`).join("")}</select></label></div>` +
      filtered.map((change) => `<details class="change-card" id="change-${change.id}"><summary><span class="change-code">${esc(change.id)}</span><strong>${esc(change.title)}</strong><span class="category-tag">${esc(categoryNames[change.category])}</span>${icon("chevron", "doc-chevron")}</summary><div class="diff-grid">${["old", "new"].map((side) =>
        `<section class="diff-side"><h3>${side === "old" ? "AC · previous" : "AD · updated"}</h3><div class="diff-content">${change.diff[side].map((part) => `<span class="${part.kind}">${esc(part.text)}</span>`).join("") || "No corresponding text on this side."}</div></section>`
      ).join("")}</div><div class="diff-footer"><span>${esc(change.action)}</span>${change.old_blocks.map((block) => `<button class="text-button" data-source="${esc(data.parents.old.id)}" data-anchor="${esc(block.id)}">AC ${esc(block.id)}</button>`).join("")}${change.new_blocks.map((block) => `<button class="text-button" data-source="${esc(data.parents.new.id)}" data-anchor="${esc(block.id)}">AD ${esc(block.id)}</button>`).join("")}</div></details>`).join("");
    $("#category-filter").value = selectedCategory;
    $("#category-filter").addEventListener("change", (event) => {
      selectedCategory = event.target.value; renderChanges();
    });
  }
  function validateReviews(value) {
    if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid review record format.");
    const checked = {};
    for (const [key, entry] of Object.entries(value)) {
      if (!data.pairs.some((pair) => pair.id === key) || !entry || !Object.hasOwn(reviewNames, entry.status) ||
          typeof entry.note !== "string" || typeof entry.reviewer !== "string" || typeof entry.at !== "string" ||
          entry.note.length > 10000 || entry.reviewer.length > 200 ||
          (entry.status !== "pending" && (!entry.note.trim() || !entry.reviewer.trim()))) throw new Error("A review has an unknown pair or is missing its reviewer and rationale.");
      checked[key] = {status: entry.status, note: entry.note, reviewer: entry.reviewer, at: entry.at};
    }
    return checked;
  }
  function renderCoverage() {
    const reviewed = Object.values(reviews).filter((entry) => entry.status !== "pending").length;
    $("#coverage-view").innerHTML = viewHeading("NOTHING SILENTLY SKIPPED", "Coverage is not clearance.", `All ${data.changes.length} parent text changes are paired with all ${data.children.length} downstream files. This is a retrieval and manual-review ledger, not proof of exhaustive model review. ${reviewed} of ${data.pairs.length} pairs have a human decision.`) +
      `<div class="toolbar"><span>Candidate ≠ confirmed impact · No match ≠ no impact</span><div><button id="export-review" class="text-button">Export human reviews</button> · <label class="text-button" for="import-review">Import reviews</label><input id="import-review" type="file" accept=".json" hidden></div></div><div class="table-wrap"><table class="coverage-table"><thead><tr><th>Parent text change</th>${data.children.map((doc) => `<th>${esc(doc.id)}</th>`).join("")}</tr></thead><tbody>${data.changes.map((change) => `<tr><td><span class="change-code">${esc(change.id)}</span>${esc(change.title)}</td>${data.children.map((doc) => {
        const pair = data.pairs.find((entry) => entry.change_id === change.id && entry.document_id === doc.id);
        const human = reviews[pair.id]?.status !== "pending" && reviews[pair.id];
        return `<td><button class="matrix-button ${human ? "reviewed" : pair.status}" data-review-pair="${esc(pair.id)}">${human ? "Reviewed" : esc(pairStatuses[pair.status])}</button></td>`;
      }).join("")}</tr>`).join("")}</tbody></table></div><div id="review-detail"></div><p class="storage-note">Human decisions remain in this browser under the existing case key. Export them for handover. Model responses never become human decisions automatically.</p>`;
    if (reviewPairId) renderReview();
    $("#export-review").addEventListener("click", () => exportFile({case_id: data.case_id, reviews}, `human-reviews-${data.case_id}.json`));
    $("#import-review").addEventListener("change", async (event) => {
      try {
        const file = event.target.files[0]; if (!file) return;
        const imported = JSON.parse(await file.text());
        if (imported.case_id !== data.case_id) throw new Error("This review belongs to a different source snapshot.");
        const next = validateReviews(imported.reviews);
        localStorage.setItem(reviewStorageKey, JSON.stringify(next)); reviews = next;
        notice("Human reviews imported successfully."); renderCoverage();
      } catch (error) { notice(`Import failed: ${error.message} Existing records were not changed.`, true); }
    });
  }
  function renderReview() {
    const pair = data.pairs.find((entry) => entry.id === reviewPairId);
    if (!pair) return;
    const saved = reviews[pair.id] || {status: "pending", note: "", reviewer: ""};
    $("#review-detail").innerHTML = `<section class="review-panel"><h2>${esc(pair.change_id)} · ${esc(pair.document_id)}</h2><p class="storage-note">${esc(pair.note)}</p><button class="text-button" data-show-change="${esc(pair.change_id)}">Inspect the parent difference →</button>${pair.evidence.map((block) => `<div class="review-evidence">${esc(block.text)}<br><button class="text-button" data-source="${esc(pair.document_id)}" data-anchor="${esc(block.id)}">${esc(block.id)} · inspect context</button></div>`).join("") || '<p class="storage-note">No automatic candidate. Review the original text and extraction gaps manually.</p>'}<form id="review-form" class="review-form"><label>Human decision<select name="status">${Object.entries(reviewNames).map(([key, label]) => `<option value="${key}" ${key === saved.status ? "selected" : ""}>${esc(label)}</option>`).join("")}</select></label><label>Reviewer<input name="reviewer" maxlength="200" value="${esc(saved.reviewer)}"></label><label class="wide">Rationale and scope<textarea name="note" maxlength="10000">${esc(saved.note)}</textarea></label><div class="wide"><button class="primary-button">Save human review</button></div></form></section>`;
    $("#review-form").addEventListener("submit", (event) => {
      event.preventDefault();
      const form = new FormData(event.target);
      try {
        const entry = {
          status: form.get("status"), reviewer: form.get("reviewer").trim(),
          note: form.get("note").trim(), at: new Date().toISOString()
        };
        const next = validateReviews({...reviews, [pair.id]: entry});
        localStorage.setItem(reviewStorageKey, JSON.stringify(next)); reviews = next;
        notice("Human review saved in this browser. Export a copy for handover."); renderCoverage();
      } catch (error) { notice(`Not saved: ${error.message}`, true); }
    });
  }
  function openSource(docId, anchor = "") {
    sourceId = docId; sourceAnchor = anchor; sourceQuery = "";
    if (!documentsById.has(sourceId)) { notice("This source does not belong to the current snapshot.", true); return; }
    renderSource();
    if (!$("#source-dialog").open) $("#source-dialog").showModal();
    if (anchor) requestAnimationFrame(() => document.getElementById(`source-${anchor}`)?.scrollIntoView({block: "center"}));
  }
  function renderSource() {
    const doc = documentsById.get(sourceId);
    $("#source-title").textContent = doc.filename;
    $("#source-doc").innerHTML = documents.map((item) => `<option value="${esc(item.id)}" ${item.id === sourceId ? "selected" : ""}>${esc(item.filename)}</option>`).join("");
    $("#source-search").value = sourceQuery;
    $("#source-metadata").innerHTML = `${doc.blocks.length} extracted paragraphs · ${doc.text_length.toLocaleString("en")} characters<br>SHA-256: ${esc(doc.sha256)}<br>Anchors are paragraph identifiers, not page numbers.`;
    $("#source-warnings").innerHTML = doc.warnings.map((warning) => `<p>${esc(warning)}</p>`).join("") + `<p>${esc(data.scenario.relationship_source)}</p>`;
    renderSourceBlocks();
  }
  function renderSourceBlocks() {
    const doc = documentsById.get(sourceId);
    const query = sourceQuery.trim().toLowerCase();
    const blocks = doc.blocks.filter((block) => !query || block.text.toLowerCase().includes(query) || block.id.toLowerCase().includes(query));
    $("#source-blocks").innerHTML = `<div class="source-block-count">${blocks.length} / ${doc.blocks.length} paragraphs</div>` + blocks.map((block) =>
      `<article class="source-block ${block.id === sourceAnchor ? "selected" : ""}" id="source-${esc(block.id)}"><small>${esc(block.id)} · ${esc(block.location)}</small><p>${esc(block.text)}</p></article>`
    ).join("");
  }
  document.addEventListener("click", (event) => {
    const button = event.target.closest("button"); if (!button) return;
    if (button.dataset.view) showView(button.dataset.view);
    if (button.dataset.prompt) {
      if (button.classList.contains("starter")) {
        $("#question-mode").value = "auto";
        $("#question-document").value = "";
      }
      sendQuestion(button.dataset.prompt);
    }
    if (button.dataset.session) loadSession(button.dataset.session);
    if (button.dataset.source) openSource(button.dataset.source, button.dataset.anchor || "");
    if (button.dataset.showChange) {
      selectedCategory = "all"; showView("changes");
      const target = document.getElementById(`change-${button.dataset.showChange}`);
      target.open = true; target.scrollIntoView({block: "start", behavior: "smooth"});
    }
    if (button.dataset.reviewPair) {
      reviewPairId = button.dataset.reviewPair; renderReview();
      $("#review-detail").scrollIntoView({behavior: "smooth", block: "start"});
    }
    if (button.dataset.exportTurn) {
      const turn = active?.turns.find((entry) => entry.id === button.dataset.exportTurn);
      if (turn) exportFile({case_id: data.case_id, ...turn}, `impact-answer-${turn.id}.json`);
    }
  });
  $("#new-chat").addEventListener("click", newConversation);
  $("#menu-button").addEventListener("click", () => $("#sidebar").classList.toggle("mobile-open"));
  $("#close-source").addEventListener("click", () => $("#source-dialog").close());
  $("#source-dialog").addEventListener("click", (event) => {
    if (event.target === $("#source-dialog") && event.clientX < $("#source-dialog").getBoundingClientRect().left) $("#source-dialog").close();
  });
  $("#source-doc").addEventListener("change", (event) => { sourceId = event.target.value; sourceAnchor = ""; sourceQuery = ""; renderSource(); });
  $("#source-search").addEventListener("input", (event) => { sourceQuery = event.target.value; sourceAnchor = ""; renderSourceBlocks(); });
  $("#question").addEventListener("input", updateSend);
  $("#question").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault(); sendQuestion($("#question").value);
    }
  });
  $("#chat-form").addEventListener("submit", (event) => { event.preventDefault(); sendQuestion($("#question").value); });
  $("#export-chat").addEventListener("click", () => {
    if (active) exportFile(active, `impact-conversation-${active.id || "unsaved"}.json`);
  });
  async function initialize() {
    try {
      [status, data] = await Promise.all([api("/api/status"), api("/api/case")]);
      documents = [data.parents.old, data.parents.new, ...data.children];
      documentsById = new Map(documents.map((doc) => [doc.id, doc]));
      $("#question-document").innerHTML = '<option value="">All files (Q&amp;A) / all downstream (impact)</option>' +
        documents.map((doc) => `<option value="${esc(doc.id)}">${esc(doc.filename)}</option>`).join("");
      reviewStorageKey = `windchill-impact-${data.case_id}`;
      try {
        const saved = localStorage.getItem(reviewStorageKey);
        if (saved) reviews = validateReviews(JSON.parse(saved));
      } catch (error) { notice(`Could not read human review records: ${error.message}`, true); }
      const retrievalLabel = status.retrieval_mode === "hybrid" ? "hybrid retrieval" : "lexical retrieval";
      $("#model-name").textContent = status.ready ? `${status.model} · ${retrievalLabel}` : "Model not configured";
      $("#model-setup-note").hidden = status.ready;
      $("#model-dot").className = `status-dot ${status.ready ? "ready" : "error"}`;
      $("#source-count").textContent = documents.length;
      $("#change-count").textContent = data.changes.length;
      if (!status.ready) notice(status.error, true);
      else if (status.retrieval_error) notice(`Hybrid retrieval unavailable; using lexical-only retrieval. ${status.retrieval_error}`, true);
      await refreshSessions();
      let previousId;
      try { previousId = localStorage.getItem(activeKey); }
      catch { notice("Browser storage is unavailable. Use exported conversations for handover.", true); }
      if (previousId && sessions.some((session) => session.id === previousId)) await loadSession(previousId);
      renderChat();
    } catch (error) { notice(`Workspace could not load: ${error.message}`, true); }
    finally { updateSend(); }
  }
  initialize();
})();
