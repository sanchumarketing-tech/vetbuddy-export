import base64, json, os, sys, requests
sys.path.insert(0, os.getcwd())
import vetbuddy_sales_export as vs
h = {"Authorization": f"Bearer {vs.graph_token()}"}
url = "https://sanchuhospital-my.sharepoint.com/:x:/r/personal/dataanalyst_sanchu_co_in/_layouts/15/Doc.aspx?sourcedoc=%7B5292D2E1-237D-4AA3-B524-FB8B165B91FA%7D&file=14.12.26.1xlsx%201.xlsx&action=default&mobileredirect=true"
enc = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
it = requests.get(f"{vs.GRAPH}/shares/{enc}/driveItem", headers=h, timeout=60).json()
base = f"{vs.GRAPH}/drives/{it['parentReference']['driveId']}/items/{it['id']}/workbook"
for w in requests.get(f"{base}/worksheets", headers=h, timeout=60).json()["value"]:
    u = requests.get(f"{base}/worksheets/{w['id']}/usedRange?$select=address", headers=h, timeout=120).json()
    print("SHEET", repr(w["name"]), u.get("address"))
    if any(k in w["name"].lower() for k in ("upload", "history", "log")):
        v = requests.get(f"{base}/worksheets/{w['id']}/usedRange?$select=values,formulas,numberFormat", headers=h, timeout=120).json()
        vals = v.get("values", []); f = v.get("formulas", []); nf = v.get("numberFormat", [])
        for r in vals[:6]: print("  TOP", [str(x)[:40] for x in r])
        for k in range(max(0, len(vals) - 4), len(vals)): print("  END", k, [str(x)[:40] for x in vals[k]], "| F", [str(x)[:50] for x in f[k]], "| NF", nf[k][:8])
