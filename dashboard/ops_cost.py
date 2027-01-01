"""Private AWS console snapshots and the approved daytime pilot cost model.

Use python -m dashboard.ops_cost --root PATH with one JSON snapshot on stdin.
Only the operator imports account data. Rendering never writes files or calls AWS.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
import sys
import tempfile


BUDGET = Decimal(50)
THRESHOLDS = (50, 80, 100)
# docs/AWS_COST_ESTIMATE.md, 2026-12-27. Exclude the initial partial setup.
# The 31 days begin with the first scheduled stop and end at the last stop.
START = datetime(2026, 12, 28, 2, tzinfo=timezone.utc)
STOP = datetime(2027, 1, 28, 2, tzinfo=timezone.utc)
AMOUNTS = ("budget_actual", "gross", "net", "credits", "tax", "refunds")
FIELDS = {*AMOUNTS, "month", "as_of", "updated_at", "services", "basis", "final"}
MAX_BYTES = 4_000_000


def _utc(now):
    if now.utcoffset() is None:
        raise ValueError("Expected timestamp with an offset")
    return now.astimezone(timezone.utc)


def _timestamp(value):
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Expected UTC timestamp")
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta():
        raise ValueError("Expected UTC timestamp")
    return stamp


def _amount(value, signed=False):
    if (not isinstance(value, (str, Decimal, int))
            or not re.fullmatch(r"-?[0-9]{1,9}(?:[.][0-9]{1,12})?", str(value))):
        raise ValueError("Expected a decimal USD amount")
    number = Decimal(value)
    if not signed and number < 0:
        raise ValueError("Negative amount is not valid for this field")
    return format(number.normalize(), "f") if number else "0"


def _validate(row, now):
    if not isinstance(row, dict) or row.keys() - FIELDS:
        raise ValueError("Unexpected billing fields")
    month = row.get("month")
    if not isinstance(month, str) or not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", month):
        raise ValueError("Expected YYYY-MM")
    at = _timestamp(row.get("as_of"))
    final = row.get("final", False)
    if (type(final) is not bool or month > at.strftime("%Y-%m") or at > now
            or (final and month == at.strftime("%Y-%m"))):
        raise ValueError("Invalid billing period or status")
    clean = dict(month=month, as_of=at.isoformat(), final=final)
    if "updated_at" in row:
        updated = _timestamp(row["updated_at"])
        if updated > at:
            raise ValueError("Source updated after observation")
        clean["updated_at"] = updated.isoformat()
    for field in AMOUNTS:
        if field in row:
            clean[field] = _amount(row[field], signed=field == "net")
    if "services" in row or "basis" in row:
        services = row.get("services")
        if (row.get("basis") not in ("gross", "net", "mixed")
                or not isinstance(services, dict) or not 1 <= len(services) <= 100):
            raise ValueError("Expected bounded service totals and cost basis")
        for name in services:
            if (not isinstance(name, str) or name.strip() != name or re.search(r"[0-9]{12}", name)
                    or not re.fullmatch(r"[\w .,/&:+()®™–—-]{1,120}", name)):
                raise ValueError("Only plain aggregate service names are allowed")
        clean.update(basis=row["basis"], services={k: _amount(v, signed=True) for k, v in services.items()})
    if clean.keys().isdisjoint((*AMOUNTS, "services")):
        raise ValueError("No billing data")
    return clean


def _unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("Duplicate billing field")
    return dict(pairs)


def read(root):
    """Return the latest observation first within the newest billing month."""
    try:
        with (root / "billing.json").open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return []
    if len(raw) > MAX_BYTES:
        raise ValueError("Oversize billing file")
    data = json.loads(raw, object_pairs_hook=_unique)
    if (not isinstance(data, dict) or set(data) != {"version", "snapshots"}
            or type(data["version"]) is not int or data["version"] != 1 or not isinstance(data["snapshots"], list)):
        raise ValueError("Invalid billing file")
    rows, revisions = [], Counter()
    for raw_row in data["snapshots"]:
        if not isinstance(raw_row, dict):
            raise ValueError("Invalid billing row")
        imported = _timestamp(raw_row.pop("imported_at", None))
        revision = raw_row.pop("revision", None)
        row = _validate(raw_row, imported)
        revisions[row["month"]] += 1
        if type(revision) is not int or revision != revisions[row["month"]]:
            raise ValueError("Invalid billing revision")
        rows.append(dict(row, revision=revision, imported_at=imported.isoformat()))
    return sorted(rows, key=lambda r: (r["month"], _timestamp(r["as_of"]), r["revision"]), reverse=True)


@contextmanager
def _writing(root):
    lock = root / ".billing-import.lock"
    lock.touch(mode=0o600, exist_ok=False)
    try:
        yield
    finally:
        lock.unlink()


def ingest(root, row, now):
    """Serialize operator imports, retain prior revisions and skip exact replays."""
    now = _utc(now)
    clean = _validate(row, now)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _writing(root):
        rows = read(root)
        for r in rows:
            if {k: v for k, v in r.items() if k in FIELDS} == clean:
                return r
        revision = 1 + sum(r["month"] == clean["month"] for r in rows)
        record = dict(clean, revision=revision, imported_at=now.isoformat())
        rows.append(record)
        rows.sort(key=lambda r: (r["month"], r["revision"]))
        raw = json.dumps(dict(version=1, snapshots=rows), ensure_ascii=False).encode()
        if len(raw) > MAX_BYTES:
            raise ValueError("Archive the complete ledger before importing more records")
        f = tempfile.NamedTemporaryFile(dir=root, delete=False)
        try:
            with f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, root / "billing.json")
        finally:
            Path(f.name).unlink(missing_ok=True)
        return record


def estimate(begin, end):
    """Sum the overlap of a UTC interval with approved 14:00–02:00 windows."""
    begin, end = max(START, _utc(begin)), min(STOP, _utc(end))
    if end <= begin:
        return None

    def hours(delta):
        return Decimal(str(max(0, delta.total_seconds()))) / 3600

    active = Decimal(0)
    for day in range(31):
        opening = START + timedelta(days=day, hours=12)
        active += hours(min(opening + timedelta(hours=12), end) - max(opening, begin))
    fraction = hours(end - begin) / (31 * 24)
    compute = active * Decimal("0.0672")
    ipv4 = active * Decimal("0.005")
    disk = Decimal("0.08") * 95 * fraction
    return dict(active=active, end=end, low=compute + ipv4 + disk + 3 * fraction,
                high=compute + ipv4 + disk + 6 * fraction)


def usage(row):
    """Match the gross account budget and its strict GREATER_THAN checks."""
    if "budget_actual" not in row:
        return None, None
    pct = Decimal(row["budget_actual"]) * 100 / BUDGET
    return pct, max((limit for limit in THRESHOLDS if pct > limit), default=0)


def _usd(value):
    if value is None:
        return "—"
    number = Decimal(value)
    cents = number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"${number:f}" if not cents and number else f"${cents:,.2f}"


def _bill(st, rows, now, t):
    months = list(dict.fromkeys(r["month"] for r in rows))
    period = st.selectbox(t("账单月份", "Billing month"), months, key="ops_bill_month")
    choices = {r["revision"]: r for r in rows if r["month"] == period}
    revision = st.selectbox(t("采集快照", "Observation"), list(choices), key="ops_bill_" + period,
                            format_func=lambda k: f"#{k} · {choices[k]['as_of'][:19].replace('T', ' ')} UTC")
    row = choices[revision]
    if rows[0]["month"] != now.strftime("%Y-%m"):
        st.info(t("本月尚未导入账单，以下为历史月份。", "No snapshot this month. Showing historical data."))
    elif period != now.strftime("%Y-%m") or revision != rows[0]["revision"]:
        st.info(t("当前查看的是较早的快照。", "An earlier snapshot is selected."))
    updated = _timestamp(row.get("updated_at", row["as_of"]))
    if not row["final"] and now - updated > timedelta(hours=48):
        st.warning(t("快照或账单更新时间已超过 48 小时。", "The observation or source update is over 48 hours old."))
    if "updated_at" in row:
        st.caption(t("来源更新时间", "Source updated") + f"　{updated:%Y-%m-%d %H:%M} UTC")
    a, b, c = st.columns(3)
    a.metric(t("预算已计费用", "AWS Budgets actual"), _usd(row.get("budget_actual")))
    b.metric(t("抵扣前未税费用", "Gross before tax"), _usd(row.get("gross")))
    net = t("账单净额", "Net bill") if row["final"] else t("预计账单净额", "Estimated net bill")
    c.metric(net, _usd(row.get("net")))
    deductions = [(t("已抵扣额度", "Applied credits"), "credits"),
                  (t("退款", "Refunds"), "refunds"), (t("税款", "Taxes"), "tax")]
    st.caption("　·　".join(f"{label} {_usd(row.get(key)).replace('$', 'USD ')}" for label, key in deductions))
    pct, crossed = usage(row)
    if pct is not None:
        st.progress(float(min(pct / 100, 1)), text=t(f"月度预算使用率 {pct:.2f}%", f"Monthly budget used {pct:.2f}%"))
        if crossed:
            st.warning(t(f"预算已超过 {crossed}% 提醒线。", f"Budget usage exceeded {crossed}%."))
    else:
        st.info(t("缺少 AWS Budgets 实际值，无法确认预算使用率。", "Budget usage needs an AWS Budgets actual."))
    if "services" in row:
        if row["basis"] == "gross" and "Skill Builder Individual" in row["services"]:
            other = sum((Decimal(v) for k,v in row["services"].items()
                         if k != "Skill Builder Individual"), Decimal(0))
            st.info(t(f"扣除 Skill Builder 订阅后，已列服务小计为 {other:.2f} 美元。该小计仍可能含其他工作负载。",
                      f"Listed services excluding Skill Builder total USD {other:.2f}. Other workloads may be included."))
        basis = {"gross": t("抵扣前未税", "Gross before tax"), "net": t("抵扣后", "Net"),
                 "mixed": t("混合口径，不做汇总", "Mixed basis, no total")}[row["basis"]]
        st.caption(t("已记录的服务明细", "Recorded services") + " · " + basis)
        st.dataframe([{t("服务", "Service"): name, t("金额 USD", "Amount USD"): _usd(value)}
                      for name, value in sorted(row["services"].items(), key=lambda p: -Decimal(p[1]))],
                     hide_index=True, use_container_width=True)


def render(st, root, now, lang, t):
    now = _utc(now)
    st.subheader(t("AWS 账户费用", "AWS account costs"))
    st.caption(t("来自账单和预算控制台的人工快照，可能包含其他项目，费用可能延迟。空白表示未获取。",
                 "Manual Bills and Budgets snapshots can lag and include other projects. A dash means unavailable."))
    st.caption(t("每月 50 美元预算不含抵扣、退款及税款。超过 50%、80%、100% 时提醒，不会自动停机。",
                 "Monthly $50 budget excludes credits, refunds and tax. Alerts above 50%, 80% and 100% do not stop spending."))
    try:
        rows = read(root)
    except (ValueError, OSError, TypeError, RecursionError):
        st.warning(t("无法核验私人账单快照。", "Private billing snapshots could not be verified."))
    else:
        if rows:
            _bill(st, rows, now, t)
        else:
            st.info(t("尚未导入账单。", "No billing snapshot imported."))
    st.divider()
    st.subheader(t("试运行成本估算", "Pilot schedule estimate"))
    st.caption(t("按 2026-12-27 项目单价计算，排除首次部署、额外传输和超额 CPU。与账户账单分开，不可相加。",
                 "Project assumptions dated 2026-12-27 exclude setup, extra transfers and surplus CPU. Do not add to the bill."))
    if START <= now < STOP:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        until = (start + timedelta(days=32)).replace(day=1)
        rows = []
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for label, begin, end in ((t("今日计划", "Scheduled today"), today, today + timedelta(days=1)),
                                  (t("本月至今", "Month to date"), start, now),
                                  (t("本月计划", "Planned this month"), start, until)):
            costs = estimate(begin, end)
            if costs:
                rows.append({t("范围", "Period"): label, t("截至 UTC", "Through UTC"): f"{costs['end']:%Y-%m-%d %H:%M}",
                             t("开机小时", "Host hours"): f"{costs['active']:.1f}",
                             t("预计费用 USD", "Estimated USD"): f"{_usd(costs['low'])} – {_usd(costs['high'])}"})
        st.dataframe(rows, hide_index=True, use_container_width=True)
    st.caption(t("每天 12 小时，主机与 IPv4 合计每小时 0.0722 美元。95 GiB 磁盘每月 7.60 美元，其他项目预留 3–6 美元，按 31 天分摊。",
                 "12h/day at USD 0.0722/h for compute and IPv4, USD 7.60 for 95 GiB disk plus USD 3–6 per 31 days."))
    message = t("计划仅计算至 2027-01-28 02:00 UTC。此后磁盘和独立采集仍可能产生费用。",
                "Estimate ends 2027-01-28 02:00 UTC. Storage and independent ingestion may continue to incur costs.")
    (st.warning if now >= STOP - timedelta(days=7) else st.caption)(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    root = parser.parse_args().root
    try:
        payload = sys.stdin.buffer.read(64_001)
        if len(payload) > 64_000:
            raise ValueError("Oversize input")
        data = json.loads(payload, parse_float=Decimal, object_pairs_hook=_unique)
        row = ingest(root, data, datetime.now(timezone.utc))
    except (ValueError, OSError, TypeError, RecursionError):
        parser.exit(1, "Billing import failed. Check fields, store integrity and writer access.\n")
    print("Imported billing period", row["month"], "revision", row["revision"])


if __name__ == "__main__":
    main()
