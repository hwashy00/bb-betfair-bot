"""Harry 28 Dec: 'can we go through all the rules at night before prices?' He wants one simple rule he can bet the night before.

Rules C to K as they run live (livetest.py), but with the best MAIN bookie's price at 6pm the night before in place of Betfair's 30 minutes before the off, against
Betfair SP. A and B need money that comes on the day, so they can't be done. The jumps season only, GB and Ireland together, every runner priced by the bookies.
Each rule keeps its own tracks, race types and price limits (3/1-20/1, 3/1-8/1, 8/1-20/1 or up to 20/1). One pass through every result in date order, so a race only
ever sees what came before its day. Small differences: C goes by the race type on file, not the Betfair name; I uses standards from earlier years, as its backtest did.

JUDGED one rule at a time, written down before running, on 2025: worth over 0 against SP by more than the give or take on BOTH halves of the tracks, 100+ on each.
Nine go at once, so one can get through by luck: only a rule that passes is opened on 2026, once each (BB_FINAL=1 with --only=K). Rule K's 2026 has been seen at SP, not
at this price."""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import date, timedelta

import numpy as np

from . import bspguess, livecheck, ownsp, steam
from .backed import halves
from .bspguess import CAP, MAXP, MIN_N
from .courses import _clean, group
from .factors import code
from .livetest import GALLOP, RULE_NAMES, SHARP, STIFF, fitness_pattern, norm, rule_h_pick, rule_i_pick, rule_j_pick
from .market2h import give_take
from .missed import BANDS, figures
from .rules import NOVICE_TYPES, _band, going_group

RULES = "CDEFGHIJK"
STY = {"F": 1, "P": 2, "M": 3, "H": 4}


def _back(day: str, n: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=n)).isoformat()


def picks(info: dict, px: dict, st: dict, day: str, figs: dict) -> dict:
    """{rule: [horses]} for one race. px {horse: price}; st = what was known before `day` (see walk)."""
    hs, c, crs, kind = list(px), info["code"], info["course"], group(info["course"], "Hurdle")
    novice = not info["hcap"] and info["rtype"] in NOVICE_TYPES
    out: dict = {k: [] for k in RULES}
    has = {h: p for h, p in px.items() if p}
    ok = lambda h, lo, hi: h in has and lo <= has[h] <= hi  # noqa: E731
    if crs in STIFF and not info["hcap"] and info["rtype"] in ("novices'", "maiden", "beginners'"):
        out["C"] = [h for h in hs if ok(h, 4, 21) and h in st["placed"]]
    key, score, flat = (c, _band(info["dist"] or 0.0), going_group(info["going"])), {}, {}
    for h in hs:
        s = st["sire"].get(h)
        a, f = st["agg"].get((s,) + key), st["flat"].get(s)
        if s and a and a[0] >= 20:
            score[h] = (a[1] + 1) / (a[2] + 1)
        if s and f and f[0] >= 20:
            flat[h] = f[1] / f[0]
    rows = [h for h in score if h in has]
    if crs in STIFF and len(rows) >= 4:
        ped = {h: k for k, h in enumerate(sorted(rows, key=lambda h: -score[h]))}
        mkt = {h: k for k, h in enumerate(sorted(rows, key=lambda h: has[h]))}
        out["D"] = [h for h in rows if ok(h, 4, 21) and mkt[h] - ped[h] >= 3]
    if c == "H" and novice and len(hs) >= 4:
        if score:
            top = max(reversed(list(score)), key=score.get)      # two by the same sire: the later one, as live
            if crs in STIFF and ok(top, 4, 21):
                out["E"] = [top]
            if crs in GALLOP and ok(top, 4, 9):
                out["F"] = [top]
        if crs in SHARP:
            out["G"] = [h for h in hs if flat.get(h, 0) >= 0.5 and ok(h, 4, 9)]
    who, since = {h: h for h in hs}, _back(day, 730)
    sty = {}
    for h in hs:
        v = [s for d, s in st["style"].get(h, ()) if d >= since]
        if len(v) >= 2:
            sty[norm(h)] = (v.count(1), sum(v) / len(v), len(v))
    if kind == "sharp":
        out["H"] = [h for h, _p in rule_h_pick(who, px, sty)]
    dnf = {norm(h): any(x[0] is None for x in list(st["jumps"].get(h, ()))[-2:] if x[5] >= _back(day, 1095)) for h in hs}
    out["J"] = [r[0] for r in rule_j_pick(who, px, sty, dnf)]
    if info["dist"] and kind != "?":
        year = _back(day, 365)
        race = dict(ids={norm(h): h for h in hs}, g=kind, dist=info["dist"], sty={},
                    figs={h: [(f, k, False, 0) for d, f, k, _s in [x for x in figs.get(h, ()) if year <= x[0] < day][-5:]] for h in hs})
        out["I"] = [r[0] for r in rule_i_pick(who, px, race) if st["last"].get(r[0]) != 1]
    if info["hcap"]:
        for h in hs:
            f = fitness_pattern([x for x in reversed(st["jumps"].get(h, ())) if x[5] >= _back(day, 1500)])
            if f and f[0] == crs and h in has and 1 < has[h] <= MAXP:
                out["K"].append(h)
    return out


def walk(db, races: dict, figs: dict) -> dict:
    """{(race, horse): set of rules}. races {race_id: {horse: price}}. Every result since 2000, day by day; a day's races are looked at before its results go in."""
    want = {h for px in races.values() for h in px}
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire"))
    st = dict(sire=sire, agg={}, flat={}, placed=set(), last={}, style=defaultdict(lambda: deque(maxlen=6)), jumps=defaultdict(lambda: deque(maxlen=5)))
    info = {}
    for rid, d, typ, hc, going, dist, crs, rt in db.execute("SELECT race_id, date, type, hcap, going, dist, course, rtype FROM races2"):
        if rid in races:
            info[rid] = dict(day=str(d)[:10], code=code(str(typ or "")), hcap=hc == 1, going=going, dist=dist, course=_clean(str(crs or "")), rtype=str(rt or ""))
    by = defaultdict(list)
    for rid, i in info.items():
        by[i["day"]].append(rid)
    todo, out, at = sorted(by), {}, 0

    def look(upto):
        nonlocal at
        while at < len(todo) and (upto is None or todo[at] <= upto):
            for rid in by[todo[at]]:
                for k, hs in picks(info[rid], races[rid], st, todo[at], figs).items():
                    for h in hs:
                        out.setdefault((rid, h), set()).add(k)
            at += 1

    def add(day, typ, dist, going, crs, fld, rows):
        c, jumps = code(typ), False
        key = (c, _band(dist or 0.0), going_group(going)) if c in ("H", "C", "B") else None
        jumps, crs = c in ("H", "C"), _clean(crs)
        for h, pos, nf, ovr, sp, style in rows:
            s = sire.get(h) if day >= "2014-06-01" else None
            if s:
                f = st["flat"].setdefault(s, [0, 0])
                f[0] += 1
                f[1] += c == "F"
                if key and len(rows) >= 2:
                    a = st["agg"].setdefault((s,) + key, [0, 0, 0.0])
                    a[0] += 1
                    a[1] += pos == 1 and not nf
                    a[2] += 1 / len(rows)
            if h not in want:
                continue
            st["last"][h] = pos
            if crs in STIFF and pos in (1, 2, 3) and not nf:
                st["placed"].add(h)
            if style in STY:
                st["style"][h].append((day, STY[style]))
            if jumps:
                st["jumps"][h].append((None if (nf or pos is None) else int(pos), ovr, sp, crs, fld, day))
    cur, head, rows, seen = None, None, [], ""
    for rid, d, typ, dist, going, crs, fld, h, pos, nf, ovr, sp, style in db.execute(
            "SELECT ra.race_id, ra.date, ra.type, ra.dist, ra.going, ra.course, ra.field, ru.horse_id, ru.pos, ru.nf, ru.ovr, ru.sp, ru.style FROM runs ru"
            " JOIN races2 ra USING(race_id) WHERE ru.horse_id IS NOT NULL ORDER BY ra.date, ra.off, ra.race_id"):
        if rid != cur:
            if rows:
                add(*head, rows)
            day = str(d)[:10]
            if day != seen:
                look(day)
                seen = day
            cur, rows, head = rid, [], (day, str(typ or ""), dist, going, str(crs or ""), fld)
        rows.append((h, pos, nf, ovr, sp, style))
    look(None)
    return out


def report(b: dict, got: dict, what: str, only: str = "") -> str:
    p, sp, race, held = b["main"], b["bsp"], b["race"], halves(b["course"])
    v, ok = np.minimum(p / sp, CAP) - 1, (p > 1) & (p <= MAXP)
    band, like = np.digitize(p, BANDS), np.zeros(len(p))
    for kind in {(a, b_) for a, b_ in zip(b["region"], b["hcap"])}:
        for k in set(band[ok]):
            m = ok & (b["region"] == kind[0]) & (b["hcap"] == kind[1]) & (band == k)
            if m.any():
                like[m] = v[m] - v[m].mean()

    def row(lab, m):
        if m.sum() < 10:
            return f"{lab}\n  only {int(m.sum())} bets"
        h = lambda q: f"{v[q].mean():+.1%} ±{give_take(v[q], race[q]):.1%} (n{int(q.sum())})" if q.sum() >= 10 else f"n{int(q.sum())}"  # noqa: E731
        return (f"{lab}\n  {int(m.sum())} bets · worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}) · test {h(m & ~held)} · held-back {h(m & held)}"
                f"\n  went off shorter {(sp[m] < p[m]).mean():.0%} · v same-priced horses {like[m].mean():+.1%} (give or take {give_take(like[m], race[m]):.1%})"
                f" · {int(b['won'][m].sum())} won v {(1 / sp[m]).sum():.1f} expected")
    keys = [got.get(k, set()) for k in zip(race, b["horse"])]
    out = [f"THE RULES AT THE MAIN BOOKIES' 6PM PRICE, THE NIGHT BEFORE · {what} · {len(set(race))} races", "", row("EVERY HORSE, 20/1 or shorter", ok)]
    verdict = []
    for k in only or RULES:
        m = ok & np.array([k in s for s in keys], bool)
        out += ["", row(f"RULE {k} · {RULE_NAMES[k]}", m)]
        t, h = m & ~held, m & held
        r = "TOO FEW" if min(t.sum(), h.sum()) < MIN_N else "PASSED" if all(v[q].mean() > give_take(v[q], race[q]) for q in (t, h)) else "FAILED"
        verdict.append(f"  {k}: {r}")
    return "\n".join(out + ["", "JUDGED: better than SP by more than the give or take on both halves, 100+ on each", *verdict])


def run(hist, base, only: str = "") -> str:
    from .rules import race_time_flags
    only = "".join(k for k in RULES if k in only.upper())
    if steam.FINAL and not only:
        return "2026 is only opened for a rule that has passed 2025: add --only=K (or whichever passed)."
    path, year = str(base / "history.sqlite"), 2026 if steam.FINAL else 2025
    parts = []
    for hc in (1, 0):
        for region in ("GB", "IRE"):
            print(f"  the bookies' prices, {region} {'handicaps' if hc else 'non-handicaps'}", flush=True)
            b = bspguess.load(path, base, year, hcap=hc, region=region)[0]
            n = len(b["bsp"])
            parts.append(dict(race=b["race"], horse=b["horse"], course=b["course"], bsp=b["bsp"], won=b["won"], region=np.full(n, region, object), hcap=np.full(n, hc),
                              main=np.array([max(livecheck.main_only(q).values(), default=0.0) for q in b["now"]], float)))
    b = {k: np.concatenate([x[k] for x in parts]) for k in parts[0]}
    if not len(b["bsp"]):
        return "No night-before prices found."
    figs = {}
    if "I" in (only or RULES):
        print("  every past run's time figure", flush=True)
        figs = figures(race_time_flags(hist.db, tracks=None, source="careers", walk=True), {})
    races = defaultdict(dict)
    for r, h, p in zip(b["race"], b["horse"], b["main"]):
        races[r][h] = float(p) if p > 1 else None
    print("  every result in date order", flush=True)
    txt = report(b, walk(hist.db, races, figs), f"{year} season, GB and Ireland", only)
    return ("\n".join(ownsp.opened(path, f"--nightrules {k}") for k in only) + "\n" if steam.FINAL else "") + txt
