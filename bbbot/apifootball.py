"""API-Football (api-sports.io) - player match stats (shots, shots on target, fouls, cards, minutes) for player props.

Key: APIFOOTBALL_KEY in /opt/bbbot/.env (from the api-football.com dashboard, header x-apisports-key).
probe(): ~10 requests - plan + usage, which Premier League seasons API-Football says have player stats, and one real
match from a few seasons to see the shots / shots on target are really there."""
from __future__ import annotations

import os
import time

import requests

BASE = "https://v3.football.api-sports.io"
PL = 39


class ApiFootball:
    def __init__(self, key: str | None = None):
        self.key = (key or os.getenv("APIFOOTBALL_KEY", "")).strip()
        if not self.key:
            raise RuntimeError("APIFOOTBALL_KEY missing from /opt/bbbot/.env")
        self.s = requests.Session()
        self.s.headers["x-apisports-key"] = self.key
        self.used = 0

    def get(self, path: str, **params) -> dict:
        r = self.s.get(f"{BASE}/{path}", params=params, timeout=30)
        self.used += 1
        r.raise_for_status()
        j = r.json()
        time.sleep(6.5)  # free plan: 10 requests a minute
        return j


def _errors(j) -> str:
    e = j.get("errors")
    if not e:
        return ""
    return "; ".join(f"{k}: {v}" for k, v in e.items()) if isinstance(e, dict) else str(e)


class _Out(list):
    """A list of lines that also prints each line as it is added (live progress)."""
    def __init__(self, live):
        super().__init__()
        self.live = live

    def append(self, x):
        super().append(x)
        if self.live:
            print(x, flush=True)


def probe(api: ApiFootball, seasons=(2016, 2019, 2022, 2024, 2025), live: bool = False) -> str:
    out = _Out(live)
    out.append("API-FOOTBALL CHECK (player shots for player props) - about 7 seconds between requests")
    st = api.get("status")
    resp = st.get("response") or {}
    if isinstance(resp, dict) and resp:
        sub = resp.get("subscription") or {}
        req = resp.get("requests") or {}
        out.append(f"plan: {sub.get('plan')} · active {sub.get('active')} · ends {sub.get('end')} · "
                   f"requests today {req.get('current')}/{req.get('limit_day')}")
    elif _errors(st):
        out.append(f"status: {_errors(st)}")
        return "\n".join(out)
    lg = api.get("leagues", id=PL)
    rows = (lg.get("response") or [{}])[0].get("seasons") or [] if lg.get("response") else []
    if _errors(lg):
        out.append(f"leagues: {_errors(lg)}")
    out.append("Premier League seasons API-Football lists (fixture stats / PLAYER stats):")
    cov = []
    for s in rows:
        c = (s.get("coverage") or {}).get("fixtures") or {}
        cov.append(f"{s.get('year')}: {'Y' if c.get('statistics_fixtures') else '-'}/"
                   f"{'Y' if c.get('statistics_players') else '-'}")
    for i in range(0, len(cov), 6):
        out.append("   " + " · ".join(cov[i:i + 6]))
    out.append("One real match per season (first finished match found):")
    for y in seasons:
        if live:
            print(f"   ...checking {y}", flush=True)
        fx = api.get("fixtures", league=PL, season=y)
        err = _errors(fx)
        if err:
            out.append(f"   {y}: {err}")
            continue
        done = [f for f in fx.get("response") or [] if (f.get("fixture") or {}).get("status", {}).get("short") == "FT"]
        if not done:
            out.append(f"   {y}: no finished matches returned")
            continue
        f = done[len(done) // 2]
        fid = f["fixture"]["id"]
        name = f"{f['teams']['home']['name']} v {f['teams']['away']['name']} {f['fixture']['date'][:10]}"
        pl = api.get("fixtures/players", fixture=fid)
        err = _errors(pl)
        if err:
            out.append(f"   {y}: {name}: {err}")
            continue
        players, with_shots, sot_total = 0, 0, 0
        best = []
        for team in pl.get("response") or []:
            for p in team.get("players") or []:
                st_ = (p.get("statistics") or [{}])[0]
                mins = (st_.get("games") or {}).get("minutes")
                if not mins:
                    continue
                players += 1
                sh = st_.get("shots") or {}
                tot, on = sh.get("total"), sh.get("on")
                if tot is not None:
                    with_shots += 1
                    sot_total += on or 0
                    best.append((tot or 0, on or 0, p["player"]["name"]))
        best.sort(reverse=True)
        top = ", ".join(f"{n} {t}/{o}" for t, o, n in best[:3])
        out.append(f"   {y}: {name} · {players} played · {with_shots} had a shot · "
                   f"{sot_total} on target · top: {top or '-'}")
    out.append(f"({api.used} requests used)")
    return "\n".join(out)
