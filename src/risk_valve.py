"""CS2 item notices from Valve's two English Steam RSS channels."""

from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
import re
from xml.etree import ElementTree


URLS = (
    "https://store.steampowered.com/feeds/news/app/730/?l=english",
    "https://steamcommunity.com/games/CSGO/rss/",
)
_SOURCES = {
    URLS[0]: ("https://store.steampowered.com/news/app/730/", "view/"),
    URLS[1]: ("https://steamcommunity.com/games/CSGO", "/announcements/detail/"),
}

_MESSAGES = {
    "trade_up": (
        "high", "炼金合约规则调整", "Trade Up Contract change",
        "核对合约允许的材料与产物。材料消耗量及产物供应量都可能变化。",
        "Check eligible inputs and outputs. Demand for inputs and supply of outputs could shift.",
    ),
    "drops": (
        "high", "掉落范围变更", "Drop pool change",
        "新增或移出掉落列表可能改变相关饰品的新增供应。",
        "Changes to eligible drops may affect the flow of new items.",
    ),
    "sale": (
        "high", "印花或胶囊促销", "Sticker or capsule sale",
        "官方促销可能改变相关商品的购买成本和二级市场供应。",
        "An official promotion may change acquisition costs and resale supply.",
    ),
    "supply": (
        "watch", "饰品发行或供应渠道变化", "Item availability update",
        "留意新品发行或获取渠道调整对相关品类供需的影响。",
        "Check for new releases or changes in how items can be obtained.",
    ),
    "sticker_use": (
        "watch", "印花使用规则变化", "Sticker application change",
        "可应用印花的范围变化可能影响印花需求。",
        "New ways of applying stickers could affect demand.",
    ),
}

_CATEGORIES = {
    "sticker": r"stickers?",
    "capsule": r"capsules?",
    "case": r"cases?",
    "terminal": r"terminals?",
    "skin": r"skins?|weapon (?:finishes|collections?)|[0-9]+ (?:new )?finishes",
    "knife": r"knife|knives",
    "glove": r"gloves?",
    "covert": r"covert",
    "charm": r"charms?|keychains?",
    "souvenir": r"souvenirs?",
    "patch": r"patch packs?|team patches",
}


class _Paragraphs(HTMLParser):
    """Retain inline label text, never HTML, attributes or embedded media."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        if not self.cdata_elem:
            self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "li", "div", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        self.handle_starttag(tag, ())


def _categories(text):
    return {tag for tag, pattern in _CATEGORIES.items() if re.search(r"\b(?:" + pattern + r")\b", text)}


def _scope(text):
    # Only restrict matches when exactly one Major edition is named explicitly.
    editions = set(re.findall(
        r"\b([a-z]{3,25} 20[0-9]{2}) (?:major|shop|viewer pass|champions|stickers?)\b", text
    ))
    editions.update(re.findall(r"\bmajor ([a-z]{3,25} 20[0-9]{2})\b", text))
    return next(iter(editions)).title() if len(editions) == 1 else None


def _classify(body):
    """Rules operate on individual statements to avoid mixing unrelated patch sections."""
    parser = _Paragraphs()
    parser.feed(body)
    parser.close()
    lines = [" ".join(s.lower().split()) for s in re.split(r"[\n.!?]+", "".join(parser.parts))]
    lines = [line for line in lines if line and not re.search(
        r"\b(?:fixed|fixes|bug|crash|glitch|preview|submit|workshop|rendering|visibility|"
        r"error message|last week|last month|no changes?|no updates?|unchanged|still available)\b", line
    )]
    groups = {}
    for i, line in enumerate(lines):
        tags = _categories(line)
        if (re.search(r"\btrade[ -]?up contracts?\b", line)
                and re.search(r"\b(?:extended|updated|added|changed|now|removed|exchange|allow|allows)\b", line)):
            # The materials and outputs are often given in the next two bullets.
            context = _categories(" ".join(lines[i:i + 3]))
            group = context & {"covert", "knife", "glove", "souvenir"}
            groups.setdefault("trade_up", set()).update(group or {"skin"})
        elif (re.search(r"\b(?:drop (?:pool|list)|weekly care packages?|weekly drops?)\b", line)
              and re.search(r"\b(?:added|removed|replaced|rotated|changed|updated|now|available|no longer)\b", line)):
            groups.setdefault("drops", set()).update(tags or {"skin", "case"})
        elif tags & {"sticker", "capsule"} and re.search(r"\bon sale\b|\bdiscount(?:ed|s)?\b|% off\b", line):
            groups.setdefault("sale", set()).update(tags & {"sticker", "capsule"})
        elif "sticker" in tags and re.search(r"\b(?:added support for applying|can now (?:be applied|apply))\b", line):
            groups.setdefault("sticker_use", set()).add("sticker")
        elif tags and re.search(
            r"\b(?:now available|now be acquired|no longer available|last chance|available until|"
            r"added (?:\w+ ){0,2}new|introducing|releasing|shipping|removed .{1,160} from the armory|"
            r"added (?:the )?[\w -]{1,45} (?:case|capsule|terminal|collection)|"
            r"release the|new (?:weapon collections?|cases?|gloves?|knives|skins?|stickers?))\b", line
        ):
            groups.setdefault("supply", set()).update(tags)
    # A shop launch and discount on the same category need just one alert.
    if "supply" in groups:
        groups["supply"] -= groups.get("sale", set()) | groups.get("drops", set())
    return {k: sorted(v) for k, v in groups.items() if v}, _scope(" ".join(lines))


def _message(kind, tags):
    level, zh, en, detail_zh, detail_en = _MESSAGES[kind]
    if kind == "sale":
        if tags == ["sticker"]:
            zh, en = "印花促销", "Sticker sale"
        elif tags == ["capsule"]:
            zh, en = "胶囊促销", "Capsule sale"
    if kind == "trade_up" and "souvenir" in tags:
        zh, en = "纪念品炼金规则调整", "Souvenir trade-up change"
    if kind == "trade_up" and "covert" in tags:
        zh, en = "隐秘级炼金规则调整", "Covert trade-up change"
    return level, zh, en, detail_zh, detail_en


def _parse(raw, endpoint, now):
    text = raw.decode("utf-8-sig")
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("Unexpected RSS declarations")
    root = ElementTree.fromstring(text)
    base, suffix = _SOURCES[endpoint]
    items = root.findall("channel/item")
    if (root.tag != "rss" or len(root.findall("channel")) != 1 or not 1 <= len(items) <= 100
            or root.findtext("channel/link") != base):
        raise ValueError("Expected the CS2 RSS channel")
    notices = []
    for item in items:
        link = item.findtext("link", "")
        body = item.findtext("description", "").strip()
        title = item.findtext("title", "").strip()
        at = parsedate_to_datetime(item.findtext("pubDate", ""))
        if (not body or not title or at.tzinfo is None
                or not re.fullmatch(re.escape(base + suffix) + r"[1-9][0-9]{0,19}", link)):
            raise ValueError("Invalid CS2 announcement")
        if at > now:
            continue
        at = at.astimezone(timezone.utc)
        groups, scope = _classify(body)
        for kind, tags in groups.items():
            level, zh, en, detail_zh, detail_en = _message(kind, tags)
            # Store event IDs and Community announcement IDs differ, timestamps agree.
            notice = dict(id=f"valve-{int(at.timestamp())}-{kind}", source="Valve",
                          at=at.isoformat(), kind=kind, level=level, url=link, tags=tags,
                          title_zh=zh, title_en=en, detail_zh=detail_zh, detail_en=detail_en)
            if scope and set(tags) <= {"sticker", "capsule", "charm", "souvenir", "patch"} and kind != "trade_up":
                notice["scope"] = scope
            notices.append((at, title == "Counter-Strike 2 Update", notice))
    # A release often has both a patch note and a marketing post within minutes.
    # Prefer the scoped note, keeping separate subjects and different editions.
    kept = []
    for at, patch, event in sorted(notices, key=lambda n: ("scope" in n[2], n[1], n[0]), reverse=True):
        if any(event["id"] == other["id"] or (
                patch != was_patch and abs((at - when).total_seconds()) <= 300
                and event["kind"] == other["kind"] and event["tags"] == other["tags"]
                and event.get("scope", other.get("scope")) == other.get("scope"))
               for when, was_patch, other in kept):
            continue
        kept.append((at, patch, event))
    return sorted((entry[2] for entry in kept), key=lambda e: e["id"], reverse=True)


def collect(fetch, now):
    """Fetch one official RSS window. Only use the alternate on failure."""
    if now.utcoffset() is None:
        raise ValueError("A timezone-aware observation is required")
    for endpoint in URLS:
        try:
            return _parse(fetch(endpoint), endpoint, now)
        except (OSError, HTTPException, RuntimeError, ValueError, OverflowError, ElementTree.ParseError) as exc:
            if endpoint == URLS[-1]:
                raise ValueError("Both Valve news feeds were unavailable or invalid") from exc
