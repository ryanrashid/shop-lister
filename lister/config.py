"""Loads .env from the repo root (stdlib only). Real environment variables win."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        if v and k.strip() not in os.environ:
            os.environ[k.strip()] = v


def inbox():
    return Path(os.environ.get("LISTER_INBOX") or Path.home() / "Listings" / "inbox").expanduser()


def card_dump():
    """Where you drop card photos for `list.py split` (next to the inbox: ~/Listings/cards)."""
    return Path(os.environ.get("LISTER_CARDS") or inbox().parent / "cards").expanduser()


def done():
    """Where publish.py moves a folder once it's listed (next to the inbox: ~/Listings/done)."""
    return Path(os.environ.get("LISTER_DONE") or inbox().parent / "done").expanduser()


# Listing conventions (edit here, not in code below)
INTRO_LINE = ("Brand new, unopened, won from a claw machine at Round 1 SF. "
              "This {noun} is [release date/rarity] so get it here now!")
INTRO_NOUN = {"Figure": "figurine", "Plush": "plush"}   # fills {noun} in INTRO_LINE
NAME_RULE = "{Franchise} {Line} {Character} [{Variant}] Figure   (or ... Plush)"
PLATFORM_MARKUP = {"eBay": 0.0, "Depop": 0.0, "Mercari": 1.0, "FB Marketplace": 1.0}

# eBay US category per item type: (id, full path). The id is what's used; the path is a label.
# To find an id: open the category on ebay.com; it's the number in the URL
# (ebay.com/b/Other-Stuffed-Animals/230/bn_...). An empty id gets looked up by path once.
EBAY_CATEGORIES = {
    "Figure": ("261055", "Collectibles > Animation Art & Merchandise > Animation Merchandise > Figures & Statues"),
    "Plush": ("230", "Toys & Hobbies > Stuffed Animals > Other Stuffed Animals"),
}

# Things you always put, whatever the photos/listings say. These override Claude and eBay data.
# Add more here as you remember them (aspect name -> value).
HOUSE_SPECIFICS = {
    "Prize": {   # Figure and Plush
        "Country of Origin": "Japan",
        "Country/Region of Manufacture": "Japan",   # eBay's name for the same field in some categories
        "Packaging": "Original (Unopened)",
        "Occasion": "All Occasions",
    },
    "Figure": {
        "Convention/Event": "Nor Con",
    },
}
# Fields Claude should always try to fill (from the box/tag or 2+ listings), even when eBay
# lists them as optional for the category. Empty if there's no evidence.
ALSO_FILL = ["Year Manufactured"]

# Time Period Manufactured for Figure/Plush: derived from Year Manufactured when known
# (eBay's buckets), otherwise this default.
TIME_PERIOD_DEFAULT = "2020-Now"


def time_period(year):
    try:
        y = int(str(year).strip()[:4])
    except (TypeError, ValueError):
        return TIME_PERIOD_DEFAULT
    if y >= 2020:
        return "2020-Now"
    decade = y // 10 * 10
    return f"{decade}-{decade + 9}"


def house_specifics(kind):
    """Your fixed values for a Figure/Plush ({} for anything else)."""
    if kind not in ("Figure", "Plush"):
        return {}
    return {**HOUSE_SPECIFICS.get("Prize", {}), **HOUSE_SPECIFICS.get(kind, {})}


def house_keys():
    return sorted({k for group in HOUSE_SPECIFICS.values() for k in group})
TITLE_SUFFIX = " (US Seller)"   # appended to every eBay title when it fits in 80 characters

# ---- publishing (publish.py) ----
SCHEDULE_DAYS = 21          # new listings start this many days out = a "draft" you finish in Seller Hub
BOX_IN = (10, 8, 6)          # your standard shipping box, inches (length, width, height)
ITEM_POSTAL_CODE = "94103"  # ZIP the item ships from
# Your account doesn't use eBay business policies, so these go into each listing directly.
# (If you ever turn business policies on, put their ids in EBAY_POLICIES and they win.)
EBAY_POLICIES = {"shipping": "", "payment": "", "returns": ""}
SHIPPING = {
    "handling_days": 2,
    "intl_ebay_international_shipping": True,
}
RETURNS = {
    "domestic": False,                  # no returns (eBay Money Back Guarantee still covers not-as-described)
    "intl_via_ebay_international_shipping": True,   # accepted within 30 days, eBay handles it
    "intl_days": 30,
}
# listing.toml `condition` -> (eBay ConditionID, condition descriptors). Figures use New/New other/Used;
# cards use NM/LP/MP/HP (eBay: 4000 Ungraded + card-condition descriptor 40001).
CONDITIONS = {
    "New": (1000, []), "New other": (1500, []), "Used": (3000, []),
    "NM": (4000, [("40001", "400010")]),   # Near Mint or Better
    "LP": (4000, [("40001", "400015")]),   # Lightly Played (Excellent)
    "MP": (4000, [("40001", "400016")]),   # Moderately Played (Very Good)
    "HP": (4000, [("40001", "400017")]),   # Heavily Played (Poor)
}
# listing.toml `shipping` -> eBay service code. Both are calculated: buyer pays by weight/size + ZIP.
SHIPPING_SERVICES = {"ground": "USPSParcel",                  # USPS Ground Advantage
                     "envelope": "US_eBayStandardEnvelope"}   # eBay Standard Envelope: cards, price under $20

# ---- Claude usage (list.py) ----
CLAUDE_MODEL = "sonnet"     # cheaper on Pro limits than Opus; set "opus" (or "") to compare/revert
CLAUDE_LEAN = True          # photos sent inline, own short system prompt, no tools/MCP: ~1 turn per call
CLAUDE_IMAGE_MAX = 1568     # px; Claude downsizes larger images anyway, so bigger only costs upload time

# ---- Trading cards (-card folders) ----
CARD_CATEGORY = "183454"    # eBay: CCG Individual Cards
CARD_BATCH = 5              # cards per Claude call (fewer calls = less fixed prompt overhead)
CARD_LANG = "en"            # TCGdex language for lookups ("ja" for Japanese cards)
ENVELOPE_UNDER = 20.00      # price under this -> shipping = "envelope" (eBay's own limit is < $20)
ENVELOPE = {"weight_oz": 1, "length_in": 6.5, "width_in": 3.6, "height_in": 0.25}   # card in envelope: ~$0.78 to the buyer
CARD_BACK_SCORE = 0.01      # list.py split: share of card-back navy that marks a back (real photos: backs 0.025-0.10, fronts <= 0.001)
CARD_MAILER = {"weight_oz": 2, "length_in": 7, "width_in": 5, "height_in": 1}   # bubble mailer, $20+ cards: GUESS, edit
# Price per condition as a share of the Near Mint price (TCGdex/TCGplayer gives NM only).
# A common shop rule of thumb; change to taste.
CARD_CONDITION_PRICE = {"NM": 1.00, "LP": 0.80, "MP": 0.60, "HP": 0.30}
CARD_TITLE_SUFFIX = ""      # figures get TITLE_SUFFIX (" (US Seller)"); cards don't
# Set names as buyers search them (TCGdex's name -> title wording). Any other "... Black Star Promos"
# becomes "... Promo" automatically.
CARD_SET_NAMES = {
    "DP Black Star Promos": "Diamond & Pearl Promo",
    "HGSS Black Star Promos": "HeartGold SoulSilver Promo",
    "BW Black Star Promos": "Black & White Promo",
    "XY Black Star Promos": "XY Promo",
    "SM Black Star Promos": "Sun & Moon Promo",
    "SWSH Black Star Promos": "Sword & Shield Promo",
    "SVP Black Star Promos": "Scarlet & Violet Promo",
    "Wizards Black Star Promos": "Wizards Promo",
}
# Rarities left out of titles: they don't help a buyer find or value the card. Anything else
# (Secret Rare, Illustration Rare, Ultra Rare, ...) stays in.
CARD_PLAIN_RARITIES = {"", "none", "common", "uncommon", "rare", "rare holo", "holo rare", "promo"}
CARD_DESCRIPTION_END = ("Ships in a penny sleeve and toploader. See photos for condition: "
                        "what you see is the exact card you get.")
