#!/usr/bin/env python3
"""
4 Dec 2026: compact old VetBuddy history (30 Jul 2019 - 19 Dec 2025) - one row per PET, not every bill line.
  1. Removes the old bill lines partly loaded into vetbuddy.sales by the cancelled full load on 4 Dec
     (rows before 20 Dec 2025 - the daily data from 20 Dec 2025 is not touched).
  2. Reads "Sanchu Reports/Vetbuddy Master Data.xlsx" (SharePoint) and keeps per pet: owner, phone, unit, first/last
     visit, visits, spend, and the last vaccination / deworming / bath / haircut / consultation / boarding.
  3. Loads it into vetbuddy.sales_old_pets (replaced each run). vetbuddy.sales_old_summary (per phone) stays as it is.
Counts only in the log (public repo).  --check: read and count, change nothing.
"""
import collections, datetime as dt, logging, os, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SP_MASTER_PATH"] = (os.environ.get("HISTORY_PATH") or "Sanchu Reports/Vetbuddy Master Data.xlsx").strip("/")
import vetbuddy_sales_export as vx  # noqa: E402
import vetbuddy_sql as vs  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s")
log = logging.getLogger("oldpets")
CUTOFF = dt.date(2025, 12, 20)
PET_RE = re.compile(r"\(([^)]*)\)")
COLS = ["pet_key", "phone", "client_name", "client_id", "pet_name", "species", "breed", "dob_text", "unit",
        "first_visit", "last_visit", "visit_days", "spend", "last_service",
        "vaccinations", "first_vaccination", "last_vaccination", "last_vaccine",
        "last_deworm", "baths", "last_bath", "haircuts", "last_haircut", "consultations", "last_consultation", "last_boarding"]
DDL = """create table if not exists vetbuddy.sales_old_pets (
  pet_key text primary key, phone text, client_name text, client_id text, pet_name text, species text, breed text,
  dob_text text, unit text, first_visit date, last_visit date, visit_days int, spend int, last_service text,
  vaccinations smallint, first_vaccination date, last_vaccination date, last_vaccine text, last_deworm date,
  baths smallint, last_bath date, haircuts smallint, last_haircut date, consultations smallint, last_consultation date,
  last_boarding date)"""


def phone10(v):
    d = re.sub(r"\D", "", str(v or ""))[-10:]
    return d if re.fullmatch(r"[6-9]\d{9}", d) else None


def main():
    check = "--check" in sys.argv
    h = {"Authorization": f"Bearer {vx.graph_token()}"}
    local = vx.OUTPUT_DIR / "_history" / "old_master.xlsx"
    vx.sp_download_master(h, vx.sp_drive(h, vx.SP_MASTER_SITE_URL, vx.SP_MASTER_LIBRARY), local)
    it = vs.iter_master_rows(local)
    header = list(next(it))
    header = [x if i < 2 or str(x or "").strip().lower() != "date" else f"{x} (copy)" for i, x in enumerate(header)]
    scan = vs.iter_master_rows(local); next(scan)
    vow_inv = vs.vow_invoice_set(header, scan)
    P = {}
    days = collections.defaultdict(set)
    n = 0
    for vals in it:
        if all(v in (None, "") for v in vals):
            continue
        r = vs.to_record(header, vals, vow_inv)
        if r is None:
            continue
        d = dt.date.fromisoformat(r["sale_date"])
        if d >= CUTOFF:
            continue
        n += 1
        cid = r.get("client_id") or ""
        m = PET_RE.search(cid)
        key = m.group(1).strip() if m and m.group(1).strip() else f"{phone10(r.get('client_phone')) or cid}|{(r.get('patient_name') or '').strip().lower()}"
        p = P.get(key)
        if p is None:
            p = P[key] = {c: None for c in COLS}
            p.update(pet_key=key, visit_days=0, spend=0.0, vaccinations=0, baths=0, haircuts=0, consultations=0)
        sc = (r.get("plan_subcategory") or "").strip().lower()
        item = (r.get("item_name") or "")[:120]
        if p["last_visit"] is None or d >= p["last_visit"]:
            p.update(last_visit=d, phone=phone10(r.get("client_phone")) or p["phone"], client_name=(r.get("client_name") or p["client_name"] or "")[:80],
                     client_id=cid[:60], pet_name=(r.get("patient_name") or p["pet_name"] or "")[:60], species=r.get("species") or p["species"],
                     breed=r.get("breed") or p["breed"], dob_text=r.get("patient_dob_text") or p["dob_text"],
                     unit=r.get("sales_unit") or p["unit"], last_service=item)
        if p["first_visit"] is None or d < p["first_visit"]:
            p["first_visit"] = d
        if d not in days[key]:
            days[key].add(d); p["visit_days"] += 1
            if sc == "vaccination": p["vaccinations"] += 1
            if sc == "bathing": p["baths"] += 1
            if sc == "haircut": p["haircuts"] += 1
            if sc == "consultation": p["consultations"] += 1
        p["spend"] += float(r.get("amount") or 0)
        def last(f, v=None):
            if p[f] is None or d >= p[f]:
                p[f] = d
                if v is not None: p["last_vaccine"] = v
        if sc == "vaccination":
            last("last_vaccination", item)
            if p["first_vaccination"] is None or d < p["first_vaccination"]: p["first_vaccination"] = d
        if re.search("deworming", item, re.I) and not re.search("advice", item, re.I): last("last_deworm")
        if sc == "bathing": last("last_bath")
        if sc == "haircut": last("last_haircut")
        if sc == "consultation": last("last_consultation")
        if sc == "holiday boarding": last("last_boarding")
    del days
    pets = list(P.values())
    log.info("Old bill lines read: %d | pets: %d | with a valid phone: %d | phones: %d | vaccinated pets: %d",
             n, len(pets), sum(1 for p in pets if p["phone"]), len({p["phone"] for p in pets if p["phone"]}),
             sum(1 for p in pets if p["last_vaccination"]))
    local.unlink(missing_ok=True)
    C = collections.Counter
    log.info("Last visit year (pets): %s", dict(sorted(C(p["last_visit"].year for p in pets).items())))
    log.info("Unit of last visit (pets): %s", dict(C(p["unit"] or "?" for p in pets).most_common(20)))
    log.info("Species: %s", dict(C((p["species"] or "?").strip().title() for p in pets).most_common(6)))
    log.info("Pets with: vaccination %d, deworming %d, bath %d, haircut %d, consultation %d, boarding %d, date of birth %d",
             *[sum(1 for p in pets if p[f]) for f in ("last_vaccination", "last_deworm", "last_bath", "last_haircut", "last_consultation", "last_boarding", "dob_text")])
    log.info("Last vaccination year (pets): %s", dict(sorted(C(p["last_vaccination"].year for p in pets if p["last_vaccination"]).items())))
    ph = {p["phone"] for p in pets if p["phone"]}
    log.info("Phones: %d, pets per phone avg %.2f; visits per pet avg %.1f; spend per pet avg Rs %d",
             len(ph), len([p for p in pets if p["phone"]]) / max(1, len(ph)), sum(p["visit_days"] for p in pets) / max(1, len(pets)),
             sum(p["spend"] for p in pets) / max(1, len(pets)))
    if check:
        log.info("CHECK ONLY - nothing changed"); return 0
    import psycopg
    with psycopg.connect(vs.DB_URL, connect_timeout=60, autocommit=True, options="-c statement_timeout=0") as c, c.cursor() as cur:
        # 1. the partly loaded old bill lines go (year by year), the daily data stays
        tot = 0
        for y in range(2019, 2026):
            cur.execute("delete from vetbuddy.sales where sale_date >= %s and sale_date < %s",
                        (dt.date(y, 1, 1), min(dt.date(y + 1, 1, 1), CUTOFF)))
            tot += cur.rowcount
        log.info("Removed %d old bill lines from vetbuddy.sales (cancelled full load)", tot)
        cur.execute("select min(sale_date), max(sale_date), count(*) from vetbuddy.sales")
        log.info("vetbuddy.sales now: %s .. %s, %d rows", *cur.fetchone())
        try:
            cur.execute("vacuum vetbuddy.sales"); log.info("Vacuumed vetbuddy.sales")
        except Exception as e:  # noqa: BLE001
            log.warning("Vacuum not allowed for this login (%s) - run 'vacuum vetbuddy.sales;' in pgAdmin", type(e).__name__)
        # 2. the compact per-pet table
        try:
            cur.execute(DDL)
        except Exception as e:  # noqa: BLE001
            log.error("Cannot create vetbuddy.sales_old_pets with this login (%s). Run sql/56_sales_old_pets.sql in pgAdmin, then run this again.", type(e).__name__)
            return 1
    with psycopg.connect(vs.DB_URL, connect_timeout=60, autocommit=False, options="-c statement_timeout=0") as c, c.cursor() as cur:
        cur.execute("truncate vetbuddy.sales_old_pets")
        with cur.copy("COPY vetbuddy.sales_old_pets (" + ", ".join(COLS) + ") FROM STDIN") as cp:
            for p in pets:
                p["spend"] = round(p["spend"])
                cp.write_row([p[k] for k in COLS])
        cur.execute("select count(*), count(distinct phone), pg_size_pretty(pg_total_relation_size('vetbuddy.sales_old_pets')) from vetbuddy.sales_old_pets")
        log.info("vetbuddy.sales_old_pets: %d pets, %d phones, %s", *cur.fetchone())
        cur.execute("select pg_size_pretty(pg_database_size(current_database()))")
        log.info("Database size: %s", cur.fetchone()[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
