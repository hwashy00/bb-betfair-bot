"""Every Pinnacle market on one upcoming football match (2 requests). Looking for 1X2.

  cd /opt/bbbot && sudo -u bbbot .venv/bin/python deploy/oddspapi_soccer.py
"""
import os, sys, time
from datetime import datetime, timedelta, timezone
import requests
try:
    from dotenv import load_dotenv
    load_dotenv("/opt/bbbot/.env")
except ImportError:
    pass
KEY = os.getenv("ODDSPAPI_KEY", "").strip() or sys.exit("ODDSPAPI_KEY not set")
B = "https://api.oddspapi.io/v4"
now = datetime.now(timezone.utc)
fl = requests.get(f"{B}/fixtures", params={"apiKey": KEY, "sportId": 10, "from": now.date().isoformat(),
                  "to": (now.date() + timedelta(days=1)).isoformat()}, timeout=30).json()
fl = fl if isinstance(fl, list) else fl.get("data", [])
up = [f for f in fl if f.get("hasOdds") and str(f.get("startTime", "")) > now.isoformat()[:19]
      and "Youth" not in str(f.get("categoryName")) and "Amateur" not in str(f.get("categoryName"))]
time.sleep(1.2)
f = up[0]
print(f.get("categoryName"), "|", f.get("tournamentName"), "|", f.get("participant1Name"), "v", f.get("participant2Name"))
o = requests.get(f"{B}/odds", params={"apiKey": KEY, "fixtureId": f["fixtureId"]}, timeout=30).json()
mk = ((o.get("bookmakerOdds") or {}).get("pinnacle") or {}).get("markets") or {}
print("pinnacle markets:", len(mk))
for mid in sorted(mk, key=lambda x: int(x) if x.isdigit() else 0):
    m = mk[mid]
    outs = []
    for oid, oc in (m.get("outcomes") or {}).items():
        pl = (oc.get("players") or {}).get("0") or {}
        outs.append(f"{oid}={pl.get('bookmakerOutcomeId')}@{pl.get('price')}")
    if len(outs) != 2 or mid in ("101", "104", "1010", "1068"):
        print(f"{mid:>6} {str(m.get('bookmakerMarketId'))[-28:]:28} {' '.join(outs)}")
print("Done.")
