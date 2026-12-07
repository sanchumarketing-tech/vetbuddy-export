#!/usr/bin/env python3
"""Read-only: definition of public.cf_sheet_feed (long tokens masked) + its token table row counts."""
import sys, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sql as vs  # noqa: E402
con = vs.connect(); cur = con.cursor()
cur.execute("select pg_get_functiondef('public.cf_sheet_feed(text,bigint,integer)'::regprocedure)")
src = cur.fetchone()[0]
print(re.sub(r"'[A-Za-z0-9_\-]{16,}'", "'***'", src))
