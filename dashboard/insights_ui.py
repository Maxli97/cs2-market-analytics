"""Private bilingual V3 research. Prices always originate in the bounded reader."""
from datetime import datetime, timezone

import streamlit as st

from dashboard.display import market_label, status_label, timestamp
from dashboard.forecast import HORIZONS, compare_windows, reduction
from dashboard.insight_charts import anomaly_chart, backtest_chart
from dashboard.item_names import item_label
from dashboard.market_analysis import anomalies, liquidity, panel
from dashboard.screeners import screen
from dashboard.sql_tools import exact_amount
from src.openskin_bulk import MARKETS


def _number(amount):
    if amount is None:
        return "—"
    if amount == 0:
        return "0"
    return f"{amount:,.4f}" if abs(amount) >= 1 else f"{amount:.5g}"


def _pct(value):
    return "—" if value is None else f"{value:+.2f}%"


def _table(rows):
    st.dataframe(rows, width="stretch", hide_index=True)


def _label(h, t):
    return t("下一次收盘", "Next close") if h == 1 else t("第 7 天收盘", "Day 7 close")


def _forecast_card(report, t, short=None):
    h, current, scores = report["horizon"], report["current"], report["scores"]
    title = _label(h, t)
    with st.container(border=True):
        st.markdown(f"**{title}**　·　{current['target']} UTC")
        if current["estimate"] is None:
            reasons = {
                "stale": t("等待昨日的完整日线版本。", "Waiting for yesterday's daily publication."),
                "gap": t("最近 4 天缺少有效收盘价。", "Four consecutive recent closes are required."),
                "training": t("可用训练样本少于 8 个。", "Fewer than 8 training pairs."),
                "evaluation": t("可回测日期少于 3 天。", "Fewer than 3 evaluation dates."),
            }
            st.markdown(t("**暂不预测**", "**Estimate withheld**"))
            st.caption(reasons[current["reason"]])
        else:
            change = (current["estimate"] / current["origin_close"] - 1) * 100
            st.markdown(f"### {_number(current['estimate'])} USD　{_pct(change)}")
            st.caption(t(f"不变基线 {_number(current['origin_close'])} USD · 训练 {current['train_count']} 组",
                         f"Persistence {_number(current['origin_close'])} USD · {current['train_count']} training pairs"))
            st.caption(t("使用收益率、波动率和日成交量", "Uses returns, volatility and daily volume")
                       if current["uses_volume"] else
                       t("使用收益率和波动率，未使用成交量", "Uses returns and volatility without volume."))
        if short:
            short_price = short["current"]["estimate"]
            st.caption(t(f"原 30 天模型 · {_number(short_price)} USD",
                         f"Original 30-day model · {_number(short_price)} USD") if short_price is not None
                       else t("原 30 天模型 · 样本不足或尚未更新", "30-day model · Insufficient or stale history"))
        if scores:
            model, base = scores["model_mae"], scores["baseline_mae"]
            verdict = (t("模型误差较低", "Lower model error") if model < base else
                       t("基线误差较低", "Lower baseline error") if base < model else t("误差相同", "Equal errors"))
            st.caption(t(f"{scores['count']} 个回测日 · {verdict}（MAE）",
                         f"{scores['count']} test dates · {verdict} (MAE)"))
        else:
            st.caption(t("尚无可比较的回测日。", "No comparable test dates yet."))


def _paired_table(trials, t):
    st.markdown(t("#### 增加历史后，误差降低了吗？", "#### Did more history reduce error?"))
    rows = []
    for h, trial in trials.items():
        short, long = trial["short"]["scores"], trial["common_scores"]
        if not long:
            continue
        rows.append({
            t("周期", "Horizon"): _label(h, t),
            t("相同目标日", "Matched dates"): long["count"],
            t("30 天 MAE", "30d MAE"): _number(short["model_mae"]),
            t("长历史 MAE", "Long MAE"): _number(long["model_mae"]),
            t("MAE 降幅", "MAE reduction"): _pct(reduction(short["model_mae"], long["model_mae"])),
            t("30 天 RMSE", "30d RMSE"): _number(short["model_rmse"]),
            t("长历史 RMSE", "Long RMSE"): _number(long["model_rmse"]),
            t("RMSE 降幅", "RMSE reduction"): _pct(reduction(short["model_rmse"], long["model_rmse"])),
            t("不变基线 MAE", "Persistence MAE"): _number(long["baseline_mae"]),
            t("30 天方向命中", "30d direction"): f"{short['direction_hits']} / {short['count']}",
            t("长历史方向命中", "Long direction"): f"{long['direction_hits']} / {long['count']}",
        })
    if rows:
        _table(rows)
    else:
        st.info(t("近 30 天没有可配对的测试日，不能计算改善幅度。", "No matched test dates in the last 30 days."))
    st.caption(t("固定同一市场、商品、起点和目标日，仅改变可用历史。降幅为正表示误差变小，负值表示变大。"
                 "30 天误差为零时不计算百分比。这里的配对天数通常少于下方的全历史回测。",
                 "Only the available history changes. A positive reduction means less error, a negative one more. "
                 "No percentage is computed for zero prior error. Matched dates are a subset of the full replay."))


def _forecasts(points, now, t):
    trials = {h: compare_windows(points, h, now.date()) for h in HORIZONS}
    reports = {h: trial["long"] for h, trial in trials.items()}
    end = points[-1]
    st.caption(t(f"数据截至 {end['price_date']} UTC · 有效小时 {end['valid']} / 24 · 查询于 {now:%Y-%m-%d %H:%M} UTC",
                 f"Data through {end['price_date']} UTC · Valid hours {end['valid']} / 24 · Checked {now:%Y-%m-%d %H:%M} UTC"))
    for column, (h, report) in zip(st.columns(2), reports.items()):
        with column:
            _forecast_card(report, t, trials[h]["short"] if len(points) > 30 else None)
    st.caption(t("实验预测。两个周期从最后一根日线起算。下一次收盘指当前 UTC 日结束时，"
                 "当天已经过去的时段不参与训练。涨跌幅相对最后收盘价。",
                 "Experimental estimates from the last daily close. The current UTC day is already in progress. "
                 "No intraday prices enter the model. Percentage changes are relative to the last close."))

    if len(points) > 30:
        _paired_table(trials, t)
    st.markdown(t("#### 全历史逐日回测 · 误差越低越好", "#### Full walk-forward replay · Lower error is better"))
    scores = []
    for h, report in reports.items():
        s = report["scores"]
        if s:
            scores.append({
                t("周期", "Horizon"): _label(h, t),
                t("回测天数", "Test dates"): s["count"],
                t("模型 MAE", "Model MAE"): _number(s["model_mae"]),
                t("基线 MAE", "Baseline MAE"): _number(s["baseline_mae"]),
                t("模型 RMSE", "Model RMSE"): _number(s["model_rmse"]),
                t("基线 RMSE", "Baseline RMSE"): _number(s["baseline_rmse"]),
                t("模型方向命中", "Direction matches"): f"{s['direction_hits']} / {s['count']}",
            })
    if not scores:
        st.info(t("这段历史不足以回测。可切换到日线更完整的市场。", "Insufficient history. Try another market."))
    else:
        _table(scores)
        st.caption(t("误差单位为美元。基线假设价格不变，模型和基线使用完全相同的目标日。方向按上涨、持平、下跌统计。",
                     "USD errors on identical target dates. The baseline holds the last close. Direction is up, flat or down."))
        available = [h for h in reports if reports[h]["pairs"]]
        h = st.radio(t("查看回测", "Inspect replay"), available, horizontal=True,
                     format_func=lambda x: _label(x, t), key="v3_replay")
        pairs = reports[h]["pairs"]
        if len(pairs) > 30:
            view = st.radio(t("图中回测点数", "Plotted test dates"), [0, 30, 90], horizontal=True,
                            format_func=lambda v: t("全部", "All") if not v else str(v),
                            key=f"v3_chart_count_{h}")
            count = min(view or len(pairs), len(pairs))
        else:
            count = len(pairs)
        data, spec = backtest_chart(pairs[-count:], t)
        st.vega_lite_chart(data, spec, width="stretch")
        with st.expander(t("逐日预测与实际收盘", "Forecasts and realized closes")):
            _table([{
                t("起点", "Origin"): p["origin"], t("目标日", "Target"): p["target"],
                t("实际收盘", "Actual"): exact_amount(p["actual"]),
                t("模型", "Model"): _number(p["estimate"]),
                t("基线", "Baseline"): exact_amount(p["origin_close"]),
                t("训练组数", "Train pairs"): p["train_count"],
                t("目标日有效小时", "Target hours"): p["target_hours"],
                t("含成交量", "Volume input"): p["uses_volume"],
                t("起点批次", "Origin request"): p["origin_request"],
                t("目标批次", "Target request"): p["target_request"],
            } for p in reversed(pairs)])
    with st.expander(t("模型、样本和限制", "Model, data and limitations"), expanded=True):
        st.write(t("用最后 3 个日对数收益率提取短期变化、平均变化和样本波动率。日成交量完整时加入该特征。"
                   "两个周期独立拟合岭回归，每次只训练目标日已经结束的样本，分别比较预测价与实际收盘价。",
                   "Two separate ridge regressions use the last daily log return, three-day mean return and "
                   "sample volatility, plus daily volume when complete. Each fit uses only labels already closed at its origin."))
        st.caption(t("最多使用 365 个自然日。以最新发布数据覆盖年档重叠日期，可能包含事后修正。"
                     "7 天目标区间可能重叠。未满 24 小时的日线取最后一个有效小时。历史表现无法保证未来效果。",
                     "Up to 365 calendar days. The latest publication replaces overlapping archive dates and may include "
                     "late corrections. Seven-day targets overlap. Partial days use the last valid hour. Historical results may not persist."))


def _detail(row, kind, t):
    if kind == "moves":
        return {t("日期", "Date"): row["price_date"], t("收盘 USD", "Close USD"): exact_amount(row["close"]),
                t("日涨跌幅", "Daily change"): _pct(row["change_pct"]),
                t("参考中位数", "Reference median"): _pct(row["center_pct"]),
                t("偏离阈值（百分点）", "Cutoff (pp)"): _number(row["threshold_pp"]),
                t("有效小时", "Valid hours"): row["valid"],
                t("日成交量", "Daily volume"): row.get("volume"),
                t("成交量 / 前7日均量", "Volume / prior 7d mean"): _number(row["volume_ratio"]),
                t("收盘价批次", "Close request"): row.get("request_id")}
    if kind in ("volume", "volume7"):
        label = t("7 天成交量", "7-day volume") if kind == "volume7" else t("当日成交量", "Daily volume")
        return {label: int(row["volume"]),
                t("活跃天数", "Active days"): row["active_days"], t("截至", "Through"): row["last_day"],
                t("版本", "Revision"): row["revision"]}
    return {t("买价 USD", "Bid USD"): exact_amount(row["bid"]),
            t("卖价 USD", "Ask USD"): exact_amount(row["ask"]),
            t("买卖差 USD", "Spread USD"): exact_amount(row["spread"]),
            t("占中间价比例", "Spread / midpoint"): "—" if row["relative_pct"] is None else f"{row['relative_pct']:.2f}%"}


def _choose(names):
    index = st.session_state.get("v3_pick")
    if type(index) is int and 0 <= index < len(names):
        name = names[index]
        st.session_state.update(item_search=name[:150], _last_search=name[:150], item_variant=name)
        st.session_state.pop("v3_pick", None)


def _screen(tools, kind, market, lang, t):
    descriptions = {
        "volume": t("查看 Steam 单日成交量前 20", "Top 20 by daily Steam volume"),
        "volume7": t("查看 Steam 7 天成交量前 20", "Top 20 by seven-day Steam volume"),
        "spreads": t("查看该市场相对买卖差最小的 20 件商品", "20 narrowest percentage spreads"),
        "moves": t("在该市场涨跌幅绝对值前 50 中检测异常", "Check the 50 largest absolute moves"),
    }
    if not st.button(descriptions[kind], key="v3_screen_" + kind):
        return
    try:
        rows = screen(tools, kind, market)
    except Exception:
        st.warning(t("筛选未完成，请稍后重试。", "The screen could not finish. Try again later."))
        return
    if not rows:
        if kind == "volume7":
            st.info(t("本期没有连续报告 7 天且合计大于零的商品。可查看单日榜。",
                      "No item has seven reported dates with positive total volume. Try the daily board."))
        else:
            st.info(t("本次筛选未找到符合条件的商品。", "No qualifying items in this screen."))
        return
    names = [r["market_hash_name"] for r in rows]
    labels = [item_label(name, lang) for name in names]
    _table([{t("商品", "Item"): labels[i], **_detail(row, kind, t),
             t("原名", "Original name"): names[i]} for i, row in enumerate(rows)])
    if kind == "spreads":
        st.caption(t("报价会过期，请重新查询以核实时效。", "Quotes expire. Rerun to recheck freshness.") +
                   " " + timestamp(rows[0]["checked_at"], lang))
    st.selectbox(t("切换到榜中商品", "Inspect an item"), list(range(len(names))),
                 index=None, key="v3_pick", format_func=lambda i: labels[i],
                 placeholder=t("按商品选择", "Choose an item"), on_change=_choose, args=(names,))


def _anomalies(points, tools, market, lang, t):
    findings = anomalies(points)
    flagged = [p for p in findings if p["flag"]]
    checked = sum(p["flag"] is not None for p in findings)
    st.markdown(t(f"#### 异常标记 {len(flagged)} 天　·　可检测 {checked} 天",
                  f"#### {len(flagged)} flagged days · {checked} testable days"))
    st.caption(t("橙色菱形表示异常，绿色为正常范围，灰色为样本不足。价格缺失处断线。",
                 "Orange diamonds flag unusual changes. Green is within range. Gray means insufficient data. Gaps break the line."))
    if any(p["close"] is not None for p in findings):
        data, spec = anomaly_chart(findings, t)
        st.vega_lite_chart(data, spec, width="stretch")
    if flagged:
        _table([_detail(p, "moves", t) for p in reversed(flagged)])
    elif checked:
        st.info(t("可检测的日期均未越过阈值。", "No tested date crossed the threshold."))
    else:
        st.info(t("数据不足，没有可检测日期。", "Insufficient data for any testable date."))
    st.caption(t("用此前 14 天内至少 10 个有效日涨跌幅作参考。偏离中位数达到 5 个百分点且达到 "
                 "3.5 倍稳健标准差（1.4826 × 中位绝对偏差）时标记。成交量倍数仅在前 7 天都有数据且均量大于零时计算。"
                 "低覆盖也可能造成跳价，异常标记不说明原因。",
                 "Uses at least 10 valid returns from the prior 14 days. Flags deviations of at least 5 percentage points "
                 "and 3.5 × 1.4826 × median absolute deviation. Volume ratios need seven reports and a positive prior mean. "
                 "Thin coverage can produce jumps. A flag does not identify the cause."))
    st.divider()
    st.markdown(t("**全市场筛选 · 最近一期**", "**Market screen · Last published date**"))
    _screen(tools, "moves", market, lang, t)


def _liquidity(item, quotes, markets, tools, market, lang, t):
    rows = liquidity(item, quotes, markets)
    reasons = {
        "paired": t("买卖两侧合格", "Eligible pair"),
        "missing_bid": t("缺少有效买价", "No valid bid"),
        "unsupported_bid": t("来源未提供买价", "Bid not supplied"),
        "crossed": t("买价高于卖价，已排除", "Crossed pair excluded"),
    }
    st.markdown(t("#### 当前买卖价差 · 同一商品的五个市场", "#### Current bid–ask spreads across five markets"))
    _table([{t("市场", "Market"): market_label(p["market_code"], lang), **_detail(p, "spreads", t),
             t("状态", "Status"): reasons.get(p["reason"], status_label(p["reason"], lang)),
             t("来源更新", "Source update"): timestamp(p["source_updated_at"], lang),
             t("采集时间", "Collection"): timestamp(p["observed_at"], lang),
             t("查询时间", "Checked"): timestamp(p["checked_at"], lang),
             t("批次编号", "Batch ID"): p["batch_id"]} for p in rows])
    st.caption(t("仅计算同一市场同一批次的合格美元报价。相对买卖差为（卖价 − 买价）除以两者中间价。"
                 "价差较小不能保证交易速度、深度或成交。",
                 "Uses eligible USD quotes from the same market and batch. Divide ask minus bid by the midpoint. "
                 "A narrow spread does not establish depth or execution speed."))
    st.markdown(t("#### Steam · 近 7 个日历日的成交活跃度", "#### Steam · Activity over the last seven dates"))
    _table([{t("市场", "Market"): market_label(p["market_code"], lang),
             t("有报告天数", "Reported days"): p["reported_days"],
             t("有成交天数", "Active days"): p["active_days"],
             t("已报成交量合计", "Reported units"): p["volume"],
             t("已报日期日均量", "Mean on reported days"): _number(p["volume_mean"])}
            for p in rows if p["market_code"] == "steam"])
    st.caption(t("仅 Steam 原生日线的 volume 有明确的成交量定义。其余市场保留来源字段，暂不作为成交量。"
                 "未报告与零成交分开，滚动 24 小时量不相加。报告不足 7 天时合计只覆盖已有日期。",
                 "Only Steam has documented traded units. Other volume fields are preserved but excluded. "
                 "Missing is distinct from zero. Rolling 24-hour volume is excluded. Totals can be partial."))
    stats = next(p for p in rows if p["market_code"] == "steam")
    n, r = stats["paired_days"], stats["association"]
    if r is None:
        st.caption(t(f"Steam 近 30 天有 {n} 天同时具备成交量和日涨跌幅。至少要有 10 对且两组数值均有变化，才计算相关性。",
                     f"{n} paired Steam dates over 30 days. Correlation needs at least 10 pairs and variation in both series."))
    else:
        st.caption(t(f"Steam 近 30 天的日成交量与当日涨跌幅绝对值的相关系数为 {r:+.2f}（{n} 天）。相关性不能说明因果关系。",
                     f"Steam volume vs absolute daily change over 30 days · Pearson r = {r:+.2f} ({n} paired days). "
                     "This association does not establish causality."))
    st.divider()
    st.markdown(t("**跨商品比较**", "**Compare items**"))
    labels = {"spreads": market_label(market, lang) + t(" 相对买卖差", " relative spread"),
              "volume": t("Steam 单日成交量", "Steam daily volume"),
              "volume7": t("Steam 完整 7 天成交量", "Steam seven-day volume")}
    view = st.radio(t("比较依据", "Criterion"), list(labels), horizontal=True,
                    format_func=labels.get, key="v3_criterion")
    if view == "spreads" and market == "skinport":
        st.info(t("此来源不提供买价。", "This source does not provide a bid."))
    else:
        _screen(tools, view, market if view == "spreads" else "steam", lang, t)


def render_insights(item, quotes, candles, native, tools, lang, t):
    now = datetime.now(timezone.utc)
    try:
        markets = panel(item, candles, native, now.date())
    except (ValueError, KeyError, ArithmeticError):
        st.warning(t("日线来源未通过一致性核对，暂不分析。", "Daily source checks failed. Analysis withheld."))
        return
    sections = {"forecast": t("价格预测与回测", "Forecasts & backtests"), "moves": t("异常检测", "Anomalies"),
                "liquidity": t("流动性", "Liquidity")}
    left, right = st.columns([3, 1])
    mode = left.radio(t("分析内容", "Analysis"), list(sections), format_func=sections.get,
                      key="v3_view", horizontal=True)
    best = max(MARKETS, key=lambda m: sum(p["close"] is not None for p in markets.get(m, ())))
    market = right.selectbox(t("分析市场", "Analysis market"), MARKETS, index=MARKETS.index(best),
                             key="v3_market", format_func=lambda m: market_label(m, lang))
    points = markets.get(market, [])
    st.subheader(item_label(item, lang))
    if points:
        end = points[-1]
        st.caption(f"{market_label(market, lang)}　·　{points[0]['price_date']} – {end['price_date']} UTC　·　" +
                   t(f"日线版本 {end['revision']} · 有效收盘 {sum(p['close'] is not None for p in points)} / {len(points)} 天",
                     f"Revision {end['revision']} · {sum(p['close'] is not None for p in points)} / {len(points)} closes"))
    if mode == "liquidity":
        _liquidity(item, quotes, markets, tools, market, lang, t)
    elif not points:
        st.info(t("没有此市场的日线，无法计算。", "No daily series available for this market."))
    elif mode == "moves":
        _anomalies(points, tools, market, lang, t)
    else:
        _forecasts(points, now, t)
