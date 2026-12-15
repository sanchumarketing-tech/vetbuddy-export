"""Diagnostic (15 Dec 2026): per-day Gofrugal for one unit - raw, returns, VOW-doctor bills removed. Counts/amounts only."""
import datetime as dt, io, os, sys
import pandas as pd
sys.path.insert(0, os.getcwd())
import adyar_daily as A
from adyar_daily import vs
day = dt.date.fromisoformat(os.environ.get("DAY", "2026-12-14")); U = os.environ.get("UNIT", "Madurai")
h = {"Authorization": f"Bearer {vs.graph_token()}"}; drive = vs.sp_drive(h)["id"]
vbi = A.pick_mtd(h, drive, A.FOLDERS_VB, "VetBuddy_GoodsServices", day); gfi = A.pick_mtd(h, drive, A.FOLDERS_GF, "Gofrugal_Pharmacy", day)
print("files", vbi["name"], gfi["name"])
vbx, gfx = A.get(h, drive, vbi["id"]), A.get(h, drive, gfi["id"])
gs = pd.read_excel(io.BytesIO(gfx), sheet_name="Sales"); gr = pd.read_excel(io.BytesIO(gfx), sheet_name="Returns")
oc = next(c for c in gs.columns if "outlet" in str(c).lower())
print("OUTLETS sales:", gs[oc].value_counts().to_dict())
ocr = next((c for c in gr.columns if "outlet" in str(c).lower()), None)
if ocr: print("OUTLETS returns:", gr[ocr].value_counts().to_dict())
gs["unit"] = gs[oc].map(A.unit_of); gs["day"] = pd.to_datetime(gs["Bill Dt."], dayfirst=True, errors="coerce").dt.date
gs["amt"] = pd.to_numeric(gs["Item Amt BeforeTax"], errors="coerce").fillna(0)
amtcols = [c for c in gs.columns if any(k in str(c).lower() for k in ("amt", "amount", "total", "tax", "net", "disc"))]
print("SALES amount columns:", amtcols)
v, g2, r2 = A.prep(vbx, gfx)
for d in sorted(set(gs.loc[gs["unit"] == U, "day"].dropna())):
    raw = gs[(gs["unit"] == U) & (gs["day"] == d)]
    kept = g2[(g2["unit"] == U) & (g2["day"] == d)]["amt"].sum()
    ret = r2[(r2["unit"] == U) & (r2["day"] == d)]["amt"].sum()
    extra = {c: round(pd.to_numeric(raw[c], errors="coerce").fillna(0).sum()) for c in amtcols}
    vowdocs = sorted(set(raw["Doctor Name"].map(A.gdoc).dropna()) & set(A.code(x) or x for x in v[(v["vow"]) & (v["day"] == d)]["Doctor"]))
    print(d, "raw_before_tax", round(raw["amt"].sum()), "after_VOW_removal", round(kept), "returns", round(ret),
          "report", round(kept - ret), "vow_docs", vowdocs, "| cols", extra)
