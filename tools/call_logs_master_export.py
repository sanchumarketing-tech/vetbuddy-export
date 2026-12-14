#!/usr/bin/env python3
"""On demand (14 Dec 2026): last call per phone from the full Corefactor master (Backend Call Log Report.xlsx) and the
Runo master (Runo CallLog.xlsx) on SharePoint. Read-only. Encrypted to tools/export_pub.pem; counts only in the log."""
import datetime as dt, io, os, re, subprocess, sys, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import corefactor_calllogs_export as cf  # noqa: E402
import master_sheet as ms  # noqa: E402

MASTERS = [("Corefactor", "SP_CALLLOG_SITE_URL", "SP_CALLLOG_LIBRARY", os.environ.get("SP_CALLLOG_MASTER_PATH", "Sanchu Reports/Backend Call Log Report.xlsx")),
           ("Runo", "SP_RUNO_SITE_URL", "SP_RUNO_LIBRARY", os.environ.get("SP_RUNO_MASTER_PATH", "Sanchu Reports/Runo CallLog.xlsx"))]


def norm(p):
    s = re.sub(r"\.0+$", "", str(p or "").strip())
    d = re.sub(r"\D", "", s)[-10:]
    return d if re.fullmatch(r"[6-9]\d{9}", d) else None


def when(v):
    if v in (None, ""):
        return None
    try:
        return ms.EPOCH + dt.timedelta(days=float(v))
    except (TypeError, ValueError):
        pass
    s = str(v).strip()
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %I:%M %p",
              "%d/%m/%Y %I:%M %p", "%Y-%m-%d %H:%M", "%d-%b-%Y %H:%M:%S", "%d %b %Y %I:%M %p", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s, f)
        except ValueError:
            continue
    m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", s)
    return dt.datetime.fromisoformat(m.group(1) + " " + m.group(2)) if m else None


def main():
    acc = {}
    for src, site, lib, path in MASTERS:
        sp = cf.SharePoint.from_env(site, lib)
        data, _ = sp.download(path)
        print("==", src, path, f"{len(data) / 1e6:.0f} MB")
        z = zipfile.ZipFile(io.BytesIO(data))
        part, ss = ms._sheet_part(z), ms.shared_strings(z)
        cols = None; n = 0; lo = hi = None
        for kind, row in ms.stream_sheet(z, part):
            if kind != "row":
                continue
            if cols is None:
                hdr = {}
                for i in range(60):
                    v = ms.cell_value(row, ms.col_letter(i), ss)
                    if v not in (None, ""):
                        hdr[str(v).strip().lower()] = ms.col_letter(i)
                print("headers:", list(hdr))
                pick = lambda *pats: next((c for k, c in hdr.items() for p in pats if re.search(p, k)), None)
                cols = {"phone": pick(r"^customer number$", r"^customer.*(number|phone)", r"^phone", r"number$"),
                        "at": pick(r"^start ?time$", r"^call (date|time)", r"^date.*time", r"start", r"^call date"),
                        "type": pick(r"^call ?type$", r"direction", r"^type$"),
                        "status": pick(r"^call ?status$", r"^status$", r"disposition"),
                        "agent": pick(r"^agent ?name$", r"^agent$", r"user", r"caller"),
                        "dur": pick(r"total ?time", r"duration")}
                print("columns:", cols)
                continue
            p = norm(ms.cell_value(row, cols["phone"], ss)) if cols["phone"] else None
            t = when(ms.cell_value(row, cols["at"], ss)) if cols["at"] else None
            if not p or not t:
                continue
            n += 1; lo = t if lo is None or t < lo else lo; hi = t if hi is None or t > hi else hi
            g = lambda k: str(ms.cell_value(row, cols[k], ss) or "").replace("\t", " ").replace("\n", " ") if cols[k] else ""
            o = acc.get(p)
            if o is None:
                o = acc[p] = {"n": 0, "last": None, "src": "", "type": "", "status": "", "agent": "", "dur": "", "first": t}
            o["n"] += 1
            o["first"] = min(o["first"], t)
            if o["last"] is None or t > o["last"]:
                o.update(last=t, src=src, type=g("type"), status=g("status"), agent=g("agent"), dur=g("dur"))
        print(src, "calls read:", n, "from", lo, "to", hi)
    print("phones:", len(acc))
    d = Path(os.environ.get("OUTPUT_DIR", "/tmp/xx")); d.mkdir(parents=True, exist_ok=True)
    with open(d / "x.txt", "w") as fh:
        for p, o in acc.items():
            fh.write("\t".join([p, o["last"].isoformat(sep=" "), o["src"], o["type"], o["status"], o["agent"], o["dur"], str(o["n"]),
                                o["first"].isoformat(sep=" ")]) + "\n")
    pub = Path(__file__).resolve().parent / "export_pub.pem"
    k = d / "k.bin"; k.write_bytes(os.urandom(32))
    subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(pub), "-pkeyopt", "rsa_padding_mode:oaep",
                    "-in", str(k), "-out", str(d / "key.enc")], check=True)
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(d / "x.txt"), "-out",
                    str(d / "export.bin"), "-pass", f"file:{k}"], check=True)
    k.unlink(); (d / "x.txt").unlink()


if __name__ == "__main__":
    main()
