"""Interactive views over the same bounded evidence used by the research tools."""
from collections import Counter
from datetime import datetime, timezone

import streamlit as st

from dashboard.candle_chart import candle_chart
from dashboard.candles import candle_trends, compare_daily
from dashboard.display import display_rows, market_label, timestamp
from dashboard.item_names import item_label
from dashboard.rankings import rankings
from dashboard.research import analytic_table, percentage, trend_table
from dashboard.sql_tools import exact_amount
from dashboard.trends import daily_trends
from dashboard.year_history import frozen_pair
from src.openskin_bulk import MARKETS


def _plot(points, t):
    # Keep calendars and discontinuities explicit. Only the plotting coordinate
    # uses a float. Tooltips and evidence use the decimal representation.
    labels = {"price": t("日价", "Daily price"), "ma7": t("7 日均价", "7-day MA"),
              "ma30": t("30 日均价", "30-day MA")}
    records = [
        {"date": f"{p['price_date']}T00:00:00Z", "day": str(p["price_date"]),
         "series": label, "segment": p["segment"], "exact": exact_amount(p[key]),
         "amount": float(p[key]) if p[key] is not None else None}
        for p in points for key, label in labels.items()
    ]
    day, value = t("日期（UTC）", "Date (UTC)"), t("价格（USD）", "Price (USD)")
    st.vega_lite_chart(records, {
        "height": 315,
        "mark": {"type": "line", "point": {"filled": True, "size": 38}, "strokeWidth": 2.2},
        "encoding": {
            "x": {"field": "date", "type": "temporal", "title": day, "scale": {"type": "utc"},
                  "axis": {"format": "%m-%d", "tickCount": min(len(points), 9)}},
            "y": {"field": "amount", "type": "quantitative", "title": value, "scale": {"zero": False}},
            "color": {"field": "series", "type": "nominal", "title": None,
                      "legend": {"orient": "bottom"},
                      "scale": {"domain": list(labels.values()), "range": ["#57DDB3", "#65ACFF", "#FFC668"]}},
            "detail": {"field": "segment", "type": "nominal"},
            "tooltip": [{"field": "day", "type": "nominal", "title": day},
                        {"field": "series", "type": "nominal", "title": t("指标", "Metric")},
                        {"field": "exact", "type": "nominal", "title": value}],
        }
    }, use_container_width=True)


def render_trends(tools, selected, provider_rows, lang, t, candle_rows, archive):
    st.subheader(t("价格趋势", "Price trends"))
    first, second, third = st.columns([2, 1, 1])
    sources = {"candles": t("主日线 · 小时价格汇总", "Primary · Hourly rollup"),
               "provider": t("原生日线 · 交叉验证", "Native daily · Cross-check"),
               "observed": t("每日采集均价", "Daily observed asks")}
    source = first.selectbox(t("数据来源", "Data source"), list(sources),
                             format_func=sources.get, key="trend_source")
    primary = source == "candles"
    provider = source != "observed"
    options = [7, 14, 30]
    if not provider or archive:
        options += [90, 180, 365]
    if provider and archive:
        options.append("archive")
    window = third.selectbox(t("趋势范围", "Trend window"), options, index=2, key="trend_days_" + source,
                             format_func=lambda d: t("固定年档 · 365 天", "Frozen year · 365 days")
                             if d == "archive" else t(f"近 {d} 天", f"Last {d} days"))
    frozen = window == "archive"
    days = 365 if frozen else window
    today = datetime.now(timezone.utc).date()
    try:
        if frozen:
            candle_rows, provider_rows = frozen_pair(selected, archive)
        if primary:
            points = candle_trends(candle_rows, days, as_of=today)
        else:
            raw = provider_rows if provider else tools.trend_observations(selected, days, today)
            points = daily_trends(raw, source, days, as_of=today)
    except Exception:
        st.warning(t("暂时无法核对趋势数据。请稍后刷新。", "Could not verify this series. Refresh later."))
        return
    if not points:
        st.info(t("此来源暂无已结束日期的记录，请切换数据来源。",
                  "No completed dates for this source. Try the other series."))
        return
    available = sorted({p["market_code"] for p in points})
    counts = Counter(p["market_code"] for p in points if p["price"] is not None)
    best = max(available, key=counts.__getitem__)
    market = second.selectbox(t("市场", "Market"), available, index=available.index(best),
                              key="trend_market", format_func=lambda m: market_label(m, lang))
    series = [p for p in points if p["market_code"] == market]
    if primary:
        try:
            series = compare_daily(series, provider_rows)
        except ValueError:
            st.warning(t("原生日线暂时无法核验，主日线仍可查看。",
                         "Native comparison unavailable. The primary series remains available."))
            series = compare_daily(series, [])
    end = series[-1]
    period = f"{series[0]['price_date']} – {end['price_date']} UTC"
    coverage = f"{counts[market]} / {len(series)}"
    source_label = (t(f"OpenSkin 导入版本 {end['revision']}", f"OpenSkin revision {end['revision']}")
                    if provider else t("截至昨日，按有效样本数加权", "Through yesterday, weighted by valid samples"))
    if primary:
        source_label = t(f"主日线版本 {end['revision']}　·　期末有效 {end['valid']} / 24 小时",
                         f"Primary revision {end['revision']} · Final date {end['valid']} / 24 valid hours")
    st.caption(t(f"{period}　·　有效天数 {coverage}　·　{source_label}",
                 f"{period}　·　Valid dates {coverage}　·　{source_label}"))
    if frozen:
        st.caption(t("此处只展示回填时的固定年档。预测使用更新后的日线，日期重叠时以新版本为准。",
                     "Frozen archive only. Forecasts use the newer publication on overlapping dates."))
    elif provider:
        lag = (today - end["price_date"]).days - 1
        st.caption(t("主日线和原生日线每日 08:15（UTC−7）开始更新，完成核验后同步发布。",
                     "The daily refresh starts at 08:15 UTC−7. Both series publish together after checks."))
        if lag > 0:
            st.info(t(f"当前版本距最近已结束的 UTC 日期还有 {lag} 天。更新完成前仍显示已核验的数据。",
                      f"The current revision is {lag} day(s) behind the last closed UTC date. "
                      "Verified prices remain available during refresh."))
    a, b, c, d = st.columns(4)
    price = end["price"]
    amount = exact_amount(price) if price is None or price < 1 else f"{price:,.4f}"
    a.metric(t("期末收盘价（USD）", "Final close (USD)") if primary else
             t("期末日价（USD）", "End price (USD)"), amount)
    b.metric(t("1 日涨跌幅", "1-day change"), percentage(end["change_1d_pct"]))
    c.metric(t("7 日涨跌幅", "7-day change"), percentage(end["change_7d_pct"]))
    d.metric(t("7 日波动率", "7-day volatility"), percentage(end["volatility_7d_pct"]))
    if primary and counts[market]:
        chart_col, compare_col = st.columns([2, 1])
        mode = chart_col.radio(t("图表", "Chart"), ["ohlc", "line"], horizontal=True, key="candle_mode",
                               format_func=lambda x: t("日 K 线", "Candlesticks") if x == "ohlc"
                               else t("收盘价折线", "Closing prices"))
        if mode == "ohlc":
            overlay = compare_col.toggle(t("叠加原生日价", "Overlay native prices"),
                                         value=True, key="candle_native")
            data, spec = candle_chart(series, lang, native=overlay)
            legend = t("绿涨 · 红跌 · 灰平　｜　蓝线 7 日均价 · 紫线 30 日均价",
                       "Green up · Red down · Gray flat  |  Blue 7-day MA · Purple 30-day MA")
            if overlay:
                legend += t("　｜　金色菱形为原生日价", "  |  Gold diamonds show native prices")
            st.caption(legend)
            st.vega_lite_chart(data, spec, width="stretch")
        else:
            _plot(series, t)
        matched = sum(p["close_minus_native"] is not None for p in series)
        st.caption(t(f"按 UTC 日取首末有效小时价为开收盘，涨跌幅和均线按收盘价计算。"
                     f"有 {matched} 天可与同一市场的原生日价对照。两者定义可能不同，差额见下表。",
                     f"Open and close use the first and last valid hourly price per UTC day. Changes and "
                     f"averages use closes. {matched} dates have a same-market native comparison. "
                     "Definitions may differ. See the table for differences."))
    elif counts[market]:
        _plot(series, t)
    if end["price"] is None:
        st.info(t("期末当天没有正价，未用旧价格替代。可切换市场查看。",
                  "No positive price on the final date. No older price was substituted. Try another market."))
    st.caption(t("缺失与零价处断线。涨跌幅按指定日期两端的正价计算。均线须连续 7 或 30 天有价，"
                 "7 日波动率为连续 7 个日收益率的样本标准差，未年化。横轴范围只影响展示，计算会使用已有的更早数据。",
                 "Missing and zero prices break the line. Changes need positive prices at both endpoints. "
                 "Averages require 7 or 30 consecutive dates. Volatility is the sample standard deviation of "
                 "7 consecutive daily returns, without annualization. Earlier data can inform the visible window."))
    with st.expander(t("每日指标与来源", "Daily metrics and provenance")):
        st.dataframe(display_rows(trend_table(reversed(series)), lang), hide_index=True, use_container_width=True)


def _open_ranked_item(names):
    index = st.session_state.get("rank_pick")
    if type(index) is int and 0 <= index < len(names):
        name = names[index]
        st.session_state.update(item_search=name[:150], _last_search=name[:150], item_variant=name)
        st.session_state.pop("rank_pick", None)


def render_rankings(tools, lang, t):
    st.subheader(t("市场排行", "Market rankings"))
    labels = {"cheapest": t("最低卖价", "Lowest asks"), "spread": t("相对价差", "Relative spread"),
              "gainers": t("涨幅榜", "Top gainers"), "losers": t("跌幅榜", "Top losers")}
    kind = st.radio(t("选择榜单", "Ranking"), list(labels), format_func=labels.get,
                    horizontal=True, key="rank_kind")
    live = kind in ("cheapest", "spread")
    if live:
        st.caption(t("按查询时刻的最新有效卖价排序，每件商品至少需要两个合格市场。相对价差为最高与最低卖价之差除以最低卖价，未计手续费。",
                     "At least two eligible markets per item. Relative spread is the difference between "
                     "highest and lowest ask divided by the lowest ask, before fees."))
    else:
        st.caption(t("按主日线的收盘价计算涨跌幅。同一商品和市场两端都须有正价，"
                     "没有期末数据的市场不会上榜。每个市场单独排名。",
                     "Uses closing prices from the latest complete hourly rollup. Both endpoint prices "
                     "must be positive. Each item and market pair ranks separately."))
    with st.form("rank_filters_" + kind):
        market, days = None, 7
        if not live:
            a, b = st.columns(2)
            market = a.selectbox(t("限定市场", "Market"), ["all", *MARKETS], key="rank_market",
                                 format_func=lambda m: t("全部市场", "All markets") if m == "all"
                                 else market_label(m, lang))
            if market == "all":
                market = None
            days = b.selectbox(t("两端相隔", "Change interval"), [1, 7, 14], index=1,
                               key="rank_days", format_func=lambda d: t(f"{d} 天", f"{d} day(s)"))
        a, b, c = st.columns([2, 1, 1])
        search = a.text_input(t("市场原名包含（可选）", "Original name contains (optional)"),
                              placeholder="AK-47 | Redline", max_chars=150, key="rank_search")
        floor = b.text_input(t("最低卖价下限（USD）", "Minimum lowest ask (USD)") if live else
                             t("期初价下限（USD）", "Minimum start price (USD)"),
                             value="0", max_chars=20, key="rank_floor")
        limit = c.selectbox(t("显示条数", "Rows"), [10, 20, 50], index=1, key="rank_limit")
        if not st.form_submit_button(t("查询排行", "Run ranking"), type="primary"):
            return
    try:
        rows = rankings(tools, kind, days=days, market=market, search=search.strip(),
                        min_price=floor.strip(), limit=limit)
    except ValueError:
        st.warning(t("请填写非负的美元价格下限。", "Enter a non-negative USD floor."))
        return
    except Exception:
        st.warning(t("排行暂不可用，请缩小范围后重试。", "Ranking unavailable. Try a narrower filter."))
        return
    if not rows:
        st.info(t("没有符合条件的记录。请尝试其他市场或调整筛选条件。",
                  "No qualifying rows. Try another market or change the filters."))
        return
    if live:
        checked = timestamp(rows[0]["checked_at"], lang)
        st.caption(t(f"查询于 {checked}，重新查询可更新时效判断。",
                     f"Checked at {checked}. Run again to recheck freshness."))
        columns = ("low_ask", "low_markets", "high_ask", "high_markets", "spread_usd",
                   "spread_pct", "market_count")
    else:
        st.caption(f"OpenSkin · {rows[0]['start_date']} – {rows[0]['end_date']} UTC")
        columns = ("market_code", "change_pct", "start_price", "end_price", "change_usd",
                   "start_valid_hours", "end_valid_hours")
    names = [row["market_hash_name"] for row in rows]
    items = [item_label(name, lang) for name in names]
    table = [{"rank": i + 1, "item_label": items[i], **{key: row[key] for key in columns}, **row}
             for i, row in enumerate(analytic_table(rows))]
    st.dataframe(display_rows(table, lang), hide_index=True, use_container_width=True)
    st.selectbox(t("切换到榜中商品，再查看概览或趋势", "Choose an item, then view its overview or trends"),
                 list(range(len(names))), index=None, key="rank_pick",
                 placeholder=t("按排名选择商品", "Select by rank"),
                 format_func=lambda i: f"{i+1} · {items[i]}", on_change=_open_ranked_item, args=(names,))
