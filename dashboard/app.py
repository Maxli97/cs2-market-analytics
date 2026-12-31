"""Streamlit market research workspace. Run: streamlit run dashboard/app.py."""

from datetime import datetime

import streamlit as st

from dashboard.assistant import comparison_answer, price_evidence
from dashboard.access import active, ai_access
from dashboard.analytics_ui import render_rankings, render_trends
from dashboard.display import display_rows, error_label, market_label, status_label, timestamp, tool_label
from dashboard.item_names import item_label, search_items
from dashboard.insights_ui import render_insights
from dashboard.favorite_ui import private, shortcut
from dashboard.ops_ui import render as render_ops
from dashboard.project_ai import ProjectAI
from dashboard.rankings import compare_markets
from dashboard.risk_ui import render_center, render_entry
from dashboard.research import answer, daily_table, explanation_topic, provider_table, inference_error, spread_summary
from dashboard.sql_tools import ReadOnlyTools, exact_amount
from dashboard.traffic import allow_rerun
from dashboard.watch import render_watch
from dashboard.year_history import extend_pair


state = st.session_state
if "ui_language" not in state:
    state["ui_language"] = "简体中文"
lang = "en" if state["ui_language"] == "English" else "zh"


def t(zh, en):
    return zh if lang == "zh" else en


st.set_page_config(page_title=t("OpenSkin 市场观察", "OpenSkin Observatory"), page_icon="◈", layout="wide")
st.markdown("""<style>
html, body, [class*="css"], .stApp {font-family:'Segoe UI','Microsoft YaHei','PingFang SC',Arial,sans-serif;}
.stApp {background:radial-gradient(ellipse at 85% 0%,#15302f 0%,#10171f 40%,#0b1119 80%);color:#e4edf5;}
[data-testid="stAppDeployButton"],[data-testid="stMainMenu"]{display:none;}
[data-testid="stHeader"]{background:transparent;height:2.6rem;}
.block-container{padding-top:3.2rem;max-width:1480px;}
[data-testid="stSidebar"]{background:#0b1119;border-right:1px solid #233240;}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"],
[data-testid="stWidgetLabel"],[data-testid="stWidgetLabel"] p,
[data-testid="stRadio"] label p,.stTabs [role="tab"]{color:#d4e0ed;}
[data-testid="stCaptionContainer"] p{color:#aabed1;}
[data-testid="stSidebar"] hr,.block-container hr{margin:0.6rem 0;border-color:#2b3d4c;}
h1{letter-spacing:-.6px;font-weight:700!important;}
h2,h3{letter-spacing:0;}
[data-testid="stMetricValue"]{font-size:1.8rem;color:#7ee6c0;}
[data-testid="stMetricLabel"]{color:#94a8b9;}
[data-testid="stVerticalBlockBorderWrapper"]>div{border-color:#283642!important;border-radius:16px!important;}
.eyebrow{font-size:11px;text-transform:uppercase;letter-spacing:3px;color:#7ee6c0;margin-bottom:12px;}
.hero-note{color:#93a7b8;font-size:17px;max-width:820px;line-height:1.6;margin-bottom:24px;}
.market-tag{font-size:11px;letter-spacing:2px;color:#a3b7c8;font-weight:700;}
.stTabs [data-baseweb="tab-list"]{gap:24px;border-bottom:1px solid #263441;}
.stTabs [aria-selected="true"]{color:#7ee6c0!important;}
footer{visibility:hidden;}
</style>""", unsafe_allow_html=True)

st.sidebar.radio("语言 / Language", ["简体中文", "English"], key="ui_language", horizontal=True)
if not allow_rerun(state):
    st.warning(t("操作过于频繁，请等 10 秒再试。", "Too many requests. Wait 10 seconds and retry."))
    st.button(t("重试", "Retry"))
    st.stop()
tools = ReadOnlyTools()


def clock(value):
    # Cards use whole seconds. The corresponding evidence tables retain precision.
    return timestamp(value.replace(microsecond=0) if isinstance(value, datetime) else value, lang)


def show_table(records):
    st.dataframe(display_rows(records, lang), use_container_width=True, hide_index=True)


def show_chart(records):
    """Keep the time axis in UTC even when the browser uses a local timezone."""
    import pandas as pd

    chart = pd.DataFrame([{
        "time": row["observed_at"],
        "market": market_label(row["market_code"], lang),
        "amount": float(row["ask"]),
        "exact": exact_amount(row["ask"]),
        "collected": clock(row["observed_at"]),
    } for row in records])
    date_title = t("采集时间（UTC）", "Collection time (UTC)")
    price_title = t("卖价（USD）", "Observed ask (USD)")
    market_title = t("市场", "Market")
    st.vega_lite_chart(chart, {
        "height": 350,
        "mark": {"type": "circle", "opacity": 0.75, "size": 55},
        "encoding": {
            "x": {"field": "time", "type": "temporal", "title": date_title,
                  "scale": {"type": "utc"}, "axis": {"format": "%m-%d %H:%M"}},
            "y": {"field": "amount", "type": "quantitative", "title": price_title,
                  "scale": {"zero": False}},
            "color": {"field": "market", "type": "nominal", "title": market_title,
                      "legend": {"orient": "bottom"}},
            "tooltip": [{"field": "market", "type": "nominal", "title": market_title},
                        {"field": "collected", "type": "nominal", "title": date_title},
                        {"field": "exact", "type": "nominal", "title": price_title}],
        }
    }, use_container_width=True)


def read_tool(name, *args):
    # Every rerun rechecks the publication gate and the database clock.
    return getattr(tools, name)(*args)


def stop_item_view():
    watch = state.get("_price_watch")
    if watch and (watch.rules or watch.events):
        render_watch(None, lang, tools)
    st.stop()


with st.sidebar:
    st.markdown(t("### ◈ OpenSkin\n**市场观察**", "### ◈ OpenSkin\n**OBSERVATORY**"))
    st.caption(t("CS2 市场行情分析", "CS2 MARKET INTELLIGENCE"))
    st.caption(t("开放时间 07:00–19:00（UTC−7）", "Open 07:00–19:00 (UTC−7)"))
    st.divider()
    st.markdown(t("**查询范围**", "**Research workspace**"))
    st.caption(t("五个交易市场 · 全部饰品变体 · 可追溯的采集记录",
                 "Five marketplaces · Full item variants · Auditable observations"))
    st.divider()
    st.markdown(t("**数据说明**", "**Data principles**"))
    st.caption(t("卖价指在售挂单价格，实际成交价可能不同。缺失值留空。来源更新与采集时间分别判断。",
                 "Asks reflect listings. Missing values remain missing. Source age and collection age are separate."))
    st.caption(t("所有时间均为 UTC。保留来源币种，不另行换汇。",
                 "All timestamps UTC. No project-side currency conversion."))
    st.button(t("刷新数据", "Refresh evidence"), use_container_width=True)
    if private(st) and st.button(t("运行与费用", "Operations and costs"), key="ops_open", use_container_width=True):
        state["_risk_open"] = False
        state["_ops_open"] = True
    st.divider()
    st.caption(t("数据工程作品集", "PORTFOLIO / DATA ENGINEERING") + "\n\nPython · PostgreSQL · dbt · Airflow · AWS")

if state.get("_risk_open") or state.get("_ops_open"):
    for key in ("item_search", "item_variant", "history_days", "research_question", "workspace_tab"):
        if key in state:
            state[key] = state[key]
    if state.get("_ops_open") and private(st):
        render_ops(st, lang, t)
    else:
        render_center(st, tools, lang, t, state.get("item_variant"))
    stop_item_view()

eyebrow = t("CS2 市场行情 · OpenSkin", "CS2 MARKET DATA · OpenSkin")
st.markdown(f'<div class="eyebrow">{eyebrow}</div>', unsafe_allow_html=True)
st.title(t("CS2 跨市场价格查询", "The market, in perspective."))
hero = t("比较五个市场的报价和买卖价差，查看日 K 线、异常变动与价格预测回测。",
         "Compare quotes across five markets and inspect candles, liquidity, unusual moves and forecast errors.")
st.markdown(f'<div class="hero-note">{hero}</div>', unsafe_allow_html=True)
render_entry(st, lang, t)

try:
    health = read_tool("health")
except Exception:
    st.info(t("数据库正在启动或等待数据验证，请稍后刷新。", "Waiting for the database or a validated publication. Refresh in a moment."))
    stop_item_view()

a, b, c = st.columns([1, 1, 2])
a.metric(t("已跟踪饰品变体", "TRACKED ITEM VARIANTS"), f"{health.get('item_count', 0):,}")
b.metric(t("已发布批次", "PUBLISHED BATCHES"), f"{health.get('published_batches', 0):,}")
c.metric(t("最近采集时间", "LATEST COLLECTION"), clock(health.get("last_observed_at")))
st.divider()

if not health.get("published_batches"):
    st.info(t("已连接数据库，首批行情通过验证后即可查看。", "Connected. Quotes will appear after the first validated batch."))

default_question = t("来源更新时间与采集时间有什么区别？", "How do source freshness and collection timestamps differ?")
if state.get("_previous_language") != lang:
    # Localized labels change a widget's identity on older Streamlit versions.
    for key in ("item_search", "history_days", "item_variant", "research_question"):
        if key in state:
            state[key] = state[key]
    if state.get("research_question") == state.get("_default_question"):
        state["research_question"] = default_question
    state["use_project_ai"] = False
    state["_previous_language"] = lang
    state["_default_question"] = default_question
state.setdefault("item_search", "AK-47")
state.setdefault("history_days", 7)

search_col, period_col = st.columns([4, 1])
with search_col:
    search = st.text_input(t("商品搜索", "Find an item"), key="item_search", max_chars=150,
                           placeholder=t("搜索武器、皮肤、印花或武器箱…", "Search variants, stickers, cases…"))
with period_col:
    days = st.selectbox(t("历史范围", "History window"), [1, 7, 14, 30, 31, 90, 365], key="history_days",
                        format_func=lambda value: t(f"{value} 天", "1 day" if value == 1 else f"{value} days"))

names = []
if len(search.strip()) >= 2:
    try:
        names = search_items(tools, search, lang)
    except Exception:
        st.warning(t("商品搜索暂不可用，请稍后再试。", "Item search is temporarily unavailable."))
        stop_item_view()
previous = state.get("item_variant")
if previous and state.get("_last_search") == search and previous not in names:
    # A translated search can return different matches. Keep the selected exact variant.
    names = [previous, *names]
state["_last_search"] = search
if not names:
    st.info(t("未找到匹配的商品。请至少输入两个字符，或缩短关键词。", "No matching items. Enter at least two characters or try a broader search."))
    stop_item_view()

if previous not in names:
    state["item_variant"] = names[0]
selected = st.selectbox(t("饰品变体", "Item variant"), names, key="item_variant",
                        format_func=lambda name: item_label(name, lang))
selected_label = item_label(selected, lang)
shortcut(st, tools, selected, t)
try:
    rows = read_tool("latest_prices", selected)
except Exception:
    st.info(t("商品信息已加载，报价暂不可用。请稍后刷新。", "Item details are available. Refresh later for quotes."))
    stop_item_view()

sections = [("市场概览", "Market overview"), ("K 线与趋势", "Candles & trends"), ("市场排行", "Rankings"),
            ("预测与分析", "Forecasts & analysis"), ("历史价格", "Observation history"),
            ("研究助手", "Research assistant"), ("价格提醒", "Price alerts")]
labels = [t(*pair) for pair in sections]
if "workspace_tab" in state and state["workspace_tab"] not in labels:
    state["workspace_tab"] = next((t(*pair) for pair in sections if state["workspace_tab"] in pair), labels[0])
market_tab, trend_tab, rank_tab, insight_tab, history_tab, assistant_tab, watch_tab = st.tabs(
    labels, key="workspace_tab", on_change="rerun")
with market_tab:
    st.subheader(selected_label)
    if lang == "zh":
        if selected_label == selected:
            st.caption("未匹配到可靠的游戏简中词条，保留市场原名。")
        elif not selected_label.endswith(" · " + selected):
            st.caption(f"市场原名　{selected}")
    st.write(comparison_answer(rows, lang=lang))
    spread = compare_markets(rows)
    if spread:
        st.write(spread_summary(spread, lang))
    if rows:
        checked = clock(rows[0]["checked_at"])
        st.caption(t(f"查询时间 {checked} · 点击“刷新数据”重新判断时效。报价在采集后可能发生变化。",
                     f"Checked at {checked} · Refresh to recheck eligibility. Prices may have changed since collection."))
    by_market = {row["market_code"]: row for row in rows}
    columns = st.columns(5)
    for column, code in zip(columns, ("steam", "skinport", "buff", "youpin", "csfloat")):
        label = market_label(code, lang)
        with column, st.container(border=True):
            st.markdown(f'<div class="market-tag">{label}</div>', unsafe_allow_html=True)
            row = by_market.get(code)
            if row is None:
                st.metric(t("原始卖价", "Raw observed ask"), "—")
                st.caption(t("暂无已发布记录", "No published observation"))
                continue
            currency = row.get("currency") or t("币种未知", "currency unknown")
            st.metric(t(f"原始卖价 · {currency}", f"Raw ask · {currency}"), exact_amount(row.get("ask")))
            usable = row.get("usable_ask") is not None
            if usable:
                st.success(t("符合比价条件", "Within project limits"))
                expiry = clock(row["eligible_until"])
                st.caption(t(f"有效期至 {expiry}", f"Eligible through {expiry}"))
            else:
                freshness = status_label(row.get("freshness_status") or "unknown", lang)
                reason = status_label(row.get("ask_state") or "missing", lang)
                st.caption(t("暂不比价", "Comparison withheld") + f" · {freshness}")
                if row.get("ask_state") != "positive":
                    st.caption(t("卖价状态", "Ask status") + f" · {reason}")
            limit = row.get("source_freshness_seconds")
            if limit:
                st.caption(t(f"来源时效上限 · {limit // 60} 分钟", f"Source limit · {limit // 60} min"))
            else:
                st.caption(t("来源时效上限待核实", "Source limit unverified"))
            st.caption(t("来源更新时间", "SOURCE UPDATED"))
            st.write(clock(row.get("source_updated_at")))
            st.caption(t("采集时间", "COLLECTED"))
            st.write(clock(row.get("observed_at")))
    eligible = sum(row.get("usable_ask") is not None for row in rows)
    st.caption(t(f"5 个市场中有 {eligible} 个符合比价条件。采集时间距查询时刻也不得超过 2 小时。",
                 f"{eligible} of 5 markets qualified at this check. Collection must also be within two hours."))
    with st.expander(t("精确金额与批次来源", "Exact amounts & batch provenance")):
        show_table(price_evidence(rows))
        st.caption(t("金额保留数据库中的原始精度，未换汇或扣除手续费。", "Amounts retain database precision, without FX conversion or fee adjustments."))

primary, series = [], []
with history_tab:
    st.subheader(t("每小时卖价", "Hourly observations"))
    st.caption(t("图中展示大于零的美元挂单价，包括已过期和时效未知的报价。挂牌价格可能与实际成交价不同。",
                 "Positive USD listing asks include stale quotes and those with unknown freshness. Sale prices may differ."))
    try:
        hourly_days = min(days, 30)
        st.caption(t(f"当前展示最近 {hourly_days} 天的小时明细。更早的记录请查看下方每日统计。",
                     f"Hourly detail covers up to {hourly_days} days. Longer windows use the daily table below."))
        history = read_tool("hourly_window", selected, hourly_days)
        if history:
            eligible_rows = [row for row in history if row.get("ask_state") == "positive"
                             and row.get("currency") == "USD" and row.get("ask") is not None]
            if eligible_rows:
                show_chart(eligible_rows)
                st.caption(t("每个点代表一次采集，缺失时段不连线。悬停查看具体报价，下表保留原始金额精度。",
                             "Each point is one observation. Hover for a quote. The table preserves exact amounts."))
            else:
                st.info(t("这段时间没有大于零的美元卖价，下表仍保留缺失和无效记录。",
                          "No positive USD asks in this window. Missing and invalid states remain available below."))
            show_table([{**row, "ask": exact_amount(row.get("ask"))} for row in history])
            st.caption(t(f"展示最近 {len(history):,} 条采集记录，最多 3,610 条。",
                         f"Showing {len(history):,} most recent observations. Limit 3,610 rows."))
            if len(history) == 3610:
                st.warning(t("记录可能未全部显示，请缩短时间范围。", "Some rows may be hidden. Choose a shorter window."))
        else:
            st.info(t("这段时间暂无已发布的采集记录。", "No published observations in this window."))
    except Exception:
        st.warning(t("历史采集记录暂不可用。", "Historical observations are temporarily unavailable."))

    st.subheader(t("每日卖价统计 · 美元", "Daily observed asks · USD"))
    st.caption(t(f"最近 {days} 天，按 UTC 自然日计算。今天的数据可能尚未收齐，每个有效样本的权重相同。",
                 f"Last {days} UTC dates including today. The current day can be partial. Each valid observation has equal weight."))
    try:
        daily = daily_table(read_tool("daily_prices", selected, days))
        if daily:
            show_table(daily)
        else:
            st.info(t("这段时间暂无每日采集样本。", "No daily observations in this window."))
    except Exception:
        st.warning(t("每日统计暂不可用。", "Daily observation data is unavailable."))
    st.subheader(t("OpenSkin 原生日线 · 交叉验证", "OpenSkin native daily prices · Cross-check"))
    st.caption(t("显示 OpenSkin 最近一次完整导入的数据，不受上方时间范围影响。历史日线与实时挂单价分开展示，缺失日期留空。",
                 "This completed import has its own date range. OpenSkin daily prices are separate from live asks. Missing dates stay empty."))
    try:
        primary, series = read_tool("daily_pair", selected)
        if series:
            revision = series[0]
            st.caption(t(f"版本 {revision['revision']} · {revision['first_day']} 至 {revision['last_day']} UTC",
                         f"Revision {revision['revision']} · {revision['first_day']} to {revision['last_day']} UTC"))
            show_table(provider_table(series))
        else:
            st.info(t("已导入的 OpenSkin 日线中暂无此商品。", "No completed provider snapshot covers this item."))
    except Exception:
        st.warning(t("主日线及原生日线暂不可用。", "Primary and native history are unavailable."))

archive = []
if primary and series and (trend_tab.open or insight_tab.open):
    try:
        slices = read_tool("annual_history", selected)
        if slices:
            updates = tools.annual_updates(selected, primary[0])
            primary, series = extend_pair(selected, slices, primary, series, updates)
            archive = slices
        else:
            st.caption(t("此变体无对应的固定年档，仅显示最近发布的日线。",
                         "No annual record for this exact variant. Only recent daily prices are available."))
    except Exception:
        st.info(t("年档暂不可用，趋势和回测沿用已核验的近 30 天数据。",
                  "Annual archive unavailable. Trends and replays use the verified 30-day window."))
    if archive and (gap := max(r["uncovered_days"] for r in (*primary, *series))):
        st.info(t(f"年档和滚动窗口间有 {gap} 天未覆盖，日期已留空。",
                  f"{gap} dates between the archive and rolling window remain empty."))

with trend_tab:
    render_trends(tools, selected, series, lang, t, primary, archive)

# No annual training on guest search, AI or alert reruns. Leave the alert
# fragment connected even while the user inspects a different tab.
if insight_tab.open:
    with insight_tab:
        render_insights(selected, rows, primary, series, tools, lang, t)

with rank_tab:
    render_rankings(tools, lang, t)

with watch_tab:
    render_watch(selected, lang, tools)

with assistant_tab:
    st.subheader(t("查询与解读", "Answers with evidence"))
    st.caption(t("价格来自当前商品的只读 SQL 查询。项目文档用于解释数据结构和指标口径。",
                 "Read-only SQL provides price evidence for the selected item. Project documentation explains the schema and metrics."))
    st.caption(t("试试问「K 线收盘价」「7 日波动率」或「采集均价趋势」。趋势默认使用小时汇总的收盘价。",
                 "Try “candlestick close”, “7-day volatility” or “observed ask trends”. Trends default to hourly-derived closes."))
    state.setdefault("research_question", default_question)
    question = st.text_input(t("你的问题", "Research question"), key="research_question", max_chars=1000)
    st.caption(t("直接查询不消耗 AI 额度。只有使用项目 AI 时才需要授权。",
                 "Local queries are free. Only project AI requires approval."))
    session_request = ai_access(st, lang)
    project_ai = ProjectAI(authorize=lambda: bool(session_request) and active(session_request))
    configured = bool(session_request) and project_ai.available()
    if not configured:
        state["use_project_ai"] = False
    opt_in = st.checkbox(t("使用项目 AI 回答本次问题", "Use the project AI for this question"),
                        key="use_project_ai", disabled=not configured)
    use_model = configured and opt_in
    if session_request and not configured:
        st.caption(t("AI 未启用、正在忙碌或已达使用上限。仍可使用本地 SQL 和文档检索。",
                     "Project AI is off, busy or at its limit. Local SQL and document search remain available."))
    elif configured:
        st.caption(t("勾选后，问题和相关文档会发送给 OpenAI，每次提问最多消耗两次项目调用额度。请勿输入敏感信息。",
                     "Opting in sends your question and relevant documentation to OpenAI, using up to two project requests. Keep sensitive information out of your question."))
    if st.button(t("查询并查看依据", "Retrieve evidence"), type="primary"):
        try:
            result = answer(question, selected, days, tools, use_model, project_ai=project_ai, lang=lang)
        except Exception:
            st.warning(t("无法核实回答，请检查问题或稍后再试。", "Unable to verify the answer. Check the question or try again later."))
            st.stop()
        st.markdown(t("**所选商品 · SQL 查询结果**", "**SQL evidence · selected item**"))
        if result["model_error"]:
            reason = error_label(result["model_error"], lang)
            st.info(t(f"项目 AI 不可用（{reason}），已切换至本地查询，未再次调用模型。",
                      f"Project AI unavailable ({reason}). Using local rules and SQL. No second call was made."))
        st.caption(f"{selected_label} · {tool_label(result['tool'], lang)} · {tool_label(result['routing'], lang)}")
        st.write(result["answer"])
        if result["rows"]:
            show_table(result["rows"])
        snippets = result["docs"]
        st.markdown(t("**文档依据**", "**Documentation evidence**"))
        if not snippets:
            st.info(t("没有匹配的文档，可尝试搜索时效、采集、货币或日均价。",
                      "No matching documentation. Try freshness, observations, currency or daily metrics."))
        for snippet in snippets:
            passage = t(f"片段 {snippet['section']}", f"Passage {snippet['section']}")
            with st.expander(f"{snippet['source']} · {passage}", expanded=True):
                st.markdown(snippet["text"])
        if use_model and not result["model_error"] and snippets:
            try:
                with st.spinner(t("正在解读相关文档…", "Explaining retrieved documentation…")):
                    topic = explanation_topic(question, result["tool"])
                    explanation = project_ai.explain(topic, snippets, lang=lang)
                st.markdown(t("**AI 文档解读**", "**AI documentation explanation**"))
                st.text(explanation)
                st.caption(t("AI 解读仅供参考，金额和报价状态以上方 SQL 查询结果为准。",
                             "Use the verified SQL evidence above for market amounts and quote status."))
            except Exception as exc:
                reason = error_label(inference_error(exc), lang)
                st.info(t(f"暂时无法生成解读（{reason}）。仍可查看 SQL 结果和文档依据。",
                          f"Explanation unavailable ({reason}). SQL and documentation evidence remain available."))
