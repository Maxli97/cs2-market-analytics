"""Read-only matched V3 replay. Input is the verified day-only ZIP on stdin."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
import gzip
import hashlib
import io
import json
from statistics import median
import sys
from time import perf_counter
from zipfile import ZipFile

from dashboard.forecast import HORIZONS, compare_windows, reduction
from dashboard.market_analysis import panel
from dashboard.sql_tools import ReadOnlyTools
from dashboard.year_history import FIRST, LAST, archive_index, merge_series
from src.openskin_bulk import MARKETS

# The exact two historical pages used in test.benchmark_v3, including the
# original (pre-correction) final 30 prices. Never source names from rankings.
ZIP_DIGEST = "f983d03b5cc42e4e46445d6447f63afcc0b102bdf9fd1cc1db4b45d6582baa22"
DAY = timedelta(days=1)
OLD_END = LAST - DAY
EXPECTED = {
    (0, 1): (868, 15531, 53, 49), (1, 1): (767, 13727, 54, 74),
    (0, 7): (862, 5167, 258, 51), (1, 7): (762, 4568, 206, 82),
}


def original_pages(stream):
    body = stream.read(54_566_490)
    if hashlib.sha256(body).hexdigest() != ZIP_DIGEST:
        raise ValueError("Not the verified candle archive")
    all_names = set()
    with ZipFile(io.BytesIO(body)) as archive:
        for page in (0, 1):
            markets = {}
            names = None
            for market in MARKETS:
                path = f"page-{page:05d}/{market}.daily.json.gz"
                raw = archive.read(path)
                digest = hashlib.sha256(raw).hexdigest()
                if digest != archive.read(path + ".sha256").decode().strip():
                    raise ValueError("Original slice digest mismatch")
                data = json.loads(gzip.decompress(raw))
                req = data["request"]
                if (req["from"] != (OLD_END-29*DAY).isoformat() or req["to"] != OLD_END.isoformat()
                        or req["marketplace"] != market or len(data["days"]) != 500
                        or (names is not None and set(data["days"]) != names)):
                    raise ValueError("Unexpected historical cohort")
                names = set(data["days"])
                markets[market] = (data, digest)
            if all_names & names:
                raise ValueError("Duplicate sample group")
            all_names |= names
            for name in sorted(names):
                rows = {}
                for market, (data, digest) in markets.items():
                    rows[market] = dict(market_code=market, market_hash_name=name, revision=1,
                        first_day=OLD_END-29*DAY, last_day=OLD_END, daily_sha256=digest,
                        request_id=data["request_id"], wire_sha256=data["wire_sha256"],
                        received_at=data["received_utc"], samples=data["days"][name])
                yield page, name, rows


class Measures:
    """Pool individual errors and track wins/median relative error by series separately."""
    def __init__(self):
        self.stats = Counter()
        self.mape = {k: [] for k in ("old", "year", "base")}
        self.errors = []

    def add(self, trial):
        old, new = trial["short"], trial["long"]
        if old["current"]["estimate"] is None:
            return
        a, b = old["scores"], trial["common_scores"]
        if not b or a["count"] != b["count"] or new["current"]["estimate"] is None:
            raise ValueError("Lost an original test series")
        s = self.stats
        s["series"] += 1
        s["pairs"] += a["count"]
        s["old_hits"] += a["direction_hits"]
        s["year_hits"] += b["direction_hits"]
        s["old_train"] += old["current"]["train_count"]
        s["year_train"] += new["current"]["train_count"]
        for short, long in zip(old["pairs"], trial["common"]):
            self.errors.append((abs(short["estimate"] - short["actual"]),
                                abs(long["estimate"] - long["actual"])))
            s["changed_volume"] += short["uses_volume"] != long["uses_volume"]
        for label, before, after in (("old_base", a["model_mae"], a["baseline_mae"]),
                                      ("year_base", b["model_mae"], b["baseline_mae"]),
                                      ("year_old", b["model_mae"], a["model_mae"])):
            s[label + "_win"] += before < after
            s[label + "_tie"] += before == after
        for key, rows, field in (("old", old["pairs"], "estimate"),
                                 ("year", trial["common"], "estimate"),
                                 ("base", trial["common"], "origin_close")):
            relative = Decimal(0)
            for p in rows:
                error = p[field] - p["actual"]
                s[key + "_abs"] += abs(error)
                s[key + "_sq"] += error**2
                relative += abs(error) / p["actual"]
            self.mape[key].append(100*relative/len(rows))

    def result(self):
        s = self.stats
        out = {k: v for k, v in s.items() if not k.endswith(("_abs", "_sq"))}
        if not s["series"]:
            return {"series": 0, "pairs": 0}
        for key in self.mape:
            out[key + "_mae"] = s[key + "_abs"] / s["pairs"]
            out[key + "_rmse"] = (s[key + "_sq"] / s["pairs"]).sqrt()
            out[key + "_median_mape"] = median(self.mape[key])
        for metric in ("mae","rmse","median_mape"):
            out[metric+"_reduction"] = reduction(out["old_"+metric], out["year_"+metric])
        # Diagnostic only, separate from all untrimmed headline results.
        # Use a symmetric ordering so neither model selects favorable rows.
        size = max(1, len(self.errors) // 100)
        tail = sorted(self.errors, key=max, reverse=True)[:size]
        for j, key in enumerate(("old", "year")):
            out[key + "_tail_error"] = sum(p[j] for p in tail)
        out["tail_n"] = size
        out["non_tail_reduction"] = reduction(
            s["old_abs"] - out["old_tail_error"], s["year_abs"] - out["year_tail_error"])
        return {k: round(float(v), 8) if isinstance(v, Decimal) else v for k,v in out.items()}


def run(stream, reader):
    cases = ("original", "annual")
    totals = {(case,h): Measures() for case in cases for h in HORIZONS}
    splits = {key: Measures() for key in EXPECTED}
    by_market = {(case,m,h): Measures() for case in cases for m in MARKETS for h in HORIZONS}
    start = perf_counter()
    for i, (page, item, old) in enumerate(original_pages(stream), 1):
        idx = archive_index(item, reader.annual_history(item))
        for market in MARKETS:
            parts = idx[market, "hourly"]
            for case in cases:
                original = case == "original"
                end = OLD_END if original else LAST
                tail = old[market] if original else parts[-1]
                # Both comparisons retain V3's eligibility rule at the cutoff.
                if any(not tail["samples"].get((end - j*DAY).isoformat(), {}).get("valid") for j in range(4)):
                    continue
                history = merge_series(parts, old[market] if original else None)
                native = [] if original or market != "steam" else [merge_series(idx[market, "daily"])]
                points = panel(item, [history], native, end+DAY)[market]
                if points[0]["price_date"] != FIRST or points[-1]["price_date"] != end:
                    raise ValueError("Invalid evaluation bounds")
                for h in HORIZONS:
                    trial = compare_windows(points, h, end+DAY, full_replay=False)
                    totals[case, h].add(trial)
                    if original:
                        splits[page,h].add(trial)
                    by_market[case,market,h].add(trial)
        if i % 100 == 0:
            print("Checked", i, "items, seconds", round(perf_counter()-start,1), flush=True)
    for key, values in EXPECTED.items():
        observed = splits[key].stats
        if tuple(observed[k] for k in ("series","pairs","old_base_win","old_base_tie")) != values:
            raise ValueError(f"Original baseline failed reproduction for {key}")
    print("PASS reproduced original evaluation on both pages", flush=True)
    for (case,m,h), metrics in by_market.items():
        row = metrics.result()
        print(case,m,h,*(row.get(k) for k in ("series","pairs","year_old_win","old_mae","year_mae",
                                              "mae_reduction","rmse_reduction","non_tail_reduction")))
    for key, metrics in totals.items():
        print(*key, json.dumps(metrics.result(), sort_keys=True), flush=True)


if __name__ == "__main__":
    run(sys.stdin.buffer, ReadOnlyTools())
