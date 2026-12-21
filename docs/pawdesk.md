# PawDesk (21 Dec 2026)
Front-desk site at https://sanchu-pawdesk.vercel.app. It is the old Lab Desk, renamed; Lab Desk is a tab inside it. Code: `pawdesk/`, published by `pawdesk-web.yml`.

- **Database:** `sql/72_pawdesk.sql` (schema `paw`; rules are written at the top of the file). Undo: `sql/72_undo.sql`. Lab Desk stays in schema `lab`; logins are `lab.agents`.
- **Morning refresh:** `lab_tracker_load.py` runs `lab.refresh()`, then `paw.refresh()`, after every VetBuddy export and at 8:17 and 9:47.
- **Tabs:** Home, Sanchu Connect and Dump show only when `pd_home` exists in the database.
- **Home dates and charts:** `sql/75_pawdesk_all_clients.sql` (replaces 74; also lists every churned client) (day totals in `paw.daily`, updated by the morning job for the last 45 days). Without it Home shows only the last day.
- **Green rows:** earlier Runo calls come from `calldesk.calls`; today's come from the RUNO Call Log Live sheet (`pawdesk/api/_runo.py`).
