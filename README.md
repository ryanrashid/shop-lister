# shop-lister

Photos of a claw-machine prize in, a draft listing out.

```
~/Listings/inbox/<item>/  (photos)  ──list.py──▶  draft.md + draft.json in the same folder
```

1. **Identify** — read the JAN/UPC barcode from the photos (`pyzbar`). No barcode? Claude reads the box.
2. **Look up** — eBay Browse API: listings for that barcode (worldwide sellers, since many of these are mostly listed from Japan), item specifics from the top 5 (with how many agree), active prices split US vs. abroad.
3. **Clean up** — Claude checks the eBay matches against your photos and writes the name (house format), an 80-char eBay title, and item specifics.
4. **Draft** — `listing.toml`: the listing you edit (title, specifics, your intro line, a slot for the BBTS description, price, package). `draft.md`: research to read alongside it (things to check, box facts, price snapshot, a Products row to paste into the Shop Ledger).

5. **Publish** — you finish `listing.toml` (check the suggested price, add package weight, finish the description; the draft already wrote your 10×8×6 box); `publish.py` uploads the photos, does an eBay dry run (errors + fees), then creates the listing *scheduled 21 days out*, so it waits under Seller Hub > Scheduled as a de-facto draft. The folder then moves from the inbox to `~/Listings/done`.

Not built yet: crosslist copy for Mercari/Depop/FB.

## Setup (each computer, nothing installed globally)

```bash
git clone https://github.com/ryanrashid/shop-lister && cd shop-lister
conda create -n claw python=3.12   # once: a named env, so activating needs no path
conda activate claw                # every time (conda deactivate when done)
pip install -r requirements.txt    # zxing-cpp + pillow, inside the env only
cp .env.example .env               # fill in the eBay Production App ID + Cert ID
```

Run the scripts with the env active, using `python` (not `python3`, which may point at another Python).

**Claude CLI.** If `claude` already works in your terminal, nothing to do. Otherwise install it
inside the project instead of globally, log in once, and point `.env` at it:

```bash
npm install @anthropic-ai/claude-code      # creates ./node_modules (gitignored)
./node_modules/.bin/claude                 # log in, then exit
echo "CLAUDE_BIN=$PWD/node_modules/.bin/claude" >> .env
```

Claude runs on your Pro plan through that CLI. Each call prints the tokens it used (also saved in draft.json as `claude_usage`). Don't set `ANTHROPIC_API_KEY`
(the scripts strip it anyway) or it would bill an API key instead.

## eBay sign-in (for creating listings)

The `.env` keys can only read public listings. Listing for you needs a one-time sign-in:

1. developer.ebay.com → Application Keys → **User Tokens** (Production keyset) →
   "Get a Token from eBay via Your Application" → add an eBay Redirect URL. The "auth accepted"
   URL can be any https page (e.g. `https://example.com/ok`). Copy the **RuName** it shows.
2. Put it in `.env` as `EBAY_RUNAME=...`
3. `python3 auth.py` → approve in the browser → paste back the address you land on.
   The token is kept in `.cache/` (gitignored) and lasts ~18 months; it prints your business policies.

## Use

```bash
python3 list.py                     # every inbox folder without a draft.md
python3 list.py ~/Listings/inbox/x  # specific folders
python3 list.py --redo              # redo the research (eBay + Claude) for existing drafts
python3 list.py --render            # rebuild draft.md / listing.toml (overwritten) from saved research: no eBay, no Claude
python3 lookup.py 4580779532934     # quick eBay check, no photos / no Claude
python3 lookup.py "desktop cute hitagi"
python3 auth.py                     # once: eBay sign-in, prints your business policies
python3 publish.py ~/Listings/inbox/x --check   # dry run only
python3 publish.py ~/Listings/inbox/x           # dry run, then asks, then lists (scheduled)
python3 publish.py --all                         # every inbox folder with a listing.toml not yet listed: dry-runs all, one question
```

**Fees in the dry run are eBay's estimate.** eBay's docs say Verify calls may leave out discounts, and the free monthly listing allowance isn't reliably applied there, so a $0.35 insertion fee can show even when you have free listings left. Check the real charge in Seller Hub > Payments after listing.

Each item folder ends up with `draft.md` (read), `listing.toml` (edit; `--redo` / `--render`
overwrite it, so redo before you edit), and after publishing `published.json` + `.photos.json`.

One folder per item. If a folder has two different barcodes, it warns: split it.

**Lots:** name the folder with a `-lot` ending (e.g. `dandadan-keychains-lot`) to make ONE listing for several items that each have their own barcode. Every barcode is looked up; `draft.md` shows each item's prices, the sum of singles, and comparable lots, so you can decide lot vs. singles; it prints one Products row per item.

**Stock images** (web photos of the figure out of the box) go in a `stock/` subfolder of the item. They're added to the listing after your own photos, but never read for the barcode or sent to Claude, since they don't show your actual unit. Reorder `photos` in `listing.toml` if you want a different main photo.

How each step works (code, APIs, logic): see [ARCHITECTURE.md](ARCHITECTURE.md).

## Layout

| File | What |
|---|---|
| `list.py` | the pipeline (steps 1–4) |
| `lookup.py` | barcode/text → eBay specifics + prices, printed |
| `lister/config.py` | `.env` loading, intro line, naming rule, platform markups |
| `lister/barcode.py` | barcode reading |
| `lister/ebay.py` | eBay auth, search, specifics voting, price stats |
| `lister/claude.py` | `claude -p` prompts (box reading, cleanup) |
| `lister/draft.py` | draft.md / listing.toml / draft.json |
| `publish.py`, `lister/trading.py` | photo upload, dry run, listing (Trading API) |
| `auth.py`, `lister/auth.py` | eBay sign-in, business policies |

## Trading cards (`-card` folders)

Same `list.py` / `publish.py` flow as figures. Shoot every card **front, then back** (nothing else),
and drop all the photos in `~/Listings/cards`:

```bash
python list.py split          # shows the pairs; moves nothing
python list.py split --go     # moves each pair into an inbox folder named after the front (IMG_2087-card)
python list.py --limit 5      # draft the next 5; prints Claude tokens per card
python list.py                # draft everything left (figures and cards)
```

- Photos are paired in name (shooting) order: 1+2, 3+4, ...; the first of each pair is the front. No
  photo is classified, so blue-bordered fronts and non-blue backs can't confuse it. An odd photo count
  stops it. The card-back navy score only warns when a pair looks reversed (a missing/extra photo
  shifts every pair after it). Close-ups you take later go into the card's folder by hand.
- Claude reads only the front (name, number, finish, a condition guess), 5 cards per call
  (`CARD_BATCH`). [TCGdex](https://tcgdex.dev) (free, no key) identifies the card and gives the
  TCGplayer NM price; eBay gives active raw-card listings.
- `listing.toml` price = NM price × `CARD_CONDITION_PRICE` for Claude's condition guess; the full
  table is in draft.md. You set `condition` (NM/LP/MP/HP) and check the price matches it.
- Under $20 → `shipping = "envelope"` with the `ENVELOPE` size, else `"ground"` with `CARD_MAILER`.
  Graded cards aren't supported yet.

## listing.toml (same fields for everything)

`title`, `price` (suggested, your call), `category` (Figure / Plush / eBay id), `condition`
(New, New other, Used for items; NM, LP, MP, HP for cards), `shipping` (ground / envelope),
`schedule_days`, `photos`, `description`, `[package]` (always complete: publish.py fills nothing in),
`[specifics]`. Everything else (price research, condition hints, eBay comps) is in `draft.md`.

## Shop Ledger logging (`publish.py --log`)

Opt-in: `python publish.py <folders> --log` (or `--all --log`) writes the rows right after eBay accepts
the listing. Without `--log` nothing touches the sheet. Plain code, no Claude.

- **Products:** reuses an exact match (same barcode; for cards, same Name), otherwise adds a row with the
  next P-ID (columns A–K from draft.md's Products row). Lots get one per item.
- **Units:** one per item: next U-ID, P-ID, `acquisition` from listing.toml (blank is allowed, a reminder
  is printed), and "Lot (with …)" notes for lots.
- **Listings:** eBay (URL, price) plus Mercari / Depop / FB Marketplace (no URL, price from
  `PLATFORM_MARKUP`), all Active, Last Action = Listed, Last Action Date = the day you ran publish.py;
  lots list their Unit IDs comma-joined. Likes and Bagged are left to you.
- Only the columns you'd type are written; formula columns are untouched. Values go in RAW, so
  "15/101" stays text and barcodes keep their leading 0.
- What was written is saved in `published.json` (`ledger`), so it never logs twice.
  `python publish.py --log-only ~/Listings/done/<folder>` logs one you forgot, or retries a failure
  (a failed log never undoes the eBay listing).
- Acquisition: `python list.py --acq A090` sets it for every folder drafted in that run (kept on
  `--redo` / `--render`), or type it in listing.toml. Format: `A090` or `CLAW-POOL`.

**Setup (once):**
1. [console.cloud.google.com](https://console.cloud.google.com): create a project (any name), then
   APIs & Services > Library > **Google Sheets API** > Enable.
2. APIs & Services > Credentials > Create credentials > **Service account** (any name, no roles needed).
   Open it > Keys > Add key > JSON. Save the downloaded file as `.cache/google_sa.json` (never committed).
3. Share the Shop Ledger with the service account's email (`…@….iam.gserviceaccount.com`, in the JSON
   as `client_email`) as **Editor**.
4. `pip install google-auth` with the `claw` env active. `LEDGER_SHEET_ID` goes in `.env`.
