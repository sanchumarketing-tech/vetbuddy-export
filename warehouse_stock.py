"""Warehouse sheet - daily DATA_PASTE from Gofrugal (15 Dec 2026).

Every morning at 9:00 AM IST:
  1. Gofrugal 3434 "Current Stock (As On Date)" for today (= stock at 9 AM) and the transfers
     (30000005 Transfer Out - Item Wise, 30000004 Transfer In - Item Wise) are downloaded.
  2. The raw files are stored in SharePoint (Sanchu Reports/Warehouse Stock/<date>/).
  3. DATA_PASTE of "WAREHOUSE SHEET MASTER.xlsx" (dataanalyst OneDrive) is filled exactly like the manual
     pivots: per unit two blocks - "<Unit> Closing Stock" (item, closing qty > 0, A-Z) and
     "<Unit> Intransit TO" (item, qty sent from the Warehouse and not yet received), then
     "Madhavaram-Closing Stock" (Sanchu Warehouse). Only rows 6+ are rewritten; every other sheet keeps
     its formulas. In transit = Transfer Out lines of the last 10 days with no later
     Transfer In of the same item and amount at that unit.
  4. Self-repair and check (21 Dec 2026; indent rule of the 23.12.26 manual sheet from 24 Dec): picking summary, Vow-Coim status, labels
     and two other item names (Cardio Strength, Toxo-Mox DS) are put right if someone
     changed them, DATA_CONSO_PICKING is filtered like Sasikumar's manual indent sheet, the live tab INDENT TODAY
     is kept, and everything is read back. A mismatch fails the run (no done marker), so the catch-up runs again.
  5. A "done" marker is written; a Claude scheduled task (about 9:15 AM) pushes a notification to the phone.
Logs: counts only.
"""
import base64, csv, datetime as dt, io, json, logging, os, sys, time
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo
import requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vetbuddy_sales_export as vs
import gofrugal as G

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("warehouse")
IST = ZoneInfo("Asia/Kolkata")
WB_URL = os.environ.get("WB_URL") or ("https://sanchuhospital-my.sharepoint.com/:x:/r/personal/dataanalyst_sanchu_co_in/_layouts/15/Doc.aspx?"
                                       "sourcedoc=%7B5292D2E1-237D-4AA3-B524-FB8B165B91FA%7D&file=14.12.26.1xlsx%201.xlsx&action=default&mobileredirect=true")
STORE_SITE = os.environ.get("SP_CALLLOG_SITE_URL") or "https://sanchuhospital-my.sharepoint.com/personal/sanchureports_sanchu_co_in"
STORE_FOLDER = os.environ.get("WH_FOLDER", "Sanchu Reports/Warehouse Stock")
OUT = Path(os.environ.get("OUTPUT_DIR", "out")); OUT.mkdir(parents=True, exist_ok=True)
# DATA_PASTE blocks, in sheet order: (label, Gofrugal outlet). Each unit = 4 columns (closing item/qty, in-transit item/qty).
UNITS = [("Adyar", "Sanchu Adyar"), ("Anna", "Sanchu Anna Nagar"), ("Neela", "Sanchu Neelangarai"), ("Vela", "Sanchu Velachery"),
         ("Coim", "Sanchu Coimbatore"), ("Madu", "Sanchu Madurai"), ("Valas", "Sanchu Valasaravakkam"), ("Coim-Vow", None)]
WAREHOUSE = "Sanchu Warehouse"
FIRST_ROW = 6


def num(x):
    try:
        return float(str(x).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def table(txt):
    rows = list(csv.reader(io.StringIO(txt)))
    hi = next((i for i, r in enumerate(rows[:15]) if len([c for c in r if c.strip()]) > 4 and not any(num(c) for c in r[:3])), 3)
    h = [c.strip() for c in rows[hi]]
    return [dict(zip(h, r)) for r in rows[hi + 1:] if any(c.strip() for c in r[:3])]


def wait_until(hhmm):
    if not hhmm:
        return
    now = dt.datetime.now(IST); hh, mm = map(int, hhmm.split(":"))
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if now < t:
        log.info("waiting until %s IST (%d min)", hhmm, (t - now).seconds // 60); time.sleep((t - now).total_seconds())


def day(x):
    """Gofrugal date (DD-MM-YYYY, YYYY-MM-DD, DD/MM/YYYY) -> date. As text, dates sort wrongly across months."""
    t = str(x).strip().split(" ")[0]
    for f in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return dt.datetime.strptime(t, f).date()
        except ValueError:
            pass
    raise RuntimeError(f"unknown date in the transfer report: {x!r}")


def pending_transfers(to_rows, ti_rows, outlet):
    """Qty per item sent from the Warehouse to <outlet> and not yet received.

    Gofrugal gives Transfer Out in single units (10 tablets) and Transfer In in packs (1 strip), also in
    "TI Qty(Unit)", so quantities cannot be subtracted. The amount of a transfer is the same on both sides:
    each receipt closes the oldest open transfer of that item with the same amount (18 Dec 2026).
    A receipt without a match belongs to a transfer sent before the download period and is ignored.
    """
    sent, got = defaultdict(list), defaultdict(list)
    for r in to_rows:
        if r.get("Branch (Received To)") == outlet and r.get("Outlet Name (Sent From)") == WAREHOUSE and r.get("TO Date"):
            sent[r["Item Name"].strip()].append([day(r["TO Date"]), num(r["TO Amt"]), num(r["TO Qty"])])
    for r in ti_rows:
        if r.get("Outlet Name (Received To)") == outlet and r.get("Branch (Sent From)") == WAREHOUSE and r.get("TI Date"):
            got[r["Item Name"].strip()].append((day(r["TI Date"]), num(r["TI Amt"])))
    out, unmatched = {}, 0
    for item, receipts in got.items():
        open_ = sorted(sent.get(item, []), key=lambda e: e[0])
        for d, amt in sorted(receipts):
            hit = next((e for e in open_ if e[0] <= d and abs(e[1] - amt) < 0.06), None)
            if hit:
                open_.remove(hit)
            else:
                unmatched += 1
        if item in sent:
            sent[item] = open_
    for item, left in sent.items():
        q = sum(e[2] for e in left)
        if q > 0:
            out[item] = q
    if unmatched:
        log.info("%s: %d receipts without a transfer in the period (sent earlier)", outlet, unmatched)
    return out


def sorted_pairs(d):
    return [[k, int(v) if float(v).is_integer() else round(v, 2)] for k, v in sorted(d.items(), key=lambda kv: kv[0].lower())]


def gx(method, url, hw, what, **kw):
    """Graph call with retries (busy workbook, throttling, network). Every call here can safely be repeated."""
    kw.setdefault("timeout", 300); last = ""
    for i in range(6):
        try:
            r = requests.request(method, url, headers=hw, **kw)
            if r.status_code < 400:
                return r.json() if r.content else {}
            last = f"({r.status_code}): {r.text[:300]}"
            if r.status_code not in (409, 423, 429, 500, 502, 503, 504):
                break
            wait = min(int(r.headers.get("Retry-After") or 0) or 5 * 2 ** i, 90)
        except (requests.ConnectionError, requests.Timeout) as e:
            last, wait = f": {type(e).__name__}", 5 * 2 ** i
        time.sleep(wait)
    raise RuntimeError(f"{what} failed {last}")


def col(n):
    """1 -> A, 27 -> AA"""
    t = ""
    while n:
        n, k = divmod(n - 1, 26); t = chr(65 + k) + t
    return t


MM, CP, DS, IT = "DATA_MIN_MAX", "DATA_CONSO_PICKING", "DATA_SUMMARY & SNAP SHOT", "INDENT TODAY"
# The manual indent filter (Sasikumar's sheet of 23.12.26): the 7 clinics only (no Warehouse, no Vow-Coim),
# these statuses, and QTY < 0. Required qty in the picking summary = the same lines.
LOW = ("Critical Low Stock", "Out of Stock", "At Minimum", "Replenishment Due", "Monitor")
CLINICS = ("Ady", "Anna", "Neela", "Vela", "Coim", "Madu", "Vala")
NOT_INDENTED = ("Warehouse", "Vow-Coim")
CP_LAST = 6000
# Other Gofrugal names of an item, as added in the manual sheet: (Item Name-1, other name, column it goes in)
ALIASES = [("CARDIO STRENGTH 60`S", "VETINA CARDIO SUPPORT ADVANCE 10S TAB", "Item Name-3"),
           ("TOXO-MOX DS", "BEETAPET DRY SYRUP 30ML", "Item Name-4")]


class Book:
    def __init__(self, base, hw):
        self.base, self.hw = base, hw

    def url(self, ws, addr):
        return f"{self.base}/worksheets/{quote(ws)}/range(address='{addr}')"

    def get(self, ws, addr, what="values"):
        return gx("GET", self.url(ws, addr) + f"?$select={what}", self.hw, f"reading {ws} {addr}")[what]

    def put(self, ws, addr, **body):
        gx("PATCH", self.url(ws, addr), self.hw, f"writing {ws} {addr}", json=body)

    def calc(self):
        gx("POST", f"{self.base}/application/calculate", self.hw, "recalculation", json={"calculationType": "Full"})


def is_low(status, qty, unit):
    return isinstance(qty, (int, float)) and qty < 0 and str(unit).strip() in CLINICS and any(str(status).endswith(x) for x in LOW)


def add_aliases(b):
    """Other names of an item (DATA_PROCESSING drives the totals, DATA_MIN_MAX shows the names). Written only if missing."""
    for ws, hr in (("DATA_PROCESSING", 2), (MM, 4)):
        vals = b.get(ws, f"A{hr}:P1500")
        head = [str(x).strip() for x in vals[0]]
        c1 = head.index("Item Name-1"); slots = [head.index(f"Item Name-{k}") for k in range(1, 7)]
        for item, other, slot in ALIASES:
            row = next((i for i, r in enumerate(vals) if i and str(r[c1]).strip() == item), None)
            if row is None:
                log.warning("%s: %s not found - other name not added", ws, item); continue
            r = vals[row]
            if any(str(r[c]).strip().lower() == other.lower() for c in slots):
                continue
            empty = lambda c: str(r[c]).strip() in ("", "0")
            c = head.index(slot) if empty(head.index(slot)) else next((c for c in slots if empty(c)), None)
            if c is None:
                log.warning("%s: no free name column for %s", ws, item); continue
            b.put(ws, f"{col(c + 1)}{hr + row}", values=[[other]]); log.info("added other name %s -> %s (%s)", other, item, ws)


def repair(b):
    """Put the known weak formulas right. Columns are found by their headers, only wrong cells are written."""
    mm = b.get(MM, "A1:DZ1500")
    head, first = mm[3], mm[4]
    c_item, c_cat = head.index("Item Name-1"), head.index("Cat")
    last = max(i for i, r in enumerate(mm) if i >= 4 and str(r[c_item]).strip()) + 1
    vow, wh = first.index("Vow-Coim"), first.index("Warehouse")
    if head[vow + 1] != "TOTAL" or head[wh + 1] != "TOTAL" or head[vow + 2] != "Switch Condition":
        raise RuntimeError("DATA_MIN_MAX layout changed - formulas not touched")
    # 1. Vow-Coim status: same rule as every other unit (it pointed one column to the left)
    mx, md, mn, t, st = (col(vow + 1 + k) for k in (-3, -2, -1, 1, 2))
    want = [[f'=SWITCH(TRUE(),AND({mx}{r}=0,{md}{r}=0,{mn}{r}=0,{t}{r}=0),"\u26aa Inactive",AND({mx}{r}=0,{md}{r}=0,{mn}{r}=0,{t}{r}>0),'
             f'"\u26aa Thresholds Not Defined",{t}{r}=0,"\U0001f534 Out of Stock",{t}{r}<{mn}{r},"\U0001f534 Critical Low Stock",{t}{r}={mn}{r},'
             f'"\U0001f7e0 At Minimum",AND({t}{r}>{mn}{r},{t}{r}<{md}{r}),"\U0001f7e1 Replenishment Due",{t}{r}={md}{r},"\U0001f7e2 Monitor",'
             f'AND({t}{r}>{md}{r},{t}{r}<{mx}{r}),"\U0001f7e2 Healthy",{t}{r}={mx}{r},"\U0001f535 Fully Stocked",{t}{r}>{mx}{r},"\U0001f7e3 Overstocked","Review")']
            for r in range(5, last + 1)]
    fix(b, MM, f"{st}5:{st}{last}", want, "Vow-Coim status")
    # 2. picking summary K:O - every item of DATA_MIN_MAX once, need = the indent lines (clinics), stock of the Warehouse
    if [str(x).strip() for x in b.get(CP, "H13:O13")[0]] != ["QTY", "", "", "ITEM NAME", "CAT", "REQUIRED QTY", "WAREHOUSE QTY", "Fil"]:
        raise RuntimeError("DATA_CONSO_PICKING layout changed - formulas not touched")
    items = {}
    for r in mm[4:last]:
        if str(r[c_item]).strip():
            items.setdefault(r[c_item], r[c_cat])
    ci, cw = col(c_item + 1), col(wh + 2)
    st_list = "{" + ",".join(f'"*{x}"' for x in LOW) + "}"   # statuses start with a coloured dot
    rq = (f'=-SUM(SUMIFS($H$14:$H${CP_LAST},$C$14:$C${CP_LAST},K@ROW@,' + "".join(f'$F$14:$F${CP_LAST},"<>{u}",' for u in NOT_INDENTED) +
          f'$H$14:$H${CP_LAST},"<0",$G$14:$G${CP_LAST},{st_list}))')
    want = [[k, c, rq.replace("@ROW@", str(r)),
             f"=IFERROR(INDEX({MM}!${cw}$5:${cw}${last},MATCH(K{r},{MM}!${ci}$5:${ci}${last},0)),0)",
             f"=IF(N{r}>=M{r},UNICHAR(10004),UNICHAR(10008))"] for r, (k, c) in enumerate(items.items(), 14)]
    end = max(13 + len(want), 700)
    want += [[""] * 5 for _ in range(end - 13 - len(want))]
    fix(b, CP, f"K14:O{end}", want, "picking summary")
    # 3. dashboard labels: this row / column counts Valasaravakkam
    for a in ("B14", "I19"):
        if b.get(DS, a)[0][0] == "Vow-Chennai":
            b.put(DS, a, values=[["Vala"]]); log.info("repaired label %s", a)
    # 4. live indent tab
    names = [w["name"] for w in gx("GET", f"{b.base}/worksheets?$select=name", b.hw, "sheet list")["value"]]
    if IT not in names:
        gx("POST", f"{b.base}/worksheets/add", b.hw, "adding INDENT TODAY", json={"name": IT})
        b.put(IT, "A1:A2", values=[["INDENT TODAY"], [""]])
        b.put(IT, "A4:G4", values=[["COMP", "ITEM", "VED", "CATEGORY", "UNIT", "STATUS", "QTY"]])
        b.put(IT, "J4:N4", values=[["ITEM", "CATEGORY", "REQUIRED QTY (INDENT)", "WAREHOUSE QTY", "ENOUGH?"]])
        for a in ("A1", "A4:G4", "J4:N4"):
            gx("PATCH", b.url(IT, a) + "/format/font", b.hw, "format", json={"bold": True})
        for a, w in (("A:A", 210), ("B:B", 260), ("C:E", 80), ("F:F", 150), ("G:G", 50), ("J:J", 260), ("K:N", 110)):
            gx("PATCH", b.url(IT, a) + "/format", b.hw, "format", json={"columnWidth": w})
    if b.get(IT, "L4")[0][0] != "REQUIRED QTY (INDENT)":
        b.put(IT, "L4", values=[["REQUIRED QTY (INDENT)"]])
    p = f"{CP}!"
    labels =[str(r[0]) for r in b.get(CP, "A1:A9")]
    cells = [next((k + 1 for k, v in enumerate(labels) if v.endswith(x)), None) for x in LOW]
    if None in cells:
        raise RuntimeError("DATA_CONSO_PICKING A1:A9 status list changed - indent formula not touched")
    low = "+".join(f"({p}G14:G{CP_LAST}={p}$A${r})" for r in cells)
    units = "*".join(f'({p}F14:F{CP_LAST}<>"{u}")' for u in NOT_INDENTED)
    fix(b, IT, "A5", [[f'=IFERROR(FILTER({p}B14:H{CP_LAST},({p}H14:H{CP_LAST}<0)*{units}*({low})),"No indent")']], "indent list")
    fix(b, IT, "J5", [[f'=IFERROR(FILTER({p}K14:O{end},{p}M14:M{end}>0),"Nothing required")']], "indent summary")


def fix(b, ws, addr, want, name):
    now = b.get(ws, addr, "formulas")
    bad = sum(str(x) != str(y) for r, w in zip(now, want) for x, y in zip(r, w))
    if bad:
        b.put(ws, addr, formulas=want); log.info("repaired %s: %d cells", name, bad)


def refresh_filter(b):
    """Hide / show rows on DATA_CONSO_PICKING like the manual filter. Old hidden rows never moved with the data."""
    vals = b.get(CP, f"B14:H{CP_LAST}")
    show = [is_low(r[5], r[6], r[4]) for r in vals]
    b.put(CP, f"A14:A{CP_LAST}", rowHidden=True)
    i = 0
    while i < len(show):
        if show[i]:
            j = i
            while j + 1 < len(show) and show[j + 1]:
                j += 1
            b.put(CP, f"A{14 + i}:A{14 + j}", rowHidden=False); i = j
        i += 1
    log.info("indent filter refreshed: %d lines", sum(show))
    return vals


def verify(b, grid):
    """Read everything back and calculate it again here. Returns the list of problems."""
    bad = []
    back = []
    for i in range(0, len(grid), 500):
        a, z = FIRST_ROW + i, FIRST_ROW + min(i + 500, len(grid)) - 1
        back += b.get("DATA_PASTE", f"A{a}:AJ{z}")
    n = sum(str(x) != str(y) for r, w in zip(back, grid) for x, y in zip(r, w))
    if n:
        bad.append(f"DATA_PASTE: {n} cells differ from Gofrugal")
    paste = [{} for _ in range(18)]
    for r in back:
        for k in range(18):
            if r[2 * k] != "":
                paste[k].setdefault(str(r[2 * k]).lower(), num(r[2 * k + 1]))
    mm = b.get(MM, "A4:DZ1500"); head = mm[0]; mm = [r for r in mm[1:] if str(r[2]).strip()]
    first = mm[0]; units = ["Ady", "Anna", "Neela", "Vela", "Coim", "Madu", "Vala", "Vow-Coim", "Warehouse"]
    pr = [r for r in b.get("DATA_PROCESSING", "A3:P1500") if str(r[5]).strip() not in ("", "0")]
    tot = {}
    for r in pr:
        for u in range(9):
            q = sum(paste[2 * u].get(str(x).lower(), 0) + (paste[2 * u + 1].get(str(x).lower(), 0) if u < 8 else 0)
                    for x in r[5:11] if str(x) not in ("", "0"))
            tot.setdefault((str(r[5]).strip().lower(), u), set()).add(int(q / (num(r[15]) or 1) + 0.5))
    need, stock, nt, ns = defaultdict(float), {}, 0, 0
    cols = {}
    for name in units:   # limits = the last "10 Days Max / Med / Min" before the unit name
        c = first.index(name); m = max(i for i in range(c) if head[i] == "10 Days Max"); cols[name] = (m, m + 1, m + 2, c + 1, c + 2, head.index("CS-MAX", c))
    for r in mm:
        for u, name in enumerate(units):
            mx, md, mn, t, st, q = (r[c] for c in cols[name])
            nt += t not in tot.get((str(r[2]).strip().lower(), u), {None}) or q != t - mx
            e = ("Inactive" if t == 0 else "Thresholds Not Defined") if mx == md == mn == 0 else "Out of Stock" if t == 0 else \
                "Critical Low Stock" if t < mn else "At Minimum" if t == mn else "Replenishment Due" if t < md else "Monitor" if t == md else \
                "Healthy" if t < mx else "Fully Stocked" if t == mx else "Overstocked"
            ns += not str(st).endswith(e)
            if name == "Warehouse":
                stock.setdefault(r[2], t)
            elif name in CLINICS and e in LOW and t < mx:   # the indent lines, as the picking summary adds them
                need[r[2]] += mx - t
    if nt:
        bad.append(f"stock totals / quantities: {nt} differ")
    if ns:
        bad.append(f"stock status: {ns} differ")
    pick = [r for r in b.get(CP, "K14:O1000") if str(r[0]).strip()]
    np_ = sum(r[2] != need.get(r[0], 0) or r[3] != stock.get(r[0]) or (r[4] == "\u2714") != (r[3] >= r[2]) for r in pick)
    if np_ or len(pick) != len(stock):
        bad.append(f"picking summary: {np_} rows differ, {len(pick)} of {len(stock)} items")
    lines = [r for r in b.get(CP, f"B14:H{CP_LAST}") if is_low(r[5], r[6], r[4])]
    tab = [r for r in b.get(IT, f"A5:G{CP_LAST}") if str(r[1]).strip()]
    if tab != lines:
        k = next((i for i, (x, y) in enumerate(zip(tab, lines)) if x != y), min(len(tab), len(lines)))
        diff = [(c, (tab[k][c] if k < len(tab) else None), (lines[k][c] if k < len(lines) else None)) for c in range(7)
                if k >= len(tab) or k >= len(lines) or tab[k][c] != lines[k][c]]
        log.warning("INDENT TODAY first difference at line %d, columns (column, tab, expected): %s", k + 1,
                    [(c, type(x).__name__, type(y).__name__) if c != 6 else (c, x, y) for c, x, y in diff])
        bad.append(f"INDENT TODAY: {len(tab)} lines, expected {len(lines)}")
    tab2 = [r for r in b.get(IT, "J5:N1000") if str(r[1]).strip()]
    if tab2 != [r for r in pick if r[2] > 0]:
        bad.append("INDENT TODAY summary differs")
    log.info("verified: %d items x 9 units, picking summary %d items, %d needed, %d fully covered by the warehouse, indent lines %d %s",
             len(mm), len(pick), len(tab2), sum(r[3] >= r[2] for r in tab2), len(lines),
             dict((u, sum(r[4] == u for r in lines)) for u in units))
    return bad


def main():
    wait_until(os.environ.get("WAIT_UNTIL", ""))
    now = dt.datetime.now(IST); today = now.date()
    dry = os.environ.get("DRY", "").lower() in ("1", "true", "yes")
    h0 = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive0 = vs.sp_drive(h0, STORE_SITE, "Documents")
    marker = f"{STORE_FOLDER}/_done/{today:%Y-%m-%d}.txt"
    if not dry and os.environ.get("FORCE", "").lower() not in ("1", "true") and \
            requests.get(f"{vs.GRAPH}/drives/{drive0['id']}/root:/{quote(marker)}", headers=h0, timeout=60).status_code == 200:
        log.info("already done today - nothing to do"); return
    s = G.Session(); s.login()
    log.info("downloading 3434 (as on %s, %s IST)", today, now.strftime("%H:%M"))
    stock_txt = s.export_csv((3434, "Current Stock (As On Date)"), today, today)
    first = today - dt.timedelta(days=int(os.environ.get("WH_TRANSIT_DAYS", "10")))   # transfers older than this are taken as received
    to_txt = s.export_csv((30000005, "Transfer Out - Item Wise"), first, today)
    ti_txt = s.export_csv((30000004, "Transfer In - Item Wise"), first, today)
    stock, to_rows, ti_rows = table(stock_txt), table(to_txt), table(ti_txt)
    log.info("3434 lines %d, transfer out lines %d, transfer in lines %d", len(stock), len(to_rows), len(ti_rows))
    if len(stock) < 1000:
        raise RuntimeError("3434 looks incomplete - not updating the sheet")

    closing = defaultdict(lambda: defaultdict(float))
    for r in stock:
        closing[r.get("OUTLET NAME", "").strip()][r.get("Item Name", "").strip()] += num(r.get("Closing Qty"))
    used_outlets = {o for _, o in UNITS} | {WAREHOUSE}
    log.info("outlets not in the sheet (items in stock, transfers in the period): %s",
             {o: (sum(v > 0 for v in d.values()), sum(r.get("Branch (Received To)") == o for r in to_rows)) for o, d in closing.items() if o not in used_outlets})
    cols, counts = [], []
    for label, outlet in UNITS:
        cl = sorted_pairs({k: v for k, v in closing.get(outlet, {}).items() if v > 0}) if outlet else []
        it = sorted_pairs(pending_transfers(to_rows, ti_rows, outlet)) if outlet else []
        log.info("%-8s closing items %4d, in transit items %3d", label, len(cl), len(it))
        if outlet:
            counts += [len(cl), len(it)]
        cols += [cl, it]
    wh = sorted_pairs({k: v for k, v in closing.get(WAREHOUSE, {}).items() if v > 0})
    log.info("Madhavaram (Warehouse) closing items %d", len(wh)); cols.append(wh)
    n = max(len(c) for c in cols)
    grid = [[""] * 36 for _ in range(n)]
    for ci, c in enumerate(cols):
        for ri, (item, q) in enumerate(c):
            grid[ri][ci * 2], grid[ri][ci * 2 + 1] = item, q

    # ---- SharePoint: raw files
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h, STORE_SITE, "Documents"); folder = f"{STORE_FOLDER}/{today:%Y-%m-%d}"
    vs.sp_ensure_folder(h, drive["id"], folder)
    links = {}
    for name, txt in ((f"3434 Current Stock {today:%d-%m-%Y} {now:%H%M}.csv", stock_txt),
                      (f"30000005 Transfer Out {first:%d-%m} to {today:%d-%m-%Y}.csv", to_txt),
                      (f"30000004 Transfer In {first:%d-%m} to {today:%d-%m-%Y}.csv", ti_txt)):
        p = OUT / name; p.write_text(txt)
        links[name] = vs.sp_put_file(h, drive["id"], p, f"{folder}/{name}").get("webUrl", "")
    log.info("raw files stored in SharePoint: %s", folder)

    # ---- workbook DATA_PASTE (Excel on the web API; other sheets untouched)
    enc = "u!" + base64.urlsafe_b64encode(WB_URL.encode()).decode().rstrip("=")
    it = requests.get(f"{vs.GRAPH}/shares/{enc}/driveItem", headers=h, timeout=60); it.raise_for_status(); it = it.json()
    if dry:   # test: update a COPY in the store folder, not the master
        cname = f"TEST COPY {now:%d-%m %H%M} - {it['name']}"
        r = requests.post(f"{vs.GRAPH}/drives/{it['parentReference']['driveId']}/items/{it['id']}/copy", headers=h,
                          json={"parentReference": {"driveId": drive["id"], "path": f"/drive/root:/{folder}"}, "name": cname}, timeout=60)
        r.raise_for_status()
        for _ in range(60):
            time.sleep(5)
            c = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(folder + '/' + cname)}", headers=h, timeout=60)
            if c.status_code == 200:
                it = c.json(); break
        else:
            raise RuntimeError("test copy not ready")
        log.info("DRY: updating a test copy in %s", folder)
    base = f"{vs.GRAPH}/drives/{it['parentReference']['driveId']}/items/{it['id']}/workbook"
    sess = requests.post(f"{base}/createSession", headers=h, json={"persistChanges": True}, timeout=120); sess.raise_for_status()
    hw = dict(h, **{"workbook-session-id": sess.json()["id"], "Content-Type": "application/json"})
    used = requests.get(f"{base}/worksheets/DATA_PASTE/usedRange(valuesOnly=true)?$select=rowCount", headers=hw, timeout=120).json()
    last = max(int(used.get("rowCount") or 0), n + FIRST_ROW) + 5
    b = Book(base, hw)
    grid += [[""] * 36 for _ in range(last - FIRST_ROW + 1 - n)]   # blanks over old rows: the sheet is never empty in between
    for i in range(0, len(grid), 400):
        part = grid[i:i + 400]
        b.put("DATA_PASTE", f"A{FIRST_ROW + i}:AJ{FIRST_ROW + i + len(part) - 1}", values=part)
    add_aliases(b); repair(b); b.calc(); refresh_filter(b)
    b.put(IT, "A2", values=[[f"Stock as on {today:%d-%m-%Y} {now:%H:%M} IST"]])
    problems = verify(b, grid)
    if problems:   # once more after a fresh calculation, then stop: no history row, no done marker
        log.warning("check: %s - calculating again", "; ".join(problems)); time.sleep(20)
        b.calc(); refresh_filter(b); problems = verify(b, grid)
    if problems:
        raise RuntimeError("Sheet check failed: " + "; ".join(problems))
    # ---- Upload History: one row per DATA_PASTE update (header written once)
    HIST = "Upload History"
    hdr = ["Upload date & time (IST)", "Stock as on", "Source", "Rows pasted"] + \
          [f"{l} {k}" for l, o in UNITS if o for k in ("closing items", "in-transit items")] + \
          ["Madhavaram closing items", "Updated by", "Run"]
    row = [now.strftime("%d-%m-%Y %H:%M"), f"{today:%d-%m-%Y} {now:%H:%M}", "Gofrugal 3434 + 30000005/30000004", n] + counts + \
          [len(wh), "GitHub automation" + (" (test copy)" if dry else ""), os.environ.get("GITHUB_RUN_ID", "")]
    u = requests.get(f"{base}/worksheets/{quote(HIST)}/usedRange(valuesOnly=true)?$select=rowCount,values", headers=hw, timeout=120)
    if u.status_code < 400:
        uj = u.json(); vals = uj.get("values") or [[]]
        empty = all(str(x).strip() == "" for r_ in vals for x in r_)
        nxt = 1 if empty else int(uj.get("rowCount") or 0) + 1
        col_end = chr(ord("A") + len(hdr) - 1)
        if empty:
            requests.patch(f"{base}/worksheets/{quote(HIST)}/range(address='A1:{col_end}1')", headers=hw, json={"values": [hdr]}, timeout=120)
            requests.patch(f"{base}/worksheets/{quote(HIST)}/range(address='A1:{col_end}1')/format/font", headers=hw, json={"bold": True}, timeout=60)
            nxt = 2
        r = requests.patch(f"{base}/worksheets/{quote(HIST)}/range(address='A{nxt}:{col_end}{nxt}')", headers=hw, json={"values": [row]}, timeout=120)
        log.info("Upload History row %d written (%s)", nxt, r.status_code)
    else:
        log.warning("sheet '%s' not found - history not written", HIST)
    for wsn in ("DATA_PROCESSING", "DATA_MIN_MAX", "DATA_CONSO_PICKING", "INDENT TODAY", "DATA_SUMMARY & SNAP SHOT"):   # sanity: formula errors after the update (log only)
        v = requests.get(f"{base}/worksheets/{quote(wsn)}/usedRange(valuesOnly=true)?$select=values", headers=hw, timeout=300)
        if v.status_code < 400:
            vals = v.json().get("values", [])
            errs = sum(1 for row in vals for x in row if isinstance(x, str) and x.startswith("#"))
            log.info("check %s: %d rows, %d error cells", wsn, len(vals), errs)
    requests.post(f"{base}/closeSession", headers=hw, timeout=60)
    log.info("DATA_PASTE updated: %d rows", n)
    wb_link = it.get("webUrl", WB_URL)

    # ---- done marker (the notification is a Claude push, sent by a Claude scheduled task that checks this run)
    if dry:
        log.info("DRY: no done-marker"); return
    mk = OUT / "done.txt"; mk.write_text(f"{now.isoformat()} rows={n}")
    vs.sp_ensure_folder(h, drive["id"], f"{STORE_FOLDER}/_done"); vs.sp_put_file(h, drive["id"], mk, marker)
    log.info("WAREHOUSE SHEET UPDATED %s %s IST - %d rows", today, now.strftime("%H:%M"), n)

if __name__ == "__main__":
    main()
