from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import json
import unittest
from unittest.mock import Mock

from dashboard.mcp_server import MAX_LINE, Session, VERSION, serve
from dashboard.sql_tools import ReadOnlyTools


INIT = dict(jsonrpc="2.0", id=1, method="initialize", params={
    "protocolVersion": "other", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
READY = dict(jsonrpc="2.0", method="notifications/initialized")
ITEM = "StatTrak™ AK-47 | Redline (Field-Tested)"


def request(method, **params):
    return dict(jsonrpc="2.0", method=method, id="r", params=params)


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.tools = Mock(spec=ReadOnlyTools)
        self.session = Session(self.tools)
        self.init = self.session.handle(INIT)
        self.assertIsNone(self.session.handle(READY))

    def call(self, name, **args):
        return self.session.handle(request("tools/call", name=name, arguments=args))

    def data(self, name, **args):
        result = self.call(name, **args)["result"]
        self.assertFalse(result["isError"])
        return json.loads(result["content"][0]["text"])["data"]

    def test_handshake_and_discovery(self):
        self.assertEqual(self.init["result"]["protocolVersion"], VERSION)
        self.assertEqual(self.session.handle(request("ping"))["result"], {})
        tools = self.session.handle(request("tools/list"))["result"]["tools"]
        self.assertEqual({t["name"] for t in tools},
                         {"latest_prices", "compare_markets", "daily_trends", "rankings"})
        for tool in tools:
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
            self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertIn("error", self.session.handle(INIT))
        self.assertEqual(self.session.handle(request("execute"))["error"]["code"], -32601)
        self.assertIn("error", self.call("execute", sql="SELECT 1"))

    def test_notifications_and_uninitialized_calls_never_read(self):
        session = Session(self.tools)
        call = request("tools/call", name="latest_prices", arguments={"item": ITEM})
        self.assertIn("error", session.handle(call))
        session.handle(INIT)
        self.assertIn("error", session.handle(call))
        session.handle(READY)
        call.pop("id")
        self.assertIsNone(session.handle(call))
        self.assertFalse(self.tools.mock_calls)

    def test_protocol_errors_and_overlong_lines_recover(self):
        stream = BytesIO(b'bad\n{"id":1,"id":2}\n' + b"x" * (MAX_LINE + 5) + b"\n" +
                         b"".join(json.dumps(m).encode() + b"\n" for m in (INIT, READY, request("ping"))))
        output = BytesIO()
        serve(stream, output, self.tools)
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(r["error"]["code"] == -32700 for r in rows[:3]))
        self.assertEqual(rows[-1], {"jsonrpc": "2.0", "id": "r", "result": {}})

    def test_strict_fields_bounds_and_sanitized_errors(self):
        for name, args in (
            ("latest_prices", {"item": " "}), ("latest_prices", {"item": ITEM, "sql": "x"}),
            ("latest_prices", {"item": "a" * 301}), ("rankings", {"kind": "spread", "limit": True}),
            ("rankings", {"kind": "spread", "limit": 11}),
            ("daily_trends", dict(item=ITEM, market="steam", source="observed", days=31)),
            ("daily_trends", dict(item=ITEM, market="other", source="provider", days=3)),
        ):
            self.assertTrue(self.call(name, **args)["result"]["isError"])
        self.assertFalse(self.tools.mock_calls)
        self.tools.latest_prices.side_effect = RuntimeError("PGPASSWORD=secret")
        response = self.call("latest_prices", item=ITEM)
        self.assertTrue(response["result"]["isError"])
        self.assertNotIn("secret", str(response))

    def test_exact_decimal_output_and_coverage(self):
        self.tools.latest_prices.return_value = [dict(ask=Decimal("1.1200"), market_code="steam")]
        self.assertEqual(self.data("latest_prices", item=ITEM)[0]["ask"], "1.1200")
        self.tools.latest_prices.assert_called_once_with(ITEM)
        self.assertIsNone(self.data("compare_markets", item=ITEM))

    def test_trends_keep_one_market_and_source(self):
        yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
        self.tools.trend_observations.return_value = [
            dict(price_date=yesterday, market_code=m, observed_sample_count=2,
                 valid_sample_count=1, mean_observed_ask=Decimal("2.00")) for m in ("buff", "steam")]
        point, = self.data("daily_trends", item=ITEM, market="steam", source="observed", days=1)
        self.assertEqual(point["price"], "2.00")
        self.assertEqual(point["price_date"], yesterday.isoformat())
        self.tools.trend_observations.assert_called_once_with(ITEM, 1, yesterday + timedelta(days=1))
        self.tools.provider_daily.assert_not_called()
        self.tools.provider_daily.return_value = [
            dict(first_day=date(2020, 1, 1), last_day=date(2020, 1, 1), revision=1, market_code="buff",
                 samples={"2020-01-01": ["3.00", 0, None]})]
        point, = self.data("daily_trends", item=ITEM, market="buff", source="provider", days=30)
        self.assertEqual(point["price"], "3.00")
        self.tools.provider_daily.assert_called_once_with(ITEM)

    def test_rankings_use_bounded_reader(self):
        self.tools._query.return_value = []
        self.assertEqual(self.data("rankings", kind="gainers", limit=3), [])
        _, params = self.tools._query.call_args.args
        self.assertEqual((params[0], params[-1]), (7, 3))
