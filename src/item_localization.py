"""Build display aliases from paired Valve localization tokens. No translation service."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen


# Fixed JSON export of the CS2 resource files, Steam manifest 2937179926468589707.
REVISION = "0a234f78bb1c201aa8505222343f4320a9086216"
BASE = f"https://raw.githubusercontent.com/ByMykel/counter-strike-file-tracker/{REVISION}/static/"
DIGESTS = {
    "csgo_english.json": "e4fdd1d0d3a06437ae1b977a05b66205bff06a27b73652cfefbdae6cae79fff2",
    "csgo_schinese.json": "2233b8ef6f7b48bc7ed011c7a6781f1a49b450f97e330fba5ead2bf930ec9d73",
    "items_game.json": "213d5e5712d294086be7bb551217749fa9d35d19ab1bd318ff62724c8f9cc8aa",
}


def read_source(name, folder=None):
    if folder:
        data = (Path(folder) / name).read_bytes()
    else:
        with urlopen(Request(BASE + name, headers={"User-Agent": "CS2-Market-Analytics"}), timeout=45) as r:
            data = r.read(12_000_001)
    if hashlib.sha256(data).hexdigest() != DIGESTS[name]:
        raise ValueError(f"Unexpected localization data for {name}")
    return json.loads(data)


def _token(key):
    return key.lstrip("#").casefold()


def _match(value):
    # Steam market identifiers cannot contain a slash. Preserve the database key.
    return value.replace("(Holo/Foil)", "(Holo-Foil)").casefold()


class ItemNames:
    def __init__(self, english, chinese, game):
        self.groups = defaultdict(lambda: defaultdict(set))
        self.pairs = {}
        self.events = {}
        target = {_token(key): value for key, value in chinese.items()}
        for raw, name in english.items():
            key = _token(raw)
            label = target.get(key)
            # The export represents digit-only Valve strings as JSON numbers.
            if type(name) is int:
                name = str(name)
            if type(label) is int:
                label = str(label)
            if not isinstance(name, str) or not isinstance(label, str):
                continue
            label = label.replace("\x08", "")  # Valve inline text formatting.
            if not name.strip() or not label.strip() or re.search(r"[\x00-\x1f<>]", label):
                continue
            self.pairs[key] = (name, label)
            if key.startswith("storeitem_"):
                self.add("store", key)
            if key.startswith("csgo_crate_") or key == "csgo_base_crate_key":
                self.add("container", key)
            if key.startswith("attrib_spraytintvalue_"):
                self.add("tint", key)
            if key.startswith("sfui_invtooltip_wear_amount_"):
                self.add("wear", key)
        for entry in game["items"].values():
            prefab = game["prefabs"].get(entry.get("prefab"), {})
            key = entry.get("item_name", prefab.get("item_name"))
            if key:
                self.add("base", key)
        for entry in game["sticker_kits"].values():
            group = ("patch" if entry.get("patch_material") else
                     "spray" if entry["name"].startswith("spray_") else "sticker")
            self.add(group, entry["item_name"])
        for category, field, group in (
            ("paint_kits", "description_tag", "paint"),
            ("music_definitions", "loc_name", "music"),
            ("keychain_definitions", "loc_name", "charm"),
        ):
            for entry in game[category].values():
                if entry.get(field):
                    self.add(group, entry[field])
                    if group == "charm" and entry.get("item_quality") == "tournament":
                        pair = self.pairs.get(_token(entry[field]))
                        if pair:
                            self.events[pair[0]] = entry["name"].removeprefix("kc_")
        for event in game["highlight_reels"].values():
            key = "highlightreel_" + event["id"].lower()
            self.add(event["id"].split("_")[0], key)
        for key in ("CSGO_Tool_Keychain", "keychain_kc_sticker_display_case", "CSGO_Tool_Patch",
                    "CSGO_Tool_Sticker", "CSGO_Tool_Spray", "CSGO_Type_MusicKit"):
            self.add("base", key)
        self.paint_by_weapon = defaultdict(set)
        weapons = {item["name"]: item.get("item_name") or
                   game["prefabs"].get(item.get("prefab"), {}).get("item_name")
                   for item in game["items"].values()}
        paint = {kit["name"]: kit.get("description_tag") for kit in game["paint_kits"].values()}
        for weapon_id, prefix in (("leather_handwraps", "handwrap_"), ("sporty_gloves", "sporty_"),
                                  ("specialist_gloves", "specialist_")):
            weapon = self.pairs.get(_token(weapons.get(weapon_id) or ""))
            for code, tag in paint.items():
                finish = self.pairs.get(_token(tag or ""))
                if weapon and finish and code.startswith(prefix):
                    self.paint_by_weapon[weapon[0], finish[0]].add(finish[1])
        for collection in game.get("item_sets", {}).values():
            for spec in collection.get("items", {}):
                pair = re.fullmatch(r"\[([^]]+)\](.+)", spec)
                if pair:
                    finish = self.pairs.get(_token(paint.get(pair[1]) or ""))
                    weapon = self.pairs.get(_token(weapons.get(pair[2]) or ""))
                    if finish and weapon:
                        self.paint_by_weapon[weapon[0], finish[0]].add(finish[1])

    def add(self, group, key):
        pair = self.pairs.get(_token(key))
        if pair:
            self.groups[group][_match(pair[0])].add(pair[1])

    def lookup(self, group, text):
        options = self.groups[group].get(_match(text), ())
        return next(iter(options)) if len(options) == 1 else None

    def lookup_tail(self, base, tail):
        if base in {"Sticker", "Sticker Slab", "Patch", "Sealed Graffiti"}:
            group = {"Patch": "patch", "Sealed Graffiti": "spray"}.get(base, "sticker")
            kit = self.lookup(group, tail)
            if kit or base != "Sealed Graffiti":
                return kit
            design, _, tint = tail.rpartition(" (")
            kit = self.lookup("spray", design)
            color = self.lookup("tint", tint[:-1])
            if kit and color and tail.endswith(")"):
                return f"{kit} ({color})"
            return None
        if base == "Music Kit":
            return self.lookup("music", tail)
        if base == "Charm":
            title, sep, detail = tail.partition(" | ")
            label = self.lookup("charm", title)
            if not sep:
                return label
            reel = self.lookup(self.events.get(title, ""), detail)
            return f"{label} | {reel}" if label and reel else None
        model, sep, condition = tail.rpartition(" (")
        if not sep or not tail.endswith(")"):
            return None
        grade = self.lookup("wear", condition[:-1])
        specific = self.paint_by_weapon.get((base, model), ())
        finish = next(iter(specific)) if len(specific) == 1 else self.lookup("paint", model)
        return f"{finish} ({grade})" if finish and grade else None

    def resolve(self, name):
        exact = self.lookup("container", name) or self.lookup("base", name) or self.lookup("store", name)
        if exact:
            return exact
        head, sep, tail = name.partition(" | ")
        qualities = []
        for key in ("unusual", "strange", "tournament"):
            prefix = self.pairs.get(key)
            if prefix and head.startswith(prefix[0] + " "):
                qualities.append(prefix[1])
                head = head[len(prefix[0]) + 1:]
        label = self.lookup("base", head)
        if not label:
            return None
        if qualities:
            template = self.pairs.get("itemnamewithqualityformat")
            if not template:
                return None
            label = template[1].replace("%s2", label).replace("%s3", "").replace("%s1", " ".join(qualities))
        if not sep:
            return label
        detail = self.lookup_tail(head, tail)
        return f"{label} | {detail}" if detail else None


def load_tokens(folder=None):
    english, chinese = (read_source(f"csgo_{language}.json", folder)["lang"]["Tokens"]
                        for language in ("english", "schinese"))
    return ItemNames(english, chinese, read_source("items_game.json", folder)["items_game"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    import psycopg
    tokens = load_tokens(args.source)
    with psycopg.connect(dbname="cs2", options="-c default_transaction_read_only=on -c statement_timeout=10000") as db:
        catalog = [row[0] for row in db.execute("SELECT market_hash_name FROM core.dim_item ORDER BY 1")]
    names = {name: label for name in catalog if (label := tokens.resolve(name))}
    if not names:
        raise ValueError("Empty localization map")
    with args.output.open("x", encoding="utf-8") as f:
        json.dump({"revision": REVISION, "names": names}, f, ensure_ascii=False, sort_keys=True)
    print(f"Mapped {len(names)} of {len(catalog)} exact names. Kept {len(catalog)-len(names)} originals.")


if __name__ == "__main__":
    main()
