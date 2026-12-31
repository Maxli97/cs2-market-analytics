"""Private operations view. No cloud or database requests are made by this page."""
from datetime import datetime, timedelta, timezone

from dashboard import favorite_ui, ops_quality, ops_cost
from src import ops_monitor as ops, ops_workflows


def _at(stamp):
    return stamp[:19].replace("T", " ") + " UTC" if stamp else "—"


def _size(value):
    if value is None:
        return "—"
    return f"{value / ops.GIB:.2f} GiB" if value >= ops.GIB else f"{value / 1024**2:,.2f} MiB"


def _fresh(stamp, now, minutes):
    try:
        return timedelta(0) <= now - datetime.fromisoformat(stamp) < timedelta(minutes=minutes)
    except (ValueError, TypeError):
        return False


def _storage(st, samples, t):
    latest = samples[-1]
    left, middle, right = st.columns(3)
    left.metric(t("磁盘剩余", "Free disk"), _size(latest["free"]))
    middle.metric(t("行情数据库", "Analytics database"), _size(latest.get("db_bytes")))
    right.metric(t("小时明细及索引", "Hourly data and indexes"), _size(latest.get("history_bytes")))
    free = latest["free"] / ops.GIB
    if free < 20:
        st.error(t("可用空间低于备份保护线，请检查磁盘。", "Free disk is below the backup reserve. Review storage."))
    elif latest["free"] < 22 * ops.GIB + (latest.get("db_bytes") or 0) // 3:
        st.warning(t("下一次备份可能因空间保护被跳过。", "The next backup may exceed the available headroom."))
    st.caption(t("总容量", "Filesystem") + " " + _size(latest["total"]) + "　·　" +
               t("当前数据库连接数 / 全实例上限", "Database sessions / server limit") +
               f"　{latest.get('connections', '—')} / {latest.get('connection_limit', '—')}")
    if len(samples) > 1:
        st.caption(t("近 31 天采样（GiB）。仅统计主机运行时段。", "Last 31 days in GiB, during host uptime only."))
        import pandas as pd
        frame = pd.DataFrame([{
            "UTC": datetime.fromisoformat(row["checked"]),
            t("可用磁盘", "Free disk"): row["free"]/ops.GIB,
            t("数据库", "Database"): row["db_bytes"]/ops.GIB if row.get("db_bytes") else None
        } for row in samples]).set_index("UTC")
        st.line_chart(frame)
    else:
        st.caption(t("累积两个小时样本后显示空间趋势。", "Disk trends appear with two hourly observations."))


def _recovery(st, now, t):
    st.subheader(t("备份与恢复", "Backup and recovery"))
    st.caption(t("同一加密磁盘的本地副本可用于逻辑恢复。整盘损坏会同时影响生产数据与副本。",
                 "These local copies support logical recovery. Loss of the volume also destroys the copies."))
    db = ops.read(ops.RECOVERY / "backup.json")
    state = ops.read(ops.ROOT / "private-status.json")
    archive, drill = db.get("backup", {}), db.get("drill", {})
    with st.container(border=True):
        st.markdown(t("**PostgreSQL 行情库**", "**PostgreSQL analytics**"))
        if db.get("state") == "error":
            st.error(t("最近的数据库备份或恢复操作失败。", "The most recent database operation failed."))
        elif db.get("state") == "running":
            if not _fresh(db.get("started"), now, 90):
                st.warning(t("上次操作没有完成记录。", "No completion receipt for the last operation."))
            else:
                st.info(t("操作进行中。", "Operation in progress."))
        if not _fresh(archive.get("created"), now, 36*60):
            st.warning(t("未找到 36 小时内的有效备份。", "No successful backup recorded in the last 36 hours."))
        st.write(t("最近备份", "Last backup") + "　" + _at(archive.get("created")))
        if archive:
            st.caption(t("归档体积", "Archive") + "　" + _size(archive["bytes"]) + "　·　" +
                       t("最近行情", "Latest receipt") + "　" + _at(archive["latest"]))
            st.caption("SHA-256　" + archive["sha256"])
        if drill:
            st.write(t("最近隔离恢复通过", "Last isolated restore passed") + "　" + _at(drill["verified"]))
            st.caption(t(f"核对 {drill['tables']} 张表、{drill['rows']:,} 行及批次凭据。用时 {drill['elapsed']:.1f} 秒。",
                         f"Verified {drill['tables']} tables, {drill['rows']:,} rows and receipts in {drill['elapsed']:.1f}s."))
            if archive.get("sha256") != drill["sha256"]:
                st.info(t("演练使用的是较早的归档。", "The drill used an earlier archive."))
        else:
            st.info(t("尚无成功恢复演练记录。", "No successful restore recorded yet."))
        if archive:
            with st.expander(t("备份表清单", "Table inventory")):
                st.dataframe([{t("表", "Table"): k, t("行数", "Rows"): v}
                              for k,v in archive["tables"].items()], hide_index=True, use_container_width=True)
    with st.container(border=True):
        st.markdown(t("**自选、提醒与账单**", "**Favorites, alerts and billing**"))
        if state.get("state") != "ok" or not _fresh(state.get("last_success"), now, 36*60):
            st.warning(t("副本未通过最近检查或已过期。", "Backup missing, stale or not verified."))
        st.write(t("最近副本校验", "Last verified copy") + "　" + _at(state.get("last_success")))
        if state.get("last_success"):
            parts = [t("提醒历史", "Alert history")]
            if state.get("favorites"):
                parts.append(t("自选", "Favorites"))
            if state.get("billing"):
                parts.append(t("账单快照", "Billing"))
            st.caption(" · ".join(parts) + "　/　" + _size(state["bytes"]))
    st.caption(t("保留两代。20 GiB 空间保护。恢复须由管理员在隔离环境执行。未备份系统、角色密钥或 Airflow 元数据库。",
                 "Two generations with a 20 GiB reserve. Operator-only isolated restore. OS, credentials and Airflow metadata excluded."))


def render(st, lang, t):
    if not favorite_ui.private(st):
        st.stop()
    if st.button(t("← 返回行情", "← Back to prices"), key="ops_back"):
        st.session_state["_ops_open"] = False
        st.rerun()
    st.title(t("运行与费用", "Operations and costs"))
    names = {"quality": t("数据质量", "Data quality"), "recovery": t("备份与恢复", "Backup and recovery"),
             "cost": t("AWS 费用", "AWS costs")}
    page = st.radio(t("查看", "View"), list(names), format_func=names.get, key="ops_page",
                    horizontal=True, label_visibility="collapsed")
    now = datetime.now(timezone.utc)
    if page == "cost":
        ops_cost.render(st, ops.ROOT, now, lang, t)
        return
    if page == "recovery":
        _recovery(st, now, t)
        return
    doc = ops.read(ops.ROOT / "health.json")
    if not doc or not doc.get("samples"):
        st.warning(t("尚无运行快照。", "No health sample available yet."))
        return
    if not _fresh(doc["quality"]["checked"], now, 90):
        st.warning(t("上次检查已超过 90 分钟，仅供历史参考。", "Health snapshot older than 90 minutes. Historical reference only."))
    ops_quality.render(st, doc["quality"], lang, t)
    st.divider()
    st.subheader(t("工作流与后台任务", "Workflows and background tasks"))
    labels = dict(active=t("运行中", "Active"), inactive=t("未运行", "Inactive"), failed=t("失败", "Failed"))
    for title, key in [("Airflow", "scheduler"), (t("风险定时器", "Risk timer"), "risk_timer")]:
        line = title + "　·　" + labels.get(doc[key], t("待确认", "Unknown"))
        (st.caption if doc[key] == "active" else st.warning)(line)
    if not _fresh(doc.get("risk_checked"), now, 90) or doc.get("journal") != "ok":
        st.warning(t("风险任务数据过期或提醒历史不完整。", "Stale risk report or incomplete journal."))
    st.caption(t("最近风险检查", "Last risk scan") + "　" + _at(doc.get("risk_checked")))
    ops_workflows.render(st, ops.read(ops.RECOVERY / "workflow.json"), lang, t)
    st.subheader(t("存储与数据库", "Storage and database"))
    _storage(st, doc["samples"], t)
