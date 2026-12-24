"""Log a published listing to the Shop Ledger (Google Sheets): Products, Units, Listings rows.

Purely mechanical, no Claude: next IDs come from the sheet, rows from listing.toml / draft.md /
published.json. Only the columns you type by hand are written; formula columns are left alone.

Auth: a Google service account (key file in .cache/, sheet shared with its email as Editor).
The JWT is signed with google-auth and exchanged for a token over plain urllib.
"""
import json, os, re, time, urllib.error, urllib.parse, urllib.request

from .config import PLATFORM_MARKUP, ROOT

SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPE = "https://www.googleapis.com/auth/spreadsheets"
PLATFORMS = ["eBay", "Mercari", "Depop", "FB Marketplace"]   # Listings rows, in this order


class LedgerError(Exception):
    pass


# ---------- auth + HTTP ----------
_token = {"value": None, "exp": 0}


def key_file():
    return os.environ.get("GOOGLE_SA_KEY") or str(ROOT / ".cache" / "google_sa.json")


def sheet_id():
    sid = os.environ.get("LEDGER_SHEET_ID")
    if not sid:
        raise LedgerError("Set LEDGER_SHEET_ID in .env (the long id in the sheet's URL).")
    return sid


def token():
    if _token["value"] and time.time() < _token["exp"] - 60:
        return _token["value"]
    path = key_file()
    if not os.path.exists(path):
        raise LedgerError(f"No service-account key at {path} (see README: Shop Ledger logging).")
    try:
        from google.auth import crypt, jwt
    except ImportError:
        raise LedgerError("google-auth isn't installed in this env: run `pip install google-auth`.")
    info = json.load(open(path))
    now = int(time.time())
    assertion = jwt.encode(crypt.RSASigner.from_service_account_info(info), {
        "iss": info["client_email"], "scope": SCOPE, "aud": info["token_uri"], "iat": now, "exp": now + 3600})
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": assertion.decode() if isinstance(assertion, bytes) else assertion})
    try:
        res = json.load(urllib.request.urlopen(urllib.request.Request(info["token_uri"], data=body.encode())))
    except urllib.error.HTTPError as e:
        raise LedgerError(f"Google token request failed: HTTP {e.code} {e.read().decode()[:300]}")
    _token.update(value=res["access_token"], exp=now + int(res.get("expires_in", 3600)))
    return _token["value"]


def _call(method, path, body=None):
    req = urllib.request.Request(f"{SHEETS}/{sheet_id()}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as e:
        msg = e.read().decode()[:400]
        if e.code == 403:
            msg += "\n(Is the sheet shared with the service account's email as Editor?)"
        raise LedgerError(f"Sheets API {method} {path}: HTTP {e.code} {msg}")


def read(ranges):
    """{range: [[cell, ...], ...]} for several A1 ranges in one call (formatted values)."""
    q = "&".join("ranges=" + urllib.parse.quote(r) for r in ranges)
    res = _call("GET", f"/values:batchGet?{q}")
    return {r: vr.get("values", []) for r, vr in zip(ranges, res.get("valueRanges", []))}


def write(cells):
    """cells = [(A1 range, [[values]]), ...]. RAW: nothing is reinterpreted ("15/101" stays text,
    barcodes keep their leading 0)."""
    _call("POST", "/values:batchUpdate", {"valueInputOption": "RAW",
                                          "data": [{"range": r, "values": v} for r, v in cells]})


# ---------- pure helpers (tested without the network) ----------
def next_id(ids, prefix, width):
    """Highest existing number + 1 ("P305" -> "P306"); ignores anything that isn't prefix+digits."""
    nums = [int(x[len(prefix):]) for x in ids if re.fullmatch(rf"{prefix}\d+", x.strip())]
    return f"{prefix}{(max(nums) + 1 if nums else 1):0{width}d}"


def last_row(col_a):
    """1-based row number of the last non-empty cell in column A (row 1 = header)."""
    n = 1
    for i, row in enumerate(col_a, start=1):
        if row and str(row[0]).strip():
            n = i
    return n


def norm_barcode(code):
    return str(code or "").strip().lstrip("0")


def products_from_draft(md_text):
    """The Products rows (columns B..K) from draft.md's Products block: one list per item."""
    m = re.search(r"## Products row.*?```\n(.*?)\n```", md_text, re.S)
    if not m:
        raise LedgerError("draft.md has no Products row block (run list.py --render on this folder).")
    rows = []
    for line in m.group(1).splitlines():
        if line.strip():
            cells = line.split("\t")
            rows.append((cells + [""] * 10)[:10])
    return rows


def match_product(row, existing):
    """Exact-match an existing product, else None. Mechanical only:
    - has a barcode: same barcode (leading zeros ignored)
    - a card (Category Pokemon, no barcode): same Name
    - anything else: never matched (nothing exact to compare)."""
    name, category, barcode = row[0].strip(), row[1].strip(), row[7]
    for pid, ex_name, ex_barcode in existing:
        if norm_barcode(barcode):
            if norm_barcode(barcode) == norm_barcode(ex_barcode):
                return pid
        elif category == "Pokemon" and name and name == ex_name.strip():
            return pid
    return None


def platform_prices(price):
    return {p: round(float(price) + PLATFORM_MARKUP.get(p, 0.0), 2) for p in PLATFORMS}


def sheet_date(d):
    """A date as Google Sheets stores it (days since 1899-12-30), so a RAW write lands as a real date
    in a date-formatted column instead of text."""
    import datetime
    return (d - datetime.date(1899, 12, 30)).days


def plan_rows(products, acq, url, price, sheet, today=None):
    """Work out every cell to write. sheet = what read() returned for the three tabs.
    today = the publish date (default: today) for Last Action Date.
    Returns (cells, summary). No writes here, so this is testable and printable."""
    import datetime
    today = today or datetime.date.today()
    p_rows, u_rows, l_rows = sheet["Products!A:I"], sheet["Units!A:A"], sheet["Listings!A:A"]
    existing = [(r[0], r[1] if len(r) > 1 else "", r[8] if len(r) > 8 else "") for r in p_rows[1:] if r]
    p_ids = [r[0] for r in p_rows[1:] if r]
    u_ids = [r[0] for r in u_rows[1:] if r]
    p_next, u_next = last_row(p_rows) + 1, last_row(u_rows) + 1
    cells, added, reused, units = [], [], [], []
    for row in products:
        pid = match_product(row, existing)
        if pid:
            reused.append(pid)
        else:
            pid = next_id(p_ids, "P", 3)
            p_ids.append(pid)
            existing.append((pid, row[0], row[7]))   # a lot with 2 identical items reuses the first
            cells.append((f"Products!A{p_next}:K{p_next}", [[pid] + row]))
            added.append(pid)
            p_next += 1
        uid = next_id(u_ids, "U", 4)
        u_ids.append(uid)
        units.append((uid, pid))
    for i, (uid, pid) in enumerate(units):
        r = u_next + i
        others = [u for u, _ in units if u != uid]
        cells.append((f"Units!A{r}:B{r}", [[uid, pid]]))    # C, D, F, H, K-N are formulas: untouched
        cells.append((f"Units!E{r}", [[acq]]))
        if others:
            cells.append((f"Units!O{r}", [[f"Lot (with {', '.join(others)})"]]))
    unit_ids = ", ".join(u for u, _ in units)
    prices = platform_prices(price)
    l_first = last_row(l_rows) + 1
    for i, plat in enumerate(PLATFORMS):
        r = l_first + i
        cells.append((f"Listings!A{r}", [[unit_ids]]))      # B, C are formulas: untouched
        cells.append((f"Listings!D{r}:G{r}", [[plat, url if plat == "eBay" else "", prices[plat], "Active"]]))
        cells.append((f"Listings!K{r}:L{r}", [["Listed", sheet_date(today)]]))   # Last Action, Last Action Date
    summary = {"products_added": added, "products_reused": reused, "units": [u for u, _ in units],
               "acquisition": acq, "listings_rows": [l_first, l_first + len(PLATFORMS) - 1]}
    return cells, summary


# ---------- the one entry point ----------
def log(folder, L):
    """Log one published folder. L = its parsed listing.toml. Returns the summary (also saved in
    published.json under "ledger"); does nothing if it was already logged."""
    pub_f = folder / "published.json"
    pub = json.loads(pub_f.read_text())
    if pub.get("ledger"):
        return {**pub["ledger"], "already": True}
    products = products_from_draft((folder / "draft.md").read_text())
    acq = str(L.get("acquisition", "")).strip()
    sheet = read(["Products!A:I", "Units!A:A", "Listings!A:A"])
    cells, summary = plan_rows(products, acq, pub["url"], pub.get("price", L.get("price")), sheet)
    write(cells)
    summary["at"] = time.strftime("%Y-%m-%d %H:%M")
    pub["ledger"] = summary
    pub_f.write_text(json.dumps(pub, indent=1))
    return summary


def describe(s):
    parts = []
    if s.get("products_added"):
        parts.append("Products added " + ", ".join(s["products_added"]))
    if s.get("products_reused"):
        parts.append("reused " + ", ".join(s["products_reused"]))
    parts.append("Units " + ", ".join(s["units"]) + (f" (Acq {s['acquisition']})" if s["acquisition"] else " (Acq ID blank: fill it in)"))
    parts.append(f"Listings rows {s['listings_rows'][0]}-{s['listings_rows'][1]}")
    return "; ".join(parts)
