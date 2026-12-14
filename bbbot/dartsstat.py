"""Statorium darts API (paid, PDC Basic) - step 0: probe what the key gives us. Read-only, nothing stored.

Key: STATORIUM_KEY in /opt/bbbot/.env (hidden input; never printed - masked in every message).
API (docs: statorium.com/darts-api-documentation): https://darts.statorium.com/api/v1/
  leagues/?apikey=            all leagues
  leagues/{id}/?apikey=       one league + its seasons (seasonID, seasonName)
  matches/?season_id=&apikey= matches of a season
  matches/{id}/?apikey=       one match (score.sets[].legs[].throws[] = visits; statistic[] = 180s, checkouts...)
The probe is defensive: field names are taken from the docs, but it prints what it actually sees."""
from __future__ import annotations

import os
import time

BASE = "https://darts.statorium.com/api/v1/"
PAUSE = 1.0
WANT = ("players championship", "european tour", "darts open", "darts trophy", "grand prix", "world championship",
        "premier league", "modus", "uk open", "matchplay", "grand slam", "masters")


def key() -> str:
    return os.environ.get("STATORIUM_KEY", "").strip()


def _mask(text: str) -> str:
    k = key()
    return text.replace(k, "***") if k else text


def get(path: str, getter=None, **params):
    """GET BASE+path with the key; returns parsed JSON. Errors are masked (the key is never shown)."""
    if getter is None:
        import requests

        def getter(url, params):
            r = requests.get(url, params=params, timeout=40, headers={"User-Agent": "bbbot-darts"})
            r.raise_for_status()
            return r.json()
    try:
        return getter(BASE + path, dict(params, apikey=key()))
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(_mask(str(e))[:200]) from None


def _dicts(obj, need: str) -> list[dict]:
    """Every dict (anywhere in obj) that has the key `need` - copes with whatever wrapping the API uses."""
    out = []
    if isinstance(obj, dict):
        if need in obj:
            out.append(obj)
        for v in obj.values():
            out += _dicts(v, need)
    elif isinstance(obj, list):
        for v in obj:
            out += _dicts(v, need)
    return out


def _name(d: dict, *keys) -> str:
    for k in keys:
        if d.get(k):
            return str(d[k])
    return ""


def match_summary(m: dict) -> list[str]:
    """What one match record holds: players, score, stats fields, legs/visits."""
    h, a = m.get("homeParticipant") or {}, m.get("awayParticipant") or {}
    out = [f"    {m.get('matchDate', '?')} {_name(h, 'participantName')} {h.get('score', '?')}-"
           f"{a.get('score', '?')} {_name(a, 'participantName')}  (matchID {m.get('matchID', '?')})"]
    stats = m.get("statistic") or []
    if stats:
        out.append("      stats: " + ", ".join(f"{s.get('fieldName')} {s.get('homeValue')}/{s.get('awayValue')}"
                                               for s in stats[:12]))
    else:
        out.append("      stats: none in this record")
    sets = ((m.get("score") or {}).get("sets")) or []
    legs = [lg for st in sets for lg in (st.get("legs") or [])]
    visits = [t for lg in legs for t in (lg.get("throws") or [])]
    out.append(f"      legs {len(legs)} · visits {len(visits)}"
               + (f" · first leg starts with {'home' if (legs[0].get('throws') or [{}])[0].get('isHome') in (1, '1') else 'away'}"
                  if legs and legs[0].get("throws") else ""))
    return out


def probe(getter=None, sleep=time.sleep) -> str:
    if not key():
        return "No STATORIUM_KEY in /opt/bbbot/.env yet - add it with the hidden-input command, then restart."
    out = ["STATORIUM DARTS API PROBE (key masked)"]
    try:
        raw = get("leagues/", getter)
    except RuntimeError as e:
        return "\n".join(out + [f"leagues: ERROR {e}"])
    leagues = _dicts(raw, "leagueID") or _dicts(raw, "id")
    out.append(f"leagues available: {len(leagues)}")
    if not leagues:
        import json
        out.append("raw answer (first 1500 characters, key masked):")
        out.append(_mask(json.dumps(raw)[:1500]))
        return "\n".join(out)
    wanted = [lg for lg in leagues if any(w in _name(lg, "leagueName", "name").lower() for w in WANT)]
    for lg in wanted[:40]:
        out.append(f"  {lg.get('leagueID'):>5}  {_name(lg, 'leagueName', 'name')}")
    others = [_name(lg, "leagueName", "name") for lg in leagues if lg not in wanted]
    if others:
        out.append("  other leagues: " + ", ".join(others[:30]) + (" ..." if len(others) > 30 else ""))

    # seasons of the most useful leagues: Players Championship first
    order = sorted(wanted, key=lambda lg: (0 if "players championship" in _name(lg, "leagueName", "name").lower()
                                           else 1 if "european" in _name(lg, "leagueName", "name").lower() else 2))
    sample_season = None
    for lg in order[:6]:
        sleep(PAUSE)
        try:
            seasons = _dicts(get(f"leagues/{lg['leagueID']}/", getter), "seasonID")
        except RuntimeError as e:
            out.append(f"  {_name(lg, 'leagueName', 'name')}: seasons ERROR {e}")
            continue
        names = sorted(_name(s, "seasonName", "name") for s in seasons)
        out.append(f"  {_name(lg, 'leagueName', 'name')}: {len(seasons)} seasons"
                   + (f", {names[0]} .. {names[-1]}" if names else ""))
        if sample_season is None and seasons:
            done = [s for s in seasons if _name(s, "seasonName", "name") < "2026-12"]
            pick = sorted(done or seasons, key=lambda s: _name(s, "seasonName", "name"))[-1]
            sample_season = (lg, pick)

    if sample_season:
        lg, s = sample_season
        sleep(PAUSE)
        out.append(f"\nSAMPLE: {_name(lg, 'leagueName', 'name')} season {_name(s, 'seasonName', 'name')} "
                   f"(seasonID {s.get('seasonID')})")
        try:
            ms = _dicts(get("matches/", getter, season_id=s["seasonID"]), "matchID")
        except RuntimeError as e:
            return "\n".join(out + [f"  matches: ERROR {e}"])
        out.append(f"  matches in the season: {len(ms)}")
        played = [m for m in ms if str((m.get("matchStatus") or {}).get("statusID")) in ("1", "2", "3")] or ms
        for m in played[:2]:
            out += match_summary(m)
            if not m.get("statistic") and m.get("matchID"):
                sleep(PAUSE)
                try:
                    full = _dicts(get(f"matches/{m['matchID']}/", getter), "matchID")
                    if full:
                        out.append("    full match record:")
                        out += match_summary(full[0])
                except RuntimeError as e:
                    out.append(f"    match detail ERROR {e}")
    return "\n".join(out)
