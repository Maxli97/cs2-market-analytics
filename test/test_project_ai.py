"""Offline project budget and Responses API contract. No cloud or real credentials."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from dashboard.bedrock import reserve_request
from dashboard.assistant import retrieve_docs
from dashboard.budget import BudgetUnavailable
from dashboard.project_ai import HOLD_MICROUSD, ProjectAI, ProjectAIError, _post
from dashboard.research import TOOLS, answer


CALL = {"type": "function_call", "name": "latest_prices", "arguments": "{}"}
DOCS = [{"source": "docs/FRESHNESS.md", "text": "Freshness rules."}]


def completed(*blocks):
    return {"status": "completed", "usage": {"input_tokens": 2000, "output_tokens": 100,
            "total_tokens": 2100}, "output": list(blocks)}


class ProjectAITests(unittest.TestCase):
    @patch("dashboard.smoke.ProjectAI")
    @patch("builtins.print")
    def test_opt_in_probe_is_single_call_and_requires_policy(self, output, factory):
        from dashboard.smoke import main
        client = factory.return_value
        client.explain.return_value = "见 docs/FRESHNESS.md"
        self.assertEqual(main(["--citations"]), 0)
        client.explain.assert_called_once()
        client.route.assert_not_called()
        with patch("dashboard.smoke.retrieve_docs", return_value=[]):
            self.assertEqual(main(["--citations"]), 1)
        client.explain.assert_called_once()

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)
        now = int(time.time())
        self.policy = dict(enabled=True, verified_free_only=True, project_id="proj_isolated",
                           start=now-60, end=now+3600, allocation_microusd=1000000)
        self.config = path / "mock.json"
        self.key = path / "mock.key"
        self.ledger = path / "ledger.sqlite"
        self.attempts = path / "attempts.sqlite"
        self.transport = Mock(return_value=(200, completed(CALL)))
        self.config.write_text(json.dumps(self.policy))
        self.key.write_text("sk-proj-" + "X" * 30)
        self.api = self.client()

    def client(self, authorize=lambda: True):
        return ProjectAI(self.config, self.key, self.ledger, self.attempts, self.transport,
                         authorize=authorize)

    def test_no_or_failed_approval_does_not_touch_secrets_or_budget(self):
        for authorized in (None, lambda: False, lambda: "true", Mock(side_effect=OSError)):
            api = self.client(authorized)
            with patch.object(api, "_settings") as settings:
                self.assertFalse(api.available())
                with self.assertRaisesRegex(ProjectAIError, "approval_required"):
                    api.route("latest", TOOLS)
                with self.assertRaisesRegex(ProjectAIError, "approval_required"):
                    api.explain("freshness", DOCS)
                settings.assert_not_called()
        self.assertFalse(self.ledger.exists())
        self.assertFalse(self.attempts.exists())
        self.transport.assert_not_called()

    def test_lost_access_during_reservation_returns_unused_hold(self):
        api = self.client(Mock(side_effect=[True, True, False]))
        with self.assertRaisesRegex(ProjectAIError, "approval_required"):
            api.route("latest", TOOLS)
        self.assertEqual(self.api.remaining(), 900000)
        self.assertFalse(self.attempts.exists())
        self.transport.assert_not_called()

    def test_grant_is_rechecked_between_routing_and_explanation(self):
        access = Mock(return_value=True)
        api = self.client(access)
        self.assertEqual(api.route("latest", TOOLS), "latest_prices")
        before = api.remaining()
        access.return_value = False
        with self.assertRaisesRegex(ProjectAIError, "approval_required"):
            api.explain("freshness", DOCS)
        self.assertEqual(self.api.remaining(), before)
        self.transport.assert_called_once()

    @patch("dashboard.research.model_route")
    def test_revocation_falls_back_to_free_sql_without_another_model(self, bedrock):
        tools = Mock()
        tools.latest_prices.return_value = []
        result = answer("latest", "selected", 7, tools, True, project_ai=self.client(lambda: False))
        self.assertEqual(result["model_error"], "approval_required")
        tools.latest_prices.assert_called_once_with("selected")
        self.transport.assert_not_called()
        bedrock.assert_not_called()

    def test_route_is_bounded_and_no_sql_or_credential_in_body(self):
        self.assertTrue(self.api.available())
        self.assertEqual(self.api.remaining(), 900000)
        self.assertEqual(self.api.route("Which source?", TOOLS), "latest_prices")
        self.assertEqual(self.client().remaining(), 900000 - 330)
        project, key, data = self.transport.call_args.args
        self.assertEqual(project, self.policy["project_id"])
        self.assertNotIn(key.encode(), data)
        body = json.loads(data)
        self.assertFalse(body["store"])
        self.assertFalse(body["parallel_tool_calls"])
        self.assertEqual(body["tool_choice"], "required")
        self.assertEqual(body["model"], "gpt-6-luna")
        self.assertEqual(body["max_output_tokens"], 128)
        self.assertEqual({tool["name"] for tool in body["tools"]}, set(TOOLS))
        for tool in body["tools"]:
            self.assertTrue(tool["strict"])
            self.assertEqual(tool["parameters"]["properties"], {})
            self.assertFalse(tool["parameters"]["additionalProperties"])

    def test_cited_explanations_only(self):
        message = {"type": "message", "content": [{"type": "output_text", "text": "No source"}]}
        self.transport.return_value = 200, completed(message)
        with self.assertRaises(ProjectAIError):
            self.api.explain("What is freshness?", DOCS)
        message["content"][0]["text"] = "See docs/FRESHNESS.md"
        self.assertEqual(self.api.explain("What is freshness?", DOCS), "See docs/FRESHNESS.md")
        body = json.loads(self.transport.call_args.args[-1])
        self.assertNotIn("tools", body)
        self.assertEqual(body["max_output_tokens"], 500)
        self.assertEqual(json.loads(body["input"])["documentation"], DOCS)

    def test_chinese_freshness_question_retrieves_limits_and_exceptions(self):
        docs = retrieve_docs("Steam 和 Skinport 报价时效上限是多少？只有一个市场合格可以比价吗？")
        policy = [d["text"] for d in docs if d["source"] == "docs/FRESHNESS.md"]
        self.assertTrue(any("70 min" in text and "7 h" in text and "two hours" in text
                            for text in policy))
        self.assertTrue(any("At least two distinct" in text for text in policy))
        self.assertTrue(all(len(doc["text"]) <= 1800 for doc in docs))
        self.assertLessEqual(len(docs), 3)

    def test_rejects_unretrieved_file_partial_path_or_external_link(self):
        for text in ("docs/FRESHNESS.md, docs/UNKNOWN.md", "other/docs/FRESHNESS.md",
                     "docs/FRESHNESS.md https://example.org/", "docs/FRESHNESS.mdwrong"):
            message = {"type": "message", "content": [{"type": "output_text", "text": text}]}
            self.transport.return_value = 200, completed(message)
            with self.subTest(text=text), self.assertRaisesRegex(ProjectAIError, "invalid_response"):
                self.api.explain("What is freshness?", DOCS)

    def test_accepts_inline_citation_in_chinese(self):
        text = "来源时效按查询时间判断（docs/FRESHNESS.md）。"
        self.transport.return_value = 200, completed(
            {"type": "message", "content": [{"type": "output_text", "text": text}]})
        self.assertEqual(self.api.explain("报价时效", DOCS), text)

    def test_disabled_and_invalid_config_never_calls_network(self):
        for edit in ({"verified_free_only": "true"}, {"enabled": False},
                     {"project_id": "different"}, {"start": self.policy["end"]},
                     {"end": self.policy["start"] + 1}, {"allocation_microusd": True},
                     {"unknown_setting": True}):
            self.config.write_text(json.dumps(dict(self.policy, **edit)))
            self.assertFalse(self.api.available())
            with self.assertRaises((ProjectAIError, BudgetUnavailable)):
                self.api.route("latest", TOOLS)
        self.config.write_text(json.dumps(self.policy))
        self.key.unlink()
        self.assertEqual(self.api.remaining(), 0)
        self.config.unlink()
        self.assertFalse(self.api.available())
        self.transport.assert_not_called()

    def test_refuse_invalid_prompts_tools_or_snippets(self):
        for prompt in ("", True, "a" * 1001):
            with self.assertRaises(ValueError):
                self.api.route(prompt, TOOLS)
        with self.assertRaises(ValueError):
            self.api.route("latest", {"arbitrary_sql": "unsafe"})
        with self.assertRaises(ProjectAIError):
            self.api.explain("freshness", [{"source": "private", "text": "not approved"}])
        self.transport.assert_not_called()

    def test_reject_untrusted_model_parameters_and_multiple_calls(self):
        for result in (completed(CALL, CALL), completed(dict(CALL, name="arbitrary_sql")),
                       completed(dict(CALL, arguments='{"days":90}')), completed(),
                       dict(completed(CALL), status="incomplete")):
            self.transport.return_value = 200, result
            with self.assertRaises(ProjectAIError):
                self.api.route("latest", TOOLS)

    def test_cannot_spend_reserve(self):
        self.config.write_text(json.dumps(dict(self.policy, allocation_microusd=HOLD_MICROUSD)))
        self.assertFalse(self.api.available())
        with self.assertRaises(BudgetUnavailable):
            self.api.route("latest", TOOLS)
        self.transport.assert_not_called()

    def test_monthly_limit_shared_with_bedrock(self):
        reserve_request(self.attempts)
        with sqlite3.connect(self.attempts) as conn:
            conn.execute("UPDATE usage SET calls=300")
        conn.close()
        self.assertFalse(self.api.available())
        with self.assertRaises(BudgetUnavailable):
            self.api.route("latest", TOOLS)
        self.transport.assert_not_called()

    @patch("dashboard.research.model_route")
    def test_dashboard_never_switches_to_bedrock(self, bedrock):
        tools = Mock()
        tools.latest_prices.return_value = []
        result = answer("latest", "exact item", 1, tools, True, project_ai=self.api)
        self.assertEqual(result["routing"], "OpenAI tool selection")
        tools.latest_prices.assert_called_once_with("exact item")
        self.transport.return_value = (429, {})
        for _ in range(2):
            failed = answer("latest", "exact item", 1, tools, True, project_ai=self.api)
            self.assertEqual(failed["routing"], "local fallback")
        self.assertEqual(tools.latest_prices.call_count, 3)
        self.assertEqual(self.transport.call_count, 2)
        bedrock.assert_not_called()

    def test_no_opt_in_uses_sql_only(self):
        tools = Mock()
        tools.latest_prices.return_value = []
        result = answer("latest", "local", 7, tools, project_ai=self.api)
        self.assertEqual(result["routing"], "local rules")
        self.transport.assert_not_called()

    def test_rate_limit_persists_and_does_not_expose_provider_detail(self):
        self.transport.return_value = 429, {"error": {"message": "do not log"}}
        with self.assertRaisesRegex(ProjectAIError, "^quota$"):
            self.api.route("latest", TOOLS)
        self.assertFalse(self.client().available())
        with self.assertRaises(BudgetUnavailable):
            self.client().route("latest", TOOLS)
        self.transport.assert_called_once()

    def test_ambiguous_transport_blocks_next_session(self):
        self.transport.side_effect = TimeoutError("private")
        with self.assertRaisesRegex(ProjectAIError, "^unavailable$"):
            self.api.route("latest", TOOLS)
        self.assertFalse(self.client().available())
        self.transport.assert_called_once()

    def test_missing_or_malformed_usage_pauses_grant(self):
        for usage in (None, {}, {"input_tokens": True, "output_tokens": 1, "total_tokens": 2},
                      {"input_tokens": 1, "output_tokens": 129, "total_tokens": 130},
                      {"input_tokens": 1, "output_tokens": 1, "total_tokens": 3}):
            with self.subTest(usage=usage), TemporaryDirectory() as tmp:
                self.ledger = Path(tmp) / "test.sqlite"
                self.transport.return_value = 200, dict(completed(CALL), usage=usage)
                with self.assertRaisesRegex(ProjectAIError, "^invalid_usage$"):
                    self.client().route("latest", TOOLS)
                self.assertFalse(self.client().available())
                with self.assertRaises(BudgetUnavailable):
                    self.client().route("latest", TOOLS)

    @patch("dashboard.project_ai.http.client.HTTPSConnection")
    def test_fixed_endpoint_no_redirect(self, connect):
        conn = connect.return_value
        conn.getresponse.return_value.status = 307
        self.assertEqual(_post("project", "inert", b"{}"), (307, {}))
        connect.assert_called_once_with("api.openai.com", timeout=20)
        self.assertEqual(conn.request.call_args.args[:2], ("POST", "/v1/responses"))
        self.assertEqual(conn.request.call_count, 1)
        conn.close.assert_called_once()
