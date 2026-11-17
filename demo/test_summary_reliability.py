from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from diagnostics import capture
from llm import ChatError, ModelClient, ModelConfig
from summaries import SummaryPolicy, plan_document, run_summary
from test_generation_reliability import company_client, response


def document(number="SYN", text="Body requirements and exceptions apply."):
    return {
        "id": number + "_A.1", "filename": number + "_A.1.docx", "role": "child",
        "sha256": hashlib.sha256(text.encode()).hexdigest(), "extractor_version": "synthetic-1",
        "provenance": {"origin": "https://example.invalid", "number": number, "version": "A.1"},
        "blocks": [{"id": "P0001", "text": text, "location": "Body", "style": ""}],
    }


def reply_for(unit):
    span = unit["spans"][0]
    return {"claims": [{"field": "main", "text": "The supplied body states a requirement.",
                        "quote": span["text"][:20], "source_id": span["source_id"]}], "gaps": []}


class SummaryReliabilityTests(unittest.TestCase):
    def test_exact_reasoning_model_selects_versioned_sufficient_output_reservation(self):
        client = company_client()
        policy = SummaryPolicy.for_client(client)
        legacy = SummaryPolicy()
        self.assertEqual(legacy.version, "summary-v1")
        self.assertEqual(legacy.output_tokens_per_call, 1000)
        self.assertEqual(policy.version, "summary-v2-reasoning")
        self.assertEqual(policy.output_tokens_per_call, 4000)
        self.assertEqual(policy.max_output_tokens, legacy.max_output_tokens)
        self.assertEqual(policy.max_calls, legacy.max_calls)
        self.assertEqual(policy.max_seconds, legacy.max_seconds)
        self.assertEqual(policy.max_input_bytes, legacy.max_input_bytes)
        self.assertEqual(policy.call_timeout, 55)
        self.assertEqual(legacy.call_timeout, 30)

    def test_generic_and_explicit_legacy_policies_preserve_old_limits(self):
        generic = ModelClient(ModelConfig("synthetic", provider="openai", model="azure/gpt-6-luna",
                                         base_url="https://example.invalid"))
        self.assertEqual(SummaryPolicy.for_client(generic), SummaryPolicy())
        doc = document()
        unit = plan_document(doc)["units"][0]
        with patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(unit)))
            report = run_summary([doc], company_client(), "Summarize", policy=SummaryPolicy())["report"]
            payload = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(payload["max_completion_tokens"], 1000)
        self.assertEqual(report["policy"]["version"], "summary-v1")
        self.assertEqual(report["reserved_output_tokens"], 1000)

    def test_new_profile_exact_bytes_match_wire_for_unicode_and_no_hidden_retry(self):
        doc = document(text="中文😀 requirements must preserve the supplied exceptions.")
        client = company_client()
        policy = SummaryPolicy.for_client(client)
        unit = plan_document(doc, policy)["units"][0]
        with capture("summary") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(unit)))
            report = run_summary([doc], client, "总结", language="Chinese")["report"]
            wire = opener.return_value.open.call_args.args[0].data
        outcome = report["documents"][0]
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(report["input_bytes"], len(wire))
        self.assertEqual(outcome["units"][0]["request_bytes"], len(wire))
        self.assertEqual(outcome["units"][0]["input_byte_measurement"], "exact_request_body")
        self.assertEqual(trace.models[0]["request_bytes"], len(wire))
        self.assertEqual(report["generation_http_requests"], 1)
        self.assertNotIn("temperature", json.loads(wire))
        self.assertEqual(opener.return_value.open.call_count, 1)

    def test_length_is_explicit_generation_failure_before_quote_validation(self):
        client = company_client()
        with capture("summary") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response("", finish="length", usage={
                "completion_tokens": 4000, "completion_tokens_details": {"reasoning_tokens": 4000},
            })
            report = run_summary([document()], client, "Summarize")["report"]
        outcome = report["documents"][0]
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["final_claims"], [])
        self.assertEqual(outcome["locally_generated_characters"], 0)
        self.assertGreater(outcome["processed_characters"], 0)
        self.assertEqual(outcome["units"][0]["failure_code"], "output_token_limit")
        self.assertEqual(trace.report()["stages"]["citation_validation"]["status"], "not_executed")
        self.assertEqual(report["generation_http_requests"], 1)

    def test_total_output_budget_remains_bounded_and_unprocessed_documents_pending(self):
        docs = [document("SYN" + str(i)) for i in range(12)]
        client = company_client()
        policy = SummaryPolicy.for_client(client)
        replies = [response(json.dumps(reply_for(plan_document(doc, policy)["units"][0]))) for doc in docs[:8]]
        with patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = replies
            report = run_summary(docs, client, "Summarize all")["report"]
        self.assertEqual(report["reserved_output_tokens"], 32000)
        self.assertEqual(report["generation_http_requests"], 8)
        self.assertEqual([d["status"] for d in report["documents"]], ["complete"] * 8 + ["pending"] * 4)
        self.assertEqual(report["documents"][-1]["reasons"][0], "body_summary_not_established")
        self.assertIn("output_budget", report["documents"][-1]["reasons"])

    def test_actual_http_cap_is_shared_with_route_and_pending_is_resumable(self):
        client = company_client(max_generation_requests=2)
        docs = [document("SYN" + str(i)) for i in range(2)]
        policy = SummaryPolicy.for_client(client)
        units = [plan_document(doc, policy)["units"][0] for doc in docs]
        with capture("run") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = [response(), response(json.dumps(reply_for(units[0])))]
            client._completion([], {}, "question_route", 1200, 30)
            first = run_summary(docs, client, "Summarize")["report"]
            self.assertEqual(opener.return_value.open.call_count, 2)
            self.assertEqual(trace.report()["generation_budget"]["admitted_http_requests"], 2)
        self.assertEqual(first["documents"][1]["status"], "pending")
        self.assertEqual(first["documents"][1]["units"][0]["failure_code"], "generation_request_limit")
        frozen = deepcopy(first)
        with patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(units[1])))
            second = run_summary(docs, client, "Summarize", previous=first)["report"]
        self.assertEqual(first, frozen)
        self.assertEqual(second["generation_http_requests"], 1)
        self.assertTrue(second["documents"][0]["units"][0]["reused"])
        self.assertEqual([d["status"] for d in second["documents"]], ["complete", "complete"])

    def test_changed_adapter_protocol_invalidates_successful_cache(self):
        doc = document()
        client = company_client()
        unit = plan_document(doc, SummaryPolicy.for_client(client))["units"][0]
        with patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(unit)))
            first = run_summary([doc], client, "Summarize")["report"]
        with patch("summaries.SUMMARY_PROTOCOL", "quoted-window-test-next"), patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(unit)))
            second = run_summary([doc], client, "Summarize", previous=first)["report"]
            self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertNotEqual(first["options_key"], second["options_key"])

    def test_failed_or_partial_json_is_not_cached_as_a_success(self):
        doc = document()
        client = company_client()
        unit = plan_document(doc, SummaryPolicy.for_client(client))["units"][0]
        with patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response('{"claims":', finish="length")
            first = run_summary([doc], client, "Summarize")["report"]
        with patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(unit)))
            second = run_summary([doc], client, "Summarize", previous=first)["report"]
        self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertEqual(second["documents"][0]["status"], "complete")

    def test_same_document_windows_resume_only_successful_units(self):
        doc = document(text="A requirement and exception. " * 500)
        client = company_client()
        policy = SummaryPolicy.for_client(client)
        units = plan_document(doc, policy)["units"]
        self.assertEqual(len(units), 2)
        with patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = [response(json.dumps(reply_for(units[0]))), response("", finish="length")]
            first = run_summary([doc], client, "Summarize")["report"]
        with patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(units[1])))
            second = run_summary([doc], client, "Summarize", previous=first)["report"]
        self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertTrue(second["documents"][0]["units"][0]["reused"])
        self.assertEqual(second["documents"][0]["status"], "complete")

    def test_per_call_deadline_keeps_successful_http_metadata_but_no_final_claim(self):
        client = company_client()
        doc = document()
        policy = SummaryPolicy.for_client(client)
        unit = plan_document(doc, policy)["units"][0]
        with patch("llm.time.monotonic", side_effect=[0, 0, 100]), patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(json.dumps(reply_for(unit)))
            report = run_summary([doc], client, "Summarize", clock=lambda: 0)["report"]
        self.assertEqual(report["documents"][0]["status"], "pending")
        self.assertEqual(report["documents"][0]["units"][0]["failure_code"], "generation_deadline")
        self.assertEqual(report["documents"][0]["final_claims"], [])

    def test_injected_failure_code_cannot_smuggle_raw_error_into_summary(self):
        class Fake:
            def summarize_window(self, *args):
                raise ChatError("PRIVATE-ERROR", code="PRIVATE-ERROR")

        report = run_summary([document()], Fake(), "Summarize")["report"]
        self.assertNotIn("PRIVATE-ERROR", json.dumps(report))
        self.assertEqual(report["documents"][0]["units"][0]["failure_code"], "generation_failed")


if __name__ == "__main__":
    unittest.main()
