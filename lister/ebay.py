"""eBay Browse API: barcode search, item specifics voting, active-price stats."""
import base64, json, os, re, statistics, sys
import urllib.error, urllib.parse, urllib.request
from collections import Counter, defaultdict

from .config import ROOT

API = "https://api.ebay.com"
TOP_N_ASPECTS = 5
JUNK = {"", "na", "n/a", "none", "does not apply", "unbranded", "not applicable", "-", "unknown"}
PRIZE_WORDS = re.compile(r"\b(figure|figurine|plush|plushie|statue|prize|nendoroid|figma|acrylic stand|keychain)\b", re.I)
LOT_WORDS = re.compile(r"\b(lot|bundle|set of \d|x\d|\d+\s*pcs|pick one|choose)\b", re.I)

_token = None


def token():
    global _token
    if _token:
        return _token
    cid, sec = os.environ.get("EBAY_CLIENT_ID"), os.environ.get("EBAY_CLIENT_SECRET")
    if not cid or not sec:
        sys.exit("Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET (in .env or the environment).")
    req = urllib.request.Request(
        f"{API}/identity/v1/oauth2/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials",
                                     "scope": "https://api.ebay.com/oauth/api_scope"}).encode(),
        headers={"Authorization": "Basic " + base64.b64encode(f"{cid}:{sec}".encode()).decode(),
                 "Content-Type": "application/x-www-form-urlencoded"})
    try:
        _token = json.load(urllib.request.urlopen(req))["access_token"]
    except urllib.error.HTTPError as e:
        sys.exit(f"eBay token request failed: HTTP {e.code}\n{e.read().decode()}")
    return _token


def get(path, **params):
    url = f"{API}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token()}",
                                               "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
                                               # shipping estimates as if the buyer is in the US
                                               "X-EBAY-C-ENDUSERCTX": "contextualLocation=country%3DUS%2Czip%3D94103"})
    try:
        return json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as e:
        print(f"  ! {path} HTTP {e.code}: {e.read().decode()[:200]}", file=sys.stderr)
        return {}


def search(code=None, q=None):
    """Listings worldwide (shown on ebay.com) by barcode (+ the number as keywords), or by text.

    Not limited to US sellers: many of these items are mostly listed by sellers in Japan,
    and their item specifics are still good. Prices are split US vs. abroad later.
    """
    flt = "buyingOptions:{FIXED_PRICE|AUCTION}"
    runs = [("gtin", {"gtin": code}), ("keyword", {"q": code})] if code else [("keyword", {"q": q})]
    seen, out = set(), []
    for how, params in runs:
        # Keyword hits on the number are looser (sellers paste several codes, e.g. the normal
        # and Black Ver. of the same figure), so only use them when barcode hits are thin.
        if how == "keyword" and code and sum(it["_via"] == "gtin" for it in out) >= 3:
            break
        for it in get("/buy/browse/v1/item_summary/search", limit=50, filter=flt, **params).get("itemSummaries", []):
            if it["itemId"] not in seen:
                seen.add(it["itemId"])
                it["_via"] = how
                out.append(it)
    return [it for it in out if not LOT_WORDS.search(it.get("title", ""))]


def details(items, n=TOP_N_ASPECTS):
    # barcode matches first, then US sellers (English specifics)
    ranked = sorted(items, key=lambda it: (it["_via"] != "gtin",
                                           (it.get("itemLocation") or {}).get("country") != "US"))[:n]
    out = []
    for it in ranked:
        d = get(f"/buy/browse/v1/item/{urllib.parse.quote(it['itemId'])}")
        if d:
            d["_via"] = it["_via"]
            out.append(d)
    return out


def is_us(d):
    """Listed on ebay.com (English aspect names, US category tree)."""
    return d.get("listingMarketplaceId", "EBAY_US") == "EBAY_US"


def similar_query(dets, items):
    """Brand + model from barcode matches, for a broader same-model search (any variant)."""
    v = vote_aspects(dets)
    brand = next((top for k in ("Brand", "Marca", "Marke", "Marque") for top, _ in v.get(k, Counter()).most_common(1)), "")
    model = next((top for k in ("Model", "Modello", "Modell", "Modèle") for top, _ in v.get(k, Counter()).most_common(1)), "")
    if model:
        return model if brand.lower() in model.lower() else f"{brand} {model}".strip()
    if items:   # fall back to the first barcode-match title, minus condition words
        return re.sub(r"\b(new|used|sealed|nib|authentic|with box|and accessories|us seller)\b", "",
                      items[0]["title"], flags=re.I)[:80]
    return ""


def category_votes(dets):
    """[(id, path, count)] of categories used by ebay.com listings, most common first."""
    c, paths = Counter(), {}
    for d in dets:
        if is_us(d) and d.get("categoryId"):
            c[d["categoryId"]] += 1
            paths[d["categoryId"]] = (d.get("categoryPath") or "").replace("|", " > ")
    return [(cid, paths[cid], n) for cid, n in c.most_common()]


def vote_aspects(dets):
    votes = defaultdict(Counter)
    for d in dets:
        have = {a["name"] for a in d.get("localizedAspects", [])}
        for a in d.get("localizedAspects", []):
            v = (a.get("value") or "").strip()
            if v.lower() not in JUNK:
                votes[a["name"]][v] += 1
        for k, name in (("brand", "Brand"), ("mpn", "MPN")):
            if name not in have and d.get(k) and d[k].lower() not in JUNK:
                votes[name][d[k]] += 1
    return votes


def prices(items):
    """{'New': {...}, 'Used/other': {...}} with totals incl. shipping, cheapest 3 listed."""
    groups = defaultdict(list)
    for it in items:
        try:
            p = float(it["price"]["value"])
        except (KeyError, ValueError):
            continue
        ship = 0.0
        opts = it.get("shippingOptions") or []
        if opts and opts[0].get("shippingCost"):
            try:
                ship = float(opts[0]["shippingCost"]["value"])
            except (KeyError, ValueError):
                pass
        cond = "New" if (it.get("condition") or "").lower().startswith("new") else "Used/other"
        where = "US" if (it.get("itemLocation") or {}).get("country") == "US" else "abroad"
        groups[f"{cond}, ships from {where}"].append({"total": round(p + ship, 2), "price": p, "title": it["title"],
                             "url": it.get("itemWebUrl", "").split("?")[0]})
    out = {}
    order = ["New, ships from US", "Used/other, ships from US", "New, ships from abroad", "Used/other, ships from abroad"]
    for cond in [k for k in order if k in groups]:
        g = groups[cond]
        g.sort(key=lambda x: x["total"])
        t = [x["total"] for x in g]
        out[cond] = {"n": len(g), "low": t[0], "median": round(statistics.median(t), 2),
                     "high": t[-1], "cheapest": g[:3]}
    return out


# ---------- categories (Taxonomy API, US tree = 0) ----------
TREE = "/commerce/taxonomy/v1/category_tree/0"


def _path_of_suggestion(sg):
    anc = [x["categoryName"] for x in reversed(sg.get("categoryTreeNodeAncestors", []))]
    return " > ".join(anc + [sg["category"]["categoryName"]])


def resolve_category(cat_id, path):
    """Find/verify a US category by its full path. Returns (id, note)."""
    leaf = path.split(" > ")[-1]
    parent = path.split(" > ")[-2] if " > " in path else ""
    for q in (f"{parent} {leaf}", leaf, path.replace(" > ", " ")):
        for sg in get(f"{TREE}/get_category_suggestions", q=q).get("categorySuggestions", []):
            if _path_of_suggestion(sg).lower() == path.lower():
                found = sg["category"]["categoryId"]
                if cat_id and found != cat_id:
                    return found, f"configured id {cat_id} is wrong; '{path}' is {found}"
                return found, ""
    # not found via suggestions: trust a configured id if its leaf name matches
    if cat_id:
        node = get(f"{TREE}/get_category_subtree", category_id=cat_id).get("categorySubtreeNode", {})
        name = node.get("category", {}).get("categoryName", "")
        if name.lower() == leaf.lower():
            return cat_id, ""
        return cat_id, f"couldn't verify id {cat_id} (eBay calls it '{name}')"
    return "", f"couldn't find '{path}' on eBay; set its id in lister/config.py"


_cat_cache = {}
ASPECT_CACHE = ROOT / ".cache" / "category_aspects.json"
ASPECT_MAX_AGE = 30 * 24 * 3600   # eBay changes required specifics rarely; refresh monthly


def _cached_aspects(cid):
    import time
    data = json.loads(ASPECT_CACHE.read_text()) if ASPECT_CACHE.exists() else {}
    hit = data.get(cid)
    if hit and "optional" in hit["aspects"] and time.time() - hit["at"] < ASPECT_MAX_AGE:
        return hit["aspects"]
    aspects = category_aspects(cid)
    if aspects["required"] or aspects["recommended"]:
        data[cid] = {"at": time.time(), "aspects": aspects}
        ASPECT_CACHE.parent.mkdir(exist_ok=True)
        ASPECT_CACHE.write_text(json.dumps(data, indent=1))
    return aspects


def house_categories():
    """{'Figure': {...}, 'Plush': {...}}: id, path, and eBay's required/recommended specifics.
    Ids come from config; only an empty id triggers a lookup by path."""
    from .config import EBAY_CATEGORIES
    if not _cat_cache:
        for kind, (cid, path) in EBAY_CATEGORIES.items():
            if not cid:
                cid, note = resolve_category(cid, path)
                print(f"  ! {kind} category id not set in config; looked up: {cid or 'not found'} {note}")
            _cat_cache[kind] = {"id": cid, "path": path,
                                "aspects": _cached_aspects(cid) if cid else {"required": [], "recommended": []}}
    return _cat_cache


def category_candidates(query, n=3):
    """eBay US category suggestions for a title-like query: [{id, path}]."""
    res = get(f"{TREE}/get_category_suggestions", q=query[:350])
    return [{"id": sg["category"]["categoryId"], "path": _path_of_suggestion(sg)}
            for sg in res.get("categorySuggestions", [])[:n]]


def aspects_cached(cid):
    return _cached_aspects(cid)


def category_aspects(cat_id):
    """Item specifics eBay wants for a category: required + recommended, with allowed values
    where eBay only accepts its own list."""
    res = get(f"{TREE}/get_item_aspects_for_category", category_id=cat_id)
    req, rec, opt = [], [], []
    for a in res.get("aspects", []):
        c = a.get("aspectConstraint", {})
        if not (c.get("aspectRequired") or c.get("aspectUsage") == "RECOMMENDED"):
            opt.append(a["localizedAspectName"])   # names only: used to know which house fields exist
            continue
        entry = {"name": a["localizedAspectName"]}
        vals = [v["localizedValue"] for v in a.get("aspectValues", [])]
        if c.get("aspectMode") == "SELECTION_ONLY" and vals:
            entry["allowed"] = vals[:25]
        (req if c.get("aspectRequired") else rec).append(entry)
    return {"required": req, "recommended": rec, "optional": opt}


def gather(code=None, q=None):
    """Everything the cleanup step needs about one product.

    - items/dets: exact matches (barcode, or the text query) decide identity, variant and prices.
    - If a barcode has < 3 US matches, a second brand+model search ("similar") adds evidence for
      model-level specs (case size, material...) and the category, but never the variant.
    - Categories: Figure/Plush are fixed in config; "Other" = most common category among ebay.com
      listings (exact + similar), else eBay's suggestion for the title.
    """
    items = search(code=code, q=q)
    dets = details(items) if items else []
    sim_items, sim_dets, sim_q = [], [], ""
    us_exact = sum((it.get("itemLocation") or {}).get("country") == "US" for it in items)
    # Similar (same-model) search is for goods like electronics. For prize figures/plush the
    # "model" is usually just the franchise ("Taito Monogatari Series" -> 50 other characters),
    # and their category is fixed anyway, so skip it.
    prize_like = any(PRIZE_WORDS.search(it.get("title", "")) for it in items)
    if code and us_exact < 3 and not prize_like:
        sim_q = similar_query(dets, items)
        if sim_q:
            seen = {it["itemId"] for it in items}
            sim_items = [it for it in search(q=sim_q) if it["itemId"] not in seen]
            for it in sim_items:
                it["_via"] = "similar"
            sim_dets = details(sim_items)

    def split_votes(ds):
        us = vote_aspects([d for d in ds if is_us(d)])
        other = defaultdict(Counter)
        for d in ds:
            if not is_us(d):
                site = d.get("listingMarketplaceId", "?")
                for k, v in vote_aspects([d]).items():
                    for val, n in v.items():
                        other[f"{k} [{site}]"][val] += n
        return ({k: dict(v.most_common(4)) for k, v in us.items()},
                {k: dict(v.most_common(4)) for k, v in other.items()})

    exact_us, exact_other = split_votes(dets)
    sim_us, sim_other = split_votes(sim_dets)

    cats = {k: dict(v) for k, v in house_categories().items()}
    cvotes = category_votes(dets + sim_dets)
    if cvotes:
        oid, opath, n = cvotes[0]
        how = f"used by {n} ebay.com listing(s)"
    else:
        title = (items or sim_items or [{"title": q or ""}])[0]["title"]
        sug = category_candidates(title, n=1) if title else []
        oid, opath = (sug[0]["id"], sug[0]["path"]) if sug else ("", "")
        how = "eBay's suggestion for the title"
    if oid:
        cats["Other"] = {"id": oid, "path": opath, "how": how, "aspects": aspects_cached(oid)}

    return {
        "query": code or q,
        "n_listings": len(items),
        "n_us": us_exact,
        "n_detailed": len(dets),
        "titles": [("[barcode match] " if it["_via"] == "gtin" else "") + it["title"]
                   for it in sorted(items, key=lambda it: it["_via"] != "gtin")[:15]],
        "aspect_votes": exact_us,
        "aspect_votes_other_sites": exact_other,
        "similar": {"query": sim_q, "n_listings": len(sim_items), "n_detailed": len(sim_dets),
                    "titles": [it["title"] for it in sim_items[:10]],
                    "aspect_votes": sim_us, "aspect_votes_other_sites": sim_other,
                    "prices": prices(sim_items)} if sim_q else None,
        "category_votes": [{"id": i, "path": p, "listings": n} for i, p, n in cvotes],
        "categories": cats,
        "epid": next((d.get("epid") for d in dets if d.get("epid")), ""),
        "prices": prices(items),
    }


def gather_lot(codes):
    """Lot mode: one gather() per barcode, plus a category for the lot as a whole.

    Each item keeps its own titles/specifics/prices. "Other" category = most common category
    across all items' ebay.com listings."""
    items = []
    for c in codes:
        info = gather(code=c)
        info["barcode"] = c
        items.append(info)
    cats = {k: dict(v) for k, v in house_categories().items()}
    votes = Counter()
    paths = {}
    for info in items:
        for cv in info.get("category_votes") or []:
            votes[cv["id"]] += cv["listings"]
            paths[cv["id"]] = cv["path"]
    if votes:
        oid, n = votes.most_common(1)[0]
        cats["Other"] = {"id": oid, "path": paths[oid], "how": f"used by {n} ebay.com listing(s) across the lot",
                         "aspects": aspects_cached(oid)}
    else:   # fall back to whatever the first item's gather picked
        other = next((i["categories"].get("Other") for i in items if i["categories"].get("Other")), None)
        if other:
            cats["Other"] = other
    return {
        "lot": items,
        "n_listings": sum(i["n_listings"] for i in items),
        "n_us": sum(i["n_us"] for i in items),
        "categories": cats,
        "category_votes": [{"id": i, "path": paths[i], "listings": n} for i, n in votes.most_common()],
    }


def lot_comps(query):
    """Comparable lots/bundles: a keyword search where lot titles are the point (search()
    drops them, so this calls the API directly)."""
    if not query:
        return None
    res = get("/buy/browse/v1/item_summary/search", q=query, limit=50,
              filter="buyingOptions:{FIXED_PRICE|AUCTION}")
    found = res.get("itemSummaries", [])
    lots = [it for it in found if LOT_WORDS.search(it.get("title", "")) or re.search(r"\b(\d+|two|three|four|five)\s*(pc|pcs|piece|keychains?|figures?|set)\b", it.get("title", ""), re.I)]
    return {"query": query, "n_listings": len(lots), "titles": [it["title"] for it in lots[:10]],
            "prices": prices(lots)}


def barcode_kind(code):
    if len(code) == 13 and code[:2] in ("45", "49"):
        return "JAN"
    if len(code) == 12 or code.startswith("0"):
        return "UPC"
    return "Other"
