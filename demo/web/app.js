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
    const impactLevelMeta = {
      critical:    { label: "Critical",    rank: 5, cls: "imp-critical" },
      high:        { label: "High",        rank: 4, cls: "imp-high" },
      medium:      { label: "Medium",      rank: 3, cls: "imp-medium" },
      conditional: { label: "Conditional", rank: 2, cls: "imp-conditional" },
      low:         { label: "Low",         rank: 1, cls: "imp-low" },
      none:        { label: "None",        rank: 0, cls: "imp-none" }
    };
    function impactLevelFor(doc, pairs) {
      const own = pairs.filter(pair => pair.document_id === doc.document_id);
      const levels = own
        .map(pair => pair.model_check && pair.model_check.impact_level)
        .filter(level => Object.prototype.hasOwnProperty.call(impactLevelMeta, level));
      if (!levels.length) return null;
      levels.sort((a, b) => impactLevelMeta[b].rank - impactLevelMeta[a].rank);
      return impactLevelMeta[levels[0]];
    }
    function impactLevelTag(doc, pairs) {
      const meta = impactLevelFor(doc, pairs);
      if (!meta) return "";
      return `<span class="impact-level-tag ${meta.cls}">${meta.label}</span>`;
    }
  let data, status, documents = [], documentsById = new Map(), sessions = [];
  let active = null, busy = false, pending = null, view = "chat";
  let autoComparisonPaused = false;
  let sourceId = "", sourceAnchor = "", sourceQuery = "";
  let libraryFiles = [], libraryPreview = null;
  let libraryDeleting = false;
  const librarySelection = new Set();
  const activeKeyPrefix = "windchill-impact-active-chat";
  let activeKey = activeKeyPrefix;
  let acquisitionPolling = false;
  const versionLabel = (doc) => doc?.provenance?.version || doc?.id.split("_").at(-1) || "";

  function notice(message, error = false) {
    $("#notice").textContent = message;
    $("#notice").classList.toggle("error", error);
    $("#notice").hidden = false;
  }
  async function api(path, body, method = body === undefined ? "GET" : "POST") {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), path === "/api/chat" || path === "/api/wrs/import" ? 290000 : 15000);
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
    document.querySelectorAll(".starter,.follow-up,.recent-chat,.recent-chat-delete").forEach((button) => { button.disabled = busy || !data; });
    if ($("#library-compare")) $("#library-compare").disabled = librarySelection.size !== 2 || busy;
    document.querySelectorAll("[data-library-delete]").forEach(button => { button.disabled = busy || libraryDeleting; });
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
        if (status.case_ready) refreshLibrary().catch(error => notice(error.message, true));
      } else renderDocuments();
    }
  }
  function renderRecent() {
    $("#recent-chats").innerHTML = sessions.length ? sessions.map((session) =>
      `<div class="recent-chat-row"><button class="recent-chat ${active?.id === session.id ? "selected" : ""}" data-session="${esc(session.id)}" title="${esc(session.title)}">${esc(session.title)}</button><button class="recent-chat-delete" data-delete-session="${esc(session.id)}" title="Delete conversation" aria-label="Delete conversation: ${esc(session.title)}"><svg aria-hidden="true"><use href="#i-trash"/></svg></button></div>`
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
  async function deleteSession(id) {
    if (busy) return;
    const session = sessions.find((item) => item.id === id);
    if (!session || !window.confirm(`Permanently delete "${session.title}" and its chat history?`)) return;
    try {
      await api(`/api/sessions/${id}`, undefined, "DELETE");
      if (active?.id === id) newConversation();
      await refreshSessions();
      notice("Conversation deleted.");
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
    const sourcesByTurn = new Map();
    const numbered = new Map();
    function citations(ids, sourceTurn = turn) {
      if (!sourcesByTurn.has(sourceTurn)) {
        sourcesByTurn.set(sourceTurn, new Map(sourceTurn.sources.map(source => [source.id, source])));
      }
      return `<span class="citations">${ids.map((id) => {
        const source = sourcesByTurn.get(sourceTurn).get(id);
        if (!source) return "";
        const snapshotId = sourceTurn.snapshot_id || "";
        const key = JSON.stringify([snapshotId, id]);
        if (!numbered.has(key)) numbered.set(key, {source, snapshotId, number: numbered.size + 1});
        const {number} = numbered.get(key);
        return `<button class="citation" data-source="${esc(source.document_id)}" data-snapshot="${esc(snapshotId)}" data-anchor="${esc(source.anchor)}" title="${esc(source.filename)} · ${esc(source.location)}" aria-label="Source ${number}: ${esc(source.filename)}, ${esc(source.location)}">${number}</button>`;
      }).join("")}</span>`;
    }
    function sourceList() {
      if (!numbered.size) return "";
      return `<details class="sources-list"><summary>${numbered.size} cited paragraphs · inspect source evidence</summary><div class="source-list-items">${[...numbered.values()].map(({source, snapshotId, number}) => {
        return `<button class="source-list-item" data-source="${esc(source.document_id)}" data-snapshot="${esc(snapshotId)}" data-anchor="${esc(source.anchor)}"><b class="citation">${number}</b><span>${esc(source.filename)}<small>${esc(source.anchor)} · ${esc(source.location)}</small></span></button>`;
      }).join("")}</div></details>`;
    }
    return {citations, sourceList};
  }
  function renderDocumentScope(turn) {
    const result = turn.tool_evidence;
    const documents = turn.execution_evidence?.files || result?.records || (
      result?.root ? [{number: result.root, version: result.root_version}]
        : result?.number ? [{number: result.number, version: result.latest_version}] : []
    );
    const labels = [...new Set(documents.map(doc => `${doc.number} ${doc.version}`))];
    return labels.length ? `<p class="document-scope">${labels.length === 1 ? "Document" : "Documents"}: <strong>${labels.map(esc).join(" · ")}</strong></p>` : "";
  }
  function answerNotes(turn) {
    const result = turn.tool_evidence;
    return turn.answer.limitations.filter(note => !result || !(
      /^(Query scope:|Metadata retrieved at |\u67e5\u8be2\u8303\u56f4\uff1a|\u5143\u6570\u636e\u8bfb\u53d6\u65f6\u95f4\uff1a)/.test(note)
    )).map(note => {
      if (result?.coverage === note || (turn.mode === "tool_task" && result?.disclaimer === note)) {
        return "Only accessible, directly related documents are included, not the full document hierarchy. A document link does not by itself establish business impact.";
      }
      return note;
    });
  }
  function comparisonCanContinue(work) {
    return work?.can_continue ?? Boolean((work?.batches || []).some(batch => batch.status === "pending" || (batch.status === "failed" && (batch.attempts || 0) < 2)) || (!work?.pending_ids?.length && work?.synthesis?.status === "pending"));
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
      return `<section class="comparison-group"><h3>${index ? `${index}. ` : ""}${esc(group.title)}</h3><p class="comparison-explanation">${esc(group.after)}</p><details class="comparison-secondary"><summary>Before and after · source evidence</summary><div class="comparison-grid">${side("old", "parent_old", group.before)}${side("new", "parent_new", group.after)}</div></details></section>`;
    }
    function secondaryCard(group) {
      const ids = new Set(group.change_ids);
      return `<section class="comparison-group"><h3>${esc(group.title)}</h3><p>${esc(group.after)}${citations(group.citations)}</p><details><summary>Inspect original wording</summary>${renderChanges((turn.revision_changes || []).filter((change) => ids.has(change.id)), turn.comparison, turn.snapshot_id)}</details></section>`;
    }
    const primary = comparisonKeyChanges(turn);
    const uncertain = answer.change_groups.filter((group) => group.kind === "uncertain");
    const uncertainHtml = uncertain.length ? `<aside class="comparison-verification"><strong>Original-document verification needed</strong><p>Unclassified text differences are retained below. No business meaning or lack of impact is assumed.</p><details><summary>Inspect uncertain text changes</summary>${uncertain.map(secondaryCard).join("")}</details></aside>` : "";
    const rawCount = turn.revision_changes?.length || 0;
    const work = turn.comparison_work;
    const unfinished = Boolean(work && work.complete !== true);
    const overview = `<h3 class="section-heading">${icon("compare")}Key changes</h3><p class="comparison-overview">${!primary.length && unfinished
      ? "No key changes have been interpreted yet."
      : `${primary.length} ${unfinished ? "interpreted " : ""}key ${primary.length === 1 ? "change" : "changes"}`}</p>`;
    const raw = rawCount ? `<details class="chat-diff"><summary>Inspect all ${rawCount} text differences · ${esc(labels.old)} → ${esc(labels.new)}</summary><p>Extracted differences can include page numbers, print stamps, and layout changes. The count is not a count of changed requirements.</p>${renderChanges(turn.revision_changes, turn.comparison, turn.snapshot_id)}</details>` : "";
    const notes = [...(turn.comparison_notes || []), ...answerNotes(turn)];
    const limitations = notes.length ? `<details class="comparison-secondary"><summary>Scope and source notes</summary><ul>${notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul></details>` : "";
    const followUps = answer.follow_up_questions.slice(0, 3).map((question) => `<button class="follow-up" data-prompt="${esc(question)}">${esc(question)} ↗</button>`).join("");
    const failed = (work?.batches || []).filter(batch => batch.status === "failed");
    const canContinue = comparisonCanContinue(work);
    const pending = unfinished ? `<aside class="limitations"><strong>Comparison in progress</strong><p>${esc(work.model_interpreted_ids.length)} substantive differences interpreted; ${esc(work.pending_ids.length)} not interpreted. ${work.synthesis?.status === "failed" ? "Final synthesis failed; no whole-document conclusion is published." : !work.pending_ids.length ? "Final cross-batch synthesis is pending." : "The original differences remain available below."} ${canContinue && !autoComparisonPaused
      ? "The next step will run automatically; you can pause after the current request." : ""}</p>
      ${failed.length ? `<details><summary>Interpretation failures</summary><ul>${failed.map(batch => `<li>${esc(batch.change_ids.join(", "))}: ${esc(batch.error_detail || "The saved result did not record the specific failure.")}</li>`).join("")}</ul></details>` : ""}
      ${work.synthesis?.status === "failed" ? `<p>${esc(work.synthesis.error_detail || "Synthesis did not pass validation.")}</p>` : ""}
      ${canContinue ? `<button class="text-button" data-prompt="${esc(turn.question)}" data-continue-turn="${esc(turn.id)}">Continue comparison</button>` : "<p>No further automatic attempts are available for this comparison.</p>"}</aside>` : "";
    if (unfinished) {
      return `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot<span class="model-tag">Revision comparison · in progress</span></div><div class="answer-body"><h2>Full comparison not ready</h2>${renderDocumentScope(turn)}${pending}${raw}${limitations}${sourceList()}</div></article>`;
    }
    return `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot<span class="model-tag">Revision comparison</span></div><div class="answer-body"><h2>${esc(answer.title)}</h2>${renderDocumentScope(turn)}<p class="answer-summary">${esc(answer.summary)}</p>${overview}${primary.map((group, index) => groupCard(group, index + 1)).join("")}${uncertainHtml}${raw}${limitations}${sourceList()}<div class="answer-tools"><button class="text-button" data-export-turn="${esc(turn.id)}">Export answer</button></div><div class="follow-ups">${followUps}</div></div></article>`;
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
        const status = {succeeded: "Succeeded", failed: "Failed", pending: "Pending"}[row.status] || row.status;
        return `<tr><td>${esc(target.number)}</td><td>${esc(target.version || "Latest requested")}</td><td>${esc(status)}</td><td>${detail}</td></tr>`;
      }).join("");
      const empty = step.pending_targets?.length
        ? `${step.pending_targets.length} target documents are pending. Narrow the scope explicitly to meet the per-step limit.`
        : step.status === "complete" ? "No matching documents; no additional queries were required." : "Not executed.";
      return `<section class="task-step"><h4>Step ${index + 1} · ${esc(title)}</h4>${rows ? `<div class="task-table-scroll"><table class="task-results"><thead><tr><th>Document</th><th>Version</th><th>Status</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table></div>` : `<p>${empty}</p>`}</section>`;
    }).join("");
    return `<section class="read-task-evidence"><h3>Document results · ${esc(labels[task.status] || task.status)}</h3><p>${esc(task.goal)}</p><p class="task-progress">Completed ${progress.succeeded}/${progress.total} checks · Failed ${progress.failed} · Pending ${progress.pending}</p>${task.error ? `<p class="task-error">${esc(task.error)}</p>` : ""}${steps}</section>`;
  }
  function impactDocumentLabel(id) {
    return id.startsWith("UNAVAILABLE:") ? id.slice("UNAVAILABLE:".length).replaceAll(":", " ") : id.replace(/_([^_]+)$/, " $1");
  }
  function comparisonKeyChanges(turn) {
    if (turn.comparison_work && turn.comparison_work.complete !== true) return [];
    return turn.answer.change_groups.filter(group => group.kind === "substantive");
  }
  function matchingParentComparison(turn, earlierTurns) {
    // The impact ledger stores source identities in old parent, new parent, then child order.
    const parents = Object.values(turn.impact_work?.source_identities || {}).slice(0, 2);
    const fields = ["origin", "number", "version", "sha256"];
    if (parents.length !== 2 || !parents.every(parent => fields.every(field => parent[field]))) return null;
    return earlierTurns.findLast(candidate =>
      candidate.status === "complete" && Array.isArray(candidate.answer?.change_groups)
      && (!candidate.comparison_work || candidate.comparison_work.complete === true)
      && ["old", "new"].every((side, index) => {
        const identity = candidate.comparison?.[side]?.provenance;
        return fields.every(field => identity?.[field] === parents[index][field]);
      })
    );
  }
  function renderParentKeyChanges(turn, earlierTurns, citations) {
    const heading = `<h3 class="section-heading">${icon("compare")}Parent document key changes</h3>`;
    const comparison = matchingParentComparison(turn, earlierTurns);
    if (comparison) {
      const groups = comparisonKeyChanges(comparison);
      const pending = comparison.comparison_work?.pending_ids.length
        ? "<p>The saved version comparison is partial; some changes have not yet been interpreted.</p>" : "";
      return `${heading}${pending}${groups.length ? `<ol class="grounded-list">${groups.map(group =>
        `<li><strong>${esc(group.title)}</strong><p>${esc(group.after)}${citations(group.citations, comparison)}</p></li>`
      ).join("")}</ol>` : "<p>The saved version comparison has no interpreted key changes to display.</p>"}`;
    }
    const inventory = turn.impact_work?.parent_changes || [];
    const keyChanges = inventory.filter(change => ["requirement", "reference", "terminology", "content"].includes(change.category));
    const titles = [...new Set(keyChanges.map(change => change.title))];
    return `${heading}<p>No matching saved version comparison was found in this conversation. ${titles.length
      ? "The change topics below come from the parent diff, not from an interpreted version comparison."
      : "Ask for a version comparison to get the full list of key changes."}</p>${titles.length
      ? `<ul class="grounded-list">${titles.map(title => `<li>${esc(title)}</li>`).join("")}</ul>` : ""}`;
  }
  function impactReview(turn) {
    const pairs = turn.impact_work?.pairs || [];
    const notes = ["Findings apply only to the excerpts reviewed. A document link or similar wording does not prove impact; missing evidence does not establish no impact."];
    const actions = [];
    const unfinished = pairs.filter(pair => ["pending", "ready", "deferred"].includes(pair.status));
    const failedBatches = (turn.impact_work?.batch_runs || []).filter(batch => batch.status === "failed").length;
    if (failedBatches) notes.push(`${failedBatches} impact batch(es) failed; their pairs remain unverified and retryable.`);
    const unfinishedIds = new Set(unfinished.map(pair => pair.change_id));
    const reviewedIds = new Set(pairs.filter(pair => ["checked", "insufficient_evidence"].includes(pair.status)).map(pair => pair.change_id));
    const inventory = turn.impact_work?.parent_changes || [];
    const titles = (ids, include) => [...new Set(inventory.filter(change => ids.has(change.id) && include(change.id)).map(change => change.title))];
    const notReviewed = titles(unfinishedIds, id => !reviewedIds.has(id));
    const partlyReviewed = titles(unfinishedIds, id => reviewedIds.has(id));
    if (unfinished.length) {
          if (!notReviewed.length && !partlyReviewed.length) notes.push("Some downstream checks were not completed.");
        }
        const unresolved = pairs.filter(pair => ["insufficient_evidence", "reference_only", "no_candidates"].includes(pair.status));
        if (unresolved.length) {
          const labels = [...new Set(unresolved.map(pair => impactDocumentLabel(pair.document_id)))].join(", ");
          actions.push(`The reviewed excerpts were not enough to establish the impact for ${labels}. Please verify the applicable clauses and any tables in the source documents before deciding.`);
        }
    const missing = [...new Set(pairs.filter(pair => pair.status === "missing_content").map(pair =>
      impactDocumentLabel(pair.document_id)
    ))];
    if (missing.length) {
      notes.push(`Downstream content was unavailable for ${missing.join(", ")}.`);
      actions.push(`Obtain the original downstream versions for ${missing.join(", ")} and review the applicable rules before deciding impact.`);
    }
    if (pairs.some(pair => pair.status === "missing_parent_content")) {
      notes.push("Some checks lacked required text from the parent revision pair.");
      actions.push("Check the original before-and-after parent clauses before deciding the corresponding downstream impact.");
    }
    const partial = failedBatches > 0 || unfinished.length > 0 || pairs.some(pair =>
      ["missing_content", "missing_parent_content", "reference_only", "no_candidates"].includes(pair.status));
    return {notes, actions, notReviewed, partlyReviewed, partial, hasReviewed: reviewedIds.size > 0};
  }
    function renderAnswer(turn, earlierTurns = []) {
      const answer = turn.answer;
      if (turn.summary_report) {
      const {citations, sourceList} = citationRenderer(turn);
      const report = turn.summary_report;
      const documents = report.documents.map(doc => {
        const fields = ["purpose", "scope", "main", "conditions", "exceptions", "revision_history", "administrative"].map(field => {
          const claims = doc.final_claims.filter(claim => claim.field === field);
          return `<h4>${esc(field.replaceAll("_", " "))}</h4>${claims.length
            ? `<ul>${claims.map(claim => `<li>${esc(claim.text)}${claim.source_id ? citations([claim.source_id]) : `<small class="citation-unverified">No matching source excerpt</small>`}</li>`).join("")}</ul>`
            : "<p>Not established from generated claims; absence from the original is not asserted.</p>"}`;
        }).join("");
        const incomplete = doc.units.filter(unit => unit.status !== "generated");
        return `<details class="impact-document" open><summary>${esc(doc.document_id)} · ${esc(doc.status)}</summary>
          <div class="document-detail"><p>Text planned / sent for processing / locally summarized: ${esc(doc.planned_characters ?? 0)} / ${esc(doc.processed_characters ?? 0)} / ${esc(doc.locally_generated_characters ?? 0)} characters.
          Final key-content retention: unlabeled. “Complete” describes retained-text processing only, not semantic or original-file completeness.</p>
          ${doc.reason ? `<p>${esc(doc.reason)}</p>` : ""}${doc.reasons?.length ? `<p>${esc(doc.reasons.join("; "))}</p>` : ""}${fields}
          ${incomplete.length ? `<p>Unfinished windows: ${incomplete.length}</p><ul>${incomplete.map(unit => `<li>${esc(unit.status)}: ${esc(unit.reason)} · ${esc(unit.block_refs.map(ref => `${ref.block_id}[${ref.start}:${ref.end}]`).join(", "))}</li>`).join("")}</ul>` : ""}
          ${doc.omitted_claims?.length ? `<p>Final output budget omitted ${doc.omitted_claims.length} generated claims; see exported ledger.</p>` : ""}</div></details>`;
      }).join("");
      return `<article class="assistant-message"><div class="assistant-heading">Impact Copilot · Document summary</div>
        <div class="answer-body"><h2>${esc(answer.title)}</h2>${renderDocumentScope(turn)}
        <p>${report.model_policy.summary_transport === "responses_input_file_v2" ? "The original file was sent directly to the model; exact quote matching is not required for a summary. Claims without a matching extracted excerpt have no paragraph citation." : "Ordered per-document windows; unknown content retained."} Body, history and administrative claims are displayed separately. Quality remains unverified.</p>
        ${documents}${sourceList()}<div class="answer-tools"><button class="text-button" data-prompt="${esc(turn.question)}" data-continue-turn="${esc(turn.id)}">Retry unfinished windows</button>
        <button class="text-button" data-export-turn="${esc(turn.id)}">Export answer and processing ledger</button></div></div></article>`;
    }
    if (Array.isArray(answer.change_groups)) return renderComparison(turn);
    const {citations, sourceList} = citationRenderer(turn);
    const qaCoverage = turn.qa_policy ? `<aside class="limitations"><strong>Per-document QA evidence scope</strong><ul>${turn.coverage.map(row =>
      `<li>${esc(row.document_id)}: ${esc(row.status)} · ${row.source_ids.length} sources · ${row.necessary_context_missing.length} required blocks omitted · ${row.unselected_heading_targets.length} heading targets pending.
      ${row.multiple_heading_matches ? "Multiple heading matches; no unique semantic alignment asserted." : ""}
      Provisional windows/headers do not establish complete clause context.</li>`).join("")}</ul></aside>` : "";
    const isImpact = turn.mode === "impact_analysis";
    const impact = isImpact ? impactReview(turn) : null;
    const renderChangesConsidered = () => answer.parent_changes.length ? `<h${isImpact ? 4 : 3} class="section-heading">${icon("compare")}${isImpact ? "Parent changes considered in this assessment" : "Key parent changes"}</h${isImpact ? 4 : 3}>${answer.parent_changes.map((change) =>
      `<div class="parent-change"><span class="change-code">${esc(change.change_id)}</span>${esc(change.summary)}${citations(change.citations)}</div>`
    ).join("")}` : "";
    const orderedDocs = isImpact ? [...answer.documents]
          .sort((a, b) => {
            const ra = impactLevelFor(a, turn.impact_work?.pairs || []);
            const rb = impactLevelFor(b, turn.impact_work?.pairs || []);
            if (ra && rb && ra.rank !== rb.rank) return rb.rank - ra.rank;
            if (Boolean(ra) !== Boolean(rb)) return ra ? -1 : 1;
            return Number(b.assessment === "review_required") - Number(a.assessment === "review_required");
          })
          : answer.documents;
        const renderDocs = () => orderedDocs.map((doc) => {
          const docLabel = isImpact ? impactDocumentLabel(doc.document_id) : String(doc.document_id || "").startsWith("UNAVAILABLE:")
            ? String(doc.document_id).slice("UNAVAILABLE:".length).split(":").join(" ") + " (content unavailable)"
            : doc.document_id;
          const docPairs = isImpact ? (turn.impact_work?.pairs || []).filter(pair => pair.document_id === doc.document_id) : [];
          const notAssessed = docPairs.length > 0 && docPairs.every(pair => ["pending", "ready", "deferred"].includes(pair.status));
          const shallowOnly = isImpact && docPairs.length > 0 && docPairs.every(pair => pair.status === "skipped_for_depth");
          const label = isImpact && doc.document_id.startsWith("UNAVAILABLE:") ? "Content unavailable"
            : notAssessed ? "Not yet assessed"
            : shallowOnly ? "Not depth-graded · manual review"
            : isImpact && doc.assessment === "review_required" ? "Finding to verify" : assessments[doc.assessment];
          const conclusion = isImpact ? (notAssessed
                      ? `<p class="document-overview">Downstream checks for this document have not been completed.</p>`
                      : "") : "";
          const detail = `<details class="impact-document"${isImpact ? "" : " open"}><summary><span class="doc-symbol">${icon("file")}</span><span class="impact-document-title"><strong>${isImpact ? "" : "Impact on "}${esc(docLabel)}</strong>${!isImpact ? "<small>Supplied downstream revision · evidence-based review</small>" : ""}</span><span class="assessment-tag ${esc(doc.assessment)}">${esc(label)}</span>${isImpact ? impactLevelTag(doc, turn.impact_work?.pairs || []) : ""}${icon("chevron", "doc-chevron")}</summary><div class="document-detail"><p class="document-overview">${esc(doc.overview)}${citations(doc.citations)}</p><h4 class="document-section-title"><span class="tiny-square"></span>Relevant areas</h4>${doc.relevant_areas.length ? `<ul class="grounded-list">${doc.relevant_areas.map((area) => `<li>${esc(area.text)}${citations(area.citations)}</li>`).join("")}</ul>` : '<p class="document-overview">No sufficiently relevant clause was established in the selected excerpts.</p>'}<h4 class="document-section-title"><span class="tiny-square amber"></span>Potential impacts</h4>${doc.potential_impacts.length ? doc.potential_impacts.map((impact, index) =>
            `<section class="potential-impact"><h4>${index + 1}. ${esc(impact.title)} <span class="change-code">${esc(impact.change_id)}</span></h4><p>${esc(impact.reason)}${citations(impact.citations)}</p><p class="action-line"><strong>Recommended action:</strong> ${esc(impact.recommended_action)}</p></section>`
          ).join("") : '<p class="document-overview">No specific impact is asserted from the available evidence. This is not an exhaustive clearance.</p>'}${isImpact ? "" : `<div class="conclusion"><strong>Conclusion</strong>${esc(doc.conclusion)}${citations(doc.citations)}</div>`}</div></details>`;
          return isImpact ? `<section>${detail}${conclusion}</section>` : detail;
        }).join("");
    const renderActions = () => {
      const actionItems = [
        ...answer.recommended_actions.map(action => `<li>${esc(action.text)}${citations(action.citations)}</li>`),
        ...(impact?.actions || []).map(text => `<li>${esc(text)}</li>`)
      ];
      const heading = `<h3 class="section-heading">${icon("check")}${isImpact ? "Recommended checks and next steps" : "Recommended next steps"}</h3>`;
      return actionItems.length ? `${heading}<ol class="grounded-list">${actionItems.join("")}</ol>`
        : isImpact ? `${heading}<p>No additional checks were recorded in this assessment.</p>` : "";
    };
    const renderShallowAnnex = () => {
      if (!isImpact) return "";
      const items = (turn.impact_work?.shallow_review || []).map(item =>
        `<li><strong>${esc(item.change_id)}</strong> — ${esc(item.title || "")} <small>(${esc(item.category || "")}${item.priority != null ? ", priority " + esc(String(item.priority)) : ""})</small><p class="document-overview">${esc(item.note || "Not depth-graded; manual review required.")}</p></li>`);
      return items.length ? `<h3 class="section-heading">${icon("file")}Shallow-depth review (manual)</h3><ul class="grounded-list">${items.join("")}</ul>`
        : "";
    };
    const notes = answerNotes(turn);
    const notesList = items => `<ul>${[...new Set(items)].map(note => `<li>${esc(note)}</li>`).join("")}</ul>`;
    const limitations = impact ? `<aside class="limitations"><strong>Important notes</strong>${notesList(impact.notes)}
      ${notes.length ? `<details${!turn.impact_work ? " open" : ""}><summary>Evidence and source limitations</summary>${notesList(notes)}</details>` : ""}</aside>`
      : notes.length ? `<aside class="limitations"><strong>Important notes</strong>${notesList(notes)}</aside>` : "";
    const scopeStatus = (title, items) => items.length ? `<p><strong>${title}:</strong> ${items.map(esc).join("; ")}.</p>` : "";
    const impactScope = impact?.partial ? `<p class="document-scope"><strong>Partial downstream assessment.</strong> Results below do not cover the full parent revision.</p>` : "";
    const outstanding = impact ? scopeStatus("Not yet assessed downstream", impact.notReviewed)
      + scopeStatus("Further downstream checks needed", impact.partlyReviewed) : "";
    const shallowNote = isImpact && (turn.impact_work?.pairs || []).some(pair => pair.status === "skipped_for_depth")
      ? `<p class="document-scope"><strong>Shallow-depth review.</strong> Some changes were recorded for downstream documents but not deep-graded (impact level) because of volume; they are listed for manual review and do not imply no impact.</p>`
      : "";
    const renderSummary = () => isImpact && turn.impact_work
      ? `${!impact.hasReviewed ? '<p class="answer-summary">No downstream conclusion was established for this assessment.</p>' : ""}${answer.summary ? `<details class="comparison-secondary"><summary>Original assessment summary</summary><p>${esc(answer.summary)}${citations(answer.citations)}</p></details>` : ""}`
      : `<p class="answer-summary">${esc(answer.summary)}${citations(answer.citations)}</p>`;
    const questions = answer.follow_up_questions;
    const followUps = questions.slice(0, 3).map((question) => `<button class="follow-up" data-prompt="${esc(question)}">${esc(question)} ↗</button>`).join("");
    const content = isImpact
      ? `${renderParentKeyChanges(turn, earlierTurns, citations)}<h3 class="section-heading">${icon("file")}Downstream impact by document</h3>${impactScope}${shallowNote}${renderChangesConsidered()}${outstanding}${renderDocs()}${renderShallowAnnex()}${renderSummary()}${limitations}${renderActions()}`
      : `${renderSummary()}${renderReadTask(turn)}${renderChangesConsidered()}${renderDocs()}${renderActions()}${limitations}`;
    const sourceSummary = sourceList();
    const body = `<h2>${esc(answer.title)}</h2>${renderDocumentScope(turn)}${qaCoverage}${content}${sourceSummary}<div class="answer-tools"><button class="text-button" data-export-turn="${esc(turn.id)}">Export answer</button></div><div class="follow-ups">${followUps}</div>`;
    const modeLabel = {
      document_qa: "Document Q&A",
      impact_analysis: "Impact analysis",
      change_summary: "Revision summary",
      conversation: "Conversation",
      clarification: "Clarification",
      version_check: "Major revision check",
      metadata: "Document metadata",
      tree_count: `Direct ${turn.tool_evidence?.direction || "downstream"} count`,
      tree_list: `Direct ${turn.tool_evidence?.direction || "downstream"} list`,
      tool_task: "Document results",
      follow_up: "Follow-up"
    }[turn.mode] || "Document answer";
    const scope = turn.retrieved_documents?.length
      ? `<p class="retrieval-details">Based on selected excerpts from ${turn.retrieved_documents.map((doc) => esc(doc.filename)).join(", ")}.</p>` : "";
    const diff = !isImpact && turn.revision_changes?.length
      ? `<details class="chat-diff"><summary>Inspect ${turn.revision_changes.length} actual text changes · ${esc(versionLabel(data.parents.old))} → ${esc(versionLabel(data.parents.new))}</summary>${renderChanges(turn.revision_changes)}</details>` : "";
    return `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot<span class="model-tag">${esc(modeLabel)}</span></div><div class="answer-body">${body}${scope}${diff}</div></article>`;
  }
  function renderChat() {
    const turns = active?.turns || [];
    const hasMessages = turns.length > 0 || pending;
    $("#welcome").hidden = Boolean(hasMessages);
    $("#messages").hidden = !hasMessages;
    $("#chat-view").classList.toggle("in-conversation", Boolean(hasMessages));
    $("#messages").innerHTML = turns.map((turn, index) =>
      `<div class="user-message"><div class="user-bubble">${esc(turn.question)}</div></div>${turn.status === "complete" ? renderAnswer(turn, turns.slice(0, index)) :
        `<article class="assistant-message"><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot</div><div class="turn-error"><p>${esc(turn.error)}</p>${renderReadTask(turn)}<button class="text-button" data-prompt="${esc(turn.question)}">Retry this question</button></div></article>`}`
    ).join("") + (pending ? `<div class="user-message"><div class="user-bubble">${esc(pending.question)}</div></div><div class="assistant-heading"><img src="favicon.svg" alt="">Impact Copilot</div><div class="thinking" role="status"><span class="thinking-dots"><i></i><i></i><i></i></span><div>Waiting for ${esc(status.model)}<small id="thinking-time">Retrieving evidence and requesting a model response…</small></div><div id="live-impact-progress" class="live-impact-progress"></div></div>${pending.comparison ? '<button class="text-button" data-pause-comparison>Pause after this batch</button>' : ""}` : "");
    updateSend();
  }
      function renderLiveImpactProgress(job) {
              const box = $("#live-impact-progress");
              if (!box) return;
              const progress = Array.isArray(job?.progress) ? job.progress : [];
              if (!progress.length) { box.innerHTML = ""; return; }
              const total = job.batches_total || Math.max(...progress.map((p) => p.batch || 0)) || progress.length;
              const done = progress.filter((p) => p.status === "completed" || p.status === "failed").length;
              const pct = total ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : 0;
              // Show only a progress indicator while analyzing. The complete answer is
              // rendered once via renderAnswer() after all batches finish, so no partial
              // verdicts leak to the customer mid-run.
              box.innerHTML = `<div class="live-impact-track"><div class="live-impact-fill" style="width:${pct}%"></div></div><div class="live-impact-header">Analyzing downstream impact ${done}/${total} batches…</div>`;
            }
      async function sendQuestion(question, continueTurnId = "", autoComparison = false) {
    if (busy || !data || (autoComparison && autoComparisonPaused)) return;
    if (autoComparison && $("#question").value.trim()) {
      autoComparisonPaused = true;
      notice("Comparison paused because a new question is drafted. Resume from the saved batch when ready.");
      renderChat();
      return;
    }
    if (!autoComparison) autoComparisonPaused = false;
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
    pending = {question, comparison: autoComparison || Boolean(continueTurnId && active?.turns?.at(-1)?.comparison_work)};
    $("#question").value = ""; $("#notice").hidden = true;
    showView("chat"); renderChat(); scrollConversation();
    const timer = setInterval(() => {
      if ($("#thinking-time")) $("#thinking-time").textContent = `${Math.round((Date.now() - submittedAt) / 1000)}s · ${status.chat_acquisition ? status.acquisition?.message || "Retrieving sources…" : "The model is still processing."}`;
    }, 1000);
    let nextComparison = null;
    try {
      if (!active?.id) {
        active = await api("/api/sessions", {case_id: data.case_id});
        saveActiveId(active.id);
      }
      let submitted = await api("/api/chat", {
        case_id: data.case_id, session_id: active.id, question,
        ...(status.chat_acquisition && continueTurnId ? {continue_turn_id: continueTurnId} : {})
      });
      if (status.chat_acquisition && submitted?.accepted) {
        const jobId = submitted.job_id;
        for (;;) {
          const job = await api(`/api/impact/jobs/${jobId}`);
                  renderLiveImpactProgress(job);
                  if ($("#thinking-time")) $("#thinking-time").textContent = `${Math.round((Date.now() - submittedAt) / 1000)}s · ${job.message || "The model is still processing."}`;
                  if (job.status === "done") { active = job.session; break; }
                  if (job.status === "error") throw new Error(job.error || "Background analysis failed.");
                  await new Promise(resolve => setTimeout(resolve, 2500));
                }
      } else {
        active = submitted;
      }
      if (status.chat_acquisition) await refreshChatSources();
      pending = null;
      await refreshSessions();
      const latest = active.turns.at(-1);
      if (status.chat_acquisition && latest?.status === "complete" && latest.mode === "change_summary"
          && comparisonCanContinue(latest.comparison_work) && latest.comparison_work.complete !== true) {
        nextComparison = {sessionId: active.id, turnId: latest.id};
      }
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
      if (nextComparison && !autoComparisonPaused && active?.id === nextComparison.sessionId) {
        sendQuestion(question, nextComparison.turnId, true);
      }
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
    if (status.chat_acquisition) {
      renderLibrary();
      return;
    }
    const provenance = (doc) => doc.provenance ? `<p class="source-provenance">WRS v7 · ${esc(doc.provenance.version)} · ${esc(doc.provenance.state?.Display || "State unavailable")}<br>Object: ${esc(doc.provenance.object_id)}<br>Fetched: ${esc(doc.provenance.fetched_at)}</p>` : "";
    $("#documents-view").innerHTML = viewHeading("YOUR EVIDENCE SET", "A small workspace. A traceable answer.", `${data.scenario.version_source} ${data.scenario.relationship_source}`) +
      `<div class="file-grid">${documents.map((doc) => `<article class="file-card"><div class="file-card-header"><span class="doc-symbol">${icon("file")}</span><div><h2>${esc(doc.filename)}</h2><small>${doc.role === "parent_old" ? "Parent · before" : doc.role === "parent_new" ? "Parent · after" : data.scenario.document_tree ? "Document Tree · direct downstream" : "User-declared downstream document"}</small></div></div><div class="file-stats"><span>${doc.blocks.length} paragraphs</span><span>${(doc.text_length / 1000).toFixed(1)}k characters</span><span>${Math.round(doc.bytes / 1024)} KB</span></div>${provenance(doc)}<p>${esc(doc.warnings[0])}</p><button class="text-button" data-source="${esc(doc.id)}">Explore extracted text →</button></article>`).join("")}</div>` +
      (data.missing_references.length ? `<aside class="info-panel"><strong>Referenced instructions are missing</strong><br>${esc(data.missing_references.join(", "))} were not supplied. Their requirements cannot be inferred.</aside>` : "") +
      `<details class="info-panel"><summary>Inspect all ${data.changes.length} deterministic text changes (no model required)</summary>${renderChanges(data.changes)}</details><aside class="info-panel"><strong>Snapshot boundaries</strong><br>Images, diagrams, automatic numbering and some auxiliary content are not covered. An empty downstream scope cannot establish absence of impact. Files and evidence are local snapshots, not a live permission mirror. Sending a question transmits selected excerpts and conversation context to the configured model endpoint.</aside>`;
  }
  async function refreshLibrary() {
    const result = await api("/api/library");
    libraryFiles = result.files;
    for (const id of librarySelection) {
      if (!libraryFiles.some(file => file.id === id)) librarySelection.delete(id);
    }
    $("#source-count").textContent = libraryFiles.length;
    renderLibrary();
  }
  function renderLibrary() {
    const query = $("#library-search")?.value || "";
    $("#documents-view").innerHTML = viewHeading("YOUR SHARED FILES", "Document Library", "Files downloaded from Windchill, available across conversations. Saved versions are not automatically synchronized.") +
      `<div class="library-toolbar"><input id="library-search" type="search" placeholder="Search document name, number or version" aria-label="Search library"><button id="library-compare" class="text-button">Compare two versions</button><button class="text-button" data-refresh-library="true">Refresh list</button></div><p class="library-help">Select two versions of the same document to compare them in chat. Preview shows extracted text; Download returns the original document.</p><div id="library-files"></div>`;
    $("#library-search").value = query;
    renderLibraryFiles();
  }
  function renderLibraryFiles() {
    const query = ($("#library-search")?.value || "").trim().toLowerCase();
    const rows = libraryFiles.filter(file => [file.filename, file.provenance.number, file.provenance.name, file.provenance.version].join(" ").toLowerCase().includes(query));
    $("#library-files").innerHTML = rows.length ? `<div class="library-table"><div class="library-table-header"><span>Document</span><span>Version</span><span>Downloaded</span><span>Actions</span></div>${rows.map(file => {
      const source = file.provenance;
      const date = new Date(source.fetched_at);
      const downloaded = Number.isNaN(date.getTime()) ? source.fetched_at : date.toLocaleString("en");
      const format = file.filename.split(".").pop().toUpperCase();
      return `<article class="library-row"><div class="library-document"><input type="checkbox" data-library-select="${esc(file.id)}" ${librarySelection.has(file.id) ? "checked" : ""} aria-label="Select ${esc(file.filename)}"><div><strong>${esc(source.number)}</strong><span>${esc(source.name || file.filename)}</span><small>${Math.round(source.bytes / 1024)} KB · ${esc(format)}</small></div></div><span class="library-version">${esc(source.version)}</span><span class="library-date">${esc(downloaded)}</span><div class="library-actions"><button class="text-button" data-library-preview="${esc(file.id)}">Preview</button><button class="text-button" data-library-download="${esc(file.id)}">Download</button><button class="text-button" data-library-ask="${esc(file.id)}">Ask</button><button class="text-button library-delete" data-library-delete="${esc(file.id)}" ${busy || libraryDeleting ? "disabled" : ""} aria-label="Delete ${esc(source.number)} ${esc(source.version)} from local library">Delete</button></div></article>`;
    }).join("")}</div>` : `<p class="library-empty">${libraryFiles.length ? "No files match your search." : "No files saved yet. Ask about a document in chat; files retrieved from Windchill will appear here."}</p>`;
    $("#library-compare").disabled = librarySelection.size !== 2 || busy;
  }
  async function previewLibraryFile(id) {
    try {
      libraryPreview = await api(`/api/library/${id}/preview`);
      sourceId = id; sourceAnchor = ""; sourceQuery = "";
      renderSource();
      if (!$("#source-dialog").open) $("#source-dialog").showModal();
    } catch (error) { notice(error.message, true); }
  }
  async function deleteLibraryFile(id) {
    if (busy || libraryDeleting) return;
    const file = libraryFiles.find(item => item.id === id);
    if (!confirm(`Remove ${file.provenance.number} ${file.provenance.version} from the local library?\n\nWindchill files and existing chat evidence will not be deleted. Requesting this version again will download it from Windchill, not restore the old cache.`)) return;
    libraryDeleting = true; updateSend();
    try {
      await api(`/api/library/${id}`, undefined, "DELETE");
      if (libraryPreview?.id === id) {
        $("#source-dialog").close(); libraryPreview = null;
      }
      await refreshLibrary();
      notice("Version removed from the local library. Existing chat evidence is preserved.");
    } catch (error) { notice(error.message, true); }
    finally { libraryDeleting = false; updateSend(); }
  }
  async function downloadLibraryFile(id) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const file = libraryFiles.find(item => item.id === id);
      const response = await fetch(`/api/library/${id}/download`, {signal: controller.signal});
      if (!response.ok) {
        const result = await response.json();
        throw new Error(result.error || `Download failed (HTTP ${response.status}).`);
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url; link.download = file.filename; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { notice(`Could not download file: ${error.message}`, true); }
    finally { clearTimeout(timer); }
  }
  function renderChanges(changes, parents = data.parents, snapshotId = "") {
    return changes.map((change) => `<details class="change-card"><summary><span class="change-code">${esc(change.id)}</span><strong>${esc(change.title)}</strong><span class="category-tag">${esc(categoryNames[change.category])}</span>${icon("chevron", "doc-chevron")}</summary><div class="diff-grid">${["old", "new"].map((side) =>
        `<section class="diff-side"><h3>${esc(versionLabel(parents[side]))} · ${side === "old" ? "before" : "after"}</h3><div class="diff-content">${change.diff[side].map((part) => `<span class="${part.kind}">${esc(part.text)}</span>`).join("") || "No corresponding text on this side."}</div></section>`
      ).join("")}</div><div class="diff-footer"><span>${esc(change.action)}</span>${change.old_blocks.map((block) => `<button class="text-button" data-source="${esc(parents.old.id)}" data-snapshot="${esc(snapshotId || "")}" data-anchor="${esc(block.id)}">${esc(versionLabel(parents.old))} ${esc(block.id)}</button>`).join("")}${change.new_blocks.map((block) => `<button class="text-button" data-source="${esc(parents.new.id)}" data-snapshot="${esc(snapshotId || "")}" data-anchor="${esc(block.id)}">${esc(versionLabel(parents.new))} ${esc(block.id)}</button>`).join("")}</div></details>`).join("");
  }
  function openSource(docId, anchor = "") {
    libraryPreview = null;
    sourceId = docId; sourceAnchor = anchor; sourceQuery = "";
    if (!documentsById.has(sourceId)) { notice("This source does not belong to the current snapshot.", true); return; }
    renderSource();
    if (!$("#source-dialog").open) $("#source-dialog").showModal();
    if (anchor) requestAnimationFrame(() => document.getElementById(`source-${anchor}`)?.scrollIntoView({block: "center"}));
  }
  function renderSource() {
    const doc = libraryPreview || documentsById.get(sourceId);
    $(".source-dialog-header .eyebrow").textContent = libraryPreview ? "DOCUMENT PREVIEW" : "SOURCE EVIDENCE";
    $("#source-search").placeholder = libraryPreview ? "Search document text" : "Search text or paragraph ID";
    $("#source-title").textContent = doc.filename;
    $("#source-doc").innerHTML = (libraryPreview ? [libraryPreview] : documents).map((item) => `<option value="${esc(item.id)}" ${item.id === sourceId ? "selected" : ""}>${esc(item.filename)}</option>`).join("");
    $("#source-search").value = sourceQuery;
    $("#source-metadata").innerHTML = (doc.provenance
      ? `Version ${esc(doc.provenance.version)} · ${esc(doc.provenance.state?.Display || "State unavailable")}<br>` : "") +
      "Citations refer to paragraphs in the document, not page numbers.";
    $("#source-warnings").innerHTML = doc.warnings.map((warning) => `<p>${esc(warning)}</p>`).join("");
    renderSourceBlocks();
  }
  function renderSourceBlocks() {
    const doc = libraryPreview || documentsById.get(sourceId);
    const query = sourceQuery.trim().toLowerCase();
    $("#source-blocks").classList.toggle("reading-preview", Boolean(libraryPreview));
    if (libraryPreview) {
      $("#source-blocks").innerHTML = renderReadablePreview(doc.blocks, query);
      return;
    }
    const blocks = doc.blocks.filter((block) => !query || block.text.toLowerCase().includes(query) || block.id.toLowerCase().includes(query));
    $("#source-blocks").innerHTML = `<div class="source-block-count">${blocks.length} / ${doc.blocks.length} paragraphs</div>` + blocks.map((block) =>
      `<article class="source-block ${block.id === sourceAnchor ? "selected" : ""}" id="source-${esc(block.id)}"><small>${esc(block.id)} · ${esc(block.location)}</small><p>${esc(block.text)}</p></article>`
    ).join("");
  }
  function renderReadablePreview(blocks, query) {
    const matches = block => !query || block.text.toLowerCase().includes(query);
    const text = value => {
      if (!query) return esc(value);
      let output = "", offset = 0, index;
      while ((index = value.toLowerCase().indexOf(query, offset)) !== -1) {
        output += esc(value.slice(offset, index)) + `<mark>${esc(value.slice(index, index + query.length))}</mark>`;
        offset = index + query.length;
      }
      return output + esc(value.slice(offset));
    };
    const sections = [];
    for (const block of blocks) {
      const location = /^Table (\d+) \/ row (\d+) \/ cell (\d+)(?: \/ text box)?$/.exec(block.location);
      if (location) {
        const number = Number(location[1]);
        let table = sections.at(-1);
        if (table?.number !== number) {
          table = {number, rows: new Map(), blocks: []}; sections.push(table);
        }
        const row = Number(location[2]), cell = Number(location[3]);
        if (!table.rows.has(row)) table.rows.set(row, new Map());
        const cells = table.rows.get(row);
        if (!cells.has(cell)) cells.set(cell, []);
        cells.get(cell).push(block);
        table.blocks.push(block);
      } else {
        sections.push({block});
      }
    }
    const content = sections.map(section => {
      if (section.block) {
        const block = section.block;
        if (!matches(block)) return "";
        const heading = /^heading\s*([1-6])$/i.exec(block.style || "");
        const tag = heading ? `h${Math.min(Number(heading[1]) + 1, 6)}` : /^title$/i.test(block.style || "") ? "h2" : /^subtitle$/i.test(block.style || "") ? "h3" : "p";
        const location = block.location_metadata?.sheet || block.location_metadata?.page ? `<small>${esc(block.location)}</small>` : "";
        return `${location}<${tag}>${text(block.text)}</${tag}>`;
      }
      if (!section.blocks.some(matches)) return "";
      const columns = Math.max(...Array.from(section.rows.values(), cells => Math.max(...cells.keys())));
      return `<div class="preview-table"><table><caption>Table ${section.number}</caption><tbody>${Array.from(section.rows.values(), cells =>
        `<tr>${Array.from({length: columns}, (_, index) => `<td>${(cells.get(index + 1) || []).map(block => `<p>${text(block.text)}</p>`).join("")}</td>`).join("")}</tr>`
      ).join("")}</tbody></table></div>`;
    }).join("");
    return `<p class="preview-note">Extracted text preview. Sheet rows and PDF pages retain source locations. Tables are reconstructed; layout, merged cells, automatic numbering and images may differ. Download the original for the complete document.</p>${content || '<p>No matching text.</p>'}`;
  }
  document.addEventListener("click", (event) => {
    const button = event.target.closest("button"); if (!button) return;
    if (button.dataset.libraryPreview) previewLibraryFile(button.dataset.libraryPreview);
    if (button.dataset.libraryDownload) downloadLibraryFile(button.dataset.libraryDownload);
    if (button.dataset.libraryDelete) deleteLibraryFile(button.dataset.libraryDelete);
    if (button.dataset.refreshLibrary) refreshLibrary().catch(error => notice(error.message, true));
    if (button.dataset.libraryAsk) {
      const file = libraryFiles.find(item => item.id === button.dataset.libraryAsk);
      showView("chat");
      $("#question").value = `Summarize saved document ${file.provenance.number} ${file.provenance.version}.`;
      $("#question").focus(); updateSend();
    }
    if (button.id === "library-compare") {
      const files = libraryFiles.filter(file => librarySelection.has(file.id));
      if (files.length !== 2 || files[0].provenance.number !== files[1].provenance.number) {
        notice("Select two different versions of the same document.", true);
        return;
      }
      files.sort((a, b) => {
        const [left, leftIteration] = a.provenance.version.split(".");
        const [right, rightIteration] = b.provenance.version.split(".");
        return left.length - right.length || left.localeCompare(right) || Number(leftIteration) - Number(rightIteration);
      });
      showView("chat");
      $("#question").value = `Compare saved ${files[0].provenance.number} ${files[0].provenance.version} to ${files[1].provenance.version}. Explain the main differences in plain language.`;
      $("#question").focus(); updateSend();
    }
    if (button.dataset.view) showView(button.dataset.view);
    if (button.hasAttribute("data-pause-comparison")) {
      autoComparisonPaused = true;
      notice("Comparison will pause after the current batch. You can resume from its saved result.");
      button.disabled = true;
    }
    if (button.dataset.prompt) sendQuestion(button.dataset.prompt, button.dataset.continueTurn || "");
    if (button.dataset.deleteSession) {
      event.stopPropagation();
      deleteSession(button.dataset.deleteSession);
      return;
    }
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
  document.addEventListener("input", (event) => {
    if (event.target.id === "library-search") renderLibraryFiles();
  });
  document.addEventListener("change", (event) => {
    const id = event.target.dataset.librarySelect;
    if (!id) return;
    if (event.target.checked) librarySelection.add(id);
    else librarySelection.delete(id);
    $("#library-compare").disabled = librarySelection.size !== 2 || busy;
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
    const oauth = acquisition.connection_mode === "oauth";
    $("#oauth-controls").hidden = !oauth;
    if (oauth) {
      $("#oauth-login").textContent = acquisition.token_acquired ? "Sign in again" : "Sign in with company account";
      $("#oauth-login").hidden = Boolean(verified);
      $("#oauth-logout").hidden = !acquisition.token_acquired;
      $("#oauth-logout").disabled = Boolean(acquisition.busy);
      $("#oauth-message").textContent = acquisition.connection_error || (
        verified ? "OAuth connected. Windchill reads are performed by the backend."
          : connected ? "Signed in. DocMgmt API verification is pending."
            : "Sign in to query Windchill. No browser connector is needed."
      );
      $("#oauth-message").classList.toggle("oauth-error", Boolean(acquisition.connection_error));
      label.textContent = verified ? "Windchill OAuth connected"
        : connected ? "OAuth signed in · API not verified" : "Windchill sign-in required";
    } else {
      label.textContent = verified ? "Windchill connected" : connected ? "Windchill page online · verification pending" : "Windchill not connected";
    }
    indicator.classList.toggle("connected", Boolean(verified));
    indicator.classList.toggle("pending", Boolean(connected && !verified));
    indicator.title = acquisition.verified_at
      ? `${status.windchill_url} · Last successful read-only WRS verification: ${acquisition.verified_at}`
      : oauth ? acquisition.connection_error || "Sign in from this chat page to enable backend OAuth reads."
        : connected ? "The page bridge is online; WRS authentication is not yet verified. It will be checked when you ask for Windchill data." : "No signed-in Windchill page is connected.";
  }
  $("#oauth-logout").addEventListener("click", async () => {
    try {
      await api("/api/oauth/logout", {});
      window.location.reload();
    } catch (error) { notice(error.message, true); }
  });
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
        version_source: "Only the latest two letter revisions are compared; document contents are retrieved on demand.",
        relationship_source: "Structure API reads direct upstream or downstream relations for any visible document, one layer per query."
      }
    };
    documents = [...Object.values(data.parents), ...data.children];
    documentsById = new Map(documents.map(doc => [doc.id, doc]));
    const pair = data.parents.old && data.parents.new
      ? `${versionLabel(data.parents.old)} → ${versionLabel(data.parents.new)}`
      : snapshot ? `${documents.length} retrieved sources` : "Ask naturally · retrieve sources on demand";
    const root = data.parents.new?.provenance?.number ||
      (documents.length === 1 ? documents[0].provenance?.number : "") || "Windchill documents";
    $("#case-number").textContent = root;
    $("#case-versions").textContent = pair;
    $("#source-context-title").textContent = `${root} · ${pair}`;
    $("#source-context-count").textContent = "Query any document's API relations; follow a node to explore another layer. Word, Excel and PDF files are retrieved on demand.";
    $("#scope-count").textContent = documents.length ? `${documents.length} source files` : "Sources on demand";
    $("#source-count").textContent = status.chat_acquisition ? libraryFiles.length : documents.length;
    $("#sources-ready").textContent = documents.length ? "Sources ready" : "WRS chat";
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
        $("#model-name").textContent = `${status.model} · ${status.retrieval_mode === "hybrid" ? "hybrid configured (lazy)" : "lexical retrieval"}`;
        $("#model-dot").className = "status-dot ready";
        $("#model-setup-note").hidden = true;
        if (status.error || status.retrieval_error) notice(status.error || status.retrieval_error, true);
        $("#question").placeholder = "Ask about any document, upstream/downstream relations, or follow up…";
        const starters = document.querySelectorAll(".starter");
        for (const [index, prompt] of ["How many direct downstream files does ST1126-2 have?", "What are QPR00029's direct downstream documents?"].entries()) {
          starters[index].dataset.prompt = prompt;
          starters[index].querySelector("strong").textContent = prompt;
          starters[index].querySelector("span:not(.starter-icon):not(.starter-arrow)").textContent = index ? "Explore another document, then ask about its upstream or next layer." : "Get the API count, then ask for the list or a specific file.";
        }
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
      const historicalFixtures = data.source_mode === "historical_test_fixtures";
      $("#sources-ready").textContent = historicalFixtures ? "Historical test fixtures" : "Original files ready";
      if (historicalFixtures) notice("Local demo uses historical test snapshots for missing original documents; this is not a live Windchill analysis.");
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
