"""
VetBuddy daily automation (Sanchu Animal Hospital)
=================================================
Every morning (GitHub Actions, 6:47 AM IST):
  1. Log in to VetBuddy and download "Detailed Goods & Services usage by Patients"
     for the month to date (1st -> yesterday; on the 1st: the whole previous month),
     all clinics.
  2. Convert it to .xlsx without the title rows and summary rows.
  3. Upload it to SharePoint:  <library>/<SP_FOLDER>   (e.g. Sales Reports Sanchu/CRM Upload)
  4. Update the master workbook in SharePoint (master_sheet.py):
     replace this month's rows, AX = date, AY = Vet on Wheels unit (vow.py).
  5. Load the same rows into the Supabase database for the Teams bot (vetbuddy_sql.py).
  6. Download Gofrugal pharmacy sales + returns (month to date): .xlsx to SharePoint
     <library>/Gofrugal Upload, and rows into the database with the Vet on Wheels split.
Every night (11:47 PM IST): CRM Upload -> CRM Archive, Gofrugal Upload -> Gofrugal Archive.

Usage:
  python vetbuddy_sales_export.py             morning run
  python vetbuddy_sales_export.py --archive   night run
  python vetbuddy_sales_export.py --backfill  one time: whole master -> Supabase
  python vetbuddy_sales_export.py --backfill-pharmacy   one time: Gofrugal history -> Supabase
  RELOAD_MONTH=2026-10 python vetbuddy_sales_export.py --reload-month
                                             reload one finished month (VetBuddy + Gofrugal) into Supabase

Settings come from environment variables (GitHub secrets/variables) or a .env file
next to this script. Exit code 0 = success, 1 = something failed (see the log).
"""

import datetime as dt
import logging
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BASE = "https://sanchu.thevetbuddy.com"
REPORT_URL = f"{BASE}/sanchu/sales_by_planitem.php"
XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old-style Excel (.xls)
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


# ---------- settings ----------
def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


load_env(HERE / ".env")
USER = os.environ.get("VETBUDDY_USER", "")
PASSWORD = os.environ.get("VETBUDDY_PASS", "")
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR", str(HERE / "reports")))
KEEP_ONLY_LATEST = os.environ.get("KEEP_ONLY_LATEST", "false").lower() == "true"

SP_TENANT_ID = os.environ.get("SP_TENANT_ID", "")
SP_CLIENT_ID = os.environ.get("SP_CLIENT_ID", "")
SP_CLIENT_SECRET = os.environ.get("SP_CLIENT_SECRET", "")
SP_SITE_URL = os.environ.get("SP_SITE_URL", "")              # https://x.sharepoint.com/sites/SalesTeam
SP_LIBRARY = os.environ.get("SP_LIBRARY", "Documents")        # document library
SP_FOLDER = os.environ.get("SP_FOLDER", "VetBuddy Reports")   # daily file goes here
SP_ARCHIVE_FOLDER = os.environ.get("SP_ARCHIVE_FOLDER", "") or f"{SP_FOLDER.strip('/')}/Archive"
SP_GOFRUGAL_FOLDER = os.environ.get("SP_GOFRUGAL_FOLDER", "") or "Gofrugal Upload"     # next to CRM Upload
SP_GOFRUGAL_ARCHIVE_FOLDER = os.environ.get("SP_GOFRUGAL_ARCHIVE_FOLDER", "") or "Gofrugal Archive"
SP_MASTER_PATH = os.environ.get("SP_MASTER_PATH", "")         # e.g. Vetbuddy Master Data 2.xlsx
# Optional: the master can live on another site / OneDrive than CRM Upload (default: the same one)
SP_MASTER_SITE_URL = os.environ.get("SP_MASTER_SITE_URL", "") or SP_SITE_URL
SP_MASTER_LIBRARY = os.environ.get("SP_MASTER_LIBRARY", "") or SP_LIBRARY
# 7 Dec 2026: read-only live copy of the master, next to it, kept in step with every master change.
# People open the copy, so the master itself is not locked when the morning run updates it.
SP_MASTER_COPY_PATH = os.environ.get("SP_MASTER_COPY_PATH", "") or (
    re.sub(r"(\.xlsx)?$", " - Live Copy.xlsx", SP_MASTER_PATH.strip("/"), count=1) if SP_MASTER_PATH else "")
SP_ENABLED = all([SP_TENANT_ID, SP_CLIENT_ID, SP_CLIENT_SECRET, SP_SITE_URL])

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    handlers=[logging.FileHandler(HERE / "vetbuddy_export.log", encoding="utf-8"),
              logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("vetbuddy")

import gofrugal  # noqa: E402  (after logging is set up)
import gofrugal_sync  # noqa: E402
import master_sheet  # noqa: E402
import vetbuddy_sql  # noqa: E402


# ---------- date range ----------
def mtd_range(today: dt.date) -> tuple[dt.date, dt.date]:
    yesterday = today - dt.timedelta(days=1)
    if today.day == 1:  # no MTD yet -> full previous month
        return yesterday.replace(day=1), yesterday
    return today.replace(day=1), yesterday


# ---------- VetBuddy steps ----------
def is_logged_in(s: requests.Session) -> bool:
    # When logged out, VetBuddy answers report URLs with a login form or a
    # script that redirects to login.php.
    r = s.get(REPORT_URL, params={"txthidedate": "true", "ajaxtab": "true"}, timeout=120)
    t = r.text
    return "login.php" not in t and 'name="passwd"' not in t and len(t) > 500


def login(s: requests.Session) -> None:
    creds = {"userid": USER, "passwd": PASSWORD, "login": "login"}

    # 1) The report section's own login page
    s.get(f"{BASE}/sanchu/login.php", params={"redirectto": "sales_by_planitem.php"}, timeout=60)
    r1 = s.post(f"{BASE}/sanchu/login.php",
                data={**creds, "redirectto": "sales_by_planitem.php"}, timeout=120)
    if is_logged_in(s):
        log.info("Logged in as %s", USER)
        return

    # 2) Fallback: the main login page (it posts as multipart/form-data)
    s.get(f"{BASE}/vet_index.html", timeout=60)
    s.get(f"{BASE}/vet_inc_session.html",
          params={"calledfromlogin": "true", "viewport": "1280|800"}, timeout=60)
    r2 = s.post(f"{BASE}/comm_whiteboard.html",
                files={k: (None, v) for k, v in creds.items()}, timeout=120)
    if is_logged_in(s):
        log.info("Logged in as %s (main login page)", USER)
        return

    # Save what VetBuddy answered, to help diagnose (password is not in it)
    (HERE / "login_debug.html").write_text(
        "<!-- sanchu/login.php -->\n" + r1.text[:20000]
        + "\n<!-- comm_whiteboard.html -->\n" + r2.text[:20000],
        encoding="utf-8", errors="replace")
    # Safe hints for the public log (no login values): VetBuddy's own message + whether the secrets look odd
    import re as _re
    hints = []
    for t in (r1.text, r2.text):
        txt = _re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", t, flags=_re.S | _re.I)
        for m in _re.finditer(r"[^.!\n]{0,80}(invalid|incorrect|wrong|locked|blocked|disabled|expired|otp|captcha|attempt|inactive|deactivat)[^.!\n]{0,80}", txt, _re.I):
            h = " ".join(m.group(0).split())[:160]
            if h and h not in hints:
                hints.append(h)
    # what the login pages ask for now (field names / form targets / hashing hints - no values)
    try:
        for url in (f"{BASE}/sanchu/login.php", f"{BASE}/vet_index.html"):
            g = requests.get(url, timeout=60).text
            forms = _re.findall(r"<form[^>]*>", g, _re.I)
            names = sorted(set(_re.findall(r"<(?:input|select|textarea)[^>]*name=[\"']?([\w\[\]-]+)", g, _re.I)))
            js = sorted(set(w.lower() for w in _re.findall(r"\b(md5|sha1|sha256|hex_md5|CryptoJS|encrypt|btoa|captcha|otp|token|csrf|recaptcha)\b", g, _re.I)))
            log.warning("Login page %s: %d chars, forms %s, fields %s, script hints %s", url.split("/", 3)[-1], len(g),
                        [" ".join(_re.findall(r"(?:action|method)=[\"']?[^\"' >]+", f)) for f in forms][:3], names[:25], js)
    except Exception as e:  # noqa: BLE001
        log.warning("Login page check failed: %s", e)
    log.warning("Login check: user set %s, password set %s, spaces around user %s / password %s, VetBuddy says: %s",
                bool(USER), bool(PASSWORD), USER != USER.strip(), PASSWORD != PASSWORD.strip(), " | ".join(hints[:4]) or "(no message found)")
    raise RuntimeError("Login failed - check VETBUDDY_USER / VETBUDDY_PASS in .env "
                       "(VetBuddy's reply saved to login_debug.html)")


def wait_until_free(s: requests.Session, tries: int = 20) -> None:
    for _ in range(tries):
        r = s.get(f"{BASE}/sanchu/statcheck.php",
                  params={"filename": "sales_by_planitem.php", "_": int(time.time() * 1000)},
                  timeout=60)
        if "busy" not in r.text.lower():
            return
        log.info("VetBuddy says the report is busy, waiting 30s...")
        time.sleep(30)
    raise RuntimeError("Report generator stayed busy for too long")


def generate_xls(s: requests.Session, d_from: dt.date, d_to: dt.date) -> bytes:
    form = {
        "calledforbiller": "", "txthidedate": "true",
        "datefrom": d_from.strftime("%m/%d/%Y"), "dateTo": d_to.strftime("%m/%d/%Y"),
        "selclinic": "All",
        "txtstockitem": "", "selstockid": "", "hidcheckforcheckbox": "",
        "selprovider": "", "selsalestype": "",
        "txtclient": "", "hidclient": "",
        "txtclient_hiddefaultvalue": "", "txtclient_hidnextcontrol": "",
        "chkgoods": "chkgoods", "chkservice": "service",
        "lstscheduledrug": "", "chkcomment": "All",
        "cmdxls": "Extract XLS Report",
    }
    wait_until_free(s)
    log.info("Requesting report %s -> %s (all clinics)...", d_from, d_to)
    r = s.post(REPORT_URL, data=form, timeout=900)  # big months can take minutes
    m = re.search(r'href="(doc/[^"]+\.xls)"', r.text, re.I)
    if not m:
        raise RuntimeError("Report page did not return an XLS link (session expired or layout changed)")
    f = s.get(f"{BASE}/sanchu/{m.group(1)}", timeout=600)
    f.raise_for_status()
    if not f.content.startswith(XLS_MAGIC):
        raise RuntimeError("Downloaded file is not an Excel file")
    return f.content


# ---------- .xls -> .xlsx ----------
def xls_to_xlsx(xls_bytes: bytes, dest: Path) -> list:
    """Convert VetBuddy's old-style .xls to .xlsx, keeping values, dates,
    number formats, bold text, merged cells and column widths.
    Returns the rows written (header first) as Python values."""
    rows_out: list = []
    import xlrd
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    src = xlrd.open_workbook(file_contents=xls_bytes, formatting_info=True)
    wb = Workbook()
    wb.remove(wb.active)
    bold = Font(bold=True)

    for sh in src.sheets():
        ws = wb.create_sheet(sh.name[:31])
        first, last = data_rows(sh)
        log.info("Keeping rows %d-%d of %d (removed %d title rows at top, %d summary rows at bottom)",
                 first + 1, last + 1, sh.nrows, first, sh.nrows - 1 - last)
        for r in range(first, last + 1):
            row_vals = [None] * sh.ncols
            if not rows_out or sh is src.sheet_by_index(0):
                rows_out.append(row_vals)
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    continue
                value = cell.value
                fmt = None
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        value = xlrd.xldate.xldate_as_datetime(value, src.datemode)
                        fmt = "dd-mm-yyyy hh:mm" if value.hour or value.minute else "dd-mm-yyyy"
                    except Exception:  # noqa: BLE001  (odd date -> keep the number)
                        pass
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    value = bool(value)
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    value = xlrd.error_text_from_code.get(value, "#ERR")
                elif cell.ctype == xlrd.XL_CELL_NUMBER:
                    if value == int(value) and abs(value) < 1e15:
                        value = int(value)  # 374940.0 -> 374940, phone numbers stay whole
                    xf = src.xf_list[cell.xf_index]
                    nf = src.format_map.get(xf.format_key)
                    if nf and nf.format_str and nf.format_str != "General":
                        fmt = nf.format_str
                row_vals[c] = value
                out = ws.cell(row=r - first + 1, column=c + 1, value=value)
                if fmt:
                    out.number_format = fmt
                xf = src.xf_list[cell.xf_index]
                if src.font_list[xf.font_index].bold:
                    out.font = bold

        # keep only merges that sit fully inside the kept rows
        for rlo, rhi, clo, chi in sh.merged_cells:
            if rlo >= first and rhi - 1 <= last:
                ws.merge_cells(start_row=rlo - first + 1, start_column=clo + 1,
                               end_row=rhi - first, end_column=chi)
        for c, info in sh.colinfo_map.items():
            if c < sh.ncols and info.width:
                ws.column_dimensions[get_column_letter(c + 1)].width = min(info.width / 256, 60)
        ws.freeze_panes = "A2"  # header row stays visible when scrolling

    wb.save(dest)
    return rows_out


def data_rows(sh) -> tuple[int, int]:
    """Return (header_row, last_data_row) as 0-based indexes.
    Header = the row starting with 'Sr No.' (normally row 5).
    Last data row = last row after it whose first cell is a serial number,
    i.e. everything below (Total, blank rows, tax summary) is dropped."""
    first = next((r for r in range(min(sh.nrows, 30))
                  if str(sh.cell_value(r, 0)).strip().lower().startswith("sr no")), None)
    if first is None:
        log.warning("'Sr No.' header not found - falling back to removing first 4 / last 11 rows")
        return 4, max(4, sh.nrows - 12)
    last = first
    for r in range(first + 1, sh.nrows):
        if sh.cell_type(r, 0) == 2:  # number in column A = a data line
            last = r
        else:
            break
    return first, last


# ---------- SharePoint (Microsoft Graph, app-only) ----------
GRAPH = "https://graph.microsoft.com/v1.0"
CHUNK = 320 * 1024 * 16  # 5 MiB, must be a multiple of 320 KiB


def graph_token() -> str:
    r = requests.post(
        f"https://login.microsoftonline.com/{SP_TENANT_ID}/oauth2/v2.0/token",
        data={"grant_type": "client_credentials", "client_id": SP_CLIENT_ID,
              "client_secret": SP_CLIENT_SECRET,
              "scope": "https://graph.microsoft.com/.default"},
        timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Microsoft sign-in failed: {r.text[:300]}")
    token = r.json()["access_token"]
    try:  # show which app permissions the token carries (no secrets in this)
        import base64
        import json as _json
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        roles = _json.loads(base64.urlsafe_b64decode(payload)).get("roles", [])
        log.info("Microsoft app permissions in token: %s", roles or "NONE")
        if not roles:
            log.warning("The app has NO application permissions. In Azure > App registrations > "
                        "API permissions: add Microsoft Graph > Application > Sites.ReadWrite.All "
                        "and click 'Grant admin consent'.")
    except Exception:  # noqa: BLE001
        pass
    return token


def _check(r: requests.Response, what: str) -> None:
    if r.status_code >= 400:
        raise RuntimeError(f"{what} failed ({r.status_code}): {r.text[:400]}")


def sp_drive(h: dict, site_url: str = "", library: str = "") -> dict:
    """Find the SharePoint document library (drive) from SP_SITE_URL + SP_LIBRARY
    (or the given site/library, e.g. the master's)."""
    site_url = site_url or SP_SITE_URL
    library = library or SP_LIBRARY
    # site from its URL, e.g. https://contoso.sharepoint.com/sites/Finance
    u = urlparse(site_url.rstrip("/"))
    r = requests.get(f"{GRAPH}/sites/{u.netloc}:{u.path or '/'}", headers=h, timeout=60)
    _check(r, f"Opening SharePoint site {site_url}")
    site_id = r.json()["id"]

    # document library (default "Documents" = "Shared Documents")
    r = requests.get(f"{GRAPH}/sites/{site_id}/drives", headers=h, timeout=60)
    _check(r, "Listing document libraries")
    drives = r.json()["value"]
    want = library.strip().strip("/").lower()

    def names(d: dict) -> set:
        # display name, plus the name in its web address (…/sites/X/<url-name>)
        url_name = unquote(d.get("webUrl", "").rstrip("/").rsplit("/", 1)[-1])
        return {d.get("name", "").lower(), url_name.lower()}

    drive = next((d for d in drives if want in names(d)), None)
    if drive is None:
        raise RuntimeError(f"Library '{library}' not found on {site_url}. Available: "
                           + ", ".join(d["name"] for d in drives))
    return drive


def sp_ensure_folder(h: dict, drive_id: str, folder_path: str) -> str:
    """Return the item id of folder_path in the library, creating it (and parents) if missing."""
    parent_id = None
    walked = []
    for part in [p for p in folder_path.strip("/").split("/") if p]:
        walked.append(part)
        r = requests.get(f"{GRAPH}/drives/{drive_id}/root:/{quote('/'.join(walked))}",
                         headers=h, timeout=60)
        if r.status_code == 404:
            parent = f"items/{parent_id}" if parent_id else "root"
            r = requests.post(f"{GRAPH}/drives/{drive_id}/{parent}/children", headers=h, timeout=60,
                              json={"name": part, "folder": {},
                                    "@microsoft.graph.conflictBehavior": "fail"})
            _check(r, f"Creating folder '{'/'.join(walked)}'")
            log.info("Created SharePoint folder %s", "/".join(walked))
        else:
            _check(r, f"Opening folder '{'/'.join(walked)}'")
        parent_id = r.json()["id"]
    if parent_id is None:
        r = requests.get(f"{GRAPH}/drives/{drive_id}/root", headers=h, timeout=60)
        _check(r, "Opening library root")
        parent_id = r.json()["id"]
    return parent_id


def sharepoint_archive() -> int:
    """End of day: move the day's files to their archive folders:
    VetBuddy  SP_FOLDER          -> SP_ARCHIVE_FOLDER
    Gofrugal  SP_GOFRUGAL_FOLDER -> SP_GOFRUGAL_ARCHIVE_FOLDER"""
    h = {"Authorization": f"Bearer {graph_token()}"}
    drive = sp_drive(h)
    total = 0
    for src, dst, prefix in ((SP_FOLDER, SP_ARCHIVE_FOLDER, "VetBuddy_GoodsServices_MTD_"),
                             (SP_GOFRUGAL_FOLDER, SP_GOFRUGAL_ARCHIVE_FOLDER, "Gofrugal_Pharmacy_MTD_")):
        src = src.strip("/")
        src_path = f"root:/{quote(src)}:" if src else "root"
        r = requests.get(f"{GRAPH}/drives/{drive['id']}/{src_path}/children",
                         params={"$top": "999"}, headers=h, timeout=60)
        if r.status_code == 404:
            log.info("Folder '%s' does not exist yet - nothing to archive", src)
            continue
        _check(r, f"Listing folder '{src}'")
        files = [i for i in r.json().get("value", []) if "file" in i and i["name"].startswith(prefix)]
        # 7 Dec 2026: GitHub starts the 11:47 PM archive up to 6+ hours late. A late run must never move the
        # file today's 9 AM report needs (<prefix>..._to_<yesterday>.xlsx), so that file is kept until noon IST.
        now = dt.datetime.now(IST)
        keep_to = str(now.date() - dt.timedelta(days=1)) if now.hour < 12 else None
        kept = [i["name"] for i in files if keep_to and i["name"].endswith(f"_to_{keep_to}.xlsx")]
        for n in kept:
            log.info("Kept %s (needed for today's 9 AM report - archived tonight)", n)
        files = [i for i in files if i["name"] not in kept]
        if not files:
            log.info("Nothing to archive in '%s'", src)
            continue
        dest_id = sp_ensure_folder(h, drive["id"], dst)
        for f in files:
            r = requests.patch(f"{GRAPH}/drives/{drive['id']}/items/{f['id']}",
                               params={"@microsoft.graph.conflictBehavior": "replace"},
                               headers=h, timeout=60,
                               json={"parentReference": {"id": dest_id}, "name": f["name"]})
            _check(r, f"Moving {f['name']}")
            log.info("Moved %s -> %s/", f["name"], dst)
            total += 1
    log.info("Archived %d file(s)", total)
    return 0


def sp_put_file(h: dict, drive_id: str, local: Path, item_path: str, if_match: str = "") -> dict:
    """Upload a local file to <library>/<item_path> (replacing it), in chunks.
    With if_match (an eTag), the upload is refused if someone changed the file meanwhile."""
    hh = dict(h)
    if if_match:
        hh["If-Match"] = if_match
    r = requests.post(
        f"{GRAPH}/drives/{drive_id}/root:/{quote(item_path)}:/createUploadSession",
        headers=hh, json={"item": {"@microsoft.graph.conflictBehavior": "replace"}}, timeout=60)
    _check(r, f"Starting upload of {item_path}")
    upload_url = r.json()["uploadUrl"]  # pre-authorised: no token header on chunks

    total = local.stat().st_size
    try:
        with open(local, "rb") as f:
            start = 0
            while start < total:
                part = f.read(CHUNK)
                end = start + len(part) - 1
                r = requests.put(upload_url, data=part, timeout=300, headers={
                    "Content-Length": str(len(part)),
                    "Content-Range": f"bytes {start}-{end}/{total}"})
                if r.status_code not in (200, 201, 202):
                    raise RuntimeError(f"Upload chunk failed ({r.status_code}): {r.text[:300]}")
                start = end + 1
    except Exception:
        # cancel the unfinished upload, otherwise SharePoint blocks the next try
        # with "A file with the same name is currently being uploaded"
        try:
            requests.delete(upload_url, timeout=60)
        except Exception:  # noqa: BLE001
            pass
        raise
    return r.json()


def sharepoint_upload(path: Path, folder: str = "") -> None:
    folder = (folder or SP_FOLDER).strip("/")
    h = {"Authorization": f"Bearer {graph_token()}"}
    drive = sp_drive(h)
    sp_ensure_folder(h, drive["id"], folder)          # created on first use
    res = sp_put_file(h, drive["id"], path, f"{folder}/{path.name}" if folder else path.name)
    log.info("Uploaded to SharePoint: %s/%s %s", folder, path.name, res.get("webUrl", ""))


def sp_download_master(h: dict, drive: dict, dest: Path) -> dict:
    """Download the master workbook to `dest`; returns its SharePoint item (with eTag)."""
    path = SP_MASTER_PATH.strip("/")
    r = requests.get(f"{GRAPH}/drives/{drive['id']}/root:/{quote(path)}", headers=h, timeout=60)
    _check(r, f"Finding master file '{path}'")
    item = r.json()
    dest.parent.mkdir(parents=True, exist_ok=True)
    log.info("Downloading master '%s' (%.0f MB)...", path, item.get("size", 0) / 1e6)
    with requests.get(f"{GRAPH}/drives/{drive['id']}/items/{item['id']}/content",
                      headers=h, stream=True, timeout=600) as resp:
        _check(resp, "Downloading master")
        with open(dest, "wb") as f:
            for b in resp.iter_content(1 << 20):
                f.write(b)
    return item


def sharepoint_update_master(rows: list, month: tuple) -> None:
    """Download the master, replace `month` rows with `rows`, set AX/AY, upload it back."""
    h = {"Authorization": f"Bearer {graph_token()}"}
    drive = sp_drive(h, SP_MASTER_SITE_URL, SP_MASTER_LIBRARY)
    work = OUTPUT_DIR / "_master_work"
    src, dst = work / "master_in.xlsx", work / "master_out.xlsx"
    item = sp_download_master(h, drive, src)
    stats = master_sheet.update_master_file(src, dst, rows, month)
    log.info("Master: removed %d rows of %02d/%d, removed %d empty rows, added %d rows "
             "(now %d rows incl. header); VOW: %d invoices / %d lines flagged in column AY",
             stats["removed"], month[1], month[0], stats["empty_rows_dropped"], stats["added"],
             stats["last_row"], stats["vow_invoices"], stats["vow_lines"])
    path = SP_MASTER_PATH.strip("/")
    try:
        sp_put_file(h, drive["id"], dst, path, if_match=item.get("eTag", ""))
    except RuntimeError as e:
        if "412" in str(e):
            raise RuntimeError("Master was changed by someone during the update - will retry") from e
        if "423" in str(e) or "resourceLocked" in str(e) or "nameAlreadyExists" in str(e):
            # 7 Dec 2026: show SharePoint's own reply too (lock, stale upload session, ...) to find the real cause
            raise RuntimeError("Master is open/locked by someone (desktop Excel or Excel for the web) "
                               f"- will retry in 2 minutes. SharePoint said: {str(e)[:400]}") from e
        raise
    log.info("Master updated in SharePoint: %s", path)
    push_master_copy(h, drive, dst)
    push_gsheet(dst, month)
    for p in (src, dst):
        p.unlink(missing_ok=True)


def push_master_copy(h: dict, drive: dict, local: Path) -> bool:
    """Replace the live copy with `local` (the master as it is now). Never fails the run:
    if the copy is open somewhere, the 11:47 PM run brings it in step."""
    if not SP_MASTER_COPY_PATH:
        return False
    for attempt in range(1, 4):
        try:
            sp_put_file(h, drive["id"], local, SP_MASTER_COPY_PATH.strip("/"))
            log.info("Live copy updated: %s", SP_MASTER_COPY_PATH)
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("Live copy NOT updated (try %d/3, open/locked?): %s", attempt, str(e)[:300])
            if attempt < 3:
                time.sleep(60)
    log.warning("Live copy left as it was - the 11:47 PM run brings it in step")
    return False


def master_copy_sync() -> int:
    """If the master was saved after the live copy, copy it again (11:47 PM run, or manual --master-copy)."""
    if not (SP_ENABLED and SP_MASTER_PATH and SP_MASTER_COPY_PATH):
        log.error("SharePoint settings / SP_MASTER_PATH missing")
        return 1
    h = {"Authorization": f"Bearer {graph_token()}"}
    drive = sp_drive(h, SP_MASTER_SITE_URL, SP_MASTER_LIBRARY)
    r = requests.get(f"{GRAPH}/drives/{drive['id']}/root:/{quote(SP_MASTER_PATH.strip('/'))}", headers=h, timeout=60)
    _check(r, "Finding master")
    m_time = r.json().get("lastModifiedDateTime", "")
    r = requests.get(f"{GRAPH}/drives/{drive['id']}/root:/{quote(SP_MASTER_COPY_PATH.strip('/'))}", headers=h, timeout=60)
    c_time = r.json().get("lastModifiedDateTime", "") if r.status_code == 200 else ""
    if c_time and c_time >= m_time:
        log.info("Live copy is up to date (master saved %s, copy %s)", m_time, c_time)
        return 0
    log.info("Master saved %s, copy %s - refreshing the copy", m_time, c_time or "(none yet)")
    local = OUTPUT_DIR / "_master_work" / "master_copy.xlsx"
    sp_download_master(h, drive, local)
    ok = push_master_copy(h, drive, local)
    local.unlink(missing_ok=True)
    return 0 if ok else 1


GSHEET_MASTER_URL = os.environ.get("GSHEET_MASTER_URL", "")      # Apps Script web app (gsheet/master_2026/Code.gs)
GSHEET_MASTER_TOKEN = os.environ.get("GSHEET_MASTER_TOKEN", "")
GSHEET_YEAR = int(os.environ.get("GSHEET_YEAR", "2026"))
GSHEET_CHUNK = 4000


def _gs_call(payload: dict) -> dict:
    payload = dict(payload, token=GSHEET_MASTER_TOKEN)
    for attempt in range(1, 4):
        try:
            r = requests.post(GSHEET_MASTER_URL, json=payload, timeout=330)
            j = r.json()
            if j.get("ok"):
                return j
            raise RuntimeError(j.get("error") or r.text[:300])
        except Exception as e:  # noqa: BLE001
            if attempt == 3:
                raise
            log.warning("Google Sheet call %s failed (try %d/3): %s", payload.get("action"), attempt, str(e)[:200])
            time.sleep(20)
    return {}


def push_gsheet(local_master: Path, month: tuple = None) -> bool:
    """7 Dec 2026: Google Sheet copy of the master, GSHEET_YEAR rows only (all years are > 10M cells).
    With `month` (the month the routine just replaced) only the rows from that month's first row down
    are sent - the rows above it are unchanged since the last push. Without it, everything is sent.
    Rows are overwritten in place (the sheet is never empty), extra rows at the bottom are removed.
    Never fails the run."""
    if not (GSHEET_MASTER_URL and GSHEET_MASTER_TOKEN):
        log.info("Google Sheet copy skipped (GSHEET_MASTER_URL / GSHEET_MASTER_TOKEN not set)")
        return False
    try:
        t0 = time.time()
        header, rows = master_sheet.extract_year(local_master, GSHEET_YEAR)
        log.info("Google Sheet copy: %d rows of %d read from the master in %.0f s", len(rows), GSHEET_YEAR, time.time() - t0)
        start = 0
        if month and month[0] == GSHEET_YEAR:
            start = next((i for i, r in enumerate(rows)
                          if isinstance(r[1], dt.datetime) and (r[1].year, r[1].month) == month), len(rows))

        def cell(v):
            if isinstance(v, dt.datetime):
                return "@D" + v.strftime("%Y-%m-%dT%H:%M:%S")
            if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
                return int(v)
            return v
        if os.environ.get("GSHEET_FROM_ROW", "").strip():   # 24 Dec 2026: resume a stopped copy from this row (0-based)
            start = max(start, int(os.environ["GSHEET_FROM_ROW"]))
        _gs_call({"action": "begin", "rows": len(rows), "cols": len(header), "header": header})
        budget = float(os.environ.get("GSHEET_BUDGET_S", "1200"))     # 23 Dec 2026: never let the copy hold up the job for long
        for i in range(start, len(rows), GSHEET_CHUNK):
            if time.time() - t0 > budget:
                log.warning("Google Sheet copy stopped after %.0f s at row %d of %d (Google is slow); the next run sends the rest",
                            time.time() - t0, i, len(rows))
                return False
            t1 = time.time()
            part = [[cell(v) for v in r] for r in rows[i:i + GSHEET_CHUNK]]
            _gs_call({"action": "rows", "start": i, "data": part})
            log.info("Google Sheet copy: rows %d-%d sent (%.0f s)", i + 1, i + len(part), time.time() - t1)
        _gs_call({"action": "end", "rows": len(rows), "cols": len(header)})
        log.info("Google Sheet copy updated: %d rows of %d (%d sent) in %.0f s",
                 len(rows), GSHEET_YEAR, len(rows) - start, time.time() - t0)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("Google Sheet copy NOT updated: %s", str(e)[:300])
        return False


def gsheet_sync_main() -> int:
    """Manual / first fill: download the master and push it to the Google Sheet."""
    h = {"Authorization": f"Bearer {graph_token()}"}
    local = OUTPUT_DIR / "_master_work" / "master_gs.xlsx"
    sp_download_master(h, sp_drive(h, SP_MASTER_SITE_URL, SP_MASTER_LIBRARY), local)
    m = os.environ.get("GSHEET_MONTH", "").strip()      # 24 Dec 2026: "2026-12" = send only that month's rows (fast)
    ok = push_gsheet(local, (int(m[:4]), int(m[5:7])) if m else None)
    local.unlink(missing_ok=True)
    return 0 if ok else 1


# ---------- runs ----------
def retry(what: str, fn, attempts: int, wait: int, stop_if: str = "NOT changed") -> bool:
    for attempt in range(1, attempts + 1):
        try:
            fn()
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("%s attempt %d/%d failed: %s", what, attempt, attempts, e)
            if stop_if in str(e) or "Login failed" in str(e) or attempt == attempts:
                return False
            time.sleep(wait)
    return False


def main() -> int:
    if not USER or not PASSWORD:
        log.error("VETBUDDY_USER / VETBUDDY_PASS missing")
        return 1
    today = dt.datetime.now(IST).date()
    d_from, d_to = mtd_range(today)
    month = (d_from.year, d_from.month)

    # 1-2. VetBuddy -> trimmed .xlsx
    result = {}

    def export():
        with requests.Session() as s:
            s.headers["User-Agent"] = "Mozilla/5.0 (VetBuddy MTD export)"
            login(s)
            data = generate_xls(s, d_from, d_to)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        if KEEP_ONLY_LATEST:
            for old in OUTPUT_DIR.glob("VetBuddy_GoodsServices_MTD_*.xls*"):
                old.unlink()
        out = OUTPUT_DIR / f"VetBuddy_GoodsServices_MTD_{d_from}_to_{d_to}.xlsx"
        tmp = out.with_name(out.name + ".part")
        rows = xls_to_xlsx(data, tmp)
        tmp.replace(out)
        log.info("Saved %s (%.1f MB, %d data rows)", out, out.stat().st_size / 1e6, len(rows) - 1)
        result.update(out=out, rows=rows)

    if not retry("Export", export, 3, 60):
        log.error("Export FAILED for %s -> %s", d_from, d_to)
        return 1
    out, rows = result["out"], result["rows"]
    if len(rows) < 2:
        log.error("Report has no data rows - nothing uploaded")
        return 1
    status = 0

    # 3. daily file -> SharePoint
    if not SP_ENABLED:
        log.warning("SharePoint settings missing - file kept locally only")
    elif not retry("SharePoint upload", lambda: sharepoint_upload(out), 3, 30):
        log.error("SharePoint upload FAILED")
        status = 1

    # 4. Supabase database (Teams bot, Call Desk, PawDesk). 23 Dec 2026: BEFORE the master - the master's Google Sheet
    #    copy can take over an hour and the 60-minute job limit then stopped the run before the database was loaded.
    if vetbuddy_sql.ENABLED:
        if not retry("Database load", lambda: vetbuddy_sql.replace_month(rows, month, d_from, d_to), 3, 60):
            log.error("Database load FAILED (yesterday's data is still in the database)")
            status = 1
    else:
        log.info("Database step skipped (SUPABASE_DB_URL not set)")

    # 5. master workbook. SharePoint refuses to replace it while it is open anywhere (desktop Excel with AutoSave
    #    keeps it locked even in the background). 7 Dec 2026: 3 tries (~6 min), then the job carries on and is NOT
    #    marked failed - the 11:47 PM run (--archive) updates the master from the day's file when nobody has it open.
    if SP_ENABLED and SP_MASTER_PATH:
        if not retry("Master update", lambda: sharepoint_update_master(rows, month), 3, 120):
            log.warning("Master is open somewhere (locked) - NOT updated now. It will be updated tonight at "
                        "11:47 PM from %s/%s (close the master in Excel by then).", SP_FOLDER, out.name)
    elif SP_ENABLED:
        log.warning("Master NOT updated: SP_MASTER_PATH is not set")

    # 6. Gofrugal pharmacy: .xlsx -> SharePoint "Gofrugal Upload", rows -> database
    return max(status, gofrugal_step(d_from, d_to))


def gofrugal_step(d_from: dt.date, d_to: dt.date) -> int:
    """Gofrugal pharmacy (3111 + 3126): .xlsx -> SharePoint "Gofrugal Upload", rows -> database.
    19 Nov 2026: when GOFRUGAL_SYNC_USER is set, Gofrugal's data sync is checked first (gofrugal_sync.py).
    21 Nov 2026: the check looks at the shops' sync status once (no waiting): suspended shops are re-activated, shops
    behind get an Incremental backup request, the status is saved (Gofrugal_Sync_Status.json), and the download runs
    only when all 7 shops show "Data as on" at or after 11:59 PM of d_to (so today's report has every bill of yesterday)."""
    status = 0
    if gofrugal.ENABLED and gofrugal_sync.READY:
        deadline = dt.datetime.now(IST).replace(tzinfo=None) + dt.timedelta(
            minutes=int(os.environ.get("GOFRUGAL_SYNC_MAX_MIN", "0")))   # 0 = check once, no waiting
        def save_status(st):
            # read by the sales-report Apps Script (7 AM mail, 9 AM WhatsApp): Gofrugal Upload/Gofrugal_Sync_Status.json
            import json
            f = OUTPUT_DIR / "Gofrugal_Sync_Status.json"
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(dict(st, report_to=str(d_to)), indent=1))
            sharepoint_upload(f, SP_GOFRUGAL_FOLDER)

        try:
            ok = gofrugal_sync.ensure(d_to, deadline, on_status=save_status if SP_ENABLED else None)
        except Exception as e:  # noqa: BLE001
            log.error("Gofrugal sync check failed: %s", e)
            ok = False
        if not ok:
            log.error("Gofrugal data not synced up to %s 23:59 - pharmacy download held back "
                      "(run Gofrugal retry again once the shops marked BEHIND above have synced)", d_to)
            return 1
    if gofrugal.ENABLED:
        gf = {}

        def gf_download():
            gf["recs"], gf["sales"], gf["returns"] = gofrugal.download_all(d_from, d_to)

        if not retry("Gofrugal download", gf_download, 3, 60):
            log.error("Gofrugal download FAILED")
            return 1
        if SP_ENABLED:
            gpath = OUTPUT_DIR / f"Gofrugal_Pharmacy_MTD_{d_from}_to_{d_to}.xlsx"
            gofrugal.to_xlsx(gf["sales"], gf["returns"], gpath, f"{d_from} to {d_to}")
            log.info("Saved %s (%d sales lines, %d return lines)", gpath.name,
                     len(gf["sales"]), len(gf["returns"]))
            if not retry("Gofrugal upload", lambda: sharepoint_upload(gpath, SP_GOFRUGAL_FOLDER), 3, 30):
                log.error("Gofrugal file upload to SharePoint FAILED")
                status = 1
        if vetbuddy_sql.ENABLED:
            if not retry("Pharmacy load", lambda: vetbuddy_sql.replace_pharmacy(gf["recs"], d_from, d_to), 3, 60):
                log.error("Pharmacy load FAILED (yesterday's pharmacy data is still in the database)")
                status = 1
    else:
        log.info("Gofrugal step skipped (GOFRUGAL_USER / GOFRUGAL_PASS not set)")
    return status


def gofrugal_only_main() -> int:
    """Retry run (Gofrugal retry workflow): only the Gofrugal step, and only if today's file is not there yet."""
    d_from, d_to = mtd_range(dt.datetime.now(IST).date())
    name = f"Gofrugal_Pharmacy_MTD_{d_from}_to_{d_to}.xlsx"
    if SP_ENABLED:
        h = {"Authorization": f"Bearer {graph_token()}"}
        drive = sp_drive(h)
        r = requests.get(f"{GRAPH}/drives/{drive['id']}/root:/{SP_GOFRUGAL_FOLDER.strip('/')}/{name}", headers=h, timeout=60)
        if r.status_code == 200:
            log.info("%s is already in SharePoint - nothing to do", name)
            return 0
    return gofrugal_step(d_from, d_to)


def pharmacy_load(d_from: dt.date, d_to: dt.date, session=None) -> None:
    recs = gofrugal.download(d_from, d_to, session)
    vetbuddy_sql.replace_pharmacy(recs, d_from, d_to)


def backfill_pharmacy_main() -> int:
    """One time: load Gofrugal pharmacy history, month by month, from the first month in
    the database (or PHARMACY_FROM=YYYY-MM-DD) up to yesterday."""
    if not (gofrugal.ENABLED and vetbuddy_sql.ENABLED):
        log.error("Pharmacy backfill needs GOFRUGAL_USER / GOFRUGAL_PASS and SUPABASE_DB_URL")
        return 1
    start = os.environ.get("PHARMACY_FROM", "")
    if start:
        first = dt.date.fromisoformat(start)
    else:
        with vetbuddy_sql.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT min(sale_date) FROM vetbuddy.sales")
            first = cur.fetchone()[0] or dt.date.today().replace(day=1)
    end = dt.datetime.now(IST).date() - dt.timedelta(days=1)
    gs = gofrugal.Session()
    gs.login()
    m = first.replace(day=1)
    status = 0
    while m <= end:
        nxt = (m.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        a, b = max(m, first), min(nxt - dt.timedelta(days=1), end)
        if not retry(f"Pharmacy {a:%b %Y}", lambda: pharmacy_load(a, b, gs), 3, 60):
            status = 1
        m = nxt
    return status


def master_catchup() -> None:
    """11:47 PM: if the morning run could not update the master (it was open/locked), update it now from the
    newest VetBuddy file in SP_FOLDER. Skipped when the master was already saved after that file."""
    h = {"Authorization": f"Bearer {graph_token()}"}
    drive = sp_drive(h)
    folder = SP_FOLDER.strip("/")
    r = requests.get(f"{GRAPH}/drives/{drive['id']}/root:/{quote(folder)}:/children",
                     params={"$top": "999"}, headers=h, timeout=60)
    _check(r, f"Listing folder '{folder}'")
    pat = re.compile(r"^VetBuddy_GoodsServices_MTD_(\d{4}-\d{2}-\d{2})_to_(\d{4}-\d{2}-\d{2})\.xlsx$")
    files = sorted((i for i in r.json().get("value", []) if "file" in i and pat.match(i["name"])),
                   key=lambda i: (pat.match(i["name"]).group(2), i.get("lastModifiedDateTime", "")))
    if not files:
        log.info("Master catch-up: no VetBuddy file in %s", folder)
        return
    daily = files[-1]
    mdrive = sp_drive(h, SP_MASTER_SITE_URL, SP_MASTER_LIBRARY)
    r = requests.get(f"{GRAPH}/drives/{mdrive['id']}/root:/{quote(SP_MASTER_PATH.strip('/'))}", headers=h, timeout=60)
    _check(r, "Finding master")
    if r.json().get("lastModifiedDateTime", "") >= daily.get("lastModifiedDateTime", ""):
        log.info("Master catch-up: master already up to date (saved after %s)", daily["name"])
        return
    log.info("Master catch-up: master is older than %s - updating it now", daily["name"])
    local = OUTPUT_DIR / "_master_work" / daily["name"]
    local.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(f"{GRAPH}/drives/{drive['id']}/items/{daily['id']}/content", headers=h, stream=True, timeout=600) as resp:
        _check(resp, f"Downloading {daily['name']}")
        with open(local, "wb") as f:
            for b in resp.iter_content(1 << 20):
                f.write(b)
    from openpyxl import load_workbook
    wb = load_workbook(local, read_only=True, data_only=True)
    rows = [list(x) for x in wb.worksheets[0].iter_rows(values_only=True)]
    wb.close()
    d_from = dt.date.fromisoformat(pat.match(daily["name"]).group(1))
    month = (d_from.year, d_from.month)
    if not retry("Master catch-up", lambda: sharepoint_update_master(rows, month), 10, 120):
        raise RuntimeError("Master still open/locked at night - NOT updated (close it in Excel; it is tried again tomorrow)")
    local.unlink(missing_ok=True)


def archive_main() -> int:
    if not SP_ENABLED:
        log.error("SharePoint settings missing - cannot archive")
        return 1
    status = 0
    if SP_MASTER_PATH:   # first bring the master up to date (before the day's file is moved away)
        try:
            master_catchup()
        except Exception as e:  # noqa: BLE001
            log.error("Master catch-up FAILED: %s", e)
            status = 1
        try:   # the copy missed its refresh (it was open) -> bring it in step now
            master_copy_sync()
        except Exception as e:  # noqa: BLE001
            log.warning("Live copy check failed: %s", e)
    ok = retry("Archive", sharepoint_archive, 3, 30)
    if not ok:
        log.error("Archive FAILED")
    return max(status, 0 if ok else 1)


def reload_month_main() -> int:
    """Reload one month (RELOAD_MONTH=YYYY-MM) from VetBuddy and Gofrugal into Supabase.
    For bills added or edited in VetBuddy after that month was last loaded. Database only:
    the master workbook and the CRM Upload folder are not touched (the master updater only
    replaces the newest month)."""
    ym = os.environ.get("RELOAD_MONTH", "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", ym)
    if not m:
        log.error("Set RELOAD_MONTH=YYYY-MM (e.g. 2026-10), got %r", ym)
        return 1
    if not (USER and PASSWORD and vetbuddy_sql.ENABLED):
        log.error("Reload needs VETBUDDY_USER / VETBUDDY_PASS and SUPABASE_DB_URL")
        return 1
    y, mo = int(m.group(1)), int(m.group(2))
    d_from = dt.date(y, mo, 1)
    d_to = (d_from.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    yesterday = dt.datetime.now(IST).date() - dt.timedelta(days=1)
    d_to = min(d_to, yesterday)
    if d_to < d_from:
        log.error("%s has no finished days yet", ym)
        return 1
    log.info("Reloading %s -> %s into the database", d_from, d_to)
    result = {}

    def export():
        with requests.Session() as s:
            s.headers["User-Agent"] = "Mozilla/5.0 (VetBuddy month reload)"
            login(s)
            data = generate_xls(s, d_from, d_to)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out = OUTPUT_DIR / f"VetBuddy_GoodsServices_{d_from}_to_{d_to}.xlsx"
        tmp = out.with_name(out.name + ".part")
        rows = xls_to_xlsx(data, tmp)
        tmp.replace(out)
        log.info("Saved %s (%d data rows)", out.name, len(rows) - 1)
        result["rows"] = rows

    if not retry("Export", export, 3, 60):
        log.error("Export FAILED - database NOT changed")
        return 1
    if len(result["rows"]) < 2:
        log.error("Report has no data rows - database NOT changed")
        return 1
    status = 0
    if not retry("Database load", lambda: vetbuddy_sql.replace_month(result["rows"], (y, mo), d_from, d_to), 3, 60):
        log.error("Database load FAILED (the old rows of %s are still there)", ym)
        status = 1
    if gofrugal.ENABLED:
        if not retry("Pharmacy load", lambda: pharmacy_load(d_from, d_to), 3, 60):
            log.error("Pharmacy load FAILED (the old pharmacy rows of %s are still there)", ym)
            status = 1
    return status


def backfill_main() -> int:
    """One time: load the whole master workbook from SharePoint into Supabase."""
    if not (SP_ENABLED and SP_MASTER_PATH and vetbuddy_sql.ENABLED):
        log.error("Backfill needs the SharePoint settings, SP_MASTER_PATH and SUPABASE_DB_URL")
        return 1
    h = {"Authorization": f"Bearer {graph_token()}"}
    local = OUTPUT_DIR / "_master_work" / "master_backfill.xlsx"
    sp_download_master(h, sp_drive(h, SP_MASTER_SITE_URL, SP_MASTER_LIBRARY), local)
    vetbuddy_sql.backfill_from_master(local)
    local.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    if "--gsheet" in sys.argv:
        sys.exit(gsheet_sync_main())
    if "--master-copy" in sys.argv:
        sys.exit(master_copy_sync())
    if "--gofrugal-only" in sys.argv:
        sys.exit(gofrugal_only_main())
    if "--archive" in sys.argv:
        sys.exit(archive_main())
    if "--backfill-pharmacy" in sys.argv:
        sys.exit(backfill_pharmacy_main())
    if "--reload-month" in sys.argv:
        sys.exit(reload_month_main())
    sys.exit(backfill_main() if "--backfill" in sys.argv else main())
