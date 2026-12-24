#!/usr/bin/env python3
"""publish.py — turn finished listing.toml files into eBay listings.

    python publish.py ~/Listings/inbox/link             # dry run, then asks before listing
    python publish.py ~/Listings/inbox/link ~/Listings/inbox/miku   # several folders, one question
    python publish.py --all                             # every inbox folder with a listing.toml not yet listed
    python publish.py ... --yes                         # no question
    python publish.py ... --check                       # dry run only
    python publish.py ... --force                       # list again even if published.json exists
    python publish.py ... --log                         # also log it to the Shop Ledger (Products/Units/Listings)
    python publish.py --log-only ~/Listings/done/x      # log something already listed (forgot --log, or it failed)

Once a listing is created, its folder moves from the inbox to ~/Listings/done (with published.json in it).

With several folders: every one is checked and dry-run first, then you get one summary
and one question. Folders with problems are skipped (and listed); the rest still go.

By default the listing is *scheduled* schedule_days out (21), so it sits under
Seller Hub > Scheduled where you can still edit it, then start it whenever you like.
"""
import json, re, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import tomllib
except ImportError:   # Python < 3.11
    sys.exit(f"This is Python {sys.version.split()[0]} at {sys.executable}.\n"
             "publish.py needs the project's Python 3.12: run `conda activate claw` first, "
             "then use `python`, not `python3`.")

from lister import trading
from lister.config import (CONDITIONS, EBAY_CATEGORIES, EBAY_POLICIES, ENVELOPE_UNDER, ITEM_POSTAL_CODE, RETURNS,
                           SHIPPING, SHIPPING_SERVICES, done, inbox, load_env)
from lister.draft import BBTS_PLACEHOLDER, OTHER_PLACEHOLDER


def category_id(L):
    """'Figure'/'Plush' -> id from config; a numeric id is used as-is (any eBay category)."""
    c = str(L.get("category", "")).strip()
    if c in EBAY_CATEGORIES:
        return EBAY_CATEGORIES[c][0]
    return c if c.isdigit() else None


def condition(L):
    """listing.toml `condition`; files from before the condition field had condition_id = 1000/1500/3000."""
    if "condition" not in L and "condition_id" in L:
        return {v[0]: k for k, v in CONDITIONS.items() if not v[1]}.get(int(L["condition_id"]), "")
    return str(L.get("condition", ""))


def shipping(L):
    return str(L.get("shipping", "ground")).lower()   # files from before the shipping field: ground


def problems(L):
    p = []
    if not L.get("title") or len(L["title"]) > 80:
        p.append(f"title is {len(L.get('title', ''))} characters (1-80)")
    if not L.get("price") or float(L["price"]) <= 0:
        p.append("price is not set")
    if condition(L) not in CONDITIONS:
        p.append(f"condition must be one of: {', '.join(CONDITIONS)}")
    acq = str(L.get("acquisition", "")).strip()
    if acq and not re.fullmatch(r"A\d+|CLAW-POOL", acq):
        p.append(f'acquisition "{acq}" should look like A090 or CLAW-POOL (or be blank)')
    if shipping(L) not in SHIPPING_SERVICES:
        p.append(f"shipping must be one of: {', '.join(SHIPPING_SERVICES)}")
    if shipping(L) == "envelope" and L.get("price") and float(L["price"]) >= ENVELOPE_UNDER:
        p.append(f'shipping = "envelope" needs a price under ${ENVELOPE_UNDER:.0f} (eBay rule); use "ground" '
                 "and set [package] to your mailer")
    pk = L.get("package", {})
    if float(pk.get("weight_lb", 0)) * 16 + float(pk.get("weight_oz", 0)) <= 0:
        p.append("package weight is not set")
    if any(float(pk.get(k, 0)) <= 0 for k in ("length_in", "width_in", "height_in")):
        p.append("package size is not set")
    if any(x in L.get("description", "") for x in ("TODO", BBTS_PLACEHOLDER, OTHER_PLACEHOLDER)):
        p.append("description still has TODO / the BBTS placeholder")
    if any("TODO" in str(v) for v in L.get("specifics", {}).values()):
        p.append("a specific is still TODO")
    if category_id(L) is None:
        p.append(f"category must be one of {list(EBAY_CATEGORIES)} or an eBay category id like \"178893\"")
    else:
        # specifics eBay requires in this category that the file doesn't have
        from lister.ebay import category_aspects
        have = {k.lower() for k, v in L.get("specifics", {}).items() if str(v).strip()}
        need = [a["name"] for a in category_aspects(category_id(L))["required"]
                if a["name"].lower() not in have and a["name"] not in ("UPC", "EAN", "Condition")]
        if need:
            p.append(f"category {category_id(L)} requires specifics: {', '.join(need)}")
    if not ITEM_POSTAL_CODE:
        p.append("ITEM_POSTAL_CODE is empty in lister/config.py")
    if not L.get("photos"):
        p.append("no photos")
    return p


def photo_problems(folder, names):
    """eBay rejects the whole listing if any picture is under 500px on its longest side."""
    from PIL import Image
    p = []
    for n in names:
        f = folder / n
        if not f.exists():
            p.append(f"photo not found: {n}")
            continue
        try:
            with Image.open(f) as im:
                if max(im.size) < 500:
                    p.append(f"{n} is {im.size[0]}x{im.size[1]}; eBay needs at least 500px on the longest side "
                             "(find a bigger version, or remove it from photos)")
        except Exception as e:
            p.append(f"can't open {n}: {e}")
    return p


def upload_photos(folder, names):
    """Upload once; reuse the eBay URLs on later runs (cached per file+size+mtime)."""
    cache_f = folder / ".photos.json"
    cache = json.loads(cache_f.read_text()) if cache_f.exists() else {}
    urls = []
    for n in names:
        p = folder / n
        if not p.exists():
            sys.exit(f"photo not found: {p}")
        key = f"{n}:{p.stat().st_size}:{int(p.stat().st_mtime)}"
        if key not in cache:
            print(f"  uploading {n}")
            cache[key] = trading.upload_photo(p)
            cache_f.write_text(json.dumps(cache, indent=1))
        urls.append(cache[key])
    return urls



def move_to_done(folder):
    """Listed: move the folder from the inbox to ~/Listings/done (only folders that live in the inbox)."""
    import shutil
    if folder.resolve().parent != inbox().resolve():
        return None
    dest, n = done() / folder.name, 2
    while dest.exists():
        dest, n = done() / f"{folder.name}-{n}", n + 1
    done().mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(folder), str(dest))
    except OSError as e:
        print(f"  ! listed, but couldn't move it to {done()}: {e}")
        return None
    return dest


class Skip(Exception):
    pass


def prepare(folder, force):
    """Checks + photo upload + eBay dry run for one folder. Returns what AddFixedPriceItem needs."""
    lt = folder / "listing.toml"
    if not lt.exists():
        raise Skip("no listing.toml (run list.py first)")
    if (folder / "published.json").exists() and not force:
        raise Skip(f"already listed: {json.loads((folder / 'published.json').read_text()).get('url')} (--force to list again)")
    L = tomllib.loads(lt.read_text())   # used exactly as written: nothing is filled in here
    bad = problems(L) + photo_problems(folder, L.get("photos", []))
    if bad:
        raise Skip("fix these in listing.toml / config first:\n      - " + "\n      - ".join(bad))

    days = int(L.get("schedule_days", 0))
    start = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z") if days else ""
    cond_id, descriptors = CONDITIONS[condition(L)]
    cfg = {"category_id": category_id(L), "postal_code": ITEM_POSTAL_CODE,
           "policies": EBAY_POLICIES, "shipping": SHIPPING, "returns": RETURNS,
           "service": SHIPPING_SERVICES[shipping(L)], "schedule": start,
           "condition_id": cond_id, "condition_descriptors": descriptors}

    print(f"  {L['title']}")
    urls = upload_photos(folder, L["photos"])
    item = trading.item_xml(L, urls, cfg)
    try:
        root, warns = trading.call("VerifyAddFixedPriceItem", item)
    except trading.EbayError as e:
        msg = f"eBay rejected the dry run:\n{e}"
        if "ShippingDetails" in str(e) or "ShippingService" in str(e):
            msg += f"\n\nShipping service sent: '{cfg['service']}'. USPS codes eBay accepts:\n" + \
                   "\n".join(f"  {c:32} {d}" for c, d, _ in trading.shipping_services("USPS"))
        raise Skip(msg)
    for w in warns:
        print(f"  warning [{w['code']}]: {w['message']}")
    fee_list = dict(trading.fees(root))
    total = fee_list.pop("ListingFee", sum(fee_list.values()))   # ListingFee is eBay's total, not an extra fee
    parts = ", ".join(f"{n} ${a:.2f}" for n, a in fee_list.items())
    print(f"  dry run OK. Upfront fees: ${total:.2f}" + (f" ({parts})" if parts else "")
          + "; final value fee comes out when it sells")
    return {"folder": folder, "L": L, "item": item, "start": start, "fee": total}


def when(start):
    return f"scheduled to start {start[:10]} (edit it under Seller Hub > Scheduled)" if start else "live immediately"


def log_to_ledger(folder, L):
    """Shop Ledger rows for one listed folder. A failure never undoes the eBay listing."""
    from lister import ledger
    try:
        s = ledger.log(folder, L)
    except Exception as e:   # network, permissions, sheet layout...
        print(f"  ! listed, but not logged to the Shop Ledger: {e}\n"
              f"    retry with: python publish.py --log-only {folder}")
        return
    print(("  already logged: " if s.get("already") else "  logged: ") + ledger.describe(s))


def log_only(folders):
    for f in folders:
        print(f"\n=== {f.name}")
        if not (f / "published.json").exists():
            print("  ! not listed yet (no published.json): publish it with --log instead")
            continue
        log_to_ledger(f, tomllib.loads((f / "listing.toml").read_text()))


def main():
    load_env()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    force = "--force" in sys.argv
    if "--all" in sys.argv:
        folders = sorted(p for p in inbox().iterdir() if p.is_dir() and (p / "listing.toml").exists()
                         and (force or not (p / "published.json").exists()))
        if not folders:
            sys.exit("Nothing to publish: no inbox folder has a listing.toml without a published.json.")
    elif args:
        folders = [Path(a).expanduser() for a in args]
    else:
        sys.exit(__doc__)
    if "--log-only" in sys.argv:
        return log_only(folders)

    ready, skipped = [], []
    for f in folders:
        print(f"\n=== {f.name}")
        try:
            ready.append(prepare(f, force))
        except Skip as e:
            print(f"  ! skipped: {e}")
            lines = str(e).splitlines()
            skipped.append((f.name, "; ".join(x.strip(" -") for x in lines[1:]) if lines[0].startswith("fix these") else lines[0]))
        except trading.EbayError as e:
            print(f"  ! skipped: eBay error: {e}")
            skipped.append((f.name, "eBay error"))

    if len(folders) > 1:
        print(f"\n--- {len(ready)} ready, {len(skipped)} skipped")
        for r in ready:
            print(f"  ok    {r['folder'].name:28} ${float(r['L']['price']):.2f}  {r['L']['title']}")
        for name, why in skipped:
            print(f"  skip  {name:28} {why}")
    if any(r["fee"] for r in ready):
        print("  (upfront fees are eBay's estimate: the dry run may not apply your free monthly listings, see README)")
    if not ready or "--check" in sys.argv:
        sys.exit(1 if skipped and not ready else 0)

    starts = {when(r["start"]) for r in ready}
    what = "it" if len(ready) == 1 else f"these {len(ready)}"
    if "--yes" not in sys.argv and input(f"\nList {what} ({' / '.join(sorted(starts))})? [y/N] ").strip().lower() != "y":
        print("  not listed")
        return
    for r in ready:
        try:
            root, warns = trading.call("AddFixedPriceItem", r["item"])
        except trading.EbayError as e:
            print(f"  ! {r['folder'].name}: eBay refused: {e}")
            continue
        item_id = root.findtext(trading.NS + "ItemID")
        url = f"https://www.ebay.com/itm/{item_id}"
        (r["folder"] / "published.json").write_text(json.dumps(
            {"item_id": item_id, "url": url, "start": r["start"] or "now", "price": r["L"]["price"]}, indent=1))
        print(f"  listed {r['folder'].name}: {url}  ({when(r['start'])})")
        moved = move_to_done(r["folder"])
        if moved:
            print(f"  moved to {moved}")
        if "--log" in sys.argv:   # after the move, so a retry hint points at where the folder is now
            log_to_ledger(moved or r["folder"], r["L"])


if __name__ == "__main__":
    main()
