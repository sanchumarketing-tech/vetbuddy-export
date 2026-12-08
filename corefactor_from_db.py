#!/usr/bin/env python3
"""
Corefactor call logs / Lead Box from the database -> SharePoint master sheet (no Corefactor session needed).

Corefactor pushes every call and lead to the Supabase Edge Function webhook (functions/v1/corefactor/calls and /leads),
which keep each push in calldesk.cf_live_raw. Each morning this job takes yesterday's pushes and does what the
session-based jobs did:
  1. saves the day's file in the archive folder (Corefactor_CallLogs_<day>.csv / Corefactor_LeadBox_<day>.csv),
     which the Call Desk load and the reminder-calls check read;
  2. appends the rows to the master workbook (Backend Call Log Report.xlsx / Backend Leadbox Report.xlsx),
     matching the pushed field names to the master's headers, and drags the formula columns down.
A day already in the master is skipped (as before), so while the old job still runs nothing is added twice.
No pushes for the day -> nothing is changed.

Usage: python corefactor_from_db.py --report calllogs|leadbox [--date YYYY-MM-DD] [--if-present skip|replace]
Env:   SUPABASE_DB_URL, SP_TENANT_ID, SP_CLIENT_ID, SP_CLIENT_SECRET, SP_SITE_URL, SP_LIBRARY (archive),
       SP_CALLLOG_* / SP_LEADBOX_* (master site, library, path), as in the existing workflows.
"""
import argparse
import csv
import io
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

import corefactor_calllogs_export as cf
import vetbuddy_sql as vs

log = cf.log


def pushes(kind, day):
    """The pushes of one kind for the day (by the call / created date in the push, else the time received)."""
    with vs.connect() as conn, conn.cursor() as cur:
        cur.execute("""select body, received_at at time zone 'Asia/Kolkata' from calldesk.cf_live_raw
                       where kind = %s and received_at >= %s::date - 1 and received_at < %s::date + 2
                       order by id""", (kind, day, day))
        return cur.fetchall()


def agent_names():
    """Corefactor agent number -> agent name (calldesk.cf_agent_numbers, learned from days both the download and the
    webhook had). The webhook only sends the number."""
    try:
        with vs.connect() as conn, conn.cursor() as cur:
            cur.execute("select number, name from calldesk.cf_agent_numbers")
            return {k: v for k, v in cur.fetchall()}
    except Exception as e:                       # table not there yet: names stay blank, numbers are still written
        log.warning("Agent names not available (%s)", str(e).splitlines()[0])
        return {}


def secs_hms(v):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return v
    return f"{n // 3600:02d}:{n % 3600 // 60:02d}:{n % 60:02d}"


def tata_record(b, names):
    """A Corefactor (Tata) call push -> the download's columns (normalised names), so it fits the master and the
    archive file the Call Desk load and the reminder check read."""
    if "uniqueid" not in b or "direction" not in b:
        return b
    out_ = str(b.get("direction") or "").lower().startswith("out")
    cust = (b.get("tonumber") or b.get("leadmobile")) if out_ else b.get("fromnumber")
    agent_no = b.get("fromnumber") if out_ else b.get("tonumber")
    clean = lambda v: None if v in (None, "", "None", "null") else v     # noqa: E731
    start = clean(b.get("starttime"))
    return {
        "calldate": start, "calltype": "Outbound" if out_ else "Inbound",
        "customername": clean(b.get("leadname")), "customernumber": cust,
        "agentname": names.get(str(agent_no or "")[-10:]) or names.get(str(agent_no or "")), "agentnumber": agent_no,
        "didnumber": clean(b.get("fromextension")) or clean(b.get("didnumber")),
        "totaltime": secs_hms(b.get("callduration")), "talktime": secs_hms(b.get("talktimeduration")),
        "starttime": start, "endtime": clean(b.get("endtime")), "callstatus": clean(b.get("callstatus")),
        "notes": clean(b.get("notes")), "dtmf": clean(b.get("dtmf")), "recording": clean(b.get("audiofilename")),
        "id": b.get("uniqueid"), "creditsutilized": clean(b.get("creditsutilized")),
    }


def archive_csv(report, day, header, rows, if_present):
    """The day's file in the archive folder (read by the Call Desk load and the reminder check)."""
    if not cf.env("SP_SITE_URL"):
        return
    buf = io.StringIO()
    csv.writer(buf).writerows([header] + rows)
    arch = cf.SharePoint.from_env("SP_SITE_URL", "SP_LIBRARY")
    folder = report.get("ARCHIVE_FOLDER")
    arch.ensure_folder(folder)
    for ext in ((".xlsx", ".xls") if if_present == "replace" else (".csv", ".xlsx", ".xls")):
        try:                                     # never overwrite a file the old download saved
            arch.download(f"{folder.strip('/')}/{report.file_prefix}_{day.isoformat()}{ext}")
            # 8 Dec 2026: kept as it is and the master is still written (the master has its own day check;
            # the full old master left days archived but not written)
            log.info("The archive already has a %s file for %s - kept as it is", ext, day)
            return
        except cf.RunError as e:
            if "already has" in str(e):
                raise
    name = f"{report.file_prefix}_{day.isoformat()}.csv"
    arch.upload(f"{folder.strip('/')}/{name}", buf.getvalue().encode("utf-8-sig"))
    log.info("Archived %s in '%s' (%d rows)", name, folder, len(rows))


def write_graph(args, report, day, recs, sp, path):
    """25 Nov 2026: append into the master on SharePoint through the Excel service (no download of the ~1M-row file).
    8 Dec 2026 (call logs): the old master is full - from December 2026 each month has its own file
    (calllog_gsheet.py), and after the day is added its rows go to the Google Sheet copy too."""
    import graph_excel as gx
    import calllog_gsheet as cg
    template = None
    monthly = report is cf.CALL_LOGS and cg.month_path(day)
    if monthly:
        path, template = cg.ensure_month_file(sp, day, report)
    gs = gx.GraphSheet(sp, path, sheet=report.get("SHEET"), header_row=report.get("HEADER_ROW") or 1, template=template)
    try:
        header = gs.data_header()
        keys = [cf.norm(h) for h in header]
        missing = [h for h, k in zip(header, keys) if not any(b.get(k) not in (None, "") for b in recs)]
        if missing:
            log.warning("Master columns with no pushed value: %s", ", ".join(missing))
        if len(missing) > len(header) * 0.6:
            raise cf.RunError("Most master columns are missing from the pushes - nothing changed; check calldesk.cf_live_raw.")
        recs = sorted(recs, key=lambda b: str(b.get("starttime") or b.get("calldate") or ""))
        rows = [[b.get(k) for k in keys] for b in recs]
        archive_csv(report, day, header, rows, args.if_present)
        days = gs.days_at_bottom([gs.col(report.get("DATE_COLUMN")), gs.col(report.get("FALLBACK_DATE_COLUMN"))])
        there = sorted(r for r, d in days.items() if d == day)
        if there:
            if args.if_present == "skip":
                log.info("The master already has %s (%d rows) - left unchanged", day, len(there))
                return 0
            if there != list(range(there[0], gs.last + 1)):
                raise cf.RunError(f"{day} is in the master but not as its last rows - remove it by hand and re-run.")
            gs.clear_rows(there[0], there[-1])
            log.info("Cleared %d existing rows for %s to write them again", len(there), day)
        if gs.last + len(rows) > 1_048_000:
            raise cf.RunError(f"The master has {gs.last:,} rows; {len(rows):,} more would pass Excel's 1,048,576-row limit. "
                              "Start a new master file (see README) - nothing changed.")
        req = [x.strip() for x in (report.get("FORMULA_COLUMNS") or "").split(",") if x.strip()]
        first = gs.last + 1
        gs.append(header, rows, required_formula_cols=req)
        log.info("Done: %d calls for %s added to the master sheet %s (rows now %d)", len(rows), day, path, gs.last)
        if monthly:
            cg.push_day(gs, report, day, first, gs.last)
        if gs.last > 1_000_000:
            log.warning("The master has %d of Excel's 1,048,576 rows - about %d days left at this rate",
                        gs.last, (1_048_576 - gs.last) // max(len(rows), 1))
        return 0
    finally:
        gs.close()


def flatten(body):
    if isinstance(body, list):
        body = body[0] if body else {}
    if not isinstance(body, dict):
        return {}
    out = dict(body)
    for k in ("data", "call", "lead"):
        if isinstance(body.get(k), dict):
            out.update(body[k])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", choices=["calllogs", "leadbox"], required=True)
    ap.add_argument("--date")
    ap.add_argument("--if-present", choices=["skip", "replace"], default="skip")
    args = ap.parse_args()
    cf.setup_logging()
    report = cf.CALL_LOGS if args.report == "calllogs" else cf.LEAD_BOX
    kind = "call" if args.report == "calllogs" else "lead"
    day = (datetime.strptime(args.date, "%Y-%m-%d").date() if args.date
           else datetime.now(cf.IST).date() - timedelta(days=1))
    log.info("Corefactor %s for %s, from the database (webhook pushes)", report.title, day)

    date_key = cf.norm(report.get("FALLBACK_DATE_COLUMN"))       # "Call Date" / "Created Date"
    names = agent_names() if kind == "call" else {}
    recs = []
    for body, received in pushes(kind, day):
        b = {cf.norm(k): v for k, v in flatten(body).items()}
        if kind == "call":
            b = tata_record(b, names)
        when = next((cf.parse_dt(b[k]) for k in (date_key, "starttime", "calldate", "createddate", "createdat", "date")
                     if b.get(k) not in (None, "") and cf.parse_dt(b[k])), None) or received
        if when.date() == day:
            recs.append(b)
    if kind == "lead":           # a lead can be pushed again when it changes: keep its latest version
        latest = {}
        for b in recs:
            latest[str(b.get("uniqueid") or b.get("leadid") or b.get("id") or id(b))] = b
        recs = list(latest.values())
    else:                        # the same call pushed twice
        seen, keep = set(), []
        for b in recs:
            k = str(b.get("id") or "") or repr(sorted(b.items()))
            if k not in seen:
                seen.add(k)
                keep.append(b)
        recs = keep
    if not recs:
        log.warning("No pushes for %s - nothing changed (the Corefactor webhook may not be sending yet)", day)
        return 0

    sp = cf.SharePoint.from_env(f"{report.prefix}_SITE_URL", f"{report.prefix}_LIBRARY")
    path = report.get("MASTER_PATH", required=True)
    if cf.env("CF_ENGINE", "graph") == "graph":
        return write_graph(args, report, day, recs, sp, path)
    for attempt in range(1, 6):
        wb_bytes, etag = sp.download(path)
        master = cf.Master(wb_bytes, report)
        if master.has_day(day):
            if args.if_present == "skip":
                log.info("The master already has %s - left unchanged", day)
                return 0
            master.remove_day(day)
        # the master's own columns, in order, minus the drag-down formula columns
        formula = {ci for ci in master.headers
                   for r in range(master.last, max(master.hr, master.last - 500), -1)
                   if isinstance(master.ws.cell(r, ci).value, str) and str(master.ws.cell(r, ci).value).startswith("=")}
        header = [str(master.headers[ci]).strip() for ci in sorted(master.headers) if ci not in formula]
        keys = [cf.norm(h) for h in header]
        unmatched = Counter(k for b in recs for k in b if k not in keys)
        missing = [h for h, k in zip(header, keys) if not any(b.get(k) not in (None, "") for b in recs)]
        if unmatched:
            log.info("Pushed fields not in the master (ignored): %s", ", ".join(sorted(unmatched)))
        if missing:
            log.warning("Master columns with no pushed value today: %s", ", ".join(missing))
        if len(missing) > len(header) * 0.6:
            raise cf.RunError("Most master columns are missing from the pushes - the field names differ from the "
                              "master's headers. Nothing was changed; check calldesk.cf_live_raw.")
        rows = [[b.get(k) for k in keys] for b in recs]
        if attempt == 1:
            buf = io.StringIO()
            csv.writer(buf).writerows([header] + rows)
            if cf.env("SP_SITE_URL"):
                arch = cf.SharePoint.from_env("SP_SITE_URL", "SP_LIBRARY")
                folder = report.get("ARCHIVE_FOLDER")
                arch.ensure_folder(folder)
                name = f"{report.file_prefix}_{day.isoformat()}.csv"
                for ext in ((".xlsx", ".xls") if args.if_present == "replace" else (".csv", ".xlsx", ".xls")):
                    try:                                    # never overwrite a file the old download saved
                        arch.download(f"{folder.strip('/')}/{report.file_prefix}_{day.isoformat()}{ext}")
                        raise cf.RunError(f"The archive already has a {ext} file for {day} - nothing changed")
                    except cf.RunError as e:
                        if "already has" in str(e):
                            raise
                arch.upload(f"{folder.strip('/')}/{name}", buf.getvalue().encode("utf-8-sig"))
                log.info("Archived %s in '%s' (%d rows)", name, folder, len(rows))
        master.append(header, rows)
        try:
            sp.upload(path, master.to_bytes(), if_match=etag)
            log.info("Done: %d rows for %s added to the master sheet", len(rows), day)
            return 0
        except cf.UploadConflict:
            log.warning("Master changed while updating (attempt %d); retrying", attempt)
        except cf.FileLocked:
            log.warning("Master is locked (open in Excel desktop?) (attempt %d); waiting 60s", attempt)
            time.sleep(60)
    raise cf.RunError("Could not save the master workbook after 5 attempts.")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except cf.RunError as e:
        log.error("%s", e)
        sys.exit(1)
