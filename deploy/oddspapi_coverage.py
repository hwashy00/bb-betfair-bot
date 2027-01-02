"""How much of each sport does Pinnacle actually price on OddsPapi? (~3 requests per sport)

  cd /opt/bbbot && sudo -u bbbot .venv/bin/python deploy/oddspapi_coverage.py
"""
from __future__ import annotations

import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

try:
    from dotenv import load_dotenv

    load_dotenv("/opt/bbbot/.env")
except ImportError:
    pass

KEY = os.getenv("ODDSPAPI_KEY", "").strip() or sys.exit("ODDSPAPI_KEY not set")
BASE = "https://api.oddspapi.io/v4"
BOOK = os.getenv("ODDSPAPI_BOOK", "").strip() or "pinnacle+30"      # the name our plan goes by; the answer may come back as plain pinnacle
SPORTS = {"soccer": 10, "basketball": 11, "ice hockey": 15, "tennis": 12}
if len(sys.argv) > 1:  # e.g.  oddspapi_coverage.py handball snooker mma
    want = [a.lower().replace("_", " ") for a in sys.argv[1:]]
    r = requests.get(f"{BASE}/sports", params={"apiKey": KEY}, timeout=30).json()
    time.sleep(1.2)
    SPORTS = {}
    for sp in (r if isinstance(r, list) else r.get("data", [])):
        name = str(sp.get("sportName") or sp.get("name") or "").lower()
        for w in want:
            if w in name and w not in SPORTS:
                SPORTS[w] = sp.get("sportId") or sp.get("id")
    print("sport ids:", SPORTS, "| not found:", [w for w in want if w not in SPORTS])
used = 0


def get(path, **p):
    global used
    p["apiKey"] = KEY
    for _ in range(4):
        r = requests.get(f"{BASE}{path}", params=p, timeout=30)
        used += 1
        if r.status_code == 429:
            time.sleep(r.json().get("error", {}).get("retryMs", 2000) / 1000 + 0.3)
            continue
        time.sleep(1.2)
        return r.json() if r.ok else {"_error": r.status_code, "_body": r.text[:200]}
    return {}


def lst(x):
    if isinstance(x, list):
        return x
    for k in ("data", "fixtures"):
        if isinstance(x, dict) and isinstance(x.get(k), list):
            return x[k]
    return []


now = datetime.now(timezone.utc)
soon = (now + timedelta(hours=48)).isoformat()[:19]
for name, sid in SPORTS.items():
    fl = lst(get("/fixtures", sportId=sid, **{"from": now.date().isoformat(),
                                              "to": (now.date() + timedelta(days=2)).isoformat()}))
    up = [f for f in fl if f.get("hasOdds") and now.isoformat()[:19] < str(f.get("startTime", "")) <= soon]
    print(f"\n## {name}: {len(fl)} fixtures listed, {len(up)} with odds starting in next 48h")
    if not up:
        continue
    tours = Counter(f.get("tournamentId") for f in up)
    top = [t for t, _ in tours.most_common(5)]  # API max 5 per call
    names = {f.get("tournamentId"): f"{f.get('categoryName')} / {f.get('tournamentName')}" for f in up}
    data = get("/odds-by-tournaments", tournamentIds=",".join(str(t) for t in top), bookmakers=BOOK)
    fx = lst(data)
    if isinstance(data, dict) and data.get("_error") == 404:
        print("   Pinnacle prices none of the 5 busiest competitions")
        continue
    if not fx and isinstance(data, dict):
        print("   unexpected:", str(data)[:300])
        continue
    in_top = [f for f in up if f.get("tournamentId") in top]
    with_pin = {}
    mk_ids = Counter()
    for f in fx:
        mk = next((v for k, v in (f.get("bookmakerOdds") or {}).items() if k.startswith("pinnacle")), {}).get("markets") or {}
        if mk:
            with_pin[f.get("fixtureId")] = f.get("tournamentId")
            for k, m in mk.items():
                bid = str(m.get("bookmakerMarketId", ""))
                if "/0/" in bid:
                    mk_ids[f"{k}:{bid.rsplit('/', 1)[-1]}:{len(m.get('outcomes', {}))}way"] += 1
    print(f"   top {len(top)} tournaments: {len(in_top)} fixtures, {len(with_pin)} with Pinnacle "
          f"(response had {len(fx)} fixtures)")
    for t in top:
        n = sum(1 for f in in_top if f.get("tournamentId") == t)
        p = sum(1 for v in with_pin.values() if v == t)
        print(f"     {p:>3}/{n:<3} {names.get(t, t)}")
    print("   full-match market types:", ", ".join(f"{k} x{v}" for k, v in mk_ids.most_common(8)))
print(f"\nDone. Requests used: {used}")
