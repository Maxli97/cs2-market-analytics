"""Tools receive only the selected item and validated UI bounds. No generated SQL."""
from datetime import timedelta
import os
import re

from dashboard.assistant import comparison_answer, price_evidence, retrieve_docs
from dashboard.bedrock import InvalidResponse, failure_reason, require_model, runtime_client
from dashboard.budget import BudgetUnavailable
from dashboard.project_ai import ProjectAIError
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
    if re.search(r"provider|openskin history|openskin\s*历史|历史回填|供应商|日线", question, re.I):
        return "provider_daily"
    if re.search(r"daily|average|mean|history|historical|日均|均价|历史|每日", question, re.I):
        return "daily_prices"
    return "latest_prices"


def model_route(question, client=None):
    model = os.environ.get("BEDROCK_MODEL_ID", "").strip()
    if client is None or not model:
        model = require_model()
    if client is None:
        client = runtime_client()
    specs = [{"toolSpec": {"name": name, "description": desc,
              "inputSchema": {"json": {"type": "object", "properties": {}}}}} for name, desc in TOOLS.items()]
    response = client.converse(
        modelId=model, messages=[{"role": "user", "content": [{"text": question}]}],
        system=[{"text": "Choose one evidence tool. The application supplies all arguments. Return no prices."}],
        toolConfig={"tools": specs, "toolChoice": {"any": {}}},
        inferenceConfig={"maxTokens": 160, "temperature": 0})
    try:
        blocks = response["output"]["message"]["content"]
        calls = [block["toolUse"] for block in blocks if "toolUse" in block]
        if (response.get("stopReason", "tool_use") != "tool_use" or len(calls) != 1
                or calls[0]["name"] not in TOOLS or calls[0]["input"] != {}):
            raise InvalidResponse()
        return calls[0]["name"]
    except (KeyError, TypeError) as exc:
        raise InvalidResponse() from exc


def inference_error(exc):
    if isinstance(exc, BudgetUnavailable):
        return "budget_or_pause"
    if isinstance(exc, ProjectAIError):
        return exc.reason
    return failure_reason(exc)


def answer(question, selected, days, tools, use_model=False, client=None, *, project_ai=None, lang="en"):
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000 or len(question) > 1000:
        raise ValueError("A question is required")
    name, routing = local_route(question), "local rules"
    model_error = None
    if use_model:
        try:
            if project_ai is None:
                name = model_route(question, client)
                routing = "Bedrock tool selection"
            else:
                chosen = project_ai.route(question, TOOLS)
                if chosen not in TOOLS:
                    raise InvalidResponse()
                name, routing = chosen, "OpenAI tool selection"
        except Exception as exc:
            model_error = inference_error(exc)
            routing = "local fallback"
    if name == "daily_prices":
        rows = daily_table(tools.daily_prices(selected, days))
        valid = sum(row["valid_sample_count"] for row in rows)
        observed = sum(row["observed_sample_count"] for row in rows)
        if lang == "zh":
            message = (f"所选 {days} 天（按 UTC 自然日统计）共采集 {observed:,} 条记录，"
                       f"其中 {valid:,} 条为有效美元卖价。")
        else:
            message = f"{valid:,} valid USD asks in {observed:,} samples across the selected {days} UTC dates."
    elif name == "provider_daily":
        rows = provider_table(tools.provider_daily(selected))
        points = sum(r["provider_price_usd"] != "—" for r in rows)
        if lang == "zh":
            message = (f"按已导入的市场和日期计算，最多有 {len(rows):,} 条日线记录，"
                       f"OpenSkin 实际返回 {points:,} 条。")
        else:
            message = f"{points} provider prices across {len(rows)} possible daily buckets in the imported window."
    else:
        raw = tools.latest_prices(selected)
        message, rows = comparison_answer(raw, lang=lang), price_evidence(raw)
    if not rows:
        message = "没有匹配的数据库记录。" if lang == "zh" else "No matching SQL evidence is available."
    return {"tool": name, "routing": routing, "model_error": model_error, "answer": message, "rows": rows,
            "docs": retrieve_docs(question, lang=lang)}
