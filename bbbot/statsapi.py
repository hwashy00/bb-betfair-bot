"""TheStatsAPI (api.thestatsapi.com) - per-match stats incl. xG, npxG, big chances, possession, corners, cards.

Key: STATSAPI_KEY in /opt/bbbot/.env. The trial has a small fixed request quota and 10% of the per-minute rate,
so `statsprobe` spends ~10 requests to show: quota left, which of our leagues have xG, how far back seasons go,
how many matches a season has, and one sample stats response. Decide on a download from that."""
from __future__ import annotations

import os
import time

BASE = "https://api.thestatsapi.com/api"
# our football-data division -> (country_code, name fragment)
TARGETS = {"E0": ("GB-ENG", "Premier League"), "SP1": ("ES", "LaLiga"), "D1": ("DE", "Bundesliga"),
           "I1": ("IT", "Serie A"), "F1": ("FR", "Ligue 1"), "E1": ("GB-ENG", "Championship")}


class Client:
    def __init__(self, key: str | None = None, session=None):
        import requests
        self.key = key or os.getenv("STATSAPI_KEY", "").strip()
        self.s = session or requests.Session()
        self.quota = {}
        self.calls = 0

    def get(self, path: str, **params):
        if not self.key:
            raise RuntimeError("STATSAPI_KEY missing from /opt/bbbot/.env")
        for attempt in range(4):
            r = self.s.get(BASE + path, params={k: v for k, v in params.items() if v is not None},
                           headers={"Authorization": f"Bearer {self.key}"}, timeout=30)
            self.calls += 1
            for h in ("X-RateLimit-Limit", "X-RateLimit-Remaining", "X-Monthly-Quota-Limit",
                      "X-Monthly-Quota-Remaining", "X-Monthly-Quota-Reset"):
                if h in r.headers:
                    self.quota[h] = r.headers[h]
            if r.status_code == 429:
                body = r.text[:200]
                if "USAGE_LIMIT" in body:
                    raise RuntimeError("monthly / trial request quota used up")
                time.sleep(min(float(r.headers.get("Retry-After", 10)), 65))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"{r.status_code} {path}: {r.text[:160]}")
            if self.quota.get("X-RateLimit-Remaining") == "0":
                time.sleep(max(int(r.headers.get("X-RateLimit-Reset", time.time() + 5)) - time.time(), 1))
            return r.json()
        raise RuntimeError(f"rate limited repeatedly on {path}")


def find_competitions(c: Client) -> dict:
    """div -> competition dict (id, name, xg_available) using one request per country."""
    out, cache = {}, {}
    for div, (cc, frag) in TARGETS.items():
        if cc not in cache:
            cache[cc] = c.get("/football/competitions", country_code=cc, type="league", per_page=100).get("data", [])
        hits = [comp for comp in cache[cc] if frag.lower() in (comp.get("name") or "").lower()]
        if hits:
            out[div] = min(hits, key=lambda x: (x.get("name", "").lower() != frag.lower(), len(x.get("name", ""))))
    return out


def probe(c: Client) -> str:
    lines = ["📊 THESTATSAPI PROBE"]
    try:
        comps = find_competitions(c)
    except Exception as e:  # noqa: BLE001
        return "\n".join(lines + [f"failed: {e}"])
    for div, comp in comps.items():
        lines.append(f" {div:4} {comp.get('name')} ({comp.get('id')}) xG={comp.get('xg_available')} "
                     f"team stats={comp.get('has_team_stats')} odds={comp.get('odds_available')}")
    missing = [d for d in TARGETS if d not in comps]
    if missing:
        lines.append(f" not found: {', '.join(missing)}")
    epl = comps.get("E0")
    if epl:
        seasons = c.get(f"/football/competitions/{epl['id']}/seasons").get("data", [])
        yrs = [s.get("start_year") for s in seasons if s.get("start_year")]
        lines.append(f"Premier League seasons: {len(seasons)} ({min(yrs) if yrs else '?'}–{max(yrs) if yrs else '?'})")
        # check xG flags on an old season and a recent one
        for s in [x for x in seasons if x.get("start_year") in (2016, 2019, 2024)][:3]:
            m = c.get("/football/matches", competition_id=epl["id"], season_id=s["id"], status="finished",
                      per_page=100, sort="utc_date")
            data = m.get("data", [])
            xg_share = sum(bool(x.get("xg_available")) for x in data) / len(data) if data else 0
            lines.append(f"  {s.get('name')}: {m.get('meta', {}).get('total')} finished matches · "
                         f"xG flagged on {xg_share:.0%} of the first {len(data)} · quality {data[0].get('xg_quality') if data else '-'}")
            if s.get("start_year") == 2016 and data:
                st = c.get(f"/football/matches/{data[0]['id']}/stats")
                ov = (st.get("data") or {}).get("overview") or {}
                xg = (ov.get("expected_goals") or {}).get("all")
                lines.append(f"  sample {data[0]['home_team']['name']} v {data[0]['away_team']['name']}: xG {xg} · "
                             f"detailed stats {st.get('meta', {}).get('detailed_stats')}")
    q = c.quota
    lines += [f"Requests used by this probe: {c.calls}",
              f"Quota left: {q.get('X-Monthly-Quota-Remaining', '?')} of {q.get('X-Monthly-Quota-Limit', '?')} "
              f"(resets {time.strftime('%d %b %H:%M', time.gmtime(int(q['X-Monthly-Quota-Reset'])))})"
              if q.get("X-Monthly-Quota-Reset", "").isdigit() else
              f"Quota left: {q.get('X-Monthly-Quota-Remaining', '?')} of {q.get('X-Monthly-Quota-Limit', '?')}",
              f"Per-minute limit: {q.get('X-RateLimit-Limit', '?')}",
              "Full history = 1 request per match (~380 per Premier League season)."]
    return "\n".join(lines)


WANT = ("match_corners", "total_cards", "total_goals", "match_odds", "asian_handicap", "btts", "team_total_goals")


def _markets(obj, found=None, path=""):
    """Walk an odds response; collect {market: {bookmaker: [sample entries]}} without knowing the exact shape."""
    found = {} if found is None else found
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in WANT or (isinstance(k, str) and k.endswith(("corners", "cards"))):
                bucket = found.setdefault(k, {})
                items = v if isinstance(v, list) else [v]
                for it in items:
                    if isinstance(it, dict):
                        bm = it.get("bookmaker") or it.get("bookmaker_slug") or it.get("book") or path or "?"
                        if isinstance(bm, dict):
                            bm = bm.get("slug") or bm.get("name")
                        bucket.setdefault(str(bm), []).append(it)
            elif isinstance(v, (dict, list)):
                nxt = obj.get("slug") or obj.get("bookmaker") or path
                _markets(v, found, nxt if isinstance(nxt, str) else path)
    elif isinstance(obj, list):
        for it in obj:
            _markets(it, found, path)
    return found


def _entry(e) -> str:
    keys = ("line", "name", "selection", "label", "opening", "last_seen", "price", "odds")
    return " ".join(f"{k}={e[k]}" for k in keys if k in e and not isinstance(e[k], (dict, list)))[:90]


def odds_probe(c: Client, raw_path: str = "/tmp/statsapi_odds_sample.json") -> str:
    """~20 requests: which odds markets / bookmakers exist on sample Premier League + Championship matches by season."""
    import json
    lines = ["📊 THESTATSAPI ODDS PROBE (corners / cards history)"]
    comps = find_competitions(c)
    saved = False
    for div in ("E0", "E1"):
        comp = comps.get(div)
        if not comp:
            continue
        seasons = c.get(f"/football/competitions/{comp['id']}/seasons").get("data", [])
        for s in [x for x in seasons if x.get("start_year") in (2016, 2019, 2022, 2024)]:
            ms = c.get("/football/matches", competition_id=comp["id"], season_id=s["id"], status="finished",
                       per_page=3, sort="utc_date").get("data", [])
            if not ms:
                continue
            m = ms[-1]
            od = None
            for path in (f"/v2/football/matches/{m['id']}/odds", f"/football/matches/{m['id']}/odds"):
                try:
                    od = c.get(path)
                    break
                except RuntimeError as e:
                    err = str(e)
            if od is None:
                lines.append(f" {comp['name']} {s.get('name')}: odds request failed ({err[:80]})")
                continue
            if not saved:
                with open(raw_path, "w") as fh:
                    json.dump(od, fh, indent=1)
                saved = True
            mk = _markets(od)
            lines.append(f" {comp['name']} {s.get('name')} · {m['home_team']['name']} v {m['away_team']['name']}"
                         f" · odds_available={m.get('odds_available')}")
            if not mk:
                lines.append(f"   no markets found · top-level keys: {list((od.get('data') or od).keys())[:10] if isinstance(od.get('data') or od, dict) else type(od.get('data'))}")
            for name in sorted(mk, key=lambda k: (k not in ("match_corners", "total_cards"), k)):
                books = mk[name]
                ex = next((e for es in books.values() for e in es), {})
                lines.append(f"   {name:16} {', '.join(sorted(books))[:70]} · e.g. {_entry(ex)}")
    lines += [f"Requests used: {c.calls} · quota left {c.quota.get('X-Monthly-Quota-Remaining', '?')}",
              f"Raw sample saved to {raw_path} (first odds response)"]
    return "\n".join(lines)
