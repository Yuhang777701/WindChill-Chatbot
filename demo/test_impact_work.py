from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import compare
from chat import ChatService, EvidenceIndex
from documents import extract
from impact_work import ImpactPolicy, context
from llm import ChatError, ModelClient, ModelConfig, normalize_copilot_answer
from test_chat import sample_case, sample_document
from test_format_support import xls_bytes


def checked_answer(bundle: dict, history=None, question: str = "") -> dict:
    """Synthetic M365 Copilot impact response helper."""
    del history, question
    impact_ctx = bundle.get("impact_context") or {}
    docs = impact_ctx.get("downstream_documents") or []
    rows = "\n".join(
        f"| {d['document']} | Medium | Requires alignment with updated parent rule | Review specification |"
        for d in docs
    )
    md = (
        "### Executive Summary\n\n"
        "The parent revision tightens temporary deviation limits, affecting downstream procedures.\n\n"
        "| Document | Impact Level | Summary of Impact | Recommended Action |\n"
        "|---|---|---|---|\n"
        f"{rows}"
    )
    return normalize_copilot_answer({
        "title": "Downstream Impact Assessment",
        "markdown": md,
        "follow_up_questions": ["Summarize changes in ST1126-2"],
    })


class CopilotImpactTests(unittest.TestCase):
    def setUp(self):
        self.data = sample_case()
        self.index = EvidenceIndex(self.data)

    def test_substantive_changes_exclude_cover_furniture_and_editorial_noise(self):
        for side, rev in (("old", "AC.4"), ("new", "AD.9")):
            self.data["parents"][side]["blocks"].insert(
                0,
                {
                    "id": "P0000",
                    "style": "BodyText",
                    "location": "Header",
                    "text": f"No Describing Parts Printed on: 01 Jan 2025; Released (Prod Rel); {rev}; SEAGATE INTERNAL",
                },
            )
        self.data["changes"] = compare(self.data["parents"]["old"], self.data["parents"]["new"], generic=True)
        bundle = context(self.index, self.data["changes"], self.data["children"], "What is the impact?")
        ic = bundle["impact_context"]
        self.assertGreaterEqual(ic["substantive_change_count"], 1)
        self.assertGreaterEqual(ic["minor_editorial_or_admin_count"], 1)
        for card in ic["parent_changes"]:
            self.assertNotIn("Printed on:", card["after"])

    def test_body_clauses_prioritized_over_revision_history(self):
        child = self.data["children"][0]
        child["blocks"] = [
            {"id": "P0001", "style": "BodyText", "location": "Body", "text": "Revision history: temporary deviations updated."},
            {"id": "P0002", "style": "BodyText", "location": "Body", "text": "Operative rule: temporary deviations shall not exceed 60 days."},
        ]
        bundle = context(
            EvidenceIndex(self.data),
            self.data["changes"],
            [child],
            "temporary deviations",
            ImpactPolicy(excerpts_per_child=1, neighbor_radius=0, max_blocks_per_child=1),
        )
        excerpts = bundle["impact_context"]["downstream_documents"][0]["excerpts"]
        self.assertEqual(len(excerpts), 1)
        self.assertIn("Operative rule", excerpts[0]["text"])

    def test_single_pass_impact_generation_for_standard_downstream_tree(self):
        # <= 8 downstream documents executes in ONE single LLM call with zero paragraph citations.
        children = [
            sample_document(f"DOC{i}_A", "child", "Temporary deviations follow parent limits.")
            for i in range(1, 8)
        ]
        self.data["children"] = children
        client = ModelClient(ModelConfig("synthetic-key"))
        calls = []

        def fake_completion(messages, schema, name, limit, timeout, **kwargs):
            calls.append(name)
            return {
                "title": "Downstream Impact Summary",
                "markdown": "### Executive Summary\n\nSeven downstream documents were reviewed against **ST1126-2 AD**.",
                "follow_up_questions": ["Which documents have high impact?"],
            }

        with tempfile.TemporaryDirectory() as root, patch.object(client, "_completion", side_effect=fake_completion):
            service = ChatService(self.data, Path(root), client)
            service.impact_policy = ImpactPolicy()
            session = service.store.create()
            turn = service.ask(session["id"], "What is the impact on all 7 downstream documents?", mode="impact_analysis")["turns"][-1]

        self.assertEqual(turn["status"], "complete")
        self.assertEqual(calls, ["copilot_impact_single"])
        self.assertNotIn(":P0", turn["answer"]["markdown"])
        self.assertEqual(len(turn["answer"]["referenced_documents"]), 9)  # 2 parents + 7 children

    def test_parallel_map_reduce_for_large_downstream_set_streams_progress(self):
        children = [
            sample_document(f"DOC{i:02d}_A", "child", "Temporary deviations follow ST1126-2 limits.")
            for i in range(1, 13)
        ]
        self.data["children"] = children
        client = ModelClient(ModelConfig("synthetic-key", parallel_batches=4))
        lock = threading.Lock()
        in_flight = 0
        peak = 0
        progress_events = []

        def fake_completion(messages, schema, name, limit, timeout, **kwargs):
            nonlocal in_flight, peak
            if name == "copilot_impact_chunk":
                with lock:
                    in_flight += 1
                    peak = max(peak, in_flight)
                try:
                    time.sleep(0.04)
                    return {
                        "assessments": [
                            {
                                "document": "DOC A",
                                "impact_level": "Medium",
                                "key_impact": "Deviation window changed from 60 to 30 days.",
                                "recommended_action": "Update local deviation limit.",
                            }
                        ]
                    }
                finally:
                    with lock:
                        in_flight -= 1
            return {
                "title": "Large-Tree Downstream Impact",
                "markdown": "### Executive Summary\n\nReviewed all 12 downstream documents.",
                "follow_up_questions": [],
            }

        with tempfile.TemporaryDirectory() as root, patch.object(client, "_completion", side_effect=fake_completion):
            service = ChatService(self.data, Path(root), client)
            service.impact_policy = ImpactPolicy(single_pass_max_children=8, children_per_chunk=4)
            service.on_batch = lambda batch, snap: progress_events.append((batch, snap))
            session = service.store.create()
            turn = service.ask(session["id"], "Assess impact on all 12 downstream documents.", mode="impact_analysis")["turns"][-1]

        self.assertEqual(turn["status"], "complete")
        self.assertGreater(peak, 1, "chunk assessments should execute concurrently")
        self.assertEqual(len(progress_events), 4)  # 3 parallel chunks + 1 final synthesis

    def test_legacy_xls_and_unavailable_children_are_handled_gracefully(self):
        with tempfile.TemporaryDirectory() as root:
            xls_path = Path(root) / "D100_A.1.xls"
            xls_path.write_bytes(xls_bytes())
            xls_child = extract(xls_path, "child")
        xls_child["provenance"] = {"origin": "local", "number": "D100", "version": "A.1", "sha256": xls_child["sha256"]}
        bundle = context(
            self.index,
            self.data["changes"],
            [xls_child],
            "impact",
            missing_targets=[{"number": "D999", "version": "B.2", "reason": "Download returned HTTP 500."}],
        )
        statuses = {d["document"]: d["status"] for d in bundle["impact_context"]["downstream_documents"]}
        self.assertEqual(statuses["D100 A.1"], "ready")
        self.assertEqual(statuses["D999 B.2"], "unavailable")

    def test_cross_origin_documents_are_rejected(self):
        bad_child = sample_document("FOREIGN_A", "child", "Text")
        bad_child["provenance"]["origin"] = "https://other.example/Windchill"
        with self.assertRaises(ChatError):
            context(self.index, self.data["changes"], [bad_child], "impact")

    def test_windchill_watermarks_and_running_headers_are_stripped_from_diffs(self):
        from vision_pdf import strip_windchill_furniture

        raw_old = (
            "Page 26 of 41 Process Number: 81457273 MANUFACTURING PROCESS "
            "Process Title: SLIDER PHOTO INSPECTION Revision: AA\n"
            "All printed copies are UNCONTROLLED Seagate Internal\n"
            "No Describing Parts Printed on: 14 Jul 2026 at 12:02 GMT+08:00; Released (Prod Rel); AA.4; 81457273"
        )
        raw_new = (
            "Page 28 of 43 Process Number: 81457273 MANUFACTURING PROCESS "
            "Process Title: SLIDER PHOTO INSPECTION Revision: AB\n"
            "All printed copies are UNCONTROLLED Seagate General Information\n"
            "No Describing Parts Printed on: 09 Nov 2026 at 16:03 GMT+08:00; Released (Prod Rel); AB.2; 81457273"
        )
        self.assertEqual(strip_windchill_furniture(raw_old, page_number=26), "")
        self.assertEqual(strip_windchill_furniture(raw_new, page_number=28), "")

    def test_multimodal_flowchart_pdf_page_is_rendered_and_attached_as_image_url(self):
        import io
        import json
        from urllib.error import HTTPError
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

        # Build a synthetic PDF with a watermark-only text layer + a 600x600 diagram XObject image
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        img = DecodedStreamObject()
        img.set_data(b"\xe0" * (600 * 600))
        img.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(600),
            NameObject("/Height"): NumberObject(600),
            NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            NameObject("/XObject"): DictionaryObject({NameObject("/Im1"): img}),
        })
        stamp = "All printed copies are UNCONTROLLED No Describing Parts Printed on: 24 Aug 2026 at 16:20 GMT+08:00"
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 10 Tf 36 36 Td ({stamp}) Tj ET q 400 0 0 400 100 200 cm /Im1 Do Q".encode("ascii"))
        page[NameObject("/Contents")] = stream
        buf = io.BytesIO()
        writer.write(buf)

        with tempfile.TemporaryDirectory() as root:
            pdf_path = Path(root) / "D2000004040_B.5.pdf"
            pdf_path.write_bytes(buf.getvalue())
            pdf_child = extract(pdf_path, "child")
            pdf_child["provenance"] = {"origin": "local", "number": "D2000004040", "version": "B.5", "sha256": pdf_child["sha256"]}
            self.data["children"] = [pdf_child]

            client = ModelClient(ModelConfig(
                "synthetic-key",
                provider="openai",
                base_url="https://example.invalid/v1",
                model="azure/gpt-6-luna",
            ))
            sent_payloads = []
            reply = json.dumps({
                "title": "Impact",
                "markdown": "### High Impact\n- **D2000004040 B.5**: >15 sliders conflicts with >=5 rework.",
                "follow_up_questions": [],
            }).encode("utf-8")

            def fake_open(req, timeout=None):
                body = json.loads(req.data)
                sent_payloads.append(body)
                # First call succeeds with multimodal image_url array
                return io.BytesIO(b'{"choices":[{"finish_reason":"stop","message":{"content":' + json.dumps(reply.decode()) .encode() + b"}}]}")

            with patch("llm.build_opener") as opener:
                opener.return_value.open.side_effect = fake_open
                service = ChatService(self.data, Path(root) / "sessions", client)
                service.impact_policy = ImpactPolicy()
                service.summary_file_resolver = lambda _doc: pdf_path
                session = service.store.create()
                turn = service.ask(session["id"], "What is the impact?", mode="impact_analysis")["turns"][-1]

            self.assertEqual(turn["status"], "complete")
            user_msg_content = sent_payloads[0]["messages"][1]["content"]
            self.assertIsInstance(user_msg_content, list)
            self.assertTrue(any(part.get("type") == "image_url" for part in user_msg_content))

            # Verify automatic graceful fallback if a text-only endpoint rejects image_url with HTTP 400
            fallback_calls = []

            def reject_images_then_accept(req, timeout=None):
                body = json.loads(req.data)
                fallback_calls.append(body["messages"][1]["content"])
                if isinstance(body["messages"][1]["content"], list):
                    raise HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b'{"error":{"message":"image_url not supported"}}'))
                return io.BytesIO(b'{"choices":[{"finish_reason":"stop","message":{"content":' + json.dumps(reply.decode()).encode() + b"}}]}")

            with patch("llm.build_opener") as opener:
                opener.return_value.open.side_effect = reject_images_then_accept
                session2 = service.store.create()
                turn2 = service.ask(session2["id"], "What is the impact?", mode="impact_analysis")["turns"][-1]
            self.assertEqual(turn2["status"], "complete")
            self.assertIsInstance(fallback_calls[0], list)
            self.assertIsInstance(fallback_calls[1], str)


if __name__ == "__main__":
    unittest.main()
