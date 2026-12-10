from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import compare
from chat import (
    ChatService,
    EvidenceIndex,
    SessionStore,
    build_referenced_documents,
    response_language,
    validate_answer,
    validate_plan,
)
from llm import (
    COPILOT_SCHEMA,
    ChatError,
    ModelClient,
    ModelConfig,
    normalize_copilot_answer,
    strip_anchor_tokens,
)


def sample_document(doc_id: str, role: str, text: str) -> dict:
    num, _, ver = doc_id.rpartition("_")
    return {
        "id": doc_id,
        "filename": f"{doc_id}.docx",
        "role": role,
        "sha256": "a" * 64,
        "bytes": 1024,
        "text_length": len(text),
        "warnings": [],
        "provenance": {"origin": "local", "number": num or doc_id, "version": ver or "A.1", "sha256": "a" * 64},
        "blocks": [
            {"id": "P0001", "style": "Heading1", "location": "Body", "text": "Purpose and Scope"},
            {"id": "P0002", "style": "BodyText", "location": "Body", "text": text},
            {"id": "P0003", "style": "BodyText", "location": "Body", "text": "Exceptions require engineering review."},
        ],
    }


def sample_case() -> dict:
    old_p = sample_document("ST1126-2_AC", "parent_old", "Temporary deviations expire after 60 calendar days.")
    new_p = sample_document("ST1126-2_AD", "parent_new", "Temporary deviations expire after 30 calendar days.")
    child1 = sample_document("CC0302_AE", "child", "Process deviations follow ST1126-2 temporary deviation limits.")
    child2 = sample_document("QPR00029_M", "child", "Quality records shall be retained for 365 days.")
    return {
        "case_id": "1" * 20,
        "parents": {"old": old_p, "new": new_p},
        "children": [child1, child2],
        "changes": compare(old_p, new_p, generic=True),
        "pairs": [],
        "missing_references": [],
        "scenario": {"version_source": "Test", "relationship_source": "Test"},
    }


def answer_for(context: dict, history=None, question: str = "", *, model_response: bool = False) -> dict:
    """Synthetic M365 Copilot answer builder for unit tests across the workspace."""
    del history, model_response
    tool = context.get("tool_result")
    if isinstance(tool, dict):
        op = tool.get("operation", "query")
        res = tool.get("result") or {}
        lines = [f"### Windchill {op.replace('_', ' ').title()}"]
        if res.get("same_major_as_previous_check"):
            lines.append("No new major revision since the previous check (没有新增大版本).")
        if "direct_child_count" in res:
            direction = res.get("direction", "downstream")
            lines.append(
                f"**{res.get('root', '')} {res.get('root_version', '')}** has "
                f"**{res['direct_child_count']}** direct {direction} document(s) "
                f"(直接{'下游' if direction == 'downstream' else '上游'}数量：{res['direct_child_count']})."
            )
            for child in res.get("children", []):
                lines.append(f"- **{child.get('number')} · {child.get('version')}**")
        if "latest_version" in res:
            old_part = f"{res['previous_major']} → " if res.get("previous_major") else ""
            lines.append(
                f"**{res.get('number', '')}** latest major revision: {old_part}**{res.get('latest_major')}** "
                f"({res.get('latest_version')}, state: {res.get('latest_state')})."
            )
        for rec in res.get("records", []):
            lines.append(f"- **{rec.get('number')} {rec.get('version')}** — {rec.get('name', '')} ({rec.get('state', '')})")
        if "progress" in res:
            prog = res["progress"]
            lines.append(
                f"Task {res.get('status', 'complete')}: {prog.get('succeeded', 0)}/{prog.get('total', 0)} succeeded, "
                f"{prog.get('failed', 0)} failed, {prog.get('pending', 0)} pending."
            )
        md = "\n".join(lines)
        return normalize_copilot_answer({
            "title": f"Windchill {op}",
            "markdown": md,
            "follow_up_questions": ["Show downstream documents"],
        })

    mode = context.get("mode", "document_qa")
    doc_names = [d.get("filename") or d.get("id", "") for d in context.get("retrieved_documents", [])]
    scope_line = f"Reviewed: {', '.join(doc_names)}." if doc_names else "Ready to help with your Windchill documents."
    md = f"### Copilot Summary ({mode})\n\n{scope_line}\n\n- Key takeaway for: {question or 'requested analysis'}."
    return normalize_copilot_answer({
        "title": "Copilot Analysis",
        "markdown": md,
        "follow_up_questions": ["Summarize key differences", "Assess downstream impact"],
    })


def mock_model_client() -> MagicMock:
    client = MagicMock(spec=ModelClient)
    client.config = ModelConfig("synthetic-test-only", model="synthetic-copilot")
    client.on_batch = None
    client.supports_file_summary.return_value = False
    client.complete.side_effect = answer_for
    return client


class CopilotChatTests(unittest.TestCase):
    def setUp(self):
        self.data = sample_case()

    def test_strip_anchor_tokens_removes_paragraph_and_chg_anchors(self):
        raw = "ST1126-2 AD shortens the limit to 30 days (ST1126-2_AD:P0002) [CHG-01] and affects CC0302_AE:P0014."
        cleaned = strip_anchor_tokens(raw)
        self.assertNotIn(":P0002", cleaned)
        self.assertNotIn(":P0014", cleaned)
        self.assertNotIn("[CHG-01]", cleaned)
        self.assertIn("ST1126-2 AD shortens the limit to 30 days", cleaned)

    def test_copilot_answer_schema_has_no_citation_arrays(self):
        self.assertEqual(set(COPILOT_SCHEMA["properties"]), {"title", "markdown", "follow_up_questions"})
        ans = normalize_copilot_answer({
            "title": "Downstream Impact",
            "markdown": "### Executive Summary\n\n**CC0302 AE** requires alignment (CC0302_AE:P0002).",
            "follow_up_questions": ["What changed in ST1126-2 AD?"],
        })
        validate_answer(ans)
        self.assertNotIn("CC0302_AE:P0002", ans["markdown"])
        self.assertEqual(ans["summary"], ans["markdown"])
        self.assertNotIn("citations", ans)

    def test_chat_service_answers_qa_comparison_and_impact_with_document_chips(self):
        with tempfile.TemporaryDirectory() as root:
            client = mock_model_client()
            service = ChatService(self.data, Path(root), client)
            session = service.store.create()

            for mode, prompt in (
                ("document_qa", "What are the temporary deviation limits?"),
                ("change_summary", "What changed between AC and AD?"),
                ("impact_analysis", "How do the changes affect downstream documents?"),
            ):
                res = service.ask(session["id"], prompt, mode=mode)
                turn = res["turns"][-1]
                self.assertEqual(turn["status"], "complete")
                self.assertEqual(turn["mode"], mode)
                self.assertTrue(turn["answer"]["markdown"])
                self.assertTrue(turn["answer"]["referenced_documents"])
                self.assertTrue(all("label" in ref for ref in turn["answer"]["referenced_documents"]))

    def test_greeting_skips_document_retrieval(self):
        idx = EvidenceIndex(self.data)
        ctx = idx.context("Hello!")
        self.assertEqual(ctx["mode"], "conversation")
        self.assertEqual(ctx["sources"], [])
        self.assertEqual(build_referenced_documents(ctx, self.data), [])

    def test_router_plan_validation_enforces_scope_safety(self):
        valid = {
            "mode": "impact_analysis",
            "document_ids": ["CC0302_AE"],
            "change_ids": [],
            "query": "Assess impact on CC0302",
            "clarification": "",
        }
        validate_plan(valid, self.data)
        bad_parent_as_child = {**valid, "document_ids": ["ST1126-2_AD"]}
        with self.assertRaises(ChatError):
            validate_plan(bad_parent_as_child, self.data)

    def test_session_store_crud_and_language_detection(self):
        self.assertEqual(response_language("有什么影响？"), "Chinese")
        self.assertEqual(response_language("What is the impact?"), "English")
        with tempfile.TemporaryDirectory() as root:
            store = SessionStore(Path(root), self.data["case_id"])
            created = store.create()
            self.assertEqual(len(store.list()), 1)
            loaded = store.load(created["id"])
            self.assertEqual(loaded["id"], created["id"])
            store.delete(created["id"])
            self.assertEqual(store.list(), [])

    def test_model_config_rejects_missing_or_placeholder_keys(self):
        with tempfile.TemporaryDirectory() as root:
            env = Path(root) / ".env"
            env.write_text("MODEL_PROVIDER=openai\nOPENAI_API_KEY=your-key-here\n", encoding="utf-8")
            with patch.dict("os.environ", {}, clear=True), self.assertRaises(ChatError):
                ModelConfig.load(env)


if __name__ == "__main__":
    unittest.main()
