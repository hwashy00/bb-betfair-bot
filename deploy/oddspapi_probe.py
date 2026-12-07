"""Check what OddsPapi actually gives us before building on it. Prints a summary, never the key.

  cd /opt/bbbot && sudo -u bbbot .venv/bin/python deploy/oddspapi_probe.py
"""
from __future__ import annotations

import json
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

BASE = "https://api.oddspapi.io/v4"
KEY = os.getenv("ODDSPAPI_KEY", "").strip()
if not KEY:
    sys.exit("ODDSPAPI_KEY not set in /opt/bbbot/.env")

S = requests.Session()


def get(path, **params):
    params["apiKey"] = KEY
    for _ in range(4):
        r = S.get(f"{BASE}{path}", params=params, timeout=20)
        if r.status_code == 429:
            try:
                wait = r.json().get("error", {}).get("retryMs", 2000) / 1000
            except Exception:
                wait = 2
            time.sleep(wait + 0.5)
            continue
        time.sleep(1.5)  # be polite: endpoints have a minimum gap between calls
        if r.status_code != 200:
            return {"_error": r.status_code, "_body": r.text[:300]}
        return r.json()
    return {"_error": 429}


def as_list(x):
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for k in ("data", "results", "items", "fixtures", "sports", "bookmakers", "markets"):
            if isinstance(x.get(k), list):
                return x[k]
    return []


def short(x, n=300):
    return json.dumps(x, default=str)[:n]


print("== account / quota ==")
print(short(get("/account"), 500))

print("\n== sports ==")
sports = as_list(get("/sports"))
for s in sports:
    name = str(s.get("sportName") or s.get("name") or s)
    if any(w in name.lower() for w in ("tennis", "cricket", "soccer", "football", "basketball", "darts", "ice")):
        print(" ", short(s, 150))

print("\n== bookmakers (pinnacle / betfair) ==")
books = as_list(get("/bookmakers"))
for b in books:
    t = json.dumps(b).lower()
    if '"slug": "pinnacle"' in t or '"slug": "betfair' in t or '"slug": "betfair-ex"' in t:
        print(" ", short(b, 200))


def sport_id(word):
    for s in sports:
        name = str(s.get("sportName") or s.get("name") or "").lower()
        if word in name:
            return s.get("sportId") or s.get("id")
    return None


today = datetime.now(timezone.utc).date()
for word in ("tennis", "cricket"):
    sid = sport_id(word) or (12 if word == "tennis" else None)
    print(f"\n== {word} fixtures next 2 days (sportId {sid}) ==")
    if sid is None:
        print("  sport not found")
        continue
    fx = get("/fixtures", sportId=sid, **{"from": today.isoformat(), "to": (today + timedelta(days=2)).isoformat()})
    fl = as_list(fx)
    if not fl:
        print("  none / unexpected response:", short(fx))
        continue
    print("  fixtures:", len(fl), "| with odds:", sum(bool(f.get("hasOdds")) for f in fl))
    print("  by tier:", dict(Counter(f.get("categoryName") for f in fl).most_common(12)))
    print("  sample fixture:", short(fl[0], 400))

    # check Pinnacle + Betfair presence on a few lower-tier fixtures
    now_iso = datetime.now(timezone.utc).isoformat()
    upcoming = [f for f in fl if f.get("hasOdds") and str(f.get("startTime", "")) > now_iso[:19]]
    order = ["Challenger", "WTA 125K", "ITF Men", "ITF Women", "ATP", "WTA"]
    sample = []
    for tier in order:  # two upcoming matches from each useful tier (skip UTR/simulated)
        sample += [f for f in upcoming if f.get("categoryName") == tier][:2]
    if not sample:
        sample = [f for f in upcoming if "UTR" not in str(f.get("categoryName")) and "Simulated" not in str(f.get("categoryName"))][:4]
    for f in sample:
        o = get("/odds", fixtureId=f.get("fixtureId"))
        bo = o.get("bookmakerOdds", {}) if isinstance(o, dict) else {}
        keys = list(bo.keys())
        pin = [k for k in keys if "pinnacle" in k.lower()]
        bf = [k for k in keys if "betfair" in k.lower()]
        print(f"\n  {f.get('categoryName')} | {f.get('participant1Name')} v {f.get('participant2Name')}"
              f" | {f.get('startTime')} | books {len(keys)} | pinnacle {pin} | betfair {bf}")
        if pin:
            mk = bo[pin[0]].get("markets", {})
            print("   pinnacle market ids:", list(mk.keys())[:10])
            first = next(iter(mk.values()), {})
            print("   first market sample:", short(first, 500))
        if not keys:
            print("   raw:", short(o))
print("\nDone.")
