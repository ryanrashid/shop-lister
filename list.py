#!/usr/bin/env python3
"""list.py — photos in, draft listings out. One command for figures, lots and trading cards.

One folder per item inside the inbox (default ~/Listings/inbox). The folder name says what it is:
    ~/Listings/inbox/hitagi/IMG_010.jpg ...           a figure/plush/other item (barcode -> eBay -> Claude)
    ~/Listings/inbox/dandadan-keychains-lot/...       ONE listing for several barcoded items
    ~/Listings/inbox/batch1-03-card/front.jpg ...     a trading card (Claude reads the front -> TCGdex)
Web/stock images go in a stock/ subfolder: listed after your photos, never sent to Claude.

Cards start as one pile of photos in ~/Listings/cards, shot FRONT, BACK, close-ups..., per card:
    python list.py split          # show the grouping; moves nothing
    python list.py split --go     # one inbox folder per card (IMG_2087-card), photos moved out of the pile

Then:
    python list.py                  # every folder without a draft yet
    python list.py path/to/folder   # just these folders
    python list.py --limit 5        # only the next 5 (try things out / measure usage)
    python list.py --redo           # redo the research for folders that already have a draft
    python list.py --render         # rebuild draft.md / listing.toml from saved research: no Claude
    python list.py --acq A090       # set listing.toml's acquisition (Shop Ledger Acq ID) for this run's folders
(--redo and --render overwrite listing.toml.)

Writes draft.md (research, read it) + listing.toml (exactly what gets listed, edit it) + draft.json.
"""
import sys
from pathlib import Path

from lister import barcode, claude, draft, ebay
from lister.config import NAME_RULE, inbox, load_env


def process(folder):
    photos = [p.name for p in barcode.images(folder)]
    if not photos:
        print("  no photos, skipping")
        return
    from lister.photos import stock
    n_stock = len(stock(folder))
    print(f"  {len(photos)} photos" + (f" (+{n_stock} stock, listing only)" if n_stock else ""))

    if folder.name.lower().endswith(LOT_SUFFIX):
        return process_lot(folder, photos)

    codes = barcode.scan(folder)
    if len(codes) > 1:
        print(f"  ! several barcodes {list(codes)} — using the one seen in most photos. "
              f"If this is a lot, rename the folder to end in '{LOT_SUFFIX}'; if they're separate items, split it.")
    code = max(codes, key=lambda c: len(codes[c])) if codes else ""

    query = None
    if code:
        print(f"  barcode {code}")
    else:
        print("  no barcode readable — asking Claude to read the box")
        box = claude.read_box(photos, cwd=folder)
        code = "".join(ch for ch in box.get("barcode_digits", "") if ch.isdigit())
        query = None if code else box.get("search_query")
        print(f"  box says: {box.get('search_query')} ({box.get('confidence')})")

    info = ebay.gather(code=code) if code else ebay.gather(q=query)
    if code and not info["n_listings"]:
        print("  barcode found nothing on eBay — falling back to box reading")
        box = claude.read_box(photos, cwd=folder)
        info = ebay.gather(q=box.get("search_query"))
    print(f"  eBay: {info['n_listings']} listings ({info['n_us']} from US sellers), specifics from {info['n_detailed']}")

    print("  Claude: matching to photos and cleaning up")
    rec = claude.clean_up(photos, code, info, NAME_RULE, cwd=folder)
    draft.save(folder, photos, code, info, rec)
    flag = "" if rec.get("matches_photos", True) else "   ⚠ eBay matches may be a different item"
    print(f"  -> {rec.get('name')}{flag}")
    print(f"  -> {folder / 'draft.md'}")


LOT_SUFFIX = "-lot"


def process_lot(folder, photos):
    """Folder name ends in -lot: several items, each with its own barcode, sold as one listing."""
    codes = list(barcode.scan(folder))
    if len(codes) < 2:
        print(f"  ! lot mode needs 2+ barcodes in the photos; found {codes or 'none'}. "
              "Take a photo where each item's barcode is visible, or list the items separately.")
        return
    print(f"  lot of {len(codes)}: {', '.join(codes)}")
    lot = ebay.gather_lot(codes)
    for info in lot["lot"]:
        print(f"    {info['barcode']}: {info['n_listings']} listings ({info['n_us']} US)")
    print("  Claude: matching barcodes to the items and writing one lot listing")
    rec = claude.clean_up_lot(photos, lot, NAME_RULE, cwd=folder)
    q = rec.get("lot_search_query")
    lot["lot_comps"] = ebay.lot_comps(q)
    if lot["lot_comps"]:
        print(f"  comparable lots for \"{q}\": {lot['lot_comps']['n_listings']}")
    draft.save(folder, photos, "", lot, rec)
    print(f"  -> {rec.get('name')}")
    print(f"  -> {folder / 'draft.md'}")


def render_only(folder):
    """Re-render from the saved research (after a code/format change). Costs nothing."""
    import json
    saved = folder / "draft.json"
    if not saved.exists():
        print("  no draft.json yet; run list.py without --render first")
        return
    d = json.loads(saved.read_text())
    # refresh the fixed Figure/Plush categories (field lists change when config/eBay do);
    # cached for 30 days, so this is usually no eBay call at all
    d["ebay"].setdefault("categories", {}).update(ebay.house_categories())
    draft.save(folder, d["photos"], d["barcode"], d["ebay"], d["record"])
    print(f"  -> re-rendered {folder / 'draft.md'} (no Claude call)")


def main():
    from lister import cards, cardsplit
    from lister.claude import USAGE_LOG
    load_env()
    argv = sys.argv[1:]
    args = [a for i, a in enumerate(argv) if not a.startswith("--") and not (i and argv[i - 1] in ("--limit", "--acq"))]
    if args and args[0] == "split":
        from lister.config import card_dump
        return cardsplit.run(Path(args[1]).expanduser() if len(args) > 1 else card_dump(), "--go" in argv)
    limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else None
    if "--acq" in argv:   # Shop Ledger acquisition for every folder drafted in this run
        draft.ACQ = argv[argv.index("--acq") + 1].strip()

    if args:
        folders = [Path(a).expanduser() for a in args]
    else:
        root = inbox()
        if not root.exists():
            root.mkdir(parents=True)
            sys.exit(f"Created {root}. Put one folder of photos per item in it and run again.")
        folders = sorted(p for p in root.iterdir() if p.is_dir())

    if "--render" in argv:
        todo = [f for f in folders if (f / "draft.json").exists()][:limit]
        for f in todo:
            if cards.is_card_folder(f):
                cards.render_only(f)
            else:
                print(f"\n=== {f.name}")
                render_only(f)
        return

    todo = [f for f in folders if "--redo" in argv or not (f / "draft.md").exists()][:limit]
    if not todo:
        print("Nothing to do (every folder already has a draft.md; use --redo to rebuild).")
        return
    card_folders = [f for f in todo if cards.is_card_folder(f)]
    for f in todo:
        if f in card_folders:
            continue
        print(f"\n=== {f.name}")
        try:
            process(f)
        except Exception as e:   # one bad item shouldn't stop the batch
            print(f"  ! failed: {e}")
    usage_before = len(USAGE_LOG)   # figures' usage was saved (and cleared) per item by draft.save
    if card_folders:
        made, flagged = cards.process_batch(card_folders)
        u = USAGE_LOG[usage_before:]
        if u and made:
            total = sum(x["input"] + x["cache_write"] + x["cache_read"] + x["output"] for x in u)
            print(f"\ncards: {made} drafted, {flagged} with something to check; "
                  f"Claude {total:,} tokens (~{total // made:,} per card)")
        USAGE_LOG.clear()


if __name__ == "__main__":
    main()
