"""Take DND / opted-out / deceased numbers out of a WhatsApp camp list that was already made (25 Dec 2026).
DAY (empty = today) and SLOT: the unit files and the combined file in SharePoint are saved again without those rows, and the
rows go to "WhatsApp camp <date> <slot> - removed.xlsx" beside them. No mail. The history keeps the numbers as given.
Logs: counts only."""
import datetime as dt, io, os, sys
from collections import Counter
import openpyxl
from openpyxl.styles import Font, PatternFill
sys.path.insert(0, os.getcwd())
import wa_camp as W
import vetbuddy_sql as vq

day = dt.date.fromisoformat(os.environ.get("DAY") or dt.datetime.now(W.IST).date().isoformat())
slot = os.environ.get("SLOT") or "AM"
tail = f"WhatsApp camp {day:%d-%m-%Y} {slot} ({'9 AM' if slot == 'AM' else '6 PM'}).xlsx"
folder = f"{W.FOLDER}/{day:%Y-%m-%d}"
h, drive = W.sp()
with vq.connect() as con:
    con.read_only = True
    with con.cursor() as cur:
        cur.execute("set statement_timeout = '20min'")
        blocked = W.blocked_numbers(h, drive, cur)


def clean(path):
    """Saves the Excel again without the blocked numbers -> (rows left, removed rows)."""
    b = W.sp_get(h, drive, path)
    if b is None:
        raise SystemExit("a file of this list was not found in SharePoint")
    wb = openpyxl.load_workbook(io.BytesIO(b)); ws = wb.worksheets[0]
    rows = [list(r) for r in ws.iter_rows(min_row=2, values_only=True) if r[2]]
    keep = [r for r in rows if str(r[2]) not in blocked]; gone = [r for r in rows if str(r[2]) in blocked]
    if gone:
        ws.delete_rows(2, ws.max_row)
        for i, r in enumerate(keep, 1):
            ws.append([i] + r[1:])
        ws.auto_filter.ref = ws.dimensions
        p = W.OUT / "clean.xlsx"; wb.save(p); W.sp_put(h, drive, p, path); p.unlink()
    return len(keep), gone


out = openpyxl.Workbook(); ws = out.active; ws.title = "Removed"
ws.append(["File", "Phone", "WhatsApp number", "Customer", "Why removed"])
left, why = {}, Counter()
for u in W.UNITS:
    left[u], gone = clean(f"{folder}/{slot} by unit/{u} - {tail}")
    for r in gone:
        ws.append([u, r[2], r[3], r[4], blocked[str(r[2])]]); why[blocked[str(r[2])]] += 1
total, _ = clean(f"{folder}/{tail}")
assert total == sum(left.values()), "the combined file and the unit files do not match"
for c in ws[1]:
    c.font = Font(name="Arial", bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="1D71B9")
for col, w in zip("ABCDE", (26, 14, 16, 30, 34)):
    ws.column_dimensions[col].width = w
ws.freeze_panes = "A2"
rp = W.OUT / f"WhatsApp camp {day:%d-%m-%Y} {slot} - removed.xlsx"; out.save(rp)
if why:
    W.sp_put(h, drive, rp, f"{folder}/{rp.name}")
print(f"{day} {slot}: removed {sum(why.values())} numbers {dict(why)}; {total} left, {min(left.values())} to {max(left.values())} per file")
