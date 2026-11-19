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
runInNewContext(app.replace(boot, "  globalThis.renderAnswer = renderAnswer;"), sandbox);

function impactTurn() {
  return {
    id: "impact", snapshot_id: "exact-versions", mode: "impact_analysis",
    sources: [{id: "src", document_id: "CHILD_B.1", filename: "Child.docx", anchor: "P01", location: "paragraph 1"}],
    impact_work: {
      requested_pairs: 3,
      parent_changes: [
        {id: "CHG-11", title: "Duration exception"},
        {id: "CHG-15", title: "End-date calculation"},
        {id: "CHG-16", title: "ECR to ECN"},
        {id: "CHG-17", title: "ECR to ECN"},
        {id: "CHG-99", title: "Internal inventory only"}
      ],
      pairs: [
        {change_id: "CHG-11", status: "checked", document_id: "REVIEW_A.1"},
        {change_id: "CHG-11", status: "pending", document_id: "ANOTHER_A.1"},
        {change_id: "CHG-15", status: "pending", document_id: "CHILD_B.1"},
        {change_id: "CHG-16", status: "pending", document_id: "CHILD_B.1"},
        {change_id: "CHG-17", status: "pending", document_id: "CHILD_B.1"},
        {change_id: "CHG-11", status: "reference_only", document_id: "CHILD_B.1"},
        {change_id: "CHG-11", status: "missing_content", document_id: "UNAVAILABLE:OTHER:C.2"}
      ]
    },
    revision_changes: [{}],
    answer: {
      title: "Impact report", summary: "Of seven ready downstream pairs...", citations: ["src"],
      parent_changes: [{change_id: "CHG-11", summary: "Duration exception", citations: ["src"]}],
      documents: [{
        document_id: "CHILD_B.1", assessment: "insufficient_evidence",
        overview: "Review the original clause.", relevant_areas: [], potential_impacts: [],
        conclusion: "Evidence insufficient.", citations: ["src"]
      }],
      limitations: ["Referenced work instruction REF-123 was not supplied.", "No OCR or diagram analysis."],
      recommended_actions: [{text: "Verify the applicability of the duration exception.", citations: ["src"]}],
      follow_up_questions: []
    }
  };
}

test("impact report leads with scope, lists distinct outstanding themes and retains notes and verification actions", () => {
  const turn = impactTurn();
  turn.answer.documents.push({
    ...turn.answer.documents[0], document_id: "REVIEW_A.1", assessment: "review_required",
    conclusion: "Confirm applicability before proposing a change."
  });
  const html = sandbox.renderAnswer(turn);
  assert.match(html, /Partial downstream assessment[\s\S]*Parent changes considered in this assessment[\s\S]*CHG-11[\s\S]*Not yet assessed downstream:<\/strong> End-date calculation; ECR to ECN\.[\s\S]*Further downstream checks needed:<\/strong> Duration exception\./);
  assert.match(html, /Downstream impact by document[\s\S]*REVIEW A\.1[\s\S]*Finding to verify[\s\S]*<\/details>[\s\S]*Recommended checks and next steps/);
  assert.doesNotMatch(html, /REVIEW A\.1[\s\S]*finding to verify[\s\S]*Confirm applicability before proposing|everything must appear inside the details|potential dependency, not a direct conflict/);
  assert.match(html, /<details class="comparison-secondary"><summary>Original assessment summary<\/summary><p>Of seven ready downstream pairs/);
  assert.match(html, /Important notes[\s\S]*REF-123[\s\S]*No OCR or diagram analysis\./);
  assert.match(html, /Recommended checks and next steps[\s\S]*Verify the applicability[\s\S]*The reviewed excerpts were not enough to establish the impact for CHILD B\.1[\s\S]*Obtain the original downstream versions for OTHER C\.2/);
  assert.doesNotMatch(html, /Use the separate revision comparison to identify the remaining changes[\s\S]*current operative clauses/);
  assert.match(html, /data-source="CHILD_B.1" data-snapshot="exact-versions" data-anchor="P01"/);
  assert.match(html, /<details class="impact-document">[\s\S]*>REVIEW A\.1<[\s\S]*>Finding to verify<[\s\S]*>CHILD B\.1<[\s\S]*>Insufficient evidence</);
  assert.doesNotMatch(html, /Impact on|Impact coverage|Full parent change inventory|Continue pending impact checks|Internal inventory only|UNAVAILABLE:|actual text changes/);
});

test("impact reuses every key change for the same ordered versions and keeps comparison citations on their snapshot", () => {
  const turn = impactTurn();
  const old = {origin: "windchill-dev", number: "PARENT", version: "A.1", sha256: "old"};
  const current = {...old, version: "B.1", sha256: "new"};
  turn.impact_work.source_identities = {"PARENT_A.1": old, "PARENT_B.1": current};
  const comparison = {
    status: "complete", mode: "change_summary", snapshot_id: "comparison-snapshot",
    sources: [{...turn.sources[0], document_id: "PARENT_A.1", anchor: "P42"}],
    comparison: {old: {provenance: old}, new: {provenance: current}},
    answer: {change_groups: [
      {kind: "substantive", title: "First key change", after: "First new rule", citations: ["src"]},
      {kind: "substantive", title: "Second key change", after: "Second new rule", citations: ["src"]},
      {kind: "administrative", title: "Not a key change", after: "", citations: []}
    ]}
  };
  const wrongHash = {...comparison, comparison: {...comparison.comparison, new: {provenance: {...current, sha256: "other"}}},
    answer: {change_groups: [{kind: "substantive", title: "Wrong hash", after: "Wrong", citations: []}]}};
  const html = sandbox.renderAnswer(turn, [comparison, wrongHash]);
  assert.match(html, /Parent document key changes[\s\S]*First key change[\s\S]*Second key change[\s\S]*Downstream impact by document[\s\S]*CHILD B\.1[\s\S]*Recommended checks and next steps/);
  assert.match(html, /data-source="PARENT_A.1" data-snapshot="comparison-snapshot" data-anchor="P42"/);
  assert.match(html, /data-source="CHILD_B.1" data-snapshot="exact-versions" data-anchor="P01"/);
  assert.doesNotMatch(html, /Not a key change|Wrong hash/);
  const reversed = {...comparison, comparison: {old: comparison.comparison.new, new: comparison.comparison.old}};
  const differentOrigin = {...comparison, comparison: {old: {provenance: {...old, origin: "prod"}}, new: {provenance: {...current, origin: "prod"}}}};
  const fallback = sandbox.renderAnswer(turn, [wrongHash, reversed, differentOrigin]);
  assert.match(fallback, /No matching saved version comparison/);
  assert.doesNotMatch(fallback, /First key change|Wrong hash/);
});

test("a child with only pending work gets a visible not-assessed conclusion", () => {
  const turn = impactTurn();
  turn.impact_work.pairs = [{status: "pending", change_id: "CHG-11", document_id: "CHILD_B.1"}];
  assert.match(sandbox.renderAnswer(turn), /CHILD B\.1[\s\S]*Not yet assessed[\s\S]*Downstream checks for this document have not been completed/);
});

test("no evidence is not reported as no impact", () => {
  const turn = impactTurn();
  turn.impact_work.pairs = [{status: "no_candidates", document_id: "CHILD_B.1"}];
  const html = sandbox.renderAnswer(turn);
  assert.match(html, /Partial downstream assessment[\s\S]*No downstream conclusion was established/);
});

test("comparison hides partial themes and publishes only synthesized coverage", () => {
  const group = {kind: "substantive", title: "One clear change", after: "After", before: "Before", citations: []};
  const turn = impactTurn();
  turn.mode = "change_summary";
  turn.revision_changes = [];
  turn.answer.change_groups = [group];
  turn.comparison_work = {
    complete: false, computed_changes: 2, model_interpreted_ids: ["CHG-11"],
    pending_ids: ["CHG-12"], can_continue: true,
    batches: [{status: "interpreted", change_ids: ["CHG-11"], answer: {change_groups: [group]}}]
  };
  const html = sandbox.renderAnswer(turn);
  assert.match(html, /Full comparison not ready[\s\S]*1 substantive differences interpreted/);
  assert.match(html, /data-continue-turn="impact"/);
  assert.doesNotMatch(html, /One clear change|Impact report|Export answer/);
  turn.comparison_work.pending_ids = [];
  turn.comparison_work.model_interpreted_ids.push("CHG-12");
  turn.comparison_work.synthesis = {status: "pending"};
  assert.match(sandbox.renderAnswer(turn), /Final cross-batch synthesis is pending/);
  assert.doesNotMatch(sandbox.renderAnswer(turn), /One clear change/);
  turn.comparison_work.complete = true;
  assert.match(sandbox.renderAnswer(turn), /One clear change/);
});

test("comparison keeps long citation lists behind the before/after evidence toggle", () => {
  const turn = impactTurn();
  turn.mode = "change_summary";
  turn.revision_changes = [];
  turn.sources[0].role = "parent_new";
  turn.answer.change_groups = [
    {kind: "substantive", title: "Rework limits", before: "Prior rule", after: "New rule", citations: ["src"]}
  ];
  const html = sandbox.renderAnswer(turn);
  assert.match(html, /<p class="comparison-explanation">New rule<\/p><details[^>]*><summary>Before and after · source evidence<\/summary>/);
  assert.match(html, /After<\/h4>[\s\S]*data-snapshot="exact-versions" data-anchor="P01"/);
});

test("failed interpretation and synthesis remain visible without leaking themes", () => {
  const turn = impactTurn();
  turn.mode = "change_summary";
  turn.revision_changes = [];
  turn.answer.change_groups = [];
  const failed = {status: "failed", change_ids: ["CHG-01"], error_detail: "Invalid coverage."};
  turn.comparison_work = {complete: false, model_interpreted_ids: [], pending_ids: ["CHG-01"],
    can_continue: false, batches: [failed], synthesis: {status: "pending"}};
  let html = sandbox.renderAnswer(turn);
  assert.match(html, /Full comparison not ready[\s\S]*CHG-01: Invalid coverage/);
  assert.doesNotMatch(html, /Interpret next pending batch|Export answer/);
  turn.comparison_work.model_interpreted_ids = ["CHG-02", "CHG-03"];
  turn.comparison_work.pending_ids = [];
  turn.comparison_work.synthesis = {status: "failed", error_detail: "Missing change ID."};
  html = sandbox.renderAnswer(turn);
  assert.match(html, /2 substantive differences interpreted[\s\S]*Missing change ID/);
  assert.doesNotMatch(html, /Earlier verified change|Later verified change/);
});

test("legacy impact answers retain notes without inventing checks from an absent ledger", () => {
  const turn = impactTurn();
  delete turn.impact_work;
  const html = sandbox.renderAnswer(turn);
  assert.match(html, /Important notes[\s\S]*REF-123/);
  assert.doesNotMatch(html, /Some downstream checks were not completed|Obtain the original downstream versions/);
});

test("non-impact answers retain their original presentation", () => {
  const turn = impactTurn();
  turn.mode = "document_qa";
  turn.revision_changes = [];
  const html = sandbox.renderAnswer(turn);
  assert.match(html, /Key parent changes[\s\S]*<details class="impact-document" open>[\s\S]*Recommended next steps[\s\S]*Important notes/);
  assert.doesNotMatch(html, /Some downstream checks were not completed|Recommended checks and next steps/);
});
