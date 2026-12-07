"""Show how OddsPapi lays out Pinnacle markets per sport (~2 requests per sport). Prints no key.

  cd /opt/bbbot && sudo -u bbbot .venv/bin/python deploy/oddspapi_markets.py
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

try:
    from dotenv import load_dotenv

    load_dotenv("/opt/bbbot/.env")
except ImportError:
    pass

KEY = os.getenv("ODDSPAPI_KEY", "").strip() or sys.exit("ODDSPAPI_KEY not set")
BASE = "https://api.oddspapi.io/v4"
SPORTS = ["soccer", "basketball", "ice hockey", "darts", "table tennis", "american football"]


def get(path, **p):
    p["apiKey"] = KEY
    for _ in range(4):
        r = requests.get(f"{BASE}{path}", params=p, timeout=25)
        if r.status_code == 429:
            time.sleep(r.json().get("error", {}).get("retryMs", 2000) / 1000 + 0.3)
            continue
        time.sleep(1.2)
        return r.json() if r.ok else {"_error": r.status_code, "_body": r.text[:200]}
    return {}


def lst(x):
    if isinstance(x, list):
        return x
    for k in ("data", "fixtures", "sports"):
        if isinstance(x, dict) and isinstance(x.get(k), list):
            return x[k]
    return []


sports = lst(get("/sports"))
ids = {}
for s in sports:
    name = str(s.get("sportName") or s.get("name") or "").lower()
    for w in SPORTS:
        if w == name or (w not in ids and w in name):
            ids[w] = s.get("sportId") or s.get("id")
print("sport ids:", ids)

now = datetime.now(timezone.utc)
for w in SPORTS:
    sid = ids.get(w)
    if not sid:
        print(f"\n## {w}: not found")
        continue
    fl = lst(get("/fixtures", sportId=sid, **{"from": now.date().isoformat(),
                                              "to": (now.date() + timedelta(days=1)).isoformat()}))
    up = [f for f in fl if f.get("hasOdds") and str(f.get("startTime", "")) > now.isoformat()[:19]
          and "simulated" not in str(f.get("categoryName", "")).lower()]
    print(f"\n## {w} (id {sid}): {len(fl)} fixtures, {len(up)} upcoming with odds")
    if not up:
        continue
    f = up[0]
    print(f"   {f.get('categoryName')} | {f.get('tournamentName')} | {f.get('participant1Name')} v "
          f"{f.get('participant2Name')} | {f.get('startTime')} | tournamentId {f.get('tournamentId')}")
    o = get("/odds", fixtureId=f["fixtureId"])
    mk = ((o.get("bookmakerOdds") or {}).get("pinnacle") or {}).get("markets") or {}
    print(f"   pinnacle markets: {len(mk)}")
    shown = 0
    for mid, m in mk.items():
        bid = str(m.get("bookmakerMarketId", ""))
        if "/0/" not in bid or shown >= 12:  # full-match markets only
            continue
        outs = []
        for oid, oc in (m.get("outcomes") or {}).items():
            pl = (oc.get("players") or {}).get("0") or {}
            outs.append(f"{oid}={pl.get('bookmakerOutcomeId')}@{pl.get('price')}{'*' if pl.get('mainLine') else ''}")
        print(f"   {mid:>6} {bid[-40:]:40} {' '.join(outs)}")
        shown += 1
print("\nDone.")
