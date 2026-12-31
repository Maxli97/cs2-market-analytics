"""Bilingual risk center. All market reads use restricted tools or snapshots."""
from datetime import date, datetime, timedelta, timezone

from dashboard.display import market_label
from dashboard import favorite_ui
from dashboard.item_names import item_label
from dashboard.risk_links import TAGS, examples, item_tags, related
from dashboard.traffic import allow_rerun
from src.risk_monitor import phase, read


def _stamp(value):
    return value[:16].replace("T", " ") if value else "—"


def _status(doc, now):
    age = now - datetime.fromisoformat(doc["checked"])
    stale = not timedelta(0) <= age < timedelta(minutes=90)
    news, fixtures = doc["news"], doc["calendar"]
    recent = [e for e in news["events"] if phase(e, now) == "recent"]
    upcoming = [e for e in fixtures["events"] if phase(e, now) != "past"]
    near = [e for e in upcoming if phase(e, now) != "planned"]
    return stale, recent, upcoming, near


def _stage(event, now, t):
    key = phase(event, now)
    if key == "recent":
        return t("重点关注", "High priority") if event["level"] == "high" else t("关注", "Watch")
    if key == "past":
        return t("历史公告", "Archive")
    if key == "live":
        return t("赛事期间", "In progress")
    if key == "tomorrow":
        return t("明日开赛", "Starts tomorrow")
    days = (date.fromisoformat(event["at"]) - now.date()).days
    return t(f"{days} 天后开赛", f"Starts in {days} days")


def _open(st, name=None):
    st.session_state["_risk_open"] = False
    if name:
        st.session_state.update(item_search=name, item_variant=name, _last_search=name)
        st.session_state.pop("workspace_tab", None)
    st.rerun()


def render_entry(st, lang, t):
    @st.fragment(run_every="5m")
    def summary():
        doc = read()
        if doc:
            now = datetime.now(timezone.utc)
            stale, news, _, near = _status(doc, now)
            flags = len(doc["prices"]["alerts"])
            price_ok = sum(r["status"] == "ok" for r in doc["prices"]["coverage"])
            partial = price_ok < 10 or any(doc[s]["status"] != "ok" for s in ("news", "calendar"))
            note = (t("旧快照", "Stale snapshot") if stale else
                    t("部分数据", "Partial data") if partial else t("最近检查", "Checked"))
            line = t(f"7 天内公告 {len(news)}　·　临近或进行中赛事 {len(near)}　·　异动 {flags}",
                     f"Recent notices {len(news)}　·　Near or active events {len(near)}　·　Moves {flags}")
            with st.container(border=True):
                left, right = st.columns([4, 1], vertical_alignment="center")
                with left:
                    st.markdown("**" + line + "**")
                    if not stale and news and doc["news"]["status"] == "ok":
                        st.caption("Valve · " + news[0]["title_" + lang])
                    if not stale and near and doc["calendar"]["status"] == "ok":
                        st.caption(_stage(near[0], now, t) + " · " + near[0]["title_" + lang])
                    st.caption(f"{note}　{_stamp(doc['checked'])} UTC")
                    favorite_ui.highlight(st, t, now, doc)
                if right.button(t("风险预警中心", "Risk center"), key="risk_open", use_container_width=True):
                    st.session_state["_risk_open"] = True
                    st.rerun()
        elif st.button(t("风险预警中心 · 等待快照", "Risk center · Awaiting snapshot"), key="risk_open"):
            st.session_state["_risk_open"] = True
            st.rerun()
    summary()


def _events(st, tools, events, moves, now, selected, lang, t):
    if not events:
        st.info(t("当前快照没有可显示的记录。", "No entries in this snapshot."))
        return
    calendar = events[0]["kind"] == "tournament"
    title = "title_" + lang
    options = {e["id"]: e for e in events}

    def label(key):
        event = options[key]
        return f"{event['at'][:10]}　·　{event[title]}　·　{_stage(event, now, t)}"

    key = st.selectbox(t("选择赛事", "Select tournament") if calendar else t("选择公告", "Select announcement"),
                       list(options), format_func=label, key="risk_fixture" if calendar else "risk_notice")
    event = options[key]
    with st.container(border=True):
        left, right = st.columns([4, 1])
        with left:
            when = _stamp(event["at"]) + (" – " + event["end"] if calendar else " UTC")
            st.caption(f"{_stage(event, now, t)}　 / 　{when}")
            st.subheader(event[title] + (" · " + event["scope"] if event.get("scope") else ""))
        right.link_button(t("查看来源", "View source") + " ↗", event["url"])
        st.write(event["detail_" + lang])
        tags = " · ".join(TAGS[tag][int(lang == "en")] for tag in event["tags"])
        st.caption(t(f"观察品类　{tags}", f"Watch categories　{tags}"))
        if event.get("first_seen"):
            st.caption(t("首次采集", "First seen") + f"　{_stamp(event['first_seen'])} UTC　·　"
                       + event["source"] + "　·　SHA-256 " + event["receipt"][:12])
        if not allow_rerun(st.session_state.setdefault("_risk_traffic", {})):
            st.info(t("请等 10 秒再试。", "Wait 10 seconds and retry."))
            return
        try:
            count, sample = examples(tools, event)
            if selected and related(event, selected, item_tags(tools, [selected]).get(selected, ())):
                sample = list(dict.fromkeys([selected, *sample]))
                st.info(t("上次选择的商品属于观察范围　", "Last selection is in scope　") + item_label(selected, lang))
        except Exception:
            st.info(t("商品目录暂不可用。", "Catalog temporarily unavailable."))
        else:
            st.caption(t(f"范围内有 {count:,} 个变体，按目录抽样。品类匹配无法证明某件商品受影响。",
                         f"{count:,} catalog variants in scope. A category match does not establish an effect."))
            if sample:
                item = st.selectbox(t("查看关联商品", "Explore sample items"), sample,
                                    format_func=lambda n: item_label(n, lang), key="risk_sample")
                if st.button(t("打开商品行情", "Open item prices"), key="risk_detail_" + item):
                    _open(st, item)
        linked = [r for r in moves if key in r.get("related", ())]
        if linked:
            st.write(t("同类商品在事件窗口内的异动", "Moves in the same category and time window"))
            _table(st, linked, lang, t)
    if calendar:
        st.dataframe([{t("状态", "Status"): _stage(e, now, t), t("赛事", "Event"): e[title],
                       t("开始", "Start"): e["at"], t("结束", "End"): e["end"],
                       t("来源", "Source"): e["source"]} for e in events],
                     hide_index=True, use_container_width=True)


def _table(st, alerts, lang, t, titles=None):
    data = []
    for r in alerts:
        row = {t("商品", "Item"): item_label(r["item"], lang),
               t("市场", "Market"): market_label(r["market"], lang),
               t("窗口", "Window"): r["window"], t("变化", "Change"): f"{r['change_pct']:+.2f}%",
               t("前值 USD", "Prior USD"): r["previous"], t("后值 USD", "Latest USD"): r["current"],
               t("截至 UTC", "End UTC"): _stamp(r["at"])}
        if titles is not None:
            row[t("同期同类事件", "Overlapping events")] = " · ".join(
                titles.get(key, "—") for key in r.get("related", ())) or "—"
        data.append(row)
    st.dataframe(data, hide_index=True, use_container_width=True)


def _moves(st, prices, events, lang, t):
    st.caption(t("6 小时比较合格卖价，变化至少 10%。日线比较前一完整 UTC 日与历史波动。两种筛查都要求两端价格及绝对变动至少 0.10 美元。",
                 "Six-hour asks must move at least 10%. Daily flags compare the last closed UTC day with prior volatility. Both prices and the absolute move must each reach USD 0.10."))
    left, right = st.columns(2)
    labels = {"all": t("全部", "All"), "6h": t("6 小时卖价", "6h asks"), "1d": t("日线收盘", "Daily closes")}
    window = left.radio(t("窗口", "Window"), list(labels), format_func=labels.get, horizontal=True, key="risk_window")
    choices = list(dict.fromkeys(r["market"] for r in prices["coverage"]))
    market = right.selectbox(t("筛选市场", "Filter market"), ["all", *choices], key="risk_market",
                             format_func=lambda m: labels["all"] if m == "all" else market_label(m, lang))
    alerts = [r for r in prices["alerts"] if window in ("all", r["window"]) and market in ("all", r["market"])]
    if not prices["linked"]:
        st.info(t("本次目录关联未完成。", "Category matching was unavailable."))
    if not alerts:
        st.info(t("当前筛选下没有可展示的异动，请检查下方覆盖范围。", "No moves to show. Check coverage below."))
        return
    _table(st, alerts, lang, t, {e["id"]: e["title_" + lang] for e in events})
    choices = {f"{r['market']}:{r['window']}:{r['item']}": r for r in alerts}
    picked = st.selectbox(t("核对异动", "Inspect a move"), list(choices), key="risk_pick",
                          format_func=lambda k: f"{item_label(choices[k]['item'], lang)} · "
                          f"{market_label(choices[k]['market'], lang)} · {choices[k]['window']}")
    row = choices[picked]
    st.caption(f"{_stamp(row['previous_at'])} → {_stamp(row['at'])} UTC　·　"
               f"{row['previous']} → {row['current']} USD")
    if row["window"] == "1d":
        st.caption(t("历史参考天数 / 中位变化 / 偏离阈值（百分点）", "Prior observations / median / threshold (pp)")
                   + f"　{row['reference_count']} / {row['center_pct']:.2f}% / {row['threshold_pp']:.2f}")
    if st.button(t("打开商品行情", "Open item prices"), key="risk_detail_" + picked):
        _open(st, row["item"])
    with st.expander(t("原始凭据字段", "Source receipt fields")):
        st.json(row)


def render_center(st, tools, lang, t, selected):
    if st.button(t("← 返回行情", "← Back to prices"), key="risk_back"):
        _open(st)
    st.title(t("市场风险预警中心", "Market risk center"))
    st.caption(t("官方事件提示潜在风险。价格异动来自独立报价或日线，时间重叠不能证明因果。",
                 "Events flag potential exposure. Price moves come from independent observations. Timing alone cannot prove a cause."))

    @st.fragment(run_every="5m")
    def panel():
        doc = read()
        if not doc:
            st.info(t("尚无可读取的检查结果。", "No readable report yet."))
            return
        now = datetime.now(timezone.utc)
        stale, recent, upcoming, near = _status(doc, now)
        news, prices = doc["news"]["events"], doc["prices"]
        if stale:
            st.warning(t("检查结果已过期。以下仅供历史参考。", "Stale snapshot. Historical reference only."))
        st.caption(t("快照时间", "Checked") + f"　{_stamp(doc['checked'])} UTC　·　"
                   + t("开机期间每小时检查，赛历每日更新。", "Hourly during host uptime. Calendar refreshed daily."))
        for source, name in (("news", "Valve"), ("calendar", t("赛事", "Calendar"))):
            if doc[source]["status"] != "ok":
                st.warning(name + " · " + t("更新失败，缓存或备用资料可能不完整。", "Refresh failed. Backup data may be incomplete."))
        a, b, c = st.columns(3)
        a.metric(t("近 7 天公告", "Notices · 7d"), len(recent) if doc["news"]["success"] else "—")
        b.metric(t("7 天内开赛或进行中", "Next 7 days or active"), len(near))
        ok = sum(r["status"] == "ok" for r in prices["coverage"])
        c.metric(t("异动记录", "Flagged moves"), len(prices["alerts"]) if ok else "—")
        if ok < 10:
            st.info(t(f"10 组市场与窗口中，{ok} 组有可用结果。缺失数据不计作平稳。",
                      f"{ok} of 10 market windows have data. Missing coverage is inconclusive."))
        pages = {}
        if favorite_ui.private(st):
            pages.update(digest=t("每日摘要", "Daily summary"), favorites=t("我的自选", "Watchlist"),
                         history=t("提醒历史", "Alert history"))
            if doc.get("journal") != "ok":
                st.warning(t("最新自选检查或历史记录不完整。", "The latest watchlist or history update is incomplete."))
        pages.update(news=t("Valve 公告", "Valve news"), calendar=t("赛事日历", "Calendar"),
                     moves=t("价格异动", "Price moves"))
        page = st.radio(t("查看", "View"), list(pages), key="risk_view", horizontal=True,
                        format_func=pages.get, label_visibility="collapsed")
        if page in ("favorites", "digest", "history"):
            favorite_ui.render(st, tools, page, lang, t, _open)
        elif page == "moves":
            _moves(st, prices, news + doc["calendar"]["events"], lang, t)
        else:
            if page == "calendar":
                st.caption(t("按 UTC 日期提前 7 天和 1 天提示，开赛后显示赛事状态。", "UTC reminders at 7 days and 1 day, then in progress."))
            elif not recent and doc["news"]["status"] == "ok":
                st.caption(t("最近 7 天未识别出相关公告。下方为较早的记录。", "No matching notice identified in the past week. Earlier entries below."))
            _events(st, tools, news if page == "news" else upcoming, prices["alerts"], now, selected, lang, t)
        with st.expander(t("数据来源与覆盖", "Sources and coverage")):
            for s, name in (("news", "Valve"), ("calendar", "BLAST")):
                st.caption(f"{name}　·　" + t("最近成功采集", "Last successful fetch") + f"　{_stamp(doc[s]['success'])} UTC")
            st.caption(t("每个市场每个窗口最多展示 50 条。日线仅检查通过价格和小时数门槛后涨跌幅绝对值最大的 50 个候选。",
                         "At most 50 flags per market and window. Daily checks shortlist the 50 largest eligible absolute percentage moves."))
            states = {"ok": t("已检查", "Checked"), "unavailable": t("缺少样本", "Insufficient"), "error": t("检查失败", "Failed")}
            st.dataframe([{t("市场", "Market"): market_label(r["market"], lang), t("窗口", "Window"): r["window"],
                           t("状态", "Status"): states[r["status"]], t("有效比较", "Compared"): r["checked"],
                           t("异动", "Flags"): r["flagged"], t("截至 UTC", "End UTC"): _stamp(r["at"])}
                          for r in prices["coverage"]], hide_index=True, use_container_width=True)
    panel()
