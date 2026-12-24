"""Trading cards: Claude reads the card, TCGdex identifies + prices it, eBay shows the competition,
and one folder per card gets a listing.toml (same publish.py flow as figures)."""
import json, re, string

from . import ebay, tcgdex
from .config import (CARD_CATEGORY, CARD_CONDITION_PRICE, CARD_DESCRIPTION_END, CARD_MAILER, ENVELOPE,
                     ENVELOPE_UNDER, CARD_PLAIN_RARITIES, CARD_SET_NAMES, CARD_TITLE_SUFFIX)
from .draft import listing_toml, price_lines, products_row

GRADED = re.compile(r"\b(psa|bgs|cgc|sgc|beckett|graded|slab|tag \d)\b", re.I)


def comps(name, number, total, extra=""):
    """Active eBay listings of this card, raw (graded slabs dropped: different price world).
    extra = words that set this printing apart (a stamp), so stamped cards compare with stamped cards."""
    q = f"pokemon {name} {number}" + (f"/{total}" if total else "") + (f" {extra}" if extra else "")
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


def set_title_name(set_name):
    """TCGdex set name -> the wording buyers search ("DP Black Star Promos" -> "Diamond & Pearl Promo")."""
    if set_name in CARD_SET_NAMES:
        return CARD_SET_NAMES[set_name]
    return re.sub(r"\s*Black Star Promos$", " Promo", set_name).strip()


def card_title(name, card_no, finish, set_name, year, rarity, stamp="", promotion=""):
    """{name} {number} {Holo} {stamp} {promotion} {set} {year} {notable rarity} Pokemon TCG, like buyers' titles.
    Over 80 characters: drop the rarity, then the year, then "Pokemon TCG", then the set
    (with a named promotion: rarity, set, "Pokemon TCG", year)."""
    finish_word = {"holo": "Holo", "reverse holo": "Reverse Holo", "1st edition": "1st Edition Holo"}.get(finish, "")
    stamp_words = (stamp if stamp.lower().endswith("stamp") else f"{stamp} Stamp") if stamp else ""
    parts = {"name": name, "no": card_no, "finish": finish_word, "stamp": stamp_words, "promo": promotion,
             "set": set_title_name(set_name), "year": year,
             "rarity": "" if rarity.lower() in CARD_PLAIN_RARITIES else string.capwords(rarity), "game": "Pokemon TCG"}
    order = ["name", "no", "finish", "stamp", "promo", "set", "year", "rarity", "game"]
    # a named promotion ("Burger King") is what buyers search, so it outranks the set name
    for drop in ([None, "rarity", "set", "game", "year"] if promotion else [None, "rarity", "year", "game", "set"]):
        if drop:
            parts[drop] = ""
        title = re.sub(r"\s+", " ", " ".join(parts[k] for k in order if parts[k])).strip()
        if len(title) <= 80:
            break
    title = title[:80]
    if CARD_TITLE_SUFFIX and len(title) + len(CARD_TITLE_SUFFIX) <= 80:
        title += CARD_TITLE_SUFFIX
    return title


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
    extra = " ".join(x for x in (read.get("stamp", ""), read.get("promotion", "")) if x)
    items, prices = comps(cname, num, total, extra) if (name and num) else ([], {})
    if not items and total:   # sellers often leave out the "/165"
        items, prices = comps(cname, num, "", extra)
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
    stamped = bool(read.get("stamp") or read.get("promotion"))
    if stamped:   # TCGdex prices the regular printing only
        base = ebay_med if ebay_med is not None else tcg_price
        base_src = ("eBay US median for the stamped card (mixed conditions)" if ebay_med is not None
                    else "TCGplayer NM for the REGULAR printing (no stamped listings found)")
        checks.append("Stamped/promo printing (" + ", ".join(x for x in (read.get("stamp"), read.get("promotion")) if x)
                      + "): TCGdex only prices the regular card, so the price comes from eBay listings of the stamped one. "
                      "Check them in Price research.")
    else:
        base = tcg_price if tcg_price is not None else ebay_med
        base_src = "TCGplayer NM" if tcg_price is not None else "eBay US median (mixed conditions)"
    holo_p = next((p for k, p in (info.get("prices") or {}).items() if k in ("holofoil", "unlimited-holofoil")), None)
    rev_p = (info.get("prices") or {}).get("reverse-holofoil")
    if holo_p and rev_p and max(holo_p, rev_p) > 1.3 * min(holo_p, rev_p):
        checks.append(f"Holo vs reverse holo changes the price: holo ${holo_p:.2f}, reverse holo ${rev_p:.2f}. "
                      f"Claude read \"{finish}\"; check the card (shine on the text box/border = reverse holo).")
    by_cond = {c: round(base * f, 2) for c, f in CARD_CONDITION_PRICE.items()} if base is not None else {}
    picked = g if g in by_cond else "NM"
    value = by_cond.get(picked)
    envelope = value is not None and value < ENVELOPE_UNDER
    if value is None:
        checks.append("no price found anywhere: set price and shipping by hand")

    year = str(read.get("year") or "").strip() or info.get("year", "")   # printed © year; set year as fallback
    stamp, promotion = read.get("stamp", "").strip(), read.get("promotion", "").strip()
    title = card_title(card_name, card_no, finish, info.get("set", ""), year, info.get("rarity", ""), stamp, promotion)
    specs = {"Game": "Pokémon TCG", "Card Name": card_name, "Set": info.get("set", ""),
             "Card Number": card_no, "Rarity": info.get("rarity", ""), "Finish": FINISH_EBAY.get(finish, ""),
             "Language": read.get("language") or "English", "Manufacturer": "The Pokémon Company",
             "Year Manufactured": year, "Card Type": info.get("category", ""),
             "HP": info.get("hp", ""), "Illustrator": info.get("illustrator", ""), "Graded": "No",
             "Character": re.sub(r"\s+(ex|EX|GX|V|VMAX|VSTAR|V-UNION|LV\.X|BREAK|Prism Star)$", "", card_name)}
    specs = _fit(specs, ebay.aspects_cached(CARD_CATEGORY))   # cached locally for 30 days
    desc = (f"{card_name} {card_no} from {info.get('set') or 'TODO set'}"
            + (f" ({year})" if year else "") + ". Pokémon TCG, "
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
    from .draft import acquisition, put_acquisition
    md, toml, rec = render(folder.name, read, data, listing_photos(folder))
    acq = acquisition(folder)
    (folder / "draft.md").write_text(md)
    (folder / "listing.toml").write_text(put_acquisition(toml, acq))   # --redo / --render: always overwrite
    (folder / "draft.json").write_text(json.dumps({"card": True, "read": read, "research": data, "acquisition": acq},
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
