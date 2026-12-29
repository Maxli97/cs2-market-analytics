"""Synthetic Bedrock responses only. No credentials or live network requests."""

from contextlib import redirect_stdout
import io
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from dashboard.bedrock import APPROVED_MODEL, failure_reason, runtime_client
from dashboard.research import answer
from dashboard.smoke import main, probe_bedrock


def denied(code="ValidationException", message="We must verify you are a corporate customer."):
    error = RuntimeError("private exception detail")
    error.response = {"Error": {"Code": code, "Message": message}}
    return error


def tool(name="latest_prices", **kwargs):
    return {"stopReason": "tool_use", "output": {"message": {
        "content": [{"toolUse": {"name": name, "input": kwargs}}]}}}


@patch.dict(os.environ, BEDROCK_MODEL_ID=APPROVED_MODEL)
class BedrockTests(TestCase):
    def test_error_classification(self):
        self.assertEqual(failure_reason(denied()), "account_verification")
        for code, reason in (("ValidationException", "invalid_request"),
                             ("AccessDeniedException", "iam"),
                             ("ServiceQuotaExceededException", "quota"),
                             ("ThrottlingException", "throttled"),
                             ("ServiceUnavailableException", "unavailable"),
                             ("private-code", "unknown")):
            self.assertEqual(failure_reason(denied(code, "private")), reason)
        self.assertEqual(failure_reason(RuntimeError("Monthly pilot request limit reached")), "quota")

    def test_probe_rejects_other_profiles_and_disabled_settings(self):
        client = Mock()
        for value, category in (("", "disabled"), ("unexpected-model", "unsupported_model")):
            with patch.dict(os.environ, BEDROCK_MODEL_ID=value), redirect_stdout(io.StringIO()) as log:
                self.assertEqual(probe_bedrock(client), 1)
                self.assertIn(category, log.getvalue())
                with self.assertRaises(ValueError):
                    runtime_client()
        client.converse.assert_not_called()

    def test_automatic_checks_do_not_use_model(self):
        with patch("dashboard.smoke.ReadOnlyTools") as tools, patch("dashboard.smoke.probe_bedrock") as probe:
            tools.return_value.health.return_value = {"published_batches": 0}
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main([]), 0)
            probe.assert_not_called()
            probe.return_value = 1
            self.assertEqual(main(["--bedrock"]), 1)
            probe.assert_called_once_with()
            tools.assert_called_once_with()

    def test_probe_stops_on_account_verification(self):
        client = Mock()
        client.converse.side_effect = denied()
        with redirect_stdout(io.StringIO()) as log:
            self.assertEqual(probe_bedrock(client), 1)
            self.assertEqual(log.getvalue().strip(), "# CS2-BEDROCK-UNAVAILABLE tool account_verification")
        client.converse.assert_called_once()

    def test_fallback_keeps_local_scope_and_hides_raw_failure(self):
        client, tools = Mock(), Mock()
        tools.latest_prices.return_value = []
        client.converse.side_effect = denied()
        result = answer("latest", "trusted item", 7, tools, True, client)
        self.assertEqual(result["routing"], "local fallback")
        self.assertEqual(result["model_error"], "account_verification")
        self.assertNotIn("private exception detail", str(result))
        tools.latest_prices.assert_called_once_with("trusted item")
        self.assertIsNone(answer("latest", "A", 7, tools, False, client)["model_error"])
        client.converse.assert_called_once()

    def test_tool_rejects_extra_calls_arguments_and_truncation(self):
        repeated = tool()
        repeated["output"]["message"]["content"] *= 2
        for response in (tool("run_sql"), tool(days=10000), {}, repeated,
                         dict(tool(), stopReason="max_tokens")):
            client, tools = Mock(), Mock()
            client.converse.return_value = response
            tools.latest_prices.return_value = []
            result = answer("latest", "A", 7, tools, True, client)
            self.assertEqual(result["model_error"], "invalid_response")
            client.converse.assert_called_once()
        with redirect_stdout(io.StringIO()) as log:
            client = Mock()
            client.converse.return_value = tool("daily_prices")
            self.assertEqual(probe_bedrock(client), 1)
            self.assertIn("tool invalid_response", log.getvalue())
            client.converse.assert_called_once()

    def test_documentation_requires_citation(self):
        for explanation, status in (("Source and observation differ (docs/DATA_MODEL.md)", 0),
                                    ("uncited", 1), ("", 1)):
            client = Mock()
            client.converse.side_effect = [
                tool(), {"stopReason": "end_turn", "output": {"message": {"content": [{"text": explanation}]}}}]
            docs = [{"source": "docs/DATA_MODEL.md", "text": "Synthetic reference"}]
            with patch("dashboard.smoke.retrieve_docs", return_value=docs), redirect_stdout(io.StringIO()) as log:
                self.assertEqual(probe_bedrock(client), status)
                self.assertNotIn("Synthetic reference", log.getvalue())
            first, second = client.converse.call_args_list
            self.assertEqual(first.kwargs["toolConfig"]["toolChoice"], {"any": {}})
            self.assertNotIn("toolConfig", second.kwargs)
            self.assertEqual(first.kwargs["modelId"], APPROVED_MODEL)
            self.assertEqual(second.kwargs["modelId"], APPROVED_MODEL)
