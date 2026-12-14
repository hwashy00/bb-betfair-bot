"""OddsPapi for DARTS - bookmaker prices (bet365, Paddy Power, Pinnacle ...) incl. floor events Betfair doesn't
list. Probe only (read-only, writes nothing): which darts tournaments OddsPapi has, whether Players Championships
are there, which bookmakers price them, and what one finished match's price history looks like.

Request cost: /account, /fixtures (x2 windows) count against the OddsPapi quota (shared with the main bot -
about 3 requests); /historical-odds is free (one call per ~5 s). The API key is never printed."""
from __future__ import annotations

import time
from collections import Counter
from datetime import date, timedelta

import requests

BASE = "https://api.oddspapi.io/v4"
DARTS = 19
MARKETS = {"191": "match winner", "193": "most 180s"}
BOOKS = "bet365,paddypower,pinnacle"


class Client:
    def __init__(self, key: str):
        self.key = key
        self.s = requests.Session()
        self.last = {}

    def get(self, path: str, gap: float = 1.2, **params):
        params["apiKey"] = self.key
        for _ in range(4):
            wait = gap - (time.time() - self.last.get(path, 0))
            if wait > 0:
                time.sleep(wait)
            self.last[path] = time.time()
            r = self.s.get(f"{BASE}{path}", params=params, timeout=30)
            if r.status_code == 429:
                try:
                    time.sleep(min(r.json().get("error", {}).get("retryMs", 5000) / 1000, 30) + 0.3)
                except Exception:  # noqa: BLE001
                    time.sleep(5)
                continue
            if r.status_code == 404:
                return []
            if r.status_code != 200:
                try:
                    err = r.json().get("error", {})
                    msg = f"{err.get('code')}: {err.get('message')}"
                except Exception:  # noqa: BLE001
                    msg = r.text[:150]
                raise RuntimeError(f"{path} HTTP {r.status_code} {msg}")  # never the URL: it holds the key
            return r.json()
        raise RuntimeError(f"{path}: rate limited")


def _list(x):
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for k in ("data", "fixtures", "items", "results"):
            if isinstance(x.get(k), list):
                return x[k]
    return []


def probe(key: str, windows=None) -> str:
    c = Client(key)
    out = ["ODDSPAPI DARTS PROBE (sport 19)"]
    try:
        acc = c.get("/account")
        flat = {}
        for k, v in (acc.items() if isinstance(acc, dict) else []):
            flat.update(v) if isinstance(v, dict) else flat.__setitem__(k, v)
        keep = {k: v for k, v in flat.items() if any(w in k.lower() for w in ("plan", "request", "limit", "sport",
                                                                             "used", "remaining", "tier"))}
        out.append("account: " + ", ".join(f"{k}={v}" for k, v in list(keep.items())[:10]))
    except Exception as e:  # noqa: BLE001
        out.append(f"account: {e}")
    today = date.today()
    windows = windows or [(date(2026, 10, 21), date(2026, 10, 30)), (today - timedelta(days=9), today)]
    fixtures = []
    for a, b in windows:
        try:
            fl = _list(c.get("/fixtures", sportId=DARTS, **{"from": a.isoformat(), "to": b.isoformat()}))
        except Exception as e:  # noqa: BLE001
            out.append(f"fixtures {a}..{b}: {e}")
            continue
        fixtures += fl
        tours = Counter(str(f.get("tournamentName") or f.get("tournament") or "?") for f in fl)
        odds = sum(1 for f in fl if f.get("hasOdds"))
        out.append(f"\nfixtures {a}..{b}: {len(fl)} ({odds} with odds)")
        for t, n in tours.most_common(25):
            out.append(f"  {n:>5}  {t}")
    pc = [f for f in fixtures if "players championship" in str(f.get("tournamentName") or "").lower()
          and str(f.get("statusName") or "").lower().startswith("finish")]
    any_done = pc or [f for f in fixtures if str(f.get("statusName") or "").lower().startswith("finish")]
    out.append(f"\nPlayers Championship fixtures found: "
               f"{sum(1 for f in fixtures if 'players championship' in str(f.get('tournamentName') or '').lower())}")
    if not any_done:
        return "\n".join(out + ["no finished fixture to look at"])
    fx = any_done[0]
    out.append(f"\nprice history for one finished match: {fx.get('participant1Name')} v {fx.get('participant2Name')} "
               f"({fx.get('tournamentName')}, {fx.get('startTime')})")
    try:
        h = c.get("/historical-odds", gap=5.2, fixtureId=fx.get("fixtureId"), bookmakers=BOOKS)
    except Exception as e:  # noqa: BLE001
        return "\n".join(out + [f"  historical-odds: {e}"])
    books = (h or {}).get("bookmakers") or {}
    if not books:
        out.append("  no bookmaker history returned")
    for bk, data in books.items():
        mk = (data or {}).get("markets") or {}
        out.append(f"  {bk}: {len(mk)} markets ({', '.join(sorted(mk)[:12])}{' ...' if len(mk) > 12 else ''})")
        win = mk.get("191", {}).get("outcomes", {})
        for oc, od in win.items():
            snaps = []
            for pl in (od.get("players") or {}).values():
                snaps += pl if isinstance(pl, list) else [pl]
            snaps = [s for s in snaps if isinstance(s, dict) and s.get("price")]
            snaps.sort(key=lambda s: str(s.get("createdAt")))
            if snaps:
                out.append(f"    winner outcome {oc}: {len(snaps)} prices · first {snaps[0].get('price')} "
                           f"({str(snaps[0].get('createdAt'))[:16]}) · last {snaps[-1].get('price')} "
                           f"({str(snaps[-1].get('createdAt'))[:16]})")
    return "\n".join(out)
