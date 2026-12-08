"""Live forward test of Harry's core angle: every morning list today's NH runners that fit it, log them,
and score the logged ones against BSP once results are in. Test mode - nothing is bet."""
from __future__ import annotations

from datetime import date, datetime, timezone

from .factors import factors_for
from .history import _f, stats
from .tissue import _prev_runs, _target

CORE = "CORE: on win mark, poor lately, conditions ok"


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS corepicks (day TEXT, race_id TEXT, horse_id TEXT, horse TEXT,"
               " race TEXT, band TEXT, PRIMARY KEY (day, horse_id))")
    db.commit()


def todays(hist, api) -> list[dict]:
    picks = []
    for rc in api.racecards():
        if str(rc.get("region", "")).upper() not in ("GB", "IRE"):
            continue
        if not any(x in str(rc.get("type", "")).lower() for x in ("hurdle", "chase")):
            continue
        runners = rc.get("runners") or []
        wts = [w for w in (_f(r.get("lbs")) for r in runners) if w]
        for rn in runners:
            if not rn.get("horse_id"):
                continue
            t = _target(rc, rn, len(runners), wts)
            t["race_id"] = rc.get("race_id")
            f = factors_for(hist.db, t, _prev_runs(hist.db, t["horse_id"], t["date"]))
            if f.get(CORE) == "yes":
                try:
                    from zoneinfo import ZoneInfo
                    off = datetime.fromisoformat(str(rc.get("off_dt"))).astimezone(ZoneInfo("Europe/London"))
                    when = off.strftime("%H:%M")
                except (TypeError, ValueError):
                    when = str(rc.get("off_time") or "")
                picks.append({"race_id": rc.get("race_id"), "horse_id": t["horse_id"], "horse": rn.get("horse"),
                              "race": f"{rc.get('course')} {when}", "band": f.get("CORE yes × class", "?"),
                              "mark": f.get("mark vs last win", "")})
    picks.sort(key=lambda p: p["race"])
    return picks


def log(hist, picks) -> None:
    _ensure(hist.db)
    day = date.today().isoformat()
    for p in picks:
        hist.db.execute("INSERT OR REPLACE INTO corepicks VALUES (?,?,?,?,?,?)",
                        (day, p["race_id"], p["horse_id"], p["horse"], p["race"], p["band"]))
    hist.db.commit()


def text(picks) -> str:
    if not picks:
        return "🎯 Core angle: no qualifiers today"
    star = {"Class 4": "⭐", "Ireland": "⭐"}
    lines = [f"🎯 Core angle today ({len(picks)}) – back near its winning mark after poor runs. "
             "⭐ = Class 4 / Ireland (strongest). TEST: tracked vs BSP, not a bet."]
    for p in picks:
        lines.append(f"{star.get(p['band'], '•')} {p['race']} · {p['horse']} ({p['band']}, {p['mark']})")
    return "\n".join(lines)


def report(hist) -> str:
    _ensure(hist.db)
    res = {}
    for day, rc in hist.races():
        for rn in rc.get("runners") or []:
            res[(rc.get("race_id"), rn.get("horse_id"))] = (_f(rn.get("bsp")),
                                                           str(rn.get("position") or "").strip() == "1")
    rows = []
    for rid, hid, band in hist.db.execute("SELECT race_id, horse_id, band FROM corepicks"):
        bsp, won = res.get((rid, hid), (None, False))
        if bsp:
            rows.append({"bsp": bsp, "won": won, "band": band})
    if not rows:
        return "🎯 Core forward test: nothing settled yet"
    s = stats(rows)
    out = [f"🎯 Core forward test: {s['n']} settled · {s['w']} won · A/E {s['ae']:.2f} · BSP ROI {s['roi']:+.1%}"]
    for band in ("Class 4", "Ireland", "Class 1-3", "Class 5-7"):
        g = [r for r in rows if r["band"] == band]
        if g:
            st = stats(g)
            out.append(f"  {band}: n{st['n']} A/E {st['ae']:.2f} ROI {st['roi']:+.1%}")
    return "\n".join(out)
