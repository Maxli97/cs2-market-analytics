"""Hourly V4.2 quality snapshot. All reads go through the tested-publication gate."""
from datetime import datetime, timedelta, timezone
from time import monotonic

from dashboard.display import market_label
from src.openskin_bulk import MARKETS


# Match receipt slots, never load times. A missing slot can be an ETL lag
# or a missing upstream batch. Database evidence cannot distinguish the two.
_HOURLY = """WITH due AS (
 SELECT unnest(%s::text[]) AS slot
)
SELECT d.slot, count(b.batch_id) AS batches, max(b.row_count) AS size,
       max(b.observed_at) AS receipt, max(b.tested_at) AS tested_at,
       count(*) FILTER (WHERE b.status='published' AND b.tested_at IS NOT NULL) AS passed,
       (SELECT count(*) FROM core.dim_item) AS variants
FROM due d LEFT JOIN ops.ingestion_batch b
 ON b.collection_hour=d.slot AND b.source_mode='live' AND b.bronze_schema_version=2
GROUP BY d.slot ORDER BY d.slot DESC LIMIT 24"""

# Materialize the status once. Repeating the dbt CASE in every FILTER can
# re-evaluate every source-age expression several times per row.
_QUOTES = """WITH current_quotes AS MATERIALIZED (
 SELECT market_code, freshness_status AS state, source_freshness_seconds,
        observed_at, source_updated_at, checked_at
 FROM marts.market_prices
 WHERE batch_id=(SELECT batch_id FROM ops.ingestion_batch
                 WHERE source_mode='live' AND bronze_schema_version=2
                   AND status='published' AND observed_at IS NOT NULL
                 ORDER BY observed_at DESC,batch_id DESC LIMIT 1)
   AND present_in_latest_batch
)
SELECT market_code, count(*) AS total,
       count(*) FILTER (WHERE state='fresh') AS eligible,
       count(*) FILTER (WHERE state='stale_source') AS stale_source,
       count(*) FILTER (WHERE state='stale_observation') AS stale_receipt,
       count(*) FILTER (WHERE state='unavailable') AS unavailable,
       count(*) FILTER (WHERE state='future_timestamp') AS future,
       max(observed_at) AS receipt, max(source_updated_at) AS source,
       max(source_freshness_seconds) AS policy, max(checked_at) AS measured,
       (SELECT count(*) FROM core.dim_item) AS variants
FROM current_quotes GROUP BY market_code ORDER BY market_code LIMIT 6"""

# Keep both series in the same SQL snapshot. Select only one published
# endpoint per series and never expand per-variant historical lineage.
_DAILY = """SELECT 'candle' AS kind, market_code,first_day,last_day,revision,
   count(*) AS total,
   count(*) FILTER (WHERE (samples->to_char(last_day,'YYYY-MM-DD')->>'valid')::int
                           BETWEEN 1 AND 24) AS covered,
   (SELECT count(*) FROM core.dim_item) AS variants
FROM marts.candle_daily GROUP BY market_code,first_day,last_day,revision
UNION ALL
SELECT 'native', market_code,first_day,last_day,revision,count(*),
   count(*) FILTER (WHERE (samples->to_char(last_day,'YYYY-MM-DD')->>0)::numeric > 0),
   (SELECT count(*) FROM core.dim_item)
FROM marts.provider_daily GROUP BY market_code,first_day,last_day,revision
ORDER BY kind,market_code LIMIT 11"""


def _utc(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Expected timezone-aware timestamp")
    return value.astimezone(timezone.utc)


def _iso(value):
    return _utc(value).isoformat() if value is not None else None


def _hourly(tools, now):
    # An HH:42 receipt is due in the warehouse at HH+1:15 UTC.
    anchor = (now - timedelta(minutes=15)).replace(minute=0, second=0, microsecond=0)
    slots = [(anchor - timedelta(hours=i)).strftime("%Y%m%dT%H0000Z") for i in range(1, 25)]
    rows = tools._query(_HOURLY, (slots,))
    if [r["slot"] for r in rows] != slots:
        raise ValueError("Incomplete slot grid")
    variants = rows[0]["variants"]
    expected_rows = variants * len(MARKETS)
    for r in rows:
        if r["batches"] == 0:
            status = "missing"
        elif r["batches"] != 1:
            status = "duplicate"
        elif r["passed"] != 1 or not r["tested_at"]:
            status = "untested"
        elif not r["receipt"] or _utc(r["receipt"]).strftime("%Y%m%dT%H0000Z") != r["slot"]:
            status = "receipt"
        elif not expected_rows or r["size"] != expected_rows:
            status = "size"
        else:
            status = "ok"
        r.update(status=status, receipt=_iso(r["receipt"]), tested_at=_iso(r["tested_at"]))
    tested = sum(r["status"] == "ok" for r in rows)
    return dict(rows=rows, expected=24, variants=variants, expected_rows=expected_rows,
                tested=tested, missing=sum(r["status"] == "missing" for r in rows),
                duplicates=sum(r["status"] == "duplicate" for r in rows),
                status="ok" if tested == 24 else "warning")


def _quotes(tools, now):
    rows = tools._query(_QUOTES, ())
    if len(rows) != len({r["market_code"] for r in rows}):
        raise ValueError("Duplicate market")
    complete = {r["market_code"] for r in rows} == set(MARKETS)
    for r in rows:
        if r["market_code"] not in MARKETS:
            raise ValueError("Unknown market")
        r["other"] = r["total"] - sum(r[k] for k in (
            "eligible", "stale_source", "stale_receipt", "unavailable", "future"))
        if r["other"] < 0:
            raise ValueError("Inconsistent quote totals")
        measured, receipt = _utc(r["measured"]), _utc(r["receipt"])
        available = (0 < r["eligible"] <= r["total"] == r["variants"]
                     and not r["future"] and not r["other"] and not r["stale_receipt"]
                     and timedelta(minutes=-5) <= measured - receipt <= timedelta(hours=2))
        complete &= available
        r.update(receipt=_iso(receipt), measured=_iso(measured), source=_iso(r["source"]),
                 status="ok" if available else "warning")
    return dict(status="ok" if complete else "warning", rows=rows,
                eligible=sum(r["eligible"] for r in rows), total=sum(r["total"] for r in rows))


def _daily(tools, now):
    rows = tools._query(_DAILY, ())
    expected = {(kind, m) for m in MARKETS for kind in ("native", "candle")}
    actual = {(r["kind"], r["market_code"]) for r in rows}
    versions = {(r["first_day"], r["last_day"], r["revision"]) for r in rows}
    if len(actual) != len(rows) or actual - expected:
        raise ValueError("Unexpected daily series")
    sound = actual == expected and len(versions) == 1
    for r in rows:
        sound &= (r["last_day"] - r["first_day"] == timedelta(days=29)
                  and 0 < r["covered"] <= r["total"] == r["variants"])
        r.update(first_day=r["first_day"].isoformat(), last_day=r["last_day"].isoformat())
    last, revision = None, None
    status = "warning"
    if len(versions) == 1:
        _, last, revision = next(iter(versions))
        lag = (now.date() - last).days
        if sound and lag == 1:
            status = "ok"
        elif sound and lag == 2 and (now.hour, now.minute) < (18, 15):
            # The scheduled 15:15 run has a three-hour execution deadline.
            status = "pending"
    return dict(status=status, rows=rows, last_day=last.isoformat() if last else None,
                revision=revision, target=(now.date() - timedelta(days=1)).isoformat())


def collect(tools, now):
    """Return an independent outcome for each check, never database exception text."""
    now = _utc(now)
    doc = {"checked": now.isoformat()}
    states = ("ok", "pending", "warning", "error")
    severity = 0
    for key, check in (("hourly", _hourly), ("quotes", _quotes), ("daily", _daily)):
        started = monotonic()
        try:
            result = check(tools, now)
        except Exception as exc:
            if isinstance(exc, PermissionError):
                reason = "gate"
            elif isinstance(exc, TimeoutError) or getattr(exc, "sqlstate", None) in ("57014", "55P03"):
                reason = "timeout"
            elif isinstance(exc, (KeyError, ValueError, TypeError)):
                reason = "invalid"
            else:
                reason = "query"
            result = dict(status="error", reason=reason, rows=[])
        result["duration_ms"] = round(1000 * (monotonic() - started))
        doc[key] = result
        severity = max(severity, states.index(result["status"]))
    return dict(doc, status=states[severity])


def _stamp(value):
    return value[:19].replace("T", " ") if value else "—"


def render(st, snapshot, lang, t):
    """Render a previously collected hourly quality snapshot in the ops workspace."""
    h, q, d = (snapshot[k] for k in ("hourly", "quotes", "daily"))
    marks = {"ok": t("已核对", "Checked"), "pending": t("待日更", "Pending refresh"),
             "warning": t("需检查", "Review"), "error": t("不可用", "Unavailable")}
    errors = {"gate": t("发布验证或只读权限检查未通过", "Publication or restricted-reader check failed"),
              "timeout": t("查询超时", "Query timed out"), "query": t("查询失败", "Query failed"),
              "invalid": t("返回结果不一致", "Inconsistent result")}
    st.caption(t("检查时间", "Checked") + "　" + _stamp(snapshot["checked"]) + " UTC")
    a, b, c = st.columns(3)
    a.metric(t("按时段核验通过", "Verified hourly slots"), f"{h['tested']}/24" if h["rows"] else "—")
    b.metric(t("可比卖价 / 最新批次", "Eligible asks / latest batch"),
             f"{q['eligible']:,} / {q['total']:,}" if q["rows"] else "—")
    c.metric(t("日线截至", "Daily through"), d.get("last_day") or "—")

    def heading(part, title):
        st.markdown(f"**{title}**　·　{marks[part['status']]}　·　{part['duration_ms']} ms")
        if part["status"] == "error":
            st.warning(errors[part["reason"]])
        elif not part["rows"]:
            st.warning(t("暂无可验证的记录。", "No records to verify."))
        return bool(part["rows"])

    def table(rows):
        st.dataframe(rows, hide_index=True, use_container_width=True)

    if heading(h, t("小时发布", "Hourly publication")):
        st.caption(t(f"最近 24 个应发布时段。整点后留 15 分钟入库。每批按现有目录核对 {h['expected_rows']:,} 行。"
                     f"缺失 {h['missing']}，重复 {h['duplicates']}。数据库缺口也可能来自补数延迟。",
                     f"Last 24 due slots with 15 minutes for ETL. Expected {h['expected_rows']:,} rows per current catalog. "
                     f"{h['missing']} missing and {h['duplicates']} duplicate slots. Catch-up lag can cause gaps."))
        reasons = dict(marks, missing=t("缺失", "Missing"), duplicate=t("重复", "Duplicate"),
                       untested=t("待验证", "Untested"), receipt=t("采集时间异常", "Receipt mismatch"),
                       size=t("行数不符", "Row count mismatch"))
        with st.expander(t("核对批次记录", "Inspect batch receipts"), expanded=h["status"] != "ok"):
            table([{t("时段 UTC", "Slot UTC"): f"{r['slot'][:8]} {r['slot'][9:11]}:00",
                    t("结果", "Result"): reasons[r["status"]], t("批次", "Batches"): r["batches"],
                    t("清单行数", "Manifest rows"): r["size"], t("采集 UTC", "Receipt UTC"): _stamp(r["receipt"]),
                    t("验证 UTC", "Tested UTC"): _stamp(r["tested_at"])} for r in h["rows"]])
    if heading(q, t("五市场报价时效", "Quote freshness")):
        st.caption(t("按检查时的规则分类。来源过期和采集过期分别统计。缺价包括非正值。",
                     "As of the check. Source and receipt expiry are separate. Missing asks include nonpositive values."))
        table([{t("市场", "Market"): market_label(r["market_code"], lang), t("可比", "Eligible"): r["eligible"],
                t("来源过期", "Stale source"): r["stale_source"], t("采集过期", "Stale receipt"): r["stale_receipt"],
                t("缺价", "Unavailable"): r["unavailable"], t("时间超前", "Future"): r["future"],
                t("其他排除", "Other excluded"): r["other"], t("最新采集 UTC", "Receipt UTC"): _stamp(r["receipt"]),
                t("最近来源 UTC", "Newest source UTC"): _stamp(r["source"]),
                t("来源上限（分钟）", "Source limit (min)"): r["policy"] // 60 if r["policy"] else None}
               for r in q["rows"]])
    if heading(d, t("双日线覆盖", "Paired daily coverage")):
        st.caption(t(f"目标 {d['target']} UTC。15:15 启动日更，18:15 后落后即提示检查。"
                     "按最新发布日统计，K 线至少 1 个有效小时，原生日线要求正价。",
                     f"Target {d['target']} UTC. Refresh starts 15:15. Lag after 18:15 earns a warning. "
                     "Latest published date. Candles need one valid hour and native prices must be positive."))
        table([{t("市场", "Market"): market_label(r["market_code"], lang),
                t("来源", "Source"): t("小时汇总", "Candles") if r["kind"] == "candle" else t("原生日线", "Native"),
                t("截至 UTC", "Through UTC"): r["last_day"], t("版本", "Revision"): r["revision"],
                t("有价变体", "Priced variants"): r["covered"], t("变体行数", "Variant rows"): r["total"],
                t("覆盖率", "Coverage"): f"{r['covered']/r['total']:.1%}" if r["total"] else "—"}
               for r in d["rows"]])
