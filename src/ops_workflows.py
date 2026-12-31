"""Read five Airflow DAG states through local peer auth. No task logs or config."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


DAGS = ("cs2_hourly", "cs2_rolling_daily", "cs2_backfill", "cs2_provider_daily", "cs2_annual_history")
_GATE = """SELECT current_setting('transaction_read_only')='on'
 AND current_user='cs2_loader' AND current_database()='airflow' AS restricted LIMIT 1"""
_RUNS = """SELECT w.dag,r.state,r.execution_date,r.start_date,r.end_date
FROM unnest(%s::text[]) WITH ORDINALITY AS w(dag,position_no)
LEFT JOIN LATERAL (
  SELECT state,execution_date,start_date,end_date FROM public.dag_run
  WHERE dag_id=w.dag ORDER BY execution_date DESC NULLS LAST LIMIT 1
) r ON true ORDER BY w.position_no LIMIT 5"""


def _read():
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(host="/var/run/postgresql", port=5432, user="cs2_loader",
                         dbname="airflow", connect_timeout=5, row_factory=dict_row,
                         options="-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000") as db:
        if db.execute(_GATE).fetchone()["restricted"] is not True:
            raise PermissionError("Expected restricted Airflow read")
        return db.execute(_RUNS, (list(DAGS),)).fetchall()


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Expected aware timestamp")
    return value.astimezone(timezone.utc)


def _late(dag, logical, now):
    # The two automatic DAGs use interval start as logical time. Allow 15
    # minutes for scheduling and morning catch-up before reporting a missed run.
    cutoff = now - timedelta(minutes=15)
    if dag == "cs2_hourly":
        if 2 <= cutoff.hour < 14:  # Pilot host normally stopped at these hours.
            return False
        return logical is None or logical < cutoff.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    if dag == "cs2_rolling_daily":
        due = cutoff.replace(hour=15, minute=15, second=0, microsecond=0)
        if cutoff < due:
            due -= timedelta(days=1)
        return logical is None or logical < due - timedelta(days=1)
    return False


def _row(record, now):
    dag = record["dag"]
    logical, start, end = (None if record[k] is None else _utc(record[k])
                           for k in ("execution_date", "start_date", "end_date"))
    state = record["state"]
    if state is None and not any((logical, start, end)):
        state = "never"
    elif (state not in ("success", "failed", "queued", "running")
          or logical is None or (state == "success" and not (start and end))
          or (start and end and end < start)):
        state = "unknown"
    duration = round((end-start).total_seconds(), 1) if start and end and end >= start else None
    return dict(dag=dag, state=state, scheduled=dag in DAGS[:2], late=_late(dag, logical, now),
                logical=logical.isoformat() if logical else None, start=start.isoformat() if start else None,
                end=end.isoformat() if end else None, duration_s=duration)


def collect(now):
    now = _utc(now)
    try:
        records = _read()
        if tuple(r["dag"] for r in records) != DAGS:
            raise ValueError("Unexpected DAG set")
        rows = [_row(r, now) for r in records]
    except Exception as exc:
        if isinstance(exc, PermissionError):
            reason = "gate"
        elif isinstance(exc, TimeoutError) or getattr(exc, "sqlstate", None) in ("57014", "55P03"):
            reason = "timeout"
        elif isinstance(exc, (ValueError, TypeError, KeyError)):
            reason = "invalid"
        else:
            reason = "query"
        return dict(checked=now.isoformat(), status="error", reason=reason, rows=[])
    if any(r["state"] in ("failed", "unknown") or r["late"] for r in rows):
        status = "warning"
    elif any(r["state"] in ("queued", "running") or r["scheduled"] and r["state"] == "never" for r in rows):
        status = "pending"
    else:
        status = "ok"
    return dict(checked=now.isoformat(), status=status, rows=rows)


def publish(root, doc):
    """Create inside the setgid parent so replacement retains the designated reader group."""
    out = NamedTemporaryFile(dir=root, delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(json.dumps(doc, allow_nan=False).encode())
            out.flush()
            os.fsync(out.fileno())
        tmp.chmod(0o640)
        os.replace(tmp, root / "workflow.json")
    finally:
        tmp.unlink(missing_ok=True)


def render(st, snapshot, lang, t):
    st.markdown("**" + t("Airflow 任务运行情况", "Airflow workflow runs") + "**")
    if not snapshot or snapshot.get("status") == "error" or not snapshot.get("rows"):
        st.warning(t("无法读取工作流状态。", "Workflow status is unavailable."))
        return
    checked = snapshot["checked"]
    if datetime.now(timezone.utc) - _utc(datetime.fromisoformat(checked)) > timedelta(minutes=90):
        st.warning(t("工作流快照已过期，以下仅供回查。", "Stale workflow snapshot. Historical reference only."))
    st.caption(t("按逻辑时间列出每个流程的最近一次运行。手动任务可以没有运行记录。检查时间 ",
                 "Latest run by logical date. Manual workflows may have no run history. Checked ")
               + checked[:19].replace("T", " ") + " UTC")
    states = {"success": t("成功", "Success"), "failed": t("失败", "Failed"),
              "queued": t("排队中", "Queued"), "running": t("运行中", "Running"),
              "never": t("无记录", "No run"), "unknown": t("未知", "Unknown")}
    data = []
    for row in snapshot["rows"]:
        status = states.get(row["state"], states["unknown"])
        if row["late"]:
            status += t(" · 新批次未出现", " · Latest run missing")
        data.append({"DAG": row["dag"], t("调度", "Trigger"): t("定时", "Scheduled") if row["scheduled"] else t("手动", "Manual"),
                     t("状态", "State"): status, t("开始 UTC", "Start UTC"): _time(row["start"]),
                     t("结束 UTC", "End UTC"): _time(row["end"]),
                     t("耗时（秒）", "Duration (s)"): row["duration_s"]})
    st.dataframe(data, hide_index=True, use_container_width=True)


def _time(value):
    return value[:19].replace("T", " ") if value else "—"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    report = collect(datetime.now(timezone.utc))
    publish(args.root, report)
    print("Airflow checks", report["status"], len(report["rows"]))
    if report["status"] == "error":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
