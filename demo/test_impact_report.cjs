"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const {test} = require("node:test");

const app = readFileSync(join(__dirname, "web", "app.js"), "utf8");
const boot = /^  initialize\(\);$/m;
assert.match(app, boot);
const eventTarget = {addEventListener() {}};
const sandbox = {document: {...eventTarget, querySelector: () => eventTarget}, setInterval() {}};
runInNewContext(
  app.replace(boot, "  globalThis.renderAnswer = renderAnswer; globalThis.renderMarkdown = renderMarkdown;"),
  sandbox
);

test("renders M365 Copilot Markdown impact answer with table badges, document chips, and zero paragraph citations", () => {
  const turn = {
    id: "turn-1",
    snapshot_id: "snap-1",
    mode: "impact_analysis",
    answer: {
      title: "Downstream Impact of ST1126-2 (AC → AD)",
      markdown: [
        "### Executive Summary",
        "Revision **AD** shortens temporary deviation duration from 60 to 30 days.",
        "",
        "| Document | Impact Level | Summary of Impact | Recommended Action |",
        "|---|---|---|---|",
        "| CC0302 AE.4 | High | References 60-day deviation cap | Update deviation limit to 30 days |",
        "| QPR00029 M.2 | No Direct Impact | Covers record retention only | No change needed |",
        "",
        "### Recommended Next Steps",
        "- Coordinate an update to **CC0302** with the process owner."
      ].join("\n"),
      referenced_documents: [
        {id: "ST1126-2_AD", label: "ST1126-2 AD.9", filename: "ST1126-2_AD.docx", role: "parent_new"},
        {id: "CC0302_AE", label: "CC0302 AE.4", filename: "CC0302_AE.docx", role: "child"}
      ],
      limitations: [],
      follow_up_questions: ["Summarize all changes in ST1126-2 AD"]
    }
  };
  const html = sandbox.renderAnswer(turn);
  assert.match(html, /class="copilot-markdown"/);
  assert.match(html, /class="copilot-table"/);
  assert.match(html, /<span class="copilot-badge high">High<\/span>/);
  assert.match(html, /<span class="copilot-badge none">No Direct Impact<\/span>/);
  assert.match(html, /class="reference-chip"[^>]*>[\s\S]*ST1126-2 AD\.9/);
  assert.match(html, /class="reference-chip"[^>]*>[\s\S]*CC0302 AE\.4/);
  assert.doesNotMatch(html, /cited paragraphs|class="citation"/);
});

test("escapes untrusted HTML inside Markdown to prevent XSS", () => {
  const html = sandbox.renderMarkdown("Check <script>alert(1)</script> and **bold** text.");
  assert.doesNotMatch(html, /<script>/);
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.match(html, /<strong>bold<\/strong>/);
});
