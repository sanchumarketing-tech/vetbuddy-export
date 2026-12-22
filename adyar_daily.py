#!/usr/bin/env python3
"""
Adyar unit - day -1 picture to WhatsApp (10 Dec 2026).

Every morning (cron-job.org -> .github/workflows/adyar-daily.yml): yesterday's numbers for the Adyar clinic,
drawn as one picture and sent through Green API (sendFileByUpload). A copy goes to SharePoint
("Adyar Daily" folder next to the other report folders).

  Visits    walk-ins (customers billed), pets seen, new pets / returning pets, clinical, vaccination,
            grooming, boarding
  Sales     VetBuddy (Net Sales - Net Return), Gofrugal pharmacy (before tax, minus returns), total,
            average bill (total / VetBuddy invoices) - yesterday and month to date
  Appts     Adyar appointments on that day: total, completed, no show, cancelled, others
  Doctors   invoices, pets, VetBuddy, Gofrugal under their name, average bill
  Groomers  customers, grooming sales

Same rules as the Sales Report: Vet on Wheels invoices (a line with "VOW", or starting "Home visit",
"Nobivac", "Mobile Veterinary Consult") and Gofrugal bills by a doctor on a VOW visit that day are left out.
New pet = the pet (client ID + pet name) has no earlier bill in "Vetbuddy Master Data 2.xlsx" (any clinic).

Inputs (SharePoint, SalesTeam / Sales Reports Sanchu): CRM Upload|Archive VetBuddy_GoodsServices_MTD_*,
Gofrugal Upload|Archive Gofrugal_Pharmacy_MTD_*, Appointment Status Archive VetBuddy_AppointmentStatus_<day>.
The log prints counts only - no customer data.
"""
import argparse
import datetime as dt
import io
import os
import re
import sys
import zipfile
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
import requests

import master_sheet as ms
import vetbuddy_sales_export as vs

log = vs.log
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UNIT = os.environ.get("ADYAR_UNIT", "Adyar")
FOLDERS_VB = ["CRM Upload", "CRM Archive"]
FOLDERS_GF = ["Gofrugal Upload", "Gofrugal Archive"]
AP_FOLDER = "Appointment Status Archive"
OUT_FOLDER = os.environ.get("ADYAR_SP_FOLDER", "Adyar Daily")
# 14 Dec 2026: the same 2 pictures for every unit, sent to one group (UNITS_WA_CHAT). Names are spelt
# differently across VetBuddy / Gofrugal / appointments, so each unit is matched by a pattern.
UNIT_RX = {"Adyar": r"adyar", "Anna Nagar": r"anna\s*nagar", "Velachery": r"velach", "Neelangarai": r"neela\w*[gk]arai|neelan",
           "Valasaravakkam": r"valasara", "Coimbatore": r"coimbatore|kovai", "Madurai": r"madurai"}
ALL_UNITS = list(UNIT_RX)


def urx():
    return UNIT_RX.get(UNIT, re.escape(UNIT))


# ---------------------------------------------------------------- SharePoint
def children(h, drive, folder):
    url = f"{vs.GRAPH}/drives/{drive}/root:/{quote(folder)}:/children?$top=999&$select=name,id,size"
    out = []
    while url:
        r = requests.get(url, headers=h, timeout=60)
        if r.status_code == 404:
            return out
        r.raise_for_status()
        j = r.json()
        out += j.get("value", [])
        url = j.get("@odata.nextLink")
    return out


def get(h, drive, item_id):
    r = requests.get(f"{vs.GRAPH}/drives/{drive}/items/{item_id}/content", headers=h, timeout=600)
    r.raise_for_status()
    return r.content


def pick_mtd(h, drive, folders, prefix, day, longest=False):
    """The MTD file of day's month that reaches day (shortest such; longest=True: the one reaching furthest)."""
    best = None
    for f in folders:
        for it in children(h, drive, f):
            m = re.match(rf"{prefix}_MTD_(\d{{4}}-\d{{2}}-\d{{2}})_to_(\d{{4}}-\d{{2}}-\d{{2}})\.xlsx$", it["name"])
            if m and m.group(1)[:7] == day.strftime("%Y-%m") and m.group(2) >= day.isoformat():
                if not best or (m.group(2) > best[0] if longest else m.group(2) < best[0]):
                    best = (m.group(2), it)
    return best[1] if best else None


# ---------------------------------------------------------------- master: pets seen before
def pets_before(path: Path, day: dt.date):
    """{(client id, pet name lower)} with a bill before `day` in the master."""
    z = zipfile.ZipFile(path)
    part, ss = ms._sheet_part(z), ms.shared_strings(z)
    cols, seen, lim = None, set(), (dt.datetime.combine(day, dt.time()) - ms.EPOCH).days
    for kind, row in ms.stream_sheet(z, part):
        if kind != "row":
            continue
        if cols is None:
            hdr = {}
            for i in range(60):
                v = ms.cell_value(row, ms.col_letter(i), ss)
                if v not in (None, ""):
                    hdr[str(v).strip().lower()] = ms.col_letter(i)
            cols = (hdr.get("date"), hdr.get("client id"), hdr.get("patient"))
            if not all(cols):
                raise RuntimeError("master: Date / Client ID / Patient column not found")
            continue
        d = ms.cell_value(row, cols[0], ss)
        try:
            if float(d) >= lim:
                continue
        except (TypeError, ValueError):
            continue
        c, p = ms.cell_value(row, cols[1], ss), ms.cell_value(row, cols[2], ss)
        if c not in (None, "") and p not in (None, ""):
            seen.add((str(c).strip().split(".")[0], str(p).strip().lower()))
    z.close()
    return seen


# ---------------------------------------------------------------- numbers
def code(s):
    m = re.search(r"P\d{5}", str(s))
    return m.group(0) if m else None


ALIAS = {"vishnu": "Dr. Vishnu Priya", "vish": "Dr. Vishnu Priya", "raguram": "P00062", "raghu": "P00062",
         "jayaraj": "P00191", "bala": "P00189", "sringa": "P00175", "bharath": "P00181", "vamsi": "P00186",
         "amba": "P00177", "sharath": "P00176", "abimanyu": "P00125", "ramesh": "P00068"}


def gdoc(n):
    c = code(n)
    if c:
        return c
    for w in re.sub(r"[^a-z ]", " ", str(n).lower()).split():
        if w in ALIAS:
            return ALIAS[w]
    return None


def unit_of(s):
    m = re.search(r"Hospital\s*-\s*([A-Za-z ]+?)\s*\(", str(s)) or re.search(r"Sanchu\s+([A-Za-z ]+)", str(s))
    if not m:
        return None
    for name, rx in UNIT_RX.items():
        if re.search(rx, m.group(1), re.I):
            return name
    return m.group(1).strip().title()


def prep(vbx, gfx):
    """All units: VetBuddy lines (VOW flagged) and Gofrugal sales/returns (VOW doctors' bills removed)."""
    v = pd.read_excel(io.BytesIO(vbx))
    v["unit"] = v["Billed Clinic"].map(unit_of)
    v = v[v["unit"].notna()].copy()
    v["day"] = pd.to_datetime(v["Date"], errors="coerce").dt.date
    v["amt"] = pd.to_numeric(v["Net Sales"], errors="coerce").fillna(0) - pd.to_numeric(v["Net Return"], errors="coerce").fillna(0)
    t = v["Services and Goods"].fillna("").astype(str).str.strip()
    vow_line = t.str.contains("VOW", case=False) | t.str.match(r"(?i)^(home visit|nobivac|mobile veterinary consult)")
    vow_inv = set(v.loc[vow_line, "Invoice #"])
    v["vow"] = v["Invoice #"].isin(vow_inv)
    cat = v["Plan Category"].fillna("").str.lower()
    sub = v["Plan SubCategory"].fillna("").str.lower()
    v["k"] = None
    v.loc[cat.str.startswith("spa"), "k"] = "groom"
    v.loc[cat.str.startswith("vaccination"), "k"] = "vacc"
    v.loc[cat.str.startswith("boarding"), "k"] = "board"
    v.loc[cat.str.startswith("other services") | sub.isin(["transport"]), "k"] = "other"
    clin = cat.str.startswith(("treatment", "laboratory", "diagnostics", "services"))
    v.loc[v["k"].isna() & clin, "k"] = "clin"
    v.loc[(v["k"] == "clin") & sub.isin(["certificate"]), "k"] = "cert"
    v["cid"] = v["Client ID"].astype(str).str.strip().str.split(".").str[0]
    v["pet"] = v["cid"] + "|" + v["Patient"].fillna("").astype(str).str.strip().str.lower()

    gs = pd.read_excel(io.BytesIO(gfx), sheet_name="Sales")
    gr = pd.read_excel(io.BytesIO(gfx), sheet_name="Returns")
    def outlet(df):
        col = next((c for c in df.columns if "outlet" in str(c).lower()), None)
        return df[col].map(unit_of) if col else pd.Series([None] * len(df), index=df.index, dtype=object)
    gs["unit"], gr["unit"] = outlet(gs), outlet(gr)
    for df, want in ((gr, "Return Date"), (gr, "Sub Total"), (gs, "Bill Dt."), (gs, "Item Amt BeforeTax"), (gs, "Doctor Name")):
        if want not in df.columns:
            df[want] = None
    gs, gr = gs[gs["unit"].notna()].copy(), gr[gr["unit"].notna()].copy()
    gs["day"] = pd.to_datetime(gs["Bill Dt."], dayfirst=True, errors="coerce").dt.date
    gr["day"] = pd.to_datetime(gr["Return Date"], dayfirst=True, errors="coerce").dt.date
    gs["amt"] = pd.to_numeric(gs["Item Amt BeforeTax"], errors="coerce").fillna(0)
    gr["amt"] = pd.to_numeric(gr["Sub Total"], errors="coerce").fillna(0)
    gs["doc"] = gs["Doctor Name"].map(gdoc)
    # 15 Dec 2026: the SAME VOW rule as the Daily Sales Report / MIS (gofrugal.apply_vow, 24 Nov 2026):
    # a Gofrugal bill follows its CUSTOMER's VetBuddy invoices that day at that unit (phone or name);
    # only when the customer is not found or has both VOW and clinic invoices, the doctor rule decides.
    # (Before: every bill of a doctor who did a VOW visit that day was dropped - Madurai lost clinic bills.)
    import vow as V
    col = lambda df, c: (df[c].astype(object).where(df[c].notna(), None) if c in df.columns
                         else pd.Series([None] * len(df), index=df.index, dtype=object))
    cust, vdocs = {}, {}
    for d, u, isv, ph, nm, doc in zip(v["day"], v["unit"], v["vow"], col(v, "Primary Phone"), col(v, "Client"), v["Doctor"]):
        for k in V.customer_keys([ph], [nm]):
            e = cust.setdefault((d, u, k), {"v": False, "c": False})
            e["v" if isv else "c"] = True
        if isv and isinstance(doc, str):
            vdocs.setdefault((d, u), set()).add(doc)
    gs["_bill"] = list(zip(gs["day"], gs["unit"], col(gs, "Bill No")))
    keys = [V.customer_keys([a, b, c_, d_], [e_, f_]) for a, b, c_, d_, e_, f_ in zip(
        col(gs, "Telephone"), col(gs, "Phone1"), col(gs, "Mobile No/SMS Alerts"), col(gs, "Mobile2"),
        col(gs, "Cust Name(During Billing)"), col(gs, "Cust. Name"))]
    docph = {p_ for c_ in ("Telephone (Doctor)", "Mobile No (Doctor)") for p_ in map(V.phone10, col(gs, c_)) if p_}
    bills = {}
    for b, ks in zip(gs["_bill"], keys):
        bills.setdefault(b, set()).update(ks)
    use = {}
    for (d, u, _), ks in bills.items():
        for k in ks:
            use[(d, u, k)] = use.get((d, u, k), 0) + 1
    decided = {}
    for (d, u, bn), ks in bills.items():
        isv = isc = False
        for k in ks:
            if use[(d, u, k)] > V.SHARED_MAX or (k.startswith("p:") and k[2:] in docph):
                continue
            e = cust.get((d, u, k))
            if e:
                isv, isc = isv or e["v"], isc or e["c"]
        decided[(d, u, bn)] = True if isv and not isc else False if isc and not isv else None
    def is_vow(b, d, u, docname):
        cd = decided.get(b) if b is not None else None
        return V.doctor_matches(docname, vdocs.get((d, u), ())) if cd is None else cd
    gs = gs[[not is_vow(b, d, u, dn) for b, d, u, dn in zip(gs["_bill"], gs["day"], gs["unit"], col(gs, "Doctor Name"))]]
    gr = gr[[not is_vow(None, d, u, dn) for d, u, dn in zip(gr["day"], gr["unit"], col(gr, "Doctor Name"))]]
    return v, gs, gr


def block(x, g, rt):
    vb, gf = x["amt"].sum(), g["amt"].sum() - rt["amt"].sum()
    inv = x["Invoice #"].nunique()
    cl = lambda k: x.loc[x["k"] == k, "cid"].nunique()
    return dict(walkins=x["cid"].nunique(), pets=x["pet"].nunique(), clinical=cl("clin"), vaccine=cl("vacc"),
                grooming=cl("groom"), boarding=cl("board"), invoices=inv, vetbuddy=vb, gofrugal=gf,
                total=vb + gf, abv=(vb + gf) / inv if inv else 0)


def unit_blocks(P, day, frm=None):
    """{unit: block} for days frm..day (frm None = day only)"""
    v, gs, gr = P
    c = v[~v["vow"]]
    sel = (lambda s: s == day) if frm is None else (lambda s: (s >= frm) & (s <= day))
    out = {}
    for u in sorted(c["unit"].unique()):
        out[u] = block(c[(c["unit"] == u) & sel(c["day"])], gs[(gs["unit"] == u) & sel(gs["day"])],
                       gr[(gr["unit"] == u) & sel(gr["day"])])
    return out


def compute(vbx, gfx, apx, seen, day, P=None):
    P = P or prep(vbx, gfx)
    v_all, gs_all, gr_all = P
    um = lambda df: df["unit"].str.contains(urx(), case=False, na=False, regex=True)
    v, gs, gr = v_all[um(v_all)], gs_all[um(gs_all)], gr_all[um(gr_all)]
    c = v[~v["vow"]]

    y = c[c["day"] == day]
    out = {"day": block(y, gs[gs["day"] == day], gr[gr["day"] == day]),
           "mtd": block(c[c["day"] <= day], gs[gs["day"] <= day], gr[gr["day"] <= day]),
           "mtd_days": c.loc[c["day"] <= day, "day"].nunique()}
    ser = []
    for dd in sorted(x for x in c["day"].dropna().unique() if x <= day):
        cd = c[c["day"] == dd]
        tot = cd["amt"].sum() + gs.loc[gs["day"] == dd, "amt"].sum() - gr.loc[gr["day"] == dd, "amt"].sum()
        ser.append((dd, int(cd["cid"].nunique()), float(tot)))
    out["series"] = ser
    out["day"]["cat_sales"] = {k: float(y.loc[y["k"] == k, "amt"].sum()) for k in ("clin", "vacc", "groom", "board")}
    q = pd.to_numeric(y["Qty"], errors="coerce").fillna(1) - pd.to_numeric(y["Return Qty"], errors="coerce").fillna(0)
    out["day"]["cat_items"] = {k: int(round(q[y["k"] == k].sum())) for k in ("clin", "vacc", "groom", "board")}
    out["day"]["cat_pets"] = {k: int(y.loc[y["k"] == k, "pet"].nunique()) for k in ("clin", "vacc", "groom", "board")}
    in4 = set(y.loc[y["k"].isin(["clin", "vacc", "groom", "board"]), "pet"])
    rest = y[~y["pet"].isin(in4)]
    out["day"]["other_pets"] = int(rest["pet"].nunique())
    nk = y[y["k"].isin(["clin", "vacc", "groom", "board"])].groupby("pet")["k"].nunique()
    out["day"]["multi_pets"] = int((nk > 1).sum())
    log.info("Service pets %s, items %s", out["day"]["cat_pets"], out["day"]["cat_items"])
    if len(rest):
        log.info("Pets outside the 4 services: %d; their lines: %s", rest["pet"].nunique(),
                 rest.groupby([rest["Goods / Services"].fillna("?"), rest["Plan Category"].fillna("(blank)")]).size().to_dict())
    pets = set(y["pet"])
    if seen is not None:
        new = {p for p in pets if tuple(p.split("|", 1)) not in seen}
        out["day"]["new_pets"], out["day"]["old_pets"] = len(new), len(pets) - len(new)
    # doctors (yesterday)
    docs = []
    yy = y.copy()
    yy["dk"] = yy["Doctor"].map(lambda n: code(n) or n)
    gy = gs[gs["day"] == day]
    for name, g in yy.groupby("Doctor"):
        if not str(name).startswith("Dr"):
            continue
        dk = code(name) or name
        vb, inv = g["amt"].sum(), g["Invoice #"].nunique()
        gf = gy.loc[gy["doc"] == dk, "amt"].sum()
        docs.append([re.sub(r"\s*P\d{5}", "", str(name)).strip(), inv, g["pet"].nunique(), vb, gf, (vb + gf) / inv if inv else 0])
    docs.sort(key=lambda r: -r[1])
    gro = y[y["k"] == "groom"].groupby("Doctor").agg(c=("cid", "nunique"), s=("amt", "sum")).reset_index()
    gro = gro[~gro["Doctor"].astype(str).str.startswith("Dr")]
    groom = [[re.sub(r"^A\d+-", "", str(r.Doctor)).strip(), int(r.c), r.s] for r in gro.itertuples()]
    groom.sort(key=lambda r: -r[1])
    out["doctors"], out["groomers"] = docs, groom
    # appointments
    out["appts"] = None
    if apx is not None:
        a = pd.read_excel(io.BytesIO(apx))
        a = a[a["Clinic"].astype(str).str.contains(urx(), case=False, na=False, regex=True)]
        st = a["Status"].astype(str).str.lower()
        comp = st.str.contains("complet|check ?out").sum()
        ns = st.str.contains("no ?show").sum()
        can = st.str.contains("cancel").sum()
        out["appts"] = dict(total=len(a), completed=int(comp), noshow=int(ns), cancelled=int(can),
                            others=int(len(a) - comp - ns - can))
    return out


# ---------------------------------------------------------------- picture
def inr(x):
    x = int(round(x or 0))
    s = str(abs(x))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        s = ",".join(([head] if head else []) + parts) + "," + tail
    return ("-" if x < 0 else "") + "₹" + s


def draw_mpl(o, day, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch
    d, m = o["day"], o["mtd"]
    nd, ng = len(o["doctors"]), len(o["groomers"])
    H = 12.6 + 0.32 * (max(nd, 1) + max(ng, 1))
    fig = plt.figure(figsize=(8.2, H), dpi=150)
    fig.patch.set_facecolor("#ffffff")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, H * 10)
    ax.axis("off")
    ink, muted, accent, panel = "#1f2937", "#6b7280", "#0f766e", "#f3f4f6"
    Y = H * 10 - 6

    ax.text(4, Y, f"Sanchu {UNIT} – Daily Report", fontsize=17, weight="bold", color=ink, va="top")
    ax.text(4, Y - 5.5, day.strftime("%A, %d %b %Y") + "  (yesterday)", fontsize=10.5, color=muted, va="top")
    Y -= 12

    def tiles(y, items, h=13):
        n = len(items)
        w = (92 - (n - 1) * 2) / n
        for i, (lab, val, sub) in enumerate(items):
            x = 4 + i * (w + 2)
            ax.add_patch(FancyBboxPatch((x, y - h), w, h, boxstyle="round,pad=0,rounding_size=1.2", fc=panel, ec="none"))
            ax.text(x + 1.8, y - 2.5, lab, fontsize=8.3, color=muted, va="top")
            ax.text(x + 1.8, y - 6.3, val, fontsize=14.5, weight="bold", color=ink, va="top")
            if sub:
                ax.text(x + 1.8, y - 11.2, sub, fontsize=7.4, color=muted, va="top")
        return y - h - 3

    def head(y, t):
        ax.text(4, y, t, fontsize=11.5, weight="bold", color=accent, va="top")
        return y - 4.5

    Y = head(Y, "Visits")
    np_ = d.get("new_pets")
    Y = tiles(Y, [("Walk-ins", str(d["walkins"]), f"MTD {m['walkins']}"),
                  ("Pets seen", str(d["pets"]), f"MTD {m['pets']}"),
                  ("New pets", "-" if np_ is None else str(np_), "first bill ever"),
                  ("Returning pets", "-" if np_ is None else str(d["old_pets"]), "billed before")])
    Y = tiles(Y, [("Clinical", str(d["clinical"]), f"MTD {m['clinical']}"),
                  ("Vaccination", str(d["vaccine"]), f"MTD {m['vaccine']}"),
                  ("Grooming", str(d["grooming"]), f"MTD {m['grooming']}"),
                  ("Boarding", str(d["boarding"]), f"MTD {m['boarding']}")])
    Y = head(Y, "Sales")
    Y = tiles(Y, [("Total", inr(d["total"]), f"MTD {inr(m['total'])}"),
                  ("VetBuddy", inr(d["vetbuddy"]), f"MTD {inr(m['vetbuddy'])}"),
                  ("Gofrugal", inr(d["gofrugal"]), f"MTD {inr(m['gofrugal'])}"),
                  ("Avg bill", inr(d["abv"]), f"MTD {inr(m['abv'])}")])
    a = o["appts"]
    Y = head(Y, f"Appointments ({UNIT}, that day)")
    if a:
        pct = lambda x: f"{round(100 * x / a['total'])}%" if a["total"] else ""
        Y = tiles(Y, [("Appointments", str(a["total"]), ""), ("Completed", str(a["completed"]), pct(a["completed"])),
                      ("No show", str(a["noshow"]), pct(a["noshow"])), ("Cancelled", str(a["cancelled"]), f"others {a['others']}")])
    else:
        ax.text(4, Y, "Appointment Status file for this day is not in SharePoint yet.", fontsize=9, color=muted, va="top")
        Y -= 6

    def table(y, title, cols, rows, widths, align):
        y = head(y, title)
        x = 4
        xs = []
        for w in widths:
            xs.append(x)
            x += w
        for j, c in enumerate(cols):
            ax.text(xs[j] + (widths[j] - 1 if align[j] == "r" else 0.5), y, c, fontsize=8, color=muted, weight="bold",
                    ha="right" if align[j] == "r" else "left", va="top")
        y -= 4
        ax.plot([4, 96], [y + 0.6, y + 0.6], color="#d1d5db", lw=0.6)
        if not rows:
            ax.text(4.5, y - 0.6, "none yesterday", fontsize=8.5, color=muted, va="top")
            return y - 5
        for r in rows:
            for j, val in enumerate(r):
                ax.text(xs[j] + (widths[j] - 1 if align[j] == "r" else 0.5), y - 0.6, val, fontsize=8.6, color=ink,
                        ha="right" if align[j] == "r" else "left", va="top")
            y -= 3.2
        return y - 2.5

    Y = table(Y - 1, "Doctors – average bill value", ["Doctor", "Invoices", "Pets", "VetBuddy", "Gofrugal", "Avg bill"],
              [[r[0][:30], str(r[1]), str(r[2]), inr(r[3]), inr(r[4]), inr(r[5])] for r in o["doctors"]],
              [34, 11, 9, 14.5, 12.5, 11], "lrrrrr")
    Y = table(Y, "Groomers", ["Groomer", "Customers", "Grooming sales"],
              [[r[0][:38], str(r[1]), inr(r[2])] for r in o["groomers"]], [52, 18, 22], "lrr")
    ax.text(4, 2.5, f"MTD = 1–{day.day} {day.strftime('%b')}. Vet on Wheels left out (Sales Report rule). "
                    "Walk-ins = customers billed. Avg bill = (VetBuddy + Gofrugal) ÷ VetBuddy invoices.",
            fontsize=6.6, color=muted, va="bottom")
    fig.savefig(path, dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)


# ---------------------------------------------------------------- picture (graphical, HTML -> PNG)
def _esc(t):
    import html as _h
    return _h.escape(str(t))


def _short(x):
    x = float(x or 0)
    if abs(x) >= 1e5:
        return f"₹{x / 1e5:.2f}L".replace(".00L", "L")
    if abs(x) >= 1e3:
        return f"₹{x / 1e3:.1f}k".replace(".0k", "k")
    return f"₹{int(round(x))}"


def _donut(parts, size=118, w=16):
    """parts: [(value, color)] -> svg ring, 2px gaps between segments"""
    import math
    tot = sum(v for v, _ in parts) or 1
    r = (size - w) / 2
    cx = cy = size / 2
    circ = 2 * math.pi * r
    gap = 2.5 if sum(1 for v, _ in parts if v) > 1 else 0
    out, off = [], 0.0
    for v, col in parts:
        if not v:
            continue
        L = circ * v / tot
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{col}" stroke-width="{w}" '
                   f'stroke-dasharray="{max(L - gap, 0.1):.2f} {circ:.2f}" stroke-dashoffset="{-off:.2f}" '
                   f'transform="rotate(-90 {cx} {cy})"/>')
        off += L
    if not out:
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#e5e7eb" stroke-width="{w}"/>')
    return f'<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}">{"".join(out)}</svg>'


def _gname(n):
    t = re.sub(r"(?i)\s*(mura\s*)?(haircut|hair stylist|groomer).*$", "", str(n)).strip() or str(n)
    return " ".join(t.split()[:2])[:18]


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:540px;height:960px;overflow:hidden}
body{background:#eef2f1;font-family:Inter,'Noto Sans','Segoe UI',Roboto,sans-serif;color:#111827;padding:12px;display:flex;flex-direction:column;gap:9px}
.top{background:linear-gradient(135deg,#0f766e 0%,#115e59 55%,#134e4a 100%);border-radius:16px;padding:14px 16px 14px;color:#fff;position:relative;overflow:hidden}
.top:after{content:"";position:absolute;right:-50px;top:-50px;width:170px;height:170px;border-radius:50%;background:rgba(255,255,255,.07)}
.brand{font-size:10px;letter-spacing:2px;font-weight:600;opacity:.8}
.title{font-size:19px;font-weight:800;margin-top:1px}
.date{font-size:12px;opacity:.85}
.hero{display:flex;align-items:flex-end;justify-content:space-between;margin-top:10px}
.hero .v{font-size:36px;font-weight:800;letter-spacing:-.5px;line-height:1}
.hero .l{font-size:11px;opacity:.8;margin-bottom:3px}
.wsplit{display:flex;gap:2px;height:10px;border-radius:5px;overflow:hidden;margin:10px 0 6px;background:rgba(255,255,255,.15)}
.wleg{display:flex;gap:14px;font-size:11.5px}.wleg i{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:5px}
.kpis{display:flex;gap:9px}
.kpi{flex:1;background:#fff;border-radius:12px;padding:8px 11px;box-shadow:0 1px 2px rgba(0,0,0,.04);position:relative;overflow:hidden}
.kpi:before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c)}
.kpi .l{font-size:10.5px;color:#6b7280;font-weight:500}
.kpi .v{font-size:22px;font-weight:800;line-height:1.2}
.kpi .s{font-size:10px;color:#6b7280}
.grid{display:flex;gap:9px}
.card{background:#fff;border-radius:12px;padding:9px 12px;box-shadow:0 1px 2px rgba(0,0,0,.04)}
.grow{flex:1;min-height:0}
h3{font-size:12px;font-weight:700;color:#0f766e;margin-bottom:6px;display:flex;justify-content:space-between;align-items:baseline}
h3 span{font-size:10px;color:#6b7280;font-weight:500}
.row{display:flex;align-items:center;gap:8px}.sb{justify-content:space-between}
.muted{color:#6b7280}.small{font-size:10px}
.split{display:flex;gap:2px;height:13px;border-radius:6px;overflow:hidden;margin:2px 0 6px}
.legs{display:flex;flex-wrap:wrap;gap:3px 10px}
.leg{font-size:11px;display:flex;align-items:center;white-space:nowrap}.leg i{width:8px;height:8px;border-radius:2px;margin-right:4px;display:inline-block}
.pill{font-size:10px;font-weight:600;background:#f1f5f9;color:#334155;border-radius:20px;padding:2px 7px;white-space:nowrap}
.track{flex:1;height:9px;background:#f1f5f9;border-radius:5px;overflow:hidden;display:flex}
.fill{height:100%;border-radius:4px}
.srow{display:grid;grid-template-columns:78px 1fr 26px 62px;align-items:center;gap:8px;font-size:11.5px}
.drow{display:flex;align-items:center;gap:8px;border-top:1px solid #f1f5f9;flex:1}
.drow:first-child{border-top:none}
.dn{font-size:11.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.big{font-size:24px;font-weight:800;line-height:1}
"""


def _page(body):
    return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">'
            f'<style>{CSS}</style></head><body>{body}</body></html>')


def build_page(o, day):
    """9:16 picture of yesterday only"""
    d, a = o["day"], o.get("appts")
    C = dict(vb="#257de0", gf="#f47230", new="#00b894", old="#257de0", ok="#16a34a", warn="#f59e0b",
             bad="#ef4444", gray="#9ca3af", teal="#0f766e", teal2="#14b8a6", vio="#8b5cf6")
    plural = lambda k, w: f'{k} {w}{"" if k == 1 else "s"}'
    vb, gf = max(d["vetbuddy"], 0), max(d["gofrugal"], 0)
    tot = (vb + gf) or 1

    top = (f'<div class="top"><div class="brand">SANCHU PET HOSPITAL · {UNIT.upper()}</div>'
           f'<div class="title">Yesterday\'s Report</div><div class="date">{day.strftime("%A, %d %B %Y")}</div>'
           f'<div class="hero"><div><div class="l">Total sales</div><div class="v">{inr(d["total"])}</div></div>'
           f'<div style="text-align:right"><div class="l">Invoices</div><div style="font-size:20px;font-weight:800">{d["invoices"]}</div></div></div>'
           f'<div class="wsplit"><div style="width:{100 * vb / tot:.1f}%;background:#60a5fa"></div>'
           f'<div style="width:{100 * gf / tot:.1f}%;background:#fb923c"></div></div>'
           f'<div class="wleg"><span><i style="background:#60a5fa"></i>VetBuddy <b>{inr(d["vetbuddy"])}</b></span>'
           f'<span><i style="background:#fb923c"></i>Gofrugal <b>{inr(d["gofrugal"])}</b></span></div></div>')

    npets, opets = d.get("new_pets"), d.get("old_pets")
    kpis = "".join(
        f'<div class="kpi" style="--c:{c}"><div class="l">{l}</div><div class="v">{v}</div><div class="s">{s}</div></div>'
        for l, v, s, c in [("Walk-ins", d["walkins"], "customers billed", C["vb"]),
                           ("Pets seen", d["pets"], f"{npets} new" if npets is not None else "", C["new"]),
                           ("Avg bill", inr(d["abv"]), "per invoice", C["gf"])])

    if npets is None:
        ring, leg = _donut([(d["pets"], C["gray"])], 84, 12), '<div class="small muted">n/a</div>'
    else:
        ring = _donut([(npets, C["new"]), (opets, C["old"])], 84, 12)
        leg = (f'<div class="leg" style="font-size:12px"><i style="background:{C["new"]}"></i><b>{npets}</b>&nbsp;new</div>'
               f'<div class="leg" style="font-size:12px"><i style="background:{C["old"]}"></i><b>{opets}</b>&nbsp;returning</div>')
    pets = (f'<div class="card" style="width:222px"><h3>Pets</h3><div class="row" style="gap:10px">'
            f'<div style="position:relative;width:84px;height:84px">{ring}<div style="position:absolute;inset:0;display:flex;'
            f'flex-direction:column;align-items:center;justify-content:center"><div class="big" style="font-size:22px">{d["pets"]}</div>'
            f'<div class="small muted">pets</div></div></div><div style="display:flex;flex-direction:column;gap:6px">{leg}</div></div></div>')
    if a and a["total"]:
        segs = [("Completed", a["completed"], C["ok"]), ("No show", a["noshow"], C["warn"]),
                ("Cancelled", a["cancelled"], C["bad"]), ("Others", a["others"], C["gray"])]
        appt = (f'<div class="card grow"><h3>Appointments <span class="pill" style="background:#dcfce7;color:#166534">'
                f'{round(100 * a["completed"] / a["total"])}% done</span></h3>'
                f'<div class="row" style="gap:6px;margin-bottom:5px"><div class="big">{a["total"]}</div><div class="small muted">booked</div></div>'
                '<div class="split">' + "".join(f'<div style="width:{100 * v / a["total"]:.1f}%;background:{c}"></div>'
                                              for _, v, c in segs if v) + '</div><div class="legs">' + "".join(
                    f'<div class="leg"><i style="background:{c}"></i><b>{v}</b>&nbsp;{k}</div>' for k, v, c in segs if v or k != "Others")
                + '</div></div>')
    else:
        appt = '<div class="card grow"><h3>Appointments</h3><div class="small muted">File for this day not in yet.</div></div>'

    cs = d.get("cat_sales", {})
    cp = d.get("cat_pets") or {"clin": d["clinical"], "vacc": d["vaccine"], "groom": d["grooming"], "board": d["boarding"]}
    svc = [("Clinical", cp["clin"], cs.get("clin", 0)), ("Vaccination", cp["vacc"], cs.get("vacc", 0)),
           ("Grooming", cp["groom"], cs.get("groom", 0)), ("Boarding", cp["board"], cs.get("board", 0))]
    smx = max([v for _, v, _ in svc] + [1])
    services = ('<div class="card"><h3>Services <span>pets · sales</span></h3><div style="display:flex;flex-direction:column;gap:7px">' +
                "".join(f'<div class="srow"><div>{k}</div><div class="track"><div class="fill" style="width:{max(2, 100 * v / smx):.1f}%;'
                        f'background:{C["teal2"]}"></div></div><div style="text-align:right"><b>{v}</b></div>'
                        f'<div class="muted" style="text-align:right">{inr(sv)}</div></div>' for k, v, sv in svc) + "</div></div>")

    docs = o["doctors"][:6]
    dmx = max([r[3] + max(r[4], 0) for r in docs] + [1])
    drows = "".join(
        f'<div class="drow"><div style="width:185px;min-width:0"><div class="dn">{_esc(r[0])}</div>'
        f'<div class="small muted">{plural(r[1], "invoice")} · {plural(r[2], "pet")}</div></div>'
        f'<div style="flex:1"><div class="track" style="height:10px"><div class="fill" style="width:{100 * r[3] / dmx:.1f}%;background:{C["vb"]}"></div>'
        f'<div class="fill" style="width:{100 * max(r[4], 0) / dmx:.1f}%;background:{C["gf"]};margin-left:2px"></div></div>'
        f'<div class="small muted" style="margin-top:2px">Avg bill <b style="color:#111827">{inr(r[5])}</b></div></div>'
        f'<div style="min-width:66px;text-align:right;font-size:12.5px;font-weight:700">{inr(r[3] + r[4])}</div></div>'
        for r in docs) or '<div class="muted">No doctor bills yesterday</div>'
    doctors = (f'<div class="card grow" style="display:flex;flex-direction:column"><h3>Doctors <span>'
               f'<i style="display:inline-block;width:7px;height:7px;border-radius:2px;background:{C["vb"]}"></i> VetBuddy&nbsp; '
               f'<i style="display:inline-block;width:7px;height:7px;border-radius:2px;background:{C["gf"]}"></i> Gofrugal</span></h3>'
               f'<div style="flex:1;display:flex;flex-direction:column">{drows}</div></div>')

    gro = o["groomers"][:4]
    gmx = max([r[1] for r in gro] + [1])
    grooms = ('<div class="card"><h3>Groomers <span>pets · sales</span></h3><div style="display:flex;flex-direction:column;gap:7px">' +
              "".join(f'<div class="srow" style="grid-template-columns:92px 1fr 26px 62px"><div style="font-weight:600">{_esc(_gname(r[0]))}</div>'
                      f'<div class="track"><div class="fill" style="width:{max(2, 100 * r[1] / gmx):.1f}%;background:{C["vio"]}"></div></div>'
                      f'<div style="text-align:right"><b>{r[1]}</b></div><div class="muted" style="text-align:right">{inr(r[2])}</div></div>'
                      for r in gro) + ("" if gro else '<div class="small muted">No grooming yesterday</div>') + "</div></div>")

    foot = '<div class="small muted" style="text-align:center;margin-top:-3px">Vet on Wheels left out · Avg bill = (VetBuddy + Gofrugal) ÷ invoices</div>'
    return _page(top + f'<div class="kpis">{kpis}</div><div class="grid">{pets}{appt}</div>'
                 + services + doctors + grooms + foot)


# ---------------------------------------------------------------- 2-picture review (10 Dec 2026)
# Monthly revenue target per month (VetBuddy + Gofrugal, before GST). Change here when the target changes.
TARGETS = {"Adyar": {"2026-12": 2700000}}   # per unit; a unit not listed shows no target
NIGHT_RE = r"(?i)night"
CONSULT_RE = r"(?i)^(?:consultation|review|doctor review|free consultation|night service consultation)"


def _vacc_lines(x):
    """vaccine lines + cold-chain / disposable / pack charges on the same invoices"""
    inv = set(x.loc[x["k"] == "vacc", "Invoice #"])
    t = x["Services and Goods"].fillna("").str.lower()
    extra = x["Invoice #"].isin(inv) & t.str.contains("cold chain|vaccination disposable|vaccination pack")
    return x[(x["k"] == "vacc") | extra]


VAC_ITEMS = r"(?i)nobivac|vaccin|canigen|vanguard|eurican|defensor|rabisin|purevax|felocell|duramune|megavac|biocan|rabigen|raksha"


def _with_gf_vacc(vl, g, r):
    """add Gofrugal vaccine items (sold in pharmacy, net of returns) to the VetBuddy vaccine lines.
    Gofrugal has no pet, so each doctor-day's Gofrugal vaccine amount is shared equally across the pets that
    doctor vaccinated in VetBuddy that day; a doctor-day with no VetBuddy vaccine counts each Gofrugal bill as a pet."""
    if "Item Name" not in g:
        return vl
    g = g[g["Item Name"].astype(str).str.contains(VAC_ITEMS)]
    r = r[r["Item Name"].astype(str).str.contains(VAC_ITEMS)] if "Item Name" in r else r.iloc[0:0]
    if not len(g) and not len(r):
        return vl
    d = vl[vl["Doctor"].fillna("").str.startswith("Dr")]
    dc = d["Doctor"].map(lambda n: code(n) or n)
    name = dict(zip(dc, d["Doctor"]))
    pets = d.assign(dc=dc).groupby(["dc", "day"])["pet"].unique()
    amt = g.groupby(["doc", "day"])["amt"].sum()
    bills = g.groupby(["doc", "day"])["Bill No"].unique() if "Bill No" in g else None
    if len(r):
        rdoc = r["Doctor Name"].map(gdoc) if "Doctor Name" in r else pd.Series([None] * len(r), index=r.index)
        amt = amt.add(r.assign(doc=rdoc).groupby(["doc", "day"])["amt"].sum() * -1, fill_value=0)
    rows = []
    for (doc, day_), a in amt.items():
        nm = name.get(doc) or (f"Dr {doc}" if doc else None)
        if nm is None:
            continue
        ps = pets.get((doc, day_))
        if ps is None or not len(ps):
            ps = [f"gf|{b}" for b in (bills.get((doc, day_), []) if bills is not None else [])] or [f"gf|{doc}|{day_}"]
        for pt in ps:
            rows.append({"Doctor": nm, "pet": pt, "day": day_, "amt": a / len(ps)})
    return pd.concat([vl, pd.DataFrame(rows)], ignore_index=True) if rows else vl


def _abv_table(lines):
    """per doctor: pet-days with net > 0 and ABV; plus unit total (pets de-duplicated)"""
    d = lines[lines["Doctor"].fillna("").str.startswith("Dr")]
    pdays = d.groupby(["Doctor", "pet", "day"])["amt"].sum()
    pdays = pdays[pdays > 0]
    by = pdays.groupby(level=0).agg(["count", "sum"])
    tot = d.groupby(["pet", "day"])["amt"].sum()
    tot = tot[tot > 0]
    return by, (int(tot.count()), float(tot.sum()))


_MON = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def appt_date(t):
    try:
        return dt.date(int(t[7:11]), _MON[t[0:3].lower()], int(t[4:6]))
    except (KeyError, ValueError, IndexError):
        return None


BOOK_CAT = [("Vaccine", r"(?i)vaccin"), ("Grooming", r"(?i)groom|bath|hygiene|non-clinical|wednesday offer|salon|spa"),
            ("Clinical", r"(?i)out patient|clinical|cbc|skin|ear|eye|senior|consult|review|kidney|ultrasound|diagnost|in patient|night|emergency|cancer|parvo|surgery")]


def conversions(Pall, appts, day):
    """completed appointments booked for X -> also billed Y that day (pet matched by name, same unit and day)"""
    if appts is None or not len(appts):
        return None
    v = Pall[0]
    v = v[v["unit"].str.contains(urx(), case=False, na=False, regex=True) & ~v["vow"]]
    t = v["Services and Goods"].fillna("").str.lower()
    v = v.assign(pn=v["Patient"].fillna("").astype(str).str.strip().str.lower(),
                 cat=np.where(v["k"] == "vacc", "Vaccine", np.where(v["k"] == "groom", "Grooming",
                     np.where((v["k"] == "clin") & ~t.str.contains("registration|consent|declaration form|prescription rx"), "Clinical", ""))))
    billed = v[v["cat"] != ""].groupby(["day", "pn"])["cat"].agg(set)
    a = appts.copy()
    a = a[a["Clinic"].astype(str).str.contains(urx(), case=False, na=False, regex=True) & a["Status"].astype(str).str.contains("(?i)complet|check ?out")]
    a["pn"] = a["Patient"].astype(str).str.replace(r"\s*\(\d+\).*$", "", regex=True).str.strip().str.lower()
    a["day"] = a["Appointment Time"].map(lambda x: appt_date(str(x)))
    a["book"] = None
    for lab, rx in BOOK_CAT[::-1]:
        a.loc[a["Appointment Type"].astype(str).str.contains(rx), "book"] = lab
    a = a[a["book"].notna() & a["day"].notna()]
    out = {}
    for lab in ("Clinical", "Grooming", "Vaccine"):
        row = {}
        for per, x in (("d", a[a["day"] == day]), ("m", a[(a["day"] >= day.replace(day=1)) & (a["day"] <= day)])):
            x = x[x["book"] == lab]
            got = [billed.get((d_, p_), set()) for d_, p_ in zip(x["day"], x["pn"])]
            row[per] = {"n": len(x), **{y: sum(y in g for g in got) for y in ("Clinical", "Grooming", "Vaccine") if y != lab}}
        out[lab] = row
    return out


def review(Pall, day, appts=None):
    v, gs, gr = Pall
    um = lambda df: df["unit"].str.contains(urx(), case=False, na=False, regex=True)
    v, gs, gr = v[um(v) & ~v["vow"]], gs[um(gs)], gr[um(gr)]
    t = v["Services and Goods"].fillna("").astype(str).str.strip()
    v = v.assign(t=t, q=pd.to_numeric(v["Qty"], errors="coerce").fillna(1))

    def dayrow(dd):
        x, g, r = v[v["day"] == dd], gs[gs["day"] == dd], gr[gr["day"] == dd]
        vb, gf = x["amt"].sum(), g["amt"].sum() - r["amt"].sum()
        bo = x[(x["k"] == "board") & ~x["t"].str.contains("(?i)day ?care")]
        return dict(date=dd, total=vb + gf, vb=vb, gf=gf, pets=x["pet"].nunique(),
                    consult=int(round(x.loc[x["t"].str.contains(CONSULT_RE), "q"].sum())),
                    vacc=x.loc[x["k"] == "vacc", "pet"].nunique(), groom=x.loc[x["k"] == "groom", "pet"].nunique(),
                    board=bo["pet"].nunique(), daycare=x.loc[x["t"].str.contains("(?i)day ?care"), "pet"].nunique(),
                    store=g["Bill No"].nunique() if "Bill No" in g else 0,
                    night=x.loc[x["t"].str.contains(NIGHT_RE), "pet"].nunique())
    cols = [dayrow(day), dayrow(day - dt.timedelta(days=1)), dayrow(day - dt.timedelta(days=7))]

    def period(a, b):
        x, g, r = v[(v["day"] >= a) & (v["day"] <= b)], gs[(gs["day"] >= a) & (gs["day"] <= b)], gr[(gr["day"] >= a) & (gr["day"] <= b)]
        rev = x["amt"].sum() + g["amt"].sum() - r["amt"].sum()
        walk = int(x.groupby("day")["pet"].nunique().sum())
        return rev, walk
    first = day.replace(day=1)
    lm_end = first - dt.timedelta(days=1)
    lfirst = lm_end.replace(day=1)
    lday = lfirst.replace(day=min(day.day, lm_end.day))
    rev, walk = period(first, day)
    lrev, lwalk = period(lfirst, lday)
    import calendar
    dim = calendar.monthrange(day.year, day.month)[1]
    tgt = TARGETS.get(UNIT, {}).get(day.strftime("%Y-%m"))
    mtd = dict(rev=rev, lrev=lrev, ads=rev / day.day, lads=lrev / lday.day if lday.day else 0, walk=walk, lwalk=lwalk,
               first=first, lfirst=lfirst, lday=lday, target=tgt, ads_target=(tgt / dim) if tgt else None,
               req_ads=((tgt - rev) / (dim - day.day)) if tgt and dim > day.day else None, rem_days=dim - day.day)

    # scorecard
    mt = v[(v["day"] >= first) & (v["day"] <= day)]
    yd = v[v["day"] == day]
    clin = lambda x: x[(x["k"] == "clin") & ~x["t"].str.contains("(?i)registration")]
    cd, ctot_d = _abv_table(clin(yd)); cm, ctot_m = _abv_table(clin(mt))
    gsel = lambda a, b: (gs[(gs["day"] >= a) & (gs["day"] <= b)], gr[(gr["day"] >= a) & (gr["day"] <= b)])
    vd, vtot_d = _abv_table(_with_gf_vacc(_vacc_lines(yd), *gsel(day, day)))
    vm, vtot_m = _abv_table(_with_gf_vacc(_vacc_lines(mt), *gsel(first, day)))
    docs = sorted(set(cm.index) | set(vm.index), key=lambda n: -(cm["sum"].get(n, 0) + vm["sum"].get(n, 0)))
    clean = lambda n: re.sub(r"\s*P\d{5}", "", str(n)).replace("Dr.", "Dr").strip()

    def rows(dd, mm, names):
        out = []
        for n in names:
            dc, ds = (int(dd["count"].get(n, 0)), float(dd["sum"].get(n, 0)))
            mc, ms_ = (int(mm["count"].get(n, 0)), float(mm["sum"].get(n, 0)))
            out.append([clean(n), dc, ds / dc if dc else None, mc, ms_ / mc if mc else None])
        return out
    # grooming combo conversion (pet-days per groomer; converted = a Combo item on that pet-day)
    gl = v[(v["k"] == "groom") & ~v["Doctor"].fillna("").str.startswith("Dr")]
    combo_pd = set(map(tuple, v.loc[v["t"].str.contains("(?i)combo"), ["pet", "day"]].values))

    def groom(x):
        pdx = x.groupby(["Doctor", "pet", "day"]).size().reset_index()
        pdx["conv"] = [(p, d) in combo_pd for p, d in zip(pdx["pet"], pdx["day"])]
        by = pdx.groupby("Doctor").agg(n=("pet", "size"), c=("conv", "sum"))
        team = pdx.drop_duplicates(["pet", "day"])
        return by, (len(team), int(team["conv"].sum()))
    gd, gtd = groom(gl[gl["day"] == day]); gm, gtm = groom(gl[(gl["day"] >= first) & (gl["day"] <= day)])
    gnames = sorted(gm.index, key=lambda n: -gm.loc[n, "n"])
    grows = [[_gname(re.sub(r"^A\d+-", "", str(n))), int(gd["n"].get(n, 0)), int(gd["c"].get(n, 0)), int(gm.loc[n, "n"]), int(gm.loc[n, "c"])] for n in gnames]
    try:
        conv = conversions(Pall, appts, day)
    except Exception as e:  # noqa: BLE001
        log.warning("Cross-conversion not worked out: %s", str(e)[:150]); conv = None
    return dict(conv=conv, cols=cols, mtd=mtd,
                clin=rows(cd, cm, [n for n in docs if n in cm.index or n in cd.index]), clin_tot=(ctot_d, ctot_m),
                vacc=rows(vd, vm, [n for n in docs if n in vm.index or n in vd.index]), vacc_tot=(vtot_d, vtot_m),
                groom=grows, groom_tot=(gtd, gtm))


CSS2 = CSS + """
.tb{width:100%;border-collapse:collapse;font-size:11px}
.tb th{font-size:9.5px;color:#6b7280;font-weight:600;text-align:right;padding:3px 4px;border-bottom:1px solid #e5e7eb}
.tb th:first-child,.tb td:first-child{text-align:left}
.tb td{padding:3.5px 4px;text-align:right;border-bottom:1px solid #f1f5f9;white-space:nowrap}
.tb tr.b td{font-weight:800;background:#ecfdf5;color:#065f46;border-bottom:none}
.tb td.hl{background:#f0fdfa}
.tb tr.sec td{background:#f8fafc;color:#0f766e;font-weight:700;font-size:10.5px}
.up{color:#16a34a;font-weight:700}.dn2{color:#dc2626;font-weight:700}
.ocard{border-top:3px solid #f47230}
.top{flex-shrink:0}.p2{gap:7px}.p2 .top{padding:10px 16px}.p2 .title{font-size:17px}
.p2 .kpi{padding:5px 11px}.p2 .kpi .v{font-size:18px;line-height:1.15}.p2 .ocard{padding:7px 12px}.p2 .ocard h3{margin-bottom:2px}
.p2 .odoc{padding:2px 0}
.odoc{display:grid;grid-template-columns:150px 1fr 62px;gap:8px;align-items:center;padding:3px 0;border-top:1px solid #f1f5f9}
.odoc:first-of-type{border-top:none}
.odoc .nm{font-size:11px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.odoc .sm{font-size:9.5px;color:#6b7280}
.odoc .tv{text-align:right;font-weight:800;font-size:12px}
.ab{font-size:9.5px;color:#6b7280;margin-top:2px}.ab b{color:#111827}.ab .o{color:#c2410c}
"""


def _page2(body, cls=""):
    return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">'
            f'<style>{CSS2}</style></head><body class="{cls}">{body}</body></html>')


def build_pages(o, rv, day):
    d, a = o["day"], o.get("appts")
    C = dict(vb="#257de0", gf="#f47230", new="#00b894", old="#257de0", ok="#16a34a", warn="#f59e0b",
             bad="#ef4444", gray="#9ca3af", teal="#0f766e", teal2="#14b8a6", vio="#8b5cf6")
    vb, gf = max(d["vetbuddy"], 0), max(d["gofrugal"], 0)
    tot = (vb + gf) or 1
    num = lambda x: "–" if x is None else f"{x:,}" if isinstance(x, int) else str(x)
    rs = lambda x: "–" if x is None else inr(x)
    top = (f'<div class="top"><div class="brand">SANCHU PET HOSPITAL · {UNIT.upper()}</div>'
           f'<div class="title">{{title}}</div><div class="date">{day.strftime("%A, %d %B %Y")}</div>{{extra}}</div>')
    hero = (f'<div class="hero"><div><div class="l">Total sales (before GST)</div><div class="v">{inr(d["total"])}</div></div>'
            f'<div style="text-align:right"><div class="l">Invoices</div><div style="font-size:20px;font-weight:800">{d["invoices"]}</div></div></div>'
            f'<div class="wsplit"><div style="width:{100 * vb / tot:.1f}%;background:#60a5fa"></div>'
            f'<div style="width:{100 * gf / tot:.1f}%;background:#fb923c"></div></div>'
            f'<div class="wleg"><span><i style="background:#60a5fa"></i>VetBuddy <b>{inr(d["vetbuddy"])}</b></span>'
            f'<span><i style="background:#fb923c"></i>Gofrugal <b>{inr(d["gofrugal"])}</b></span></div>')
    # ---- page 1: sale review
    c0, c1, c2 = rv["cols"]
    head = (f'<tr><th></th><th>Yesterday<br>{c0["date"].strftime("%d %b")}</th><th>Previous day<br>{c1["date"].strftime("%d %b")}</th>'
            f'<th>Same day last wk<br>{c2["date"].strftime("%a %d %b")}</th></tr>')
    def tr(label, key, money=False, bold=False):
        vals = [c[key] for c in (c0, c1, c2)]
        cells = "".join(f'<td{" class=hl" if i == 0 else ""}>{rs(x) if money else num(int(x))}</td>' for i, x in enumerate(vals))
        return f'<tr{" class=b" if bold else ""}><td>{label}</td>{cells}</tr>'
    comp = ('<div class="card"><h3>Sale review <span>yesterday vs previous days</span></h3><table class="tb">' + head +
            tr("Total sales", "total", True, True) + tr("VetBuddy", "vb", True) + tr("Gofrugal (unit)", "gf", True) +
            tr("Pet walk-ins", "pets", bold=True) +
            '<tr class="sec"><td colspan="4">Category-wise activity</td></tr>' +
            tr("Consultation / Review", "consult") + tr("Vaccination walk-ins", "vacc") + tr("Grooming walk-ins", "groom") +
            tr("Boarding", "board") + tr("Day-care", "daycare") + tr("Pet store bills (Gofrugal)", "store") +
            tr("Night walk-ins", "night") + '</table></div>')
    m = rv["mtd"]
    ch = lambda a_, b_: "–" if not b_ else (f'<span class="{"up" if a_ >= b_ else "dn2"}">{"+" if a_ >= b_ else ""}{100 * (a_ - b_) / b_:.1f}%</span>')
    prog = min(100, 100 * m["rev"] / m["target"]) if m["target"] else 0
    tgt_rows = ""
    if m["target"]:
        tgt_rows = (f'<tr class="b"><td>Monthly target</td><td>{inr(m["target"])}</td><td></td><td>{prog:.0f}% done</td></tr>'
                    f'<tr><td>ADS target</td><td>{inr(m["ads_target"])}</td><td></td><td></td></tr>'
                    f'<tr class="b"><td>Required ADS ({m["rem_days"]} days left)</td><td></td><td></td><td>{rs(m["req_ads"])}</td></tr>')
    mtd = ('<div class="card"><h3>Month to date <span>'
           f'MTD {m["first"].strftime("%d")}–{day.strftime("%d %b")} vs LMTD {m["lfirst"].strftime("%d")}–{m["lday"].strftime("%d %b")}</span></h3>'
           '<table class="tb"><tr><th></th><th>MTD</th><th>LMTD</th><th>Change</th></tr>'
           f'<tr class="b"><td>Revenue</td><td>{inr(m["rev"])}</td><td>{inr(m["lrev"])}</td><td>{ch(m["rev"], m["lrev"])}</td></tr>'
           f'<tr><td>ADS (avg daily sales)</td><td>{inr(m["ads"])}</td><td>{inr(m["lads"])}</td><td>{ch(m["ads"], m["lads"])}</td></tr>'
           f'<tr><td>Pet walk-ins</td><td>{m["walk"]:,}</td><td>{m["lwalk"]:,}</td><td>{ch(m["walk"], m["lwalk"])}</td></tr>'
           + tgt_rows + '</table>' +
           (f'<div class="track" style="margin-top:7px;height:8px"><div class="fill" style="width:{prog:.1f}%;background:{C["teal2"]}"></div></div>' if m["target"] else '')
           + '</div>')
    npets, opets = d.get("new_pets"), d.get("old_pets")
    ring = _donut([(npets, C["new"]), (opets, C["old"])], 70, 10) if npets is not None else _donut([(d["pets"], C["gray"])], 70, 10)
    pets = (f'<div class="card" style="width:200px"><h3>Pets</h3><div class="row" style="gap:8px">'
            f'<div style="position:relative;width:70px;height:70px">{ring}<div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center"><b style="font-size:18px">{d["pets"]}</b></div></div>'
            + (f'<div><div class="leg"><i style="background:{C["new"]}"></i><b>{npets}</b>&nbsp;new</div><div class="leg" style="margin-top:4px"><i style="background:{C["old"]}"></i><b>{opets}</b>&nbsp;returning</div></div>' if npets is not None else '')
            + '</div></div>')
    if a and a["total"]:
        segs = [("Completed", a["completed"], C["ok"]), ("No show", a["noshow"], C["warn"]), ("Cancelled", a["cancelled"], C["bad"]), ("Others", a["others"], C["gray"])]
        appt = (f'<div class="card grow"><h3>Appointments <span>{a["total"]} booked · {round(100 * a["completed"] / a["total"])}% done</span></h3><div class="split">'
                + "".join(f'<div style="width:{100 * v_ / a["total"]:.1f}%;background:{c}"></div>' for _, v_, c in segs if v_)
                + '</div><div class="legs">' + "".join(f'<div class="leg"><i style="background:{c}"></i><b>{v_}</b>&nbsp;{k}</div>' for k, v_, c in segs if v_ or k != "Others") + '</div></div>')
    else:
        appt = '<div class="card grow"><h3>Appointments</h3><div class="small muted">File for this day not in yet.</div></div>'
    cs1, cp1 = d.get("cat_sales", {}), d.get("cat_pets") or {}
    svc1 = "".join(f'<td>{lab}<br><b>{cp1.get(k, 0)}</b> pets · {inr(cs1.get(k, 0))}</td>' for lab, k in (("Clinical", "clin"), ("Vaccination", "vacc"), ("Grooming", "groom"), ("Boarding", "board")))
    services1 = f'<div class="card" style="padding:6px 12px"><h3 style="margin-bottom:2px">Services yesterday</h3><table class="tb" style="font-size:10.5px"><tr>{svc1}</tr></table></div>'
    p1 = _page2(top.replace("{title}", "Sale Review").replace("{extra}", hero) + comp + mtd + f'<div class="grid">{pets}{appt}</div>' + services1
                + '<div class="small muted" style="text-align:center;margin-top:-3px">Vet on Wheels left out · Pet walk-ins = unique pets per day · ADS = MTD revenue ÷ days</div>')

    # ---- page 2: scorecard
    (cdn, cds), (cmn, cms) = rv["clin_tot"]
    (vdn, vds), (vmn, vms) = rv["vacc_tot"]
    (gdn, gdc), (gmn, gmc) = rv["groom_tot"]
    pct = lambda c_, n_: f"{100 * c_ / n_:.1f}%" if n_ else "–"
    kpis = (f'<div class="kpis"><div class="kpi" style="--c:{C["teal"]}"><div class="l">Clinical ABV</div><div class="v">{rs(cds / cdn if cdn else None)}</div><div class="s">{cdn} pets · MTD {rs(cms / cmn if cmn else None)}</div></div>'
            f'<div class="kpi" style="--c:{C["vb"]}"><div class="l">Vaccination ABV</div><div class="v">{rs(vds / vdn if vdn else None)}</div><div class="s">{vdn} pets · MTD {rs(vms / vmn if vmn else None)}</div></div>'
            f'<div class="kpi" style="--c:{C["vio"]}"><div class="l">Grooming combo</div><div class="v">{pct(gdc, gdn)}</div><div class="s">{gdc} of {gdn} · MTD {pct(gmc, gmn)}</div></div></div>')
    def abv_card(title, rows, tots, sub):
        (dn, ds), (mn, ms_) = tots
        h_ = ('<tr><th>Doctor</th><th>Pets<br>yday</th><th>ABV<br>yday</th><th>Pets<br>MTD</th><th>ABV<br>MTD</th></tr>')
        body = "".join(f'<tr><td>{_esc(r[0][:30])}</td><td class=hl>{r[1]}</td><td class=hl>{rs(r[2])}</td><td>{r[3]}</td><td>{rs(r[4])}</td></tr>' for r in rows)
        body += f'<tr class="b"><td>Unit total</td><td>{dn}</td><td>{rs(ds / dn if dn else None)}</td><td>{mn}</td><td>{rs(ms_ / mn if mn else None)}</td></tr>'
        return f'<div class="card"><h3>{title} <span>{sub}</span></h3><table class="tb">{h_}{body}</table></div>'
    clin = abv_card("Clinical ABV", rv["clin"], rv["clin_tot"], "net sales per billed pet per day")
    vacc = abv_card("Vaccination ABV", rv["vacc"], rv["vacc_tot"], "VetBuddy + Gofrugal vaccines · incl. cold-chain & disposable")
    gh = '<tr><th>Groomer</th><th>Groomed<br>yday</th><th>Combo<br>yday</th><th>Rate</th><th>Groomed<br>MTD</th><th>Combo<br>MTD</th><th>Rate</th></tr>'
    gb = "".join(f'<tr><td>{_esc(r[0])}</td><td class=hl>{r[1]}</td><td class=hl>{r[2]}</td><td class=hl>{pct(r[2], r[1])}</td><td>{r[3]}</td><td>{r[4]}</td><td>{pct(r[4], r[3])}</td></tr>' for r in rv["groom"])
    gb += f'<tr class="b"><td>Team</td><td>{gdn}</td><td>{gdc}</td><td>{pct(gdc, gdn)}</td><td>{gmn}</td><td>{gmc}</td><td>{pct(gmc, gmn)}</td></tr>'
    groom = f'<div class="card"><h3>Groomers’ combo conversion <span>pet visits</span></h3><table class="tb">{gh}{gb}</table></div>'
    cs, cp = d.get("cat_sales", {}), d.get("cat_pets") or {}
    svc = "".join(f'<td>{lab}<br><b>{cp.get(k, 0)}</b> pets · {inr(cs.get(k, 0))}</td>' for lab, k in (("Clinical", "clin"), ("Vaccination", "vacc"), ("Grooming", "groom"), ("Boarding", "board")))
    services = f'<div class="card" style="padding:6px 12px"><h3 style="margin-bottom:2px">Services yesterday</h3><table class="tb" style="font-size:10.5px"><tr>{svc}</tr></table></div>'
    docs = o["doctors"][:5]
    dmx = max([r_[3] + max(r_[4], 0) for r_ in docs] + [1])
    plural = lambda k, w: f'{k} {w}{"" if k == 1 else "s"}'
    drows = "".join(
        f'<div class="odoc"><div><div class="nm">{_esc(r_[0])}</div><div class="sm">{plural(r_[1], "invoice")} · {plural(r_[2], "pet")}</div></div>'
        f'<div><div class="track" style="height:9px"><div class="fill" style="width:{100 * r_[3] / dmx:.1f}%;background:{C["vb"]}"></div>'
        f'<div class="fill" style="width:{100 * max(r_[4], 0) / dmx:.1f}%;background:{C["gf"]};margin-left:2px"></div></div>'
        f'<div class="ab">Avg bill <b>{inr(r_[5])}</b> · VetBuddy {inr(r_[3])} · <span class="o">Gofrugal <b style="color:#c2410c">{inr(r_[4])}</b></span></div></div>'
        f'<div class="tv">{inr(r_[3] + r_[4])}</div></div>' for r_ in docs) or '<div class="small muted">No doctor bills yesterday</div>'
    dvb, dgf = sum(r_[3] for r_ in docs), sum(r_[4] for r_ in docs)
    overall = (f'<div class="card ocard"><h3>Doctors – overall ABV <span><i style="display:inline-block;width:7px;height:7px;border-radius:2px;background:{C["vb"]}"></i> VetBuddy &nbsp;'
               f'<i style="display:inline-block;width:7px;height:7px;border-radius:2px;background:{C["gf"]}"></i> <b style="color:#c2410c">Gofrugal {inr(dgf)}</b></span></h3>{drows}</div>')
    cv = rv.get("conv")
    if cv:
        pc_ = lambda k_, n_: f'<b>{k_}</b> <span class="muted">{100 * k_ / n_:.0f}%</span>' if n_ else "–"
        hdr = ('<tr><th>Booked for</th><th>Done<br>yday</th><th>→ Clinical</th><th>→ Vaccine</th><th>→ Grooming</th>'
               '<th>Done<br>MTD</th><th>→ Clinical</th><th>→ Vaccine</th><th>→ Grooming</th></tr>')
        body = ""
        for lab in ("Clinical", "Grooming", "Vaccine"):
            dd, mm = cv[lab]["d"], cv[lab]["m"]
            if not dd["n"] and not mm["n"]:
                continue
            cell = lambda x_, y_: "·" if y_ == lab else pc_(x_.get(y_, 0), x_["n"])
            body += (f'<tr><td><b>{lab}</b></td><td class=hl>{dd["n"]}</td>' + "".join(f'<td class=hl>{cell(dd, y_)}</td>' for y_ in ("Clinical", "Vaccine", "Grooming"))
                     + f'<td>{mm["n"]}</td>' + "".join(f'<td>{cell(mm, y_)}</td>' for y_ in ("Clinical", "Vaccine", "Grooming")) + '</tr>')
        conv_card = f'<div class="card"><h3>Appointment cross-conversion <span>completed bookings that also took another service</span></h3><table class="tb" style="font-size:10.5px">{hdr}{body}</table></div>'
    else:
        conv_card = ""
    top2 = (f'<div class="top"><div class="brand">SANCHU PET HOSPITAL · {UNIT.upper()}</div><div class="row sb">'
            f'<div class="title">Daily Review Scorecard</div><div class="date" style="text-align:right">{day.strftime("%a, %d %b %Y")}<br>MTD {m["first"].strftime("%d")}–{day.strftime("%d %b")}</div></div></div>')
    p2 = _page2(top2
                + overall + clin + vacc + groom + conv_card
                , "p2")
    return [p1, p2]


CSS3 = """
.ins{gap:7px}
.ins .top{flex-shrink:0;padding:10px 16px}.ins .title{font-size:17px}
.ins .card{padding:7px 12px;flex-shrink:0}
.ins .card h3{font-size:calc(var(--f) * 1.08);margin-bottom:3px}
.ln{font-size:var(--f);line-height:1.32;padding:1.5px 0;color:#1f2937}
.ln.b{padding-left:11px;position:relative}.ln.b:before{content:"";position:absolute;left:1px;top:calc(var(--f) * .55);width:5px;height:5px;border-radius:50%;background:#14b8a6}
.ln.rk{display:flex;justify-content:space-between;border-top:1px solid #f1f5f9;padding:2.5px 2px}
.ln.rk.me{background:#fff7ed;color:#c2410c;font-weight:800;border-radius:6px}
.ln.nt{color:#0f766e;font-weight:600;margin-top:2px}
.ln.ft{font-size:calc(var(--f) * .85);color:#6b7280;font-style:italic}
"""


def _wa_html(t):
    t = _esc(t)
    t = re.sub(r"\*([^*\n]+)\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w])_([^_\n]+)_(?![\w])", r"<i>\1</i>", t)
    return t


def build_text_page(text, day):
    """the WhatsApp summary as a 9:16 picture - every line kept; the font shrinks until it all fits"""
    lines = text.replace("\r", "").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    title = re.sub(r"^\*|\*$", "", lines.pop(0).strip()) if lines else "Daily insights"
    secs, cur = [], None
    for ln in lines:
        st = ln.strip()
        if not st:
            cur = None
            continue
        hm = re.fullmatch(r"\*([^*]+)\*", st)
        if hm and not re.match(r"^\*?(🥇|🥈|🥉|\d+\.)", st):
            cur = {"h": hm.group(1), "rows": []}
            secs.append(cur)
            continue
        if cur is None:
            cur = {"h": "", "rows": []}
            secs.append(cur)
        cur["rows"].append(st)
    cards = []
    for sct in secs:
        rows = []
        for st in sct["rows"]:
            raw = st.strip("*").strip()
            if re.match(r"^(🥇|🥈|🥉|\d+\.)\s", raw):
                me = "◀" in raw
                raw = raw.replace("◀", "").strip()
                m = re.match(r"^(\S+)\s+(.+?)\s+(₹[\d,.]+[KL]?|[\d,.]+%?)$", raw)
                body = (f'<span>{_esc(m.group(1))}&nbsp; {_esc(m.group(2))}</span><span>{_esc(m.group(3))}</span>' if m
                        else f"<span>{_wa_html(raw)}</span>")
                rows.append(f'<div class="ln rk{" me" if me else ""}">{body}</div>')
            elif st.startswith("•"):
                rows.append(f'<div class="ln b">{_wa_html(st.lstrip("•").strip())}</div>')
            elif st.startswith("→"):
                rows.append(f'<div class="ln nt">{_wa_html(st)}</div>')
            elif st.startswith("_") and st.endswith("_"):
                rows.append(f'<div class="ln ft">{_esc(st.strip("_"))}</div>')
            else:
                rows.append(f'<div class="ln">{_wa_html(st)}</div>')
        h = f"<h3>{_wa_html(sct['h'])}</h3>" if sct["h"] else ""
        cards.append(f'<div class="card">{h}{"".join(rows)}</div>')
    top = (f'<div class="top"><div class="brand">SANCHU PET HOSPITAL · {UNIT.upper()}</div>'
           f'<div class="title">Daily Insights</div><div class="date">{_esc(title)}</div></div>')
    fit = ("<script>(function(){var f=13;var b=document.body;"
           "function over(){return b.scrollHeight>960||Array.from(b.children).some(function(c){return c.getBoundingClientRect().bottom>952});}"
           "b.style.setProperty('--f',f+'px');while(over()&&f>6.5){f-=0.25;b.style.setProperty('--f',f+'px');}"
           "document.title='fit:'+f+(over()?':OVER':'');})();</script>")
    return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">'
            f'<style>{CSS2 + CSS3}</style></head><body class="ins">{top}{"".join(cards)}{fit}</body></html>')


def draw(o, day, path, rv=None, text=None):
    """9:16 pictures (540x960 css px at 2x = 1080x1920): Sale Review + Daily Scorecard (+ the summary text as a picture)"""
    path = Path(path)
    outs = [path, path.with_name(path.stem + "_2" + path.suffix), path.with_name(path.stem + "_3" + path.suffix)]
    try:
        pages = build_pages(o, rv, day) if rv else [build_page(o, day)]
        if text:
            pages = list(pages) + [build_text_page(text, day)]
            outs = outs[:len(pages) - 1] + [outs[2]]
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            try:
                b = p.chromium.launch(channel="chrome")
            except Exception:  # noqa: BLE001
                b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 540, "height": 960}, device_scale_factor=2)
            for html, out in zip(pages, outs):
                pg.set_content(html, wait_until="networkidle", timeout=30000)
                pg.wait_for_timeout(300)
                if html.find("Daily Insights") > 0:
                    pg.evaluate("document.fonts.ready")
                    pg.set_content(html, wait_until="networkidle", timeout=30000)
                    pg.wait_for_timeout(500)
                    log.info("Summary picture: %s", pg.title())
                pg.screenshot(path=str(out), clip={"x": 0, "y": 0, "width": 540, "height": 960})
            b.close()
        return outs[:len(pages)]
    except Exception as e:  # noqa: BLE001
        log.warning("Graphical picture failed (%s) - using the simple layout", str(e)[:150])
    draw_mpl(o, day, path)
    return [path]


# ---------------------------------------------------------------- WhatsApp (Green API)
_CHAT_IDS = {}


def wa_chat_id(base, inst, tok, chat):
    chat = chat.strip()
    if chat in _CHAT_IDS:
        return _CHAT_IDS[chat]
    cid = _wa_chat_id(base, inst, tok, chat)
    _CHAT_IDS[chat] = cid
    return cid


def _wa_chat_id(base, inst, tok, chat):
    if chat.endswith(("@c.us", "@g.us")):
        return chat
    digits = re.sub(r"\D", "", chat)
    if len(digits) >= 10 and len(digits) <= 13 and digits == chat.replace("+", "").replace(" ", ""):
        return (digits if len(digits) > 10 else "91" + digits) + "@c.us"
    r = requests.get(f"{base}/waInstance{inst}/getContacts/{tok}", timeout=60)
    r.raise_for_status()
    norm = lambda t: re.sub(r"[\s\-\u2013\u2014_]+", " ", str(t)).strip().lower()
    groups = [c for c in r.json() if str(c.get("id", "")).endswith("@g.us")]
    for c in groups:
        if norm(c.get("name", "")) == norm(chat):
            return c["id"]
    hit = [c for c in groups if norm(chat) in norm(c.get("name", ""))]
    if len(hit) == 1:
        return hit[0]["id"]
    raise RuntimeError("WhatsApp group not found by that name")


def wa_send(png: Path, caption: str, chats_env="ADYAR_WA_CHAT"):
    base = (os.environ.get("GREEN_API_URL") or "https://api.green-api.com").rstrip("/")
    inst, tok = os.environ.get("GREEN_ID_INSTANCE", ""), os.environ.get("GREEN_API_TOKEN", "")
    chats = [c for c in re.split(r"[;\n]", os.environ.get(chats_env, "")) if c.strip()]
    if not (inst and tok and chats):
        log.warning("WhatsApp not sent: GREEN_ID_INSTANCE / GREEN_API_TOKEN / %s not set", chats_env)
        return False
    ok = True
    for chat in chats:
        cid = wa_chat_id(base, inst, tok, chat)
        with open(png, "rb") as f:
            r = requests.post(f"{base}/waInstance{inst}/sendFileByUpload/{tok}",
                              data={"chatId": cid, "fileName": png.name, "caption": caption},
                              files={"file": (png.name, f, "image/png")}, timeout=120)
        good = r.status_code == 200 and "idMessage" in r.text
        log.info("WhatsApp %s: %s (%s, %s, %d KB) %s", "sent" if good else "FAILED", "group" if cid.endswith("@g.us") else "number",
                 r.status_code, r.url.split("/waInstance")[0], png.stat().st_size // 1024, r.text[:120])
        ok = ok and good
    return ok


# ---------------------------------------------------------------- insights text (sent with the pictures)
def _pct(a, b):
    return None if not b else 100.0 * (a - b) / b


def _arrow(p):
    if p is None:
        return "–"
    return f"{'▲' if p >= 0 else '▼'} {abs(p):.0f}%"


def insights(o, P, Pl, day, lm_from, lm_to):
    me = UNIT.title()
    first = day.replace(day=1)
    ud, um = unit_blocks(P, day), unit_blocks(P, day, first)
    ul = unit_blocks(Pl, lm_to, lm_from) if Pl is not None else {}
    d, m, a = o["day"], o["mtd"], o.get("appts")
    medal = ["🥇", "🥈", "🥉"] + [f"{i}." for i in range(4, 20)]
    L = [f"*Sanchu {me} – {day.strftime('%a, %d %b %Y')}*", ""]

    # yesterday
    ser = o.get("series") or []
    davg = sum(t for _, _, t in ser) / len(ser) if ser else 0
    best = max(ser, key=lambda r: r[2]) if ser else None
    L.append("*📊 Yesterday*")
    vs_avg = _pct(d["total"], davg)
    L.append(f"• Sales {inr(d['total'])} ({_arrow(vs_avg)} vs this month's daily avg {inr(davg)})"
             + (" – best day of the month so far 🎉" if best and best[0] == day and len(ser) > 2 else ""))
    if Pl is not None:
        sd = unit_blocks(Pl, lm_to).get(next((u for u in ul if u.lower() == me.lower()), ""), None)
        if sd and sd["total"]:
            L.append(f"• vs same day last month ({lm_to.strftime('%a %d %b')}: {inr(sd['total'])}): {_arrow(_pct(d['total'], sd['total']))}")
    L.append(f"• {d['walkins']} walk-ins, {d['pets']} pets" +
             (f", {d['new_pets']} new ({round(100 * d['new_pets'] / d['pets'])}%)" if d.get("new_pets") is not None and d["pets"] else ""))
    L.append(f"• Avg bill {inr(d['abv'])} vs MTD {inr(m['abv'])} ({_arrow(_pct(d['abv'], m['abv']))})")
    if a and a["total"]:
        L.append(f"• Appointments {a['total']}: {a['completed']} completed ({round(100 * a['completed'] / a['total'])}%), "
                 f"{a['noshow']} no-show, {a['cancelled']} cancelled")
    docs = o["doctors"]
    if docs:
        top = max(docs, key=lambda r: r[3] + r[4])
        hi = max((r for r in docs if r[1] >= 2), key=lambda r: r[5], default=None)
        L.append(f"• Top doctor by sales: {top[0]} ({inr(top[3] + top[4])})" +
                 (f"; best avg bill: {hi[0]} ({inr(hi[5])})" if hi and hi[0] != top[0] else ""))
    ci = d.get("cat_items", {})
    L.append("")
    L.append("*🩺 Services yesterday*")
    for lab, k, ck in (("Clinical", "clin", "clinical"), ("Vaccination", "vacc", "vaccine"),
                       ("Grooming", "groom", "grooming"), ("Boarding", "board", "boarding")):
        n_s, n_p = ci.get(k, 0), d.get("cat_pets", {}).get(k, 0)
        L.append(f"• {lab}: {n_s} service{'' if n_s == 1 else 's'} · {n_p} pet{'' if n_p == 1 else 's'}")
    multi = d.get("multi_pets", 0)
    L.append(f"• Total {d['pets']} pets" + (f" ({multi} had more than one service)" if multi > 0 else ""))
    L.append("")

    # ABV leaderboards
    def board(blocks, key, fmt, title, minv=0):
        rows = sorted(((u, b) for u, b in blocks.items() if b["invoices"] > minv), key=lambda r: -r[1][key])
        if not rows:
            return
        net_inv = sum(b["invoices"] for _, b in rows)
        net = sum(b["total"] for _, b in rows) / net_inv if key == "abv" and net_inv else None
        L.append(f"*{title}*")
        rank = None
        for i, (u, b) in enumerate(rows):
            mark = u.lower() == me.lower()
            if mark:
                rank = i + 1
            line = f"{medal[i]} {u} {fmt(b[key])}"
            L.append(f"*{line} ◀*" if mark else line)
        if rank:
            lead = rows[0][1][key]
            mine = dict(rows)[next(u for u, _ in rows if u.lower() == me.lower())][key]
            msg = f"→ {me} is #{rank} of {len(rows)}"
            if rank > 1:
                msg += f", {fmt(lead - mine)} behind {rows[0][0]}"
            elif len(rows) > 1:
                msg += f", {fmt(mine - rows[1][1][key])} ahead of {rows[1][0]}"
            if net:
                msg += f"; network avg {fmt(net)}"
            L.append(msg)
        L.append("")

    board(ud, "abv", inr, "🏆 Avg bill leaderboard – yesterday", minv=0)

    net_tot = sum(b["total"] for b in um.values()) or 1
    # business summary
    import calendar
    dim = calendar.monthrange(day.year, day.month)[1]
    days_done = max(o.get("mtd_days") or day.day, 1)
    proj = m["total"] / day.day * dim
    L.append(f"*📈 {me} business summary – MTD*")
    lm = ul.get(next((u for u in ul if u.lower() == me.lower()), ""), None) if ul else None
    if lm:
        L.append(f"• vs {lm_from.strftime('%d')}–{lm_to.strftime('%d %b')}: sales {_arrow(_pct(m['total'], lm['total']))}, "
                 f"walk-ins {_arrow(_pct(m['walkins'], lm['walkins']))}, avg bill {_arrow(_pct(m['abv'], lm['abv']))}")
        L.append(f"• Mix vs last month: clinical {m['clinical']} ({_arrow(_pct(m['clinical'], lm['clinical']))}), "
                 f"grooming {m['grooming']} ({_arrow(_pct(m['grooming'], lm['grooming']))}), "
                 f"vaccination {m['vaccine']} ({_arrow(_pct(m['vaccine'], lm['vaccine']))}), "
                 f"boarding {m['boarding']} ({_arrow(_pct(m['boarding'], lm['boarding']))})")
    L.append(f"• Run-rate {inr(m['total'] / day.day)}/day → month on track for ~{_short(proj)}")
    L.append("")
    L.append("_Vet on Wheels left out. Avg bill = (VetBuddy + Gofrugal) ÷ invoices._")
    text = "\n".join(L)
    return ai_rewrite(text) or text


def ai_rewrite(text):
    """Optional: if ANTHROPIC_API_KEY is set, Claude turns the facts into a sharper write-up."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    prompt = ("You are the business analyst for Sanchu Animal Hospital. Below is yesterday's report for one unit, "
              "with leaderboards across all units. Rewrite it as a WhatsApp message for the unit head: keep every "
              "leaderboard exactly as given (same lines, same numbers), keep WhatsApp *bold* formatting, then add a "
              "section '*🧠 Insights*' with 3-5 short, specific, numbers-based observations and one clear action for today. "
              "Do not invent numbers that are not in the report. Max 3000 characters.\n\n" + text)
    try:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=90,
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": os.environ.get("ADYAR_AI_MODEL", "claude-sonnet-5-5"), "max_tokens": 1500,
                                "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        out = "".join(b.get("text", "") for b in r.json().get("content", []))
        return out.strip() or None
    except Exception as e:  # noqa: BLE001
        log.warning("AI write-up skipped: %s", str(e)[:150])
        return None


def wa_text(text):
    base = (os.environ.get("GREEN_API_URL") or "https://api.green-api.com").rstrip("/")
    inst, tok = os.environ.get("GREEN_ID_INSTANCE", ""), os.environ.get("GREEN_API_TOKEN", "")
    chats = [c for c in re.split(r"[;\n]", os.environ.get("ADYAR_WA_CHAT", "")) if c.strip()]
    if not (inst and tok and chats):
        return False
    ok = True
    for chat in chats:
        cid = wa_chat_id(base, inst, tok, chat)
        r = requests.post(f"{base}/waInstance{inst}/sendMessage/{tok}", json={"chatId": cid, "message": text}, timeout=60)
        good = r.status_code == 200 and "idMessage" in r.text
        log.info("WhatsApp insights %s", "sent" if good else f"FAILED ({r.status_code})")
        ok = ok and good
    return ok


# ---------------------------------------------------------------- main
def wait_for_sales_report(latest):
    """22 Dec 2026: the Daily Sales Report goes to WhatsApp FIRST. Wait until the Sheet script (SharePointImport.gs)
    saves today's status in Gofrugal Upload/Sales_Report_Status.json (posted / stopped / post_failed);
    send anyway at `latest` (HH:MM IST) so the pictures are never lost."""
    import time
    today, last = dt.datetime.now(IST).date().isoformat(), _ist_today_at(latest)
    while True:
        st = {}
        try:
            h = {"Authorization": f"Bearer {vs.graph_token()}"}
            drive = vs.sp_drive(h)["id"]
            r = requests.get(f"{vs.GRAPH}/drives/{drive}/root:/{quote(FOLDERS_GF[0])}/Sales_Report_Status.json:/content",
                             headers=h, timeout=60)
            if r.status_code == 200:
                st = r.json()
        except Exception as e:  # noqa: BLE001
            log.warning("Sales report status not readable: %s", str(e)[:150])
        if st.get("date") == today:
            log.info("Sales report %s at %s - sending the pictures now", st.get("state"), st.get("at"))
            return
        if dt.datetime.now(IST) >= last:
            log.warning("No sales report status for today by %s IST - sending the pictures anyway", latest)
            return
        log.info("Waiting for the Daily Sales Report to be posted first - checking again in 2 min (latest %s)", latest)
        time.sleep(120)


def _ist_today_at(hhmm):
    hh, mm = (int(x) for x in hhmm.split(":"))
    now = dt.datetime.now(IST)
    return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="day (YYYY-MM-DD), default yesterday")
    ap.add_argument("--no-send", action="store_true")
    ap.add_argument("--units-only", action="store_true", help="only the all-units pictures (UNITS_WA_CHAT), not the Adyar group")
    ap.add_argument("--send-at", default="", help="HH:MM IST - build early, send exactly at this time")
    ap.add_argument("--wait-until", default="", help="HH:MM IST - keep checking for yesterday's files until then")
    ap.add_argument("--after-sales-report", default="",
                    help="HH:MM IST - send only after today's Daily Sales Report is posted, at the latest at this time")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date) if a.date else (dt.datetime.now(IST) - dt.timedelta(days=1)).date()
    import time
    deadline = _ist_today_at(a.wait_until) if a.wait_until else None
    # the appointment file is nice to have: wait for it only until 15 min before the send time
    appt_dl = (_ist_today_at(a.send_at) - dt.timedelta(minutes=15)) if a.send_at else deadline
    while True:
        h = {"Authorization": f"Bearer {vs.graph_token()}"}
        drive = vs.sp_drive(h)["id"]
        vbi = pick_mtd(h, drive, FOLDERS_VB, "VetBuddy_GoodsServices", day)
        gfi = pick_mtd(h, drive, FOLDERS_GF, "Gofrugal_Pharmacy", day)
        api = next((it for it in children(h, drive, AP_FOLDER) if it["name"] == f"VetBuddy_AppointmentStatus_{day}.xlsx"), None)
        if vbi and gfi and (api or not deadline or (appt_dl and dt.datetime.now(IST) >= appt_dl)):
            break
        if not deadline or dt.datetime.now(IST) >= deadline:
            break
        log.info("Waiting for yesterday's files (VetBuddy %s, Gofrugal %s, appointments %s) - checking again in 5 min",
                 "yes" if vbi else "no", "yes" if gfi else "no", "yes" if api else "no")
        time.sleep(300)
    if not vbi or not gfi:
        log.error("Yesterday's %s file is not in SharePoint yet", "VetBuddy" if not vbi else "Gofrugal")
        return 3
    log.info("Files: %s, %s, appointments %s", vbi["name"], gfi["name"], "yes" if api else "not yet")
    seen = None
    if vs.SP_MASTER_PATH:
        try:
            mh = vs.sp_drive(h, vs.SP_MASTER_SITE_URL, vs.SP_MASTER_LIBRARY)
            mp = vs.OUTPUT_DIR / "_master_work" / "master_adyar.xlsx"
            vs.sp_download_master(h, mh, mp)
            seen = pets_before(mp, day)
            mp.unlink(missing_ok=True)
            log.info("Pets billed before %s in the master: %d", day, len(seen))
        except Exception as e:  # noqa: BLE001
            log.warning("New / returning pets not worked out: %s", str(e)[:200])
    P = prep(get(h, drive, vbi["id"]), get(h, drive, gfi["id"]))
    apx = get(h, drive, api["id"]) if api else None
    o = compute(None, None, apx, seen, day, P=P)
    # same days last month, for growth
    lm_to = day.replace(day=1) - dt.timedelta(days=1)
    lm_from = lm_to.replace(day=1)
    lm_to = lm_to.replace(day=min(day.day, lm_to.day))
    Pl = None
    try:
        lvb = pick_mtd(h, drive, FOLDERS_VB, "VetBuddy_GoodsServices", lm_to, longest=True)
        lgf = pick_mtd(h, drive, FOLDERS_GF, "Gofrugal_Pharmacy", lm_to, longest=True)
        if lvb and lgf:
            Pl = prep(get(h, drive, lvb["id"]), get(h, drive, lgf["id"]))
            log.info("Last month files: %s, %s", lvb["name"], lgf["name"])
    except Exception as e:  # noqa: BLE001
        log.warning("Last month not loaded: %s", str(e)[:150])
    text = insights(o, P, Pl, day, lm_from, lm_to)
    (vs.OUTPUT_DIR / f"Adyar_Insights_{day}.txt").parent.mkdir(parents=True, exist_ok=True)
    (vs.OUTPUT_DIR / f"Adyar_Insights_{day}.txt").write_text(text, encoding="utf-8")
    d = o["day"]
    log.info("%s: walk-ins %d, pets %d (new %s), total %.0f, doctors %d, groomers %d",
             day, d["walkins"], d["pets"], d.get("new_pets"), d["total"], len(o["doctors"]), len(o["groomers"]))
    png = vs.OUTPUT_DIR / f"Adyar_Daily_{day}.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    rv, Pall, appts_df = None, P, None
    try:
        Pall = tuple(pd.concat([x, y], ignore_index=True) for x, y in zip(P, Pl)) if Pl is not None else P
        appts = []
        names = {it["name"]: it for it in children(h, drive, AP_FOLDER)}
        for k_ in range(day.day):
            dd_ = day.replace(day=1) + dt.timedelta(days=k_)
            it_ = names.get(f"VetBuddy_AppointmentStatus_{dd_}.xlsx")
            if it_:
                appts.append(pd.read_excel(io.BytesIO(get(h, drive, it_["id"]))))
        appts_df = pd.concat(appts, ignore_index=True) if appts else None
        rv = review(Pall, day, appts_df)
    except Exception as e:  # noqa: BLE001
        log.warning("Review numbers not worked out: %s", str(e)[:200])
    pngs = draw(o, day, png, rv, text)   # 14 Dec 2026: the summary goes as a third picture - no text message
    for f in pngs:
        try:
            vs.sp_put_file(h, drive, f, f"{OUT_FOLDER}/{f.name}")
        except Exception as e:  # noqa: BLE001
            log.warning("Copy to SharePoint failed: %s", str(e)[:150])
    unit_pngs = []
    if os.environ.get("UNITS_WA_CHAT", "").strip() or a.units_only:
        unit_pngs = build_all_units(h, drive, P, Pall, apx, appts_df, seen, day)
    if a.no_send:
        return 0
    if a.send_at:
        wait = (_ist_today_at(a.send_at) - dt.datetime.now(IST)).total_seconds()
        if wait > 0:
            log.info("Picture ready - waiting %.0f min to send at %s IST", wait / 60, a.send_at)
            time.sleep(wait)
    if a.after_sales_report:
        wait_for_sales_report(a.after_sales_report)
    cap = f"Sanchu Adyar – {day.strftime('%d %b %Y')}: walk-ins {d['walkins']}, sales {inr(d['total'])}"
    ok = True
    if not a.units_only:
        for f in pngs:                       # pictures back to back, no caption, no text below (14 Dec 2026)
            ok = wa_send(f, "") and ok
        if len(pngs) < 3:                    # summary picture failed - fall back to the text so nothing is lost
            ok = wa_text(text) and ok
    uat = os.environ.get("UNITS_SEND_AT", "").strip()
    if unit_pngs and a.send_at and uat:  # scheduled run: the all-units pictures go at their own time (9:04 AM)
        wait = (_ist_today_at(uat) - dt.datetime.now(IST)).total_seconds()
        if wait > 0:
            log.info("Unit pictures ready - waiting %.0f min to send at %s IST", wait / 60, uat)
            time.sleep(wait)
    for f in unit_pngs:                  # every unit, 2 pictures each, to UNITS_WA_CHAT
        ok = wa_send(f, "", "UNITS_WA_CHAT") and ok
    return 0 if ok else 1


def build_all_units(h, drive, P, Pall, apx, appts_df, seen, day):
    """the Sale Review + Daily Scorecard pictures for every unit (no summary picture)"""
    global UNIT
    keep, outs = UNIT, []
    try:
        for c in re.split(r"[;\n]", os.environ.get("UNITS_WA_CHAT", "")):
            if c.strip():
                cid = wa_chat_id((os.environ.get("GREEN_API_URL") or "https://api.green-api.com").rstrip("/"),
                                 os.environ.get("GREEN_ID_INSTANCE", ""), os.environ.get("GREEN_API_TOKEN", ""), c)
                log.info("Units group '%s' found (%s)", c.strip(), "group" if cid.endswith("@g.us") else "number")
    except Exception as e:  # noqa: BLE001
        log.warning("Units group not found: %s", str(e)[:150])
    for u in ALL_UNITS:
        UNIT = u
        try:
            o = compute(None, None, apx, seen, day, P=P)
            if not o["mtd"]["invoices"]:
                log.info("%s: no bills this month - skipped", u)
                continue
            rv = review(Pall, day, appts_df)
            png = vs.OUTPUT_DIR / "units" / f"{u.replace(' ', '_')}_Daily_{day}.png"
            png.parent.mkdir(parents=True, exist_ok=True)
            got = draw(o, day, png, rv, None)
            d = o["day"]
            log.info("%s: walk-ins %d, total %.0f, %d pictures", u, d["walkins"], d["total"], len(got))
            for f in got:
                try:
                    vs.sp_put_file(h, drive, f, f"Unit Daily/{f.name}")
                except Exception as e:  # noqa: BLE001
                    log.warning("Copy to SharePoint failed: %s", str(e)[:150])
            outs += got
        except Exception as e:  # noqa: BLE001
            log.warning("%s: pictures not made (%s)", u, str(e)[:200])
    UNIT = keep
    return outs


if __name__ == "__main__":
    sys.exit(main())
