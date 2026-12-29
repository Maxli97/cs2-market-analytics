"""Display and lookup only. The database key is always the original market_hash_name."""
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

from src.item_localization import REVISION


ALIAS_FILE = Path(__file__).with_name("catalog.zh.json")


def _search_text(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().replace("|", " ").split())


@lru_cache(maxsize=1)
def _catalog():
    try:
        document = json.loads(ALIAS_FILE.read_bytes())
        aliases = document["names"]
        if document["revision"] != REVISION or not isinstance(aliases, dict):
            raise ValueError
        if any(not isinstance(k, str) or not isinstance(v, str) or not v.strip()
               for k, v in aliases.items()):
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError):
        return {}, {}, {}
    return aliases, Counter(aliases.values()), {
        key: _search_text(value) for key, value in aliases.items()}


def item_label(name, lang):
    if lang != "zh":
        return name
    aliases, counts, _ = _catalog()
    label = aliases.get(name)
    if not label:
        return name
    return f"{label} · {name}" if counts[label] > 1 else label


def search_items(tools, text, lang):
    """Allow a Chinese search to survive a language switch without merging names."""
    text = text.strip()
    if not 2 <= len(text) <= 150:
        return []
    originals = [row["market_hash_name"] for row in tools.search_items(text)]
    if not re.search(r"[\u3400-\u9fff]", text):
        return originals
    _, _, index = _catalog()
    normalized = _search_text(text)
    words = normalized.split()
    hits = [key for key, value in index.items() if all(word in value for word in words)]
    hits.sort(key=lambda key: (index[key] != normalized, not index[key].startswith(normalized),
                               len(index[key]), key))
    if not hits:
        return originals
    available = set(tools.match_names(hits[:50]))
    ordered = [key for key in hits[:50] if key in available]
    return list(dict.fromkeys([*ordered, *originals]))[:25]
