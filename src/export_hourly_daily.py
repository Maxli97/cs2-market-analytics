"""Export an audited day-only run as UTF-8 CSVs sized for Excel worksheets."""
import argparse
from contextlib import contextmanager, ExitStack
import csv
from datetime import date
import gzip
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from src.audit_hourly_daily import audit
from src.openskin_bulk import MARKETS


MAX_ROWS = 1_000_000
LABELS = {"buff": "BUFF163", "youpin": "YouPin", "steam": "Steam",
          "csfloat": "CSFloat", "skinport": "Skinport"}
FIELDS = ("hours", "valid", "open", "high", "low", "close", "mean", "sum")
HEADER = ("商品市场原名", "日期（UTC）", "返回小时数", "有效小时数", "开盘价（USD）", "最高价（USD）",
          "最低价（USD）", "收盘价（USD）", "小时均价（USD）", "有效价格合计（USD）", "批次")


@contextmanager
def _csv(archive, name, header):
    with archive.open(name + ".csv", "w") as stream:
        with io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
            writer = csv.writer(text)
            writer.writerow(header)
            yield writer


def _safe_name(name):
    # Excel can interpret even a quoted CSV cell as a formula.
    if name.lstrip().startswith(("=", "+", "-", "@")) or any(ord(c) < 32 for c in name):
        raise ValueError("Unsafe spreadsheet name. Keep the exact original in JSON only.")
    return name


def _market(archive, market, root, summary, coverage, receipts):
    count = 0
    writer = None
    with ExitStack() as files:
        for page in range(summary["pages"]):
            path = root / f"page-{page:05d}" / f"{market}.daily.json.gz"
            payload = path.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if digest != path.with_name(path.name + ".sha256").read_text("ascii").strip():
                raise ValueError("Archive changed since audit")
            data = json.loads(gzip.decompress(payload))
            batch = f"{market}-{page:05d}"
            receipts.append((batch, data["received_utc"], data["request_id"], data["wire_sha256"],
                             digest, len(data["days"]), data["points"], data["valid"]))
            for name, days in sorted(data["days"].items()):
                _safe_name(name)
                coverage.setdefault(name, {})[market] = sum(d["valid"] > 0 for d in days.values())
                for day, row in sorted(days.items()):
                    if count % MAX_ROWS == 0:
                        files.close()
                        filename = f"{LABELS[market]}-{count // MAX_ROWS + 1:02d}"
                        writer = files.enter_context(_csv(archive, filename, HEADER))
                    writer.writerow((name, day, *(row[key] for key in FIELDS), batch))
                    count += 1
    if count != summary["markets"][market]["daily_rows"]:
        raise ValueError("Export row count differs from audit")


def export(catalog, first, last, root, target):
    report = audit(catalog, first, last, root)
    coverage, receipts = {}, []
    pending = target.with_name(target.name + ".pending")
    if target.exists():
        raise FileExistsError(target)
    with ZipFile(pending, "x", compression=ZIP_DEFLATED, compresslevel=5) as archive:
        for market in MARKETS:
            _market(archive, market, root, report, coverage, receipts)
        if len(coverage) != report["catalog_items"] or len(receipts) != report["totals"]["files"]:
            raise ValueError("Export is incomplete")
        with _csv(archive, "01_商品覆盖", ["商品市场原名", *(LABELS[m] + " 有效天数" for m in MARKETS)]) as writer:
            for name, stats in sorted(coverage.items()):
                writer.writerow((name, *(stats[m] for m in MARKETS)))
        with _csv(archive, "02_每日覆盖", ("市场", "日期（UTC）", "日记录数", "有正价的商品数",
                                        "返回小时点数", "有效小时点数")) as writer:
            for market, stats in report["markets"].items():
                for day, values in stats["by_date"].items():
                    writer.writerow((LABELS[market], day, values["daily_rows"], values["valid_days"],
                                     values["points"], values["valid"]))
        with _csv(archive, "03_来源批次", ("批次", "接收时间（UTC）", "请求标识", "原始响应 SHA-256",
                                       "日线文件 SHA-256", "商品数", "返回小时点数", "有效小时点数")) as writer:
            writer.writerows(receipts)
        counts = report["totals"]
        note = f"""OpenSkin 小时历史汇总日线  |  {first} 至 {last}（UTC，含首尾）

本次查询 {report['catalog_items']:,} 个商品变体和 {len(MARKETS)} 个市场。
共收到 {counts['points']:,} 个小时价格点，其中 {counts['valid']:,} 个为正价。
汇总后共 {counts['daily_rows']:,} 条商品与市场日记录，其中 {counts['valid_days']:,} 条有有效价格。

先打开 01_商品覆盖，按商品市场原名查看各市场有正价的天数。
02_每日覆盖列出各市场每天的覆盖数量，03_来源批次用于追溯请求。
各市场 CSV 按商品和 UTC 日期列出日线，使用美元计价。

开盘价和收盘价分别取当天首次和末次有效的小时价格。最高价和最低价也只计算正价。
小时均价为有效价格合计除以有效小时数。跨日平均时可将合计相加，再除以总有效小时数。
缺少小时不补值。有效小时数小于 24 表示当天数据不完整。
只返回非正价的日期保留计数，价格为空。整天没有返回数据时不生成该日记录。
价格来自 OpenSkin 公开历史接口，不能推断实际成交价。此汇总与原生日线、项目采集卖价各自独立。
仅保留日汇总、覆盖统计及校验信息。原始小时响应已在内存中处理，未存档。
"""
        archive.writestr("00_说明.txt", note.encode("utf-8-sig"))
    with ZipFile(pending) as archive:
        if archive.testzip() is not None:
            raise ValueError("Invalid export ZIP")
    pending.rename(target)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("first", type=date.fromisoformat)
    parser.add_argument("last", type=date.fromisoformat)
    parser.add_argument("root", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    report = export(args.catalog, args.first, args.last, args.root, args.target)
    for stats in [report["totals"], *report["markets"].values()]:
        stats.pop("by_date")
    print(json.dumps(report, sort_keys=True))
