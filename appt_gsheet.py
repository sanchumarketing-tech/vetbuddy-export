#!/usr/bin/env python3
"""
Appointment Status: Google Sheet live copy (10 Dec 2026).

After the routine updates "Appointment Status.xlsx" (sanchureports OneDrive -> Sanchu Reports) - the morning
run (yesterday -> Sheet1) and the 1 PM run (today -> "Next day") - this rewrites the Google Sheet copy
"Appointment Status (Live)" from the saved file: tab "Sheet1" and tab "Next day" (the OLD DUMP sheet is not copied).

The formula columns (Sheet1: T Created Date, U Date; Next day: T Appt date) are sent as worked-out dates,
not formulas, so the copy shows the right day whatever the Google Sheet's locale is.

Apps Script web app gsheet/master_2026/Code.gs, target 'appt' (same URL / token as the VetBuddy master copy).
Env: as vetbuddy_appointments_export.py, plus GSHEET_MASTER_URL / GSHEET_MASTER_TOKEN.
Logs counts only.
"""
import os
import sys
import time
import zipfile
from pathlib import Path

import requests

import master_sheet as ms
import vetbuddy_appointments_export as ap
import vetbuddy_sales_export as vb

log = ap.log
GS_URL = os.environ.get("GSHEET_MASTER_URL", "")
GS_TOKEN = os.environ.get("GSHEET_MASTER_TOKEN", "")
CHUNK = 3000
TABS = [  # (sheet in the master, tab in the Google Sheet, {column: how to work it out})
    (ap.APPT_SHEET, "Sheet1", {"T": "created", "U": "appt"}),
    (ap.APPT_TODAY_SHEET, "Next day", {"T": "appt"}),
]


def gs_call(payload):
    payload = dict(payload, token=GS_TOKEN, target="appt")
    for attempt in range(1, 4):
        try:
            r = requests.post(GS_URL, json=payload, timeout=330)
            j = r.json()
            if j.get("ok"):
                return j
            raise RuntimeError(j.get("error") or r.text[:300])
        except Exception as e:  # noqa: BLE001
            if attempt == 3:
                raise
            log.warning("Google Sheet call %s failed (try %d/3): %s", payload.get("action"), attempt, str(e)[:200])
            time.sleep(20)


def gs_cell(v):
    if isinstance(v, str):
        s = v.strip()
        if s and (s[0] in "=+-@'" or s.replace(".", "").replace(",", "").replace("/", "").replace(":", "")
                  .replace("-", "").replace(" ", "").isdigit()):
            return "'" + s          # keep as text (phone numbers, ids)
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def read_tab(z, ss, sheet, calc):
    part, _ = ap._sheet_part(z, sheet)
    header, rows, ncols = None, [], 0
    for kind, row in ms.stream_sheet(z, part):
        if kind != "row":
            continue
        if header is None:
            vals = [ms.cell_value(row, ms.col_letter(i), ss) for i in range(40)]
            while vals and vals[-1] in (None, ""):
                vals.pop()
            header, ncols = ["" if v is None else str(v) for v in vals], len(vals)
            continue
        if ap._is_blank(row):
            continue
        vals = [ms.cell_value(row, ms.col_letter(i), ss) for i in range(ncols)]
        if all(v in (None, "") for v in vals[:19]):
            continue
        for col, how in calc.items():
            i = ms._col_index(col)
            if i >= ncols:
                continue
            d = None
            if how == "appt":
                ad = ap.appt_date(vals[2])
                d = ap.serial_of(ad) if ad else None
            elif how == "created":
                b = vals[1]
                if isinstance(b, float):
                    d = int(b)
            vals[i] = d if d is not None else (vals[i] if isinstance(vals[i], float) else None)
        rows.append([gs_cell(v) for v in vals])
    return header, rows


def formats(header, rows, calc):
    out = []
    for i, h in enumerate(header):
        col = ms.col_letter(i)
        f = ""
        if col in calc:
            f = "dd-mm-yyyy"
        elif any(k in h.lower() for k in ("time", "date")):
            sample = [r[i] for r in rows[-2000:] if i < len(r) and isinstance(r[i], (int, float))]
            if sample and all(20000 < x < 80000 for x in sample):
                f = "dd-mm-yyyy hh:mm" if any(isinstance(x, float) and not float(x).is_integer() for x in sample) \
                    else "dd-mm-yyyy"
        out.append(f)
    return out


def push(path: Path):
    z = zipfile.ZipFile(path)
    ss = ms.shared_strings(z)
    for sheet, tab, calc in TABS:
        t0 = time.time()
        try:
            header, rows = read_tab(z, ss, sheet, calc)
        except RuntimeError as e:
            log.warning("Appointment copy: sheet '%s' skipped (%s)", sheet, str(e)[:150])
            continue
        n = len(header)
        rows = [(r + [None] * n)[:n] for r in rows]
        note = f"Sanchu Reports / Appointment Status.xlsx - sheet {sheet} (updated by the daily routine)"
        gs_call({"action": "begin", "tab": tab, "rows": len(rows), "cols": n, "header": header, "note": note})
        for s in range(0, len(rows), CHUNK):
            gs_call({"action": "rows", "tab": tab, "start": s, "data": rows[s:s + CHUNK]})
        gs_call({"action": "end", "tab": tab, "rows": len(rows), "cols": n, "note": note})
        gs_call({"action": "formats", "tab": tab, "formats": formats(header, rows, calc)})
        log.info("Appointment copy: tab '%s' %d rows x %d columns in %.0f s", tab, len(rows), n, time.time() - t0)
    z.close()


def main() -> int:
    if not (GS_URL and GS_TOKEN):
        log.info("Appointment Google Sheet copy skipped (GSHEET_MASTER_URL / GSHEET_MASTER_TOKEN not set)")
        return 0
    # safety: an older web app (without the 'appt' target) would write into the VetBuddy master copy instead
    try:
        j = requests.post(GS_URL, json={"token": GS_TOKEN, "target": "appt", "action": "appt_ping"}, timeout=120).json()
    except Exception as e:  # noqa: BLE001
        j = {"error": str(e)[:150]}
    if not j.get("appt"):
        log.warning("Appointment Google Sheet copy skipped: the web app is not updated for it yet (%s)", j.get("error", ""))
        return 0
    h = ap.graph_headers()
    drive = vb.sp_drive(h, ap.APPT_SITE_URL, ap.APPT_LIBRARY)
    work = vb.OUTPUT_DIR / "_appt_copy"
    src = work / "appt_master.xlsx"
    ap.download_master(h, drive, src)
    try:
        push(src)
    finally:
        src.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
