"""Presentation-only labels for the dashboard's read-only SQL evidence."""
from datetime import datetime, timezone


# The keys are the original SQL or tool fields. Keep IDs and exact amounts intact.
_COLUMNS = {
    "market_hash_name": ("商品原名", "Item name"),
    "market": ("市场", "Market"),
    "market_code": ("市场", "Market"),
    "ask": ("卖价", "Ask"),
    "raw_ask": ("原始卖价", "Raw ask"),
    "bid": ("买价", "Bid"),
    "currency": ("币种", "Currency"),
    "ask_state": ("卖价状态", "Ask status"),
    "usable_ask": ("可比卖价", "Eligible ask"),
    "freshness_status": ("报价时效", "Quote freshness"),
    "source_limit_s": ("来源时效上限（秒）", "Source age limit (s)"),
    "receipt_limit_s": ("采集时效上限（秒）", "Collection age limit (s)"),
    "checked_at": ("查询时间（UTC）", "Checked at (UTC)"),
    "eligible_until": ("比价有效期至（UTC）", "Eligible until (UTC)"),
    "observed_at": ("采集时间（UTC）", "Collected at (UTC)"),
    "source_updated_at": ("来源更新时间（UTC）", "Source updated at (UTC)"),
    "batch_id": ("批次编号", "Batch ID"),
    "price_date": ("统计日期（UTC）", "Observation date (UTC)"),
    "observed_sample_count": ("采集样本数", "Observed samples"),
    "valid_sample_count": ("有效样本数", "Valid samples"),
    "missing_sample_count": ("缺失样本数", "Missing samples"),
    "invalid_sample_count": ("无效样本数", "Invalid samples"),
    "mean_observed_ask": ("平均卖价（USD）", "Mean ask (USD)"),
    "min_observed_ask": ("最低卖价（USD）", "Lowest ask (USD)"),
    "max_observed_ask": ("最高卖价（USD）", "Highest ask (USD)"),
    "first_observed_ask": ("首个有效卖价（USD）", "First valid ask (USD)"),
    "last_observed_ask": ("最后有效卖价（USD）", "Last valid ask (USD)"),
    "first_observed_at": ("首次采集时间（UTC）", "First collected (UTC)"),
    "last_observed_at": ("最后采集时间（UTC）", "Last collected (UTC)"),
    "utc_date": ("日期（UTC）", "Date (UTC)"),
    "provider_price_usd": ("OpenSkin 历史价格（USD）", "OpenSkin historical price (USD)"),
    "volume": ("来源 volume（仅 Steam 确认为成交量）", "Source volume (traded units on Steam only)"),
    "volume_24h": ("滚动 24 小时交易量", "Rolling 24h volume"),
    "item_label": ("商品", "Item"),
    "rank": ("排名", "Rank"),
    "revision": ("导入版本", "Import revision"),
    "open": ("开盘（USD）", "Open (USD)"),
    "high": ("最高（USD）", "High (USD)"),
    "low": ("最低（USD）", "Low (USD)"),
    "close": ("收盘（USD）", "Close (USD)"),
    "mean": ("小时均价（USD）", "Hourly mean (USD)"),
    "valid": ("有效小时数", "Valid hours"),
    "hours": ("返回小时数", "Reported hours"),
    "native_price": ("原生日价（USD）", "Native daily price (USD)"),
    "close_minus_native": ("收盘减原生（USD）", "Close minus native (USD)"),
    "native_revision": ("原生日线版本", "Native revision"),
    "native_request_id": ("原生日线请求编号", "Native request ID"),
    "native_wire_sha256": ("原生日线响应校验值", "Native response SHA-256"),
    "native_daily_sha256": ("原生日线数据校验值", "Native daily SHA-256"),
    "native_received_at": ("原生日线接收时间（UTC）", "Native receipt (UTC)"),
    "daily_sha256": ("日线校验值（SHA-256）", "Daily SHA-256"),
    "start_valid_hours": ("期初有效小时", "Valid start hours"),
    "end_valid_hours": ("期末有效小时", "Valid end hours"),
    "start_hours": ("期初返回小时", "Reported start hours"),
    "start_request_id": ("期初请求编号", "Start request ID"),
    "start_wire_sha256": ("期初响应校验值", "Start response SHA-256"),
    "end_hours": ("期末返回小时", "Reported end hours"),
    "raw_price": ("原始日价（USD）", "Raw daily price (USD)"),
    "price": ("有效日价（USD）", "Valid daily price (USD)"),
    "ma7": ("7 日均价（USD）", "7-day MA (USD)"),
    "ma30": ("30 日均价（USD）", "30-day MA (USD)"),
    "change_1d_pct": ("1 日涨跌幅", "1-day change"),
    "change_7d_pct": ("7 日涨跌幅", "7-day change"),
    "volatility_7d_pct": ("7 日波动率", "7-day volatility"),
    "start_price": ("期初价（USD）", "Start price (USD)"),
    "end_price": ("期末价（USD）", "End price (USD)"),
    "start_date": ("期初日期（UTC）", "Start date (UTC)"),
    "end_date": ("期末日期（UTC）", "End date (UTC)"),
    "change_usd": ("涨跌额（USD）", "Change (USD)"),
    "change_pct": ("涨跌幅", "Change"),
    "low_markets": ("最低价市场", "Lowest markets"),
    "high_markets": ("最高价市场", "Highest markets"),
    "low_ask": ("最低卖价（USD）", "Lowest ask (USD)"),
    "high_ask": ("最高卖价（USD）", "Highest ask (USD)"),
    "market_count": ("可比市场数", "Eligible markets"),
    "spread_usd": ("价差（USD）", "Spread (USD)"),
    "spread_pct": ("相对价差", "Relative spread"),
    "oldest_source_at": ("最早来源时间（UTC）", "Oldest source (UTC)"),
    "newest_source_at": ("最新来源时间（UTC）", "Newest source (UTC)"),
    "request_id": ("请求编号", "Request ID"),
    "received_at": ("接收时间（UTC）", "Received at (UTC)"),
    "wire_sha256": ("原始响应校验值（SHA-256）", "Raw response SHA-256"),
}

_MARKETS = {
    "buff": ("BUFF163", "BUFF163"),
    "csfloat": ("CSFloat", "CSFloat"),
    "skinport": ("Skinport", "Skinport"),
    "steam": ("Steam", "Steam"),
    "youpin": ("悠悠有品", "YouPin"),
}

_STATUS = {
    "positive": ("正数", "Positive"),
    "zero": ("零价", "Zero"),
    "negative": ("负数", "Negative"),
    "missing": ("字段缺失", "Missing field"),
    "null": ("空值", "Null value"),
    "fresh": ("符合时效要求", "Within age limits"),
    "absent_latest_batch": ("最新批次未收录", "Absent from latest batch"),
    "unverified_observation": ("采集记录未核实", "Unverified observation"),
    "unavailable": ("无可用报价", "Quote unavailable"),
    "unsupported_currency": ("币种不支持", "Unsupported currency"),
    "future_timestamp": ("时间戳超前", "Future timestamp"),
    "stale_observation": ("采集记录已过期", "Collection too old"),
    "stale_source": ("来源报价已过期", "Source quote too old"),
    "unknown": ("时效未知", "Unknown freshness"),
}

_TOOLS = {
    "latest_prices": ("最新报价", "Latest quotes"),
    "daily_prices": ("每日卖价统计", "Daily ask statistics"),
    "provider_daily": ("OpenSkin 历史日线", "OpenSkin daily history"),
    "price_trends": ("K 线与收盘价趋势", "Candles and closing trends"),
    "observed_trends": ("每日采集趋势", "Observed ask trends"),
    "market_spread": ("跨市场价差", "Cross-market spread"),
    "local rules": ("本地规则", "Local rules"),
    "local fallback": ("已切换至本地查询", "Local fallback"),
    "OpenAI tool selection": ("OpenAI 选择查询工具", "OpenAI tool selection"),
    "Bedrock tool selection": ("Bedrock 选择查询工具", "Bedrock tool selection"),
}

_ERRORS = {
    "approval_required": ("AI 授权缺失或已失效", "AI approval required or expired"),
    "account_verification": ("账号待验证", "Account verification required"),
    "budget_or_pause": ("预算不足或服务暂停", "Budget unavailable or service paused"),
    "disabled": ("服务未启用", "Service disabled"),
    "iam": ("访问权限不足", "Access denied"),
    "input_too_large": ("输入内容过长", "Input too long"),
    "invalid_request": ("请求无效", "Invalid request"),
    "invalid_response": ("回答未通过校验", "Response validation failed"),
    "invalid_usage": ("用量记录异常", "Invalid usage information"),
    "no_evidence": ("缺少文档依据", "No supporting documentation"),
    "provider_error": ("模型服务出错", "Model service error"),
    "quota": ("已达到用量上限", "Usage limit reached"),
    "throttled": ("请求过于频繁", "Too many requests"),
    "unavailable": ("服务暂不可用", "Service unavailable"),
    "unsupported_model": ("不支持此模型", "Unsupported model"),
    "unknown": ("未知错误", "Unknown error"),
}


def _label(labels, key, lang):
    if key not in labels:
        return key
    return labels[key][0 if lang == "zh" else 1]


def market_label(code, lang):
    return _label(_MARKETS, code, lang)


def tool_label(value, lang):
    return _label(_TOOLS, value, lang)


def status_label(value, lang):
    return _label(_STATUS, value, lang)


def error_label(code, lang):
    """Never display a raw provider message, even for unexpected error codes."""
    return _label(_ERRORS, code if code in _ERRORS else "unknown", lang)


def timestamp(value, lang):
    """Present typed SQL timestamps and ISO strings from evidence in UTC."""
    if value in (None, "None", "—", ""):
        return "未提供" if lang == "zh" else "Not supplied"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    if not isinstance(value, datetime) or value.utcoffset() is None:
        return str(value)
    return value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(sep=" ") + " UTC"


def _cell(field, value, lang):
    if field in {"low_markets", "high_markets"}:
        return ("、" if lang == "zh" else ", ").join(market_label(k, lang) for k in value)
    if field in {"market_code", "market"}:
        return market_label(value, lang)
    if field in {"ask_state", "freshness_status"}:
        return status_label(value, lang)
    if field in _COLUMNS and (field.endswith("_at") or field == "eligible_until"):
        return timestamp(value, lang)
    return value


def display_rows(rows, lang):
    """Localize table copies only, after calculations and citation checks."""
    return [{_label(_COLUMNS, field, lang): _cell(field, value, lang)
             for field, value in row.items()} for row in rows]
