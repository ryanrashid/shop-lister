#!/usr/bin/env python
"""cards.py — photos of trading cards in, one draft listing per card out.

Step 1 (optional): dump all your card photos in one folder, shot as FRONT, BACK, close-ups..., per card:
    python cards.py split ~/Listings/cards/dump        # shows how it would group them (nothing moves)
    python cards.py split ~/Listings/cards/dump --go   # moves them into one inbox folder per card
Step 2: one folder per card in the inbox, name ending in -card, with any number of photos:
    ~/Listings/inbox/charizard-151-card/IMG_2001.jpg   front (first by name, or name it front.jpg)
                                        IMG_2002.jpg   back
                                        IMG_2003.jpg   close-up of a scratch ...
Then:
    python cards.py                  # every -card folder without a draft yet
    python cards.py --limit 5        # only the next 5 (try it out / measure usage)
    python cards.py path/to/x-card   # just these folders
    python cards.py --redo           # redo drafts too (an edited listing.toml is kept)

Claude reads only the FRONT photo, 5 cards per call (CARD_BATCH). TCGdex identifies and prices the
card; eBay shows active competition. All photos go on the listing: front, then the rest in name order.
Fill in card_condition (and check price) in each listing.toml, then: python publish.py --all
"""
import json, sys
from pathlib import Path

from lister import claude
from lister.cards import front_photo, is_card_folder, save
from lister.config import CARD_BATCH, inbox, load_env


def split(folder, go):
    from lister.cardsplit import apply, plan
    from lister.config import CARD_BACK_BLUE
    groups, scores, warnings = plan(folder)
    print(f"blue share per photo (back if >= {CARD_BACK_BLUE}):")
    for name, sc in scores.items():
        print(f"  {name:24} {sc:.2f}{'  BACK' if sc >= CARD_BACK_BLUE else ''}")
    print()
    for k, g in enumerate(groups, 1):
        print(f"card {k:2}: " + "  ".join(f.name + (" (front)" if i == 0 else " (back)" if i == 1 else "")
                                      for i, f in enumerate(g)))
    for w in warnings:
        print(f"  ⚠ {w}")
    if not groups:
        return
    if not go:
        print(f"\n{len(groups)} cards. Nothing moved yet: run again with --go to make the folders.")
        return
    made = apply(folder, groups)
    print(f"\nMade {len(made)} folders in {inbox()} ({made[0].name} ...). Next: python cards.py --limit 5")


def main():
    load_env()
    args = [a for a in sys.argv[1:] if not a.startswith("--") and not a.isdigit()]
    if args and args[0] == "split":
        if len(args) < 2:
            sys.exit(__doc__)
        return split(Path(args[1]).expanduser(), "--go" in sys.argv)
    redo = "--redo" in sys.argv
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    folders = ([Path(a).expanduser() for a in args] if args else
               sorted(p for p in inbox().iterdir() if p.is_dir() and is_card_folder(p)))
    todo = []
    for f in folders:
        if not redo and (f / "draft.md").exists():
            continue
        front = front_photo(f)
        if front is None:
            print(f"  ! {f.name}: no photos")
            continue
        todo.append((f, front))
    todo = todo[:limit]
    print(f"{len(folders)} card folders, doing {len(todo)}")

    root = inbox()
    made, flagged = [], []
    for start in range(0, len(todo), CARD_BATCH):
        chunk = todo[start:start + CARD_BATCH]
        names = [str(front.relative_to(root)) if front.is_relative_to(root) else str(front) for _, front in chunk]
        print(f"\n=== reading {', '.join(f.name for f, _ in chunk)}")
        try:
            reads = claude.read_cards(names, root)
        except Exception as e:
            print(f"  ! failed: {e}")
            continue
        by_photo = {r.get("photo"): r for r in reads}
        for i, (folder, front) in enumerate(chunk):
            r = by_photo.get(names[i]) or (reads[i] if i < len(reads) else None)
            if not r:
                print(f"  ! {folder.name}: Claude returned nothing for this card")
                continue
            try:
                rec = save(folder, r)
            except Exception as e:
                print(f"  ! {folder.name}: {e}")
                continue
            price = rec["tcg_price"] if rec["tcg_price"] is not None else rec["ebay_median"]
            print(f"  {folder.name}: {r.get('name', '?')} {r.get('number', '')}  "
                  + (f"${price:.2f}" if price is not None else "no price")
                  + (f"  ⚠ {len(rec['flags'])} to check" if rec["flags"] else ""))
            (flagged if rec["flags"] else made).append(folder.name)

    u = claude.USAGE_LOG
    if u:
        tot_in = sum(x["input"] + x["cache_write"] + x["cache_read"] for x in u)
        tot_out = sum(x["output"] for x in u)
        n = len(made) + len(flagged)
        print(f"\nClaude: {len(u)} calls, {tot_in:,} input + {tot_out:,} output tokens"
              + (f" (~{(tot_in + tot_out) // max(n, 1):,} per card)" if n else ""))
    print(f"\n{len(made) + len(flagged)} drafts made, {len(flagged)} need a look (see 'Check these' in their draft.md).")
    if made or flagged:
        print("Next: set card_condition in each listing.toml, then python publish.py --all")


if __name__ == "__main__":
    main()
