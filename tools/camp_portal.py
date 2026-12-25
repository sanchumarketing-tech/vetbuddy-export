"""Camp Desk, the web page where agents download the WhatsApp camp files (campdesk/, 25 Dec 2026).

  python tools/camp_portal.py pack  <site folder>    today's unit files + logins: SharePoint -> <site>/api/_data (encrypted)
  python tools/camp_portal.py check                  after publishing: sign in, list and download on the live page
  python tools/camp_portal.py clean                  delete published versions that are no longer live (they hold old lists)
  python tools/camp_portal.py logins <file>          save the logins file (for the encrypted pickup)
  python tools/camp_portal.py set-login <text>       change a password (or add a login) in the logins file
  python tools/camp_portal.py seal-login <key> <name>   makes that <text>: password from standard input, encrypted for the
                                                     job ("inbox key" in its log), so it can be sent in the open

The files come from SharePoint, where wa_camp.py puts them: Sanchu Reports/WhatsApp Camp/<date>/<AM|PM> by unit/.
Logins come from "Portal logins.xlsx" in Sanchu Reports/WhatsApp Camp (made here the first time, with one login for all
units). Add, change or stop a login there; it counts from the next publish.
The keys are derived from the SharePoint app secret and are given to Vercel only as settings of the published version.
Logs: counts only (public repo).
"""
import base64, datetime as dt, hashlib, hmac, io, json, os, re, secrets, sys, time
from pathlib import Path
from urllib.parse import quote

import openpyxl
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vetbuddy_sales_export as vs  # noqa: E402
import wa_camp as W  # noqa: E402

PROJECT = os.environ.get("PROJECT", "sanchu-campdesk")
SITE = f"https://{PROJECT}.vercel.app"
LOGINS = f"{W.FOLDER}/Portal logins.xlsx"
WORDS = ("tiger mango river paper cloud lemon piano maple tulip pearl coral olive ginger velvet anchor basil candle dolphin "
         "eagle falcon garden honey jasmine kettle lotus marble needle orange pepper rabbit saddle temple violet walnut").split()


def key(what):
    return hmac.new(os.environ["SP_CLIENT_SECRET"].encode(), f"camp desk {what} v1".encode(), hashlib.sha256).hexdigest()


def seal(name, data):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return nonce + AESGCM(bytes.fromhex(key("files"))).encrypt(nonce, data, name.encode())


def camp_day():
    """The camp day in India; it changes at 6:00 AM (same rule as campdesk/api/_lib.js)."""
    return (dt.datetime.now(W.IST) - dt.timedelta(hours=6)).date()


# ------------------------------------------------------------------ logins
def new_password():      # like tiger-74123-mango-30981: easy to type, about 10 million million choices
    return "-".join(p for _ in range(2) for p in (secrets.choice(WORDS), str(secrets.randbelow(90000) + 10000)))


def make_logins(h, drive):
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Logins"
    ws.append(["Login name", "Password", "Units", "Active"])
    ws.append(["agent", new_password(), "All", "Yes"])
    for c in ws[1]:
        c.font = Font(name="Arial", bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="1D71B9")
    for r in ws.iter_rows(min_row=2):
        for c in r:
            c.font = Font(name="Arial")
    for col, w in zip("ABCDEF", (18, 30, 44, 10, 4, 84)):
        ws.column_dimensions[col].width = w
    notes = [f"Camp Desk: {SITE}",
             "One row per login. Units: All, or unit names with commas, for example: Adyar, Velachery.",
             "Password: 8 letters or more; capital letters do not matter. Active: No stops a login.",
             "A change counts from the next publish: 9:00 AM, 6:00 PM, or run \"Camp Desk web page\" in GitHub Actions."]
    for i, t in enumerate(notes, 1):
        ws[f"F{i}"] = t; ws[f"F{i}"].font = Font(name="Arial", color="52667A"); ws[f"F{i}"].alignment = Alignment(wrap_text=True)
    p = W.OUT / "Portal logins.xlsx"; wb.save(p)
    W.sp_put(h, drive, p, LOGINS)
    print("made the logins file in SharePoint with 1 login")
    return p.read_bytes()


def read_logins(h, drive):
    r = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(LOGINS)}:/content", headers=h, timeout=120)
    if r.status_code == 404:
        b = make_logins(h, drive)
    else:
        vs._check(r, "Reading the logins file"); b = r.content      # any other answer stops here: never replace the file
    out = []
    for row in openpyxl.load_workbook(io.BytesIO(b), read_only=True, data_only=True).worksheets[0].iter_rows(min_row=2, values_only=True):
        name, password, units, active = ([str(c or "").strip() for c in row[:4]] + [""] * 4)[:4]
        if not name or not password or active.lower() in ("no", "n", "stop", "stopped", "0", "false"):
            continue
        if len(password) < 8:
            print("::warning::a login was left out: its password has fewer than 8 letters"); continue
        wanted = [u.strip().lower() for u in units.split(",") if u.strip()]
        allowed = [] if not wanted or "all" in wanted else [u for u in W.UNITS if u.lower() in wanted]
        if wanted and "all" not in wanted and not allowed:
            print("::warning::a login was left out: none of its units was recognised"); continue
        out.append({"name": name, "password": password, "units": allowed})
    return out


def hashed(l):
    salt = hashlib.sha256((key("salt") + l["name"].lower()).encode()).digest()[:16]     # same salt every time: sign-ins survive a publish
    h = hashlib.scrypt(l["password"].strip().lower().encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return {"name": l["name"], "units": l["units"], "salt": salt.hex(), "hash": h.hex()}


# ------------------------------------------------------------------ change a login without showing the password
def _inbox():
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    return X25519PrivateKey.from_private_bytes(bytes.fromhex(key("inbox")))


def _login_key(private, other, sender, receiver):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(hashes.SHA256(), 32, None, b"camp desk login change v1" + sender + receiver).derive(
        private.exchange(X25519PublicKey.from_public_bytes(other)))


def seal_login(inbox_key, name, password):
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    me, to, nonce = X25519PrivateKey.generate(), bytes.fromhex(inbox_key), os.urandom(12)
    pub = me.public_key().public_bytes_raw()
    box = AESGCM(_login_key(me, to, pub, to)).encrypt(nonce, json.dumps({"name": name, "password": password}).encode(), None)
    return base64.urlsafe_b64encode(pub + nonce + box).decode()


def open_login(text):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    b = base64.urlsafe_b64decode(text); me = _inbox()
    k = _login_key(me, b[:32], b[:32], me.public_key().public_bytes_raw())
    return json.loads(AESGCM(k).decrypt(b[32:44], b[44:], None))


def set_login(text):
    change = open_login(text); name, password = change["name"].strip(), change["password"].strip()
    if not name or len(password) < 8:
        raise SystemExit("not changed: a login needs a name and a password of 8 letters or more")
    h, drive = W.sp(); read_logins(h, drive)                     # makes the file when it is missing
    wb = openpyxl.load_workbook(io.BytesIO(W.sp_get(h, drive, LOGINS))); ws = wb.worksheets[0]
    row = next((r for r in range(2, ws.max_row + 1) if str(ws.cell(r, 1).value or "").strip().lower() == name.lower()), None)
    how = "password changed for 1 login"
    if row is None:
        row = next(r for r in range(2, ws.max_row + 2) if not ws.cell(r, 1).value); how = "1 login added (all units)"
        ws.cell(row, 1, name); ws.cell(row, 3, "All"); ws.cell(row, 4, "Yes")
    c = ws.cell(row, 2, password); c.number_format = "@"
    p = W.OUT / "Portal logins.xlsx"; wb.save(p); W.sp_put(h, drive, p, LOGINS); p.unlink()
    print(how)


# ------------------------------------------------------------------ files
def unit_files(h, drive, day):
    for slot in ("AM", "PM"):
        folder = f"{W.FOLDER}/{day:%Y-%m-%d}/{slot} by unit"
        r = requests.get(f"{vs.GRAPH}/drives/{drive['id']}/root:/{quote(folder)}:/children?$top=200&$select=name,size,lastModifiedDateTime",
                         headers=h, timeout=60)
        if r.status_code == 404:
            continue
        vs._check(r, f"Listing the {slot} files")
        by_name = {it["name"]: it for it in r.json()["value"]}
        for u in W.UNITS:
            for name, it in by_name.items():
                if name.lower().endswith(".xlsx") and name.startswith(u + " - "):
                    yield slot, u, name, f"{folder}/{name}", it


def pack(site):
    h, drive = W.sp(); day = camp_day()
    logins = [hashed(l) for l in read_logins(h, drive)]
    if not logins:
        raise SystemExit("no active login in the logins file - not published")
    found = list(unit_files(h, drive, day))
    slots = sorted({f[0] for f in found})
    code = hashlib.sha256()
    for p in sorted(Path(site).rglob("*")):
        if p.is_file() and "_data" not in p.parts:
            code.update(p.relative_to(site).as_posix().encode() + p.read_bytes())
    mark = json.dumps([code.hexdigest(), day.isoformat(), logins, [(s, n, it["size"], it["lastModifiedDateTime"]) for s, _, n, _, it in found]])
    version = hmac.new(bytes.fromhex(key("version")), mark.encode(), hashlib.sha256).hexdigest()[:24]
    print("inbox key:", _inbox().public_key().public_bytes_raw().hex())
    print(f"{day}: {len(found)} unit files ({', '.join(slots) or 'none yet'}), {len(logins)} login(s)")
    if os.environ.get("FORCE_PUBLISH") != "true" and live_version() == version:
        print("the live page already has these files - nothing to publish"); done(False); return

    data = Path(site) / "api" / "_data"; data.mkdir(parents=True, exist_ok=True)
    for old in data.glob("*.bin"):
        old.unlink()
    files = []
    for slot, unit, name, path, _ in found:
        b = W.sp_get(h, drive, path)
        if b is None:
            raise SystemExit(f"a {slot} file could not be read from SharePoint")
        ws = openpyxl.load_workbook(io.BytesIO(b), read_only=True).worksheets[0]
        col = [str(r[1] or "") for r in ws.iter_rows(min_row=2, max_col=2, values_only=True) if r[0]]
        fid = hashlib.sha256(f"{day}|{slot}|{unit}".encode()).hexdigest()[:20]
        (data / f"{fid}.bin").write_bytes(seal(fid, b))
        files.append({"id": fid, "day": day.isoformat(), "slot": slot, "unit": unit, "name": name, "count": len(col),
                      "other": sum(1 for u in col if u != unit)})
    manifest = {"version": version, "units": W.UNITS, "logins": logins, "files": files,
                "themes": {f"{day} {s}": re.sub(r"^\w{3}\s*·\s*", "", W.lanes_for(day, s)[0]) for s in ("AM", "PM")}}      # without "Fri · "
    (data / "manifest.bin").write_bytes(seal("manifest", json.dumps(manifest).encode()))
    for s in slots:
        n = [f["count"] for f in files if f["slot"] == s]
        print(f"  {s}: {len(n)} files, {sum(n)} numbers, {min(n)} to {max(n)} per file")
    done(True)


def done(publish):
    """For the publishing script: whether to publish, and the two keys (hidden in the log)."""
    out = os.environ.get("CAMPDESK_ENV")
    if out:
        for k in ("files", "session"):
            print(f"::add-mask::{key(k)}")
        Path(out).write_text(f"PUBLISH={'yes' if publish else 'no'}\nCAMP_KEY={key('files')}\nSESSION_KEY={key('session')}\n")


def live_version():
    try:
        j = requests.get(f"{SITE}/api/version", timeout=20).json()
        return j.get("version") if j.get("app") == "campdesk" else None
    except Exception:  # noqa: BLE001 - not published yet
        return None


# ------------------------------------------------------------------ live check
def check():
    h, drive = W.sp(); login = read_logins(h, drive)[0]
    want = list(unit_files(h, drive, camp_day()))
    for i in range(12):
        s = requests.Session()
        try:
            if live_version():
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(5)
    else:
        raise SystemExit(f"{SITE} does not answer as Camp Desk")
    page = s.get(SITE, timeout=30)
    assert page.status_code == 200 and "Camp Desk" in page.text, "the page does not open"
    assert s.get(f"{SITE}/api/files", timeout=30).status_code == 401, "the file list opens without a sign-in"
    assert s.post(f"{SITE}/api/login", json={"user": login["name"], "password": "wrong-password"}, timeout=30).status_code == 401, "a wrong password was accepted"
    r = s.post(f"{SITE}/api/login", json={"user": login["name"], "password": login["password"]}, timeout=30)
    assert r.status_code == 200, f"sign-in failed ({r.status_code})"
    files = s.get(f"{SITE}/api/files", timeout=30).json()["files"]
    allowed = login["units"] or W.UNITS
    assert len(files) == len([w for w in want if w[1] in allowed]), f"the page lists {len(files)} files, SharePoint has {len(want)}"
    total = 0
    for f in files:
        d = s.get(f"{SITE}/api/download", params={"id": f["id"]}, timeout=60)
        assert d.status_code == 200, f"download failed ({d.status_code})"
        rows = sum(1 for r in openpyxl.load_workbook(io.BytesIO(d.content), read_only=True).worksheets[0].iter_rows(min_row=2, max_col=1, values_only=True) if r[0])
        assert rows == f["count"], "a downloaded file has a different count"
        total += rows
    if files:
        anon = requests.get(f"{SITE}/api/download", params={"id": files[0]["id"]}, timeout=30, allow_redirects=False)
        assert anon.status_code == 302, "a file can be downloaded without a sign-in"
        raw = requests.get(f"{SITE}/api/_data/{files[0]['id']}.bin", timeout=30)
        assert raw.status_code == 404, "a packed file is reachable"
    print(f"live check passed: sign-in works, {len(files)} files downloaded, {total} numbers, nothing opens without a sign-in")


# ------------------------------------------------------------------ old versions
def clean():
    hd = {"Authorization": "Bearer " + os.environ["VERCEL_TOKEN"]}
    base = "https://api.vercel.com"
    scopes = [{"slug": os.environ["VERCEL_SCOPE"]}] if os.environ.get("VERCEL_SCOPE") else []
    if not scopes:
        team = (requests.get(f"{base}/v2/user", headers=hd, timeout=30).json().get("user") or {}).get("defaultTeamId")
        scopes = ([{"teamId": team}] if team else []) + [{}]
    for q in scopes:
        p = requests.get(f"{base}/v9/projects/{PROJECT}", headers=hd, params=q, timeout=30)
        if p.status_code == 200:
            break
    else:
        print("::warning::project not found - old versions were not removed"); return
    p = p.json(); live = ((p.get("targets") or {}).get("production") or {}).get("id")
    ds = requests.get(f"{base}/v6/deployments", headers=hd, params={**q, "projectId": p["id"], "limit": 100}, timeout=30).json().get("deployments", [])
    keep = {live} | {d["uid"] for d in sorted(ds, key=lambda d: -d["created"])[:2]}      # the live one and the one before
    n = 0
    for d in ds:
        if live and d["uid"] not in keep:
            n += requests.delete(f"{base}/v13/deployments/{d['uid']}", headers=hd, params=q, timeout=30).status_code == 200
    print(f"old versions removed: {n}")


if __name__ == "__main__":
    {"pack": lambda: pack(sys.argv[2]), "check": check, "clean": clean,
     "logins": lambda: Path(sys.argv[2]).write_bytes(W.sp_get(*W.sp(), LOGINS)),
     "set-login": lambda: set_login(sys.argv[2]),
     "seal-login": lambda: print(seal_login(sys.argv[2], sys.argv[3], sys.stdin.read().strip()))}[sys.argv[1]]()
