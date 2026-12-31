"""Private pilot controls. Only the local preferences store is editable."""
from datetime import datetime, timezone
import re
import sqlite3
import zlib

from dashboard.display import market_label
from dashboard.favorite_prices import scan_favorites
from dashboard.favorites import MAX_RULES, list_rules, remove_rule, save_rule
from dashboard.item_names import item_label
from dashboard.traffic import allow_rerun
from src import risk_journal as journal
from src import risk_monitor as monitor


STORE_ERRORS = (sqlite3.Error, OSError, ValueError, KeyError, TypeError, zlib.error)


def private(st):
    """Exclude proxied sessions. The SSH/SSM loopback tunnel is the access boundary."""
    headers = {k.lower(): v for k, v in st.context.headers.items()}
    return (not any(k.startswith("x-forwarded-") or k in ("forwarded", "x-real-ip") for k in headers)
            and bool(re.fullmatch(r"(?:localhost|127[.]0[.]0[.]1|\[::1\])(?::[0-9]{1,5})?",
                                  headers.get("host", "").lower())))


def _stamp(value):
    return value[:16].replace("T", " ") if value else "—"


def _go(st, page, item=None):
    st.session_state["_risk_open"] = True
    st.session_state["risk_view"] = page
    if item:
        st.session_state["favorite_item"] = item
    st.rerun()


def _error(st, t):
    st.warning(t("自选或历史记录暂不可用，请刷新重试。", "Watchlist or history unavailable. Refresh to retry."))


def highlight(st, t, now, doc):
    if not private(st):
        return
    if doc.get("journal") != "ok":
        st.caption(t("自选检查或历史记录不完整。", "Watchlist checks or history incomplete."))
        return
    try:
        hits = journal.digest(monitor.ROOT, now.date())["groups"].get("watch", {}).get("n", 0)
    except STORE_ERRORS:
        _error(st, t)
        return
    if hits and st.button(t(f"今日自选提醒 {hits} 条　查看记录 →", f"{hits} watchlist alerts today　View →"),
                          key="favorite_today"):
        st.session_state["history_kind"] = "watch"
        _go(st, "history")


def shortcut(st, tools, selected, t):
    if not private(st):
        return
    try:
        rules = {r["item"]: r for r in list_rules(monitor.ROOT)}
        current = rules.get(selected)
        left, right = st.columns([1, 4], vertical_alignment="center")
        if current:
            if left.button(t("★ 管理自选", "★ Edit favorite"), key="manage_favorite"):
                _go(st, "favorites", selected)
            right.caption(t("已加入自选　·　", "On watchlist　·　") + _label(current, t))
        else:
            if left.button(t("☆ 加入自选", "☆ Add favorite"), key="add_favorite",
                           disabled=len(rules) >= MAX_RULES):
                if tools.match_names([selected]) != [selected]:
                    raise ValueError("Unknown variant")
                save_rule(monitor.ROOT, selected)
                st.session_state["_fav_feedback"] = "added"
                _go(st, "favorites", selected)
            right.caption(t(f"私人自选 {len(rules)}/{MAX_RULES}　·　默认 24 小时涨跌 10%，可修改",
                            f"Private list {len(rules)}/{MAX_RULES}　·　Default ±10% over 24h, editable"))
    except ValueError:
        st.info(t("商品或自选已变化，请刷新后确认。", "The item or watchlist changed. Refresh to check."))
    except Exception:
        _error(st, t)


def _directions(t):
    return {"both": t("涨跌双向", "Either"), "up": t("仅上涨", "Up only"), "down": t("仅下跌", "Down only")}


def _label(rule, t):
    if not rule["enabled"]:
        return t("已暂停", "Paused")
    return f"{rule['window']} · {_directions(t)[rule['direction']]} {rule['threshold']}% · " + t(
        f"冷却 {rule['cooldown']} 小时", f"{rule['cooldown']}h cooldown")


def _edit(st, rule, t):
    name = rule["item"]
    revision = rule["revision"]
    prefix = "fav_" + revision
    with st.form(prefix):
        a, b, c, d = st.columns(4)
        windows = ["6h", "24h"]
        window = a.selectbox(t("比较窗口", "Window"), windows, windows.index(rule["window"]),
                             key=prefix + "_window")
        directions = _directions(t)
        direction = b.selectbox(t("方向", "Direction"), list(directions), list(directions).index(rule["direction"]),
                                format_func=directions.get, key=prefix + "_direction")
        threshold = c.number_input(t("涨跌幅（%）", "Change (%)"), 1, 100, rule["threshold"], key=prefix + "_threshold")
        cooldown = d.number_input(t("冷却时间（小时）", "Cooldown (hours)"), 1, 168, rule["cooldown"], key=prefix + "_cooldown")
        enabled = st.checkbox(t("启用提醒", "Enable alerts"), rule["enabled"], key=prefix + "_enabled")
        save = st.form_submit_button(t("保存提醒", "Save rule"), type="primary")
    if save:
        save_rule(monitor.ROOT, name, window=window, direction=direction, threshold=threshold,
                  cooldown=cooldown, enabled=enabled, expected=revision)
        st.session_state["_fav_feedback"] = "saved"
        st.rerun()
    with st.expander(t("移出自选", "Remove favorite")):
        st.caption(t("只移除这一变体和它的提醒，保留历史记录。", "Removes this variant and rule. History is retained."))
        if st.button(t("确认移出", "Confirm removal"), key=prefix + "_remove"):
            remove_rule(monitor.ROOT, name, revision)
            st.session_state["_fav_feedback"] = "removed"
            st.rerun()


def _prices(st, rows, lang, t):
    states = {"ok": t("可比较", "Comparable"), "unavailable": t("样本不足", "Insufficient"),
              "error": t("检查失败", "Failed")}
    st.dataframe([{t("市场", "Market"): market_label(r["market"], lang),
                   t("起始卖价 USD", "Prior ask USD"): r["previous"] or "—",
                   t("期末卖价 USD", "End ask USD"): r["current"] or "—",
                   t("变化", "Change"): f"{r['change_pct']:+.2f}%" if r["change_pct"] is not None else "—",
                   t("状态", "Status"): states[r["status"]],
                   t("截至 UTC", "End UTC"): _stamp(r["at"])} for r in rows],
                 hide_index=True, use_container_width=True)


def _watch(st, tools, lang, t, open_item):
    st.caption(t("同一私人仪表盘共用一份自选。逐个比较五个市场，不受排行榜上限影响。相同方向共用冷却时间，反向独立。",
                 "One shared private list. All five markets are checked independently of rankings. Opposite directions have separate cooldowns."))
    feedback = st.session_state.pop("_fav_feedback", None)
    if feedback:
        st.success(t("已移出自选，历史仍可查询。", "Removed. Earlier alerts remain available.") if feedback == "removed"
                   else t("自选已保存。下次后台检查生效。", "Saved. Applies at the next background check."))
    rules = {r["item"]: r for r in list_rules(monitor.ROOT)}
    if not rules:
        st.info(t("在行情页选择饰品变体，点击「☆ 加入自选」。", "Choose a variant on the prices page and click ☆ Add favorite."))
        return
    try:
        checked, current = journal.latest(monitor.ROOT)
    except STORE_ERRORS:
        checked, current = None, {}
        st.info(t("后台快照暂不可用，自选仍可编辑。", "Background snapshot unavailable. You can still edit rules."))
    st.caption(t(f"已收藏 {len(rules)}/{MAX_RULES}　·　上次检查 {_stamp(checked)} UTC",
                 f"{len(rules)}/{MAX_RULES} favorites　·　Last check {_stamp(checked)} UTC"))
    table = []
    for name, rule in rules.items():
        info = current.get(name, {})
        valid = info.get("revision") == rule["revision"]
        rows = info.get("rows", []) if valid else []
        good = [r for r in rows if r["status"] == "ok"]
        largest = max(good, key=lambda r: abs(r["change_pct"]), default=None)
        states = {"fired": t("已触发", "Triggered"), "cooldown": t("冷却中", "Cooldown"),
                  "repeat": t("重复样本", "Repeat")}
        result = (t("等待检查", "Pending") if not valid else
                  t("缺少可比报价", "No comparable quotes") if not good else t("未触发", "No trigger"))
        if valid and info["triggers"]:
            result = " · ".join(("↑" if d == "up" else "↓") + states[s] for d, s in info["triggers"].items())
        table.append({t("商品", "Item"): item_label(name, lang), t("规则", "Rule"): _label(rule, t),
                      t("可比市场", "Coverage"): f"{len(good)}/5" if valid else "—",
                      t("最大变动", "Largest move"): (f"{largest['change_pct']:+.2f}% · " +
                      market_label(largest["market"], lang)) if largest else "—",
                      t("检查结果", "Result"): result if rule["enabled"] else t("已暂停", "Paused")})
    st.dataframe(table, hide_index=True, use_container_width=True)
    selected = st.selectbox(t("管理商品", "Manage favorite"), list(rules), key="favorite_item",
                            format_func=lambda n: item_label(n, lang))
    rule = rules[selected]
    info = current.get(selected, {})
    rows = info.get("rows", []) if info.get("revision") == rule["revision"] else []
    first, second = st.columns(2)
    if first.button(t("打开商品行情", "Open item prices"), key="fav_prices"):
        open_item(st, selected)
    if second.button(t("试查五个市场", "Preview five markets"), key="fav_preview"):
        rows = [r for r in scan_favorites(tools, [selected], datetime.now(timezone.utc)) if r["window"] == rule["window"]]
        st.caption(t("手动预览不触发提醒。", "Manual preview does not trigger alerts."))
    if rows:
        _prices(st, rows, lang, t)
    st.caption(t("开机期间每小时检查一次。修改规则后重新计算冷却，暂停可保留收藏。",
                 "Hourly while the host is up. Changed rules reset cooldowns. Pause to keep a favorite without alerts."))
    _edit(st, rule, t)


def _kinds(t):
    return {"all": t("全部", "All"), "watch": t("自选提醒", "Watchlist"), "market": t("市场异动", "Market moves"),
            "news": t("官方公告", "Valve news"), "calendar": t("赛事提醒", "Tournament alerts")}


def _brief(st, day, lang, t):
    report = journal.digest(monitor.ROOT, day)
    if not report["scans"]:
        st.info(t("这一天没有检查记录。", "No checks recorded on this day."))
        return
    heading = t("当日摘要", "Daily summary")
    st.markdown(f"**{heading}　·　{day} UTC**")
    groups = report["groups"]
    market = groups.get("market", {})
    st.caption(t(f"记录了 {report['scans']} 个检查时段，最近一次在 {_stamp(report['last'])} UTC。",
                 f"{report['scans']} hourly checks recorded. Last checked at {_stamp(report['last'])} UTC."))
    if report["min_coverage"] < 10 or not report["personal"]:
        st.warning(t("当日部分检查覆盖不完整。", "Some checks had incomplete coverage."))
    left, middle, right = st.columns(3)
    left.metric(t("市场异动商品", "Distinct market variants"), market.get("variants", 0))
    middle.metric(t("多市场同向", "Multi-market moves"), market.get("multi", 0))
    right.metric(t("自选提醒", "Watchlist hits"), groups.get("watch", {}).get("n", 0))
    counts = {kind: g["n"] for kind, g in groups.items()}
    st.write(t(f"市场异动中有 {market.get('up', 0)} 条上涨、{market.get('down', 0)} 条下跌。"
               f"新增公告 {counts.get('news', 0)} 条，赛事提醒 {counts.get('calendar', 0)} 条。",
               f"{market.get('up', 0)} upward and {market.get('down', 0)} downward moves. "
               f"{counts.get('news', 0)} new notices and {counts.get('calendar', 0)} tournament reminders."))
    if report["leaders"]:
        st.caption(t("优先显示同向市场较多的异动，其次按最大绝对涨跌幅排序。", "Ordered by market breadth, then largest absolute move."))
        st.dataframe([{t("商品", "Item"): item_label(r["item"], lang), t("窗口", "Window"): r["window"],
                       t("同向市场数", "Markets"): r["markets"], t("最大变动", "Largest move"): f"{r['peak']:+.2f}%",
                       t("发现 UTC", "Seen UTC"): _stamp(r["detected"])} for r in report["leaders"]],
                     hide_index=True, use_container_width=True)


def _history(st, day, lang, t, open_item):
    kinds = _kinds(t)
    kind = st.selectbox(t("提醒类型", "Alert type"), list(kinds), format_func=kinds.get, key="history_kind")
    item = None
    if kind in ("watch", "market"):
        item = st.selectbox(t("限定自选商品", "Filter by favorite"), [None] + [r["item"] for r in list_rules(monitor.ROOT)],
                            format_func=lambda n: item_label(n, lang) if n else kinds["all"], key="history_item")
    signature = day, kind, item
    if st.session_state.get("_history_filter") != signature:
        st.session_state.update(_history_filter=signature, _history_page=0)
    page = st.session_state["_history_page"]
    count, rows = journal.history(monitor.ROOT, day, kind, item, page)
    if not rows:
        st.info(t("此范围没有提醒记录。", "No recorded alerts for this selection."))
        return
    pages = (count - 1) // journal.PAGE_SIZE + 1
    a, b, c = st.columns([1, 2, 1])
    if a.button(t("上一页", "Previous"), disabled=not page, key="history_prev"):
        st.session_state["_history_page"] -= 1
        st.rerun()
    b.caption(t(f"共 {count} 条　·　第 {page+1}/{pages} 页", f"{count} entries　·　Page {page+1}/{pages}"))
    if c.button(t("下一页", "Next"), disabled=page + 1 >= pages, key="history_next"):
        st.session_state["_history_page"] += 1
        st.rerun()
    def title(r):
        if r["item"]:
            return item_label(r["item"], lang)
        event = r["event"]
        return event["title_" + lang] + (" · " + event["scope"] if event.get("scope") else "")
    st.dataframe([{t("发现 UTC", "Seen UTC"): _stamp(r["detected"]), t("类型", "Type"): kinds[r["kind"]],
                   t("商品或事件", "Item or event"): title(r), t("窗口", "Window"): r["window"] if r["item"] else "—",
                   t("同向市场数", "Markets"): str(len(r["rows"])) if r["rows"] else "—",
                   t("最大变动", "Largest move"): f"{r['rows'][0]['change_pct']:+.2f}%" if r["rows"] else "—"}
                  for r in rows], hide_index=True, use_container_width=True)
    entries = {r["id"]: r for r in rows}
    ident = st.selectbox(t("核对记录", "Inspect alert"), list(entries), key="history_pick",
                         format_func=lambda k: f"#{k} · {title(entries[k])}")
    entry = entries[ident]
    if entry["item"]:
        if entry["rule"]:
            st.caption(_label(entry["rule"], t))
        st.caption(t("触发时各市场价格（USD）", "Prices at detection (USD)"))
        st.dataframe([{t("市场", "Market"): market_label(r["market"], lang), t("前值", "Prior"): r["previous"],
                       t("后值", "End"): r["current"], t("变化", "Change"): f"{r['change_pct']:+.2f}%",
                       t("截至 UTC", "Through UTC"): _stamp(r["at"])} for r in entry["rows"]],
                     hide_index=True, use_container_width=True)
        if st.button(t("打开商品行情", "Open item prices"), key="history_open_" + str(ident)):
            open_item(st, entry["item"])
    else:
        event = entry["event"]
        st.write(event["detail_" + lang])
        st.link_button(t("查看来源", "View source"), event["url"])
    with st.expander(t("触发依据与原始凭据", "Trigger evidence and receipts")):
        st.json(entry)


def render(st, tools, page, lang, t, open_item):
    if not private(st) or not allow_rerun(st.session_state.setdefault("_favorite_traffic", {})):
        st.info(t("暂时无法查看，请稍后刷新。", "Unavailable. Refresh in a moment."))
        return
    try:
        if page == "favorites":
            _watch(st, tools, lang, t, open_item)
            return
        now = datetime.now(timezone.utc).date()
        day = st.date_input(t("发现日期（UTC）", "Detection date (UTC)"), value=now, max_value=now, key="risk_day")
        st.caption(t("按首次提醒的 UTC 日期统计。同一商品、窗口、方向合并显示，市场筛查和自选规则分开计数。",
                     "Grouped by UTC detection day, exact variant, window and direction. Market and personal signals are counted separately."))
        if page == "digest":
            _brief(st, day, lang, t)
        else:
            _history(st, day, lang, t, open_item)
    except STORE_ERRORS:
        _error(st, t)
