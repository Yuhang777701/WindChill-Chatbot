"use strict";

(() => {
  const $ = (selector) => document.querySelector(selector);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
  const icon = (name, className = "") => `<svg class="${className}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const categoryNames = {
    requirement: "Requirement", reference: "Reference", terminology: "Terminology",
    editorial: "Editorial", administrative: "Approvals / history", unclassified: "Manual classification",
    content: "Text change · significance unconfirmed"
  };
  const assessments = {
    review_required: "Review required",
    no_direct_conflict_found: "No direct conflict in excerpts",
    insufficient_evidence: "Insufficient evidence"
  };
  let data, status, documents = [], documentsById = new Map(), sessions = [];
  let active = null, busy = false, pending = null, view = "chat";
  let sourceId = "", sourceAnchor = "", sourceQuery = "";
  const activeKey = "windchill-impact-active-chat";
  let acquisitionPolling = false;
  const versionLabel = (doc) => doc?.provenance?.version || doc?.id.split("_").at(-1) || "";

  function notice(message, error = false) {
    $("#notice").textContent = message;
    $("#notice").classList.toggle("error", error);
    $("#notice").hidden = false;
  }
  async function api(path, body) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), path === "/api/chat" || path === "/api/wrs/import" ? 290000 : 15000);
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
    $("#new-chat").disabled = busy || !data;
    $("#export-chat").disabled = !active?.turns?.length || busy;
    document.querySelectorAll(".starter,.follow-up,.recent-chat").forEach((button) => { button.disabled = busy || !data; });
  }
  function scrollConversation() {
    if (view === "chat") requestAnimationFrame(() => $("#chat-form").scrollIntoView({block: "end", behavior: "smooth"}));
  }
  function showView(name) {
    view = name;
    for (const candidate of ["chat", "documents"]) {
      $(`#${candidate}-view`).hidden = candidate !== name;
    }
    document.querySelectorAll(".nav").forEach((button) => button.classList.toggle("active", button.dataset.view === name));
    $("#view-name").textContent = {chat: "Chat", documents: "Sources"}[name];
    $("#sidebar").classList.remove("mobile-open");
    if (!data) return;
    if (name === "documents") renderDocuments();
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
      if (status.chat_acquisition) await refreshChatSources();
      saveActiveId(id);
      pending = null;
      showView("chat"); renderChat(); renderRecent();
    } catch (error) { notice(error.message, true); }
  }
  function newConversation() {
    if (busy || !data) return;
    active = null; pending = null; saveActiveId(null);
    if (status.chat_acquisition) setChatSources(null);
    $("#question").value = "";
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
        return `<button class="citation" data-source="${esc(source.document_id)}" data-snapshot="${esc(turn.snapshot_id || "")}" data-anchor="${esc(source.anchor)}" title="${esc(source.filename)} · ${esc(source.anchor)}" aria-label="Source ${numbers.get(id)}: ${esc(source.filename)}, paragraph ${esc(source.anchor)}">${numbers.get(id)}</button>`;
      }).join("")}</span>`;
    }
    function sourceList() {
      if (!numbers.size) return "";
      return `<details class="sources-list"><summary>${numbers.size} cited paragraphs · inspect source evidence</summary><div class="source-list-items">${[...numbers].map(([id, number]) => {
        const source = sourceById.get(id);
        return `<button class="source-list-item" data-source="${esc(source.document_id)}" data-snapshot="${esc(turn.snapshot_id || "")}" data-anchor="${esc(source.anchor)}"><b class="citation">${number}</b><span>${esc(source.filename)}<small>${esc(source.anchor)} · extracted paragraph, not a page number</small></span></button>`;
      }).join("")}</div></details>`;
    }
    return {citations, sourceList};
  }
  function renderComparison(turn) {
    const answer = turn.answer;
    const {citations, sourceList} = citationRenderer(turn);
    const sourceById = new Map(turn.sources.map((source) => [source.id, source]));
    const labels = {
      old: turn.comparison?.old.id || "AC",
      new: turn.comparison?.new.id || "AD",
    };
    function groupCard(group, index) {
      const side = (name, role, text) => {
        const ids = group.citations.filter((id) => sourceById.get(id)?.role === role);
        return `<section><h4>${esc(labels[name])} · ${name === "old" ? "Before" : "After"}</h4><p>${esc(text)}${citations(ids)}</p></section>`;
      };
      return `<section class="comparison-group"><h3>${index ? `${index}. ` : ""}${esc(group.title)}</h3><div class="comparison-grid">${side("old", "parent_old", group.before)}${side("new", "parent_new", group.after)}</div><p class="comparison-anchors">Text changes: ${group.change_ids.map(esc).join(", ")}</p></section>`;
    }
    function secondaryCard(group) {
      const ids = new Set(group.change_ids);
      return `<section class="comparison-group"><h3>${esc(group.title)}</h3>${renderChanges((turn.revision_changes || []).filter((change) => ids.has(change.id)), turn.comparison, turn.snapshot_id)}</section>`;
    }
    const primary = answer.change_groups.filter((group) => group.kind === "substantive");
    const secondary = answer.change_groups.filter((group) => ["administrative", "editorial"].includes(group.kind));
    const uncertain = answer.change_groups.filter((group) => group.kind === "uncertain");
    const secondaryCount = secondary.reduce((count, group) => count + group.change_ids.length, 0);
    const secondaryHtml = secondary.length ? `<details class="comparison-secondary"><summary>Other changes · ${secondaryCount} administrative / editorial text differences</summary>${secondary.map(secondaryCard).join("")}</details>` : "";
    const uncertainHtml = uncertain.length ? `<aside class="comparison-verification"><strong>Original-document verification needed</strong><p>Unclassified text differences are retained below. No business meaning or lack of impact is assumed.</p><details><summary>Inspect uncertain text changes</summary>${uncertain.map(secondaryCard).join("")}</details></aside>` : "";
    const rawCount = turn.revision_changes?.length || 0;
    const raw = rawCount ? `<details class="chat-diff"><summary>Inspect all ${rawCount} text differences · ${esc(labels.old)} → ${esc(labels.new)}</summary>${renderChanges(turn.revision_changes, turn.comparison, turn.snapshot_id)}</details>` : "";
    const notes = [...(turn.comparison_notes || []), ...answer.limitations];
    const limitations = notes.length ? `<aside class="limitations"><strong>Comparison boundaries</strong><ul>${notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul></aside>` : "";
    const followUps = answer.follow_up_questions.slice(0, 3).map((question) => `<button class="follow-up" data-prompt="${esc(question)}">${esc(question)} ↗</button>`).join("");
    const corrected = turn.validation_errors?.length ? "<span>Evidence check corrected on retry</span>" : "";
    return `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot<span class="model-tag">Revision comparison</span></div><div class="answer-body"><h2>${esc(answer.title)}</h2><p class="answer-summary">${esc(answer.summary)}</p><p class="comparison-anchors">${rawCount} text differences accounted for · ${primary.length} main themes. Presentation groups are not impact ratings.</p>${primary.map((group, index) => groupCard(group, index + 1)).join("")}${secondaryHtml}${uncertainHtml}${raw}${limitations}${sourceList()}<div class="answer-tools"><span>Generated with ${esc(turn.model)} · ${(turn.duration_ms / 1000).toFixed(1)}s</span>${corrected}<span>Saved locally</span><button class="text-button" data-export-turn="${esc(turn.id)}">Export answer</button></div><div class="follow-ups">${followUps}</div></div></article>`;
  }
  function renderAnswer(turn) {
    const answer = turn.answer;
    if (Array.isArray(answer.change_groups)) return renderComparison(turn);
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
    const toolEvidence = turn.tool_evidence ? (() => {
      const evidence = turn.tool_evidence;
      const label = {
        metadata: "WRS metadata",
        tree_count: "Windchill Document Tree / Latest · direct children",
        tree_list: "Windchill Document Tree / Latest · direct children",
        version_check: "WRS major-revision metadata"
      }[turn.mode] || "Verified read-only result";
      const observed = evidence.fetched_at || evidence.queried_at || "";
      return `<p class="retrieval-details">${esc(label)}${observed ? ` · ${esc(observed)}` : ""}</p>`;
    })() : "";
    const followUps = answer.follow_up_questions.slice(0, 3).map((question) => `<button class="follow-up" data-prompt="${esc(question)}">${esc(question)} ↗</button>`).join("");
    const sourceSummary = sourceList();
    const correctionNote = turn.validation_errors?.length ? "<span>Evidence check corrected on retry</span>" : "";
    const body = `<h2>${esc(answer.title)}</h2><p class="answer-summary">${esc(answer.summary)}${summaryCitations}</p>${toolEvidence}${changes}${docs}${actions}${limitations}${sourceSummary}<div class="answer-tools"><span>Generated with ${esc(turn.model)} · ${(turn.duration_ms / 1000).toFixed(1)}s</span>${correctionNote}<span>Saved locally</span><button class="text-button" data-export-turn="${esc(turn.id)}">Export answer</button></div><div class="follow-ups">${followUps}</div>`;
    const modeLabel = {
      document_qa: "Document Q&A",
      impact_analysis: "Impact analysis",
      change_summary: "Revision summary",
      conversation: "Conversation",
      clarification: "Clarification",
      version_check: "Major revision check",
      metadata: "Document metadata",
      tree_count: "Direct downstream count",
      tree_list: "Direct downstream list",
      follow_up: "Follow-up"
    }[turn.mode] || "Document answer";
    const scope = turn.retrieved_documents?.length
      ? `<p class="retrieval-details">Based on selected excerpts from ${turn.retrieved_documents.map((doc) => esc(doc.filename)).join(", ")}.</p>` : "";
    const diff = turn.revision_changes?.length
      ? `<details class="chat-diff"><summary>Inspect ${turn.revision_changes.length} actual text changes · ${esc(versionLabel(data.parents.old))} → ${esc(versionLabel(data.parents.new))}</summary>${renderChanges(turn.revision_changes)}</details>` : "";
    return `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot<span class="model-tag">${esc(modeLabel)}</span></div><div class="answer-body">${body}${scope}${diff}</div></article>`;
  }
  function renderChat() {
    const turns = active?.turns || [];
    const hasMessages = turns.length > 0 || pending;
    $("#welcome").hidden = Boolean(hasMessages);
    $("#messages").hidden = !hasMessages;
    $("#chat-view").classList.toggle("in-conversation", Boolean(hasMessages));
    $("#messages").innerHTML = turns.map((turn) =>
      `<div class="user-message"><div class="user-bubble">${esc(turn.question)}</div></div>${turn.status === "complete" ? renderAnswer(turn) :
        `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot</div><div class="turn-error"><p>${esc(turn.error)}</p><p>No unsupported answer was substituted.</p><button class="text-button" data-prompt="${esc(turn.question)}">Retry this question</button></div></article>`}`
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
      if ($("#thinking-time")) $("#thinking-time").textContent = `${Math.round((Date.now() - submittedAt) / 1000)}s · ${status.chat_acquisition ? status.acquisition?.message || "正在获取来源…" : "The model is still processing."}`;
    }, 1000);
    try {
      if (!active?.id) {
        active = await api("/api/sessions", {case_id: data.case_id});
        saveActiveId(active.id);
      }
      active = await api("/api/chat", {
        case_id: data.case_id, session_id: active.id, question
      });
      if (status.chat_acquisition) await refreshChatSources();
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
    const provenance = (doc) => doc.provenance ? `<p class="source-provenance">WRS v7 · ${esc(doc.provenance.version)} · ${esc(doc.provenance.state?.Display || "State unavailable")}<br>Object: ${esc(doc.provenance.object_id)}<br>Fetched: ${esc(doc.provenance.fetched_at)}</p>` : "";
    $("#documents-view").innerHTML = viewHeading("YOUR EVIDENCE SET", "A small workspace. A traceable answer.", `${data.scenario.version_source} ${data.scenario.relationship_source}`) +
      `<div class="file-grid">${documents.map((doc) => `<article class="file-card"><div class="file-card-header"><span class="doc-symbol">${icon("file")}</span><div><h2>${esc(doc.filename)}</h2><small>${doc.role === "parent_old" ? "Parent · before" : doc.role === "parent_new" ? "Parent · after" : data.scenario.document_tree ? "Document Tree · direct downstream" : "User-declared downstream document"}</small></div></div><div class="file-stats"><span>${doc.blocks.length} paragraphs</span><span>${(doc.text_length / 1000).toFixed(1)}k characters</span><span>${Math.round(doc.bytes / 1024)} KB</span></div>${provenance(doc)}<p>${esc(doc.warnings[0])}</p><button class="text-button" data-source="${esc(doc.id)}">Explore extracted text →</button></article>`).join("")}</div>` +
      (data.missing_references.length ? `<aside class="info-panel"><strong>Referenced instructions are missing</strong><br>${esc(data.missing_references.join(", "))} were not supplied. Their requirements cannot be inferred.</aside>` : "") +
      `<details class="info-panel"><summary>Inspect all ${data.changes.length} deterministic text changes (no model required)</summary>${renderChanges(data.changes)}</details><aside class="info-panel"><strong>Snapshot boundaries</strong><br>Images, diagrams, automatic numbering and some auxiliary content are not covered. An empty downstream scope cannot establish absence of impact. Files and evidence are local snapshots, not a live permission mirror. Sending a question transmits selected excerpts and conversation context to the configured model endpoint.</aside>`;
  }
  function renderChanges(changes, parents = data.parents, snapshotId = "") {
    return changes.map((change) => `<details class="change-card"><summary><span class="change-code">${esc(change.id)}</span><strong>${esc(change.title)}</strong><span class="category-tag">${esc(categoryNames[change.category])}</span>${icon("chevron", "doc-chevron")}</summary><div class="diff-grid">${["old", "new"].map((side) =>
        `<section class="diff-side"><h3>${esc(versionLabel(parents[side]))} · ${side === "old" ? "before" : "after"}</h3><div class="diff-content">${change.diff[side].map((part) => `<span class="${part.kind}">${esc(part.text)}</span>`).join("") || "No corresponding text on this side."}</div></section>`
      ).join("")}</div><div class="diff-footer"><span>${esc(change.action)}</span>${change.old_blocks.map((block) => `<button class="text-button" data-source="${esc(parents.old.id)}" data-snapshot="${esc(snapshotId || "")}" data-anchor="${esc(block.id)}">${esc(versionLabel(parents.old))} ${esc(block.id)}</button>`).join("")}${change.new_blocks.map((block) => `<button class="text-button" data-source="${esc(parents.new.id)}" data-snapshot="${esc(snapshotId || "")}" data-anchor="${esc(block.id)}">${esc(versionLabel(parents.new))} ${esc(block.id)}</button>`).join("")}</div></details>`).join("");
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
    $("#source-metadata").innerHTML = `${doc.blocks.length} extracted paragraphs · ${doc.text_length.toLocaleString("en")} characters<br>SHA-256: ${esc(doc.sha256)}<br>` +
      (doc.provenance ? `WRS object: ${esc(doc.provenance.object_id)} · Version: ${esc(doc.provenance.version)} · ${esc(doc.provenance.state?.Display || "State unavailable")}<br>` : "") +
      "Anchors are paragraph identifiers, not page numbers.";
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
    if (button.dataset.prompt) sendQuestion(button.dataset.prompt);
    if (button.dataset.session) loadSession(button.dataset.session);
    if (button.dataset.source) {
      if (status.chat_acquisition && button.dataset.snapshot) {
        refreshChatSources(button.dataset.snapshot)
          .then(() => openSource(button.dataset.source, button.dataset.anchor || ""))
          .catch(error => notice(error.message, true));
      } else openSource(button.dataset.source, button.dataset.anchor || "");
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
  function renderWindchillStatus() {
    const indicator = $("#windchill-status"), label = $("#windchill-status-text");
    indicator.hidden = !status?.chat_acquisition;
    if (indicator.hidden) return;
    const acquisition = status.acquisition || {};
    const verified = acquisition.connected && acquisition.authenticated;
    const connected = acquisition.connected;
    label.textContent = verified ? "Windchill 已连接" : connected ? "Windchill 页面在线 · 待验证" : "Windchill 未连接";
    indicator.classList.toggle("connected", Boolean(verified));
    indicator.classList.toggle("pending", Boolean(connected && !verified));
    indicator.title = acquisition.verified_at
      ? `最近一次 WRS 只读验证成功：${acquisition.verified_at}`
      : connected ? "页面桥接在线；尚未完成 WRS 认证验证。提出需要 Windchill 数据的问题后会验证。" : "尚未连接已登录的 Windchill 页面。";
  }
  async function pollAcquisitionStatus() {
    if (!status?.chat_acquisition || acquisitionPolling) return;
    acquisitionPolling = true;
    try {
      const current = await api("/api/status");
      status.acquisition = current.acquisition;
      renderWindchillStatus();
    } catch (error) { notice(error.message, true); }
    finally { acquisitionPolling = false; }
  }
  function setChatSources(snapshot) {
    data = snapshot ? {...snapshot, case_id: status.case_id} : {
      case_id: status.case_id, parents: {}, children: [], changes: [], missing_references: [],
      scenario: {
        version_source: "只比较最新两个字母大版本；正文按需获取。",
        relationship_source: "下游以 Document Tree / Latest 的直接子节点为准。"
      }
    };
    documents = [...Object.values(data.parents), ...data.children];
    documentsById = new Map(documents.map(doc => [doc.id, doc]));
    const pair = data.parents.old && data.parents.new
      ? `${versionLabel(data.parents.old)} → ${versionLabel(data.parents.new)}`
      : snapshot ? `${documents.length} 份已获取的来源` : "自然提问 · 按需获取来源";
    $("#case-number").textContent = "ST1126-2";
    $("#case-versions").textContent = pair;
    $("#source-context-title").textContent = `ST1126-2 · ${pair}`;
    $("#source-context-count").textContent = "直接提问；程序按需获取文件，不需要手动导入。";
    $("#scope-count").textContent = documents.length ? `${documents.length} source files` : "按需获取来源";
    $("#source-count").textContent = documents.length;
    $("#sources-ready").textContent = documents.length ? "Sources ready" : "WRS chat";
    if (view === "documents") renderDocuments();
  }
  async function refreshChatSources(snapshotId = "") {
    const result = await api(`/api/case?session_id=${active.id}&snapshot_id=${encodeURIComponent(snapshotId)}`);
    setChatSources(result.snapshot);
  }
  async function initialize() {
    try {
      status = await api("/api/status");
      renderWindchillStatus();
      if (status.chat_acquisition) {
        setChatSources(null);
        $("#model-name").textContent = status.model;
        $("#model-dot").className = "status-dot ready";
        $("#model-setup-note").hidden = true;
        $("#question").placeholder = "问文档、查下游，或继续追问…";
        const starters = document.querySelectorAll(".starter");
        for (const [index, prompt] of ["ST1126-2 下游有几个文件？", "ST1126-2 最近有没有更新？"].entries()) {
          starters[index].dataset.prompt = prompt;
          starters[index].querySelector("strong").textContent = prompt;
          starters[index].querySelector("span:not(.starter-icon):not(.starter-arrow)").textContent = index ? "查询大版本，再按需要比较正文。" : "先查数量，再追问列表或某份文件的内容。";
        }
        await refreshSessions();
        let previousId;
        try { previousId = localStorage.getItem(activeKey); }
        catch { notice("Browser storage is unavailable; use the conversation list.", true); }
        if (previousId && sessions.some(session => session.id === previousId)) await loadSession(previousId);
        renderChat();
        return;
      }
      if (!(status.case_ready ?? Boolean(status.case_id))) {
        $("#case-number").textContent = "No snapshot";
        $("#case-versions").textContent = "No sources";
        $("#source-count").textContent = "0";
        $("#scope-count").textContent = "No source files";
        $("#model-name").textContent = "Waiting for source files";
        $("#source-context-title").textContent = "Your existing chat workspace";
        $("#source-context-count").textContent = "No source snapshot is available.";
        $("#sources-ready").textContent = "No sources yet";
        showView("chat");
        return;
      }
      data = await api("/api/case");
      $("#sources-ready").textContent = "Sources ready";
      documents = [data.parents.old, data.parents.new, ...data.children];
      documentsById = new Map(documents.map((doc) => [doc.id, doc]));
      const number = data.parents.old.provenance?.number || data.parents.old.id.split("_")[0];
      const pair = `${versionLabel(data.parents.old)} → ${versionLabel(data.parents.new)}`;
      $("#case-number").textContent = number;
      $("#case-versions").textContent = pair;
      $("#source-context-title").textContent = `${number} · ${pair}`;
      $("#source-context-count").textContent = `2 parent versions · ${data.children.length} downstream documents`;
      $("#scope-count").textContent = `${documents.length} source files`;
      const starters = document.querySelectorAll(".starter");
      starters[0].hidden = !data.children.length;
      starters[0].dataset.prompt = `Analyze the potential impact of ${number} ${pair} on all ${data.children.length} supplied downstream documents. Cite parent changes and child evidence; the downstream scope is user-declared.`;
      starters[0].querySelector("span:not(.starter-icon):not(.starter-arrow)").textContent = `Review ${data.children.length} supplied downstream documents.`;
      starters[1].dataset.prompt = `Compare ${number} ${pair}. Explain the actual old and new wording and cite both versions.`;
      const retrievalLabel = status.retrieval_mode === "hybrid" ? "hybrid retrieval" : "lexical retrieval";
      $("#model-name").textContent = status.ready ? `${status.model} · ${retrievalLabel}` : "Model not configured";
      $("#model-setup-note").hidden = status.ready;
      $("#model-dot").className = `status-dot ${status.ready ? "ready" : "error"}`;
      $("#source-count").textContent = documents.length;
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
  setInterval(pollAcquisitionStatus, 1500);
})();
