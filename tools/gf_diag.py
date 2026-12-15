"""Diagnostic (15 Dec 2026): per-unit per-day Gofrugal (after VOW rule) as the daily picture computes it. Amounts only."""
import datetime as dt, io, os, sys
import pandas as pd
sys.path.insert(0, os.getcwd())
import adyar_daily as A
from adyar_daily import vs
day = dt.date.fromisoformat(os.environ.get("DAY", "2026-12-14"))
h = {"Authorization": f"Bearer {vs.graph_token()}"}; drive = vs.sp_drive(h)["id"]
vbi = A.pick_mtd(h, drive, A.FOLDERS_VB, "VetBuddy_GoodsServices", day); gfi = A.pick_mtd(h, drive, A.FOLDERS_GF, "Gofrugal_Pharmacy", day)
vbx, gfx = A.get(h, drive, vbi["id"]), A.get(h, drive, gfi["id"])
print("VB cols:", [c for c in pd.read_excel(io.BytesIO(vbx), nrows=1).columns if c in ("Primary Phone", "Client", "Doctor")])
print("GF cols:", [c for c in pd.read_excel(io.BytesIO(gfx), sheet_name="Sales", nrows=1).columns if any(k in str(c) for k in ("Phone", "Mobile", "Cust", "Bill No", "Doctor", "Telephone"))])
v, gs, gr = A.prep(vbx, gfx)
t = (gs.groupby(["unit", "day"])["amt"].sum().sub(gr.groupby(["unit", "day"])["amt"].sum(), fill_value=0)).round().astype(int)
print(t.unstack(0).fillna(0).astype(int).to_string())
