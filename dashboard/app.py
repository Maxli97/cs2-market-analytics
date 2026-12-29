"""Streamlit market research workspace. Run: streamlit run dashboard/app.py."""

from datetime import timezone

import streamlit as st

from dashboard.assistant import comparison_answer, price_evidence
from dashboard.access import active, require_access
from dashboard.project_ai import ProjectAI
from dashboard.research import answer, daily_table, provider_table, inference_error
from dashboard.sql_tools import ReadOnlyTools, exact_amount


st.set_page_config(page_title="OpenSkin Observatory", page_icon="◈", layout="wide")
session_request = require_access(st)


def verify_access():
    if not active(session_request):
        st.session_state.clear()
        st.rerun()


tools = ReadOnlyTools(access_check=verify_access)
st.markdown("""<style>
html, body, [class*="css"], .stApp {font-family:'Segoe UI',Arial,sans-serif;}
.stApp {background:radial-gradient(ellipse at 85% 0%,#15302f 0%,#10171f 40%,#0b1119 80%);color:#e4edf5;}
.block-container{padding-top:2.4rem;max-width:1480px;}
[data-testid="stSidebar"]{background:#0b1119;border-right:1px solid #233240;}
h1{letter-spacing:-1.5px;font-weight:700!important;}
h2,h3{letter-spacing:-.4px;}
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


def timestamp(value):
    if value is None:
        return "Not supplied"
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if hasattr(value, "astimezone") else str(value)


def read_tool(name, *args):
    # Every rerun rechecks the publication gate and the database clock.
    return getattr(tools, name)(*args)


with st.sidebar:
    st.markdown("### ◈ OpenSkin\n**OBSERVATORY**")
    st.caption("CS2 MARKET INTELLIGENCE")
    st.divider()
    st.markdown("**Research workspace**")
    st.caption("Five marketplaces · Full item variants · Auditable observations")
    st.divider()
    st.markdown("**Data principles**")
    st.caption("Asks are listings, not executed sales. Missing values remain missing. Source age and collection age are separate.")
    st.caption("All timestamps UTC. No project-side currency conversion.")
    st.button("Refresh evidence", use_container_width=True)
    st.divider()
    st.caption("PORTFOLIO / DATA ENGINEERING\n\nPython · PostgreSQL · dbt · Airflow · AWS")

st.markdown('<div class="eyebrow">MARKET DATA / SOURCE TO SIGNAL</div>', unsafe_allow_html=True)
st.title("The market, in perspective.")
st.markdown('<div class="hero-note">Explore CS2 marketplace observations with clear source timing, exact amounts, and a traceable path back to every collected batch.</div>', unsafe_allow_html=True)

try:
    health = read_tool("health")
except Exception as exc:
    st.info("The research database is warming up or awaiting its first validated publication. The interface will become available when the database and serving models are ready.")
    st.caption(f"Connection state: {type(exc).__name__}. No sample prices are substituted.")
    st.stop()

a, b, c = st.columns([1, 1, 2])
a.metric("TRACKED ITEM VARIANTS", f"{health.get('item_count', 0):,}")
b.metric("PUBLISHED BATCHES", f"{health.get('published_batches', 0):,}")
c.metric("LATEST COLLECTION", timestamp(health.get("last_observed_at")))
st.divider()

if not health.get("published_batches"):
    st.info("Connected successfully. Waiting for the first validated batch; marketplace prices will appear after publication.")

search_col, period_col = st.columns([4, 1])
with search_col:
    search = st.text_input("Find an item", value="AK-47", max_chars=150, placeholder="Search exact variants, stickers, cases…")
with period_col:
    days = st.selectbox("History window", [1, 7, 14, 30, 31, 90, 365], index=1,
                        format_func=lambda value: f"{value} days")

names = []
if len(search.strip()) >= 2:
    try:
        names = [row["market_hash_name"] for row in read_tool("search_items", search)]
    except Exception as exc:
        st.warning("Item search is temporarily unavailable.")
        st.caption(type(exc).__name__)
if not names:
    st.info("No matching catalog names yet. Enter at least two characters or try a broader search.")
    st.stop()

selected = st.selectbox("Item variant · source identity preserved", names)
try:
    rows = read_tool("latest_prices", selected)
except Exception as exc:
    st.info("Serving models are awaiting a successful transformation run. Item metadata is available; price comparison will appear after publication.")
    st.caption(type(exc).__name__)
    st.stop()

market_tab, history_tab, assistant_tab = st.tabs(["Market overview", "Observation history", "Research assistant"])
with market_tab:
    st.subheader(selected)
    st.write(comparison_answer(rows))
    if rows:
        st.caption(f"Checked at {timestamp(rows[0]['checked_at'])} · Refresh to recheck. "
                   "Eligibility uses project age limits. Prices may have changed since observation.")
    by_market = {row["market_code"]: row for row in rows}
    columns = st.columns(5)
    for column, code, label in zip(columns, ("steam", "skinport", "buff", "youpin", "csfloat"), ("STEAM", "SKINPORT", "BUFF163", "YOUPIN", "CSFLOAT")):
        with column, st.container(border=True):
            st.markdown(f'<div class="market-tag">{label}</div>', unsafe_allow_html=True)
            row = by_market.get(code)
            if row is None:
                st.metric("Raw observed ask", "—")
                st.caption("No published observation")
                continue
            st.metric(f"Raw ask · {row.get('currency') or 'currency unknown'}", exact_amount(row.get("ask")))
            usable = row.get("usable_ask") is not None
            if usable:
                st.success("Within project limits")
                st.caption(f"Eligible through {timestamp(row['eligible_until'])}")
            else:
                st.caption(f"Comparison withheld · {row.get('freshness_status') or 'unknown'} · {row.get('ask_state') or 'missing'}")
            limit = row.get("source_freshness_seconds")
            st.caption(f"Source limit · {limit // 60} min" if limit else "Source limit unverified")
            st.caption("SOURCE UPDATED")
            st.write(timestamp(row.get("source_updated_at")))
            st.caption("COLLECTED")
            st.write(timestamp(row.get("observed_at")))
    eligible = sum(row.get("usable_ask") is not None for row in rows)
    st.caption(f"{eligible} of 5 markets qualified at this check. Collection must also be within two hours.")
    with st.expander("Exact amounts & batch provenance"):
        st.dataframe(price_evidence(rows), use_container_width=True, hide_index=True)
        st.caption("Amounts above are exact database decimals. No FX conversion, fees adjustment, or sale-price inference is applied.")

with history_tab:
    st.subheader("Every observation has a time.")
    st.caption("Positive observed USD asks, including quotes with unknown or stale source freshness. This is a listing-observation series, not transaction history.")
    try:
        hourly_days = min(days, 30)
        st.caption(f"Hourly detail covers up to {hourly_days} days. Longer windows use the daily table below.")
        history = read_tool("hourly_window", selected, hourly_days)
        if history:
            import pandas as pd
            eligible_rows = [row for row in history if row.get("ask_state") == "positive" and row.get("currency") == "USD" and row.get("ask") is not None]
            if eligible_rows:
                chart = pd.DataFrame([{"observed_at": row["observed_at"], "market": row["market_code"], "Observed ask (USD)": float(row["ask"])} for row in eligible_rows])
                st.scatter_chart(chart, x="observed_at", y="Observed ask (USD)", color="market", height=350)
                st.caption("Each point is a collected observation. Points are not joined across gaps. Chart coordinates use display precision; exact source amounts are preserved below.")
            else:
                st.info("No positive USD asks in this window. Missing and invalid states remain available below.")
            table = [{**row, "ask": exact_amount(row.get("ask"))} for row in history]
            st.dataframe(table, use_container_width=True, hide_index=True)
            st.caption(f"Showing {len(history):,} most recent observations. Limit 3,610 rows.")
            if len(history) == 3610:
                st.warning("This view may be truncated. Choose a shorter window for hourly detail.")
        else:
            st.info("No published observations in this window. Trend analysis needs collected samples; no synthetic history is shown.")
    except Exception as exc:
        st.warning("Historical observations are temporarily unavailable.")
        st.caption(type(exc).__name__)

    st.subheader("Daily observed asks · USD")
    st.caption(f"Last {days} UTC dates including today. The current day can be partial. Each valid observation has equal weight.")
    try:
        daily = daily_table(read_tool("daily_prices", selected, days))
        if daily:
            st.dataframe(daily, use_container_width=True, hide_index=True)
        else:
            st.info("No observed daily samples in this window.")
    except Exception:
        st.warning("Daily observation data is unavailable.")
    st.subheader("OpenSkin daily history")
    st.caption("Latest completed provider import, independent of the observation window. Provider prices are separate from live asks. Missing dates remain empty.")
    try:
        series = read_tool("provider_daily", selected)
        if series:
            st.caption(f"Revision {series[0]['revision']} · {series[0]['first_day']} to {series[0]['last_day']} UTC")
            st.dataframe(provider_table(series), use_container_width=True, hide_index=True)
        else:
            st.info("No completed provider snapshot covers this item.")
    except Exception:
        st.warning("Provider history is unavailable.")

with assistant_tab:
    st.subheader("Answers with evidence.")
    st.caption("Price evidence comes from bounded SQL for the selected item. Documentation retrieval explains the schema and metrics separately.")
    question = st.text_input("Research question", value="How do source freshness and collection timestamps differ?", max_chars=1000)
    project_ai = ProjectAI()
    configured = project_ai.available()
    opt_in = st.checkbox("Use the project AI for this question", value=False, disabled=not configured)
    use_model = configured and opt_in
    if not configured:
        st.caption("Project AI is off, busy or at its limit. Local SQL and document search remain available.")
    else:
        st.caption("Opting in sends your question and relevant documentation to OpenAI, using up to two project requests. Do not include secrets. Prices come from read-only SQL.")
    if st.button("Retrieve evidence", type="primary"):
        verify_access()
        try:
            result = answer(question, selected, days, tools, use_model, project_ai=project_ai)
        except Exception:
            st.warning("Unable to verify the answer. Check the question or try again later.")
            st.stop()
        verify_access()
        st.markdown("**SQL evidence · selected item**")
        if result["model_error"]:
            st.info(f"Project AI unavailable ({result['model_error']}). Using local rules and SQL. No second call was made.")
        st.caption(f"{selected} · {result['tool']} · {result['routing']}")
        st.write(result["answer"])
        if result["rows"]:
            st.dataframe(result["rows"], use_container_width=True, hide_index=True)
        snippets = result["docs"]
        st.markdown("**Documentation evidence**")
        if not snippets:
            st.info("No matching documentation. Try terms such as freshness, observations, currency, or daily metrics.")
        for snippet in snippets:
            with st.expander(f"{snippet['source']} · passage {snippet['section']}", expanded=True):
                st.markdown(snippet["text"])
        if use_model and not result["model_error"] and snippets:
            verify_access()
            try:
                with st.spinner("Explaining retrieved documentation…"):
                    explanation = project_ai.explain(question, snippets)
                verify_access()
                st.markdown("**AI documentation explanation**")
                st.text(explanation)
                st.caption("Model-generated prose is explanatory. Market amounts and statuses are authoritative only in the verified SQL evidence above.")
            except Exception as exc:
                st.info(f"Explanation unavailable ({inference_error(exc)}). SQL and documentation evidence remain available.")
