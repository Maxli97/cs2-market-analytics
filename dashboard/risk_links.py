"""Match public events to catalog metadata and historical price observations."""
from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path

from src.item_localization import REVISION


TAGS = {
    "sticker": ("印花", "Stickers"),
    "capsule": ("胶囊", "Capsules"),
    "case": ("武器箱", "Weapon cases"),
    "terminal": ("终端", "Terminals"),
    "skin": ("武器皮肤", "Weapon finishes"),
    "covert": ("隐秘级武器皮肤", "Covert weapon finishes"),
    "knife": ("刀具", "Knives"),
    "glove": ("手套", "Gloves"),
    "charm": ("挂件", "Charms"),
    "souvenir": ("纪念品", "Souvenirs"),
    "patch": ("布章", "Patches"),
}

_RULES = json.loads(Path(__file__).with_name("risk_weapons.json").read_bytes())
if _RULES["revision"] != REVISION or not _RULES["covert"]:
    raise ValueError("Rebuild the Covert rules for this game revision")

# The pilot publishes names even when type and rarity columns are empty.
# A category is a research cohort, never proof of trade-up eligibility.
CATALOG = """
SELECT market_hash_name, array_remove(ARRAY[
  CASE WHEN market_hash_name LIKE 'Sticker | %%' THEN 'sticker' END,
  CASE WHEN market_hash_name LIKE '%% Capsule%%' AND market_hash_name NOT LIKE '%% Key' THEN 'capsule' END,
  CASE WHEN market_hash_name ~ ' Case( [0-9]+)?$' THEN 'case' END,
  CASE WHEN market_hash_name LIKE '%% Terminal' THEN 'terminal' END,
  CASE WHEN item_type='weapon' OR (market_hash_name NOT LIKE '★ %%'
    AND market_hash_name ~ ' [|] .+ [(](Factory New|Minimal Wear|Field-Tested|Well-Worn|Battle-Scarred)[)]$')
    THEN 'skin' END,
  CASE WHEN market_hash_name NOT LIKE 'Souvenir %%' AND
    ((item_type='weapon' AND lower(rarity)='covert' AND is_souvenir IS FALSE)
     OR split_part(replace(market_hash_name,'StatTrak™ ',''),' (',1)=ANY(%s::text[]))
    THEN 'covert' END,
  CASE WHEN market_hash_name LIKE '★ %%' AND market_hash_name !~ ' (Gloves|Hand Wraps) [|]' THEN 'knife' END,
  CASE WHEN market_hash_name LIKE '★ %%' AND market_hash_name ~ ' (Gloves|Hand Wraps) [|]' THEN 'glove' END,
  CASE WHEN market_hash_name LIKE 'Charm | %%' OR market_hash_name LIKE 'Souvenir Charm | %%' THEN 'charm' END,
  CASE WHEN market_hash_name LIKE 'Souvenir %%' OR market_hash_name LIKE '%% Souvenir Package' THEN 'souvenir' END,
  CASE WHEN market_hash_name LIKE 'Patch | %%' THEN 'patch' END
], NULL) AS tags FROM core.dim_item
"""
SELECTED = CATALOG + " WHERE market_hash_name = ANY(%s::text[]) LIMIT 501"
SAMPLES = f"""SELECT market_hash_name, count(*) OVER () AS total FROM ({CATALOG}) c
WHERE tags && %s::text[] AND strpos(lower(market_hash_name), lower(%s))>0
ORDER BY market_hash_name LIMIT 6"""


def item_tags(tools, names):
    if len(names) > 501:
        raise ValueError("Too many variants")
    if not names:
        return {}
    return {row["market_hash_name"]: row["tags"]
            for row in tools._query(SELECTED, (_RULES["covert"], sorted(names)))}


def examples(tools, event):
    """Sample exact catalog variants for one selected event, including its scope."""
    rows = tools._query(SAMPLES, (_RULES["covert"], event["tags"], event.get("scope") or ""))
    return (rows[0]["total"] if rows else 0, [r["market_hash_name"] for r in rows])


def related(event, name, tags):
    return (bool(set(event["tags"]).intersection(tags))
            and (event.get("scope") or "").casefold() in name.casefold())


def overlaps(event, alert):
    """Require a post-release endpoint. Daily closes lack an intraday timestamp."""
    tournament = event["kind"] == "tournament"
    if tournament:
        start = datetime.combine(date.fromisoformat(event["at"]), time.min, timezone.utc)
        stop = datetime.combine(date.fromisoformat(event["end"]), time.min, timezone.utc) + timedelta(days=1)
    else:
        start = datetime.fromisoformat(event["at"])
        stop = start + timedelta(days=7)
    if alert["window"] == "1d":
        day = date.fromisoformat(alert["at"][:10])
        if tournament:
            return start.date() <= day < stop.date()
        return start.date() < day <= stop.date()
    return bool(alert.get("source_updated_at")) and all(
        start <= datetime.fromisoformat(alert[key]) < stop for key in ("at", "source_updated_at"))


def associate(tools, events, alerts):
    """Join by category, optional series and time. Keep unmatched moves visible."""
    tags = item_tags(tools, {row["item"] for row in alerts})
    for row in alerts:
        row["related"] = [e["id"] for e in events
                          if related(e, row["item"], tags.get(row["item"], ())) and overlaps(e, row)]
