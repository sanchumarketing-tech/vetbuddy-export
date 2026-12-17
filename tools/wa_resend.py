"""Mail an already-built WhatsApp camp list again (DAY, SLOT) from SharePoint - Outlook (Graph sendMail)."""
import base64, datetime as dt, os, sys
from zoneinfo import ZoneInfo
import requests
sys.path.insert(0, os.getcwd())
import wa_camp as W
import vetbuddy_sales_export as vs
day = dt.date.fromisoformat(os.environ.get("DAY") or dt.datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat())
slot = os.environ.get("SLOT", "AM")
name = f"WhatsApp camp {day:%d-%m-%Y} {slot} ({'9 AM' if slot == 'AM' else '6 PM'}).xlsx"
h, drive = W.sp()
b = W.sp_get(h, drive, f"{W.FOLDER}/{day:%Y-%m-%d}/{name}")
if b is None:
    raise SystemExit(f"not found: {name}")
sender = os.environ.get("OUTLOOK_SENDER", "dataanalyst@sanchu.co.in")
body = (f"Hi,\n\nAttached: unique numbers for the {'morning' if slot == 'AM' else 'evening'} WhatsApp camp of {day:%d %b %Y}.\n"
        "DND, opted-out, deceased and Bangalore customers are removed. No number repeats between the morning and evening lists.\n\n- Sanchu Reports (automatic)")
payload = {"message": {"subject": f"WhatsApp camp data - {day:%d %b %Y} {'9 AM' if slot == 'AM' else '6 PM'}",
                       "body": {"contentType": "Text", "content": body},
                       "toRecipients": [{"emailAddress": {"address": a}} for a in W.MAIL_TO],
                       "ccRecipients": [{"emailAddress": {"address": a}} for a in W.MAIL_CC],
                       "attachments": [{"@odata.type": "#microsoft.graph.fileAttachment", "name": name, "contentBytes": base64.b64encode(b).decode()}]},
           "saveToSentItems": True}
r = requests.post(f"{vs.GRAPH}/users/{sender}/sendMail", headers={"Authorization": f"Bearer {vs.graph_token()}"}, json=payload, timeout=120)
print("sendMail", r.status_code, r.text[:300] if r.status_code != 202 else "sent to", len(W.MAIL_TO), "recipient(s)")
r.raise_for_status()
