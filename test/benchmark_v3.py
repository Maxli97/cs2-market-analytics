"""Replay the fixed 500-variant validation sample, without network access or live volumes."""
import argparse
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import median

from dashboard.forecast import HORIZONS, forecast
from dashboard.market_analysis import anomalies, panel
from src.audit_hourly_daily import _read
from src.openskin_bulk import MARKETS


def benchmark(folder):
    for market in MARKETS:
        path = folder / (market + ".daily.json.gz")
        batch, _ = _read(path)
        req = batch["request"]
        names = set(req["items"])
        assert set(batch["days"]) == names and req["marketplace"] == market and len(names) == 500
        start, end = date.fromisoformat(req["from"]), date.fromisoformat(req["to"])
        as_of = end + timedelta(days=1)
        fields = dict(market_code=market, first_day=start, last_day=end, revision=1,
                      daily_sha256=path.with_name(path.name + ".sha256").read_text().strip(),
                      request_id=batch["request_id"], wire_sha256=batch["wire_sha256"],
                      received_at=batch["received_utc"])
        results = {h: [] for h in HORIZONS}
        n_checked = n_flags = 0
        for name, samples in batch["days"].items():
            rows = [dict(fields, market_hash_name=name, samples=samples)]
            points = panel(name, rows, [], as_of)[market]
            flags = anomalies(points)
            n_checked += sum(p["flag"] is not None for p in flags)
            n_flags += sum(p["flag"] is True for p in flags)
            for h in results:
                trial = forecast(points, h, as_of)
                if trial["current"]["estimate"] is not None:
                    results[h].append(trial)
        print(market, end, "checked", n_checked, "flagged", n_flags, flush=True)
        for h, runs in results.items():
            scores = [run["scores"] for run in runs]
            # Scale-free comparison across different price levels, one vote per variant.
            def normalized(label):
                return median(sum(abs(row[label] / row["actual"] - 1) for row in run["pairs"])
                              * Decimal(100) / len(run["pairs"]) for run in runs) if runs else None
            print(h, "eligible", len(runs), "pairs", sum(s["count"] for s in scores),
                  "lower MAE", sum(s["model_mae"] < s["baseline_mae"] for s in scores),
                  "ties", sum(s["model_mae"] == s["baseline_mae"] for s in scores),
                  "median item MAPE (model/base)",
                  *[round(normalized(k), 3) if runs else None for k in ("estimate", "origin_close")],
                  flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("page", type=Path)
    benchmark(parser.parse_args().page)
