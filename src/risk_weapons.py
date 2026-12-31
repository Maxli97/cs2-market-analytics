"""Build a compact Covert-name rule set from the pinned Valve definitions."""
import argparse
import json
from pathlib import Path
import re

from src.item_localization import REVISION, read_source


def derive(game, tokens):
    language = {key.casefold(): value for key, value in tokens.items()}

    def token(key):
        return language.get((key or "").lstrip("#").casefold())

    weapons = {item["name"]: token(item.get("item_name") or
               game["prefabs"].get(item.get("prefab"), {}).get("item_name"))
               for item in game["items"].values()}
    paints = {p["name"]: token(p.get("description_tag")) for p in game["paint_kits"].values()}
    names = set()
    for key, collection in game["client_loot_lists"].items():
        if not key.endswith("_ancient"):
            continue
        for entry in collection:
            pair = re.fullmatch(r"\[([^]]+)\](weapon_.+)", entry)
            if pair and weapons.get(pair[2]) and paints.get(pair[1]):
                names.add(weapons[pair[2]] + " | " + paints[pair[1]])
    if not names:
        raise ValueError("Missing Covert weapons")
    return {"revision": REVISION, "covert": sorted(names)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    rules = derive(read_source("items_game.json", args.source)["items_game"],
                   read_source("csgo_english.json", args.source)["lang"]["Tokens"])
    path = Path(__file__).resolve().parents[1] / "dashboard" / "risk_weapons.json"
    path.write_text(json.dumps(rules, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
