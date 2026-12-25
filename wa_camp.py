"""WhatsApp camp data - one list of unique numbers at 9 AM and one at 6 PM (17 Dec 2026).

Units (10): Adyar, Anna Nagar, Velachery, Neelangarai, Coimbatore, Madurai, Valasaravakkam and the three Vet on
Wheels units (Chennai, Coimbatore, Madurai). A customer belongs to the unit of the last bill: a Vet on Wheels bill
-> that Vet on Wheels unit.
Koramangala / Bangalore and Palavakkam lanes are ignored.

Each run (SLOT = AM or PM):
  1. Today's lanes per unit come from data/wa_camp_logic.xlsx (the camp calendar: "AM: DSxx ... PM: DSyy", or one
     code for the whole day). Madurai follows the Coimbatore lane and Valasaravakkam the Anna Nagar lane (not in the
     calendar). A date missing from the calendar uses the calendar row with the same day of the month.
  2. Customers come from VetBuddy billing in the database (vetbuddy.sales, 2019 onward). Unit = clinic of the
     customer's last bill (old bills without a clinic: the VetBuddy master workbooks, cached in SharePoint).
  3. One Excel file per unit, all with the same count (at most 10,000 / 10 = 1,000). Lane customers first, then the
     fill-up lanes DS13 (last visit 31-90 d), DS20 (consulted in 90 d), DS14 (91-180 d), DS15 (> 180 d), then any
     customer. A small unit is filled from its city, then from other clinics - see split_equal().
  4. Never: DND / opted out (Call Desk, the team's DND sheet, the two DND files), owners of a deceased pet, the exclusion
     list, Bangalore customers, invalid numbers, numbers in today's other list, numbers given in the last 4 days
     (NO_REPEAT, from 25 Dec 2026). The list size follows from that rule - see even_size(). check_lists() checks the
     finished files; if a rule is broken, nothing is stored or mailed.
  5. The files go to SharePoint (Sanchu Reports/WhatsApp Camp/<date>/<AM|PM> by unit/), by mail to WA_MAIL_TO and to
     the Camp Desk page (campdesk/). A send history (last 30 days) is kept in SharePoint.
Logs: counts only (public repo).
"""
import csv, datetime as dt, io, logging, math, os, re, smtplib, sys, time
from collections import defaultdict
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vetbuddy_sales_export as vs  # noqa: E402
import vetbuddy_sql as vq  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("wa_camp")
IST = ZoneInfo("Asia/Kolkata")
TARGET = int(os.environ.get("WA_TARGET", "10000"))            # the most numbers in one list
NO_REPEAT = int(os.environ.get("WA_NO_REPEAT_DAYS", "4"))     # user, 25 Dec 2026: a number given today stays out for the next 4 days
RULE_FROM = dt.date(2026, 12, 25)                             # the first lists under that rule
MAIL_TO = [x.strip() for x in os.environ.get("WA_MAIL_TO", "crm@sanchu.co.in").split(",") if x.strip()]
MAIL_CC = [x.strip() for x in os.environ.get("WA_MAIL_CC", "keerthana@sanchu.co.in,shenbagaraj@sanchu.co.in").split(",") if x.strip()]
STORE_SITE = os.environ.get("SP_CALLLOG_SITE_URL") or "https://sanchuhospital-my.sharepoint.com/personal/sanchureports_sanchu_co_in"
FOLDER = os.environ.get("WA_FOLDER", "Sanchu Reports/WhatsApp Camp")
OUT = Path(os.environ.get("OUTPUT_DIR", "out")); OUT.mkdir(parents=True, exist_ok=True)
UNITS = ["Adyar", "Anna Nagar", "Velachery", "Neelangarai", "Coimbatore", "Madurai", "Valasaravakkam",
         "Chennai Vet on Wheels", "Coimbatore Vet on Wheels", "Madurai Vet on Wheels"]
# units not in the calendar follow a calendar unit's lane (Vet on Wheels = home visits of that city)
MIRROR = {"Madurai": "Coimbatore", "Valasaravakkam": "Anna Nagar", "Chennai Vet on Wheels": "Adyar",
          "Coimbatore Vet on Wheels": "Coimbatore", "Madurai Vet on Wheels": "Coimbatore"}
FILL = ["DS13", "DS20", "DS14", "DS15"]
# 24 Dec 2026: a unit without enough customers of its own is filled from its city first
CITY = {u: ("Madurai" if "Madurai" in u else "Coimbatore" if "Coimbatore" in u else "Chennai") for u in UNITS}
BLR = re.compile(r"koramangala|whitefield|bangalore|bengaluru|indiranagar|hsr", re.I)

LANES = {
    "DS04": "Vaccine due: last vaccination 351-365 days ago",
    "DS05": "Deworming due: last deworming 60-365 days ago",
    "DS06": "Hairfall / skin: skin or coat billing in last 8 months, last visit 14+ days ago",
    "DS07": "Tick: tick test / tick bath / tick consult in last 12 months, no tick preventive in 60 days",
    "DS08": "Ear care: ear cleaning / ear-mite / medicated ear billed 30-120 days ago, no ear visit since",
    "DS09": "Dental: dental / scaling / teeth brushing billed before, none in 90 days",
    "DS10": "Long coat grooming: last haircut 25-45 days ago",
    "DS12": "New customer: first bill 3 or 14 days ago",
    "DS13": "Last visit 31-90 days ago",
    "DS14": "Last visit 91-180 days ago",
    "DS15": "Last visit more than 180 days ago",
    "DS17": "Premium: lifetime spend in the unit's top 10% with 3+ visit days, or 3+ pets",
    "DS19": "Boarding billed in last 12 months",
    "DS20": "Consulted at the unit in last 90 days",
    "DS23": "Free test camp: consulted in last 90 days",
    "DS25": "Grooming cycle: last bath / haircut 25-45 days ago or grooming in last 180 days",
    "DS26": "Hairfall / skin: skin or coat billing in last 8 months, last visit 14+ days ago",
    "DS27": "Digestive: GI items / stool test / GI diet billed in last 8 months",
    "DS28": "Hygiene gap: active in 180 days, no ear cleaning / nail trim / bath in 90 days",
}
ALIAS = {"DS01": "DS13", "DS02": "DS13", "DS21": "DS13", "DS22": "DS13", "DS06": "DS26"}  # no data for these -> fill-up

# ------------------------------------------------------------------ SQL: one row per phone
CATS = {
    "ear": r"(^|[^a-z])ear (clean|mite|flush)|ear cleaning|ear mite|ear flushing|ear & eye|ear diagnostic|epiotic|otic",
    "groom": r"bath|hair ?cut|grooming|groom|spa|de-?shedding|trimming",
    "haircut": r"hair ?cut|full grooming",
    "bath": r"bath",
    "nail": r"nail",
    "deworm": r"deworm|drontal|praziquantel|fenbendazole|albendazole|panacur|kiwof|endogard|milbemax|easypet",
    "vacc": r"vaccin|nobivac|rabies|dhpp|megavac|canigen|vanguard|recombitek|felocell|tricat|biocan|defensor",
    "tick": r"tick|flea|bravecto|nexgard|simparica|frontline|credelio|ehrlichia|babesia|4dx|snap test",
    "tickprev": r"bravecto|nexgard|simparica|frontline|credelio|fluralaner|spot ?on|tick collar|seresto|fipronil",
    "dental": r"dental|scaling|teeth|tooth",
    "boarding": r"boarding",
    "gi": r"gastro|ondansetron|emeset|pantop|ranitidine|famotidine|metronidazole|probiotic|stool|fecal|faecal|i/d|digest|sucralfate|vomit|diarr|rebagen|prazole",
    "skin": r"scraping|fungal|ketoconazole|medicated bath|dermat|apoquel|cytopoint|chlorhex|itraconazole|terbinafine|coat|omega|allerg|derm|skin",
    "consult": r"consult",
}
FEATURE_SQL = f"""
with s as (
  select right(regexp_replace(client_phone, '\\D', '', 'g'), 10) as phone, sale_date, client_name, patient_name, species, item_name,
         coalesce(clinic_unit, '') as clinic_unit, vow_unit, coalesce(amount, 0) as amount, coalesce(is_vow, false) as is_vow
  from vetbuddy.sales where client_phone is not null)
select phone,
       min(sale_date) first_visit, max(sale_date) last_visit,
       count(distinct sale_date) visit_days, round(sum(amount)) spend,
       count(distinct lower(patient_name)) pets,
       (array_agg(client_name order by sale_date desc))[1] customer,
       string_agg(distinct patient_name, ', ') filter (where sale_date >= current_date - 730) pet_names,
       string_agg(distinct species, ', ') filter (where sale_date >= current_date - 730) species,
       (array_agg(case when is_vow then 'VOW ' || coalesce(vow_unit, clinic_unit) else clinic_unit end order by sale_date desc)
          filter (where clinic_unit <> '' or is_vow))[1] db_unit,
       max(sale_date) filter (where clinic_unit <> '' or is_vow) db_unit_date,
       {", ".join(f"max(sale_date) filter (where item_name ~* '{rx}') last_{k}" for k, rx in CATS.items())},
       calldesk.is_blocked(phone) blocked
from s where phone ~ '^[6-9][0-9]{{9}}$'
group by phone
"""


def unit_name(u):
    u = str(u or "").strip()
    m = re.search(r"Hospital\s*[-,]\s*([A-Za-z0-9 ]+?)\s*\(", u)
    u = (m.group(1) if m else u).strip().lower()
    if BLR.search(u):
        return "BLR"
    if re.search(r"vet on wheels|\bvow\b|home visit", u):
        return ("Madurai Vet on Wheels" if "madurai" in u else
                "Coimbatore Vet on Wheels" if re.search(r"cbe|coimbatore", u) else "Chennai Vet on Wheels")
    for n in UNITS:
        if n.lower() in u:
            return n
    if "palavakkam" in u:
        return "Neelangarai"
    if "vadapalani" in u:            # closed clinics (user, 21 Dec 2026)
        return "Valasaravakkam"
    if "nungambakkam" in u:
        return "Anna Nagar"
    if "saibaba" in u or "cbe" in u:
        return "Coimbatore"
    return None


# ------------------------------------------------------------------ SharePoint helpers
def sp():
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    return h, vs.sp_drive(h, STORE_SITE, "Documents")


def sp_get(h, drive, path):
    r = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(path)}:/content", headers=h, timeout=300)
    return r.content if r.status_code == 200 else None


def sp_put(h, drive, local, path):
    vs.sp_ensure_folder(h, drive["id"], path.rsplit("/", 1)[0])
    return vs.sp_put_file(h, drive["id"], Path(local), path)


def old_unit_map(h, drive):
    """phone -> last clinic from the VetBuddy master workbooks (2019-2025 bills have no clinic in the database)."""
    path = f"{FOLDER}/_cache/old_unit_map.tsv"
    b = sp_get(h, drive, path)
    if b is None:
        log.info("building the old clinic map from the master workbooks (first run only)")
        import tools.phone_units as pu
        mh = {"Authorization": f"Bearer {vs.graph_token()}"}
        mdrive = vs.sp_drive(mh, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)
        folder = vs.SP_MASTER_PATH.strip("/").rsplit("/", 1)[0]
        r = requests.get(f"{vs.GRAPH}/drives/{mdrive['id']}/root:/{quote(folder)}:/children?$top=999&$select=name,id",
                         headers=mh, timeout=60)
        r.raise_for_status()
        files = [it for it in r.json()["value"] if re.search(r"vetbuddy master data", it["name"], re.I)
                 and it["name"].lower().endswith(".xlsx") and "live" not in it["name"].lower()]
        acc = {}
        for f in sorted(files, key=lambda f: f["name"]):
            p = OUT / "m.xlsx"
            with requests.get(f"{vs.GRAPH}/drives/{mdrive['id']}/items/{f['id']}/content", headers=mh, stream=True, timeout=900) as resp:
                resp.raise_for_status()
                with open(p, "wb") as fh:
                    for blk in resp.iter_content(1 << 20):
                        fh.write(blk)
            pu.scan(p, acc); p.unlink()
        lp = OUT / "old_unit_map.tsv"
        with open(lp, "w") as fh:
            for ph, (d, u, us) in acc.items():
                fh.write("\t".join([ph, u, d.isoformat(), "|".join(sorted(us))]) + "\n")
        h2, drive2 = sp()
        sp_put(h2, drive2, lp, path)
        b = lp.read_bytes()
    m = {}
    for line in b.decode().splitlines():
        p = line.split("\t")
        if len(p) >= 3:
            m[p[0]] = (p[1], dt.date.fromisoformat(p[2]), p[3] if len(p) > 3 else "")
    log.info("old clinic map: %d numbers", len(m))
    return m


# ------------------------------------------------------------------ never: DND, opted out, deceased (user, 25 Dec 2026)
BLOCK_SQL = r"""
with s as (select distinct right(regexp_replace(client_phone, '\D', '', 'g'), 10) p, lower(trim(client_name)) c,
                  lower(trim(patient_name)) n, substring(client_id from '\(([^)]*)\)') pid
             from vetbuddy.sales where client_phone is not null),
     d as (select pet_id, lower(trim(client_name)) c, lower(trim(pet_name)) n from calldesk.deceased_pets)
select case when reason = 'dnd' then 'DND / opted out' else 'exclusion list' end,
       right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.exclusions
union select 'DND / opted out', right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.queue where outcome = 'dnd'
union select 'deceased pet', right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.deceased_map
union select 'deceased pet', right(regexp_replace(phone, '\D', '', 'g'), 10) from calldesk.deceased_marked where phone is not null
union select case when t ~* @dead then 'deceased pet' else 'DND / opted out' end, right(regexp_replace(phone, '\D', '', 'g'), 10)
      from (select phone, concat_ws(' ', note, try_note) t from calldesk.queue where coalesce(note, try_note) is not null
            union all select phone, concat_ws(' ', disposition, notes) from calldesk.calls where coalesce(disposition, notes) is not null
            union all select phone, cancel_reason from calldesk.appointments where cancel_reason is not null) x
      where t ~* @dead or t ~* @dnd       -- agents' notes: "pet passed away", "don't call"
union select 'deceased pet', s.p from s join d on d.pet_id = s.pid
union select 'deceased pet', s.p from s join d on d.c = s.c and d.n = s.n where d.c <> '' and d.n <> ''
"""
BLOCK_SQL = BLOCK_SQL.replace("@dead", r"'\m(deceased|expired|expried|passed ?away|died|dead|demise|death|euthan\w*)\M'").replace(
    "@dnd", r"'\mdnd\M|do ?n.?o?t (call|disturb|contact|message|msg)|stop (calling|call|messag|msg|sending)|not to (call|disturb|message)|unsubscribe|opt(ed)? ?out'")
DND_FILES = [("https://sanchuhospital-my.sharepoint.com/personal/keerthana_sanchu_co_in", "DND Report.xlsx"),
             ("https://sanchuhospital-my.sharepoint.com/personal/keerthana_sanchu_co_in", "DND Customers Data.xlsx")]


def mobiles(v):
    """The Indian mobile numbers in one Excel cell."""
    t = re.sub(r"\.0+$", "", str(v)) if v is not None else ""
    d = re.sub(r"\D", "", t)
    if re.fullmatch(r"(91|0)?[6-9]\d{9}", d):
        return [d[-10:]]
    return [re.sub(r"\D", "", x) for x in re.findall(r"(?<!\d)(?:\+?91[\s-]?|0)?([6-9]\d{4}[\s-]?\d{5})(?!\d)", t)]


def dnd_files(h, drive, dry):
    """The numbers in the team's DND files, read at every run: the DND sheet the Call Desk also uses, and the two files in
    Keerthana's OneDrive ("Stop messaging this number"). A file that cannot be opened: its last good copy is used."""
    import base64
    import openpyxl
    from calldesk_sheet_sync import DND_SHEET, DND_URL
    tok = "u!" + base64.urlsafe_b64encode(DND_URL.encode()).decode().rstrip("=")
    books = [("team DND sheet", lambda: f"{vs.GRAPH}/shares/{tok}/driveItem/content", DND_SHEET)]
    for site, name in DND_FILES:
        books.append((name, lambda site=site, name=name:
                      f"{vs.GRAPH}/drives/{vs.sp_drive(h, site, 'Documents')['id']}/root:/{quote(name)}:/content", None))
    path = f"{FOLDER}/_cache/dnd_files.tsv"; kept = defaultdict(set)
    for line in (sp_get(h, drive, path) or b"").decode().splitlines():
        b, _, p = line.partition("\t"); kept[b].add(p)
    got = {}
    for name, url, sheet in books:
        try:
            r = requests.get(url(), headers=h, timeout=300); r.raise_for_status()
            wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True, data_only=True)
            got[name] = {p for ws in ([wb[sheet]] if sheet else wb.worksheets) for row in ws.iter_rows(values_only=True)
                         for c in row for p in mobiles(c)}
            if not got[name]:
                raise ValueError("no numbers in it")
            log.info("DND file read: %s, %d numbers", name, len(got[name]))
        except Exception as e:  # noqa: BLE001
            log.warning("DND file not read: %s (%s) - using the last copy, %d numbers", name, type(e).__name__, len(kept[name]))
            got[name] = kept[name]
    if not dry and got != dict(kept):
        lp = OUT / "dnd_files.tsv"; lp.write_text("".join(f"{b}\t{p}\n" for b in got for p in sorted(got[b])))
        sp_put(h, drive, lp, path); lp.unlink()
    return set().union(*got.values())


def blocked_numbers(h, drive, cur, dry=False):
    """phone -> why it may never come (every source, read at each run)."""
    cur.execute(BLOCK_SQL)
    out = {}
    for kind, ph in cur.fetchall():
        if kind != "exclusion list" or ph not in out:
            out[ph] = kind
    for ph in dnd_files(h, drive, dry):
        out.setdefault(ph, "DND / opted out (only in the DND files)")
    return out


def list_numbers(h, drive, day, slot):
    """The numbers in a list that went out, read from its Excel in SharePoint (a second source beside the history)."""
    import openpyxl
    b = sp_get(h, drive, f"{FOLDER}/{day:%Y-%m-%d}/WhatsApp camp {day:%d-%m-%Y} {slot} ({'9 AM' if slot == 'AM' else '6 PM'}).xlsx")
    if b is None:
        return set()
    ws = openpyxl.load_workbook(io.BytesIO(b), read_only=True)["Numbers"]
    return {str(r[2]) for r in ws.iter_rows(min_row=2, max_col=3, values_only=True) if r[2]}


# ------------------------------------------------------------------ calendar
def lanes_for(day, slot):
    import openpyxl
    ws = openpyxl.load_workbook(Path(__file__).with_name("data") / "wa_camp_logic.xlsx", read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(c or "").strip() for c in rows[0]]
    pick = None
    for r in rows[1:]:
        d = r[0].date() if isinstance(r[0], dt.datetime) else r[0]
        if d == day:
            pick = r; break
    if pick is None:   # not in the calendar: same day of the month
        pick = next((r for r in rows[1:] if isinstance(r[0], (dt.date, dt.datetime)) and r[0].day == day.day), rows[1])
        log.info("date not in the calendar - using the row of day %s", pick[0])
    theme = str(pick[1] or "")
    out = {}
    for u in UNITS:
        col = MIRROR.get(u, u)
        txt = str(pick[hdr.index(col)] or "") if col in hdr else ""
        part = txt
        if re.search(r"\bAM\s*:", txt) or re.search(r"\bPM\s*:", txt):
            m = re.search(rf"\b{slot}\s*:(.*?)(?=\b(?:AM|PM)\s*:|$)", txt, re.S)
            part = m.group(1) if m else ""
        first = part.strip().split("\n")[0]
        codes = [ALIAS.get(c, c) for c in re.findall(r"DS\d{2}", first)]
        out[u] = [c for c in dict.fromkeys(codes) if c in LANES]
    return theme, out


# ------------------------------------------------------------------ cohorts
def in_lane(code, f, today, p90):
    d = lambda k: f.get(k)  # noqa: E731
    age = lambda k: (today - d(k)).days if d(k) else None  # noqa: E731
    lv = age("last_visit")
    if code == "DS04":
        a = age("last_vacc"); return a is not None and 351 <= a <= 365 and lv <= 365
    if code == "DS05":
        a = age("last_deworm"); return a is not None and 60 <= a <= 365
    if code == "DS26":
        a = age("last_skin"); return a is not None and a <= 240 and lv >= 14
    if code == "DS07":
        a, b = age("last_tick"), age("last_tickprev"); return a is not None and a <= 365 and (b is None or b > 60)
    if code == "DS08":
        a = age("last_ear"); return a is not None and 30 <= a <= 120
    if code == "DS09":
        a = age("last_dental"); return a is not None and a > 90
    if code == "DS10":
        a = age("last_haircut"); return a is not None and 25 <= a <= 45
    if code == "DS12":
        a = age("first_visit"); return a in (2, 3, 4, 13, 14, 15)
    if code == "DS13":
        return 31 <= lv <= 90
    if code == "DS14":
        return 91 <= lv <= 180
    if code == "DS15":
        return lv > 180
    if code == "DS17":
        return (f["spend"] >= p90.get(f["unit"], 1e12) and f["visit_days"] >= 3) or f["pets"] >= 3
    if code == "DS19":
        a = age("last_boarding"); return a is not None and a <= 365
    if code in ("DS20", "DS23"):
        a = age("last_consult"); return a is not None and a <= 90
    if code == "DS25":
        a = age("last_groom"); return a is not None and (25 <= a <= 45 or a <= 180)
    if code == "DS27":
        a = age("last_gi"); return a is not None and a <= 240
    if code == "DS28":
        gap = [age(k) for k in ("last_ear", "last_nail", "last_bath")]
        return lv <= 180 and all(a is None or a > 90 for a in gap)
    return False


def lane_sort_key(code, f, today):
    k = {"DS13": "last_visit", "DS14": "last_visit", "DS15": "last_visit", "DS20": "last_consult", "DS23": "last_consult",
         "DS08": "last_ear", "DS25": "last_groom", "DS27": "last_gi", "DS26": "last_skin", "DS19": "last_boarding"}.get(code, "last_visit")
    return -(f.get(k) or dt.date(2000, 1, 1)).toordinal()


def even_size(free, given, today, lists_today):
    """The biggest list that can be kept up day after day under the no-repeat rule.
    free: numbers that may come now; given: day -> numbers given that day, still held back (they return NO_REPEAT + 1 days
    later); lists_today: lists still to make today, this one included. Two lists on every later day."""
    best, have, lists = free / lists_today, free, lists_today
    for j in range(1, NO_REPEAT + 1):
        have += given.get(today + dt.timedelta(days=j - NO_REPEAT - 1), 0); lists += 2
        best = min(best, have / lists)
    return best


def split_equal(ranked, pace, last_sent, quota, today):
    """The same count for every unit's file (user, 24 Dec 2026).

    ranked: unit -> its customers that may come, in order [(customer, lane, kind)]; pace: unit -> how many of its customers
    one list may use, so that a small unit has own customers in every list. Returns unit -> [(customer, lane, kind, source)]
    and the steps for the log. A unit without enough customers is filled from its city, then from the clinics with the most
    left. In each step the longest without a message comes first (matters only until 29 Dec 2026, for numbers given before
    RULE_FROM; after that every number that may come has been left alone for the full NO_REPEAT days)."""
    files, chosen, used, steps = {u: [] for u in ranked}, set(), defaultdict(int), []

    def free(d, gap, paced):
        out = [x for x in ranked[d] if x[0]["phone"] not in chosen
               and (x[0]["phone"] not in last_sent or (today - last_sent[x[0]["phone"]]).days > gap)]
        return out[:max(0, pace[d] - used[d])] if paced else out

    def fill(src, gap, paced):
        before = len(chosen)
        for u in ranked:
            donors = [u] if src == "own" else [d for d in ranked if d != u and (CITY[d] == CITY[u]) == (src == "city")]
            while donors and len(files[u]) < quota:
                left = {d: free(d, gap, paced) for d in donors}
                d = max(donors, key=lambda d: len(left[d]))         # always from the clinic with the most left
                if not left[d]:
                    break
                n = quota - len(files[u])
                for x in left[d][:n if src == "own" else min(n, 100)]:
                    chosen.add(x[0]["phone"]); used[d] += 1; files[u].append((*x, src))
        if len(chosen) > before:
            steps.append((src, gap, paced, len(chosen) - before))

    for paced in (True, False):                 # over the pace only if a file is still short
        for src in ("own", "city", "other"):
            for gap in range(NO_REPEAT, 0, -1):     # longest without a message first
                fill(src, gap, paced)
    for src in ("own", "city", "other"):        # a message yesterday (only possible until 25 Dec 2026): the last resort
        fill(src, 0, False)
    return files, steps


def check_lists(files, blocked, other_list, recent, quota):
    """The user's rules, checked on the finished files. Any miss stops the run: nothing is stored or mailed."""
    phones = [x[0]["phone"] for u in files for x in files[u]]; ps = set(phones)
    miss = {"twice in the files": len(phones) - len(ps), "in today's other list": len(ps & other_list),
            f"given in the last {NO_REPEAT} days": len(ps & recent), "DND / opted out / deceased / excluded": len(ps & set(blocked)),
            "files with another count": sum(1 for v in files.values() if len(v) != quota),
            "not a valid mobile number": sum(1 for p in ps if not re.fullmatch(r"[6-9]\d{9}", p))}
    log.info("CHECK %d numbers in %d files of %d: %s", len(phones), len(files), quota, miss)
    if any(miss.values()) or not phones:
        raise RuntimeError(f"the lists break a rule - nothing stored, nothing mailed: {miss}")


# ------------------------------------------------------------------ main
MAX_WAIT_MIN = 340      # a GitHub job may run 6 hours


def wait_until(hhmm):
    """Sleep until hh:mm IST. False = more than MAX_WAIT_MIN away: this run stops and a later one does the list."""
    now = dt.datetime.now(IST); hh, mm = map(int, hhmm.split(":"))
    left = (now.replace(hour=hh, minute=mm, second=0, microsecond=0) - now).total_seconds()
    if left > MAX_WAIT_MIN * 60:
        log.info("%s IST is %.1f hours away - a later run does it", hhmm, left / 3600); return False
    if left > 0:
        log.info("waiting until %s IST", hhmm); time.sleep(left)
    return True


def main():
    # 25 Dec 2026: GitHub's timers come 6 to 7 hours late, so a run after 12 noon is for the evening list
    slot = os.environ.get("SLOT", "").upper() or ("AM" if dt.datetime.now(IST).hour < 12 else "PM")
    at = os.environ.get("WAIT_UNTIL", "") or ("09:00" if slot == "AM" else "18:00")
    if os.environ.get("WAIT", "1") == "1" and not wait_until(at):
        return
    now = dt.datetime.now(IST); today = now.date()
    dry = os.environ.get("DRY", "").lower() in ("1", "true")
    h, drive = sp()
    day_folder = f"{FOLDER}/{today:%Y-%m-%d}"
    xname = f"WhatsApp camp {today:%d-%m-%Y} {slot} ({'9 AM' if slot == 'AM' else '6 PM'}).xlsx"
    if not dry and os.environ.get("FORCE", "").lower() not in ("1", "true") and sp_get(h, drive, f"{day_folder}/{xname}") is not None:
        log.info("%s %s already done - nothing to do", today, slot); return

    theme, lanes = lanes_for(today, slot)
    log.info("%s %s - %s", today, slot, theme)
    for u in UNITS:
        log.info("  %-15s lanes %s", u, ", ".join(lanes[u]) or "(none - fill-up only)")

    # history (last 30 days)
    hist = defaultdict(set)   # phone -> dates
    sent_today_other = set()
    hb = sp_get(h, drive, f"{FOLDER}/_cache/history.csv")
    hrows = []
    if hb:
        for r in csv.reader(io.StringIO(hb.decode())):
            if len(r) >= 3 and r[0] != "phone":
                d = dt.date.fromisoformat(r[1])
                if d == today and r[2] == slot:   # a forced re-run replaces this slot's earlier list
                    continue
                if (today - d).days <= 30:
                    hrows.append(r); hist[r[0]].add(d)
                    if d == today and r[2] != slot:
                        sent_today_other.add(r[0])
    # the lists themselves, read back from SharePoint: today's other list and every list of the last NO_REPEAT days
    recent = set()
    for back in range(NO_REPEAT + 1):
        d = today - dt.timedelta(days=back)
        for sl in ("AM", "PM"):
            if d < RULE_FROM or (back == 0 and sl == slot):
                continue
            got = list_numbers(h, drive, d, sl)
            for p in got:
                hist[p].add(d)
            (sent_today_other if back == 0 else recent).update(got)
    recent |= {p for p, ds in hist.items() if any(d >= RULE_FROM and 0 < (today - d).days <= NO_REPEAT for d in ds)}
    log.info("history: %d sends in 30 days; held back: %d in today's other list, %d given in the last %d days (rule from %s)",
             len(hrows), len(sent_today_other), len(recent), NO_REPEAT, RULE_FROM)

    old = old_unit_map(h, drive)
    feats = []
    with vq.connect() as con:
        con.read_only = True
        with con.cursor() as cur:
            cur.execute("set statement_timeout = '20min'")
            cur.execute(FEATURE_SQL)
            cols = [c.name for c in cur.description]
            for row in cur:
                feats.append(dict(zip(cols, row)))
            blocked = blocked_numbers(h, drive, cur, dry)
    log.info("customers in billing: %d; numbers on a DND / deceased / exclusion list: %d", len(feats), len(blocked))

    last_sent = {p: max(ds) for p, ds in hist.items() if ds}
    pool, why, held = [], defaultdict(int), defaultdict(lambda: defaultdict(int))     # held: unit -> day given -> numbers
    for f in feats:
        o = old.get(f["phone"])
        u = unit_name(f["db_unit"]) if f["db_unit"] else None
        if (u is None or (o and f["db_unit_date"] and o[1] > f["db_unit_date"])) and o:
            u = unit_name(o[0])
        if o and BLR.search(o[0]):     # last old visit in Bangalore
            u = "BLR" if not f["db_unit"] else u
        f["unit"] = u
        if f["blocked"] or f["phone"] in blocked:
            why[blocked.get(f["phone"], "blocked in the Call Desk")] += 1; f["blocked"] = True; continue
        if u == "BLR":
            why["Bangalore"] += 1; continue
        if u not in UNITS:
            why["other / unknown unit"] += 1; continue
        if f["phone"] in sent_today_other:
            why["in today's other list"] += 1; held[u][today] += 1; continue
        if f["phone"] in recent:
            why[f"given in the last {NO_REPEAT} days"] += 1; held[u][last_sent[f["phone"]]] += 1; continue
        pool.append(f)
    log.info("may come now: %d; left out: %s", len(pool), dict(why))
    if sent_today_other:
        log.info("today's other list: %d of its numbers are on a DND / deceased / exclusion list now", len(sent_today_other & set(blocked)))
    ls = defaultdict(lambda: defaultdict(int))
    for f in pool:
        ls[f["unit"]][f"{last_sent[f['phone']]:%d-%m}" if f["phone"] in last_sent else "none"] += 1
    log.info("last message of the numbers that may come: %s", {u: dict(sorted(v.items())) for u, v in ls.items()})
    yr = defaultdict(lambda: [0, 0])
    for f in feats:
        y = f["first_visit"].year
        yr[y][0] += 1
    for f in pool:
        yr[f["first_visit"].year][1] += 1
    log.info("coverage by year of FIRST bill (all numbers / eligible): %s", {y: tuple(v) for y, v in sorted(yr.items())})
    eu = defaultdict(int)
    for f in pool:
        eu[f["unit"]] += 1
    log.info("may come now, by unit: %s; held back: %s", dict(eu), {u: {f"{d:%d-%m}": n for d, n in sorted(v.items())} for u, v in held.items()})
    unk = defaultdict(int)
    for f in feats:
        if not f["blocked"] and f["unit"] not in UNITS and f["unit"] != "BLR":
            o = old.get(f["phone"])
            unk[(f["db_unit"] or (o[0] if o else "no clinic found"))[:40]] += 1
    log.info("not in a unit (top 12): %s", sorted(unk.items(), key=lambda x: -x[1])[:12])

    spends = defaultdict(list)
    for f in pool:
        spends[f["unit"]].append(f["spend"] or 0)
    p90 = {u: sorted(v)[int(len(v) * 0.9)] if v else 0 for u, v in spends.items()}

    # 24 Dec 2026 (user): every unit's file has the SAME count. 25 Dec 2026 (user): no number again within 4 days - so a list
    # is as big as the customer base can keep up (about usable numbers / 10), at most TARGET.
    lists_today, everyone = (2 if slot == "AM" else 1), defaultdict(int)
    for v in held.values():
        for d, n in v.items():
            everyone[d] += n
    size = min(TARGET, even_size(len(pool), everyone, today, lists_today))
    quota = int(size) // len(UNITS)
    pace = {u: math.ceil(even_size(eu[u], held[u], today, lists_today)) for u in UNITS}
    log.info("list size %d = %d files of %d; own customers per list at most %s", quota * len(UNITS), len(UNITS), quota, pace)
    # Each unit's own queue = its lane customers first, then the fill-up lanes, then any other customer (most recent first).
    ranked = {}
    for u in UNITS:
        mine, q, seen = [f for f in pool if f["unit"] == u], [], set()
        for kind, codes in [("lane", lanes[u])] + [("fill", [c]) for c in FILL] + [("fill", ["ANY"])]:
            for c in codes:
                if c == "ANY":
                    sel = sorted(mine, key=lambda f: -f["last_visit"].toordinal())
                else:
                    sel = sorted([f for f in mine if in_lane(c, f, today, p90)], key=lambda f, c=c: lane_sort_key(c, f, today))
                for f in sel:
                    if f["phone"] not in seen:
                        seen.add(f["phone"]); q.append((f, c, kind))
        ranked[u] = q
    files, steps = split_equal(ranked, pace, last_sent, quota, today)
    for src, gap, paced, n in steps:
        log.info("filled from %-5s, no message in the last %d day(s)%s: %5d numbers", src, gap, "" if paced else ", over the pace", n)
    picked = [(f, c, k) for u in UNITS for f, c, k, _ in files[u]]
    check_lists(files, blocked, sent_today_other, recent, quota)
    short = defaultdict(int)
    for f, _, _ in picked:
        if f["phone"] in last_sent and (today - last_sent[f["phone"]]).days <= NO_REPEAT:
            short[(today - last_sent[f["phone"]]).days] += 1
    log.info("total %d numbers; given before %s and back after fewer than %d days: %s", len(picked), RULE_FROM, NO_REPEAT + 1, dict(short) or "none")

    src_n = {u: {k: sum(1 for x in files[u] if x[3] == k) for k in ("own", "city", "other")} for u in UNITS}
    cnt = defaultdict(lambda: defaultdict(int))
    for u in UNITS:
        for f, c, k, _ in files[u]:
            cnt[u][c] += 1
        log.info("  %-24s %5d  own %d, same city %d, other clinics %d  %s", u, len(files[u]), src_n[u]["own"],
                 src_n[u]["city"], src_n[u]["other"], dict(cnt[u]))

    # ---- Excel
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Numbers"
    hdr = ["S.No", "Unit", "Phone", "WhatsApp number", "Customer", "Pets", "Species", "Lane", "Why this customer", "Last visit"]
    def line(i, u, f, c, src):          # Unit = the customer's own clinic; a borrowed number says so
        why = LANES.get(c, "Any active customer of the unit (fill-up)")
        return [i, f["unit"], f["phone"], "91" + f["phone"], f["customer"] or "", f["pet_names"] or "", f["species"] or "",
                c if c != "ANY" else "Fill-up", why if src == "own" else f"Filled from {f['unit']}: {why}",
                f["last_visit"].strftime("%d-%m-%Y")]
    ws.append(hdr + ["In the file of"])
    i = 0
    for u in UNITS:
        for f, c, k, src in files[u]:
            i += 1; ws.append(line(i, u, f, c, src) + [u])
    for cell in ws[1]:
        cell.font = Font(name="Arial", bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1F6F5C")
    for col, w in zip("ABCDEFGHIJK", (7, 24, 13, 15, 26, 26, 14, 9, 70, 11, 24)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"; ws.auto_filter.ref = ws.dimensions
    s2 = wb.create_sheet("Summary")
    s2.append([f"WhatsApp camp data - {today:%d %b %Y} {'9 AM' if slot == 'AM' else '6 PM'}"]); s2.append([theme]); s2.append([])
    s2.append(["File", "Lanes today", "Numbers", "Own customers", "Same city", "Other clinics"])
    for u in UNITS:
        s2.append([u, ", ".join(lanes[u]) or "-", len(files[u]), src_n[u]["own"], src_n[u]["city"], src_n[u]["other"]])
    s2.append(["Total", "", len(picked)])
    s2.append([]); s2.append(["Left out: DND / opted out, owners of a deceased pet, exclusion list, Bangalore, Koramangala, invalid numbers, "
                              f"numbers in today's other list, numbers given in the last {NO_REPEAT} days (rule from {RULE_FROM:%d-%m-%Y})."])
    s2.append(["Not in the camp calendar: Madurai, Coimbatore VOW and Madurai VOW use the Coimbatore lane, Valasaravakkam the Anna Nagar lane, Chennai VOW the Adyar lane."])
    s2.column_dimensions["A"].width = 18; s2.column_dimensions["B"].width = 24
    xp = OUT / xname; wb.save(xp)

    # 24 Dec 2026: one file per unit (each Vet on Wheels lane is its own file) - same columns, numbered from 1
    unit_files = []
    for u in UNITS:
        if not files[u]:
            continue
        uw = openpyxl.Workbook(); us = uw.active; us.title = "Numbers"; us.append(hdr)
        for i, (f, c, k, src) in enumerate(files[u], 1):
            us.append(line(i, u, f, c, src))
        for cell in us[1]:
            cell.font = Font(name="Arial", bold=True, color="FFFFFF"); cell.fill = PatternFill("solid", fgColor="1F6F5C")
        for col, w in zip("ABCDEFGHIJ", (7, 24, 13, 15, 26, 26, 14, 9, 70, 11)):
            us.column_dimensions[col].width = w
        us.freeze_panes = "A2"; us.auto_filter.ref = us.dimensions
        un = f"{u} - WhatsApp camp {today:%d-%m-%Y} {slot} ({'9 AM' if slot == 'AM' else '6 PM'}).xlsx"
        up = OUT / un; uw.save(up); unit_files.append((u, un, up, len(files[u])))
    log.info("unit files: %d", len(unit_files))

    if dry:
        log.info("DRY: %d numbers built, not stored / sent", len(picked)); return
    for u, un, up, n in unit_files:
        sp_put(h, drive, up, f"{day_folder}/{slot} by unit/{un}")
    link = sp_put(h, drive, xp, f"{day_folder}/{xname}").get("webUrl", "")
    hp = OUT / "history.csv"
    with open(hp, "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["phone", "date", "slot", "lane"]); w.writerows(hrows)
        w.writerows([[f["phone"], today.isoformat(), slot, c] for f, c, k in picked])
    sp_put(h, drive, hp, f"{FOLDER}/_cache/history.csv")
    log.info("stored in SharePoint (%s), history updated", day_folder)

    # ---- mail: Outlook (Microsoft Graph, needs the app permission Mail.Send) first, Gmail SMTP as the fallback
    body_lines = None
    pw = "".join(os.environ.get("GMAIL_APP_PASSWORD", "").split())
    user = "".join(os.environ.get("GMAIL_USER", "").split()) or "sanchumarketing@gmail.com"
    msg = EmailMessage()
    msg["Subject"] = f"WhatsApp camp data - {today:%d %b %Y} {'9 AM' if slot == 'AM' else '6 PM'} - {len(picked):,} numbers"
    msg["From"] = user; msg["To"] = ", ".join(MAIL_TO); msg["Cc"] = ", ".join(MAIL_CC)
    lines = [f"Hi,\n\nAttached: {len(picked):,} unique numbers for today's {'morning' if slot == 'AM' else 'evening'} WhatsApp camp, one file per unit.",
             f"Theme: {theme}\n"] + [
                 f"  {u}: {len(files[u]):,}" + ("" if src_n[u]["own"] == len(files[u]) else
                 f" (own {src_n[u]['own']:,}" + (f", same city {src_n[u]['city']:,}" if src_n[u]["city"] else "")
                 + (f", other clinics {src_n[u]['other']:,}" if src_n[u]["other"] else "") + ")") for u in UNITS] + [
             "\nEvery file has the same count. The Unit column shows each customer's own clinic, also for the filled numbers.",
             "\nRemoved: DND and opted-out numbers, owners of a deceased pet, Bangalore customers.",
             f"No number is in both of today's lists, and a number given today does not come again for {NO_REPEAT} days (rule from {RULE_FROM:%d %b %Y}).",
             f"With this rule our customer base allows about {quota * len(UNITS):,} numbers per list.",
             f"SharePoint copy: {link}", "\n- Sanchu Reports (automatic)"]
    msg.set_content("\n".join(lines))
    for u, un, up, n in unit_files:
        msg.add_attachment(up.read_bytes(), maintype="application", subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=un)
    sender = os.environ.get("OUTLOOK_SENDER", "dataanalyst@sanchu.co.in")
    import base64
    payload = {"message": {"subject": msg["Subject"], "body": {"contentType": "Text", "content": "\n".join(lines)},
                           "toRecipients": [{"emailAddress": {"address": a}} for a in MAIL_TO],
                           "ccRecipients": [{"emailAddress": {"address": a}} for a in MAIL_CC],
                           "attachments": [{"@odata.type": "#microsoft.graph.fileAttachment", "name": un,
                                            "contentBytes": base64.b64encode(up.read_bytes()).decode()} for u, un, up, n in unit_files]},
               "saveToSentItems": True}
    for attempt in range(4):
        r = requests.post(f"{vs.GRAPH}/users/{sender}/sendMail", headers={"Authorization": f"Bearer {vs.graph_token()}"}, json=payload, timeout=120)
        if r.status_code == 202:
            log.info("mail sent from Outlook (%s) to %d recipient(s)", sender, len(MAIL_TO)); return
        if r.status_code not in (429, 500, 502, 503, 504):
            break
        log.warning("Outlook answered %d - trying again", r.status_code); time.sleep(20 * (attempt + 1))
    log.warning("Outlook send not allowed yet (%s) - trying Gmail", r.status_code)
    if len(pw) != 16:
        raise RuntimeError(f"GMAIL_APP_PASSWORD has {len(pw)} letters - a Gmail app password has 16. File is in SharePoint, mail not sent.")
    for attempt in range(4):
        try:
            if attempt % 2 == 0:
                with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as m:
                    m.login(user, pw); m.send_message(msg)
            else:
                with smtplib.SMTP("smtp.gmail.com", 587, timeout=60) as m:
                    m.ehlo(); m.starttls(); m.ehlo(); m.login(user, pw); m.send_message(msg)
            log.info("mail sent to %d recipient(s)", len(MAIL_TO)); return
        except smtplib.SMTPAuthenticationError as e:
            raise RuntimeError("Gmail refused the login - check GMAIL_APP_PASSWORD") from e
        except Exception as e:  # noqa: BLE001
            log.warning("mail attempt %d failed: %s", attempt + 1, type(e).__name__); time.sleep(10 * (attempt + 1))
    raise RuntimeError("mail could not be sent")


if __name__ == "__main__":
    main()
