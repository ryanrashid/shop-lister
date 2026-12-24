"""Trading cards: Claude reads the card, TCGdex identifies + prices it, eBay shows the competition,
and one folder per card gets a listing.toml (same publish.py flow as figures)."""
import json, re

from . import ebay, tcgdex
from .config import (CARD_CATEGORY, CARD_CONDITION_PRICE, CARD_DESCRIPTION_END, CARD_MAILER, ENVELOPE,
                     ENVELOPE_UNDER, TITLE_SUFFIX)
from .draft import listing_toml, price_lines, products_row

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


def _printed_total(read, match, number):
    """The number after the slash, as printed. Promos (DP37, SWSH050) have none; TCGdex still
    gives their set a card count (56), which nobody writes, so only use it for plain numbers."""
    if read.get("set_total"):
        return read["set_total"]
    return (match.get("set_total") or "") if str(number).isdigit() else ""


def _card_name(read, match):
    """TCGdex sometimes drops a suffix that matters for value ("Dialga" for "Dialga LV.X"):
    keep the name as printed when it starts with TCGdex's name and says more."""
    printed, db = read.get("name", "").strip(), (match.get("name") or "").strip()
    if db and printed.lower().startswith(db.lower()) and len(printed) > len(db):
        return printed
    return db or printed


def research(read):
    """Every network call for one card (TCGdex + eBay), saved to draft.json so --render needs none."""
    name, number = read.get("name", "").strip(), read.get("number", "").strip()
    cards, note = (tcgdex.find(name, number, read.get("set_total", ""), read.get("set_code", ""))
                   if name and number else ([], "name/number not read"))
    tcg_price, variant = tcgdex.price(cards[0], read.get("finish") or "normal") if cards else (None, "")
    matches = [tcgdex.summary(c) for c in cards[:4]]
    first = matches[0] if matches else {}
    num = first.get("number") or number
    total = _printed_total(read, first, num)
    cname = _card_name(read, first)
    items, prices = comps(cname, num, total) if (name and num) else ([], {})
    if not items and total:   # sellers often leave out the "/165"
        items, prices = comps(cname, num, "")
    return {"matches": matches, "note": note, "tcg_price": tcg_price, "variant": variant,
            "ebay_prices": prices, "n_ebay": len(items)}


def render(folder_name, read, data, photos):
    """Saved reading + research -> (draft.md, listing.toml, summary). No network calls."""
    from .draft import draft_md
    name, number = read.get("name", "").strip(), read.get("number", "").strip()
    info = data["matches"][0] if data["matches"] else {}
    tcg_price, variant, prices = data["tcg_price"], data["variant"], data["ebay_prices"]
    num = info.get("number") or number
    total = _printed_total(read, info, num)
    card_no = f"{num}/{total}" if total else num
    card_name = _card_name(read, info)
    finish = (read.get("finish") or "normal").lower()

    checks = [f"Claude: {read['uncertain']}"] if read.get("uncertain") else []
    if read.get("language") and read["language"].lower() != "english":
        checks.append(f"card language is {read['language']}: set CARD_LANG in config and rerun, or check prices by hand")
    if data["note"]:
        checks.append(f"TCGdex: {data['note']}")
    if tcg_price is None and variant:
        checks.append(f"TCGdex: {variant}")
    if info.get("name") and card_name != info["name"]:
        checks.append(f"TCGdex calls this card \"{info['name']}\", but the card says \"{card_name}\": the title uses "
                      f"the printed name. Check the match ({info.get('set', '')} {num}, rarity \"{info.get('rarity', '')}\") "
                      "and the price, which may be for a different card.")

    # NM price -> price per condition, our own fixed percentages (CARD_CONDITION_PRICE in config)
    g, why = str(read.get("condition_guess", "")).upper(), read.get("condition_note", "")
    ebay_med = _us_median(prices)
    base = tcg_price if tcg_price is not None else ebay_med
    base_src = "TCGplayer NM" if tcg_price is not None else "eBay US median (mixed conditions)"
    by_cond = {c: round(base * f, 2) for c, f in CARD_CONDITION_PRICE.items()} if base is not None else {}
    picked = g if g in by_cond else "NM"
    value = by_cond.get(picked)
    envelope = value is not None and value < ENVELOPE_UNDER
    if value is None:
        checks.append("no price found anywhere: set price and shipping by hand")

    title = " ".join(x for x in [card_name, card_no, info.get("set", ""), info.get("rarity", ""),
                                 "Reverse Holo" if finish == "reverse holo" else "", "Pokemon TCG"] if x)
    title = re.sub(r"\s+", " ", title)[:80]
    if len(title) + len(TITLE_SUFFIX) <= 80:
        title += TITLE_SUFFIX
    specs = {"Game": "Pokémon TCG", "Card Name": card_name, "Set": info.get("set", ""),
             "Card Number": card_no, "Rarity": info.get("rarity", ""), "Finish": FINISH_EBAY.get(finish, ""),
             "Language": read.get("language") or "English", "Manufacturer": "The Pokémon Company",
             "Year Manufactured": info.get("year", ""), "Card Type": info.get("category", ""),
             "HP": info.get("hp", ""), "Illustrator": info.get("illustrator", ""), "Graded": "No",
             "Character": re.sub(r"\s+(ex|EX|GX|V|VMAX|VSTAR|V-UNION|LV\.X|BREAK|Prism Star)$", "", card_name)}
    specs = _fit(specs, ebay.aspects_cached(CARD_CATEGORY))   # cached locally for 30 days
    desc = (f"{card_name} {card_no} from {info.get('set') or 'TODO set'}"
            + (f" ({info['year']})" if info.get("year") else "") + ". Pokémon TCG, "
            + (read.get("language") or "English") + ", ungraded.\n\n" + CARD_DESCRIPTION_END)
    box = ENVELOPE if envelope else CARD_MAILER
    toml = listing_toml(title, value or 0.0, CARD_CATEGORY, "TODO", "envelope" if envelope else "ground",
                        photos, desc, {"weight_lb": 0, **box}, specs)

    card_lines = []
    if info:
        card_lines += [f"- {info['name']} · {info['set']} {card_no} · {info.get('rarity', '')} · {info.get('year', '')} · id `{info['id']}`",
                       f"- TCGplayer market ({variant}): " + (f"${tcg_price:.2f}" if tcg_price is not None else "none")
                       + (f" · updated {info['updated'][:10]}" if info.get("updated") else "")]
        card_lines += [f"- other possible match: {m['name']} · {m['set']} {m['number']}/{m['set_total']} · `{m['id']}`"
                       for m in data["matches"][1:]]
    else:
        card_lines.append("- not found")
    card_lines += ["", f"Claude read: {json.dumps(read, ensure_ascii=False)}"]
    ident = [("Condition hint (Claude, front only)",
              [f"{g}" + (f": {why}" if why else "")] if g in CARD_CONDITION_PRICE else []),   # shown even with no price
             ("Card (TCGdex)", card_lines)]

    price_md = ["eBay active listings, raw cards (graded slabs left out):"] + price_lines(prices)
    if by_cond:
        price_md += ["", f"Price by condition ({base_src} × LP {CARD_CONDITION_PRICE['LP']:.0%} / "
                     f"MP {CARD_CONDITION_PRICE['MP']:.0%} / HP {CARD_CONDITION_PRICE['HP']:.0%}): "
                     + " · ".join(f"{c} ${p:.2f}" for c, p in by_cond.items()),
                     f"**listing.toml price = ${value:.2f}**: the {picked} price"
                     + (" (Claude's condition guess)." if picked == g else ".")
                     + " If you set another condition, use its price."]
    price_md += [f"Shipping: {'Standard Envelope' if envelope else 'Ground Advantage, bubble mailer'} "
                 f"(envelope when under ${ENVELOPE_UNDER:.0f})."]

    variant_txt = card_no + (" Reverse Holo" if finish == "reverse holo" else "")
    prod = {"name": " ".join(x for x in ["Pokémon", info.get("set", ""), card_name, variant_txt] if x),
            "category": "Pokemon", "franchise": "Pokémon", "line": info.get("set", ""), "character": card_name,
            "variant": variant_txt, "maker": "The Pokémon Company"}
    md = draft_md(f"{card_name or '?'} {card_no}", folder_name, checks, ident, price_md,
                  [f"CCG Individual Cards (id {CARD_CATEGORY})"], [products_row(prod, "")])
    return md, toml, {"price": value, "flags": checks}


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


def save(folder, read, data=None):
    """Write draft.md / listing.toml / draft.json. data = saved research (--render), else looked up now."""
    if data is None:
        data = research(read)
    md, toml, rec = render(folder.name, read, data, listing_photos(folder))
    (folder / "draft.md").write_text(md)
    (folder / "listing.toml").write_text(toml)   # --redo / --render mean "start over": always overwrite
    (folder / "draft.json").write_text(json.dumps({"card": True, "read": read, "research": data},
                                                  ensure_ascii=False, indent=1))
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
    """Rebuild from the saved reading + research: no Claude, no TCGdex/eBay calls."""
    saved = folder / "draft.json"
    if not saved.exists():
        print(f"  {folder.name}: no draft.json yet; run list.py without --render first")
        return
    d = json.loads(saved.read_text())
    read = d.get("read")
    rec = save(folder, read, d.get("research"))   # drafts from before research was saved: looked up again
    report(folder, read, rec)
