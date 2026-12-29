"""Tools receive only the selected item and validated UI bounds. No generated SQL."""
from datetime import timedelta
import os
from pathlib import Path
import re

from dashboard.assistant import comparison_answer, price_evidence, reserve_request, retrieve_docs
from dashboard.sql_tools import exact_amount


TOOLS = {
    "latest_prices": "Latest observations and freshness for the selected item",
    "daily_prices": "Daily observed asks, minimum, maximum, mean and sample coverage",
    "provider_daily": "Imported OpenSkin historical daily buckets",
}


def daily_table(rows):
    return [{key: exact_amount(value) if key.endswith("_ask") else value
             for key, value in row.items()} for row in rows]


def provider_table(rows):
    result = []
    for row in rows[:5]:
        span = (row["last_day"] - row["first_day"]).days
        if not 0 <= span < 30:
            raise ValueError("Invalid provider window")
        for offset in range(span + 1):
            day = (row["last_day"] - timedelta(days=offset)).isoformat()
            price, volume, rolling = row["samples"].get(day, (None, None, None))
            result.append({"utc_date": day, "market": row["market_code"],
                           "provider_price_usd": exact_amount(price), "volume": volume,
                           "volume_24h": rolling, "request_id": row["request_id"],
                           "received_at": str(row["received_at"]), "wire_sha256": row["wire_sha256"]})
    return result


def local_route(question):
    if re.search(r"provider|openskin history|历史回填|供应商", question, re.I):
        return "provider_daily"
    if re.search(r"daily|average|mean|history|historical|日均|均价|历史|每日", question, re.I):
        return "daily_prices"
    return "latest_prices"


def model_route(question, client=None):
    model = os.environ.get("BEDROCK_MODEL_ID", "").strip()
    if not model:
        raise ValueError("No configured model")
    if client is None:
        import boto3
        from botocore.config import Config
        reserve_request(Path.home() / ".cs2-model-requests.sqlite")
        client = boto3.client("bedrock-runtime", config=Config(
            connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 1}))
    specs = [{"toolSpec": {"name": name, "description": desc,
              "inputSchema": {"json": {"type": "object", "properties": {},
                                       "additionalProperties": False}}}} for name, desc in TOOLS.items()]
    response = client.converse(
        modelId=model, messages=[{"role": "user", "content": [{"text": question}]}],
        system=[{"text": "Choose one evidence tool. The application supplies all arguments. Return no prices."}],
        toolConfig={"tools": specs, "toolChoice": {"any": {}}},
        inferenceConfig={"maxTokens": 160, "temperature": 0})
    calls = [b["toolUse"] for b in response["output"]["message"]["content"] if "toolUse" in b]
    if len(calls) != 1 or calls[0]["name"] not in TOOLS or calls[0]["input"] != {}:
        raise ValueError("Unsafe tool response")
    return calls[0]["name"]


def answer(question, selected, days, tools, use_model=False, client=None):
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000 or len(question) > 1000:
        raise ValueError("A question is required")
    name, routing = local_route(question), "local rules"
    if use_model:
        try:
            name = model_route(question, client)
            routing = "Bedrock tool selection"
        except Exception:
            routing = "local fallback"
    if name == "daily_prices":
        rows = daily_table(tools.daily_prices(selected, days))
        valid = sum(row["valid_sample_count"] for row in rows)
        observed = sum(row["observed_sample_count"] for row in rows)
        message = f"{valid:,} valid USD asks in {observed:,} samples across the selected {days} UTC dates."
    elif name == "provider_daily":
        rows = provider_table(tools.provider_daily(selected))
        points = sum(r["provider_price_usd"] != "—" for r in rows)
        message = f"{points} provider prices across {len(rows)} possible daily buckets in the imported window."
    else:
        raw = tools.latest_prices(selected)
        message, rows = comparison_answer(raw), price_evidence(raw)
    if not rows:
        message = "No matching SQL evidence is available."
    return {"tool": name, "routing": routing, "answer": message, "rows": rows,
            "docs": retrieve_docs(question)}
