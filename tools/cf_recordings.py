#!/usr/bin/env python3
"""On demand (14 Dec 2026): Corefactor call recordings for a quality check.
Answered Corefactor calls with at least MIN_TALK seconds of talk time, FROM..TO (IST dates), PER_AGENT calls per agent
per day (longest first). Each recording is downloaded and uploaded to SharePoint:
  <SP_LIBRARY>/<REC_FOLDER>/<date>/<agent>/<HHMM>_<customer last 4 digits>_<talk seconds>s.<ext>
plus an index.xlsx in REC_FOLDER. DRY=1 only prints counts and tests one download. The log prints counts and agent names only."""
import datetime as dt, io, os, re, sys
from pathlib import Path
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vsql  # noqa: E402
import vetbuddy_sales_export as vs  # noqa: E402

FROM, TO = os.environ.get("FROM", "2026-12-07"), os.environ.get("TO", "2026-12-13")
PER_AGENT, MIN_TALK = int(os.environ.get("PER_AGENT", "10")), int(os.environ.get("MIN_TALK", "60"))
FOLDER = os.environ.get("REC_FOLDER", "Call Recordings - QC")
DRY = os.environ.get("DRY", "") == "1"


def safe(s):
    return re.sub(r"[^A-Za-z0-9 ._-]", "", str(s or "Unknown")).strip()[:60] or "Unknown"


def main():
    con = vsql.connect(); cur = con.cursor()
    cur.execute("""
      with r as (
        select right(regexp_replace(coalesce(body->>'lead_mobile', ''), '\\D', '', 'g'), 10) ph,
               left(body->>'start_time', 19)::timestamp st, coalesce(body->>'audio_file_name', '') rec
          from calldesk.cf_live_raw
         where kind = 'call' and received_at >= %s::date - 1 and received_at < %s::date + 2
           and body->>'start_time' ~ '^\\d{4}-\\d{2}-\\d{2}.\\d{2}:\\d{2}:\\d{2}' and coalesce(body->>'audio_file_name', '') <> ''),
      k as (
        select distinct on (c.call_key) c.*, r.rec
          from calldesk.calls c
          left join r on r.ph = c.phone and r.st between c.call_at - interval '5 seconds' and c.call_at + interval '5 seconds'
         where c.source = 'Corefactor' and c.answered and c.call_at::date between %s and %s
           and coalesce(c.talk_s, c.duration_s) >= %s
         order by c.call_key, abs(extract(epoch from r.st - c.call_at)) nulls last),
      am as (select distinct on (x.id) x.id, ca.name from calldesk.agents ca, lateral (select case when i ~ '^\\+?[0-9 -]{10,}$' then right(regexp_replace(i, '\\D', '', 'g'), 10) else lower(trim(i)) end id from unnest(ca.call_ids) i) x where ca.deleted_at is null),
      k2 as (select k.*, coalesce(am.name, case when k.agent ~ '^\\+?[0-9 -]{10,}$' then 'Agent ending ' || right(regexp_replace(k.agent, '\\D', '', 'g'), 4)
                                               else nullif(k.agent, '') end, 'Unknown') agent_name
               from k left join am on am.id = (case when k.agent ~ '^\\+?[0-9 -]{10,}$'
                                                    then right(regexp_replace(k.agent, '\\D', '', 'g'), 10) else lower(trim(k.agent)) end)),
      c as (select (call_at)::date d, call_at, agent_name agent, phone, direction,
                   coalesce(talk_s, duration_s) talk, duration_s, coalesce(nullif(recording, ''), rec) recording, disposition, customer_name,
                   row_number() over (partition by (call_at)::date, agent_name
                                      order by coalesce(talk_s, duration_s) desc, call_at) rn
              from k2 where coalesce(nullif(recording, ''), rec, '') <> '')
      select d, call_at, agent, phone, direction, talk, duration_s, recording, disposition, customer_name from c where rn <= %s
      order by d, agent, call_at""", (FROM, TO, FROM, TO, MIN_TALK, PER_AGENT))
    rows = cur.fetchall()
    cur.execute("""select call_at::date, count(*), count(*) filter (where answered),
                          count(*) filter (where answered and coalesce(talk_s, duration_s) >= %s),
                          count(*) filter (where coalesce(recording,'') <> ''), count(distinct agent)
                     from calldesk.calls where source = 'Corefactor' and call_at::date between %s and %s group by 1 order by 1""",
                (MIN_TALK, FROM, TO))
    for r in cur.fetchall():
        print("DAY", r[0], "calls", r[1], "answered", r[2], f"answered >= {MIN_TALK}s", r[3], "with recording link", r[4], "agents", r[5])
    con.close()
    # agent number -> name from the Corefactor master (Backend Call Log Report.xlsx: "Agent Name", "Agent Number")
    names = {}
    try:
        import zipfile
        import corefactor_calllogs_export as cf
        import master_sheet as ms
        sp = cf.SharePoint.from_env("SP_CALLLOG_SITE_URL", "SP_CALLLOG_LIBRARY")
        data, _ = sp.download(os.environ.get("SP_CALLLOG_MASTER_PATH", "Sanchu Reports/Backend Call Log Report.xlsx"))
        z = zipfile.ZipFile(io.BytesIO(data)); part, ss = ms._sheet_part(z), ms.shared_strings(z); cols = None
        for kind, row in ms.stream_sheet(z, part):
            if kind != "row":
                continue
            if cols is None:
                hdr = {str(ms.cell_value(row, ms.col_letter(i), ss) or "").strip().lower(): ms.col_letter(i) for i in range(30)}
                cols = (hdr.get("agent name"), hdr.get("agent number"))
                continue
            nm, no = ms.cell_value(row, cols[0], ss), ms.cell_value(row, cols[1], ss)
            no = re.sub(r"\D", "", re.sub(r"\.0+$", "", str(no or "")))[-10:]
            if nm and len(no) == 10:
                names[no] = str(nm).strip()
        print("agent names from the master:", len(names))
    except Exception as e:  # noqa: BLE001
        print("agent names not loaded:", str(e)[:150])
    raw = {}
    con = vsql.connect(); cur = con.cursor()
    cur.execute("""select distinct agent from calldesk.calls where source = 'Corefactor' and call_at::date between %s and %s""", (FROM, TO))
    for (a,) in cur.fetchall():
        if a and re.fullmatch(r"\+?[0-9 -]{10,}", a):
            d10 = re.sub(r"\D", "", a)[-10:]
            raw["Agent ending " + d10[-4:]] = names.get(d10)
    con.close()
    rows = [tuple(r[:2]) + ((raw.get(r[2]) or r[2]),) + tuple(r[3:]) for r in rows]
    keep, cnt = [], {}
    for r in sorted(rows, key=lambda r: (r[0], r[2], -(r[5] or 0))):   # 10 per agent per day after merging an agent's numbers
        k = (r[0], r[2]); cnt[k] = cnt.get(k, 0) + 1
        if cnt[k] <= PER_AGENT:
            keep.append(r)
    rows = sorted(keep, key=lambda r: (r[0], r[2], r[1]))
    from collections import Counter
    per = Counter((str(r[0]), r[2]) for r in rows)
    for (d, a), n in sorted(per.items()):
        print("PICK", d, a, n)
    print("TOTAL picked", len(rows))
    if not rows:
        return
    u0 = rows[0][7]
    print("LINK shape:", re.sub(r"[0-9]", "9", re.sub(r"(?<=[?&]).*", "...", u0))[:140])
    sess = requests.Session()
    sid = os.environ.get("COREFACTOR_SESSIONID")
    if sid:
        sess.cookies.set("sessionid", sid)
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h, vs.SP_SITE_URL, vs.SP_LIBRARY)
    out = vs.OUTPUT_DIR / "rec"; out.mkdir(parents=True, exist_ok=True)
    index, ok, bad = [], 0, 0
    import time
    t_tok = time.time()
    from urllib.parse import quote
    for i, (d, at, agent, phone, direc, talk, dur, url, disp, cname) in enumerate(rows):
        if time.time() - t_tok > 1500:          # Graph tokens last ~1 hour - refresh every 25 min
            h = {"Authorization": f"Bearer {vs.graph_token()}"}; t_tok = time.time()
        try:
            base_name = f"{at:%H%M}_{str(phone)[-4:]}_{talk}s"
            done = None
            for ext0 in (".mp3", ".wav"):
                path0 = f"{FOLDER}/{d}/{safe(agent)}/{base_name}{ext0}"
                if requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(path0)}", headers=h, timeout=60).status_code == 200:
                    done = base_name + ext0
            if done and not DRY:
                ok += 1
                index.append([d, at.strftime("%H:%M"), agent, phone, cname or "", direc, talk, dur, disp or "", f"{d}/{safe(agent)}/{done}", "Downloaded", url])
                continue
            if not url.startswith("http"):
                url = os.environ.get("CF_REC_BASE", "https://tw1.teleduce.corefactors.in") + "/" + url.lstrip("/")
            r = sess.get(url, timeout=120, allow_redirects=True)
            ctype = r.headers.get("content-type", "")
            if r.status_code != 200 or ("audio" not in ctype and "octet" not in ctype and len(r.content) < 20000):
                raise RuntimeError(f"http {r.status_code} {ctype} {len(r.content)} bytes")
            ext = ".wav" if "wav" in ctype or url.lower().split("?")[0].endswith(".wav") else ".mp3"
            name = f"{at:%H%M}_{str(phone)[-4:]}_{talk}s{ext}"
            if DRY:
                print("TEST download ok:", ctype, len(r.content) // 1024, "KB"); return
            f = out / name; f.write_bytes(r.content)
            vs.sp_put_file(h, drive["id"], f, f"{FOLDER}/{d}/{safe(agent)}/{name}")
            f.unlink(); ok += 1; status = "Downloaded"
        except Exception as e:  # noqa: BLE001
            bad += 1; status = f"Not downloaded: {str(e)[:80]}"
            if DRY:
                print("TEST download failed:", status); return
            name = ""
        index.append([d, at.strftime("%H:%M"), agent, phone, cname or "", direc, talk, dur, disp or "", f"{d}/{safe(agent)}/{name}" if name else "", status, url])
        if (i + 1) % 25 == 0:
            print("progress", i + 1, "of", len(rows), "ok", ok, "failed", bad)
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Recordings"
    ws.append(["Date", "Time", "Agent", "Customer phone", "Customer name", "In / Out", "Talk time (s)", "Call duration (s)",
               "Disposition", "File (in this folder)", "Status", "Corefactor link"])
    for r in index:
        ws.append(r)
    p = out / "index.xlsx"; wb.save(p)
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    vs.sp_put_file(h, drive["id"], p, f"{FOLDER}/index - {FROM} to {TO}.xlsx")
    print("DONE downloaded", ok, "failed", bad)


if __name__ == "__main__":
    main()
