"""Tools receive only the selected item and validated UI bounds. No generated SQL."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
import re

from dashboard.assistant import comparison_answer, price_evidence, retrieve_docs
from dashboard.bedrock import InvalidResponse, failure_reason, require_model, runtime_client
from dashboard.budget import BudgetUnavailable
from dashboard.candles import candle_trends, compare_daily
from dashboard.display import market_label
from dashboard.project_ai import ProjectAIError
from dashboard.rankings import compare_markets
from dashboard.sql_tools import exact_amount
from dashboard.trends import daily_lineage, daily_trends


TOOLS = {
    "latest_prices": "Latest observations and freshness for the selected item",
    "daily_prices": "Daily observed asks, minimum, maximum, mean and sample coverage",
    "provider_daily": "Native OpenSkin daily prices for cross-checks only",
    "price_trends": "Primary daily candles, latest close, 1/7-day changes, moving averages and volatility",
    "observed_trends": "Same trends through yesterday using our own collected daily mean asks",
    "market_spread": "Highest and lowest eligible observed asks and cross-market spread",
}


def percentage(value):
    return "—" if value is None else f"{value:.2f}%"


def analytic_table(rows):
    """Preserve monetary precision. Round only displayed percentages."""
    return [{key: percentage(value) if key.endswith("_pct") else
             exact_amount(value) if isinstance(value, Decimal) else value
             for key, value in row.items()} for row in rows]


def trend_table(points):
    fields = ("market_code", "price_date", "open", "high", "low", "close", "valid", "hours",
              "mean", "native_price", "close_minus_native", "price", "change_1d_pct", "change_7d_pct",
              "ma7", "ma30", "volatility_7d_pct", "raw_price", "revision", "request_id",
              "received_at", "wire_sha256", "daily_sha256", "native_revision",
              "native_request_id", "native_received_at", "native_wire_sha256", "native_daily_sha256",
              "valid_sample_count", "observed_sample_count",
              "first_observed_at", "last_observed_at")
    return analytic_table([{k: p[k] for k in fields if k in p
             and not ("close" in p and k in {"price", "raw_price"}) and (
        not k.endswith("_sample_count") or p[k] is not None)} for p in points])


_TREND_METRICS = {
    "change_1d_pct": ("1 日涨跌幅", "1-day change", "one-day percentage change"),
    "change_7d_pct": ("7 日涨跌幅", "7-day change", "seven-day percentage change"),
    "volatility_7d_pct": ("7 日波动率", "7-day volatility", "seven-day sample volatility"),
    "ma7": ("7 日均价（USD）", "7-day MA (USD)", "seven-day moving average"),
    "ma30": ("30 日均价（USD）", "30-day MA (USD)", "30-day moving average"),
}


def _focus(question):
    """Select a displayed metric only. The model cannot set SQL parameters."""
    text = question.casefold()
    # A number in a weapon name (such as AK-47) is not a requested horizon.
    periods = set(re.findall(r"(?<!\d)(\d+)\s*-?\s*(?:天|日|days?\b)", text))
    periods.update(re.findall(r"\bma\s*(\d+)\b", text))
    if re.search(r"波动|volatility", text):
        return "volatility_7d_pct" if not periods or periods == {"7"} else None
    if re.search(r"均价|均线|移动平均|moving average|\bma\s*(7|30)", text):
        if periods == {"30"}:
            return "ma30"
        if periods == {"7"}:
            return "ma7"
    if re.search(r"涨|跌|变化|change|return", text):
        if periods == {"1"} or re.search(r"24\s*(?:小时|hours)|昨日|yesterday", text):
            return "change_1d_pct"
        if periods == {"7"} or re.search(r"一周|week", text):
            return "change_7d_pct"
    return None


def explanation_topic(question, tool):
    """Ask for methodology, without giving the explainer prices or asking it for a quote."""
    if tool in ("price_trends", "observed_trends"):
        source = ("primary candle closes derived from hourly prices" if tool == "price_trends"
                  else "the project's daily observed listing asks")
        key = _focus(question)
        metric = _TREND_METRICS[key][2] if key else "trend metrics"
        return (f"Explain how {metric} is calculated for {source}, including the required dates "
                "and the missing-data rule. Give the formula or definition only.")
    if tool == "market_spread":
        return ("Explain which markets qualify and how the lowest ask, absolute USD spread and "
                "relative spread are determined. Give the eligibility rules and formulas only.")
    return question


def _trend_summary(points, key, title, day, lang):
    label = _TREND_METRICS[key][0 if lang == "zh" else 1]
    values = []
    for point in points:
        value = point[key]
        if value is None:
            shown = "数据不足" if lang == "zh" else "insufficient data"
        elif key.endswith("_pct"):
            shown = percentage(value)
        else:
            shown = f"{value:.4f}" if value >= 1 else exact_amount(value)
        values.append(f"{market_label(point['market_code'], lang)} {shown}")
    return f"{title} · {day} UTC · {label}\n\n" + "　·　".join(values)


def _trend_answer(tools, selected, source, lang, question):
    today = datetime.now(timezone.utc).date()
    primary = source == "candles"
    if primary:
        points = candle_trends(tools.candle_daily(selected), 1, as_of=today)
        if points:
            points = compare_daily(points, tools.provider_daily(selected))
    else:
        raw = tools.trend_observations(selected, 1, today)
        points = daily_trends(raw, source, 1, as_of=today)
    if not points:
        return "", []
    day = points[0]["price_date"]
    changes = sum(p["change_7d_pct"] is not None for p in points)
    if lang == "zh":
        title = "小时汇总日线（按收盘价计算）" if primary else "每日采集均价"
        message = (f"{title}截至 {day} UTC，有 {changes} 个市场可计算 7 日涨跌幅。"
                   "均价需连续 7 或 30 天，波动率需连续 7 个日收益率。缺少数据的指标留空。")
    else:
        title = "Daily closes from hourly history" if primary else "Daily observed asks"
        message = (f"{title} through {day} UTC. {changes} markets have a 7-day change. "
                   "Averages need 7 or 30 consecutive days and volatility needs 7 consecutive daily returns.")
    key = _focus(question)
    rows = trend_table(points)
    if key:
        message = _trend_summary(points, key, title, day, lang)
        # Keep the requested result visible even on narrow evidence tables.
        rows = [{"market_code": r["market_code"], "price_date": r["price_date"], key: r[key], **r}
                for r in rows]
    return message, rows


def spread_summary(spread, lang):
    amount, relative = exact_amount(spread["spread_usd"]), percentage(spread["spread_pct"])
    if lang == "zh":
        return f"最高与最低卖价相差 {amount} 美元，相当于最低卖价的 {relative}。"
    return f"The highest and lowest asks differ by {amount} USD ({relative} of the lowest ask)."


def daily_table(rows):
    return [{key: exact_amount(value) if key.endswith("_ask") else value
             for key, value in row.items()} for row in rows]


def provider_table(rows):
    result = []
    for row in rows[:5]:
        span = (row["last_day"] - row["first_day"]).days
        if not 0 <= span < 30:
            raise ValueError("Invalid provider window")
        lineage = daily_lineage(row)
        for offset in range(span + 1):
            date_key = row["last_day"] - timedelta(days=offset)
            receipt = lineage[date_key]
            day = date_key.isoformat()
            price, volume, rolling = row["samples"].get(day, (None, None, None))
            result.append({"utc_date": day, "market": row["market_code"],
                           "provider_price_usd": exact_amount(price), "volume": volume,
                           "volume_24h": rolling, **receipt, "received_at": str(receipt["received_at"])})
    return result


def local_route(question):
    if re.search(r"spread|price gap|价差|差价|相差多少", question, re.I):
        return "market_spread"
    if re.search(r"原生日线|原生日价|native daily", question, re.I):
        return "provider_daily"
    if re.search(r"k\s*线|收盘|开盘|蜡烛图|candlestick|ohlc|daily close|主日线", question, re.I):
        return "price_trends"
    if re.search(r"trend|volatility|moving average|\bma\s*(7|30)\b|price change|"
                 r"趋势|波动|涨跌|涨幅|跌幅|移动均|移动平均|均线|价格变化|涨了|跌了", question, re.I):
        if re.search(r"observed|collect|采集|观测|挂单|卖价", question, re.I):
            return "observed_trends"
        return "price_trends"
    if re.search(r"provider|openskin history|openskin\s*历史|历史回填|供应商", question, re.I):
        return "provider_daily"
    if "日线" in question:
        return "price_trends"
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
    if name in ("price_trends", "observed_trends"):
        source = "candles" if name == "price_trends" else "observed"
        message, rows = _trend_answer(tools, selected, source, lang, question)
    elif name == "daily_prices":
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
        if name == "market_spread":
            spread = compare_markets(raw)
            if spread is not None:
                message += " " + spread_summary(spread, lang)
                rows = analytic_table([spread])
            else:
                message += (" 暂不能核实价差。" if lang == "zh" else " No verifiable spread.")
    if not rows:
        message = "没有匹配的数据库记录。" if lang == "zh" else "No matching SQL evidence is available."
    return {"tool": name, "routing": routing, "model_error": model_error, "answer": message, "rows": rows,
            "docs": retrieve_docs(question, lang=lang)}
