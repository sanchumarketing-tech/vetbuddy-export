#!/usr/bin/env python3
"""Read-only timing of the sql/65 query body for 6 Dec (counts only)."""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
src = (Path(__file__).resolve().parent.parent / "sql/65_cf_sheet_day.sql").read_text()
body = src[src.index("  return jsonb_build_object('day', d,") + len("  return "):src.index("end $f$;")].rstrip().rstrip(';')
import re
q = "select " + re.sub(r"(?<![\\\w'])d(?![\w'])", "date '2026-12-06'", body).replace("\\\\", "\\")
con = vs.connect(); cur = con.cursor()
t = time.time(); cur.execute(q); r = cur.fetchone()[0]
rows = r["rows"]; print("ROW", round(time.time() - t, 2), "s", len(rows), "with recording", sum(1 for x in rows if x[11]), "with id", sum(1 for x in rows if x[12]), "KB", len(json.dumps(r)) // 1024)
