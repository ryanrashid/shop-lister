# Architecture

**Principle:** deterministic code does everything that must be exact; Claude only does the fuzzy
reconciliation (11 inconsistent seller listings + 5 photos → one clean record). Code then enforces
invariants on Claude's output (title length, house specifics, one barcode field, required aspects).

```
list.py routes each inbox folder by name:
  item    photos ─▶ barcode.py ─┬─▶ ebay.gather(gtin) ─▶ claude.clean_up ──┐
                                └─(none)─▶ claude.read_box ─▶ ebay.gather(q) ┤
  *-lot   photos ─▶ barcodes ─▶ ebay.gather_lot ─▶ claude.clean_up_lot ─────┤
  *-card  front ─▶ claude.read_cards (5/call) ─▶ tcgdex.find + ebay comps ───┤
                                                                            ▼
          draft.draft_md + draft.listing_toml ─▶ draft.md / listing.toml / draft.json
listing.toml (edited) ─▶ publish.py: validate ─▶ Media API photos ─▶ Trading API Verify ─▶ confirm
                         ─▶ AddFixedPriceItem ─▶ published.json ─▶ folder moves to ~/Listings/done
```

One command (`list.py`), one output format, one publisher. Only identification and the price source
differ by kind of item. Flags for every kind: `--redo` (research again: barcode/eBay/TCGdex/Claude),
`--render` (rebuild draft.md + listing.toml from draft.json: no Claude, no network), `--limit N`.
Both overwrite `listing.toml`. `list.py split` turns a pile of card photos into `-card` folders (front/back pairs).

## 0. Photos — `lister/photos.py`
- Top-level images in the item folder are **your photos**: barcode reading, Claude, and the listing.
- `stock/` images (web photos of the figure) are **listing only**: appended after your photos in
  `listing.toml` (read from disk at render time, so `--render` picks up stock added later); never
  barcode-scanned or sent to Claude (they don't show this unit and would cost usage).

## 1. Barcode — `lister/barcode.py`
- `zxing-cpp` (pip wheel, native decoder bundled). Pillow opens, applies EXIF rotation, grayscale.
- Up to three sizes per photo: downscale to 2400px if >3000px, original, and **2× LANCZOS upscale if
  <2500px** (~1000px photos only decode after upscaling). zxing tries rotations/binarizers itself.
- No `formats=` argument (its type changed between zxing-cpp versions); results are kept if all digits
  and length 8/12/13. 12-digit UPC-A gets a leading `0` (UPC-A is EAN-13 with a leading 0).
- One code per folder: most photos wins; mismatch prints a "split the folder" warning.

## Claude calls — `lister/claude.py`
- **Lean mode (default, `CLAUDE_LEAN`):** one turn per call. Photos are resized to ≤1568px JPEG and sent
  inline as base64 image blocks via `--input-format stream-json` (+ `--output-format stream-json --verbose`;
  the final `result` event is parsed). `--system-prompt` replaces Claude Code's large default prompt,
  `--tools ""` loads no tools, `--strict-mcp-config` skips MCP servers, `--model` from `CLAUDE_MODEL`
  (default `sonnet`). Measured before this: Opus, 6 turns (one Read per photo), ~26k cache write + ~33k
  cache read per item.
- **Fallback:** if the lean call fails (older CLI etc.), the old mode: `--allowedTools Read`, Claude
  opens the photos itself (asked to open them all in one step).
- Every call's reported usage is printed and saved in `draft.json` (`claude_usage`).
- `list.py --render` rebuilds outputs from `draft.json` with no Claude/eBay/TCGdex calls.

## 1b. No barcode — `claude.read_box`
- Runs through the Claude Code CLI on the Pro plan (see "Claude calls" above). `ANTHROPIC_API_KEY` is
  stripped from the child env (otherwise the CLI bills that key). ≤6 photos.
- Prompt covers boxes (figures) and paper hang tags / sewn-in tags (plushies). Returns
  `search_query`, `barcode_digits` (digits read off a box/tag), `box_text`, `confidence`.
- Parsing: CLI JSON envelope → `.result` text → first `{…}` via regex → `json.loads`.
- If Claude read digits, they're used as a barcode; otherwise `search_query` drives a keyword search.

## 2. eBay lookup — `lister/ebay.py`
- App token: OAuth client-credentials (`api_scope`), cached per process.
- **Browse** `item_summary/search`:
  - `gtin=<code>`, `filter=buyingOptions:{FIXED_PRICE|AUCTION}`, `limit=50`.
  - Headers `X-EBAY-C-MARKETPLACE-ID: EBAY_US`, `X-EBAY-C-ENDUSERCTX: contextualLocation=country=US,zip=…`
    (shipping estimates as if the buyer is in the US).
  - Keyword search on the number (`q=<code>`) only when <3 gtin hits: keyword hits are looser and
    pulled in the standard Miku when looking for the Black Ver.
  - No barcode: `q=<search_query>` only.
  - Lot/bundle titles dropped (regex).
- **Specifics vote:** `getItem` on the top 5 (gtin hits first, then US sellers). `Counter` per aspect
  name; junk values (NA, Does not apply…) dropped; top-level `brand`/`mpn` only counted when that listing
  has no such aspect (avoids double counting).
- **Prices:** total = price + first shipping option; grouped by New/Used × ships-from US/abroad
  (`itemLocation.country`); n, low, median, high, 3 cheapest.
- **Thin barcode results** (< 3 US matches): a second search by brand + model (from the matches'
  Brand/Model specifics, any language) adds "similar" listings. They feed model-level specs and the
  category only; identity and variant still come from exact matches.
- **Specifics are split by site:** ebay.com listings vs other eBay sites (`listingMarketplaceId`), the
  latter tagged `[EBAY_IT]` etc. so Claude translates them.
- **Category:** Figure/Plush fixed in `config.EBAY_CATEGORIES` (261055, 230). Anything else ("Other"):
  the most common `categoryId` among ebay.com listings (exact + similar), else Taxonomy
  `get_category_suggestions` for the title; its aspects are fetched like the fixed ones. **Taxonomy**
  `get_item_aspects_for_category` gives required/recommended aspects and allowed values for
  SELECTION_ONLY aspects; cached in `.cache/category_aspects.json` for 30 days.

## 3. Cleanup — `claude.clean_up`
- One `claude -p` call. Input: photos (Read), barcode, titles (barcode hits tagged `[barcode match]`),
  aspect votes with counts, both categories' aspect lists.
- Rules: photos are ground truth (`matches_photos=false` + `match_note` if eBay found a different item);
  name format with Franchise/Line/Variant definitions; title ≤ 80 − len(TITLE_SUFFIX); specifics only from
  photos or ≥2 listings; skip UPC/EAN/Condition/house fields; keep line symbols (FIGURIZMα).
- Output JSON: name parts, `category`, `ebay_title`, `item_specifics`, `intro_hook`, `box_facts`,
  `uncertain`, `matches_photos`.

## 4. Draft — `lister/draft.py` (deterministic)
- **`draft_md()` is the only draft.md writer.** Layout for every kind: Check these → kind-specific
  identification sections → Price research (comps + why listing.toml has its price + shipping) →
  Category → Products row. Each kind passes only its content, so a shared section can't go missing
  for one kind.
- **`listing_toml()` is the only listing.toml writer.** Same fields for everything: `title`, `price`
  (suggested, filled in; `TODO` only when no research found anything), `category`, `condition`,
  `shipping`, `schedule_days`, `photos`, `description`, a complete `[package]`, `[specifics]`. It holds
  exactly what gets listed; research and hints stay in draft.md. Top-level keys before
  `[package]`/`[specifics]` per TOML; strings JSON-escaped (valid TOML); description as a `'''` block.
- **Figure/item specifics:** prize items (Figure/Plush) get the house specifics, intro line and BBTS slot;
  "Other" items get Claude's neutral `intro_line`, keep Claude's country, and `category` = the numeric
  eBay id. Strip Claude's UPC/EAN/Condition (and house keys on prize items); add exactly one barcode field
  (`UPC` = 12 digits if the code starts with 0, else `EAN`); apply `HOUSE_SPECIFICS` only to aspects the
  category has (hence Country lands in "Country/Region of Manufacture"); required aspects still missing →
  `TODO (required by eBay)`, which blocks publish; append `TITLE_SUFFIX` if it fits in 80.
- **Figure price:** median of new listings from US sellers (anywhere if none); lots: median of comparable
  lots, else the sum of the items' medians. Condition `New`, shipping `ground`, `[package]` = `BOX_IN`
  (10×8×6) with weight TODO.
- `draft.json` keeps the raw research (eBay data, Claude record, usage) for `--render`.

## 5. Publish — `publish.py`, `lister/auth.py`, `lister/trading.py`
- **User OAuth** (authorization-code): consent URL with the **RuName** as `redirect_uri` (eBay's alias for
  the registered accept URL); scopes `api_scope`, `sell.inventory`, `sell.account.readonly`; user pastes the
  landing URL; code → access token (~2 h) + refresh token (~18 mo) in `.cache/ebay_user_token.json`
  (chmod 600); auto-refresh.
- **Validate:** `tomllib` parse; `listing.toml` is used exactly as written (nothing filled in).
  `problems()` blocks on title length, price, `condition` not in `CONDITIONS`, `shipping` not in
  `SHIPPING_SERVICES`, envelope with price ≥ $20, package weight/size, placeholders/TODOs, category,
  required aspects, photos < 500px. Old files: `condition_id` 1000/1500/3000 is read as New/New other/
  Used, a missing `shipping` as ground.
- **Condition:** `config.CONDITIONS` maps `condition` → (ConditionID, descriptors): New 1000, New other
  1500, Used 3000; cards NM/LP/MP/HP → 4000 (Ungraded) + descriptor 40001 = 400010/400015/400016/400017.
- **Shipping:** `config.SHIPPING_SERVICES`: `ground` → `USPSParcel` (Ground Advantage), `envelope` →
  `US_eBayStandardEnvelope`. Both calculated (buyer pays by weight/size + ZIP; envelope ≈ $0.78 at 1 oz).
- **Photos → Media API:** `POST apim.ebay.com/commerce/media/v1_beta/image/create_image_from_file`,
  multipart field `image`; Pillow → JPEG q92, ≤3000px; `imageUrl` from the body, or GET the `Location`;
  cached in `.photos.json` keyed by name+size+mtime. (Trading `UploadSiteHostedPictures` is decommissioned.)
- **Listing → Trading API (XML):** `POST api.ebay.com/ws/api.dll`, headers call name, compat 1349,
  site 0, `X-EBAY-API-IAF-TOKEN` (OAuth). `<Item>` built from templates with XML escaping; description
  → HTML in CDATA (blank line = `<p>`, `- ` = `<li>`). Category, `StartPrice`, `ConditionID` (+
  `ConditionDescriptors` for cards),
  `PostalCode`, `GTC` fixed price ×1, picture URLs, `ItemSpecifics`, calculated `ShippingDetails`
  (service from `shipping`, `GlobalShipping` = eBay International Shipping), `DispatchTimeMax`,
  `ReturnPolicy`, `ShippingPackageDetails`, `ScheduleTime` = now + `schedule_days` (UTC).
- **Flow:** `VerifyAddFixedPriceItem` (`Ack=Failure` → errors from `<Errors>`; fees: `ListingFee` is the
  total, `PromotionalDiscount` subtracted; estimates only, the free monthly allowance isn't applied) →
  confirm → identical XML to `AddFixedPriceItem` → `ItemID` → `published.json` → the folder moves from
  the inbox to `~/Listings/done` (`config.done()`; name clash → `-2`). Several folders / `--all`: every
  one is checked and dry-run, one summary, one confirmation; problem folders are skipped. On shipping
  errors, `GeteBayDetails` lists valid service codes (deprecated; decommissioned June 30, 2027).
- Scheduled listings sit under Seller Hub > Scheduled; editable, and the schedule can be removed to go
  live. This is the de-facto draft (real drafts need the limited-release Sell Listing API).

## Shop Ledger — `lister/ledger.py` (`publish.py --log` / `--log-only`)
- Auth: service-account JWT signed with google-auth (`crypt.RSASigner` + `jwt.encode`), exchanged at
  the key's `token_uri` over urllib; Sheets REST v4 `values:batchGet` / `values:batchUpdate` (RAW).
- `plan_rows()` is pure (no network): reads Products A:I, Units A, Listings A; next ID = highest
  `P\d+` / `U\d+` + 1; rows go after the last non-empty cell in column A. Products: exact match by
  barcode (leading zeros ignored) or, for cards (Category Pokemon, no barcode), by Name; else new.
  Writes only Products A–K, Units A–B/E/O, Listings A/D–G and K–L (Last Action = Listed, Last Action
  Date = the publish date, as a date serial); the rest are formulas or yours (Likes, Bagged).
- Product rows come from draft.md's Products block; URL/price from published.json; acquisition from
  listing.toml. Summary saved in published.json `ledger` → reruns are no-ops. Logging runs after the
  folder moves to done; a failure prints a `--log-only` retry and never touches the eBay listing.
- Known limit: card Names don't include stamps, so a stamped card would reuse the regular card's product.

## Lot mode (`*-lot` folders)
- Explicit by folder name so a stray background barcode can't turn a single item into a lot.
- `ebay.gather_lot`: one `gather()` per barcode; "Other" category = most common across all items'
  ebay.com listings. `claude.clean_up_lot`: one call maps barcodes to items in the photos, writes one
  title/specifics for the whole lot, and a `lot_search_query`; `ebay.lot_comps` then searches comparable
  lots (lot titles kept, unlike `search()`).
- draft: no single UPC/EAN field; description lists the lot contents; price research = per-item table
  (US median, anywhere median), sum of singles, comparable lots; one Products row per item.

## Card mode (`*-card` folders) — `lister/cards.py`, `lister/cardsplit.py`, `lister/tcgdex.py`
- **Split** (`list.py split [folder]`, default `~/Listings/cards`; `cardsplit.py`): fixed pattern, every
  card shot front then back. Photos sorted by name are paired 1+2, 3+4…; nothing is classified. (Color
  classification failed on real cards: Team Plasma fronts have blue borders that score like backs, real
  backs scored as low as 0.016, and World Championships backs aren't blue.) The card-back navy score
  (`CARD_BACK_SCORE`, PIL HSV hue 145–175, sat ≥ 150, val 40–200) only warns when a pair's front scores
  higher than its back. Odd photo count → nothing moves. `--go` moves each pair into `<front photo>-card/`
  (unique, so one dump folder serves every shoot), the front renamed `front.*`.
- **Read** (`claude.read_cards`): fronts only, `CARD_BATCH` (5) per call, lean mode. Returns name,
  number, set_total, set_code, finish, language, `condition_guess` + `condition_note`, uncertain.
  Measured: ~3.5k tokens per card (almost all image; the prompt is ~600 tokens per call).
- **Research** (`cards.research`, every network call, saved in draft.json): `tcgdex.find` lists cards by
  name, keeps those whose `localId` matches the number (leading zeros ignored), narrows by the set's
  official card count, then set name; full card records carry TCGplayer (USD) / Cardmarket (EUR) prices
  per printing. eBay comps: Browse keyword search, titles must contain the number, graded slabs dropped.
- **Render** (`cards.render`, no network): title and specifics come from TCGdex data plus what's printed
  (no AI writing), snapped to the category's aspects (183454, cached). Title, like buyers write them:
  `{name as printed} {number} {Holo} {set, buyer wording} {printed © year} {notable rarity} Pokemon TCG`;
  plain rarities (Common…Rare) left out, promo sets renamed (`CARD_SET_NAMES`), no " (US Seller)"
  (`CARD_TITLE_SUFFIX`); over 80 chars drops rarity, year, "Pokemon TCG", set, in that order. The printed
  name wins when TCGdex's is a shorter prefix ("Dialga" vs "Dialga LV.X"); promo numbers get no "/total". Price = TCGplayer NM market × `CARD_CONDITION_PRICE` (NM 100,
  LP 80, MP 60, HP 30 %) for Claude's condition guess (eBay US median if TCGdex has no price); the table
  is in draft.md. Under `ENVELOPE_UNDER` → `shipping = "envelope"` + `ENVELOPE` package, else ground +
  `CARD_MAILER`. `condition` stays TODO: the owner decides.
- Why TCGdex: free, no key, prices embedded. pokemontcg.io now pushes new users to paid Scrydex and is
  reportedly going offline March 2027. TCGdex has no per-condition prices, hence the fixed percentages.

## Learned by running it
1092px photos need upscaling · keyword search on the number mixes variants · Taxonomy category
suggestions are unreliable · `UploadSiteHostedPictures` 404s · `OriginatingPostalCode` is rejected ·
Ground Advantage = `USPSParcel` · the dry-run $0.35 insertion fee wasn't charged · Standard Envelope
is calculated, not flat · a light-blue measure confused blue-art fronts (Jirachi 0.10) with backs (0.12); card-back navy separates them ~25× ·
eBay accepted ConditionID 4000 + descriptor 40001 and `US_eBayStandardEnvelope` in a dry run.

## Weak spots
- No automated tests; validated with mocks and manual runs.
- Claude's JSON isn't schema-validated (regex + `json.loads`).
- Trading XML is string templates rather than a builder.
- Each `claude -p` call takes ~30–60 s and uses Pro limits.
- Prices are active listings only (sold data = Marketplace Insights, restricted).
- Card prices by condition are a rule of thumb (fixed % of NM), and the price doesn't follow the
  condition you set: check it against the table in draft.md. Graded cards aren't supported.
- Card split relies on strict front/back pairs: a missing or extra photo shifts every pair after it
  (the navy warning catches most shifts, not all).
- No-barcode items (many plushies) rely on keyword search: looser matches, so read `matches_photos` and
  the "Check these" list more carefully.
