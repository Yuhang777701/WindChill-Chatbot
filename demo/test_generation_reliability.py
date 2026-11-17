import io
import json
import os
from contextvars import ContextVar
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from diagnostics import CURRENT, GENERATION, capture, generation_run, task_run
from llm import ChatError, ModelClient, ModelConfig


SECRET = "PRIVATE-CONTENT-AND-CREDENTIAL"
GATEWAY = "https://models.agents.seagate.com"


def response(content="{}", *, finish="stop", usage=None, **message):
    result = {"choices": [{"finish_reason": finish, "message": {"content": content, **message}}]}
    if usage is not None:
        result["usage"] = usage
    return io.BytesIO(json.dumps(result, ensure_ascii=False).encode())


def temperature_error():
    return HTTPError("https://example.invalid", 400, SECRET, {}, io.BytesIO(json.dumps({
        "error": {"message": "Unsupported value: 'temperature'. Only the default (1) value is supported."},
    }).encode()))


def company_client(**overrides):
    return ModelClient(ModelConfig(SECRET, **{
        "provider": "openai", "base_url": GATEWAY, "model": "azure/gpt-6-luna", **overrides,
    }))


class GenerationReliabilityTests(unittest.TestCase):
    def test_wrs_routing_prompt_prioritizes_whole_document_intent_over_output_categories(self):
        question = "请完整总结 FMITW015 D.6 的正文，分别说明 Purpose、Scope、Procedure，区分修订记录，并引用原文。"
        selective = "FMITW015 D.6 的 Scope 是什么？"
        client = company_client()
        for requested, returned_mode in ((question, "document_summary"), (selective, "document_qa")):
            routed = {"mode": returned_mode, "selections": [{"number": "FMITW015", "version": "D.6"}]}
            with self.subTest(question=requested), patch.object(client, "_completion", return_value=routed) as completion:
                self.assertIs(client.plan(requested, {"wrs_scope": True}, []), routed)
            messages = completion.call_args.args[0]
            prompt = messages[0]["content"]
            self.assertIn("Explicit whole-document summary intent takes precedence over requested output categories.", prompt)
            self.assertIn("Choose document_qa for selective-section questions only when there is no whole-document summary intent.", prompt)
            self.assertIn(question + '"\n-> document_summary', prompt)
            self.assertIn(selective + '" -> document_qa', prompt)
            self.assertEqual(json.loads(messages[1]["content"])["question"], requested)

    def test_wrs_routing_remains_model_selected_without_a_keyword_override(self):
        question = "请完整总结 FMITW015 D.6 的正文，分别说明 Purpose、Scope、Procedure。"
        model_selected = {"mode": "clarification", "selections": []}
        client = company_client()
        with patch.object(client, "_completion", return_value=model_selected) as completion:
            self.assertIs(client.plan(question, {"wrs_scope": True}, []), model_selected)
        completion.assert_called_once()

    def test_exact_gateway_model_omits_temperature_without_changing_model(self):
        for kind in ("question_route", "document_comparison", "document_impact"):
            client = company_client()
            with self.subTest(kind=kind), patch("llm.build_opener") as opener:
                opener.return_value.open.return_value = response()
                client._completion([], {}, kind, 1200, 30)
                payload = json.loads(opener.return_value.open.call_args.args[0].data)
                self.assertNotIn("temperature", payload)
                self.assertEqual(payload["model"], "azure/gpt-6-luna")
                self.assertEqual(payload["max_completion_tokens"], 1200)
                self.assertEqual(opener.return_value.open.call_count, 1)

    def test_generic_provider_payload_parity_is_not_globally_changed(self):
        for client in (
            company_client(base_url="https://example.invalid/v1"),
            company_client(model="another-model"),
            company_client(provider="deepseek"),
        ):
            payload = client._completion_payload([{"role": "system", "content": "Synthetic"}], {}, "test", 100)
            self.assertEqual(payload["temperature"], 0.2)

    def test_generic_compatibility_retry_is_preserved_and_counted(self):
        client = company_client(base_url="https://example.invalid")
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = [temperature_error(), response()]
            self.assertEqual(client._completion([], {}, "test", 100, 30), {})
            requests = [json.loads(c.args[0].data) for c in opener.return_value.open.call_args_list]
            self.assertEqual(requests[0]["temperature"], 0.2)
            self.assertNotIn("temperature", requests[1])
            self.assertEqual(trace.report()["generation_budget"]["admitted_http_requests"], 2)

    def test_no_retry_for_temperature_error_when_parameter_was_not_sent(self):
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = temperature_error()
            with self.assertRaises(ChatError):
                company_client()._completion([], {}, "test", 100, 30)
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.assertEqual(trace.models[0]["failure_code"], "http_400")
            self.assertNotIn(SECRET, json.dumps(trace.report()))

    def test_length_keeps_safe_metadata_and_never_accepts_partial_json(self):
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(
                "", finish="length", usage={"completion_tokens": 1000, "total_tokens": 1010,
                                          "completion_tokens_details": {"reasoning_tokens": 1000, "text": SECRET}},
                reasoning_content=SECRET,
            )
            with self.assertRaises(ChatError) as raised:
                company_client()._completion([], {}, "test", 1000, 30)
            self.assertEqual(raised.exception.code, "output_token_limit")
            call = trace.models[0]
            self.assertEqual(call["http_status"], 200)
            self.assertEqual(call["transport_status"], "success")
            self.assertEqual(call["finish_reason"], "length")
            self.assertEqual(call["usage"]["reasoning_tokens"], 1000)
            self.assertEqual(call["content_characters"], 0)
            self.assertEqual(call["content_utf8_bytes"], 0)
            self.assertEqual(call["generation_status"], "failed")
            self.assertEqual(call["failure_code"], "output_token_limit")
            self.assertNotIn(SECRET, json.dumps(trace.report()))

    def test_success_reports_content_sizes_not_content_and_unknown_not_zero(self):
        content = json.dumps({"answer": "中文😀" + SECRET}, ensure_ascii=False)
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(content)
            company_client()._completion([], {}, "test", 100, 30)
            call = trace.models[0]
            self.assertEqual(call["content_characters"], len(content))
            self.assertEqual(call["content_utf8_bytes"], len(content.encode()))
            self.assertIsNone(call["usage"]["reasoning_tokens"])
            self.assertEqual(call["generation_status"], "usable_structured_output")
            self.assertIsNone(call["failure_code"])
            self.assertNotIn(SECRET, json.dumps(trace.report()))

    def test_unknown_provider_fields_and_invalid_usage_stay_unknown(self):
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.return_value = response(
                None, finish=SECRET, usage={"prompt_tokens": True, "completion_tokens": -1,
                                           "completion_tokens_details": {"reasoning_tokens": SECRET}},
            )
            with self.assertRaises(ChatError):
                company_client()._completion([], {}, "test", 100, 30)
            call = trace.models[0]
            self.assertEqual(call["finish_reason"], "unknown")
            self.assertEqual(call["usage"]["status"], "unknown")
            self.assertIsNone(call["usage"]["reasoning_tokens"])
            self.assertIsNone(call["content_characters"])
            self.assertNotIn(SECRET, json.dumps(trace.report()))

    def test_retry_cannot_bypass_total_real_request_limit(self):
        client = company_client(base_url="https://example.invalid")
        with capture("test", max_generation_requests=1) as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = [temperature_error(), response()]
            with self.assertRaises(ChatError) as raised:
                client._completion([], {}, "test", 100, 30)
            self.assertEqual(raised.exception.code, "generation_request_limit")
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.assertEqual(len(trace.models), 1)
            self.assertEqual(trace.report()["generation_budget"]["blocked_admissions"], 1)

    def test_limit_is_shared_across_clients_and_nested_scopes_cannot_replenish(self):
        with generation_run(2) as budget, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = [response(), response()]
            company_client()._completion([], {}, "route", 100, 30)
            with capture("nested", max_generation_requests=999):
                company_client()._completion([], {}, "generation", 100, 30)
                with self.assertRaises(ChatError):
                    company_client()._completion([], {}, "generation", 100, 30)
            self.assertEqual(budget.requests, 2)
            self.assertEqual(opener.return_value.open.call_count, 2)
        self.assertIsNone(GENERATION.get())

    def test_configured_cap_is_enforced_and_embeddings_are_not_generation(self):
        client = company_client(max_generation_requests=1, embedding_model="synthetic", embedding_dimensions=2)
        with capture("test", max_generation_requests=10) as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = [
                response(), io.BytesIO(b'{"data":[{"index":0,"embedding":[1,0]}]}'),
            ]
            client._completion([], {}, "test", 100, 30)
            self.assertEqual(client.embed(["synthetic"]), [[1.0, 0.0]])
            with self.assertRaises(ChatError):
                client._completion([], {}, "test", 100, 30)
            self.assertEqual(trace.report()["generation_budget"]["admitted_http_requests"], 1)
            self.assertEqual(opener.return_value.open.call_count, 2)

    def test_config_limit_can_be_increased_explicitly_and_is_loaded_without_credentials_in_report(self):
        values = {"MODEL_PROVIDER": "openai", "OPENAI_API_KEY": SECRET, "MODEL_MAX_GENERATION_REQUESTS": "96"}
        with patch.dict(os.environ, {}, clear=True), patch("llm.read_env", return_value=values):
            config = ModelConfig.load(Path("unused-test-environment"))
        self.assertEqual(config.max_generation_requests, 96)
        for value in (0, -1, True, 1.5):
            with self.subTest(value=value), self.assertRaises(ChatError):
                company_client(max_generation_requests=value)
        for value in ("not-a-number", "0"):
            with patch.dict(os.environ, {}, clear=True), patch(
                "llm.read_env", return_value={**values, "MODEL_MAX_GENERATION_REQUESTS": value},
            ), self.assertRaises(ChatError):
                ModelConfig.load(Path("unused-test-environment"))

    def test_run_deadline_blocks_new_http_admissions(self):
        now = [0.0]
        with generation_run(10, 1, clock=lambda: now[0]) as budget, patch("llm.build_opener") as opener:
            now[0] = 2
            with self.assertRaises(ChatError) as raised:
                company_client()._completion([], {}, "test", 100, 30)
            self.assertEqual(raised.exception.code, "generation_deadline")
            self.assertEqual(budget.requests, 0)
            opener.return_value.open.assert_not_called()

    def test_transport_failure_has_no_response_metadata_or_raw_error(self):
        with capture("test") as trace, patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = URLError(SECRET)
            with self.assertRaises(ChatError):
                company_client()._completion([], {}, "test", 100, 30)
            self.assertIsNone(trace.models[0]["http_status"])
            self.assertEqual(trace.models[0]["finish_reason"], "unknown")
            self.assertNotIn(SECRET, json.dumps(trace.report()))

    def test_disabling_diagnostics_does_not_disable_run_request_admission(self):
        class Task:
            @task_run
            def execute(self):
                client = company_client(max_generation_requests=1)
                client._completion([], {}, "route", 100, 30)
                client._completion([], {}, "answer", 100, 30)

        with patch("diagnostics.ENABLED", ContextVar("disabled-test", default=False)), patch("llm.build_opener") as opener:
            opener.return_value.open.side_effect = [response(), response()]
            with self.assertRaises(ChatError) as raised:
                Task().execute()
            self.assertEqual(raised.exception.code, "generation_request_limit")
            self.assertEqual(opener.return_value.open.call_count, 1)
        self.assertIsNone(CURRENT.get())
        self.assertIsNone(GENERATION.get())


if __name__ == "__main__":
    unittest.main()
