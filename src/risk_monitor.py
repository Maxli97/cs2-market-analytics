"""Refresh a bounded private snapshot. No model, trading or delivery credentials."""
import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from datetime import date, datetime, timedelta, timezone
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.parse import urlsplit

from dashboard.risk_links import TAGS, associate
from dashboard.risk_prices import scan
from dashboard.sql_tools import ReadOnlyTools
from src import risk_calendar, risk_journal, risk_valve


ROOT = Path("/var/lib/cs2-risk")
MAX_BYTES = 3_000_000
LINK_HOSTS = {"store.steampowered.com", "steamcommunity.com", "blast.tv", "pro.eslgaming.com"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url):
    if url not in (*risk_valve.URLS, *risk_calendar.URLS):
        raise ValueError("Unsupported risk endpoint")
    req = Request(url, headers={"User-Agent": "CS2MarketAnalytics/4.0", "Accept-Encoding": "identity"})
    with build_opener(NoRedirect()).open(req, timeout=12) as response:
        data = response.read(MAX_BYTES + 1)
        if response.status != 200 or not 0 < len(data) <= MAX_BYTES:
            raise ValueError("Invalid risk response")
        return data


def _write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def _validate(event):
    url = urlsplit(event["url"])
    if (url.scheme != "https" or url.netloc not in LINK_HOSTS
            or not event["tags"] or not set(event["tags"]) <= TAGS.keys()
            or event["level"] not in ("watch", "high")
            or not all(isinstance(event[key], str) and 0 < len(event[key]) <= 1500
                       for key in ("id", "title_zh", "title_en", "detail_zh", "detail_en", "source", "kind"))):
        raise ValueError("Invalid event")
    if event["kind"] == "tournament":
        if date.fromisoformat(event["at"]) > date.fromisoformat(event["end"]):
            raise ValueError("Inverted dates")
    elif datetime.fromisoformat(event["at"]).utcoffset() != timedelta(0):
        raise ValueError("Expected UTC timestamp")


def read(root=None):
    try:
        with ((root or ROOT) / "latest.json").open("rb") as f:
            doc = json.loads(f.read(MAX_BYTES + 1))
        if doc["version"] != 1 or not datetime.fromisoformat(doc["checked"]).tzinfo:
            return None
        for source in ("news", "calendar"):
            for event in doc[source]["events"]:
                _validate(event)
        if not isinstance(doc["prices"]["alerts"], list):
            return None
        return doc
    except (OSError, ValueError, AttributeError, TypeError, KeyError):
        return None


def _feed(root, module, last, now, download_fn):
    receipts = []

    def fetch(url):
        body = download_fn(url)
        digest = sha256(body).hexdigest()
        target = root / (digest + ".gz")
        if not target.exists():
            _write(target, gzip.compress(body, mtime=0))
        receipts.append({"url": url, "sha256": digest, "collected": now.isoformat()})
        return body

    try:
        events = module.collect(fetch, now)
        if len(events) > 200 or len({e["id"] for e in events}) != len(events):
            raise ValueError("Invalid feed size or duplicate")
        prior = {e["id"]: e for e in last.get("events", ())}
        for event in events:
            _validate(event)
            event["first_seen"] = prior.get(event["id"], {}).get("first_seen") or now.isoformat()
            event["receipt"] = receipts[-1]["sha256"]
        return dict(status="ok", events=events, success=now.isoformat(), receipts=receipts)
    except Exception as exc:
        print(module.__name__, type(exc).__name__)
        if last.get("success"):
            return dict(last, status="cached")
        if module is risk_calendar:
            return dict(status="fallback", events=module.fallback(now), success=None, receipts=[])
        return dict(status="unavailable", events=[], success=None, receipts=[])


def phase(event, now):
    """Exactly one current state per event. Rechecks cannot multiply reminders."""
    if event["kind"] == "tournament":
        if now.date() > date.fromisoformat(event["end"]):
            return "past"
        days = (date.fromisoformat(event["at"]) - now.date()).days
        if days <= 0:
            return "live"
        return "tomorrow" if days == 1 else "week" if days <= 7 else "planned"
    age = now - datetime.fromisoformat(event["at"])
    return "recent" if timedelta(0) <= age <= timedelta(days=7) else "past"


def refresh(root, tools, now, download_fn=download):
    root.mkdir(exist_ok=True, parents=True)
    previous = read(root) or {}
    news = _feed(root, risk_valve, previous.get("news", {}), now, download_fn)
    calendar = previous.get("calendar", {})
    if (calendar.get("status") != "ok"
            or datetime.fromisoformat(calendar["success"]).date() != now.date()):
        calendar = _feed(root, risk_calendar, calendar, now, download_fn)
    prices = scan(tools, now)
    events = [e for source in (news, calendar) if source["status"] == "ok"
              for e in source["events"] if e["at"][:10] <= now.date().isoformat()]
    prices["linked"] = True
    if events:
        try:
            associate(tools, events, prices["alerts"])
        except Exception as exc:
            prices["linked"] = False
            print("catalog", type(exc).__name__)
    doc = dict(version=1, checked=now.isoformat(), news=news, calendar=calendar, prices=prices)
    try:
        doc["journal"] = risk_journal.publish(root, tools, doc, now, phase)
    except Exception as exc:
        # Keep collecting public data even if private state is busy or unavailable.
        print("risk journal", type(exc).__name__)
        doc["journal"] = "unavailable"
    raw = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("Oversize risk report")
    _write(root / "latest.json", raw)
    return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Check the installed snapshot without fetching")
    now = datetime.now(timezone.utc)
    if parser.parse_args().verify:
        report = read()
        if (not report or not timedelta(0) <= now - datetime.fromisoformat(report["checked"]) < timedelta(minutes=10)
                or any(report[s]["status"] != "ok" for s in ("news", "calendar"))
                or report.get("journal") != "ok"
                or datetime.fromisoformat(risk_journal.latest(ROOT)[0]) != datetime.fromisoformat(report["checked"])
                or not report["prices"]["linked"] or len(report["prices"]["coverage"]) != 10
                or not all(any(r["window"] == window and r["status"] == "ok"
                               for r in report["prices"]["coverage"]) for window in ("6h", "1d"))
                or any(r["status"] == "error" for r in report["prices"]["coverage"])):
            raise SystemExit("Risk snapshot failed release checks")
    else:
        report = refresh(ROOT, ReadOnlyTools(), now)
    print(report["checked"], *(f"{s}={report[s]['status']}/{len(report[s]['events'])}"
                               for s in ("news", "calendar")),
          "alerts", len(report["prices"]["alerts"]),
          "journal", report["journal"],
          "coverage", [r["status"] for r in report["prices"]["coverage"]])
