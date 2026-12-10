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


def pick_mtd(h, drive, folders, prefix, day):
    """The MTD file of day's month that reaches day (newest such)."""
    best = None
    for f in folders:
        for it in children(h, drive, f):
            m = re.match(rf"{prefix}_MTD_(\d{{4}}-\d{{2}}-\d{{2}})_to_(\d{{4}}-\d{{2}}-\d{{2}})\.xlsx$", it["name"])
            if m and m.group(1)[:7] == day.strftime("%Y-%m") and m.group(2) >= day.isoformat():
                if not best or m.group(2) < best[0]:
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


def compute(vbx, gfx, apx, seen, day):
    v = pd.read_excel(io.BytesIO(vbx))
    v = v[v["Billed Clinic"].astype(str).str.contains(UNIT, case=False, na=False)].copy()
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
    gs = gs[gs["Outlet Name"].astype(str).str.contains(UNIT, case=False, na=False)].copy()
    gr = gr[gr["Outlet Name"].astype(str).str.contains(UNIT, case=False, na=False)].copy()
    gs["day"] = pd.to_datetime(gs["Bill Dt."], dayfirst=True, errors="coerce").dt.date
    gr["day"] = pd.to_datetime(gr["Return Date"], dayfirst=True, errors="coerce").dt.date
    gs["amt"] = pd.to_numeric(gs["Item Amt BeforeTax"], errors="coerce").fillna(0)
    gr["amt"] = pd.to_numeric(gr["Sub Total"], errors="coerce").fillna(0)
    gs["doc"] = gs["Doctor Name"].map(gdoc)
    vd = set((code(r["Doctor"]) or r["Doctor"], r["day"]) for _, r in v[v["vow"]].iterrows())
    gs = gs[[(d, x) not in vd for d, x in zip(gs["doc"], gs["day"])]]

    c = v[~v["vow"]]

    def block(x, g, rt):
        vb, gf = x["amt"].sum(), g["amt"].sum() - rt["amt"].sum()
        inv = x["Invoice #"].nunique()
        cl = lambda k: x.loc[x["k"] == k, "cid"].nunique()
        return dict(walkins=x["cid"].nunique(), pets=x["pet"].nunique(), clinical=cl("clin"), vaccine=cl("vacc"),
                    grooming=cl("groom"), boarding=cl("board"), invoices=inv, vetbuddy=vb, gofrugal=gf,
                    total=vb + gf, abv=(vb + gf) / inv if inv else 0)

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
        a = a[a["Clinic"].astype(str).str.contains(UNIT, case=False, na=False)]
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

    ax.text(4, Y, f"Sanchu Adyar – Daily Report", fontsize=17, weight="bold", color=ink, va="top")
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
    Y = head(Y, "Appointments (Adyar, that day)")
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


def build_html(o, day):
    d, m, a = o["day"], o["mtd"], o.get("appts")
    C = dict(teal="#0f766e", teal2="#14b8a6", vb="#257de0", gf="#f47230", new="#00b894", old="#257de0",
             ok="#16a34a", warn="#f59e0b", bad="#ef4444", gray="#9ca3af")
    mon = day.strftime("%b")

    # --- month bars (daily sales)
    ser = o.get("series") or []
    mx = max([t for _, _, t in ser] + [1])
    bars = []
    n = max(len(ser), 1)
    W, H = 372, 92
    bw = min(26, (W - 2 * (n - 1)) / n)
    step = bw + 2 if n > 1 else bw
    x0 = (W - (step * n - 2)) / 2
    for i, (dd, wk, t) in enumerate(ser):
        h = max(3, (H - 18) * t / mx)
        x = x0 + i * step
        y = H - 14 - h
        last = dd == day
        col = C["teal"] if last else "#99d5cf"
        bars.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="3" fill="{col}"/>')
        if last or n <= 10 or i % 5 == 0:
            bars.append(f'<text x="{x + bw / 2:.1f}" y="{H - 2}" text-anchor="middle" class="ax">{dd.day}</text>')
        if last:
            bars.append(f'<text x="{min(max(x + bw / 2, 22), W - 22):.1f}" y="{y - 4:.1f}" text-anchor="middle" class="lab">{_short(t)}</text>')
    month_svg = f'<svg width="{W}" height="{H}" viewBox="0 0 {W} {H}">{"".join(bars)}</svg>'

    # --- sales split bar
    vb, gf = max(d["vetbuddy"], 0), max(d["gofrugal"], 0)
    tot = (vb + gf) or 1
    split = (f'<div class="split"><div style="width:{100 * vb / tot:.1f}%;background:{C["vb"]}"></div>'
             f'<div style="width:{100 * gf / tot:.1f}%;background:{C["gf"]}"></div></div>')

    # --- pets donut
    npets, opets = d.get("new_pets"), d.get("old_pets")
    if npets is None:
        pet_donut = _donut([(d["pets"], C["gray"])])
        pet_leg = '<div class="muted small">New / returning not available today</div>'
    else:
        pet_donut = _donut([(npets, C["new"]), (opets, C["old"])])
        pet_leg = (f'<div class="leg"><i style="background:{C["new"]}"></i><b>{npets}</b>&nbsp;new pets</div>'
                   f'<div class="leg"><i style="background:{C["old"]}"></i><b>{opets}</b>&nbsp;returning</div>')

    # --- services bars
    svc = [("Clinical", d["clinical"], m["clinical"]), ("Vaccination", d["vaccine"], m["vaccine"]),
           ("Grooming", d["grooming"], m["grooming"]), ("Boarding", d["boarding"], m["boarding"])]
    smx = max([v for _, v, _ in svc] + [1])
    svc_html = "".join(
        f'<div class="hrow"><div class="hl">{k}</div><div class="track"><div class="fill" '
        f'style="width:{max(2, 100 * v / smx):.1f}%;background:{C["teal2"]}"></div></div>'
        f'<div class="hv"><b>{v}</b><span class="muted"> · {mm}</span></div></div>' for k, v, mm in svc)

    # --- appointments
    if a and a["total"]:
        segs = [("Completed", a["completed"], C["ok"]), ("No show", a["noshow"], C["warn"]),
                ("Cancelled", a["cancelled"], C["bad"]), ("Others", a["others"], C["gray"])]
        ap_bar = '<div class="split tall">' + "".join(
            f'<div style="width:{100 * v / a["total"]:.1f}%;background:{c}"></div>' for _, v, c in segs if v) + "</div>"
        ap_leg = "".join(f'<div class="leg"><i style="background:{c}"></i><b>{v}</b>&nbsp;{k}'
                         f'<span class="muted">&nbsp;{round(100 * v / a["total"])}%</span></div>'
                         for k, v, c in segs if v or k != "Others")
        ap_html = (f'<div class="row sb"><div><span class="big2">{a["total"]}</span> <span class="muted">appointments</span></div>'
                   f'<div class="pill" style="background:#dcfce7;color:#166534">{round(100 * a["completed"] / a["total"])}% completed</div></div>'
                   f'{ap_bar}<div class="legs">{ap_leg}</div>')
    else:
        ap_html = '<div class="muted">Appointment Status file for this day is not in SharePoint yet.</div>'

    # --- doctors
    docs = o["doctors"]
    dmx = max([r[3] + max(r[4], 0) for r in docs] + [1])
    doc_html = "".join(
        f'<div class="doc"><div class="row sb"><div class="dn">{_esc(r[0][:30])}</div>'
        f'<div class="pill">Avg bill {inr(r[5])}</div></div>'
        f'<div class="row"><div class="track t2"><div class="fill" style="width:{100 * r[3] / dmx:.1f}%;background:{C["vb"]}"></div>'
        f'<div class="fill" style="width:{100 * max(r[4], 0) / dmx:.1f}%;background:{C["gf"]};margin-left:2px"></div></div>'
        f'<div class="hv"><b>{inr(r[3] + r[4])}</b></div></div>'
        f'<div class="muted small">{r[1]} invoice{"s" if r[1] != 1 else ""} · {r[2]} pet{"s" if r[2] != 1 else ""} · VetBuddy {inr(r[3])} · Gofrugal {inr(r[4])}</div></div>'
        for r in docs) or '<div class="muted">No doctor bills yesterday</div>'

    # --- groomers
    gro = o["groomers"]
    gmx = max([r[1] for r in gro] + [1])
    gro_html = "".join(
        f'<div class="hrow"><div class="hl gl">{_esc(_gname(r[0]))}</div>'
        f'<div class="track"><div class="fill" style="width:{max(2, 100 * r[1] / gmx):.1f}%;background:#a78bfa"></div></div>'
        f'<div class="hv"><b>{r[1]}</b><span class="muted"> · {inr(r[2])}</span></div></div>' for r in gro) \
        or '<div class="muted">No grooming yesterday</div>'

    abv_delta = d["abv"] - m["abv"]
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:420px;background:#eef2f1;font-family:Inter,'Noto Sans','Segoe UI',Roboto,sans-serif;color:#111827;padding:14px}}
.hero{{background:linear-gradient(135deg,#0f766e 0%,#115e59 60%,#134e4a 100%);border-radius:18px;padding:18px 18px 16px;color:#fff;position:relative;overflow:hidden}}
.hero:after{{content:"";position:absolute;right:-40px;top:-40px;width:150px;height:150px;border-radius:50%;background:rgba(255,255,255,.07)}}
.brand{{font-size:11px;letter-spacing:2px;font-weight:600;opacity:.8}}
.title{{font-size:21px;font-weight:800;margin-top:2px}}
.date{{font-size:12.5px;opacity:.85;margin-top:2px}}
.hgrid{{display:flex;gap:10px;margin-top:14px}}
.hk{{flex:1;background:rgba(255,255,255,.12);border-radius:12px;padding:9px 10px}}
.hk .l{{font-size:10.5px;opacity:.8}} .hk .v{{font-size:19px;font-weight:800;margin-top:1px}} .hk .s{{font-size:10px;opacity:.75;margin-top:1px}}
.card{{background:#fff;border-radius:16px;padding:14px 14px 13px;margin-top:10px;box-shadow:0 1px 2px rgba(0,0,0,.04)}}
h3{{font-size:13px;font-weight:700;color:#0f766e;margin-bottom:9px;display:flex;justify-content:space-between;align-items:baseline}}
h3 span{{font-size:10.5px;color:#6b7280;font-weight:500}}
.row{{display:flex;align-items:center;gap:8px}} .sb{{justify-content:space-between}}
.muted{{color:#6b7280}} .small{{font-size:10.5px}}
.big{{font-size:26px;font-weight:800}} .big2{{font-size:20px;font-weight:800}}
.split{{display:flex;gap:2px;height:12px;border-radius:6px;overflow:hidden;margin:8px 0 7px}} .split.tall{{height:16px}}
.legs{{display:flex;flex-wrap:wrap;gap:4px 12px}}
.leg{{font-size:11.5px;display:flex;align-items:center}} .leg i{{width:9px;height:9px;border-radius:3px;margin-right:5px;display:inline-block}}
.pill{{font-size:10.5px;font-weight:600;background:#f1f5f9;color:#334155;border-radius:20px;padding:3px 8px;white-space:nowrap}}
.hrow{{display:flex;align-items:center;gap:8px;margin:6px 0}}
.hl{{width:78px;font-size:11.5px;color:#374151}} .gl{{width:92px}}
.track{{flex:1;height:10px;background:#f1f5f9;border-radius:5px;overflow:hidden;display:flex}}
.track.t2{{height:12px;border-radius:6px}}
.fill{{height:100%;border-radius:4px}}
.hv{{min-width:84px;text-align:right;font-size:12px;white-space:nowrap}}
.doc{{padding:8px 0;border-top:1px solid #f1f5f9}} .doc:first-of-type{{border-top:none;padding-top:0}}
.dn{{font-size:12.5px;font-weight:600}}
.two{{display:flex;gap:10px}} .two .card{{flex:1;margin-top:0}}
.ax{{font-size:9px;fill:#9ca3af;font-family:Inter,sans-serif}} .lab{{font-size:10px;font-weight:700;fill:#0f766e;font-family:Inter,sans-serif}}
.foot{{font-size:9px;color:#6b7280;margin:9px 4px 0;line-height:1.35}}
</style></head><body>
<div class="hero">
  <div class="brand">SANCHU PET HOSPITAL · ADYAR</div>
  <div class="title">Daily Report</div>
  <div class="date">{day.strftime('%A, %d %B %Y')}</div>
  <div class="hgrid">
    <div class="hk"><div class="l">Total sales</div><div class="v">{inr(d['total'])}</div><div class="s">MTD {inr(m['total'])}</div></div>
    <div class="hk"><div class="l">Walk-ins</div><div class="v">{d['walkins']}</div><div class="s">MTD {m['walkins']}</div></div>
    <div class="hk"><div class="l">Avg bill</div><div class="v">{inr(d['abv'])}</div><div class="s">MTD {inr(m['abv'])} {'▲' if abv_delta >= 0 else '▼'}</div></div>
  </div>
</div>

<div class="card">
  <h3>Sales split <span>{d['invoices']} invoices</span></h3>
  {split}
  <div class="legs"><div class="leg"><i style="background:{C['vb']}"></i>VetBuddy&nbsp;<b>{inr(d['vetbuddy'])}</b></div>
  <div class="leg"><i style="background:{C['gf']}"></i>Gofrugal&nbsp;<b>{inr(d['gofrugal'])}</b></div></div>
  <div style="margin-top:12px" class="small muted">Daily sales, 1–{day.day} {mon}</div>
  {month_svg}
</div>

<div class="card">
  <h3>Pets <span>{d['pets']} pets · {d['walkins']} customers</span></h3>
  <div class="row" style="gap:16px">
    <div style="position:relative;width:118px;height:118px">{pet_donut}
      <div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center">
        <div class="big">{d['pets']}</div><div class="small muted">pets seen</div></div></div>
    <div style="display:flex;flex-direction:column;gap:8px">{pet_leg}
      <div class="small muted">New = first bill ever at Sanchu</div></div>
  </div>
</div>

<div class="card">
  <h3>Services <span>yesterday · MTD</span></h3>
  {svc_html}
</div>

<div class="card">
  <h3>Appointments</h3>
  {ap_html}
</div>

<div class="card">
  <h3>Doctors <span><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:{C['vb']}"></i> VetBuddy &nbsp;<i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:{C['gf']}"></i> Gofrugal</span></h3>
  {doc_html}
</div>

<div class="card">
  <h3>Groomers <span>customers · sales</span></h3>
  {gro_html}
</div>
<div class="foot">MTD = 1–{day.day} {mon}. Vet on Wheels left out. Walk-ins = customers billed. Avg bill = (VetBuddy + Gofrugal) ÷ invoices.</div>
</body></html>"""


def draw(o, day, path):
    html = build_html(o, day)
    hp = Path(path).with_suffix(".html")
    hp.write_text(html, encoding="utf-8")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            try:
                b = p.chromium.launch(channel="chrome")
            except Exception:  # noqa: BLE001
                b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 420, "height": 800}, device_scale_factor=3)
            pg.set_content(html, wait_until="networkidle", timeout=30000)
            pg.wait_for_timeout(400)
            pg.screenshot(path=str(path), full_page=True)
            b.close()
        return
    except Exception as e:  # noqa: BLE001
        log.warning("Graphical picture failed (%s) - using the simple layout", str(e)[:150])
    draw_mpl(o, day, path)


# ---------------------------------------------------------------- WhatsApp (Green API)
def wa_chat_id(base, inst, tok, chat):
    chat = chat.strip()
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


def wa_send(png: Path, caption: str):
    base = (os.environ.get("GREEN_API_URL") or "https://api.green-api.com").rstrip("/")
    inst, tok = os.environ.get("GREEN_ID_INSTANCE", ""), os.environ.get("GREEN_API_TOKEN", "")
    chats = [c for c in re.split(r"[;\n]", os.environ.get("ADYAR_WA_CHAT", "")) if c.strip()]
    if not (inst and tok and chats):
        log.warning("WhatsApp not sent: GREEN_ID_INSTANCE / GREEN_API_TOKEN / ADYAR_WA_CHAT not set")
        return False
    ok = True
    for chat in chats:
        cid = wa_chat_id(base, inst, tok, chat)
        with open(png, "rb") as f:
            r = requests.post(f"{base}/waInstance{inst}/sendFileByUpload/{tok}",
                              data={"chatId": cid, "fileName": png.name, "caption": caption},
                              files={"file": (png.name, f, "image/png")}, timeout=120)
        good = r.status_code == 200 and "idMessage" in r.text
        log.info("WhatsApp %s: %s", "sent" if good else "FAILED", "group" if cid.endswith("@g.us") else "number")
        ok = ok and good
    return ok


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="day (YYYY-MM-DD), default yesterday")
    ap.add_argument("--no-send", action="store_true")
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date) if a.date else (dt.datetime.now(IST) - dt.timedelta(days=1)).date()
    h = {"Authorization": f"Bearer {vs.graph_token()}"}
    drive = vs.sp_drive(h)["id"]
    vbi = pick_mtd(h, drive, FOLDERS_VB, "VetBuddy_GoodsServices", day)
    gfi = pick_mtd(h, drive, FOLDERS_GF, "Gofrugal_Pharmacy", day)
    if not vbi or not gfi:
        log.error("Yesterday's %s file is not in SharePoint yet", "VetBuddy" if not vbi else "Gofrugal")
        return 3
    api = next((it for it in children(h, drive, AP_FOLDER) if it["name"] == f"VetBuddy_AppointmentStatus_{day}.xlsx"), None)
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
    o = compute(get(h, drive, vbi["id"]), get(h, drive, gfi["id"]), get(h, drive, api["id"]) if api else None, seen, day)
    d = o["day"]
    log.info("%s: walk-ins %d, pets %d (new %s), total %.0f, doctors %d, groomers %d",
             day, d["walkins"], d["pets"], d.get("new_pets"), d["total"], len(o["doctors"]), len(o["groomers"]))
    png = vs.OUTPUT_DIR / f"Adyar_Daily_{day}.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    draw(o, day, png)
    try:
        vs.sp_put_file(h, drive, png, f"{OUT_FOLDER}/{png.name}")
    except Exception as e:  # noqa: BLE001
        log.warning("Copy to SharePoint failed: %s", str(e)[:150])
    if a.no_send:
        return 0
    cap = f"Sanchu Adyar – {day.strftime('%d %b %Y')}: walk-ins {d['walkins']}, sales {inr(d['total'])}"
    return 0 if wa_send(png, cap) else 1


if __name__ == "__main__":
    sys.exit(main())
