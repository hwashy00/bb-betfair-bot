"""Harry's ONE-RULE tests (16 Dec 2026): no pricing model - one rule in plain words, the same honest report every time.
Bet at Betfair's price 30 min before the off (3/1-20/1), 2016-26, every GB/IRE race; ROI, ROI one tick worse,
winning years/months, 2025-26 on its own. Only results dated BEFORE the race count.

RULE 1 - HOT FORM WITH A TWIST:
  in the last year our horse finished AHEAD of a horse that WON ITS VERY NEXT RACE (not 4 runs later), and that
  win was at TODAY'S GRADE OR BETTER (Grade 1 < 2 < 3 < Listed < Class 1 < Class 2 ...) - and (Harry) at a SIMILAR
  TRACK to today's: same group of galloping / sharp / stiff (courses.py).
"""
from __future__ import annotations

import time
from datetime import date

import numpy as np

from .bftest import _norm
from .factors import code
from .formlines import level
from . import steam


def _career(db, horse_names: dict):
    """Every run (all codes, GB/IRE) per horse in date order + every race's finishers."""
    races: dict = {}
    seqs: dict = {}
    from .courses import group
    q = ("SELECT ra.race_id, ra.date, ra.cls, ra.grade, ra.region, ra.type, ra.hcap, ru.horse_id, ru.horse, ru.pos, ru.nf,"
         " ra.course"
         " FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= '2014-06-01' AND ru.horse_id IS NOT NULL"
         " ORDER BY ru.horse_id, ra.date, ra.off")
    ords: dict = {}
    for rid, d, cls, grade, region, typ, hcap, hid, horse, pos, nf, course in db.execute(q):
        d = d[:10]
        if d not in ords:
            ords[d] = date.fromisoformat(d).toordinal()
        if rid not in races:
            races[rid] = (ords[d], level(cls, grade, str(region or "").upper()), code(str(typ or "")), int(hcap or 0),
                          [], group(str(course or ""), str(typ or "")))
        p = pos if pos is not None and not nf else None
        races[rid][4].append((hid, p))
        seqs.setdefault(hid, []).append((ords[d], rid, p, d, horse_names.get(hid) or _norm(horse)))
    return races, seqs


def hot_form_twist(races, seqs, o) -> dict:
    """masks over steam.load() rows: v1 = Harry's rule, v2 = plain hot form (beat a next-time-out winner, any
    grade), v3 = beat a horse that won at today's grade or better within its next 3 runs."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    # for every run of every horse: its next run (date, won, level) and its wins within the next 3 runs
    nxt = {}
    for hid, sq in seqs.items():
        for i, (dd, rid, _p, _d, _nm) in enumerate(sq):
            after = sq[i + 1:i + 4]
            first = after[0] if after else None
            nxt[(rid, hid)] = ((first[0], first[2] == 1, races[first[1]][1], races[first[1]][5]) if first else None,
                               [(a[0], races[a[1]][1]) for a in after if a[2] == 1])
    v1 = np.zeros(n, bool)
    v2 = np.zeros(n, bool)
    v3 = np.zeros(n, bool)
    v4 = np.zeros(n, bool)  # Harry: ... AND that win was at a SIMILAR TRACK to today's (galloping / sharp / stiff)
    known = np.zeros(n, bool)
    for hid, sq in seqs.items():
        for j, (dj, rid_j, _pj, dstr, nm) in enumerate(sq):
            if dstr < "2016-01-01":
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            L = races[rid_j][1]
            G = races[rid_j][5]
            if L is None:
                continue
            known[i] = True
            k = j - 1
            while k >= 0 and sq[k][0] >= dj - 365:
                dk, rid_k, pk, _ds, _n = sq[k]
                k -= 1
                if pk is None:
                    continue
                for bh, bp in races[rid_k][4]:
                    if bh == hid or (bp is not None and bp <= pk):
                        continue  # only horses that finished BEHIND ours (or didn't finish)
                    nx = nxt.get((rid_k, bh))
                    if not nx:
                        continue
                    first, wins3 = nx
                    if first and first[0] < dj and first[1]:
                        v2[i] = True
                        if first[2] is not None and first[2] <= L:
                            v1[i] = True
                            if G != "?" and first[3] == G:
                                v4[i] = True
                    if any(wd < dj and wl is not None and wl <= L for wd, wl in wins3):
                        v3[i] = True
    return {"v1": v1, "v2": v2, "v3": v3, "v4": v4, "known": known}


def run(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    if not len(o["won"]):
        return "RULES: no Betfair 1-minute history"
    races, seqs = _career(hist.db, horse_names)
    m = hot_form_twist(races, seqs, o)
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21) & m["known"]
    kind = o["kind"].astype(str)
    out = [f"RULE 1 - HOT FORM WITH A TWIST · bet at the 30-min Betfair price, 3/1-20/1, 2016-26 · grade known for "
           f"{m['known'].mean():.0%} of runners (Irish non-graded races have no class, so they're left out)",
           "  in the last year our horse beat a horse that ...",
           ln(band, "(every runner - baseline)"),
           ln(band & m["v1"], "... WON NEXT TIME OUT at today's grade or better", years=True),
           ln(band & m["v4"], "... AND that win was at a SIMILAR TRACK to today", years=True),
           ln(band & m["v1"] & ~m["v4"], "... same rule but the win was at a DIFFERENT type of track"),
           ln(band & m["v2"] & ~m["v1"], "... won next time out, but at a LOWER grade"),
           ln(band & m["v2"], "... won next time out (any grade - plain hot form)"),
           ln(band & m["v3"], "... won at today's grade+ within its next 3 runs"),
           ln(band & ~m["v2"] & ~m["v3"], "... (none of these - no hot form at all)"),
           "  YOUR RULE by race type:"]
    for k in ("Flat handicap", "Flat non-handicap", "Hurdle handicap", "Hurdle non-handicap", "Chase handicap",
              "Chase non-handicap", "Bumper"):
        mk = np.char.startswith(kind, k)
        out.append(ln(band & mk, f"{k} - baseline"))
        out.append(ln(band & mk & m["v1"], f"{k} - YOUR RULE"))
        out.append(ln(band & mk & m["v4"], f"{k} - YOUR RULE + similar track"))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)
