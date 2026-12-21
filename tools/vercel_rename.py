#!/usr/bin/env python3
"""Lab Desk -> PawDesk on Vercel (21 Dec 2026). Safe to run again.
  python tools/vercel_rename.py rename    rename the project OLD -> NEW and give it NEW.vercel.app (before publishing)
  python tools/vercel_rename.py forward   old address -> new address, only after the new one answers (after publishing)
Environment: VERCEL_TOKEN, VERCEL_SCOPE (optional team slug), OLD_PROJECT, NEW_PROJECT
"""
import json, os, sys, time, urllib.error, urllib.request
TOKEN, OLD, NEW = os.environ["VERCEL_TOKEN"], os.environ["OLD_PROJECT"], os.environ["NEW_PROJECT"]
OLD_HOST, NEW_HOST = OLD + ".vercel.app", NEW + ".vercel.app"
QS = ""


def api(method, path, body=None):
    req = urllib.request.Request("https://api.vercel.com" + path + QS, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def why(j):
    return (j.get("error") or {}).get("message", "no reason given")


def scope():
    """The team the project lives in: VERCEL_SCOPE, else the login's default team, else the personal account."""
    global QS
    if os.environ.get("VERCEL_SCOPE"):
        QS = "?slug=" + os.environ["VERCEL_SCOPE"]
        return
    s, j = api("GET", "/v2/user")
    team = (j.get("user") or {}).get("defaultTeamId")
    for qs in (["?teamId=" + team] if team else []) + [""]:
        QS = qs
        if any(api("GET", "/v9/projects/" + p)[0] == 200 for p in (NEW, OLD)):
            return


def domains():
    s, j = api("GET", f"/v9/projects/{NEW}/domains")
    if s != 200:
        sys.exit("Could not read the addresses: " + why(j))
    return {d["name"]: d for d in j.get("domains", [])}


def rename():
    if api("GET", "/v9/projects/" + NEW)[0] == 200:
        print("Project is already", NEW)
    else:
        s, j = api("GET", "/v9/projects/" + OLD)
        if s != 200:
            sys.exit(f"Project {OLD} not found: {why(j)}")
        s, j = api("PATCH", "/v9/projects/" + OLD, {"name": NEW})
        if s != 200:
            sys.exit("Rename refused: " + why(j))
        print("Renamed", OLD, "->", NEW)
    if NEW_HOST not in domains():
        s, j = api("POST", f"/v10/projects/{NEW}/domains", {"name": NEW_HOST})
        if s not in (200, 201):
            sys.exit(f"{NEW_HOST} could not be added: {why(j)}")
    print("Address:", ", ".join(sorted(domains())))


def forward():
    for _ in range(12):
        try:
            with urllib.request.urlopen(f"https://{NEW_HOST}/", timeout=20) as r:
                if r.status == 200 and b"PawDesk" in r.read():
                    break
        except Exception as e:  # noqa: BLE001
            print("Not ready yet:", e)
        time.sleep(10)
    else:
        sys.exit(f"{NEW_HOST} does not show PawDesk - the old address was left as it is.")
    print(f"https://{NEW_HOST} shows PawDesk")
    have = domains()
    if OLD_HOST not in have:
        s, j = api("POST", f"/v10/projects/{NEW}/domains", {"name": OLD_HOST})
        if s not in (200, 201):
            print("::warning::Old address could not be kept:", why(j))
            return
    s, j = api("PATCH", f"/v9/projects/{NEW}/domains/{OLD_HOST}", {"redirect": NEW_HOST, "redirectStatusCode": 307})
    print(f"{OLD_HOST} -> {NEW_HOST}" if s == 200 else "::warning::Old address not forwarded: " + why(j))


scope()
{"rename": rename, "forward": forward}[sys.argv[1]]()
