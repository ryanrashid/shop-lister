"""TCGdex (api.tcgdex.net): free, no key. Card identity (set, number, rarity) and market prices
(TCGplayer USD, Cardmarket EUR) are embedded in each card. Everything card-database-specific is
in this file, so switching to another source later means rewriting only this.
"""
import json, sys, urllib.error, urllib.parse, urllib.request

from .config import CARD_LANG

API = "https://api.tcgdex.net/v2"
_sets = {}


def get(path, **params):
    url = f"{API}/{CARD_LANG}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": "shop-lister"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        if e.code != 404:
            print(f"  ! TCGdex {path} HTTP {e.code}", file=sys.stderr)
        return None


def _num(x):
    """'007' / '7' / 'TG07' -> comparable form."""
    x = str(x or "").strip().upper()
    return x.lstrip("0") or x


def set_info(set_id):
    if set_id not in _sets:
        _sets[set_id] = get(f"/sets/{urllib.parse.quote(set_id)}") or {}
    return _sets[set_id]


def find(name, number, set_total="", set_name=""):
    """Cards matching the printed name + number. set_total (the 165 in 199/165) and set_name narrow it.
    Returns (matches, note): full card dicts, best first."""
    brief = get("/cards", name=name) or []
    hits = [c for c in brief if _num(c.get("localId")) == _num(number)]
    if not hits and " " in name:   # e.g. Claude said "Charizard ex SIR": retry with the first word
        brief = get("/cards", name=name.split()[0]) or []
        hits = [c for c in brief if _num(c.get("localId")) == _num(number)]
    cards = [c for c in (get(f"/cards/{urllib.parse.quote(h['id'])}") for h in hits[:15]) if c]
    if str(set_total).strip().isdigit():   # subset numbers like RC25/RC32 or TG05/TG30 skip this step
        want = str(set_total).strip().lstrip("0")
        same = [c for c in cards if str((c.get("set", {}).get("cardCount") or {}).get("official", "")).lstrip("0") == want]
        cards = same or cards
    if len(cards) > 1 and set_name:
        same = [c for c in cards if set_name.lower() in c.get("set", {}).get("name", "").lower()
                or c.get("set", {}).get("name", "").lower() in set_name.lower()]
        cards = same or cards
    note = "" if len(cards) == 1 else ("no card with that name and number" if not cards
                                       else f"{len(cards)} possible cards; first one used")
    return cards, note


VARIANT_KEYS = {"reverse holo": ["reverse-holofoil"], "holo": ["holofoil", "unlimited-holofoil"],
                "normal": ["normal", "unlimited"], "1st edition": ["1st-edition-holofoil", "1st-edition"]}


def price(card, finish="normal"):
    """(TCGplayer market price in USD, which variant it is for), or (None, why)."""
    tp = ((card.get("pricing") or {}).get("tcgplayer")) or {}
    variants = {k: v for k, v in tp.items() if isinstance(v, dict) and v.get("marketPrice")}
    if not variants:
        return None, "no TCGplayer price"
    for k in VARIANT_KEYS.get(finish.lower(), []):
        if k in variants:
            return float(variants[k]["marketPrice"]), k
    if len(variants) == 1:
        k = next(iter(variants))
        return float(variants[k]["marketPrice"]), k
    return None, f"finish '{finish}' not priced; TCGplayer has {', '.join(variants)}"


def summary(card):
    s = card.get("set") or {}
    info = set_info(s.get("id", "")) if s.get("id") else {}
    official = (s.get("cardCount") or {}).get("official") or (info.get("cardCount") or {}).get("official") or ""
    return {"id": card.get("id"), "name": card.get("name"), "number": card.get("localId"),
            "set_total": official, "set": s.get("name", ""), "rarity": card.get("rarity", ""),
            "category": card.get("category", ""), "hp": card.get("hp", ""),
            "illustrator": card.get("illustrator", ""), "year": (info.get("releaseDate") or "")[:4],
            "variants": card.get("variants") or {}, "updated": ((card.get("pricing") or {}).get("tcgplayer") or {}).get("updated", ""),
            "prices": {k: float(v["marketPrice"]) for k, v in (((card.get("pricing") or {}).get("tcgplayer")) or {}).items()
                       if isinstance(v, dict) and v.get("marketPrice")}}
