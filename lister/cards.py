"""Trading cards: Claude reads the card, TCGdex identifies + prices it, eBay shows the competition,
and one folder per card gets a listing.toml (same publish.py flow as figures)."""
import json, re

from . import ebay, tcgdex
from .config import (CARD_CATEGORY, CARD_CONDITION_PRICE, CARD_DESCRIPTION_END, CARD_MAILER, ENVELOPE,
                     ENVELOPE_UNDER, TITLE_SUFFIX)
from .draft import listing_toml, price_lines

GRADED = re.compile(r"\b(psa|bgs|cgc|sgc|beckett|graded|slab|tag \d)\b", re.I)


def comps(name, number, total):
    """Active eBay listings of this card, raw (graded slabs dropped: different price world)."""
    q = f"pokemon {name} {number}" + (f"/{total}" if total else "")
    num = str(number).lstrip("0") or str(number)
    items = [it for it in ebay.search(q=q)
             if re.search(rf"(?<!\d)0*{re.escape(num)}(?!\d)", it.get("title", ""))
             and not GRADED.search(it.get("title", ""))]
    return items, ebay.prices(items)


def _us_median(prices):
    for k in ("Used/other, ships from US", "New, ships from US"):
        if k in prices:
            return prices[k]["median"]
    return None


def _fit(specs, aspects):
    """Keep only aspect names this eBay category has; snap values to eBay's allowed list."""
    by_lower = {}
    for kind in ("required", "recommended"):
        for a in aspects.get(kind, []):
            by_lower[a["name"].lower()] = a
    for n in aspects.get("optional", []):
        by_lower.setdefault(n.lower(), {"name": n})
    if not by_lower:   # aspects not fetched: send what we have
        return dict(specs)
    out = {}
    for k, v in specs.items():
        a = by_lower.get(k.lower())
        if not a or not str(v).strip():
            continue
        allowed = a.get("allowed")
        if allowed:
            m = next((x for x in allowed if x.lower() == str(v).lower()), None)
            if m:
                v = m
            elif len(allowed) < 25:   # full list and no match (25 = eBay's list was cut, so don't judge)
                v = f"TODO (eBay allows: {', '.join(allowed[:8])}...)"
        out[a["name"]] = v
    for a in aspects.get("required", []):
        if a["name"] not in out and a["name"] not in ("Condition", "Card Condition"):
            out[a["name"]] = "TODO (required by eBay)"
    return out


FINISH_EBAY = {"normal": "Regular", "holo": "Holo", "reverse holo": "Reverse Holo", "1st edition": "Holo"}


def build(read, photos, folder):
    """One card -> (listing.toml text, draft.md text, record). read = Claude's reading of the card."""
    name, number = read.get("name", "").strip(), read.get("number", "").strip()
    flags = [f"Claude: {read['uncertain']}"] if read.get("uncertain") else []
    if read.get("language") and read["language"].lower() != "english":
        flags.append(f"card language is {read['language']}: set CARD_LANG in config and rerun, or check prices by hand")
    cards, note = tcgdex.find(name, number, read.get("set_total", ""), read.get("set_code", "")) if name and number else ([], "name/number not read")
    if note:
        flags.append(f"TCGdex: {note}")
    info = tcgdex.summary(cards[0]) if cards else {}
    tcg_price, variant = tcgdex.price(cards[0], read.get("finish") or "normal") if cards else (None, "")
    if tcg_price is None and variant:
        flags.append(f"TCGdex: {variant}")
    total = info.get("set_total") or read.get("set_total", "")
    num = info.get("number") or number
    items, prices = comps(info.get("name") or name, num, total) if (name and num) else ([], {})
    ebay_med = _us_median(prices)

    g, why = str(read.get("condition_guess", "")).upper(), read.get("condition_note", "")
    guess = (f". Claude's guess from the front: {g}" + (f" ({why})" if why else "")) if g in CARD_CONDITION_PRICE else ""
    # NM price -> price per condition, our own fixed percentages (CARD_CONDITION_PRICE in config)
    base = tcg_price if tcg_price is not None else ebay_med
    base_src = "TCGplayer NM" if tcg_price is not None else "eBay US median (mixed conditions)"
    by_cond = {c: round(base * f, 2) for c, f in CARD_CONDITION_PRICE.items()} if base is not None else {}
    value = by_cond.get(g if g in by_cond else "NM")
    envelope = value is not None and value < ENVELOPE_UNDER
    if value is None:
        flags.append("no price found anywhere: set price and shipping by hand")
    card_no = f"{num}/{total}" if total else num
    finish = (read.get("finish") or "normal").lower()
    title = " ".join(x for x in [info.get("name") or name, card_no, info.get("set", ""), info.get("rarity", ""),
                                 "Reverse Holo" if finish == "reverse holo" else "", "Pokemon TCG"] if x)
    title = re.sub(r"\s+", " ", title)[:80]
    if len(title) + len(TITLE_SUFFIX) <= 80:
        title += TITLE_SUFFIX

    specs = {"Game": "Pokémon TCG", "Card Name": info.get("name") or name, "Set": info.get("set", ""),
             "Card Number": card_no, "Rarity": info.get("rarity", ""), "Finish": FINISH_EBAY.get(finish, ""),
             "Language": read.get("language") or "English", "Manufacturer": "The Pokémon Company",
             "Year Manufactured": info.get("year", ""), "Card Type": info.get("category", ""),
             "HP": info.get("hp", ""), "Illustrator": info.get("illustrator", ""), "Graded": "No",
             "Character": re.sub(r"\s+(ex|EX|GX|V|VMAX|VSTAR|V-UNION|LV\.X|BREAK|Prism Star)$", "", info.get("name") or name)}
    specs = _fit(specs, ebay.aspects_cached(CARD_CATEGORY))

    desc = (f"{info.get('name') or name} {card_no} from {info.get('set') or 'TODO set'}"
            + (f" ({info['year']})" if info.get("year") else "") + ". Pokémon TCG, "
            + (read.get("language") or "English") + ", ungraded.\n\n" + CARD_DESCRIPTION_END)
    box = ENVELOPE if envelope else CARD_MAILER
    toml = listing_toml(title, value or 0.0, CARD_CATEGORY, "TODO", "envelope" if envelope else "ground",
                        photos, desc, {"weight_lb": 0, **box}, specs)

    md = [f"# {info.get('name') or name or '?'} {card_no}", "",
          f"_photos: {', '.join(photos)}_", ""]
    if flags:
        md += ["## Check these", ""] + [f"- {f}" for f in flags] + [""]
    if guess:
        md += [f"**Condition hint (Claude, front only):** {g}" + (f": {why}" if why else ""), ""]
    md += ["## Card (TCGdex)", ""]
    if info:
        md += [f"- {info['name']} · {info['set']} {card_no} · {info.get('rarity', '')} · {info.get('year', '')} · id `{info['id']}`",
               f"- TCGplayer market ({variant}): " + (f"${tcg_price:.2f}" if tcg_price is not None else "none")
               + (f" · updated {info['updated'][:10]}" if info.get("updated") else "")]
        for c in cards[1:4]:
            s = tcgdex.summary(c)
            md.append(f"- other possible match: {s['name']} · {s['set']} {s['number']}/{s['set_total']} · `{s['id']}`")
    else:
        md.append("- not found")
    md += ["", f"Claude read: {json.dumps(read, ensure_ascii=False)}", "",
           "## eBay active listings (raw cards; graded slabs left out)", ""] + price_lines(prices)
    if by_cond:
        md += ["", f"**Price by condition** ({base_src} × LP {CARD_CONDITION_PRICE['LP']:.0%} / MP {CARD_CONDITION_PRICE['MP']:.0%} / HP {CARD_CONDITION_PRICE['HP']:.0%}): "
               + " · ".join(f"{c} ${p:.2f}" for c, p in by_cond.items())
               + f". listing.toml price = the {g if g in by_cond else 'NM'} price."]
    md += ["", f"Shipping picked: {'Standard Envelope' if envelope else 'Ground Advantage'} "
           f"(value {'$%.2f' % value if value is not None else 'unknown'}, envelope under ${ENVELOPE_UNDER:.0f})", ""]
    rec = {"read": read, "price": value, "tcgdex": info, "tcg_price": tcg_price, "variant": variant, "ebay_median": ebay_med,
           "n_ebay": len(items), "flags": flags}
    return toml, "\n".join(md), rec


CARD_SUFFIX = "-card"   # inbox folders ending in this are trading cards


def is_card_folder(folder):
    return folder.name.lower().endswith(CARD_SUFFIX)


def front_photo(folder):
    """The photo Claude reads: a file named front.* if there is one, else the first by name
    (iPhone names are in shooting order, so shoot the front first)."""
    from .photos import own
    imgs = own(folder)
    return next((p for p in imgs if p.stem.lower() == "front"), imgs[0] if imgs else None)


def listing_photos(folder):
    """Front first, then your other photos (back, close-ups of wear) in name order, then stock/."""
    from .photos import own, stock
    front = front_photo(folder)
    return [front.name] + [p.name for p in own(folder) if p != front] + stock(folder)


def save(folder, read):
    """Write listing.toml / draft.md / draft.json into the card's own folder."""
    toml, md, rec = build(read, listing_photos(folder), folder)
    dj = folder / "draft.json"
    (folder / "listing.toml").write_text(toml)   # --redo means "start over": always overwrite
    (folder / "draft.md").write_text(md)
    dj.write_text(json.dumps({"card": True, **rec}, ensure_ascii=False, indent=1))
    return rec


def process_batch(folders):
    """Draft these -card folders: Claude reads the fronts CARD_BATCH at a time, then each card is
    looked up and written. Returns (n drafted, n flagged)."""
    from . import claude
    from .config import CARD_BATCH, inbox
    todo = []
    for f in folders:
        front = front_photo(f)
        if front is None:
            print(f"\n=== {f.name}\n  no photos, skipping")
            continue
        todo.append((f, front))
    root = inbox()
    made = flagged = 0
    for start in range(0, len(todo), CARD_BATCH):
        chunk = todo[start:start + CARD_BATCH]
        names = [str(fr.relative_to(root)) if fr.is_relative_to(root) else str(fr) for _, fr in chunk]
        print(f"\n=== cards: {', '.join(f.name for f, _ in chunk)}")
        try:
            reads = claude.read_cards(names, root)
        except Exception as e:
            print(f"  ! failed: {e}")
            continue
        by_photo = {r.get("photo"): r for r in reads}
        for i, (folder, _) in enumerate(chunk):
            r = by_photo.get(names[i]) or (reads[i] if i < len(reads) else None)
            if not r:
                print(f"  ! {folder.name}: Claude returned nothing for this card")
                continue
            try:
                rec = save(folder, r)
            except Exception as e:
                print(f"  ! {folder.name}: {e}")
                continue
            report(folder, r, rec)
            made += 1
            flagged += bool(rec["flags"])
    return made, flagged


def report(folder, read, rec):
    price = rec.get("price")
    print(f"  {folder.name}: {read.get('name', '?')} {read.get('number', '')}  "
          + (f"${price:.2f}" if price else "no price")
          + (f"  ⚠ {len(rec['flags'])} to check" if rec["flags"] else ""))


def render_only(folder):
    """Rebuild from the saved Claude reading: no Claude call (TCGdex/eBay are looked up again)."""
    saved = folder / "draft.json"
    if not saved.exists():
        print(f"  {folder.name}: no draft.json yet; run list.py without --render first")
        return
    read = json.loads(saved.read_text()).get("read")
    rec = save(folder, read)
    report(folder, read, rec)
