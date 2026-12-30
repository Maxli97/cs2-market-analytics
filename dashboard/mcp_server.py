"""Private read-only MCP subprocess. Run with python -m dashboard.mcp_server."""

from datetime import date, datetime, timezone
from decimal import Decimal
import json
import sys

from dashboard.rankings import compare_markets, rankings
from dashboard.candles import candle_trends
from dashboard.sql_tools import ReadOnlyTools, exact_amount
from dashboard.trends import daily_trends
from src.openskin_bulk import MARKETS


VERSION = "2025-11-25"
MAX_LINE = 16_384
_ITEM = {"type": "string", "minLength": 1, "maxLength": 300,
         "description": "Exact market_hash_name including variant and wear."}


def _tool(name, description, **fields):
    return {"name": name, "description": description,
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
            "inputSchema": {"type": "object", "properties": fields,
                            "additionalProperties": False, "required": list(fields)}}


TOOLS = [
    _tool("latest_prices", "Raw asks with freshness and timestamps. Only usable_ask is eligible.",
          item=_ITEM),
    _tool("compare_markets", "USD listing spread across eligible markets. Null if fewer than two.",
          item=_ITEM),
    _tool("daily_trends", "Primary closing candles, native provider cross-check or observed asks. Gaps are null.",
          item=_ITEM, market={"type": "string", "enum": list(MARKETS)},
          source={"type": "string", "enum": ["candles", "observed", "provider"]},
          days={"type": "integer", "minimum": 1, "maximum": 30}),
    _tool("rankings", "Eligible live cheapest or spread, or 7-day closing price gainers or losers.",
          kind={"type": "string", "enum": ["cheapest", "spread", "gainers", "losers"]},
          limit={"type": "integer", "minimum": 1, "maximum": 10}),
]
_FIELDS = {tool["name"]: tool["inputSchema"]["properties"] for tool in TOOLS}


def _valid(name, args):
    fields = _FIELDS[name]
    if args.keys() != fields.keys():
        return False
    for key, spec in fields.items():
        value = args[key]
        if spec["type"] == "integer":
            if type(value) is not int or not spec["minimum"] <= value <= spec["maximum"]:
                return False
        elif not isinstance(value, str) or not value.strip() or "\x00" in value:
            return False
        elif "enum" in spec and value not in spec["enum"]:
            return False
        elif "maxLength" in spec and len(value) > spec["maxLength"]:
            return False
    return True


def _read(tools, name, args):
    if name == "rankings":
        return rankings(tools, args["kind"], days=7, limit=args["limit"])
    item = args["item"]
    if name == "latest_prices":
        return tools.latest_prices(item)
    if name == "compare_markets":
        return compare_markets(tools.latest_prices(item))
    today = datetime.now(timezone.utc).date()
    source, days = args["source"], args["days"]
    if source == "candles":
        points = candle_trends(tools.candle_daily(item), days, as_of=today)
    else:
        rows = (tools.provider_daily(item) if source == "provider"
                else tools.trend_observations(item, days, today))
        points = daily_trends(rows, source, days, as_of=today)
    return [point for point in points if point["market_code"] == args["market"]]


def _encode(value):
    if isinstance(value, Decimal):
        return exact_amount(value)
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("Unsupported SQL result")


def _error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _call(tools, name, args):
    failed = True
    if not _valid(name, args):
        text = "Invalid arguments. Check required fields and bounds in tools/list."
    else:
        try:
            result = _read(tools, name, args)
            text = json.dumps({"arguments": args, "data": result}, default=_encode,
                              allow_nan=False, separators=(",", ":"))
            failed = False
        except Exception:
            # Driver and role errors may contain credentials, SQL or host details.
            text = "Read unavailable. Check reader access and data publication."
    return {"content": [{"type": "text", "text": text}], "isError": failed}


class Session:
    def __init__(self, tools):
        self.tools = tools
        self.state = "new"

    def handle(self, message):
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or not isinstance(message.get("method"), str)):
            return _error(None, -32600, "Invalid request")
        method, params = message["method"], message.get("params", {})
        if "id" not in message:
            if (method == "notifications/initialized" and self.state == "initializing"
                    and isinstance(params, dict)):
                self.state = "ready"
            return None
        key = message["id"]
        if type(key) not in (int, str):
            return _error(None, -32600, "Invalid request ID")
        if not isinstance(params, dict):
            return _error(key, -32602, "Expected object parameters")
        if method == "initialize":
            client = params.get("clientInfo")
            if (self.state != "new" or not isinstance(params.get("protocolVersion"), str)
                    or not isinstance(params.get("capabilities"), dict) or not isinstance(client, dict)
                    or not all(isinstance(client.get(k), str) for k in ("name", "version"))):
                return _error(key, -32602, "Invalid initialization")
            self.state = "initializing"
            result = {"protocolVersion": VERSION, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "cs2-market-analytics", "version": "2.0.0"}}
        elif method == "ping":
            result = {}
        elif self.state != "ready":
            return _error(key, -32002, "Initialize the session first")
        elif method == "tools/list":
            if set(params) - {"_meta"}:
                return _error(key, -32602, "Unexpected list parameters")
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments", {})
            if (not isinstance(name, str) or name not in _FIELDS or not isinstance(args, dict)
                    or set(params) - {"name", "arguments", "_meta"}):
                return _error(key, -32602, "Unknown tool or malformed call")
            result = _call(self.tools, name, args)
        else:
            return _error(key, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": key, "result": result}


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate key")
    return fields


def _invalid_number(value):
    raise ValueError("Non-JSON numeric constant")


def serve(reader, writer, tools):
    session = Session(tools)
    while line := reader.readline(MAX_LINE + 1):
        try:
            if len(line) > MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = reader.readline(MAX_LINE + 1)
                raise ValueError("Line too long")
            message = json.loads(line.decode("utf-8"), object_pairs_hook=_unique,
                                 parse_constant=_invalid_number)
            response = session.handle(message)
        except (ValueError, RecursionError):
            response = _error(None, -32700, "Invalid JSON or oversized message")
        if response is not None:
            writer.write(json.dumps(response, separators=(",", ":")).encode("utf-8") + b"\n")
            writer.flush()


if __name__ == "__main__":
    serve(sys.stdin.buffer, sys.stdout.buffer, ReadOnlyTools())
