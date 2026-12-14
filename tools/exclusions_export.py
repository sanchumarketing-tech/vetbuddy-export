#!/usr/bin/env python3
"""One-off helper: DND + deceased phone numbers as an encrypted text file (tools/export_pub.pem) for lead-list builds.
The log prints counts only (public repo)."""
import os, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402

def main():
    con = vs.connect(); cur = con.cursor(); out = []
    for tag, q in [("DND", "select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.exclusions where reason = 'dnd' "
                           "union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.queue where outcome = 'dnd'"),
                   ("DEAD", "select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_map where all_dead "
                            "union select right(regexp_replace(phone, '\\D', '', 'g'), 10) from calldesk.deceased_marked where phone is not null")]:
        cur.execute(q); ps = sorted({p for (p,) in cur.fetchall() if p})
        print(tag, len(ps)); out.append(tag); out += ps
    cur.execute("select to_regclass('calldesk.phone_unit') is not null")
    print("CHECK phone_unit table exists:", cur.fetchone()[0])
    cur.execute("select note, count(*) from calldesk.exclusions where added_by = 'Bangalore block 11-Dec-2026' group by 1")
    print("CHECK Bangalore exclusions by note:", cur.fetchall())
    # deceased pets one by one (a parent with one deceased pet still has the others)
    cur.execute("select pet_id from calldesk.deceased_pets union select pet_id from calldesk.deceased_marked")
    ids = sorted({str(x).strip() for (x,) in cur.fetchall() if x}); print("DEADPET", len(ids)); out.append("DEADPET"); out += ids
    cur.execute("select right(regexp_replace(phone, '\\D', '', 'g'), 10) || '|' || lower(trim(pet_lc)) from calldesk.deceased_map where pet_lc is not null")
    pn = sorted({x for (x,) in cur.fetchall() if x}); print("DEADPN", len(pn)); out.append("DEADPN"); out += pn
    # unit names seen (names + counts only, no numbers) - to spot the Bangalore clinics
    for tag, q in [("sales", "select sales_unit, count(distinct client_phone) from vetbuddy.sales group by 1 order by 2 desc"),
                   ("unmapped_billed", "select billed_clinic, count(distinct client_phone) from vetbuddy.sales where sales_unit like '%%UNMAPPED%%' group by 1 order by 2 desc limit 40"),
                   ("unmapped_performed", "select performed_clinic, count(distinct client_phone) from vetbuddy.sales where sales_unit like '%%UNMAPPED%%' group by 1 order by 2 desc limit 40"),
                   ("old", "select last_unit, count(*) from vetbuddy.sales_old_summary group by 1 order by 2 desc"),
                   ("appt", "select clinic, count(*) from calldesk.appointments group by 1 order by 2 desc"),
                   ("lead", "select unit, count(*) from calldesk.leads group by 1 order by 2 desc"),
                   ("queue", "select unit, count(*) from calldesk.queue group by 1 order by 2 desc")]:
        cur.execute(q)
        print("UNITS", tag, "|", " ; ".join(f"{u}={n}" for u, n in cur.fetchall()))
    # Bangalore customers: every unit they were seen at is a Bangalore clinic
    blr = "koramangala|whitefield|bangalore|bengaluru|indiranagar|hsr|jayanagar|hebbal|electronic city|marathahalli|yelahanka|banashankari|kora|blr"
    cur.execute(f"""select phone from (
          select right(regexp_replace(client_phone, '\\D', '', 'g'), 10) phone, coalesce(nullif(billed_clinic, ''), sales_unit) u from vetbuddy.sales where client_phone is not null
          union all select right(regexp_replace(phone, '\\D', '', 'g'), 10), clinic from calldesk.appointments
          union all select right(regexp_replace(phone, '\\D', '', 'g'), 10), unit from calldesk.leads) x
        group by phone
        having bool_or(coalesce(u, '') ~* '{blr}')
           and not bool_or(coalesce(u, '') <> '' and u !~* 'unmapped' and coalesce(u, '') !~* '{blr}')""")
    ps = sorted({p for (p,) in cur.fetchall() if p}); print("BLR", len(ps)); out.append("BLR"); out += ps
    # every number that ever billed anywhere (to tell old customers apart, if needed)
    # VetBuddy Vet on Wheels customers (to top up lead lists): phone, client, pet, unit, last visit, visits
    cur.execute("""select p, (array_agg(client_name order by sale_date desc))[1], (array_agg(patient_name order by sale_date desc))[1],
                          (array_agg(u order by sale_date desc))[1], max(sale_date), count(distinct sale_date)
                     from (select right(regexp_replace(client_phone, '\\D', '', 'g'), 10) p, client_name, patient_name,
                                  upper(trim(sales_unit)) u, sale_date
                             from vetbuddy.sales where sales_unit ilike '%%wheels%%' and client_phone is not null) x
                    group by p""")
    rows = cur.fetchall(); print("VBVOW", len(rows)); out.append("VBVOW")
    out += ["\t".join("" if v is None else str(v).replace("\t", " ").replace("\n", " ") for v in r) for r in rows]
    con.close()
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); d.mkdir(parents=True, exist_ok=True)
    f = d / "x.txt"; f.write_text("\n".join(out))
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep", "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(f), "-out", str(d / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); f.unlink()

if __name__ == "__main__":
    main()
