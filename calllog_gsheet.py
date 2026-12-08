#!/usr/bin/env python3
"""
Backend Call Log: monthly master files + Google Sheet copy of the last 3 months (8 Dec 2026).

* "Backend Call Log Report.xlsx" reached Excel's row limit (1,045,908 of 1,048,576 rows, last day 5 Dec 2026).
  From 6 Dec 2026 the calls go to "Backend Call Log Report 2.xlsx" (same folder), made from the old file:
  same header row, same column formats and drag-down formulas; the old file is left as it is.
  (SP_CALLLOG_MONTHLY_PATH may hold {month} = YYYY-MM for one file per month; now it is one fixed file.)
* Google Sheet copy (Apps Script web app gsheet/master_2026/Code.gs, target 'calllog'):
  after each day is added to the master, that day's rows (as Excel stores them) replace the day at the bottom
  of the sheet and rows older than 3 months are removed from the top. --rebuild fills it from scratch.

Env: as corefactor_from_db.py, plus
  SP_CALLLOG_MONTHLY_PATH   e.g. "Sanchu Reports/Backend Call Log Report {month}.xlsx"  ({month} = YYYY-MM)
  SP_CALLLOG_MASTER_PATH    the old (full) file - holds everything before the first monthly file
  GSHEET_MASTER_URL / GSHEET_MASTER_TOKEN   the Apps Script web app (shared with the VetBuddy master copy)
  GSHEET_CALLLOG_MONTHS     months kept in the Google Sheet (default 3: this month and the 2 before)
"""
import argparse
import io
import os
import sys
import time
from datetime import date, datetime, timedelta

import requests

import corefactor_calllogs_export as cf
import graph_excel as gx

log = cf.log
GS_URL = os.environ.get("GSHEET_MASTER_URL", "")
GS_TOKEN = os.environ.get("GSHEET_MASTER_TOKEN", "")
MONTHS = int(os.environ.get("GSHEET_CALLLOG_MONTHS") or 3)
FIRST_MONTHLY = date(2026, 12, 6)          # first day in the new file (the old one ends on 5 Dec 2026)
CHUNK = 4000


# ---------------------------------------------------------------- monthly files
def monthly_template():
    return (os.environ.get("SP_CALLLOG_MONTHLY_PATH") or "").strip()


def month_path(day):
    t = monthly_template()
    if not t or day < FIRST_MONTHLY:
        return None
    return t.replace("{month}", day.strftime("%Y-%m"))


def old_path():
    return cf.env("SP_CALLLOG_MASTER_PATH", "Sanchu Reports/Backend Call Log Report.xlsx")


def exists(sp, path):
    r = requests.get(sp._item(path), headers=sp.h, timeout=60)
    return r.status_code == 200


def prev_path(sp, day):
    """The newest earlier master: the new file itself once it exists, else last month's file, ..., or the old file."""
    p = month_path(day)
    if p and "{month}" not in monthly_template() and exists(sp, p):
        return p
    d = date(day.year, day.month, 1)
    while d > FIRST_MONTHLY:
        d = date(d.year - (d.month == 1), 12 if d.month == 1 else d.month - 1, 1)
        p = month_path(d)
        if p and exists(sp, p):
            return p
    return old_path()


def ensure_month_file(sp, day, report):
    """Path of the day's monthly file (made if missing) and the template to use while it is empty."""
    path = month_path(day)
    src = prev_path(sp, day)
    g = gx.GraphSheet(sp, src, sheet=report.get("SHEET"), header_row=report.get("HEADER_ROW") or 1)
    try:
        template = g.bottom()
        header = g.header_values()
        sheet_name = g.ws
    finally:
        g.close()
    if not exists(sp, path):
        import openpyxl
        from openpyxl.styles import Font
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet_name
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
        ws.freeze_panes = "A2"
        buf = io.BytesIO()
        wb.save(buf)
        sp.upload(path, buf.getvalue())
        log.info("New monthly master made: %s (header and formats from %s)", path, src)
    return path, template


# ---------------------------------------------------------------- Google Sheet
def gs_ready():
    return bool(GS_URL and GS_TOKEN)


def gs_call(payload):
    payload = dict(payload, token=GS_TOKEN, target="calllog")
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
            return "'" + s          # keep as text (phone numbers, ids) - Sheets would turn it into a number/date
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def serial(d):
    return (d - date(1899, 12, 30)).days


def cutoff_day(today):
    d = date(today.year, today.month, 1)
    for _ in range(MONTHS - 1):
        d = date(d.year - (d.month == 1), 12 if d.month == 1 else d.month - 1, 1)
    return d


def date_col(g, report):
    # "Call Date" (the call's own date and time). The drag-down "Date" column is not used: its formula reads
    # the day and month the wrong way round for days 1-12 (5 Dec 2026 shows as 12 May 2026).
    return g.col(report.get("FALLBACK_DATE_COLUMN")) or g.col(report.get("DATE_COLUMN"))


def push_day(g, report, day, first, last):
    """After the day was written to the master (rows first..last of GraphSheet g): same rows to the Google Sheet."""
    if not gs_ready():
        log.info("Google Sheet copy skipped (GSHEET_MASTER_URL / GSHEET_MASTER_TOKEN not set)")
        return
    try:
        t0 = time.time()
        rows = [[gs_cell(v) for v in r] for r in g.read_rows(first, last)] if last >= first else []
        dc = date_col(g, report)
        gs_call({"action": "replace_day", "dateCol": dc, "day": serial(day), "data": rows})
        cut = cutoff_day(date.today())
        j = gs_call({"action": "roll", "dateCol": dc, "cutoff": serial(cut)})
        gs_call({"action": "formats", "formats": g.bottom()[1]})
        log.info("Google Sheet copy: %d rows for %s, %d old rows removed (before %s) in %.0f s",
                 len(rows), day, j.get("removed", 0), cut, time.time() - t0)
    except Exception as e:  # noqa: BLE001
        log.warning("Google Sheet copy NOT updated: %s", str(e)[:300])


def rebuild(report):
    """Fill the Google Sheet from scratch: the last MONTHS months from the old file and the monthly files."""
    sp = cf.SharePoint.from_env(f"{report.prefix}_SITE_URL", f"{report.prefix}_LIBRARY")
    cut = cutoff_day(date.today())
    sources = []                                          # (path, from_day, to_day_exclusive)
    if cut < FIRST_MONTHLY:
        sources.append((old_path(), cut, FIRST_MONTHLY))
    if "{month}" not in monthly_template():
        p = month_path(FIRST_MONTHLY)
        if p and exists(sp, p):
            sources.append((p, max(cut, FIRST_MONTHLY), date(2100, 1, 1)))
    else:
        d = max(cut, FIRST_MONTHLY)
        while d <= date.today():
            p = month_path(d)
            if p and exists(sp, p):
                nxt = date(d.year + (d.month == 12), 1 if d.month == 12 else d.month + 1, 1)
                sources.append((p, d, nxt))
            d = date(d.year + (d.month == 12), 1 if d.month == 12 else d.month + 1, 1)
    plan, header, fmts, total = [], None, None, 0
    for path, lo, hi in sources:
        g = gx.GraphSheet(sp, path, sheet=report.get("SHEET"), header_row=report.get("HEADER_ROW") or 1)
        dc = date_col(g, report)
        if g.last <= g.hr:
            g.close()
            continue
        # find the rows of [lo, hi): read the date column from the bottom up until a day before lo
        col = gx.col_letter(dc)
        first, last = None, None
        r_hi = g.last
        while r_hi > g.hr:
            r_lo = max(g.hr + 1, r_hi - 49999)
            vals = g.range(f"{col}{r_lo}:{col}{r_hi}", "values")["values"]
            stop = False
            for k in range(len(vals) - 1, -1, -1):
                v = vals[k][0]
                dd = gx.from_serial(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
                if dd is None:
                    continue
                r = r_lo + k
                if dd >= hi:
                    continue
                if dd < lo:
                    stop = True
                    break
                last = last or r
                first = r
            if stop:
                break
            r_hi = r_lo - 1
        if first:
            plan.append((path, first, last))
            total += last - first + 1
            header = header or g.header_values()
            fmts = g.bottom()[1]
            log.info("%s: rows %d-%d (%d rows from %s)", path, first, last, last - first + 1, lo)
        g.close()
    if not plan:
        log.error("Nothing to copy")
        return 1
    t0 = time.time()
    gs_call({"action": "begin", "rows": total, "cols": len(header), "header": header})
    at = 0
    for path, first, last in plan:
        g = gx.GraphSheet(sp, path, sheet=report.get("SHEET"), header_row=report.get("HEADER_ROW") or 1)
        try:
            for a in range(first, last + 1, CHUNK):
                b = min(last, a + CHUNK - 1)
                t1 = time.time()
                rows = [[gs_cell(v) for v in r] for r in g.read_rows(a, b)]
                gs_call({"action": "rows", "start": at, "data": rows})
                at += len(rows)
                log.info("Google Sheet copy: %d of %d rows sent (%.0f s)", at, total, time.time() - t1)
        finally:
            g.close()
    gs_call({"action": "end", "rows": total, "cols": len(header)})
    gs_call({"action": "formats", "formats": fmts})
    log.info("Google Sheet copy rebuilt: %d rows from %s in %.0f s", total, cut, time.time() - t0)
    return 0


def peek(report):
    """Headers, formats and value TYPES of the bottom row (numbers shown, text hidden) - for checking."""
    sp = cf.SharePoint.from_env(f"{report.prefix}_SITE_URL", f"{report.prefix}_LIBRARY")
    for path in [old_path(), month_path(FIRST_MONTHLY)]:
        if not path or not exists(sp, path):
            continue
        g = gx.GraphSheet(sp, path, sheet=report.get("SHEET"), header_row=report.get("HEADER_ROW") or 1)
        formula, fmt, sample = g.bottom()
        log.info("%s: date column = %s", path, date_col(g, report))
        for ci in range(1, g.ncol + 1):
            v = sample[ci - 1]
            shown = v if isinstance(v, (int, float)) else (f"text({len(str(v))})" if v not in (None, "") else "-")
            log.info("  %2d %-28s fmt=%-22s formula=%-5s value=%s", ci, str(g.headers.get(ci, ""))[:28],
                     str(fmt[ci - 1])[:22], ci in formula, shown)
        g.close()
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--peek", action="store_true")
    a = ap.parse_args()
    cf.setup_logging()
    try:
        sys.exit(rebuild(cf.CALL_LOGS) if a.rebuild else peek(cf.CALL_LOGS) if a.peek else 0)
    except cf.RunError as e:
        log.error("%s", e)
        sys.exit(1)
