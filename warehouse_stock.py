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
  4. A "done" marker is written; a Claude scheduled task (about 9:15 AM) pushes a notification to the phone.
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
    r = requests.post(f"{base}/worksheets/DATA_PASTE/range(address='A{FIRST_ROW}:AJ{last}')/clear", headers=hw, json={"applyTo": "Contents"}, timeout=300)
    r.raise_for_status()
    for i in range(0, n, 400):
        part = grid[i:i + 400]
        a, b = FIRST_ROW + i, FIRST_ROW + i + len(part) - 1
        r = requests.patch(f"{base}/worksheets/DATA_PASTE/range(address='A{a}:AJ{b}')", headers=hw, json={"values": part}, timeout=300)
        if r.status_code >= 400:
            raise RuntimeError(f"writing DATA_PASTE rows {a}-{b} failed ({r.status_code}): {r.text[:300]}")
    requests.post(f"{base}/application/calculate", headers=hw, json={"calculationType": "Full"}, timeout=300)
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
    for wsn in ("DATA_PROCESSING", "DATA_SUMMARY & SNAP SHOT"):   # sanity: formula errors after the update (log only)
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
