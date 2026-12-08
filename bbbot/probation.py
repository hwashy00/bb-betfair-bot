"""Probation: live forward test of the angle miner's survivors on races it has never seen.

Each evening (nightly --tomorrow) tomorrow's GB/IRE jumps runners are checked against the miner's angles;
matches are logged with their first-show best bookie price, then settled against BSP when results are in.
Test mode - nothing is bet. An angle earns its place only by holding up here."""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

from .factors import code, factors_for
from .history import _f, stats
from .miner import _ctx
from .tissue import _prev_runs, _target


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS minerpicks (day TEXT, race_id TEXT, horse_id TEXT, horse TEXT, race TEXT,"
               " angle TEXT, price REAL, PRIMARY KEY (day, horse_id, angle))")
    db.commit()


def load_angles(base: Path) -> tuple[list[list[str]], str]:
    """Angles worth testing, plus a one-line reason. Nothing is tested if the miner found no more than luck."""
    f = base / "miner_angles.json"
    if not f.exists():
        return [], "no miner run yet"
    d = json.loads(f.read_text())
    out, notes = [], []
    for key, found, luck, label in (("angles", "found", "luck", "pairs"), ("triples", "found3", "luck3", "triples")):
        lk = d.get(luck) or []
        chance = sum(lk) / len(lk) if lk else 0.0
        if lk and d.get(found, 0) > chance + 2 * math.sqrt(max(chance, 1.0)):
            out += [a["tokens"] for a in d.get(key, [])[:40]]
            notes.append(f"{label} {d.get(found, 0)} vs ~{chance:.0f} luck")
        else:
            notes.append(f"{label}: no better than luck")
    if not out:
        return [], f"miner {d.get('date')}: nothing beat luck - nothing to test"
    return out, f"miner {d.get('date')} · " + " · ".join(notes)


def _tokens(f: dict) -> set[str]:
    return {f"{k} = {v}" for k, v in f.items() if v is not None}


def todays(hist, api, angles: list[list[str]], day: str) -> list[dict]:
    if not angles:
        return []
    cards = api.racecards("tomorrow") if day > date.today().isoformat() else api.racecards()
    out = []
    for rc in cards:
        if str(rc.get("region", "")).upper() not in ("GB", "IRE") or code(str(rc.get("type") or "")) not in "HCB":
            continue
        runners = rc.get("runners") or []
        wts = [w for w in (_f(r.get("lbs")) for r in runners) if w]
        for rn in runners:
            if not rn.get("horse_id"):
                continue
            best = max((x for x in (_f(o.get("decimal")) for o in rn.get("odds") or []) if x and x > 1), default=None)
            t = _target(rc, rn, len(runners), wts, day)
            t["race_id"] = rc.get("race_id")
            f = factors_for(hist.db, t, _prev_runs(hist.db, t["horse_id"], t["date"]))
            ctx = _ctx(t, best or 0.0, code(str(rc.get("type") or "")))
            if best is None:
                ctx.pop("price")  # angles that need a price can't be judged without one
            toks = _tokens({**f, **ctx})
            for a in angles:
                if set(a) <= toks:
                    out.append({"race_id": rc.get("race_id"), "horse_id": t["horse_id"], "horse": rn.get("horse"),
                                "race": f"{rc.get('course')} {str(rc.get('off_time') or '')}",
                                "angle": " + ".join(a), "price": best})
    return out


def log(hist, picks: list[dict], day: str) -> None:
    _ensure(hist.db)
    for p in picks:
        hist.db.execute("INSERT OR REPLACE INTO minerpicks VALUES (?,?,?,?,?,?,?)",
                        (day, p["race_id"], p["horse_id"], p["horse"], p["race"], p["angle"], p["price"]))
    hist.db.commit()


def text(picks: list[dict], when: str, why: str) -> str:
    if not picks:
        return f"⛏️ Miner probation {when}: no matches ({why})"
    horses: dict = {}
    for p in picks:
        horses.setdefault((p["race"], p["horse"], p["price"]), []).append(p["angle"])
    lines = [f"⛏️ Miner probation {when}: {len(horses)} horses match {len(picks)} angle hits ({why}). "
             "TEST only - logged at first-show price, settled vs BSP."]
    for (race, horse, price), angs in sorted(horses.items(), key=lambda kv: (-len(kv[1]), kv[0][0]))[:20]:
        pr = f"{price:.2f}" if price else "no price"
        lines.append(f"• {race} · {horse} · {pr} · {len(angs)} angle{'s' if len(angs) > 1 else ''}")
    return "\n".join(lines)


def report(hist) -> str:
    _ensure(hist.db)
    rows = list(hist.db.execute("SELECT day, race_id, horse_id, angle, price FROM minerpicks"))
    if not rows:
        return "⛏️ Miner probation: nothing logged yet"
    res = {}
    for _day, rc in hist.races():
        for rn in rc.get("runners") or []:
            res[(rc.get("race_id"), rn.get("horse_id"))] = (_f(rn.get("bsp")), str(rn.get("position") or "").strip() == "1")
    settled, by_angle, seen = [], {}, set()
    for day, rid, hid, angle, price in rows:
        bsp, won = res.get((rid, hid), (None, False))
        if not bsp:
            continue
        r = {"bsp": bsp, "won": won, "px": price}
        by_angle.setdefault(angle, []).append(r)
        if (day, hid) not in seen:  # a horse matching 3 angles is still one bet
            seen.add((day, hid))
            settled.append(r)
    if not settled:
        return f"⛏️ Miner probation: {len(rows)} logged, none settled yet"
    s = stats(settled)
    priced = [r for r in settled if r["px"]]
    roi_px = sum((r["px"] - 1) if r["won"] else -1 for r in priced) / len(priced) if priced else 0.0
    out = [f"⛏️ Miner probation: {s['n']} horses settled · {s['w']} won · A/E {s['ae']:.2f} · "
           f"ROI at BSP {s['roi']:+.1%} · at first-show price {roi_px:+.1%} ({len(priced)} priced)"]
    for angle, g in sorted(by_angle.items(), key=lambda kv: -len(kv[1]))[:12]:
        st = stats(g)
        out.append(f"  n{st['n']} A/E {st['ae']:.2f} ROI {st['roi']:+.0%} · {angle[:90]}")
    return "\n".join(out)
