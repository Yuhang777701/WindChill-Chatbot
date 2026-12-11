"use strict";

(() => {
  const $ = (selector) => document.querySelector(selector);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
  const icon = (name, className = "") => `<svg class="${className}" aria-hidden="true"><use href="#i-${name}"/></svg>`;

  const categoryNames = {
    requirement: "Requirement",
    reference: "Reference",
    terminology: "Terminology",
    editorial: "Editorial",
    administrative: "Approvals / history",
    unclassified: "Manual classification",
    content: "Text update"
  };

  let data, status, documents = [], documentsById = new Map(), sessions = [];
  let active = null, busy = false, pending = null, view = "chat";
  let sourceId = "", sourceQuery = "";
  let libraryFiles = [], libraryPreview = null;
  let libraryDeleting = false;
  const librarySelection = new Set();
  const activeKeyPrefix = "windchill-impact-active-chat";
  let activeKey = activeKeyPrefix;
  let acquisitionPolling = false;
  const versionLabel = (doc) => doc?.provenance?.version || doc?.id?.split("_").at(-1) || "";

  function notice(message, error = false) {
    $("#notice").textContent = message;
    $("#notice").classList.toggle("error", error);
    $("#notice").hidden = false;
  }

  async function api(path, body, method = body === undefined ? "GET" : "POST") {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), path === "/api/chat" ? 290000 : 20000);
    try {
      const response = await fetch(path, {
        method,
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
      if (error.name === "AbortError") throw new Error("The request timed out. Reopen this conversation in a moment.");
      if (error instanceof TypeError) throw new Error("Cannot reach the local server. Start demo\\app.py and reload this page.");
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  function saveActiveId(id) {
    try {
      if (id) localStorage.setItem(activeKey, id);
      else localStorage.removeItem(activeKey);
    } catch {
      notice("Browser storage is unavailable; conversations are still saved on the local server.", true);
    }
  }

  function updateSend() {
    $("#send").disabled = busy || !data || !status?.ready || !$("#question").value.trim();
    $("#new-chat").disabled = busy || !data;
    $("#export-chat").disabled = !active?.turns?.length || busy;
    document.querySelectorAll(".starter,.follow-up,.recent-chat,.recent-chat-delete").forEach((button) => {
      button.disabled = busy || !data;
    });
    if ($("#library-compare")) $("#library-compare").disabled = librarySelection.size !== 2 || busy;
    document.querySelectorAll("[data-library-delete]").forEach((button) => {
      button.disabled = busy || libraryDeleting;
    });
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
    $("#view-name").textContent = {chat: "Chat", documents: "Document Library"}[name];
    $("#sidebar").classList.remove("mobile-open");
    if (!data) return;
    if (name === "documents") {
      if (status.chat_acquisition) {
        if (status.case_ready) refreshLibrary().catch((error) => notice(error.message, true));
      } else {
        renderDocuments();
      }
    }
  }

  function renderRecent() {
    $("#recent-chats").innerHTML = sessions.length
      ? sessions.map((session) =>
        `<div class="recent-chat-row"><button class="recent-chat ${active?.id === session.id ? "selected" : ""}" data-session="${esc(session.id)}" title="${esc(session.title)}">${esc(session.title)}</button><button class="recent-chat-delete" data-delete-session="${esc(session.id)}" title="Delete conversation" aria-label="Delete conversation: ${esc(session.title)}"><svg aria-hidden="true"><use href="#i-trash"/></svg></button></div>`
      ).join("")
      : '<p class="sidebar-empty">Your conversations will appear here.</p>';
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
      showView("chat");
      renderChat();
      renderRecent();
    } catch (error) {
      notice(error.message, true);
    }
  }

  async function deleteSession(id) {
    if (busy) return;
    const session = sessions.find((item) => item.id === id);
    if (!session || !window.confirm(`Permanently delete "${session.title}" and its chat history?`)) return;
    try {
      await api(`/api/sessions/${id}`, undefined, "DELETE");
      if (active?.id === id) newConversation();
      await refreshSessions();
      notice("Conversation deleted.");
    } catch (error) {
      notice(error.message, true);
    }
  }

  function newConversation() {
    if (busy || !data) return;
    active = null;
    pending = null;
    saveActiveId(null);
    if (status.chat_acquisition) setChatSources(null);
    $("#question").value = "";
    $("#notice").hidden = true;
    showView("chat");
    renderChat();
    renderRecent();
    $("#question").focus();
    window.scrollTo({top: 0, behavior: "smooth"});
  }

  // XSS-safe M365 Copilot Markdown renderer (headings, tables, lists, blockquotes, inline formatting)
  function formatInline(escaped) {
    return escaped
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
  }

  function formatTableCell(rawCell) {
    const trimmed = rawCell.trim().replace(/^\*\*|\*\*$/g, "").trim();
    const lower = trimmed.toLowerCase();
    if (/^(critical|high|\u9ad8|\u4e25\u91cd)$/.test(lower)) {
      return `<span class="copilot-badge high">${esc(trimmed)}</span>`;
    }
    if (/^(medium|moderate|conditional|\u4e2d|\u4e2d\u7b49|\u6709\u6761\u4ef6)$/.test(lower)) {
      return `<span class="copilot-badge medium">${esc(trimmed)}</span>`;
    }
    if (/^(low|minor|\u4f4e|\u8f7b\u5fae)$/.test(lower)) {
      return `<span class="copilot-badge low">${esc(trimmed)}</span>`;
    }
    if (/^(none|no direct impact|no impact|no conflict|\u65e0\u76f4\u63a5\u5f71\u54cd|\u65e0\u5f71\u54cd)$/.test(lower)) {
      return `<span class="copilot-badge none">${esc(trimmed)}</span>`;
    }
    if (/^(needs manual check|manual review|unavailable|\u5f85\u4eba\u5de5\u6838\u5bf9|\u9700\u4eba\u5de5\u786e\u8ba4)$/.test(lower)) {
      return `<span class="copilot-badge manual">${esc(trimmed)}</span>`;
    }
    return formatInline(esc(rawCell.trim()));
  }

  function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
    return trimmed.split("|");
  }

  function isTableSeparator(line) {
    const cells = splitTableRow(line);
    return cells.length >= 2 && cells.every((c) => /^\s*:?-{2,}:?\s*$/.test(c));
  }

  function renderMarkdown(sourceText) {
    const lines = String(sourceText || "").replace(/\r\n/g, "\n").split("\n");
    const html = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i += 1;
        continue;
      }

      if (trimmed.startsWith("```")) {
        const codeLines = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(esc(lines[i]));
          i += 1;
        }
        if (i < lines.length) i += 1;
        html.push(`<pre><code>${codeLines.join("\n")}</code></pre>`);
        continue;
      }

      if (/^---+$|^\*\*\*+$/.test(trimmed)) {
        html.push("<hr>");
        i += 1;
        continue;
      }

      const heading = /^(#{1,4})\s+(.+)$/.exec(trimmed);
      if (heading) {
        const level = Math.min(4, Math.max(2, heading[1].length + (heading[1].length === 1 ? 1 : 0)));
        html.push(`<h${level}>${formatInline(esc(heading[2]))}</h${level}>`);
        i += 1;
        continue;
      }

      if (trimmed.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
        const headers = splitTableRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim().includes("|") && !lines[i].trim().startsWith("#")) {
          const cells = splitTableRow(lines[i]);
          if (!cells.some((c) => c.trim())) break;
          bodyRows.push(cells);
          i += 1;
        }
        const ths = headers.map((h) => `<th>${formatInline(esc(h.trim()))}</th>`).join("");
        const trs = bodyRows.map((cells) =>
          `<tr>${headers.map((_, colIdx) => `<td>${formatTableCell(cells[colIdx] || "")}</td>`).join("")}</tr>`
        ).join("");
        html.push(`<div class="copilot-table-wrap"><table class="copilot-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table></div>`);
        continue;
      }

      if (trimmed.startsWith(">")) {
        const quoteLines = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          quoteLines.push(formatInline(esc(lines[i].trim().replace(/^>\s?/, ""))));
          i += 1;
        }
        html.push(`<blockquote>${quoteLines.join("<br>")}</blockquote>`);
        continue;
      }

      if (/^[-*+]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(`<li>${formatInline(esc(lines[i].replace(/^\s*[-*+]\s+/, "")))}</li>`);
          i += 1;
        }
        html.push(`<ul>${items.join("")}</ul>`);
        continue;
      }

      if (/^\d+\.\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          items.push(`<li>${formatInline(esc(lines[i].replace(/^\s*\d+\.\s+/, "")))}</li>`);
          i += 1;
        }
        html.push(`<ol>${items.join("")}</ol>`);
        continue;
      }

      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith("#") &&
        !lines[i].trim().startsWith("```") &&
        !lines[i].trim().startsWith(">") &&
        !/^\s*[-*+]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i]) &&
        !(lines[i].trim().includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1]))
      ) {
        para.push(formatInline(esc(lines[i].trim())));
        i += 1;
      }
      html.push(`<p>${para.join("<br>")}</p>`);
    }
    return `<div class="copilot-markdown">${html.join("")}</div>`;
  }

  function renderReadTask(turn) {
    const task = turn.task_evidence;
    if (!task) return "";
    const progress = task.progress;
    const labels = {complete: "Complete", partial: "Partial results", blocked: "Blocked", running: "In progress"};
    const steps = task.steps.map((step, index) => {
      const definition = step.definition;
      const title = definition.tool === "metadata" ? "Metadata" : `Direct ${definition.direction} ${definition.view}`;
      const rows = step.rows.map((row) => {
        const result = row.result;
        const target = result || row.target;
        let detail = row.status === "failed" ? esc(row.error) : "Not queried";
        if (row.status === "succeeded") {
          if (definition.tool === "metadata") {
            detail = `${esc(result.name)}<br><small>State: ${esc(result.state || "Not provided")}</small>`;
          } else {
            detail = `<strong>${result.direct_child_count}</strong> direct ${esc(result.direction)} files`;
            if (definition.view === "list") {
              detail += `<details class="task-children"><summary>Show ${result.children.length} related documents</summary><ul>${result.children.map((child) =>
                `<li><strong>${esc(child.number)} · ${esc(child.version)}</strong>${child.name ? ` — ${esc(child.name)}` : ""}${child.state?.Display ? ` <small>(${esc(child.state.Display)})</small>` : ""}</li>`
              ).join("")}</ul></details>`;
            }
          }
        }
        const rowStatus = {succeeded: "Succeeded", failed: "Failed", pending: "Pending"}[row.status] || row.status;
        return `<tr><td>${esc(target.number)}</td><td>${esc(target.version || "Latest")}</td><td>${esc(rowStatus)}</td><td>${detail}</td></tr>`;
      }).join("");
      const empty = step.pending_targets?.length
        ? `${step.pending_targets.length} target documents are pending.`
        : step.status === "complete" ? "No matching documents." : "Not executed.";
      return `<section class="task-step"><h4>Step ${index + 1} · ${esc(title)}</h4>${rows ? `<div class="task-table-scroll"><table class="task-results"><thead><tr><th>Document</th><th>Version</th><th>Status</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<p>${empty}</p>`}</section>`;
    }).join("");
    return `<section class="read-task-evidence"><h3>Windchill query details · ${esc(labels[task.status] || task.status)}</h3><p>${esc(task.goal)}</p><p class="task-progress">Completed ${progress.succeeded}/${progress.total} checks · Failed ${progress.failed} · Pending ${progress.pending}</p>${task.error ? `<p class="task-error">${esc(task.error)}</p>` : ""}${steps}</section>`;
  }

  function renderReferenceChips(turn) {
    const refs = turn.answer?.referenced_documents || [];
    const execFiles = turn.execution_evidence?.files || [];
    let items = refs;
    if (!items.length && execFiles.length) {
      const seen = new Set();
      items = execFiles.filter((f) => {
        const key = `${f.number}_${f.version}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      }).map((f) => ({
        id: `${f.number}_${f.version}`,
        label: `${f.number} ${f.version}`,
        filename: f.filename
      }));
    }
    if (!items.length) return "";
    const snapshotAttr = turn.snapshot_id ? ` data-snapshot="${esc(turn.snapshot_id)}"` : "";
    const chips = items.map((item) =>
      `<button type="button" class="reference-chip" data-source="${esc(item.id)}"${snapshotAttr} title="Open ${esc(item.filename || item.label)}">${icon("file")}<span>${esc(item.label)}</span></button>`
    ).join("");
    return `<div class="copilot-references"><span class="copilot-references-label">References:</span>${chips}</div>`;
  }

  function renderAnswer(turn) {
    const answer = turn.answer || {};
    const markdownText = answer.markdown || answer.summary || "";
    const modeLabel = {
      document_qa: "Document Q&A",
      document_summary: "Document summary",
      impact_analysis: "Impact analysis",
      change_summary: "Revision comparison",
      conversation: "Copilot",
      clarification: "Clarification",
      version_check: "Revision check",
      metadata: "Document metadata",
      tree_count: `Direct ${turn.tool_evidence?.direction || "downstream"} count`,
      tree_list: `Direct ${turn.tool_evidence?.direction || "downstream"} list`,
      tool_task: "Windchill batch query",
      follow_up: "Follow-up"
    }[turn.mode] || "Copilot";

    const notes = (answer.limitations || []).filter(Boolean);
    const notesHtml = notes.length
      ? `<aside class="limitations"><strong>Note</strong><ul>${notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></aside>`
      : "";
    const followUps = (answer.follow_up_questions || []).slice(0, 3).map((q) =>
      `<button class="follow-up" data-prompt="${esc(q)}">${esc(q)} ↗</button>`
    ).join("");

    const showTitle = answer.title && !markdownText.trimStart().startsWith("#");
    const headingHtml = showTitle ? `<h2>${esc(answer.title)}</h2>` : "";
    const body = `${headingHtml}${renderMarkdown(markdownText)}${renderReadTask(turn)}${notesHtml}${renderReferenceChips(turn)}<div class="answer-tools"><button class="text-button" data-copy-turn="${esc(turn.id)}">Copy response</button><button class="text-button" data-export-turn="${esc(turn.id)}">Export JSON</button></div>${followUps ? `<div class="follow-ups">${followUps}</div>` : ""}`;

    return `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Windchill Copilot<span class="model-tag">${esc(modeLabel)}</span></div><div class="answer-body">${body}</div></article>`;
  }

  function renderChat() {
    const turns = active?.turns || [];
    const hasMessages = turns.length > 0 || pending;
    $("#welcome").hidden = Boolean(hasMessages);
    $("#messages").hidden = !hasMessages;
    $("#chat-view").classList.toggle("in-conversation", Boolean(hasMessages));
    $("#messages").innerHTML = turns.map((turn) =>
      `<div class="user-message"><div class="user-bubble">${esc(turn.question)}</div></div>${turn.status === "complete"
        ? renderAnswer(turn)
        : `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Windchill Copilot</div><div class="turn-error"><p>${esc(turn.error)}</p>${renderReadTask(turn)}<button class="text-button" data-prompt="${esc(turn.question)}">Retry</button></div></article>`}`
    ).join("") + (pending
      ? `<div class="user-message"><div class="user-bubble">${esc(pending.question)}</div></div><div class="assistant-heading"><img src="favicon.svg" alt="">Windchill Copilot</div><div class="thinking" role="status"><span class="thinking-dots"><i></i><i></i><i></i></span><div>Working with ${esc(status.model)}<small id="thinking-time">Reading documents and drafting response…</small></div><div id="live-impact-progress" class="live-impact-progress"></div></div>`
      : "");
    updateSend();
  }

  function renderLiveImpactProgress(job) {
    const box = $("#live-impact-progress");
    if (!box) return;
    const progress = Array.isArray(job?.progress) ? job.progress : [];
    if (!progress.length) {
      box.innerHTML = "";
      return;
    }
    const total = job.batches_total || Math.max(...progress.map((p) => p.batches_total || p.batch || 0)) || progress.length;
    const done = progress.filter((p) => p.status === "completed" || p.status === "failed").length;
    const pct = total ? Math.max(10, Math.min(100, Math.round((done / total) * 100))) : 50;
    box.innerHTML = `<div class="live-impact-track"><div class="live-impact-fill" style="width:${pct}%"></div></div><div class="live-impact-header">Analyzing downstream documents (${done}/${total})…</div>`;
  }

  async function sendQuestion(question) {
    if (busy || !data) return;
    question = question.trim();
    if (!question || question.length > 6000) {
      notice("Enter a question between 1 and 6,000 characters.", true);
      return;
    }
    if (!status?.ready) {
      $("#question").value = question;
      notice(`Question drafted; nothing was sent. ${status?.error || "Model setup is pending."}`, true);
      updateSend();
      return;
    }
    busy = true;
    const submittedAt = Date.now();
    pending = {question};
    $("#question").value = "";
    $("#notice").hidden = true;
    showView("chat");
    renderChat();
    scrollConversation();

    const timer = setInterval(() => {
      if ($("#thinking-time")) {
        $("#thinking-time").textContent = `${Math.round((Date.now() - submittedAt) / 1000)}s · ${status.chat_acquisition ? status.acquisition?.message || "Reading Windchill documents…" : "Drafting Copilot response…"}`;
      }
    }, 1000);

    try {
      if (!active?.id) {
        active = await api("/api/sessions", {case_id: data.case_id});
        saveActiveId(active.id);
      }
      const submitted = await api("/api/chat", {
        case_id: data.case_id,
        session_id: active.id,
        question
      });
      if (status.chat_acquisition && submitted?.accepted) {
        const jobId = submitted.job_id;
        for (;;) {
          const job = await api(`/api/impact/jobs/${jobId}`);
          renderLiveImpactProgress(job);
          if ($("#thinking-time")) {
            $("#thinking-time").textContent = `${Math.round((Date.now() - submittedAt) / 1000)}s · ${job.message || "Drafting Copilot response…"}`;
          }
          if (job.status === "done") {
            active = job.session;
            break;
          }
          if (job.status === "error") throw new Error(job.error || "Background analysis failed.");
          await new Promise((resolve) => setTimeout(resolve, 1800));
        }
      } else {
        active = submitted;
      }
      if (status.chat_acquisition) await refreshChatSources();
      pending = null;
      await refreshSessions();
      $("#model-dot").className = "status-dot ready";
    } catch (error) {
      const failedId = active?.id;
      if (failedId) {
        try { active = await api(`/api/sessions/${failedId}`); }
        catch (loadError) { notice(`Could not reload conversation: ${loadError.message}`, true); }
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
      try { await refreshSessions(); } catch { /* ignore secondary list error */ }
    } finally {
      busy = false;
      clearInterval(timer);
      renderChat();
      renderRecent();
      scrollConversation();
    }
  }

  function exportFile(value, filename) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: "application/json;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function viewHeading(eyebrow, title, description) {
    return `<section class="view-heading"><span class="eyebrow">${esc(eyebrow)}</span><h1>${esc(title)}</h1><p>${esc(description)}</p></section>`;
  }

  function renderChanges(changes, parents = data.parents) {
    return changes.map((change) =>
      `<details class="change-card"><summary><span class="change-code">${esc(change.id)}</span><strong>${esc(change.title)}</strong><span class="category-tag">${esc(categoryNames[change.category] || change.category)}</span>${icon("chevron", "doc-chevron")}</summary><div class="diff-grid">${["old", "new"].map((side) =>
        `<section class="diff-side"><h3>${esc(versionLabel(parents[side]))} · ${side === "old" ? "before" : "after"}</h3><div class="diff-content">${change.diff[side].map((part) => `<span class="${part.kind}">${esc(part.text)}</span>`).join("") || "No corresponding text on this side."}</div></section>`
      ).join("")}</div></details>`
    ).join("");
  }

  function renderDocuments() {
    if (status.chat_acquisition) {
      renderLibrary();
      return;
    }
    const provenance = (doc) => doc.provenance
      ? `<p class="source-provenance">${esc(doc.provenance.version)} · ${esc(doc.provenance.state?.Display || "Local file")}</p>`
      : "";
    $("#documents-view").innerHTML =
      viewHeading("WORKSPACE DOCUMENTS", "Loaded Source Files", "Browse the parent revisions and downstream documents in this workspace.") +
      `<div class="file-grid">${documents.map((doc) =>
        `<article class="file-card"><div class="file-card-header"><span class="doc-symbol">${icon("file")}</span><div><h2>${esc(doc.filename)}</h2><small>${doc.role === "parent_old" ? "Parent · previous revision" : doc.role === "parent_new" ? "Parent · updated revision" : "Downstream document"}</small></div></div><div class="file-stats"><span>${doc.blocks.length} blocks</span><span>${(doc.text_length / 1000).toFixed(1)}k chars</span><span>${Math.round(doc.bytes / 1024)} KB</span></div>${provenance(doc)}<button class="text-button" data-source="${esc(doc.id)}">Open text viewer →</button></article>`
      ).join("")}</div>` +
      (data.changes?.length ? `<details class="info-panel"><summary>Inspect ${data.changes.length} raw text differences</summary>${renderChanges(data.changes)}</details>` : "");
  }

  async function refreshLibrary() {
    const result = await api("/api/library");
    libraryFiles = result.files;
    for (const id of librarySelection) {
      if (!libraryFiles.some((file) => file.id === id)) librarySelection.delete(id);
    }
    $("#source-count").textContent = libraryFiles.length;
    if (view === "documents") renderLibrary();
  }

  function renderLibrary() {
    const query = $("#library-search")?.value || "";
    $("#documents-view").innerHTML =
      viewHeading("YOUR WORKSPACE FILES", "Document Library", "Windchill files cached in your workspace for instant Q&A, summaries, comparisons, and impact checks.") +
      `<div class="library-toolbar"><input id="library-search" type="search" placeholder="Search document name, number or version" aria-label="Search library"><button id="library-compare" class="text-button">Compare two versions</button><button class="text-button" data-refresh-library="true">Refresh list</button></div><p class="library-help">Select two versions of the same document to compare them in chat, or click Ask to summarize any file.</p><div id="library-files"></div>`;
    $("#library-search").value = query;
    renderLibraryFiles();
  }

  function renderLibraryFiles() {
    const query = ($("#library-search")?.value || "").trim().toLowerCase();
    const rows = libraryFiles.filter((file) =>
      [file.filename, file.provenance.number, file.provenance.name, file.provenance.version].join(" ").toLowerCase().includes(query)
    );
    $("#library-files").innerHTML = rows.length
      ? `<div class="library-table"><div class="library-table-header"><span>Document</span><span>Version</span><span>Downloaded</span><span>Actions</span></div>${rows.map((file) => {
        const source = file.provenance;
        const date = new Date(source.fetched_at);
        const downloaded = Number.isNaN(date.getTime()) ? source.fetched_at : date.toLocaleString("en");
        const format = file.filename.split(".").pop().toUpperCase();
        return `<article class="library-row"><div class="library-document"><input type="checkbox" data-library-select="${esc(file.id)}" ${librarySelection.has(file.id) ? "checked" : ""} aria-label="Select ${esc(file.filename)}"><div><strong>${esc(source.number)}</strong><span>${esc(source.name || file.filename)}</span><small>${Math.round(source.bytes / 1024)} KB · ${esc(format)}</small></div></div><span class="library-version">${esc(source.version)}</span><span class="library-date">${esc(downloaded)}</span><div class="library-actions"><button class="text-button" data-library-preview="${esc(file.id)}">Preview</button><button class="text-button" data-library-download="${esc(file.id)}">Download</button><button class="text-button" data-library-ask="${esc(file.id)}">Ask</button><button class="text-button library-delete" data-library-delete="${esc(file.id)}" ${busy || libraryDeleting ? "disabled" : ""}>Delete</button></div></article>`;
      }).join("")}</div>`
      : `<p class="library-empty">${libraryFiles.length ? "No files match your search." : "No files saved yet. Ask Copilot about any Windchill document and retrieved files will appear here."}</p>`;
    if ($("#library-compare")) $("#library-compare").disabled = librarySelection.size !== 2 || busy;
  }

  async function previewLibraryFile(id) {
    try {
      libraryPreview = await api(`/api/library/${id}/preview`);
      sourceId = id;
      sourceQuery = "";
      renderSource();
      if (!$("#source-dialog").open) $("#source-dialog").showModal();
    } catch (error) {
      notice(error.message, true);
    }
  }

  async function deleteLibraryFile(id) {
    if (busy || libraryDeleting) return;
    const file = libraryFiles.find((item) => item.id === id);
    if (!confirm(`Remove ${file.provenance.number} ${file.provenance.version} from the local workspace library?`)) return;
    libraryDeleting = true;
    updateSend();
    try {
      await api(`/api/library/${id}`, undefined, "DELETE");
      if (libraryPreview?.id === id) {
        $("#source-dialog").close();
        libraryPreview = null;
      }
      await refreshLibrary();
      notice("Removed from local library.");
    } catch (error) {
      notice(error.message, true);
    } finally {
      libraryDeleting = false;
      updateSend();
    }
  }

  async function downloadLibraryFile(id) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const file = libraryFiles.find((item) => item.id === id);
      const response = await fetch(`/api/library/${id}/download`, {signal: controller.signal});
      if (!response.ok) {
        const result = await response.json();
        throw new Error(result.error || `Download failed (HTTP ${response.status}).`);
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = file.filename;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      notice(`Could not download file: ${error.message}`, true);
    } finally {
      clearTimeout(timer);
    }
  }

  function openSource(docId) {
    libraryPreview = null;
    sourceId = docId;
    sourceQuery = "";
    if (!documentsById.has(sourceId)) {
      const matchLib = libraryFiles.find((f) => `${f.provenance.number}_${f.provenance.version}` === docId);
      if (matchLib) {
        previewLibraryFile(matchLib.id);
        return;
      }
      notice("Document preview is not loaded in the current workspace view.", true);
      return;
    }
    renderSource();
    if (!$("#source-dialog").open) $("#source-dialog").showModal();
  }

  function renderSource() {
    const doc = libraryPreview || documentsById.get(sourceId);
    $(".source-dialog-header .eyebrow").textContent = "DOCUMENT VIEWER";
    $("#source-search").placeholder = "Search document text";
    $("#source-title").textContent = doc.filename;
    $("#source-doc").innerHTML = (libraryPreview ? [libraryPreview] : documents).map((item) =>
      `<option value="${esc(item.id)}" ${item.id === sourceId ? "selected" : ""}>${esc(item.filename)}</option>`
    ).join("");
    $("#source-search").value = sourceQuery;
    $("#source-metadata").innerHTML = doc.provenance
      ? `Version ${esc(doc.provenance.version)} · ${esc(doc.provenance.state?.Display || "Windchill document")}`
      : "Extracted document text";
    $("#source-warnings").innerHTML = (doc.warnings || []).map((w) => `<p>${esc(w)}</p>`).join("");
    renderSourceBlocks();
  }

  function renderSourceBlocks() {
    const doc = libraryPreview || documentsById.get(sourceId);
    const query = sourceQuery.trim().toLowerCase();
    $("#source-blocks").classList.add("reading-preview");
    $("#source-blocks").innerHTML = renderReadablePreview(doc.blocks || [], query);
  }

  function renderReadablePreview(blocks, query) {
    const matches = (block) => !query || block.text.toLowerCase().includes(query);
    const highlight = (value) => {
      if (!query) return esc(value);
      let output = "", offset = 0, index;
      while ((index = value.toLowerCase().indexOf(query, offset)) !== -1) {
        output += esc(value.slice(offset, index)) + `<mark>${esc(value.slice(index, index + query.length))}</mark>`;
        offset = index + query.length;
      }
      return output + esc(value.slice(offset));
    };
    const content = blocks.filter(matches).map((block) => {
      const heading = /^heading\s*([1-6])$/i.exec(block.style || "");
      const tag = heading ? `h${Math.min(Number(heading[1]) + 1, 6)}` : "p";
      const loc = block.location && block.location !== "Body" ? `<small>${esc(block.location)}</small>` : "";
      return `${loc}<${tag}>${highlight(block.text)}</${tag}>`;
    }).join("");
    return content || "<p>No matching text.</p>";
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.libraryPreview) previewLibraryFile(button.dataset.libraryPreview);
    if (button.dataset.libraryDownload) downloadLibraryFile(button.dataset.libraryDownload);
    if (button.dataset.libraryDelete) deleteLibraryFile(button.dataset.libraryDelete);
    if (button.dataset.refreshLibrary) refreshLibrary().catch((error) => notice(error.message, true));
    if (button.dataset.libraryAsk) {
      const file = libraryFiles.find((item) => item.id === button.dataset.libraryAsk);
      showView("chat");
      $("#question").value = `Summarize ${file.provenance.number} ${file.provenance.version}.`;
      $("#question").focus();
      updateSend();
    }
    if (button.id === "library-compare") {
      const files = libraryFiles.filter((file) => librarySelection.has(file.id));
      if (files.length !== 2 || files[0].provenance.number !== files[1].provenance.number) {
        notice("Select two different versions of the same document.", true);
        return;
      }
      files.sort((a, b) => {
        const [left, leftIt] = a.provenance.version.split(".");
        const [right, rightIt] = b.provenance.version.split(".");
        return left.length - right.length || left.localeCompare(right) || Number(leftIt) - Number(rightIt);
      });
      showView("chat");
      $("#question").value = `Compare ${files[0].provenance.number} ${files[0].provenance.version} and ${files[1].provenance.version}. What are the main changes?`;
      $("#question").focus();
      updateSend();
    }
    if (button.dataset.view) showView(button.dataset.view);
    if (button.dataset.prompt) sendQuestion(button.dataset.prompt);
    if (button.dataset.deleteSession) {
      event.stopPropagation();
      deleteSession(button.dataset.deleteSession);
      return;
    }
    if (button.dataset.session) loadSession(button.dataset.session);
    if (button.dataset.source) {
      if (status.chat_acquisition && button.dataset.snapshot) {
        refreshChatSources(button.dataset.snapshot)
          .then(() => openSource(button.dataset.source))
          .catch((error) => notice(error.message, true));
      } else {
        openSource(button.dataset.source);
      }
    }
    if (button.dataset.copyTurn) {
      const turn = active?.turns.find((entry) => entry.id === button.dataset.copyTurn);
      const md = turn?.answer?.markdown || turn?.answer?.summary || "";
      if (md && navigator.clipboard) {
        navigator.clipboard.writeText(md).then(() => {
          const prev = button.textContent;
          button.textContent = "Copied!";
          setTimeout(() => { button.textContent = prev; }, 1400);
        }).catch(() => notice("Could not copy to clipboard.", true));
      }
    }
    if (button.dataset.exportTurn) {
      const turn = active?.turns.find((entry) => entry.id === button.dataset.exportTurn);
      if (turn) exportFile({case_id: data.case_id, ...turn}, `copilot-answer-${turn.id}.json`);
    }
  });

  document.addEventListener("input", (event) => {
    if (event.target.id === "library-search") renderLibraryFiles();
  });
  document.addEventListener("change", (event) => {
    const id = event.target.dataset.librarySelect;
    if (!id) return;
    if (event.target.checked) librarySelection.add(id);
    else librarySelection.delete(id);
    if ($("#library-compare")) $("#library-compare").disabled = librarySelection.size !== 2 || busy;
  });

  $("#new-chat").addEventListener("click", newConversation);
  $("#menu-button").addEventListener("click", () => $("#sidebar").classList.toggle("mobile-open"));
  $("#close-source").addEventListener("click", () => $("#source-dialog").close());
  $("#source-dialog").addEventListener("click", (event) => {
    if (event.target === $("#source-dialog") && event.clientX < $("#source-dialog").getBoundingClientRect().left) {
      $("#source-dialog").close();
    }
  });
  $("#source-doc").addEventListener("change", (event) => { sourceId = event.target.value; sourceQuery = ""; renderSource(); });
  $("#source-search").addEventListener("input", (event) => { sourceQuery = event.target.value; renderSourceBlocks(); });
  $("#question").addEventListener("input", updateSend);
  $("#question").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendQuestion($("#question").value);
    }
  });
  $("#chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    sendQuestion($("#question").value);
  });
  $("#export-chat").addEventListener("click", () => {
    if (active) exportFile(active, `copilot-conversation-${active.id || "unsaved"}.json`);
  });

  function renderWindchillStatus() {
    const indicator = $("#windchill-status"), label = $("#windchill-status-text");
    indicator.hidden = !status?.chat_acquisition;
    if (indicator.hidden) return;
    const acquisition = status.acquisition || {};
    const verified = acquisition.connected && acquisition.authenticated;
    const connected = acquisition.connected;
    const oauth = acquisition.connection_mode === "oauth";
    $("#oauth-controls").hidden = !oauth;
    if (oauth) {
      $("#oauth-login").textContent = acquisition.token_acquired ? "Sign in again" : "Sign in with company account";
      $("#oauth-login").hidden = Boolean(verified);
      $("#oauth-logout").hidden = !acquisition.token_acquired;
      $("#oauth-logout").disabled = Boolean(acquisition.busy);
      $("#oauth-message").textContent = acquisition.connection_error || (
        verified ? "Connected to Windchill via company account."
          : connected ? "Signed in. Verifying Windchill API access…"
            : "Sign in to query Windchill documents, revisions, and downstream impact."
      );
      $("#oauth-message").classList.toggle("oauth-error", Boolean(acquisition.connection_error));
      label.textContent = verified ? "Windchill OAuth connected" : connected ? "OAuth signed in · API not verified" : "Windchill sign-in required";
    } else {
      label.textContent = verified ? "Windchill connected" : "Windchill not connected";
    }
    indicator.classList.toggle("connected", Boolean(verified));
    indicator.classList.toggle("pending", Boolean(connected && !verified));
  }

  $("#oauth-logout").addEventListener("click", async () => {
    try {
      await api("/api/oauth/logout", {});
      window.location.reload();
    } catch (error) {
      notice(error.message, true);
    }
  });

  async function pollAcquisitionStatus() {
    if (!status?.chat_acquisition || acquisitionPolling) return;
    acquisitionPolling = true;
    try {
      const current = await api("/api/status");
      status.acquisition = current.acquisition;
      renderWindchillStatus();
    } catch { /* silent background poll */ }
    finally { acquisitionPolling = false; }
  }

  function setChatSources(snapshot) {
    data = snapshot ? {...snapshot, case_id: status.case_id} : {
      case_id: status.case_id,
      parents: {},
      children: [],
      changes: [],
      missing_references: [],
      scenario: {
        version_source: "Windchill live revisions & workspace library",
        relationship_source: "Windchill Structure API"
      }
    };
    documents = [...Object.values(data.parents), ...data.children];
    documentsById = new Map(documents.map((doc) => [doc.id, doc]));
    const pair = data.parents.old && data.parents.new
      ? `${versionLabel(data.parents.old)} → ${versionLabel(data.parents.new)}`
      : snapshot ? `${documents.length} documents` : "Ready";
    const root = data.parents.new?.provenance?.number ||
      (documents.length === 1 ? documents[0].provenance?.number : "") || "Windchill Copilot";
    $("#case-number").textContent = root;
    $("#case-versions").textContent = pair;
    $("#source-context-title").textContent = `${root} · ${pair}`;
    $("#source-context-count").textContent = "Ask naturally about any Windchill document, revision changes, or downstream impact.";
    $("#scope-count").textContent = documents.length ? `${documents.length} workspace files` : "Windchill live";
    $("#source-count").textContent = status.chat_acquisition ? libraryFiles.length : documents.length;
    $("#sources-ready").textContent = "Copilot ready";
    if (view === "documents") renderDocuments();
  }

  async function refreshChatSources(snapshotId = "") {
    const result = await api(`/api/case?session_id=${active.id}&snapshot_id=${encodeURIComponent(snapshotId)}`);
    setChatSources(result.snapshot);
    await refreshLibrary();
  }

  async function initialize() {
    try {
      status = await api("/api/status");
      activeKey = `${activeKeyPrefix}:${status.case_id || "signed-out"}`;
      renderWindchillStatus();
      if (status.chat_acquisition) {
        $(".workspace-info small").textContent = status.case_ready ? "Private account workspace" : "Sign in to open your workspace";
        setChatSources(null);
        $("#model-name").textContent = `${status.model} · Copilot ready`;
        $("#model-dot").className = "status-dot ready";
        $("#model-setup-note").hidden = true;
        if (status.error || status.retrieval_error) notice(status.error || status.retrieval_error, true);
        $("#question").placeholder = "Ask Copilot about any Windchill document, revision differences, or downstream impact…";
        const starters = document.querySelectorAll(".starter");
        const starterConfigs = [
          {
            prompt: "What is the impact of ST1126-2's latest revision changes on its downstream documents?",
            title: "Assess downstream impact for ST1126-2",
            desc: "Compare the latest two revisions and summarize impacts across downstream files."
          },
          {
            prompt: "How many direct downstream documents does ST1126-2 have, and what are their versions?",
            title: "Explore ST1126-2 downstream structure",
            desc: "Query Windchill Structure API for direct related documents and versions."
          }
        ];
        starterConfigs.forEach((cfg, index) => {
          if (!starters[index]) return;
          starters[index].dataset.prompt = cfg.prompt;
          starters[index].querySelector("strong").textContent = cfg.title;
          starters[index].querySelector("span:not(.starter-icon):not(.starter-arrow)").textContent = cfg.desc;
        });
        active = null;
        sessions = [];
        libraryFiles = [];
        if (!status.case_ready) {
          renderRecent();
          renderChat();
          updateSend();
          return;
        }
        await refreshLibrary();
        await refreshSessions();
        let previousId;
        try { previousId = localStorage.getItem(activeKey); } catch { /* ignore */ }
        if (previousId && sessions.some((session) => session.id === previousId)) await loadSession(previousId);
        renderChat();
        return;
      }

      if (!(status.case_ready ?? Boolean(status.case_id))) {
        $("#case-number").textContent = "No snapshot";
        $("#case-versions").textContent = "No sources";
        $("#source-count").textContent = "0";
        $("#scope-count").textContent = "No source files";
        $("#model-name").textContent = "Waiting for source files";
        showView("chat");
        return;
      }

      data = await api("/api/case");
      const historicalFixtures = data.source_mode === "historical_test_fixtures";
      $("#sources-ready").textContent = historicalFixtures ? "Historical fixtures" : "Documents ready";
      documents = [data.parents.old, data.parents.new, ...data.children];
      documentsById = new Map(documents.map((doc) => [doc.id, doc]));
      const number = data.parents.old.provenance?.number || data.parents.old.id.split("_")[0];
      const pair = `${versionLabel(data.parents.old)} → ${versionLabel(data.parents.new)}`;
      $("#case-number").textContent = number;
      $("#case-versions").textContent = pair;
      $("#source-context-title").textContent = `${number} · ${pair}`;
      $("#source-context-count").textContent = `2 parent revisions · ${data.children.length} downstream documents`;
      $("#scope-count").textContent = `${documents.length} workspace files`;
      const starters = document.querySelectorAll(".starter");
      starters[0].hidden = !data.children.length;
      starters[0].dataset.prompt = `What is the impact of ${number} (${pair}) on the ${data.children.length} downstream documents? Summarize affected documents and recommended actions.`;
      starters[0].querySelector("span:not(.starter-icon):not(.starter-arrow)").textContent = `Assess impact across ${data.children.length} downstream documents.`;
      starters[1].dataset.prompt = `What changed between ${number} ${pair}? Summarize the key substantive changes in plain language.`;
      $("#model-name").textContent = status.ready ? `${status.model} · Copilot ready` : "Model not configured";
      $("#model-setup-note").hidden = status.ready;
      $("#model-dot").className = `status-dot ${status.ready ? "ready" : "error"}`;
      $("#source-count").textContent = documents.length;
      if (!status.ready) notice(status.error, true);
      await refreshSessions();
      let previousId;
      try { previousId = localStorage.getItem(activeKey); } catch { /* ignore */ }
      if (previousId && sessions.some((session) => session.id === previousId)) await loadSession(previousId);
      renderChat();
    } catch (error) {
      notice(`Workspace could not load: ${error.message}`, true);
    } finally {
      updateSend();
    }
  }

  initialize();
  setInterval(pollAcquisitionStatus, 2000);
})();
