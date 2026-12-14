#!/usr/bin/env python3
"""On demand: Green API instance state + the last hour's outgoing messages and their delivery status (no numbers printed)."""
import os, sys, datetime as dt
from pathlib import Path
import requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import adyar_daily as A  # noqa: E402

base = (os.environ.get("GREEN_API_URL") or "https://api.green-api.com").rstrip("/")
inst, tok = os.environ["GREEN_ID_INSTANCE"], os.environ["GREEN_API_TOKEN"]
print("state:", requests.get(f"{base}/waInstance{inst}/getStateInstance/{tok}", timeout=30).text)
chat = [c for c in os.environ.get("ADYAR_WA_CHAT", "").split(";") if c.strip()][0]
cid = A.wa_chat_id(base, inst, tok, chat)
print("target is a group:", cid.endswith("@g.us"))
r = requests.get(f"{base}/waInstance{inst}/lastOutgoingMessages/{tok}?minutes=180", timeout=60)
print("lastOutgoing http", r.status_code)
for m in (r.json() if r.ok else [])[:20]:
    t = dt.datetime.fromtimestamp(m.get("timestamp", 0), dt.timezone(dt.timedelta(hours=5, minutes=30)))
    print(t.strftime("%H:%M:%S"), "to target" if m.get("chatId") == cid else "to other chat", m.get("typeMessage"),
          "status:", m.get("statusMessage"), "| send by api:", m.get("sendByApi"))
info = requests.post(f"{base}/waInstance{inst}/getGroupData/{tok}", json={"groupId": cid}, timeout=60)
if info.ok:
    j = info.json(); print("group:", j.get("subject"), "| members:", len(j.get("participants") or []))
else:
    print("getGroupData", info.status_code, info.text[:200])
