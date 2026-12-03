#!/usr/bin/env python3
"""
One-off (3 Dec 2026): Corefactor INBOUND callers, unit-wise, 10,000 in all, active units only, minus DND and deceased.
Source: the whole Backend Call Log master (SharePoint) + Corefactor webhook calls after it (calldesk.calls).

Unit of a caller:
  1. VetBuddy: the unit of their latest bill (vetbuddy.sales.sales_unit), else
  2. the unit their DID number (the clinic line they rang) belongs to, learned from callers whose VetBuddy unit is known
     (a DID belongs to a unit when 60%+ of its known callers are that unit's customers, with at least 20 of them).
Active unit = a VetBuddy unit with bills in the last 30 days. Callers with no unit, or an inactive unit, are left out.
The 10,000 are shared between the active units in proportion to their eligible callers (most recent inbound call first).
The log prints counts only - never a phone number (public repo). The file goes to SharePoint next to the master.
"""
import math, os, sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
import openpyxl, requests
from openpyxl.styles import Font, PatternFill
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sales_export as vx  # noqa: E402
import vetbuddy_sql as vs  # noqa: E402
from tools.corefactor_not_in_vetbuddy import norm, as_dt  # noqa: E402

log = vx.log
SITE = os.environ.get("SP_CALLLOG_SITE_URL", "")
LIB = os.environ.get("SP_CALLLOG_LIBRARY", "Documents")
MASTER = os.environ.get("SP_CALLLOG_MASTER_PATH", "Sanchu Reports/Backend Call Log Report.xlsx").strip("/")
EARLIER = os.environ.get("EARLIER_FILE", "Sanchu Reports/Corefactor_Inbound_10000_2026-11-26.xlsx")
WORK = Path(os.environ.get("OUTPUT_DIR", "/tmp/cfi"))
TAKE = int(os.environ.get("TAKE", "10000"))
agg = {}


def add(p, when, name, status, agent, did):
    a = agg.setdefault(p, {"name": "", "calls": 0, "ans": 0, "first": None, "last": None, "status": "", "agent": "", "did": ""})
    a["calls"] += 1
    if (status or "").strip().lower() == "answered":
        a["ans"] += 1
    if when and (a["first"] is None or when < a["first"]):
        a["first"] = when
    if when and (a["last"] is None or when >= a["last"]):
        a["last"], a["status"], a["agent"] = when, status or "", agent or ""
        if did:
            a["did"] = did
        if name:
            a["name"] = name
    elif name and not a["name"]:
        a["name"] = name
    if did and not a["did"]:
        a["did"] = did


def did_of(v):
    if v is None:
        return ""
    if isinstance(v, float):
        v = int(v)
    d = "".join(ch for ch in str(v) if ch.isdigit())
    return d[-10:] if len(d) >= 6 else ""


def download(h, drive_id, item_id, local):
    with requests.get(f"{vx.GRAPH}/drives/{drive_id}/items/{item_id}/content", headers=h, stream=True, timeout=900) as resp:
        vx._check(resp, "Downloading")
        with open(local, "wb") as f:
            for b in resp.iter_content(1 << 20):
                f.write(b)


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    h = {"Authorization": f"Bearer {vx.graph_token()}"}
    drive = vx.sp_drive(h, SITE, LIB)
    r = requests.get(f"{vx.GRAPH}/drives/{drive['id']}/root:/{quote(MASTER)}", headers=h, timeout=60)
    vx._check(r, "Finding the call log master")
    item = r.json()
    log.info("Reading '%s' (%.0f MB, last changed %s)", item.get("name"), item.get("size", 0) / 1e6, item.get("lastModifiedDateTime"))
    local = WORK / "master.xlsx"
    download(h, drive["id"], item["id"], local)
    ws = openpyxl.load_workbook(local, read_only=True, data_only=True).worksheets[0]
    ix, rows, inbound, last = None, 0, 0, None
    for row in ws.iter_rows(values_only=True):
        if ix is None:
            names = [str(c).strip() if c is not None else "" for c in row]
            if "Customer Number" in names:
                ix = {n: i for i, n in enumerate(names) if n}
                log.info("Master columns: %s", ", ".join(n for n in names if n)[:600])
            continue
        g = lambda k: row[ix[k]] if k in ix and ix[k] < len(row) else None  # noqa: E731
        rows += 1
        when = as_dt(g("Start Time")) or as_dt(g("Call Date"))
        if when and (last is None or when > last):
            last = when
        if not str(g("Call Type") or "").strip().lower().startswith("in"):
            continue
        p = norm(g("Customer Number"))
        if not p:
            continue
        nm = g("Customer Name")
        did = did_of(g("DID Number") or g("DID") or g("Virtual Number") or g("Did Number"))
        add(p, when, nm.strip() if isinstance(nm, str) else "", g("Call Status"), g("Agent Name"), did)
        inbound += 1
    log.info("Master: %d rows, %d inbound calls, %d inbound numbers, last call %s, with DID %d",
             rows, inbound, len(agg), last, sum(1 for a in agg.values() if a["did"]))

    con = vs.connect()
    cur = con.cursor()
    cur.execute("select column_name from information_schema.columns where table_schema = 'calldesk' and table_name = 'calls'")
    cols = {c for (c,) in cur.fetchall()}
    didcol = next((c for c in ("line", "did", "did_number", "virtual_number") if c in cols), None)
    cur.execute(f"select phone, call_at, customer_name, status, agent, {didcol or 'null'} from calldesk.calls "
                "where source = 'Corefactor' and direction = 'in' and call_at::date > %s", ((last or datetime(2000, 1, 1)).date(),))
    n = 0
    for p, at, nm, st, ag, did in cur.fetchall():
        p = norm(p)
        if p:
            add(p, at, nm or "", st, ag, did_of(did)); n += 1
    log.info("Webhook inbound calls after the master: %d; inbound numbers now %d", n, len(agg))
    cur.execute("select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.exclusions where reason = 'dnd' "
                "union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.queue where outcome = 'dnd'")
    dnd = {p for (p,) in cur.fetchall() if p}
    cur.execute("select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_map where all_dead "
                "union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_marked where phone is not null")
    dead = {p for (p,) in cur.fetchall() if p}
    # VetBuddy unit of each customer (latest bill) and the active units (bills in the last 30 days)
    cur.execute("select distinct on (p) p, sales_unit, sale_date from (select right(regexp_replace(client_phone, '\\D', '', 'g'), 10) p, "
                "sales_unit, sale_date from vetbuddy.sales where client_phone is not null and coalesce(sales_unit, '') <> '') s "
                "order by p, sale_date desc")
    vbu = {p: (u or "").strip().upper() for p, u, _ in cur.fetchall() if p}
    cur.execute("select upper(trim(sales_unit)), count(*) from vetbuddy.sales where sale_date >= current_date - 30 "
                "and coalesce(sales_unit, '') <> '' group by 1 order by 2 desc")
    active = {u: c for u, c in cur.fetchall()}
    con.close()
    log.info("Active units (bills in the last 30 days): %s", ", ".join(f"{u} {c}" for u, c in active.items()))

    # learn DID -> unit from callers with a known VetBuddy unit
    votes = defaultdict(Counter)
    for p, a in agg.items():
        if a["did"] and p in vbu:
            votes[a["did"]][vbu[p]] += 1
    didunit = {}
    for d, c in votes.items():
        u, k = c.most_common(1)[0]
        if k >= 20 and k / sum(c.values()) >= 0.6:
            didunit[d] = u
    log.info("DID numbers: %d seen, %d matched to a unit", len(votes), len(didunit))

    earlier = set()
    try:
        r = requests.get(f"{vx.GRAPH}/drives/{item['parentReference']['driveId']}/root:/{quote(EARLIER)}", headers=h, timeout=60)
        if r.ok:
            ef = WORK / "earlier.xlsx"
            download(h, item["parentReference"]["driveId"], r.json()["id"], ef)
            for row in openpyxl.load_workbook(ef, read_only=True).worksheets[0].iter_rows(min_row=2, values_only=True):
                p = norm(row[1] if len(row) > 1 else None)
                if p:
                    earlier.add(p)
            ef.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        log.warning("Earlier list not read: %s", e)
    log.info("Earlier inbound list (26 Nov): %d numbers (flagged in the file, not removed)", len(earlier))

    st = Counter()
    pool = defaultdict(list)
    for p, a in agg.items():
        if p in dnd:
            st["dnd"] += 1; continue
        if p in dead:
            st["dead"] += 1; continue
        u, how = (vbu[p], "VetBuddy customer") if p in vbu else (didunit.get(a["did"], ""), "Clinic line called")
        if not u:
            st["nounit"] += 1; continue
        if u not in active:
            st["inactive"] += 1; continue
        a["unit"], a["how"] = u, how
        pool[u].append(p)
    elig = sum(len(v) for v in pool.values())
    log.info("Inbound numbers %d | DND %d | deceased %d | no unit %d | inactive unit %d | eligible %d",
             len(agg), st["dnd"], st["dead"], st["nounit"], st["inactive"], elig)
    for u in pool:
        pool[u].sort(key=lambda p: agg[p]["last"] or datetime(1900, 1, 1), reverse=True)
    take = min(TAKE, elig)
    q = {u: math.floor(take * len(v) / elig) for u, v in pool.items()}
    while sum(q.values()) < take:   # largest remainder
        u = max((u for u in pool if q[u] < len(pool[u])), key=lambda u: take * len(pool[u]) / elig - q[u])
        q[u] += 1

    out = openpyxl.Workbook()
    ws = out.active
    ws.title = "Inbound unit-wise"
    hdr = ["S.No", "Unit", "Phone", "Customer Name", "Inbound Calls", "Answered", "First Inbound Call", "Last Inbound Call",
           "Last Call Status", "Last Agent", "Unit from", "In 26 Nov inbound list"]
    ws.append(hdr)
    i = 0
    for u in sorted(pool, key=lambda u: -q[u]):
        for p in pool[u][:q[u]]:
            a = agg[p]; i += 1
            ws.append([i, u.title(), p, a["name"], a["calls"], a["ans"], a["first"], a["last"], a["status"], a["agent"], a["how"],
                       "Yes" if p in earlier else "No"])
    for col in ("G", "H"):
        for c in ws[col][1:]:
            c.number_format = "dd-mm-yyyy hh:mm"
    for c in ws["C"][1:]:
        c.number_format = "@"
    for k, w in enumerate([7, 18, 13, 28, 10, 10, 17, 17, 20, 22, 18, 12], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(k)].width = w
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="1F4E78")
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = ws.dimensions
    sm = out.create_sheet("Summary")
    sm.append(["Unit", "Eligible inbound callers", "In this file"])
    for u in sorted(pool, key=lambda u: -q[u]):
        sm.append([u.title(), len(pool[u]), q[u]])
    sm.append(["Total", elig, i]); sm.append([])
    for k, v in [("Source", "Backend Call Log Report (Corefactor), Call Type Inbound - whole file + webhook calls after it"),
                 ("Calls up to", str(last)), ("Inbound numbers (unique)", len(agg)), ("Removed: DND", st["dnd"]),
                 ("Removed: deceased pet", st["dead"]), ("Left out: unit not known", st["nounit"]),
                 ("Left out: unit not active (no VetBuddy bills in 30 days)", st["inactive"]),
                 ("Active units", ", ".join(u.title() for u in active)),
                 ("Unit rule", "VetBuddy customers: unit of their latest bill. Others: the unit of the clinic line (DID) they rang."),
                 ("Order", "Each unit's share is in proportion to its eligible callers; most recent inbound call first."),
                 ("Made", datetime.now().strftime("%d-%m-%Y %H:%M"))]:
        sm.append([k, v])
    for c in sm[1]:
        c.font = Font(bold=True)
    sm.column_dimensions["A"].width = 52; sm.column_dimensions["B"].width = 24; sm.column_dimensions["C"].width = 14
    name = f"Corefactor_Inbound_Unitwise_{i}_{datetime.now():%Y-%m-%d}.xlsx"
    path = WORK / name
    out.save(path)
    log.info("Units in file: %s", " | ".join(f"{u.title()} {q[u]}" for u in sorted(pool, key=lambda u: -q[u])))
    folder = "/".join(MASTER.split("/")[:-1]) or "Sanchu Reports"
    res = vx.sp_put_file(h, item["parentReference"]["driveId"], path, f"{folder}/{name}")
    log.info("Uploaded: %s/%s", folder, name)
    path.unlink(missing_ok=True); local.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
