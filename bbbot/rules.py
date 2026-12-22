"""Harry's ONE-RULE tests (16 Dec 2026): no pricing model - one rule in plain words, the same honest report every time.
Bet at Betfair's price 30 min before the off (3/1-20/1), 2016-26, every GB/IRE race; ROI, ROI one tick worse,
winning years/months, 2025-26 on its own. Only results dated BEFORE the race count.

RULE 1 - HOT FORM WITH A TWIST:
  in the last year our horse finished AHEAD of a horse that WON ITS VERY NEXT RACE (not 4 runs later), and that
  win was at TODAY'S GRADE OR BETTER (Grade 1 < 2 < 3 < Listed < Class 1 < Class 2 ...) - and (Harry) at a SIMILAR
  TRACK to today's: same group of galloping / sharp / stiff (courses.py).
"""
from __future__ import annotations

import os as _os
import re
import time
from datetime import date

import numpy as np

from .bftest import _norm
from .factors import code
from .formlines import level
from . import steam


# Harry 16 Dec: tracks that ride like Exeter (stiff / uphill finish, stamina) - one group
EXETER_GROUP = {"Exeter", "Chepstow", "Carlisle", "Sandown", "Cheltenham", "Hexham", "Towcester", "Ascot", "Warwick",
                "Leicester"}


def going_group(g) -> str:
    """good (good to firm / good / good to soft) · soft · heavy - by the main description (before any comma)."""
    m = str(g or "").lower().split(",")[0].strip()
    if "heavy" in m:
        return "heavy"
    if m.startswith("soft") or m in ("yielding to soft", "soft to heavy"):
        return "soft"
    if "good" in m or "firm" in m or "yielding" in m:
        return "good"
    return "?"


def _career(db, horse_names: dict):
    """Every run (all codes, GB/IRE) per horse in date order + every race's finishers."""
    races: dict = {}
    seqs: dict = {}
    from .courses import group
    from .courses import _clean
    q = ("SELECT ra.race_id, ra.date, ra.cls, ra.grade, ra.region, ra.type, ra.hcap, ru.horse_id, ru.horse, ru.pos, ru.nf,"
         " ra.course, ra.going, ru.ovr, ru.style, ra.dist, ra.rtype"
         " FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= '2014-06-01' AND ru.horse_id IS NOT NULL"
         " ORDER BY ru.horse_id, ra.date, ra.off")
    ords: dict = {}
    for rid, d, cls, grade, region, typ, hcap, hid, horse, pos, nf, course, going, ovr, style, dist, rtype in db.execute(q):
        d = d[:10]
        if d not in ords:
            ords[d] = date.fromisoformat(d).toordinal()
        if rid not in races:
            races[rid] = (ords[d], level(cls, grade, str(region or "").upper()), code(str(typ or "")), int(hcap or 0),
                          [], group(str(course or ""), str(typ or "")), _clean(str(course or "")),
                          going_group(going), dist or 0.0, str(rtype or ""))
        p = pos if pos is not None and not nf else None
        races[rid][4].append((hid, p, 0.0 if p == 1 else ovr, style or ""))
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
                for bh, bp, _bo, *_ in races[rid_k][4]:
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


def hot_form_v2(races, seqs, o) -> dict:
    """RULE 2 (Harry): today's race is at an Exeter-type track. In the last year our horse beat a horse (B) whose
    NEXT run was hot: it WON, or it was JUST BEATEN (2nd, or within 3 lengths) by a horse that itself won ITS next
    race. B's next run at today's grade or better. Everything dated before today."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    nxt = {}
    for hid, sq in seqs.items():
        for i, (dd, rid, p, _d, _nm) in enumerate(sq):
            nxt[(rid, hid)] = sq[i + 1] if i + 1 < len(sq) else None
    # did each race's WINNER win its next race too (and when)?
    winner_next = {}
    for rid, r in races.items():
        w = next((x[0] for x in r[4] if x[1] == 1), None)
        if w:
            nx = nxt.get((rid, w))
            if nx and nx[2] == 1:
                winner_next[rid] = nx[0]
    f = {k: np.zeros(n, bool) for k in ("won", "justbeat_hot", "either", "justbeat_any", "known")}
    gg = np.full(n, "?", dtype="<U5")
    for hid, sq in seqs.items():
        for j, (dj, rid_j, _pj, dstr, nm) in enumerate(sq):
            if dstr < "2016-01-01" or races[rid_j][6] not in EXETER_GROUP or races[rid_j][2] == "F":
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            L = races[rid_j][1]
            if L is None:
                continue
            f["known"][i] = True
            gg[i] = races[rid_j][7]
            k = j - 1
            while k >= 0 and sq[k][0] >= dj - 365:
                dk, rid_k, pk, _ds, _n = sq[k]
                k -= 1
                if pk is None:
                    continue
                for bh, bp, _bo, *_ in races[rid_k][4]:
                    if bh == hid or (bp is not None and bp <= pk):
                        continue
                    nx = nxt.get((rid_k, bh))
                    if not nx or nx[0] >= dj:
                        continue
                    r2 = races[nx[1]]
                    if r2[1] is None or r2[1] > L:
                        continue  # B's next run must be at today's grade or better
                    bpos = nx[2]
                    bovr = next((x[2] for x in r2[4] if x[0] == bh), None)
                    if bpos == 1:
                        f["won"][i] = True
                    elif bpos is not None and (bpos == 2 or (bovr is not None and bovr <= 3)):
                        f["justbeat_any"][i] = True
                        wn = winner_next.get(nx[1])
                        if wn is not None and wn < dj:
                            f["justbeat_hot"][i] = True
    f["either"] = f["won"] | f["justbeat_hot"]
    f["going"] = gg
    return f


def track_return(races, seqs, o) -> dict:
    """RULE 3 (Harry): proven at the track type but not last time out - it has WON at an Exeter-type track before,
    then been running at OTHER tracks (sharper/flatter), and today it's back at an Exeter-type track."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    f = {k: np.zeros(n, bool) for k in ("known", "won_type", "last_other", "last2_other", "last_sharp",
                                        "last_type_lost", "last_type_won", "last_other_lost")}
    gg = np.full(n, "?", dtype="<U5")
    for hid, sq in seqs.items():
        for j, (dj, rid_j, _pj, dstr, nm) in enumerate(sq):
            if dstr < "2016-01-01" or races[rid_j][6] not in EXETER_GROUP or races[rid_j][2] == "F" or j == 0:
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            f["known"][i] = True
            gg[i] = races[rid_j][7]
            prev = [x for x in sq[:j] if x[0] < dj and races[x[1]][2] != "F"]  # earlier JUMPS runs
            if not prev:
                continue
            at_type = [races[x[1]][6] in EXETER_GROUP for x in prev]
            f["won_type"][i] = any(t and x[2] == 1 for t, x in zip(at_type, prev))
            last = prev[-1]
            f["last_other"][i] = not at_type[-1]
            f["last2_other"][i] = len(prev) >= 2 and not at_type[-1] and not at_type[-2]
            f["last_sharp"][i] = races[last[1]][5] == "sharp"
            f["last_type_lost"][i] = at_type[-1] and last[2] != 1
            f["last_type_won"][i] = at_type[-1] and last[2] == 1
            f["last_other_lost"][i] = not at_type[-1] and last[2] != 1
    f["going"] = gg
    return f


def run3(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    races, seqs = _career(hist.db, horse_names)
    f = track_return(races, seqs, o)
    ln = steam.reporter(o)
    p30 = o["p30"]
    out = [f"RULE 3 - BACK TO ITS TRACK TYPE · today at an Exeter-type track ({', '.join(sorted(EXETER_GROUP))}) · "
           "jumps · bet at the 30-min Betfair price, 3/1-20/1, 2016-26"]
    for g in ("all", "good", "soft", "heavy"):
        band = (p30 >= 4) & (p30 <= 21) & f["known"] & ((f["going"] == g) if g != "all" else True)
        w = f["won_type"]
        out.append(f"  {g.upper()} GROUND:" if g != "all" else "  ALL GROUND:")
        out.append(ln(band, "(every runner - baseline)"))
        out.append(ln(band & w & f["last_other"], "WON at this track type before, last run ELSEWHERE", years=g == "all"))
        out.append(ln(band & w & f["last2_other"], "  ... last TWO runs elsewhere"))
        out.append(ln(band & w & f["last_sharp"], "  ... last run at a SHARP track"))
        out.append(ln(band & w & f["last_other_lost"], "  ... and got beaten elsewhere last time"))
        out.append(ln(band & w & ~f["last_other"], "won at this type before, last run ALSO here-type"))
        out.append(ln(band & ~w & f["last_other"], "never won at this type, last run elsewhere"))
        out.append(ln(band & f["last_type_lost"], "(earlier finding) last run here-type, BEATEN", years=g == "all"))
        out.append(ln(band & f["last_type_won"], "(earlier finding) last run here-type, WON"))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


def beaten_last(races, seqs, o) -> dict:
    """RULE 4 (Harry's 'why'): last run - where (Exeter-type / sharp / other), finished or not, how far beaten,
    back third or not. For every jumps runner 2016-26 matched to a Betfair 30-min price."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    f = {"today_type": np.zeros(n, bool), "known": np.zeros(n, bool), "going": np.full(n, "?", dtype="<U5"),
         "last_where": np.full(n, "", dtype="<U6"), "last_fin": np.zeros(n, bool), "last_won": np.zeros(n, bool),
         "btn": np.full(n, np.nan), "back3": np.zeros(n, bool)}
    for hid, sq in seqs.items():
        for j, (dj, rid_j, _pj, dstr, nm) in enumerate(sq):
            if dstr < "2016-01-01" or races[rid_j][2] == "F" or j == 0:
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            last = sq[j - 1]
            if last[0] >= dj:
                continue
            rl = races[last[1]]
            f["known"][i] = True
            f["today_type"][i] = races[rid_j][6] in EXETER_GROUP
            f["going"][i] = races[rid_j][7]
            f["last_where"][i] = "stiff" if rl[6] in EXETER_GROUP else ("sharp" if rl[5] == "sharp" else "other")
            me = next((x for x in rl[4] if x[0] == hid), None)
            if me and me[1] is not None:
                f["last_fin"][i] = True
                f["last_won"][i] = me[1] == 1
                if me[2] is not None:
                    f["btn"][i] = me[2]
                fld = len(rl[4])
                f["back3"][i] = fld >= 6 and me[1] > fld * 2 / 3
    return f


def run4(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    races, seqs = _career(hist.db, horse_names)
    f = beaten_last(races, seqs, o)
    ln = steam.reporter(o)
    p30 = o["p30"]
    btn = f["btn"]
    lost = f["last_fin"] & ~f["last_won"]
    out = ["RULE 4 - WELL BEATEN LAST TIME: is it the STIFF TRACK, or do punters just overreact to a bad defeat? · "
           "jumps · bet at the 30-min Betfair price, 3/1-20/1, 2016-26 · last run = finished but beaten"]
    for today_lab, tmask in (("TODAY AT AN EXETER-TYPE TRACK", f["today_type"]),
                             ("TODAY AT ANY OTHER TRACK (contrast)", ~f["today_type"])):
        for g in ("all", "good", "soft", "heavy"):
            band = (p30 >= 4) & (p30 <= 21) & f["known"] & tmask & ((f["going"] == g) if g != "all" else True)
            if today_lab.startswith("TODAY AT ANY") and g != "all":
                continue
            out.append(f"  {today_lab} · {g.upper()} GROUND:")
            out.append(ln(band, "(every runner - baseline)"))
            for where, wl in (("stiff", "EXETER-TYPE"), ("sharp", "SHARP"), ("other", "OTHER (galloping/flat)")):
                wm = band & (f["last_where"] == where)
                out.append(f"   last run at a {wl} track:")
                out.append(ln(wm & lost & (btn <= 10), "  beaten up to 10 lengths"))
                out.append(ln(wm & lost & (btn > 10) & (btn <= 25), "  beaten 10-25 lengths"))
                out.append(ln(wm & lost & (btn > 25), "  beaten 25+ lengths", years=g == "all" and where == "stiff"
                              and today_lab.startswith("TODAY AT AN")))
                out.append(ln(wm & lost & f["back3"], "  finished in the back third"))
                out.append(ln(wm & ~f["last_fin"], "  pulled up / fell / unseated"))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


PACE = {"F", "P"}
BACK = {"M", "H"}


def style_switch(db, races, seqs, o) -> dict:
    """RULE 5 (Harry, Got A Dream): a horse that USUALLY races up with the pace (front/prominent in its runs before)
    was dropped out (midfield/held up) LAST TIME and got beaten - and the reverse. Running styles come from the
    comments in running, so 2024 onwards only. 'Usual' = its usual style before that last run (previous runs)."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    usual = {}
    try:
        for rid, hid, st in db.execute("SELECT race_id, horse_id, style FROM pstyle"):
            usual[(rid, hid)] = st
    except Exception:  # noqa: BLE001
        pass
    keys = ("known", "pace_dropped", "pace_kept", "back_pushed", "back_kept", "pace_dropped_won")
    f = {k: np.zeros(n, bool) for k in keys}
    f["code"] = np.full(n, "?", dtype="<U1")
    f["hcap"] = np.zeros(n, bool)
    for hid, sq in seqs.items():
        for j, (dj, rid_j, _pj, dstr, nm) in enumerate(sq):
            if dstr < "2024-01-01" or races[rid_j][2] == "F" or j == 0:
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            last = sq[j - 1]
            if last[0] >= dj or races[last[1]][2] == "F":
                continue
            me = next((x for x in races[last[1]][4] if x[0] == hid), None)
            u = usual.get((last[1], hid))
            if not me or not u or me[1] is None or not me[3]:
                continue
            f["known"][i] = True
            f["code"][i] = races[rid_j][2]
            f["hcap"][i] = bool(races[rid_j][3])
            won_last = me[1] == 1
            if u in PACE and me[3] in BACK:
                f["pace_dropped_won" if won_last else "pace_dropped"][i] = True
            elif u in PACE and me[3] in PACE and not won_last:
                f["pace_kept"][i] = True
            elif u in BACK and me[3] in PACE and not won_last:
                f["back_pushed"][i] = True
            elif u in BACK and me[3] in BACK and not won_last:
                f["back_kept"][i] = True
    return f


def run5(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    races, seqs = _career(hist.db, horse_names)
    f = style_switch(hist.db, races, seqs, o)
    ln = steam.reporter(o)
    p30 = o["p30"]
    out = ["RULE 5 - RIDDEN OUT OF ITS USUAL STYLE LAST TIME (Got A Dream) · all GB/IRE jumps, 2024-26 (comments in "
           "running start in 2024) · last run finished, beaten · bet at the 30-min Betfair price, 3/1-20/1"]
    for lab, m in (("ALL JUMPS", np.ones(len(p30), bool)), ("HURDLES", f["code"] == "H"), ("CHASES", f["code"] == "C"),
                   ("HANDICAPS", f["hcap"])):
        band = (p30 >= 4) & (p30 <= 21) & f["known"] & m
        out.append(f"  {lab}:")
        out.append(ln(band, "(every runner with styles known - baseline)", minn=50))
        out.append(ln(band & f["pace_dropped"], "USUALLY UP WITH THE PACE, dropped out last time", minn=50))
        out.append(ln(band & f["pace_kept"], "usually up with the pace, raced there, beaten", minn=50))
        out.append(ln(band & f["back_pushed"], "USUALLY HELD UP, pushed up with the pace last time", minn=50))
        out.append(ln(band & f["back_kept"], "usually held up, held up, beaten", minn=50))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


def won_front_then_dropped(races, seqs, o) -> dict:
    """RULE 6 (Harry): two runs ago WON racing up with the pace (front/prominent), last time HELD UP / midfield and
    beaten - and today (does the market back it?). 2024+ (styles from the comments)."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    f = {k: np.zeros(n, bool) for k in ("pattern", "known", "won_pace_kept", "won_back_then_pace", "won_back_kept",
                                        "won_any_beaten", "pattern_fin_close", "pattern_far")}
    f["code"] = np.full(n, "?", dtype="<U1")
    f["hcap"] = np.zeros(n, bool)
    for hid, sq in seqs.items():
        for j, (dj, rid_j, _pj, dstr, nm) in enumerate(sq):
            if dstr < "2024-01-01" or races[rid_j][2] == "F" or j < 2:
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            a, b = sq[j - 2], sq[j - 1]
            if not (a[0] < b[0] < dj):
                continue
            ma = next((x for x in races[a[1]][4] if x[0] == hid), None)
            mb = next((x for x in races[b[1]][4] if x[0] == hid), None)
            if not ma or not mb or not ma[3] or not mb[3]:
                continue
            f["known"][i] = True
            f["code"][i] = races[rid_j][2]
            f["hcap"][i] = bool(races[rid_j][3])
            beaten = mb[1] not in (None, 1)
            if ma[1] == 1 and beaten:
                f["won_any_beaten"][i] = True
                if ma[3] in PACE and mb[3] in BACK:
                    f["pattern"][i] = True
                    btn = mb[2] if mb[2] is not None else 99
                    f["pattern_fin_close" if btn <= 10 else "pattern_far"][i] = True
                elif ma[3] in PACE and mb[3] in PACE:
                    f["won_pace_kept"][i] = True
                elif ma[3] in BACK and mb[3] in PACE:
                    f["won_back_then_pace"][i] = True
                elif ma[3] in BACK and mb[3] in BACK:
                    f["won_back_kept"][i] = True
    return f


def run6(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    races, seqs = _career(hist.db, horse_names)
    f = won_front_then_dropped(races, seqs, o)
    ln = steam.reporter(o)
    p30, p60, p10 = o["p30"], o["p60"], o["p10"]
    s60 = np.where((p60 > 1) & (p30 > 1), p60 / np.where(p30 > 1, p30, 1), 0.0)
    s10 = np.where((p10 > 1) & (p30 > 1), p10 / np.where(p30 > 1, p30, 1), 0.0)
    band = (p30 >= 4) & (p30 <= 21) & f["known"]
    pat = band & f["pattern"]
    out = ["RULE 6 - WON FROM THE FRONT, THEN HELD UP AND BEATEN, NOW BACKED? (Harry) · all GB/IRE jumps 2024-26 · "
           "bet at the 30-min Betfair price, 3/1-20/1 · 'backed' = price shortening before 30 min",
           ln(band, "(every runner with styles known - baseline)", minn=30),
           ln(pat, "THE PATTERN (any market move)", minn=30),
           ln(pat & (s10 >= 1.15), "pattern + backed since 10am (15%+)", minn=30),
           ln(pat & (s60 >= 1.10), "pattern + backed 60->30 min (10%+)", minn=30),
           ln(pat & ((s10 >= 1.15) | (s60 >= 1.10)), "pattern + backed either way", minn=30),
           ln(pat & (s10 > 0) & (s10 < 1.0) & ((s60 == 0) | (s60 <= 1.0)), "pattern but DRIFTING", minn=30),
           "  for comparison - any horse backed the same way (no pattern):",
           ln(band & ~f["pattern"] & (s10 >= 1.15), "backed since 10am (15%+)", minn=30),
           ln(band & ~f["pattern"] & (s60 >= 1.10), "backed 60->30 min (10%+)", minn=30)]
    # Harry: drifting from 30 min to near the off -> bet at the 10-min price (known when you'd bet)
    pm10 = o["pm10"]
    s3010 = np.where((pm10 > 1) & (p30 > 1), p30 / np.where(pm10 > 1, pm10, 1), 0.0)
    b10 = (pm10 >= 4) & (pm10 <= 21) & f["known"]
    pat10 = b10 & f["pattern"]
    out.append("  NEAR THE OFF - move from 30 to 10 min before, bet at the 10-MIN price (3/1-20/1 at 10 min):")
    out.append(ln(b10, "(every runner - baseline, at 10 min)", price=pm10, minn=30))
    out.append(ln(pat10, "the pattern, bet at 10 min", price=pm10, minn=30))
    out.append(ln(pat10 & (s3010 > 0) & (s3010 <= 1 / 1.05), "pattern + DRIFTED 5%+ from 30 to 10 min", price=pm10, minn=20))
    out.append(ln(pat10 & (s3010 > 1 / 1.05) & (s3010 < 1.05), "pattern + steady 30 to 10 min", price=pm10, minn=20))
    out.append(ln(pat10 & (s3010 >= 1.05), "pattern + BACKED 5%+ from 30 to 10 min", price=pm10, minn=20))
    out.append(ln(b10 & ~f["pattern"] & (s3010 > 0) & (s3010 <= 1 / 1.05), "(no pattern) drifted 5%+ 30 to 10 min",
                  price=pm10, minn=30))
    # Harry: only the first 3-4 in the market (rank by the 30-min price within the race; any price)
    rank = np.zeros(len(p30), int)
    mk = o["mkt"]
    st = np.flatnonzero(np.r_[True, mk[1:] != mk[:-1]])
    ends = np.append(st[1:], len(mk))
    for a_, z_ in zip(st, ends):
        seg = p30[a_:z_]
        okk = np.flatnonzero(seg > 1)
        order = okk[np.argsort(seg[okk], kind="stable")]
        rank[a_ + order] = np.arange(1, len(order) + 1)
    anyp = f["known"] & (p30 > 1)
    out.append("  BY POSITION IN THE BETTING at 30 min (any price - favourites included):")
    for lo, hi, lab in ((1, 1, "favourite"), (2, 2, "2nd favourite"), (3, 3, "3rd favourite"), (4, 4, "4th favourite"),
                        (1, 4, "TOP 4 in the betting"), (5, 99, "5th or bigger")):
        rk = (rank >= lo) & (rank <= hi)
        out.append(ln(anyp & rk, f"(all runners) {lab}", minn=30))
        out.append(ln(anyp & rk & f["pattern"], f"PATTERN {lab}", minn=15))
    out.append(ln(anyp & (rank >= 1) & (rank <= 4) & f["pattern"] & (pm10 > 1) & (s3010 >= 1.05),
                  "PATTERN top 4 + backed 30->10 min, bet at 10 min", price=pm10, minn=15))
    out.append("  CONTROLS - is it the STYLE CHANGE, or just 'won, then beaten'? (won 2 runs ago, beaten last time):")
    out.append(ln(band & f["won_any_beaten"], "won then beaten - ANY styles", minn=30))
    out.append(ln(band & f["won_pace_kept"], "won from the front, raced up there again, beaten", minn=30))
    out.append(ln(band & f["won_back_then_pace"], "won held up, then pushed up with the pace, beaten", minn=30))
    out.append(ln(band & f["won_back_kept"], "won held up, held up again, beaten", minn=30))
    out.append("  THE PATTERN split (set in advance):")
    out.append(ln(pat & (f["code"] == "H"), "hurdles", minn=30))
    out.append(ln(pat & (f["code"] == "C"), "chases", minn=30))
    out.append(ln(pat & f["hcap"], "handicaps", minn=30))
    out.append(ln(pat & ~f["hcap"], "non-handicaps", minn=30))
    out.append(ln(pat & f["pattern_fin_close"], "beaten up to 10 lengths last time", minn=30))
    out.append(ln(pat & f["pattern_far"], "beaten 10+ lengths last time", minn=30))
    for lo, hi, lab in ((4, 7, "3/1-6/1"), (7, 11, "6/1-10/1"), (11, 21.01, "10/1-20/1")):
        out.append(ln(pat & (p30 >= lo) & (p30 < hi), f"price {lab} at 30 min", minn=30))
    out.append(ln(f["known"] & f["pattern"] & (p30 > 1) & (p30 < 4), "price under 3/1 (outside the band)", minn=30))
    hh = np.char.startswith(o["kind"].astype(str), "Hurdle handicap")
    out.append("  same in HANDICAP HURDLES (where the steamer edge was):")
    out.append(ln(pat & hh, "the pattern", minn=20))
    out.append(ln(pat & hh & ((s10 >= 1.15) | (s60 >= 1.10)), "pattern + backed", minn=20))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


def run7(hist, horse_names: dict) -> str:
    """RULE 7 - the control from rule 6 turned out strong on its own: WON two runs ago, BEATEN last time. No running
    styles needed, so it can be checked on 2016-23 too - years the rule-6 finding never saw (the honest check)."""
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    races, seqs = _career(hist.db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    f = {k: np.zeros(n, bool) for k in ("known", "wb", "wpu", "close", "far", "back3")}
    code_ = np.full(n, "?", dtype="<U1")
    hcap = np.zeros(n, bool)
    for hid, sq in seqs.items():
        for j, (dj, rid_j, _pj, dstr, nm) in enumerate(sq):
            if dstr < "2016-01-01" or races[rid_j][2] == "F" or j < 2:
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            a, b = sq[j - 2], sq[j - 1]
            if not (a[0] < b[0] < dj):
                continue
            f["known"][i] = True
            code_[i] = races[rid_j][2]
            hcap[i] = bool(races[rid_j][3])
            if a[2] != 1:
                continue
            mb = next((x for x in races[b[1]][4] if x[0] == hid), None)
            if not mb:
                continue
            if mb[1] is None:
                f["wpu"][i] = True
            elif mb[1] != 1:
                f["wb"][i] = True
                btn = mb[2] if mb[2] is not None else 99
                f["close" if btn <= 10 else "far"][i] = True
                fld = len(races[b[1]][4])
                f["back3"][i] = fld >= 6 and mb[1] > fld * 2 / 3
    ln = steam.reporter(o)
    p30 = o["p30"]
    yr = o["day"] // 10000
    band = (p30 >= 4) & (p30 <= 21) & f["known"]
    wb = band & f["wb"]
    out = ["RULE 7 - WON TWO RUNS AGO, BEATEN LAST TIME (bounce back?) · all GB/IRE jumps 2016-26 · bet at the 30-min "
           "Betfair price, 3/1-20/1",
           ln(band, "(every runner - baseline)"),
           ln(wb, "WON, then BEATEN (finished)", years=True),
           ln(wb & (yr <= 2023), "  ... 2016-23 ONLY (the honest check - rule 6 never saw these)"),
           ln(wb & (yr >= 2024), "  ... 2024-26 (where rule 6 found it)"),
           ln(band & f["wpu"], "won, then PULLED UP / FELL"),
           "  splits:",
           ln(wb & (code_ == "H"), "hurdles"), ln(wb & (code_ == "C"), "chases"),
           ln(wb & hcap, "handicaps"), ln(wb & ~hcap, "non-handicaps"),
           ln(band & f["close"], "beaten up to 10 lengths last time"),
           ln(band & f["far"], "beaten 10+ lengths last time"),
           ln(band & f["back3"], "finished in the back third last time"),
           ln(f["known"] & f["wb"] & (p30 > 1) & (p30 < 4), "price under 3/1 (outside the band)")]
    for lo, hi, lab in ((4, 7, "3/1-6/1"), (7, 11, "6/1-10/1"), (11, 21.01, "10/1-20/1")):
        out.append(ln(wb & (p30 >= lo) & (p30 < hi), f"price {lab}"))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


LOCK_DATE = 20261217  # Harry, 16 Dec 2026: rules frozen - judged ONLY on races from 17 Dec 2026 onwards


def run_locked(hist, horse_names: dict, since: int | None = None) -> str:
    """The two LOCKED rules, judged only on races after LOCK_DATE (never seen when they were found):
    A) hurdle steamers: handicap hurdle, shortened 20%+ from 60 to 30 min, 3/1-20/1 at 30 min, bet at 30 min
    B) Rule 6 + money: won from the front 2 runs ago, held up/midfield and beaten last time, shortened 5%+ from 30 to
       10 min, 3/1-20/1 at 10 min, bet at the 10-min price."""
    o = steam.load(hist.db, horse_names)
    if not len(o["won"]):
        return "LOCKED RULES: no Betfair minute prices yet"
    races, seqs = _career(hist.db, horse_names)
    f = won_front_then_dropped(races, seqs, o)
    ln = steam.reporter(o)
    p30, p60, pm10 = o["p30"], o["p60"], o["pm10"]
    lock = since or LOCK_DATE
    new = o["day"] >= lock
    s60 = np.where((p60 > 1) & (p30 > 1), p60 / np.where(p30 > 1, p30, 1), 0.0)
    s3010 = np.where((pm10 > 1) & (p30 > 1), p30 / np.where(pm10 > 1, pm10, 1), 0.0)
    hh = np.char.startswith(o["kind"].astype(str), "Hurdle handicap")
    a = new & hh & (p30 >= 4) & (p30 <= 21) & (s60 >= 1.20)
    b = new & f["pattern"] & (pm10 >= 4) & (pm10 <= 21) & (s3010 >= 1.05)
    last = int(o["day"].max()) if len(o["day"]) else 0
    out = [f"LOCKED RULES - judged only on races from {str(lock)[:4]}-{str(lock)[4:6]}-{str(lock)[6:]} "
           f"(Betfair minute prices on the server up to {str(last)[:4]}-{str(last)[4:6]}-{str(last)[6:]})",
           ln(a, "A) handicap hurdle steamers (backtest +10%)", minn=1),
           ln(b, "B) Rule 6 + backed 30->10 min (backtest +46%)", price=pm10, minn=1)]
    names = o["name"]
    for lab, m, px in (("A", a, p30), ("B", b, pm10)):
        for i in np.flatnonzero(m):
            d = str(int(o["day"][i]))
            out.append(f"    {lab} {d[:4]}-{d[4:6]}-{d[6:]} {names[i]} @ {px[i]:.2f} -> {'WON' if o['won'][i] else 'lost'}")
    return "\n".join(out)


def _iv(a) -> float | None:
    """impact value: wins / wins expected by field size (1/field per run)."""
    return a[1] / a[2] if a[2] > 0 else None


def pedigree(db, races, seqs, o, clean: bool = False, tracks: set | None = None) -> dict:
    """Harry's pedigree tests (17 Dec 2026). For each sire, what its stock has PRODUCED - over jumps, before each race
    day only: overall, at Exeter-type (stiff) tracks vs others, on good / soft / heavy, and the trip its winners win
    at. Impact value = wins / wins expected from field sizes (1.00 = average)."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    carded = set()
    if clean:  # only races whose full racecard we stored (2023+): every runner's sire known on the day, no survivors
        try:
            carded = {r[0] for r in db.execute("SELECT race_id FROM cards")}
        except Exception:  # noqa: BLE001
            carded = set()
    who: dict = {}
    for hid, sq in seqs.items():
        for k, (dd, rid, pos, dstr, nm) in enumerate(sq):
            who.setdefault(rid, []).append((hid, nm, dstr, k))
    f = {k: np.zeros(n, bool) for k in ("known", "stiff_today", "stiff_suits", "stiff_hates", "ground_suits",
                                        "ground_hates", "stay_sire", "speed_sire", "step_up", "improve",
                                        "top_sire", "weak_sire")}
    agg: dict = {}  # sire -> {key: [runs, wins, expected]}
    windist: dict = {}  # sire -> [sum of winning distances, wins]
    order = sorted((r[0], rid) for rid, r in races.items() if r[2] in "HCB")
    i0 = 0
    while i0 < len(order):
        day = order[i0][0]
        j0 = i0
        while j0 < len(order) and order[j0][0] == day:
            j0 += 1
        todays = [rid for _d, rid in order[i0:j0]]
        # 1) features for today's runners from stats BEFORE today
        for rid in todays:
            r = races[rid]
            stiff = r[6] in EXETER_GROUP
            if clean and rid not in carded:
                continue
            if tracks and r[6] not in tracks:  # Harry: test only at these tracks (sire records still use all)
                continue
            for hid, nm, dstr, k in who.get(rid, ()):
                if dstr < "2016-01-01":
                    continue
                i = idx.get((int(dstr.replace("-", "")), nm))
                s_ = sire.get(hid)
                if i is None or not s_ or s_ not in agg:
                    continue
                a = agg[s_]
                tot = a.get("all")
                if not tot or tot[0] < 30:
                    continue
                f["known"][i] = True
                base = _iv(tot)
                f["top_sire"][i] = tot[0] >= 100 and base >= 1.3
                f["weak_sire"][i] = tot[0] >= 100 and base <= 0.77
                f["stiff_today"][i] = stiff
                st_, ot_ = a.get("stiff"), a.get("other")
                if st_ and ot_ and st_[0] >= 30 and ot_[0] >= 30 and _iv(ot_):
                    ratio = (_iv(st_) or 0) / _iv(ot_)
                    f["stiff_suits"][i] = ratio >= 1.3
                    f["stiff_hates"][i] = ratio <= 0.77
                g = a.get("g_" + r[7])
                if g and g[0] >= 30 and base:
                    gr = (_iv(g) or 0) / base
                    f["ground_suits"][i] = gr >= 1.3
                    f["ground_hates"][i] = gr <= 0.77
                wd = windist.get(s_)
                if wd and wd[1] >= 10:
                    avg = wd[0] / wd[1]
                    f["stay_sire"][i] = avg >= 21    # stock's wins average 2m5f+ (top ~quarter of sires)
                    f["speed_sire"][i] = avg <= 18.5  # 2m2f or shorter
                sq = seqs[hid]
                if k >= 1 and r[8] and races[sq[k - 1][1]][8]:
                    f["step_up"][i] = r[8] - races[sq[k - 1][1]][8] >= 3
                # pedigree says improve: today's conditions suit the sire (track type or ground), last 2 runs poor
                suits_now = f["stiff_suits"][i] if stiff else False
                suits_now = suits_now or f["ground_suits"][i]
                if suits_now and k >= 2:
                    poor = 0
                    for pk in (k - 1, k - 2):
                        me = next((x for x in races[sq[pk][1]][4] if x[0] == hid), None)
                        if me and (me[1] is None or (me[1] > 3 and (me[2] is None or me[2] > 10))):
                            poor += 1
                    f["improve"][i] = poor == 2
        # 2) add today's results to each sire's record
        for rid in todays:
            r = races[rid]
            fld = len(r[4])
            if fld < 2:
                continue
            for hid, p_, _o, *_ in r[4]:
                s_ = sire.get(hid)
                if not s_:
                    continue
                a = agg.setdefault(s_, {})
                won = 1 if p_ == 1 else 0
                for key in ("all", "stiff" if r[6] in EXETER_GROUP else "other", "g_" + r[7]):
                    v = a.setdefault(key, [0, 0, 0.0])
                    v[0] += 1
                    v[1] += won
                    v[2] += 1 / fld
                if won and r[8]:
                    w = windist.setdefault(s_, [0.0, 0])
                    w[0] += r[8]
                    w[1] += 1
        i0 = j0
    return f


def run8(hist, horse_names: dict, clean: bool = False, tracks: set | None = None) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    races, seqs = _career(hist.db, horse_names)
    f = pedigree(hist.db, races, seqs, o, clean=clean, tracks=tracks)
    ln = steam.reporter(o)
    p30 = o["p30"]
    yr = o["day"] // 10000
    band = (p30 >= 4) & (p30 <= 21) & f["known"]
    old, new = yr <= 2023, yr >= 2024

    def two(m, lab):
        return [ln(m, lab), ln(m & old, "    ... 2016-23"), ln(m & new, "    ... 2024-26")]
    st = band & f["stiff_today"]
    out = [(f"ONLY AT {' + '.join(sorted(tracks)).upper()}. " if tracks else "")
           + ("CLEAN RUN: only races with the full racecard stored (2023+) - every runner's sire known on the day, no "
              "survivorship. " if clean else "") + "PEDIGREE (Harry) - what each sire's stock has produced over jumps BEFORE the race (impact value = wins vs "
           "field-size expectation) · all GB/IRE jumps 2016-26 · bet at the 30-min Betfair price, 3/1-20/1 · sires "
           "with 30+ runs",
           ln(band, "(every runner with a known sire - baseline)"),
           "  1. WHAT THE SIRE HAS PRODUCED (quality):",
           *two(band & f["top_sire"], "top sire (stock win 30%+ more than expected, 100+ runs)"),
           *two(band & f["weak_sire"], "weak sire (23%+ fewer, 100+ runs)"),
           "  2. SIRE SUITS STIFF TRACKS - today at an Exeter-type track:",
           ln(st, "(baseline at Exeter-type tracks)"),
           *two(st & f["stiff_suits"], "sire's stock 30%+ better at stiff tracks"),
           *two(st & f["stiff_hates"], "sire's stock 23%+ worse at stiff tracks"),
           "  3. SIRE SUITS TODAY'S GROUND (good / soft / heavy):",
           *two(band & f["ground_suits"], "sire's stock 30%+ better on today's ground"),
           *two(band & f["ground_hates"], "sire's stock 23%+ worse on today's ground")]
    out += ["  4. SIRE STAMINA vs TRIP (stock's average winning trip; 'step up' = 3f+ further than last run):",
            *two(band & f["stay_sire"] & f["step_up"], "stayer's sire (wins 2m5f+ on average), stepping up"),
            *two(band & f["speed_sire"] & f["step_up"], "speed sire (wins 2m2f or shorter), stepping up"),
            ln(band & f["step_up"], "(every horse stepping up 3f+ - baseline)"),
            "  5. PEDIGREE SAYS IMPROVE - today's track type / ground suits the sire, last two runs poor:",
            *two(band & f["improve"], "conditions suit the sire + poor last two"),
            f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(out)


def novice_profiles(hist, horse_names: dict) -> str:
    """Harry (17 Dec): Exeter-type tracks, NOVICE / MAIDEN / BUMPER races, split by the ground ON THE DAY.
    What kind of horse wins - and is the market wrong about it? Pedigree from what the sire's stock has produced
    (as-of), own record before the race. Bet at the 30-min Betfair price."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    ped = pedigree(db, races, seqs, o)
    from .factors import sire_kind
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    keys = ("in_scope", "exeter", "flat_sire", "jumps_sire", "exflat", "step_up", "stiff_placed", "going_placed",
            "first_stiff", "dropping")
    f = {k: np.zeros(n, bool) for k in keys}
    rt = np.full(n, "", dtype="<U8")
    gg = np.full(n, "", dtype="<U5")
    for hid, sq in seqs.items():
        kind = sire_kind(db, sire.get(hid))
        for k, (dj, rid, _p, dstr, nm) in enumerate(sq):
            r = races[rid]
            if dstr < "2016-01-01" or r[6] not in EXETER_GROUP or r[2] not in "HCB":
                continue
            t = r[9].lower()
            typ = ("bumper" if r[2] == "B" or "bumper" in t else "maiden" if "maiden" in t
                   else "novice" if ("novice" in t or "beginner" in t) and not r[3] else "")
            if not typ:
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            f["in_scope"][i] = True
            f["exeter"][i] = r[6] == "Exeter"
            rt[i] = typ + ("-C" if r[2] == "C" else "")
            gg[i] = r[7]
            f["flat_sire"][i] = kind == "flat sire"
            f["jumps_sire"][i] = kind in ("jumps sire", "chase sire")
            prev = [x for x in sq[:k] if x[0] < dj]
            f["exflat"][i] = sum(1 for x in prev if races[x[1]][2] == "F") >= 3
            jp = [x for x in prev if races[x[1]][2] != "F"]
            if jp and r[8] and races[jp[-1][1]][8]:
                f["step_up"][i] = r[8] - races[jp[-1][1]][8] >= 3
                f["dropping"][i] = races[jp[-1][1]][8] - r[8] >= 3
            placed = lambda x: x[2] is not None and x[2] <= 3  # noqa: E731
            f["stiff_placed"][i] = any(races[x[1]][6] in EXETER_GROUP and placed(x) for x in jp)
            f["first_stiff"][i] = bool(jp) and not any(races[x[1]][6] in EXETER_GROUP for x in jp)
            f["going_placed"][i] = any(races[x[1]][7] == r[7] and placed(x) for x in jp)
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    out = ["NOVICES / MAIDENS / BUMPERS at Exeter-type tracks (Harry) · split by the ground ON THE DAY · bet at the "
           "30-min Betfair price, 3/1-20/1 · A/E 1.00 = priced right · pedigree as-of (sires known mostly 2023+, "
           "older years flattered - compare each line with its baseline)"]
    for typ, lab in (("novice", "NOVICE HURDLES"), ("novice-C", "NOVICE CHASES"), ("maiden", "MAIDEN HURDLES"),
                     ("bumper", "BUMPERS (2m NH Flat)")):
        for g, glab in (("good", "GOOD"), ("soft|heavy", "SOFT / HEAVY")):
            gm = np.isin(gg, g.split("|"))
            m = band & f["in_scope"] & (rt == typ) & gm
            out.append(f"  {lab} · {glab} GROUND (Exeter itself: {int((m & f['exeter']).sum())} of these):")
            out.append(ln(m, "(every runner - baseline)", minn=30))
            if typ != "bumper":
                out.append(ln(m & f["exflat"], "ex-Flat (3+ Flat runs)", minn=30))
                out.append(ln(m & f["stiff_placed"], "placed before at a stiff track", minn=30))
                out.append(ln(m & f["first_stiff"], "never run at a stiff track before", minn=30))
                out.append(ln(m & f["going_placed"], "placed before on this ground", minn=30))
                out.append(ln(m & f["step_up"], "stepping up 3f+ in trip", minn=30))
                out.append(ln(m & f["step_up"] & ped["stay_sire"], "stepping up + stayer's sire", minn=20))
                out.append(ln(m & f["dropping"], "dropping back 3f+ in trip", minn=30))
            out.append(ln(m & f["flat_sire"], "FLAT sire", minn=30))
            out.append(ln(m & f["jumps_sire"], "JUMPS sire", minn=30))
            out.append(ln(m & ped["speed_sire"], "speed sire (stock win at 2m2f or less)", minn=30))
            out.append(ln(m & ped["stay_sire"], "stayer's sire (stock win at 2m5f+)", minn=30))
            out.append(ln(m & ped["top_sire"], "top sire (stock win 30%+ more)", minn=30))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


def track_proven_novices(hist, horse_names: dict) -> str:
    """Harry (17 Dec): in NOVICE / MAIDEN races (non-handicap hurdles & chases), is a horse that has already PLACED
    at the same TYPE of track as today underrated? Checked at stiff (Exeter-type), sharp and galloping/other tracks -
    if it works beyond the stiff tracks where it was spotted, it's a general edge."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}

    def ttype(r):
        return "stiff" if r[6] in EXETER_GROUP else ("sharp" if r[5] == "sharp" else "other")
    f = {k: np.zeros(n, bool) for k in ("scope", "placed", "ran_unplaced", "never", "won_there", "chase")}
    tt = np.full(n, "", dtype="<U5")
    gg = np.full(n, "", dtype="<U5")
    for hid, sq in seqs.items():
        for k, (dj, rid, _p, dstr, nm) in enumerate(sq):
            r = races[rid]
            t = r[9].lower()
            if dstr < "2016-01-01" or r[2] not in "HC" or r[3] or not ("novice" in t or "beginner" in t
                                                                      or "maiden" in t):
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            jp = [x for x in sq[:k] if x[0] < dj and races[x[1]][2] in "HCB"]
            if not jp:
                continue
            ty = ttype(r)
            f["scope"][i] = True
            f["chase"][i] = r[2] == "C"
            tt[i] = ty
            gg[i] = r[7]
            same = [x for x in jp if ttype(races[x[1]]) == ty]
            if not same:
                f["never"][i] = True
            elif any(x[2] is not None and x[2] <= 3 for x in same):
                f["placed"][i] = True
                f["won_there"][i] = any(x[2] == 1 for x in same)
            else:
                f["ran_unplaced"][i] = True
    ln = steam.reporter(o)
    p30 = o["p30"]
    yr = o["day"] // 10000
    band = (p30 >= 4) & (p30 <= 21) & f["scope"]
    out = ["NOVICE / MAIDEN RACES - PROVEN ON THIS TYPE OF TRACK? (Harry) · non-handicap hurdles & chases, GB/IRE "
           "2016-26 · horses with a previous jumps run · bet at the 30-min Betfair price, 3/1-20/1"]
    for ty, lab in (("stiff", "STIFF (Exeter-type) - where it was spotted"), ("sharp", "SHARP - the independent check"),
                    ("other", "GALLOPING / OTHER - the independent check")):
        m = band & (tt == ty)
        out.append(f"  TODAY AT A {lab}:")
        out.append(ln(m, "(every runner - baseline)"))
        out.append(ln(m & f["placed"], "PLACED before at this type of track", years=True))
        out.append(ln(m & f["placed"] & (yr <= 2023), "    ... 2016-23"))
        out.append(ln(m & f["placed"] & (yr >= 2024), "    ... 2024-26"))
        out.append(ln(m & f["won_there"], "    ... WON before at this type"))
        out.append(ln(m & f["ran_unplaced"], "ran at this type, never placed"))
        out.append(ln(m & f["never"], "NEVER run at this type of track"))
        for g, gl in (("good", "good"), ("soft", "soft"), ("heavy", "heavy")):
            out.append(ln(m & f["placed"] & (gg == g), f"    placed before · today {gl}", minn=50))
        out.append(ln(m & f["placed"] & ~f["chase"], "    placed before · hurdles"))
        out.append(ln(m & f["placed"] & f["chase"], "    placed before · chases"))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


HOLDOUT = {"Leicester", "Ascot", "Towcester"}  # 17 Dec 10:37: kept back, untouched (Leicester = closest to Exeter,
# the other two drawn at random) - for the FINAL check of whatever survives the test on the other 5
SWING_TEST = {"Carlisle", "Sandown", "Cheltenham", "Hexham", "Warwick"}  # the blind check of the swing rule
# Harry 17 Dec 10:53: same swing rule on GALLOPING, FLAT jumps tracks (Ffos Las type). Ffos Las + 2 drawn at random
# (seed 1712) are kept back for the final/live check; the other 9 are the test
GALLOP_HOLDOUT = {"Ffos Las", "Wetherby", "Uttoxeter"}
GALLOP_TEST = {"Aintree", "Ayr", "Doncaster", "Haydock", "Huntingdon", "Newbury", "Newcastle", "Wincanton", "Worcester"}
# Harry 17 Dec 13:10: SHARP / tight jumps tracks (Kelso left out - Harry rates it as riding stiff). 3 drawn at random
# (seed 1712) kept back untouched for the blind check
SHARP_HOLDOUT = {"Taunton", "Stratford", "Catterick"}
SHARP_TEST = {"Bangor", "Cartmel", "Fakenham", "Fontwell", "Hereford", "Kempton", "Ludlow", "Market Rasen",
              "Musselburgh", "Newton Abbot", "Perth", "Plumpton", "Sedgefield", "Southwell"}
BLIND = {"Kelso", "Uttoxeter"}  # Harry's pick 17 Dec 08:59, BEFORE seeing any numbers: ride stiff on soft ground


IRISH_STIFF = {"Navan", "Fairyhouse", "Punchestown"}  # Harry 17 Dec 09:05: the Irish blind test, picked before looking


def blind_test(hist, horse_names: dict, irish: bool = False) -> str:
    """BLIND TEST of the novice rule, set before looking: novice/maiden (non-handicap hurdle/chase) at KELSO or
    UTTOXETER on SOFT ground (Harry's pick - tracks never used in any test). Rule unchanged: the horse has PLACED
    before at one of the 10 Exeter-type tracks. One run, no tweaks afterwards."""
    t0 = time.time()
    db = hist.db
    # Kelso/Uttoxeter: soft + heavy, stiff history = the 10. Irish: ANY ground (the rule as found), stiff history =
    # the 10 + the three Irish tracks (Irish horses rarely run in GB - 'same type of track' is the rule)
    tracks = IRISH_STIFF if irish else BLIND
    goings = ("good", "soft", "heavy") if irish else ("soft", "heavy")
    stiff_set = EXETER_GROUP | IRISH_STIFF if irish else EXETER_GROUP
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    f = {k: np.zeros(n, bool) for k in ("scope", "placed", "ran_unplaced", "never", "heavy")}
    for hid, sq in seqs.items():
        for k, (dj, rid, _p, dstr, nm) in enumerate(sq):
            r = races[rid]
            t = r[9].lower()
            if (dstr < "2016-01-01" or r[6] not in tracks or r[7] not in goings or r[2] not in "HC" or r[3]
                    or not ("novice" in t or "beginner" in t or "maiden" in t)):
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is None:
                continue
            jp = [x for x in sq[:k] if x[0] < dj and races[x[1]][2] in "HCB"]
            if not jp:
                continue
            f["scope"][i] = True
            f["heavy"][i] = r[7] == "heavy"
            stiff = [x for x in jp if races[x[1]][6] in stiff_set]
            if not stiff:
                f["never"][i] = True
            elif any(x[2] is not None and x[2] <= 3 for x in stiff):
                f["placed"][i] = True
            else:
                f["ran_unplaced"][i] = True
    ped = pedigree(db, races, seqs, o)  # Harry: also 'pedigree suits the ground' - added before looking
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21) & f["scope"]
    soft = band & ~f["heavy"]
    if irish:
        soft = band  # the test = all ground
    sk = soft & ped["known"]
    if irish:
        out = ["IRISH BLIND TEST - novice/maiden hurdles & chases at NAVAN, FAIRYHOUSE, PUNCHESTOWN, any ground "
               "(picked before looking) · rule: placed before at a stiff track (the 10 + these 3) · bet at the "
               "30-min Betfair price, 3/1-20/1, 2016-26",
               ln(band, "(every runner - baseline)", minn=20),
               ln(band & f["placed"], "PLACED before at a stiff track", years=True, minn=20),
               ln(band & f["placed"] & ~f["heavy"], "    ... not heavy", minn=20),
               ln(band & f["ran_unplaced"], "ran at one, never placed", minn=20),
               ln(band & f["never"], "never run at a stiff track", minn=20),
               "  PEDIGREE on the same races (compare with its own baseline):",
               ln(sk, "(sire known - baseline)", minn=20),
               ln(sk & ped["ground_suits"], "sire's stock 30%+ better on today's ground", minn=20),
               ln(sk & ped["ground_hates"], "sire's stock 23%+ worse on today's ground", minn=20),
               ln(sk & ped["stay_sire"], "stayer's sire (stock win at 2m5f+)", minn=20),
               f"  ({time.time() - t0:.0f}s)"]
        return "\n".join(out)
    out = ["BLIND TEST - novice/maiden hurdles & chases at KELSO + UTTOXETER on SOFT (picked before looking) · rule "
           "unchanged: placed before at an Exeter-type track · bet at the 30-min Betfair price, 3/1-20/1, 2016-26",
           "  SOFT (the test):",
           ln(soft, "(every runner - baseline)", minn=20),
           ln(soft & f["placed"], "PLACED before at an Exeter-type track", years=True, minn=20),
           ln(soft & f["ran_unplaced"], "ran at one, never placed", minn=20),
           ln(soft & f["never"], "never run at an Exeter-type track", minn=20),
           "  PEDIGREE on the same races (sire known; compare with its own baseline - sire data flatters old years):",
           ln(sk, "(sire known - baseline)", minn=20),
           ln(sk & ped["ground_suits"], "sire's stock 30%+ better on soft", years=True, minn=20),
           ln(sk & ped["ground_hates"], "sire's stock 23%+ worse on soft", minn=20),
           ln(sk & ped["stay_sire"], "stayer's sire (stock win at 2m5f+)", minn=20),
           ln(sk & ped["ground_suits"] & f["placed"], "sire suits soft AND placed at an Exeter-type track", minn=10),
           "  HEAVY (extra, not part of the pick):",
           ln(band & f["heavy"], "(baseline)", minn=20),
           ln(band & f["heavy"] & f["placed"], "placed before at an Exeter-type track", minn=20),
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(out)


def _band(dist) -> str:
    d = dist or 0
    return "2m-2m1f" if d <= 17.5 else "2m2f-2m4f" if d <= 20.5 else "2m5f-2m7f" if d <= 23.5 else "3m+"


NOVICE_TYPES = {"novices'", "maiden", "beginners'", "bumper", "juvenile"}


def is_novice_race(r) -> bool:
    """Harry 17 Dec: novice-type jumps race - novice / maiden / beginners / juvenile / bumper, NOT a handicap."""
    return not r[3] and (r[9] in NOVICE_TYPES or r[2] == "B")


def best_pedigree_race(hist, horse_names: dict, tracks=("Exeter", "Chepstow"), swing: bool = False,
                       novices: bool = False, hurdles_only: bool = False) -> str:
    """Harry (17 Dec), ONE rule: in each race, the runner whose SIRE'S STOCK has the best record for THIS kind of
    race - same code (hurdle/chase/bumper), same trip band, same ground on the day - is backed. Sire records are
    as-of (races before that day, all tracks). Tested only at Exeter + Chepstow, races with the full racecard stored
    (2023+). Bet at the 30-min Betfair price."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    carded = {r[0] for r in db.execute("SELECT race_id FROM cards")}
    names = {}
    for hid, sq in seqs.items():
        for _dd, rid, _p, dstr, nm in sq:
            names[(rid, hid)] = (dstr, nm)
    pick = np.zeros(n, bool)
    pick_sw = np.zeros(n, bool)
    pscore = np.zeros(n)  # Harry 17 Dec: each scored runner's sire score, for the 'above 1.5' split
    scope = np.zeros(n, bool)
    stiffp = np.zeros(n, bool)  # Harry: + placed before (top 3, jumps) at one of the 10 stiff tracks
    for hid, sq in seqs.items():
        for k, (dj, rid, _p, dstr, nm) in enumerate(sq):
            if races[rid][6] not in tracks:
                continue
            i = idx.get((int(dstr.replace("-", "")), nm))
            if i is not None and any(x[0] < dj and races[x[1]][6] in EXETER_GROUP and races[x[1]][2] in "HCB"
                                     and x[2] is not None and x[2] <= 3 for x in sq[:k]):
                stiffp[i] = True
    agg: dict = {}  # (sire, code, band, going) -> [runs, wins, expected]
    order = sorted((r[0], rid) for rid, r in races.items() if r[2] in "HCB")
    races_scored = 0
    i0 = 0
    while i0 < len(order):
        day = order[i0][0]
        j0 = i0
        while j0 < len(order) and order[j0][0] == day:
            j0 += 1
        todays = [rid for _d, rid in order[i0:j0]]
        for rid in todays:
            r = races[rid]
            if r[6] not in tracks or rid not in carded or len(r[4]) < 4:
                continue
            if novices and not is_novice_race(r):
                continue
            if hurdles_only and r[2] != "H":  # Harry 17 Dec: novice HURDLES only (no bumpers, no chases)
                continue
            key = (r[2], _band(r[8]), r[7])
            best, best_i = None, None
            scored = []  # (pedigree score, row) for the swing rule
            for hid, *_ in r[4]:
                dn = names.get((rid, hid))
                if not dn:
                    continue
                i = idx.get((int(dn[0].replace("-", "")), dn[1]))
                if i is None:
                    continue
                scope[i] = True
                a = agg.get((sire.get(hid),) + key)
                if not a or a[0] < 20:
                    continue
                score = (a[1] + 1) / (a[2] + 1)  # wins vs expected, gently shrunk to 1.00
                scored.append((score, i))
                pscore[i] = score
                if best is None or score > best:
                    best, best_i = score, i
            if novices:  # novices mode reports both rules side by side
                rows = [i for _s, i in scored if o["p30"][i] > 1]
                if len(rows) >= 4:
                    ped_rank = {i: k for k, (_s, i) in enumerate(sorted(((sc, i) for sc, i in scored if i in rows),
                                                                         reverse=True), 1)}
                    mkt_rank = {i: k for k, i in enumerate(sorted(rows, key=lambda i: o["p30"][i]), 1)}
                    for i in rows:
                        if mkt_rank[i] - ped_rank[i] >= 3:
                            pick_sw[i] = True
                if best_i is not None:
                    pick[best_i] = True
                    races_scored += 1
            elif swing:
                # Harry: rank the runners on pedigree and on the 30-min market - back the ones pedigree ranks
                # 3+ places higher than the market does ('should be shorter')
                rows = [i for _s, i in scored if o["p30"][i] > 1]
                if len(rows) >= 4:
                    ped_rank = {i: k for k, (_s, i) in enumerate(sorted(((sc, i) for sc, i in scored if i in rows),
                                                                         reverse=True), 1)}
                    mkt_rank = {i: k for k, i in enumerate(sorted(rows, key=lambda i: o["p30"][i]), 1)}
                    for i in rows:
                        if mkt_rank[i] - ped_rank[i] >= 3:
                            pick[i] = True
                    races_scored += 1
            elif best_i is not None:
                pick[best_i] = True
                races_scored += 1
        for rid in todays:
            r = races[rid]
            fld = len(r[4])
            if fld < 2:
                continue
            key = (r[2], _band(r[8]), r[7])
            for hid, p_, *_ in r[4]:
                s_ = sire.get(hid)
                if not s_:
                    continue
                a = agg.setdefault((s_,) + key, [0, 0, 0.0])
                a[0] += 1
                a[1] += 1 if p_ == 1 else 0
                a[2] += 1 / fld
        i0 = j0
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    if novices:
        what = ("NOVICE HURDLES ONLY (novice / maiden / juvenile hurdles, no handicaps)" if hurdles_only else
                "NOVICE-TYPE RACES ONLY (novice / maiden / beginners / juvenile / bumper, no handicaps)")
        out = [f"PEDIGREE IN {what} · "
               f"{' + '.join(tracks)} · 2023+ racecards · {races_scored} races scored · sire's stock in this code, "
               "trip band, ground · bet at the 30-min Betfair price",
               ln(band & scope, "(every novice-race runner 3/1-20/1 - baseline)", minn=20),
               ln(band & pick, "BEST PEDIGREE IN THE RACE", years=True, minn=20),
               ln(band & pick & (pscore > 1.5), "  best pedigree, sire score ABOVE 1.5", years=True, minn=10),
               ln(band & pick & (pscore <= 1.5), "  best pedigree, sire score 1.5 or below", years=True, minn=10),
               ln(band & scope & (pscore > 1.5), "ANY RUNNER with sire score above 1.5", years=True, minn=10),
               ln((p30 >= 4) & (p30 <= 11) & pick & (pscore > 1.5), "BEST PEDIGREE, SCORE ABOVE 1.5, 3/1-10/1 ONLY",
                  years=True, minn=10),
               ln((p30 >= 4) & (p30 <= 11) & scope, "  (every runner 3/1-10/1 - compare)", minn=10),
               ln(band & pick_sw, "PEDIGREE RANK 3+ ABOVE MARKET RANK (swing)", years=True, minn=20),
               "  BEST PEDIGREE BY 30-MIN PRICE (each with every novice-race runner at that price to compare):"]
        for lo, hi, lab in ((1.01, 4, "under 3/1"), (4, 9, "3/1-8/1"), (9, 21, "8/1-20/1"), (21, 1001, "over 20/1")):
            b = (p30 >= lo) & (p30 < hi) if hi < 1001 else (p30 >= lo)
            if lab == "8/1-20/1":
                b = (p30 >= lo) & (p30 <= hi)
            if lab == "over 20/1":
                b = p30 > 21
            out.append(ln(b & scope, f"  {lab}: every runner", minn=10))
            out.append(ln(b & pick, f"  {lab}: BEST PEDIGREE", years=True, minn=10))
        out.append(f"  ({time.time() - t0:.0f}s)")
        return "\n".join(out)
    if swing:
        out = [f"ONE RULE - PEDIGREE SAYS SHORTER: ranked 3+ places higher on pedigree (sire's stock in this code, trip "
               f"band, ground) than in the 30-min market · {' + '.join(tracks)} · 2023+ racecards · {races_scored} "
               "races ranked · bet at the 30-min Betfair price",
               ln(band & scope, "(every runner 3/1-20/1 - baseline)", minn=20),
               ln(band & pick, "PEDIGREE RANK 3+ ABOVE MARKET RANK", years=True, minn=20),
               f"  ({time.time() - t0:.0f}s)"]
        return "\n".join(out)
    out = [f"ONE RULE - BEST PEDIGREE FOR THIS RACE (same code, trip band, ground on the day) · {' + '.join(tracks)} "
           f"· races with the full racecard (2023+) · {races_scored} races had a pedigree pick · bet at the 30-min "
           "Betfair price",
           ln(band & scope, "(every runner 3/1-20/1 - baseline)", minn=20),
           ln(band & pick, "BEST PEDIGREE IN THE RACE", years=True, minn=20),
           *([ln(band & pick & stiffp, "BEST PEDIGREE + PLACED AT A STIFF TRACK", years=True, minn=20)]
             if set(tracks) <= EXETER_GROUP else []),  # the stiff-track extra only means anything AT stiff tracks
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(out)


def best_pedigree_young(hist, horse_names: dict, tracks=("Exeter", "Chepstow"), early: int = 5) -> str:
    """Harry (17 Dec), ONE rule: score each sire only on its stock's runs at the 10 STIFF tracks, made EARLY in
    their careers (within their first 5 jumps runs) - same code + trip band, any ground. Some sires' stock need a few
    years; this finds sires whose stock handle stiff tracks young. In each race at Exeter/Chepstow (2023+ racecards)
    back the early-career runner (first 5 jumps runs) with the best-scoring sire. 30-min Betfair price."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    carded = {r[0] for r in db.execute("SELECT race_id FROM cards")}
    runno: dict = {}  # (race, horse) -> how many jumps runs the horse had before this one
    names: dict = {}
    for hid, sq in seqs.items():
        c = 0
        for _dd, rid, _p, dstr, nm in sq:
            names[(rid, hid)] = (dstr, nm)
            if races[rid][2] in "HCB":
                runno[(rid, hid)] = c
                c += 1
    pick = np.zeros(n, bool)
    young = np.zeros(n, bool)
    agg: dict = {}  # (sire, code, band) -> [runs, wins, expected] - stiff tracks, early-career runs only
    order = sorted((r[0], rid) for rid, r in races.items() if r[2] in "HCB")
    picked = 0
    i0 = 0
    while i0 < len(order):
        day = order[i0][0]
        j0 = i0
        while j0 < len(order) and order[j0][0] == day:
            j0 += 1
        todays = [rid for _d, rid in order[i0:j0]]
        for rid in todays:
            r = races[rid]
            if r[6] not in tracks or rid not in carded or len(r[4]) < 4:
                continue
            key = (r[2], _band(r[8]))
            best, best_i = None, None
            for hid, *_ in r[4]:
                dn = names.get((rid, hid))
                if not dn or runno.get((rid, hid), 99) >= early:
                    continue
                i = idx.get((int(dn[0].replace("-", "")), dn[1]))
                if i is None:
                    continue
                young[i] = True
                a = agg.get((sire.get(hid),) + key)
                if not a or a[0] < 15:
                    continue
                score = (a[1] + 1) / (a[2] + 1)
                if best is None or score > best:
                    best, best_i = score, i
            if best_i is not None:
                pick[best_i] = True
                picked += 1
        for rid in todays:
            r = races[rid]
            fld = len(r[4])
            if fld < 2 or r[6] not in EXETER_GROUP:
                continue
            key = (r[2], _band(r[8]))
            for hid, p_, *_ in r[4]:
                s_ = sire.get(hid)
                if not s_ or runno.get((rid, hid), 99) >= early:
                    continue
                a = agg.setdefault((s_,) + key, [0, 0, 0.0])
                a[0] += 1
                a[1] += 1 if p_ == 1 else 0
                a[2] += 1 / fld
        i0 = j0
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    out = [f"ONE RULE - SIRE'S STOCK GOOD AT STIFF TRACKS EARLY IN THEIR CAREERS (first {early} jumps runs; same code "
           f"+ trip band, any ground) · {' + '.join(tracks)} · 2023+ racecards · {picked} races had a pick · bet at "
           "the 30-min Betfair price, 3/1-20/1",
           ln(band & young, f"(every runner in its first {early} jumps runs - baseline)", minn=20),
           ln(band & pick, "BEST SIRE for young horses at stiff tracks", years=True, minn=20),
           "  the picks by their 30-min price (all prices):"]
    y = o["won"].astype(bool)
    for lo, hi, lab in ((1.01, 2.0, "odds-on to evens"), (2.0, 4.0, "evens-3/1"), (4.0, 7.0, "3/1-6/1"),
                        (7.0, 11.0, "6/1-10/1"), (11.0, 21.01, "10/1-20/1"), (21.01, 1001, "over 20/1")):
        m = pick & (p30 >= lo) & (p30 < hi)
        k = int(m.sum())
        if k:
            pl = np.where(y[m], (p30[m] - 1) * 0.98, -1.0)
            out.append(f"    {lab:18} {k:4} picks · {int(y[m].sum())} won · ROI {pl.mean():+.0%}")
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


def run2(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    races, seqs = _career(hist.db, horse_names)
    f = hot_form_v2(races, seqs, o)
    ln = steam.reporter(o)
    p30 = o["p30"]
    out = [f"RULE 2 - HOT FORM v2 at EXETER-TYPE TRACKS ({', '.join(sorted(EXETER_GROUP))}) · jumps · bet at the "
           "30-min Betfair price, 3/1-20/1, 2016-26",
           "  in the last year our horse beat a horse whose NEXT run (at today's grade or better) ..."]
    for g in ("good", "soft", "heavy"):
        band = (p30 >= 4) & (p30 <= 21) & f["known"] & (f["going"] == g)
        out.append(f"  {g.upper()} GROUND{' (Harry: test this one)' if g == 'good' else ''}:")
        out.append(ln(band, "(every runner - baseline)"))
        out.append(ln(band & f["either"], "... WON, or was just beaten by a hot horse", years=g == "good"))
        out.append(ln(band & f["won"], "... won"))
        out.append(ln(band & f["justbeat_hot"] & ~f["won"], "... just beaten by a hot horse (didn't win)"))
        out.append(ln(band & f["justbeat_any"] & ~f["justbeat_hot"] & ~f["won"], "... just beaten, winner NOT hot"))
        out.append(ln(band & ~f["either"] & ~f["justbeat_any"], "... (no hot form at all)"))
    out.append(f"  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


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


def flat_bred(hist, horse_names: dict, tracks=tuple(sorted(SHARP_TEST))) -> str:
    """Harry 17 Dec: FLAT-BRED horses in novice hurdles at sharp tracks (speed should tell on a sharp track). A runner is
    flat-bred when its sire's stock have run mostly on the Flat - 50%+ of their runs (all races before that day, 20+
    runs). Novice / maiden / juvenile hurdles, no handicaps, 2023+ racecards, 30-min Betfair price."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    carded = {r[0] for r in db.execute("SELECT race_id FROM cards")}
    names = {}
    for hid, sq in seqs.items():
        for _dd, rid, _p, dstr, nm in sq:
            names[(rid, hid)] = (dstr, nm)
    scope = np.zeros(n, bool)
    share = np.full(n, np.nan)
    pscore = np.full(n, np.nan)  # Harry 17 Dec: sire score (same as rule E: code, trip band, ground) for each runner
    bestfb = np.zeros(n, bool)  # the best-scoring FLAT-BRED runner in the race (flat-breds ranked among themselves)
    agg2: dict = {}  # (sire, code, band, going) -> [runs, wins, expected]
    fbfrac = np.full(n, np.nan)  # Harry 17 Dec: share of the race's runners that are flat-bred (minority vs majority)
    juv = np.zeros(n, bool)
    # Harry 17 Dec: + PROMINENT racers - usual position from earlier runs' comments (led / prominent = 1-2, midfield 3,
    # held up 4), 2+ earlier runs with a style, any code. Style is only on file from 2024
    STY = {"F": 1, "P": 2, "M": 3, "H": 4}
    pace = np.full(n, np.nan)
    hstyles: dict = {}  # hid -> [(ord, style score)]
    for rid, r in races.items():
        for hid, _p, _o, st in r[4]:
            if st in STY:
                hstyles.setdefault(hid, []).append((r[0], STY[st]))
    for v in hstyles.values():
        v.sort()
    agg: dict = {}  # sire -> [runs, flat runs]
    order = sorted((r[0], rid) for rid, r in races.items())
    i0 = 0
    while i0 < len(order):
        day = order[i0][0]
        j0 = i0
        while j0 < len(order) and order[j0][0] == day:
            j0 += 1
        todays = [rid for _d, rid in order[i0:j0]]
        for rid in todays:
            r = races[rid]
            if r[6] not in tracks or rid not in carded or len(r[4]) < 4 or r[2] != "H" or not is_novice_race(r):
                continue
            rows_ = []
            nfb = 0
            for hid, *_ in r[4]:
                a_ = agg.get(sire.get(hid))
                if a_ and a_[0] >= 20 and a_[1] / a_[0] >= 0.5:
                    nfb += 1
            for hid, *_ in r[4]:
                dn = names.get((rid, hid))
                if not dn:
                    continue
                i = idx.get((int(dn[0].replace("-", "")), dn[1]))
                if i is None:
                    continue
                scope[i] = True
                fbfrac[i] = nfb / len(r[4])
                juv[i] = r[9] == "juvenile"
                b_ = agg2.get((sire.get(hid), r[2], _band(r[8]), r[7]))
                if b_ and b_[0] >= 20:
                    pscore[i] = (b_[1] + 1) / (b_[2] + 1)
                a_ = agg.get(sire.get(hid))
                if a_ and a_[0] >= 20 and a_[1] / a_[0] >= 0.5:
                    rows_.append(i)
                prev = [v for dd, v in hstyles.get(hid, ()) if dd < r[0]]
                if len(prev) >= 2:
                    pace[i] = sum(prev[-6:]) / len(prev[-6:])
                a = agg.get(sire.get(hid))
                if a and a[0] >= 20:
                    share[i] = a[1] / a[0]
            sc_ = [(pscore[j], j) for j in rows_ if not np.isnan(pscore[j])]
            if sc_:
                bestfb[max(sc_)[1]] = True
        for rid in todays:
            r = races[rid]
            fld = len(r[4])
            key2 = (r[2], _band(r[8]), r[7]) if r[2] in "HCB" else None
            for hid, p_, *_ in r[4]:
                s_ = sire.get(hid)
                if s_:
                    a = agg.setdefault(s_, [0, 0])
                    a[0] += 1
                    a[1] += r[2] == "F"
                    if key2 and fld >= 2:
                        b = agg2.setdefault((s_,) + key2, [0, 0, 0.0])
                        b[0] += 1
                        b[1] += 1 if p_ == 1 else 0
                        b[2] += 1 / fld
        i0 = j0
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    known = ~np.isnan(share)
    fb = known & (np.nan_to_num(share) >= 0.5)
    jb = known & (np.nan_to_num(share) < 0.2)
    out = [f"ONE RULE - FLAT-BRED in NOVICE HURDLES (sire's stock ran 50%+ of their races on the Flat, as-of, 20+ runs) · "
           f"{' + '.join(tracks)} · 2023+ racecards · bet at the 30-min Betfair price",
           ln(band & scope, "(every novice-hurdle runner 3/1-20/1 - baseline)", minn=20),
           ln(band & fb, "FLAT-BRED (50%+ of sire's stock runs on the Flat)", years=True, minn=20),
           ln(band & jb, "  jumps-bred (under 20% on the Flat) - compare", minn=20),
           ln((p30 >= 4) & (p30 <= 9) & fb, "  flat-bred 3/1-8/1", years=True, minn=10),
           ln((p30 > 9) & (p30 <= 21) & fb, "  flat-bred 8/1-20/1", years=True, minn=10),
           ln((p30 > 1) & (p30 < 4) & fb, "  flat-bred under 3/1", minn=10),
           "  FLAT-BRED + MONEY 60->30 MIN (shortened from the 60-min to the 30-min price, bet at the 30-min price):",
           *[ln(lo_ & fb & mv, f"  flat-bred {pl}, {lab}", years=yrs, minn=10)
             for pl, lo_ in (("3/1-8/1", (p30 >= 4) & (p30 <= 9)), ("3/1-20/1", band))
             for lab, mv, yrs in (
                 ("shortened 5%+", (o["p60"] > 1) & (o["p60"] >= p30 * 1.05), True),
                 ("shortened 10%+", (o["p60"] > 1) & (o["p60"] >= p30 * 1.10), True),
                 ("shortened 20%+", (o["p60"] > 1) & (o["p60"] >= p30 * 1.20), False),
                 ("steady (within 5%)", (o["p60"] > 1) & (o["p60"] < p30 * 1.05) & (o["p60"] > p30 / 1.05), False),
                 ("drifted 5%+", (o["p60"] > 1) & (o["p60"] <= p30 / 1.05), False))],
           ln(band & scope & (o["p60"] > 1) & (o["p60"] >= p30 * 1.10), "  (every runner 3/1-20/1 shortened 10%+ - compare)",
              minn=20),
           "  FLAT-BREDS SCORED ON PEDIGREE (sire score as rule E: stock's record in this code, trip band, ground):",
           ln(band & fb & (np.nan_to_num(pscore) > 1.5), "  any flat-bred, sire score above 1.5 (3/1-20/1)", years=True,
              minn=10),
           ln((p30 >= 4) & (p30 <= 9) & fb & (np.nan_to_num(pscore) > 1.5), "  any flat-bred, score above 1.5, 3/1-8/1",
              years=True, minn=10),
           ln(band & bestfb, "BEST-SCORING FLAT-BRED IN THE RACE (3/1-20/1)", years=True, minn=10),
           ln(band & bestfb & (np.nan_to_num(pscore) > 1.5), "BEST FLAT-BRED, SCORE ABOVE 1.5 (3/1-20/1)", years=True,
              minn=10),
           ln((p30 >= 4) & (p30 <= 9) & bestfb & (np.nan_to_num(pscore) > 1.5), "BEST FLAT-BRED, SCORE ABOVE 1.5, 3/1-8/1",
              years=True, minn=10),
           "  FLAT-BRED BY HOW MANY OF THE FIELD ARE FLAT-BRED (3/1-8/1 - the live rule G):",
           *[ln((p30 >= 4) & (p30 <= 9) & fb & (fbfrac >= lo) & (fbfrac < hi), f"  flat-bred, {lab} of field flat-bred",
                years=True, minn=10)
             for lo, hi, lab in ((0, 0.25, "under 25%"), (0.25, 0.5, "25-50%"), (0.5, 1.01, "half or more"))],
           ln((p30 >= 4) & (p30 <= 9) & fb & juv, "  flat-bred in JUVENILE hurdles", years=True, minn=10),
           ln((p30 >= 4) & (p30 <= 9) & fb & ~juv, "  flat-bred in novice / maiden hurdles (not juvenile)", years=True,
              minn=10),
           "  + RUNNING STYLE (usual position over its last runs - style on file from 2024 only):",
           ln(band & scope & ~np.isnan(pace), "  (every runner with a known style 3/1-20/1 - baseline)", minn=20),
           ln(band & scope & (np.nan_to_num(pace, nan=9) < 2.5), "  every PROMINENT runner (leads / races prominently)",
              minn=20),
           ln(band & fb & (np.nan_to_num(pace, nan=9) < 2.5), "FLAT-BRED + PROMINENT", years=True, minn=10),
           ln((p30 >= 4) & (p30 <= 9) & fb & (np.nan_to_num(pace, nan=9) < 2.5), "  flat-bred + prominent 3/1-8/1",
              years=True, minn=10),
           ln(band & fb & (np.nan_to_num(pace, nan=0) >= 2.5), "  flat-bred + midfield / held up - compare", minn=10),
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(o_ for o_ in out if o_)


# Harry 17 Dec 19:58: NOVICE CHASES at the stiff tracks - 5 to test, 5 kept back (drawn at random, seed 1712)
NCH_TEST = {"Carlisle", "Cheltenham", "Exeter", "Sandown", "Towcester"}
NCH_HOLDOUT = {"Ascot", "Chepstow", "Hexham", "Leicester", "Warwick"}


def novice_chase_switch(hist, horse_names: dict, tracks=tuple(sorted(NCH_TEST)), all_years: bool = False) -> str:
    """Harry 17 Dec: non-handicap novice / beginners chase at a stiff track. Rule = QUICK SWITCH (only 1-6 hurdle runs
    before its first chase) + PEDIGREE SUITS (sire's stock in chases at this trip band and ground score above 1.5, as
    rule E: (wins+1)/(expected+1), before that day, 20+ runs). 2023+ racecards, 30-min Betfair price."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    carded = {r[0] for r in db.execute("SELECT race_id FROM cards")}
    names, first_c, hrd_before = {}, {}, {}
    for hid, sq in seqs.items():
        for _dd, rid, _p, dstr, nm in sq:
            names[(rid, hid)] = (dstr, nm)
        runs = sorted((races[rid][0], races[rid][2]) for _dd, rid, *_ in sq if rid in races)
        fc = next((dd for dd, c in runs if c == "C"), None)
        if fc is not None:
            first_c[hid] = fc
            hrd_before[hid] = sum(1 for dd, c in runs if c == "H" and dd < fc)
    scope = np.zeros(n, bool)
    quick = np.zeros(n, bool)
    slow = np.zeros(n, bool)
    pscore = np.full(n, np.nan)
    agg: dict = {}
    order = sorted((r[0], rid) for rid, r in races.items())
    i0 = 0
    while i0 < len(order):
        day = order[i0][0]
        j0 = i0
        while j0 < len(order) and order[j0][0] == day:
            j0 += 1
        todays = [rid for _d, rid in order[i0:j0]]
        for rid in todays:
            r = races[rid]
            if (r[6] not in tracks or (rid not in carded and not all_years) or len(r[4]) < 4 or r[2] != "C"
                    or not is_novice_race(r)):
                continue
            key = (r[2], _band(r[8]), r[7])
            for hid, *_ in r[4]:
                dn = names.get((rid, hid))
                if not dn:
                    continue
                i = idx.get((int(dn[0].replace("-", "")), dn[1]))
                if i is None:
                    continue
                scope[i] = True
                hb = hrd_before.get(hid)
                if hb is not None:
                    quick[i] = 1 <= hb <= 6
                    slow[i] = hb >= 7
                a = agg.get((sire.get(hid),) + key)
                if a and a[0] >= 20:
                    pscore[i] = (a[1] + 1) / (a[2] + 1)
        for rid in todays:
            r = races[rid]
            if r[2] not in ("H", "C", "B"):
                continue
            fld = len(r[4])
            if fld < 2:
                continue
            key = (r[2], _band(r[8]), r[7])
            for hid, p_, *_ in r[4]:
                s_ = sire.get(hid)
                if s_:
                    a = agg.setdefault((s_,) + key, [0, 0, 0.0])
                    a[0] += 1
                    a[1] += 1 if p_ == 1 else 0
                    a[2] += 1 / fld
        i0 = j0
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    ped = np.nan_to_num(pscore) > 1.5
    out = [f"ONE RULE - NOVICE CHASE: QUICK SWITCH (1-6 hurdle runs before chasing) + PEDIGREE SUITS (sire's chase "
           f"score above 1.5 at this trip and ground) · {' + '.join(tracks)} · non-handicap novice / beginners chases · "
           f"{'ALL YEARS 2016+ (pedigree lines less clean before 2023)' if all_years else '2023+ racecards'} · "
           "bet at the 30-min Betfair price",
           ln(band & scope, "(every novice-chase runner 3/1-20/1 - baseline)", minn=20),
           ln(band & scope & quick, "  quick switch only (1-6 hurdle runs)", minn=20),
           ln(band & scope & slow, "  slow switch (7+ hurdle runs) - compare", minn=20),
           ln(band & scope & ped, "  pedigree suits only (score above 1.5)", minn=20),
           ln(band & scope & quick & ped, "QUICK SWITCH + PEDIGREE SUITS (the rule)", years=True, minn=10),
           ln((p30 >= 4) & (p30 <= 9) & scope & quick & ped, "  the rule at 3/1-8/1", years=True, minn=10),
           ln((p30 > 9) & (p30 <= 21) & scope & quick & ped, "  the rule at 8/1-20/1", years=True, minn=10),
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(x for x in out if x)


def chase_debut(hist, horse_names: dict, holdout: bool = False) -> str:
    """Harry 17 Dec: FIRST TIME OVER FENCES - non-handicap novice / beginners chase, the horse's first ever chase run.
    On the NON-stiff tracks (galloping + sharp): test = the 9 galloping + 14 sharp test tracks, kept back = Ffos Las,
    Wetherby, Uttoxeter + Taunton, Stratford, Catterick (never used for chases). All years 2016+, 30-min Betfair price."""
    t0 = time.time()
    db = hist.db
    gal = GALLOP_HOLDOUT if holdout else GALLOP_TEST
    shp = SHARP_HOLDOUT if holdout else SHARP_TEST
    tracks = gal | shp
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    scope = np.zeros(n, bool)
    debut = np.zeros(n, bool)
    second = np.zeros(n, bool)
    isgal = np.zeros(n, bool)
    for hid, sq in seqs.items():
        runs = sorted((races[rid][0], rid, dstr, nm) for _dd, rid, _p, dstr, nm in sq if rid in races)
        nch = 0
        for _ord, rid, dstr, nm in runs:
            r = races[rid]
            if r[2] != "C":
                continue
            if r[6] in tracks and len(r[4]) >= 4 and is_novice_race(r):
                i = idx.get((int(dstr.replace("-", "")), nm))
                if i is not None:
                    scope[i] = True
                    debut[i] = nch == 0
                    second[i] = nch == 1
                    isgal[i] = r[6] in gal
            nch += 1
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    out = [f"ONE RULE - FIRST TIME OVER FENCES (chase debut) in non-handicap novice / beginners chases · "
           f"{'KEPT-BACK' if holdout else 'TEST'} tracks: {' + '.join(sorted(tracks))} · all years 2016+ · "
           "bet at the 30-min Betfair price",
           ln(band & scope, "(every novice-chase runner 3/1-20/1 - baseline)", minn=20),
           ln(band & scope & debut, "CHASE DEBUT (first ever chase run)", years=True, minn=20),
           ln(band & scope & second, "  second chase run - compare", minn=20),
           ln(band & scope & ~debut & ~second, "  3+ chase runs - compare", minn=20),
           ln((p30 >= 4) & (p30 <= 9) & scope & debut, "  chase debut 3/1-8/1", years=True, minn=20),
           ln((p30 > 9) & (p30 <= 21) & scope & debut, "  chase debut 8/1-20/1", minn=20),
           ln((p30 > 1) & (p30 < 4) & scope & debut, "  chase debut under 3/1", minn=20),
           ln(band & scope & debut & isgal, "  chase debut, galloping tracks", minn=20),
           ln(band & scope & debut & ~isgal, "  chase debut, sharp tracks", minn=20),
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(x for x in out if x)


# Harry 17 Dec 20:50: chase debutants that should suit chasing - 7 stiff tracks to test, 3 kept for the LIVE test only
CHD_TEST = {"Ascot", "Carlisle", "Chepstow", "Exeter", "Hexham", "Leicester", "Warwick"}
CHD_LIVE = {"Cheltenham", "Sandown", "Towcester"}


def chase_debut_suits(hist, horse_names: dict, tracks=tuple(sorted(CHD_TEST)), by_hurdles: bool = False) -> str:
    """Harry 17 Dec: FIRST TIME OVER FENCES + SHOULD SUIT CHASING = the sire's stock do well over fences AT THIS TRIP
    (chases in the same trip band, any ground, all tracks, before that day, 20+ runs; score = (wins+1)/(expected+1),
    above 1.5 as rule E). Non-handicap novice / beginners chase at a stiff track, all years 2016+, 30-min price."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    names, nch_before, nh_before = {}, {}, {}
    for hid, sq in seqs.items():
        runs = sorted((races[rid][0], rid, dstr, nm) for _dd, rid, _p, dstr, nm in sq if rid in races)
        k = kh = 0
        for _o, rid, dstr, nm in runs:
            names[(rid, hid)] = (dstr, nm)
            if races[rid][2] == "C":
                nch_before[(rid, hid)] = k
                nh_before[(rid, hid)] = kh  # Harry 17 Dec: hurdle runs before this chase
                k += 1
            elif races[rid][2] == "H":
                kh += 1
    scope = np.zeros(n, bool)
    debut = np.zeros(n, bool)
    nhb = np.full(n, -1)
    pscore = np.full(n, np.nan)
    agg: dict = {}  # (sire, trip band) -> [chase runs, wins, expected]
    order = sorted((r[0], rid) for rid, r in races.items())
    i0 = 0
    while i0 < len(order):
        day = order[i0][0]
        j0 = i0
        while j0 < len(order) and order[j0][0] == day:
            j0 += 1
        todays = [rid for _d, rid in order[i0:j0]]
        for rid in todays:
            r = races[rid]
            if r[6] not in tracks or len(r[4]) < 4 or r[2] != "C" or not is_novice_race(r):
                continue
            for hid, *_ in r[4]:
                dn = names.get((rid, hid))
                i = idx.get((int(dn[0].replace("-", "")), dn[1])) if dn else None
                if i is None:
                    continue
                scope[i] = True
                debut[i] = nch_before.get((rid, hid)) == 0
                nhb[i] = nh_before.get((rid, hid), -1)
                a = agg.get((sire.get(hid), _band(r[8])))
                if a and a[0] >= 20:
                    pscore[i] = (a[1] + 1) / (a[2] + 1)
        for rid in todays:
            r = races[rid]
            fld = len(r[4])
            if r[2] != "C" or fld < 2:
                continue
            for hid, p_, *_ in r[4]:
                s_ = sire.get(hid)
                if s_:
                    a = agg.setdefault((s_, _band(r[8])), [0, 0, 0.0])
                    a[0] += 1
                    a[1] += 1 if p_ == 1 else 0
                    a[2] += 1 / fld
        i0 = j0
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    known = ~np.isnan(pscore)
    suits = np.nan_to_num(pscore) > 1.5
    if by_hurdles:
        out = [f"CHASE DEBUTANTS BY HOW MANY HURDLE RUNS BEFORE SWITCHING (looking for the big negatives) · "
               f"{' + '.join(tracks)} · non-handicap novice / beginners chases · all years 2016+ (hurdle runs counted "
               "from June 2014) · 30-min Betfair price, 3/1-20/1",
               ln(band & scope, "(every novice-chase runner - baseline)", minn=20),
               ln(band & scope & debut, "  every chase debutant", minn=20)]
        for lo, hi, lab in ((0, 0, "0 (no hurdle runs)"), (1, 2, "1-2"), (3, 4, "3-4"), (5, 6, "5-6"), (7, 9, "7-9"),
                            (10, 14, "10-14"), (15, 999, "15+")):
            out.append(ln(band & scope & debut & (nhb >= lo) & (nhb <= hi), f"  debut after {lab} hurdle runs",
                          years=True, minn=10))
        out.append(f"  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    out = [f"ONE RULE - CHASE DEBUT + SHOULD SUIT CHASING (sire's stock score above 1.5 over fences at this trip) · "
           f"{' + '.join(tracks)} · non-handicap novice / beginners chases · all years 2016+ · 30-min Betfair price",
           ln(band & scope, "(every novice-chase runner 3/1-20/1 - baseline)", minn=20),
           ln(band & scope & debut, "  every chase debutant", minn=20),
           ln(band & scope & debut & suits, "CHASE DEBUT + SUITS CHASING AT THE TRIP (the rule)", years=True, minn=10),
           ln(band & scope & debut & known & ~suits, "  chase debut, sire score 1.5 or below - compare", minn=10),
           ln(band & scope & ~debut & suits, "  NOT a debut but suits chasing - compare", minn=10),
           ln((p30 >= 4) & (p30 <= 9) & scope & debut & suits, "  the rule at 3/1-8/1", minn=10),
           ln((p30 > 9) & (p30 <= 21) & scope & debut & suits, "  the rule at 8/1-20/1", minn=10),
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(x for x in out if x)


def hot_g3(hist, horse_names: dict) -> str:
    """Harry 17 Dec 21:26: GRADE 3 HURDLE at a stiff track. The horse had a HOT run at a stiff track 2-4 runs ago
    (won, or beaten under 6 lengths). Hot = of the horses that finished IN FRONT of it (or, if it won, the 2nd and
    3rd), at least one went on within its next 3 runs to WIN, or to PLACE in a HIGHER grade than that race - counted
    only up to the day before today's race. Since then 1-3 runs that DIDN'T SUIT: every one at a non-stiff track or
    on different ground to today's. All years 2016+, 3/1-20/1, 30-min Betfair price."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    runs = {hid: sorted(sq) for hid, sq in seqs.items()}  # (ord, rid, pos, date, name)
    where = {(hid, s[1]): k for hid, sq in runs.items() for k, s in enumerate(sq)}

    def rival_ok(rhid, rid, before) -> tuple[bool, bool]:
        """(won or placed higher within next 3 runs, won within next 3 runs) - only runs before `before`."""
        k = where.get((rhid, rid))
        if k is None:
            return False, False
        lv = races[rid][1]
        good = won = False
        for o_, rid2, p2, *_ in runs[rhid][k + 1:k + 4]:
            if o_ >= before:
                break
            if p2 == 1:
                good = won = True
            lv2 = races[rid2][1]
            if p2 is not None and p2 <= 3 and lv is not None and lv2 is not None and lv2 < lv:
                good = True
        return good, won

    def hot(hid, rid, before) -> tuple[bool, bool]:
        r = races[rid]
        me = next((x for x in r[4] if x[0] == hid), None)
        if not me or me[1] is None:
            return False, False
        p, ovr = me[1], me[2]
        if p != 1 and (ovr is None or ovr >= 6):
            return False, False
        if p == 1:
            riv = [x[0] for x in r[4] if x[1] in (2, 3)]
        else:
            riv = [x[0] for x in r[4] if x[1] is not None and x[1] < p]
        if not riv:
            return False, False
        res = [rival_ok(x, rid, before) for x in riv]
        return any(g for g, _w in res), all(w for _g, w in res)

    scope = np.zeros(n, bool)
    hotrun = np.zeros(n, bool)
    rule = np.zeros(n, bool)
    strict = np.zeros(n, bool)
    for rid, r in races.items():
        if r[6] not in EXETER_GROUP or r[2] != "H" or r[1] != 3:
            continue
        T, gg = r[0], r[7]
        for hid, *_ in r[4]:
            k = where.get((hid, rid))
            if k is None:
                continue
            s = runs[hid][k]
            i = idx.get((int(s[3].replace("-", "")), s[4]))
            if i is None:
                continue
            scope[i] = True
            for back in (2, 3, 4):  # hot run 2-4 runs ago = 1-3 runs since
                if k - back < 0:
                    break
                hrid = runs[hid][k - back][1]
                hr = races[hrid]
                if hr[6] not in EXETER_GROUP or hr[2] not in ("H", "C"):
                    continue
                h_any, h_all = hot(hid, hrid, T)
                if not h_any:
                    continue
                hotrun[i] = True
                since = [races[runs[hid][j][1]] for j in range(k - back + 1, k)]
                if all(x[6] not in EXETER_GROUP or x[7] != gg for x in since):
                    rule[i] = True
                    strict[i] = strict[i] or h_all
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    out = ["ONE RULE - HOT FORM, GRADE 3 HURDLE at a stiff track: hot stiff-track run 2-4 runs ago (won or beaten under "
           "6L; a horse in front of it - or 2nd/3rd if it won - then won, or placed in a higher grade, within its next "
           "3 runs) + every run since at a non-stiff track or on different ground to today's · "
           f"{' + '.join(sorted(EXETER_GROUP))} · all years 2016+ · bet at the 30-min Betfair price",
           ln(band & scope, "(every Grade 3 hurdle runner 3/1-20/1 - baseline)", minn=20),
           ln(band & scope & hotrun, "  hot stiff-track run 2-4 runs ago (any runs since)", minn=10),
           ln(band & scope & hotrun & ~rule, "  hot run, but the runs since DID suit - compare", minn=10),
           ln(band & scope & rule, "HOT RUN + RUNS SINCE DIDN'T SUIT (the rule)", years=True, minn=10),
           ln(band & scope & strict, "  stricter: EVERY horse that beat it (or 2nd+3rd) won again", years=True, minn=10),
           ln((p30 >= 4) & (p30 <= 9) & scope & rule, "  the rule at 3/1-8/1", minn=10),
           ln((p30 > 9) & (p30 <= 21) & scope & rule, "  the rule at 8/1-20/1", minn=10),
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(x for x in out if x)


RUNNER_KEYS = ("horse_id", "horse", "position", "time", "weight_lbs", "ovr_btn", "btn")


def career_races(db, since: str = "2016-01-01", flat: bool = False) -> list[tuple[str, dict]]:
    """Harry 20 Dec: every race rebuilt from the stored horse careers (Racing API /v1/horses/{id}/results carries
    each run's time back to ~2016) plus the stored results, merged by race_id - runners pooled from every copy.
    Jumps only unless flat. Kept compact (1GB server)."""
    import json as _json
    from .careers import unpack
    from .factors import code as _code
    codes = ("H", "C", "B", "F") if flat else ("H", "C", "B")
    races: dict = {}

    def add(rc):
        rid = rc.get("race_id")
        day = str(rc.get("date") or rc.get("day") or "")[:10]
        if not rid or day < since or _code(str(rc.get("type") or "")) not in codes:
            return
        r = races.get(rid)
        if r is None:
            r = races[rid] = {"race_id": rid, "date": day, "course": rc.get("course"), "type": rc.get("type"),
                              "dist_f": rc.get("dist_f"), "going": rc.get("going"), "off": rc.get("off") or
                              rc.get("off_time"), "race_name": rc.get("race_name"),
                              "class": rc.get("race_class") or rc.get("class"), "runners": {},
                              "wtime": rc.get("winning_time_detail")}
        for rn in rc.get("runners") or []:
            h = rn.get("horse_id")
            if h and h not in r["runners"]:
                r["runners"][h] = {k: rn.get(k) for k in RUNNER_KEYS}
    from .careers import _ensure as _cens
    _cens(db)
    for _h, raw in db.execute("SELECT horse_id, raw FROM careers"):
        try:
            for rc in unpack(raw):
                add(rc)
        except Exception:  # noqa: BLE001
            continue
    for day, raw in db.execute("SELECT day, raw FROM races WHERE day >= ?", (since,)):
        rc = _json.loads(raw)
        rc.setdefault("date", day)
        add(rc)
    out = []
    for r in races.values():
        r["runners"] = list(r["runners"].values())
        out.append((r["date"], r))
    return out


def race_time_flags(db, tracks=EXETER_GROUP, flat: bool = False, source: str = "races",
                    walk: bool = False) -> list[dict]:
    """Harry 18 Dec: FAST / AVERAGE / SLOW flag for every jumps race at the stiff tracks with a winning time on file
    (results keep times for the last ~12 months). Per race: seconds per furlong (spf) of the winner. STANDARD = for
    each course + code, a straight line of spf against trip fitted on all its races. GOING ALLOWANCE = per meeting
    (course + day), the median of (spf - standard) over its races (3+ races, else 0). Rating = spf - standard -
    allowance (s/f; minus = fast). Flags by thirds of all ratings: fastest third FAST, slowest third SLOW."""
    import re
    import json as _json
    from .courses import _clean
    from .factors import code as _code

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None

    rows = []
    src = career_races(db, flat=flat) if source == "careers" else \
        ((d_, _json.loads(raw_)) for d_, raw_ in db.execute("SELECT day, raw FROM races"))
    for day, rc in src:
        crs = _clean(str(rc.get("course") or ""))
        c = _code(str(rc.get("type") or ""))
        if c == "F" and "(AW)" in str(rc.get("course") or ""):
            c = "A"  # Harry 19 Dec: all-weather Flat gets its own standards, apart from turf Flat at the same course
        if (tracks and crs not in tracks) or c not in (("H", "C", "B", "F", "A") if flat else ("H", "C", "B")):
            continue
        try:
            df = float(str(rc.get("dist_f") or "").rstrip("f"))
        except ValueError:
            continue
        w = next((r for r in rc.get("runners", []) if str(r.get("position")) == "1"), None)
        t = secs(w.get("time")) if w else None
        if not t or df <= 0:
            continue
        name = str(rc.get("race_name") or "")
        m_ = re.search(r"(\d)", str(rc.get("race_class") or rc.get("class") or ""))
        rows.append({"day": day, "course": crs, "code": c, "dist": df, "time": t, "spf": t / df,
                     "cls": int(m_.group(1)) if m_ else None,
                     "going": str(rc.get("going") or ""), "winner": str(w.get("horse") or ""), "race": name,
                     "off": str(rc.get("off") or rc.get("off_time") or ""), "race_id": rc.get("race_id"),
                     "hcap": "handicap" in name.lower(), "runners": rc.get("runners", [])})
    if walk:  # Harry 20 Dec: no look-ahead - each year's standards + class offsets fitted on EARLIER years only
        return _walk_ratings(rows, flat)
    # standard: per course + code, least squares spf = a + b * dist
    std = {}
    for key in {(r["course"], r["code"]) for r in rows}:
        xs = [(r["dist"], r["spf"]) for r in rows if (r["course"], r["code"]) == key]
        if len(xs) < 4:
            continue
        mx = sum(x for x, _ in xs) / len(xs)
        my = sum(y for _, y in xs) / len(xs)
        vx = sum((x - mx) ** 2 for x, _ in xs)
        b = sum((x - mx) * (y - my) for x, y in xs) / vx if vx else 0.0
        std[key] = (my - b * mx, b)
    for r in rows:
        a_b = std.get((r["course"], r["code"]))
        r["dev"] = r["spf"] - (a_b[0] + a_b[1] * r["dist"]) if a_b else None
    # Harry 18 Dec: CLASS - better horses run faster. Offset per code + class = median of (dev - meeting allowance)
    # over all stiff tracks; two passes so the allowance and the class offsets don't muddle each other
    clsoff: dict = {}
    for _pass in range(2):
        meet = {}
        for r in rows:
            if r["dev"] is not None:
                meet.setdefault((r["course"], r["day"]), []).append(r["dev"] - clsoff.get((r["code"], r["cls"]), 0.0))
        ga = {k: (sorted(v)[len(v) // 2] if len(v) >= 3 else 0.0) for k, v in meet.items()}
        by: dict = {}
        for r in rows:
            if r["dev"] is not None:
                by.setdefault((r["code"], r["cls"]), []).append(r["dev"] - ga[(r["course"], r["day"])])
        clsoff = {k: sorted(v)[len(v) // 2] for k, v in by.items() if len(v) >= 10}
    for r in rows:
        r["clsoff"] = clsoff.get((r["code"], r["cls"]), 0.0)
    meet = {}
    for r in rows:
        if r["dev"] is not None:
            meet.setdefault((r["course"], r["day"]), []).append(r["dev"] - r["clsoff"])
    for r in rows:
        d = meet.get((r["course"], r["day"]), [])
        r["ga"] = sorted(d)[len(d) // 2] if len(d) >= 3 else 0.0
        r["rating"] = None if r["dev"] is None else r["dev"] - r["clsoff"] - r["ga"]
    # thirds worked out separately for jumps and Flat, so adding the Flat leaves the jumps flags unchanged
    for fam in (("H", "C", "B"), ("F", "A")):
        rated = sorted(r["rating"] for r in rows if r["rating"] is not None and r["code"] in fam)
        if rated:
            lo, hi = rated[len(rated) // 3], rated[2 * len(rated) // 3]
            for r in rows:
                if r["code"] in fam:
                    x = r["rating"]
                    r["flag"] = "" if x is None else "FAST" if x <= lo else "SLOW" if x >= hi else "average"
    return rows


def _fit_std(rows) -> dict:
    std = {}
    acc: dict = {}
    for r in rows:
        acc.setdefault((r["course"], r["code"]), []).append((r["dist"], r["spf"]))
    for key, xs in acc.items():
        if len(xs) < 4:
            continue
        mx = sum(x for x, _ in xs) / len(xs)
        my = sum(y for _, y in xs) / len(xs)
        vx = sum((x - mx) ** 2 for x, _ in xs)
        b = sum((x - mx) * (y - my) for x, y in xs) / vx if vx else 0.0
        std[key] = (my - b * mx, b)
    return std


def _walk_ratings(rows, flat: bool) -> list[dict]:
    """Rate each year's races with standards and class offsets fitted on the years BEFORE it (the going allowance is
    still the day's own meeting - known once that day's racing is over). First year: no rating."""
    years = sorted({r["day"][:4] for r in rows})
    out = []
    for y in years:
        prior = [r for r in rows if r["day"][:4] < y]
        cur = [r for r in rows if r["day"][:4] == y]
        if len(prior) < 200:
            continue
        std = _fit_std(prior)

        def dev(r):
            a_b = std.get((r["course"], r["code"]))
            return r["spf"] - (a_b[0] + a_b[1] * r["dist"]) if a_b else None
        pdev = [(r, dev(r)) for r in prior]
        clsoff: dict = {}
        for _pass in range(2):
            meet: dict = {}
            for r, d in pdev:
                if d is not None:
                    meet.setdefault((r["course"], r["day"]), []).append(d - clsoff.get((r["code"], r["cls"]), 0.0))
            ga = {k: (sorted(v)[len(v) // 2] if len(v) >= 3 else 0.0) for k, v in meet.items()}
            by: dict = {}
            for r, d in pdev:
                if d is not None:
                    by.setdefault((r["code"], r["cls"]), []).append(d - ga[(r["course"], r["day"])])
            clsoff = {k: sorted(v)[len(v) // 2] for k, v in by.items() if len(v) >= 10}
        meet = {}
        for r in cur:
            r["dev"] = dev(r)
            r["clsoff"] = clsoff.get((r["code"], r["cls"]), 0.0)
            if r["dev"] is not None:
                meet.setdefault((r["course"], r["day"]), []).append(r["dev"] - r["clsoff"])
        for r in cur:
            d = meet.get((r["course"], r["day"]), [])
            r["ga"] = sorted(d)[len(d) // 2] if len(d) >= 3 else 0.0
            r["cls_tab"] = clsoff  # Harry 20 Dec: every class's par (fitted on earlier years) for the class-rise test
            r["rating"] = None if r["dev"] is None else r["dev"] - r["clsoff"] - r["ga"]
            r["flag"] = ""
        out += cur
    return out


def time_flags_report(hist, course: str | None = None, last: int = 25) -> str:
    rows = race_time_flags(hist.db)
    out = [f"RACE TIME FLAGS - stiff tracks, jumps, winning times on file (last ~12 months): {len(rows)} races. "
           "rating = seconds per furlong vs the course standard for that trip, after the day's going allowance "
           "and the class adjustment (minus = fast). FAST = quickest third, SLOW = slowest third (likely steady pace "
           "+ sprint finish)"]
    offs = sorted({(r["code"], r["cls"], r["clsoff"]) for r in rows if r["cls"]})
    out.append("  class adjustment (s/f vs average, minus = that class runs faster): " + " · ".join(
        f"{c}{k} {o:+.2f}" for c, k, o in offs))
    for kind, f in (("handicaps", lambda r: r["hcap"]), ("novice / maiden / other non-handicaps",
                                                         lambda r: not r["hcap"] and r["code"] != "B"),
                    ("bumpers", lambda r: r["code"] == "B")):
        g = [r for r in rows if f(r) and r.get("flag")]
        if g:
            out.append(f"  {kind}: {len(g)} races · FAST {sum(r['flag'] == 'FAST' for r in g) / len(g):.0%} · "
                       f"SLOW {sum(r['flag'] == 'SLOW' for r in g) / len(g):.0%}")
    pick = [r for r in rows if (course is None or r["course"].lower() == course.lower()) and r.get("flag")]
    pick.sort(key=lambda r: (r["day"], r["off"]), reverse=True)
    out.append(f"  most recent {min(last, len(pick))} races{' at ' + course if course else ''}:")
    for r in pick[:last]:
        out.append(f"  {r['day']} {r['course']:<10} {r['code']} {r['dist']:>4.1f}f {r['going'][:12]:<12} "
                   f"{int(r['time'] // 60)}:{r['time'] % 60:05.2f}  {r['rating']:+.2f} s/f (allowance {r['ga']:+.2f})"
                   f"  {r['flag']:<7}  C{r['cls'] or '?'}  {r['winner']} · {r['race'][:45]}")
    return "\n".join(out)


LB_SPF = 0.0075  # ~1.5lb a length, a length ~0.2s: each lb carried is worth ~0.0075 seconds per furlong
LB_SPF_FLAT = 0.013  # Flat: ~3lb a length at 5f, ~2lb at 1m, a length ~0.2s -> ~0.013 s/f a lb (base 9st)


def time_weight_rule(hist, horse_names: dict) -> str:
    """Harry 18 Dec: GOOD TIME CARRYING WEIGHT, then UP IN CLASS WITH LESS WEIGHT into a truly-run race.
    Good time = in one of its last 3 runs at the 10 stiff tracks (last 365 days), the horse's OWN time, adjusted for
    track + trip standard, class, the day's going allowance and the weight it carried (each lb over 11st = credit),
    was in the FASTEST THIRD of all such runs. Today: stiff track, same code, trip within 3f, HIGHER class, carrying
    LESS weight than that day, and 2+ runners in the field that usually lead / race prominently. Times are on file
    for the last ~12 months only, so this is a small first look. 30-min Betfair price, 3/1-20/1."""
    import json as _json
    from datetime import date as _date
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    hname = {hid: sq[-1][4] for hid, sq in seqs.items() if sq}
    STY = {"F": 1, "P": 2, "M": 3, "H": 4}
    hsty: dict = {}
    for r in races.values():
        for hid, _p, _o, st in r[4]:
            if st in STY:
                hsty.setdefault(hid, []).append((r[0], STY[st]))
    for v in hsty.values():
        v.sort()

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None

    rows = race_time_flags(db)
    figs = []  # every horse-run figure, for the fastest-third cut
    runs_by: dict = {}  # hid -> [(ordinal, off, fig, wt, cls, code, dist, rid)]
    for r in rows:
        ordn = _date.fromisoformat(r["day"][:10]).toordinal()
        r["ord"] = ordn
        for rn in r["runners"]:
            hid = rn.get("horse_id")
            try:
                wt = float(rn.get("weight_lbs"))
            except (TypeError, ValueError):
                wt = None
            th = secs(rn.get("time"))
            fig = None
            if r.get("rating") is not None and th and wt:
                fig = r["rating"] + (th / r["dist"] - r["spf"]) - LB_SPF * (wt - 154)
                figs.append(fig)
            if hid:
                runs_by.setdefault(hid, []).append((ordn, r["off"], fig, wt, r["cls"], r["code"], r["dist"], r["race_id"]))
    for v in runs_by.values():
        v.sort(key=lambda x: (x[0], x[1]))
    figs.sort()
    thr = figs[len(figs) // 3] if figs else -9.0
    scope = np.zeros(n, bool)
    cand = np.zeros(n, bool)
    cand5 = np.zeros(n, bool)
    strong = np.zeros(n, bool)
    for r in rows:
        if r["code"] not in ("H", "C") or len(r["runners"]) < 4:
            continue
        T = r["ord"]
        fronts = 0
        for rn in r["runners"]:
            prev = [v for dd, v in hsty.get(rn.get("horse_id"), ()) if dd < T][-6:]
            if len(prev) >= 2 and sum(prev) / len(prev) < 2.5:
                fronts += 1
        for rn in r["runners"]:
            hid = rn.get("horse_id")
            nm = hname.get(hid)
            i = idx.get((int(r["day"][:10].replace("-", "")), nm)) if nm else None
            if i is None:
                continue
            scope[i] = True
            strong[i] = fronts >= 2
            try:
                wt_now = float(rn.get("weight_lbs"))
            except (TypeError, ValueError):
                continue
            hist_ = [x for x in runs_by.get(hid, ()) if x[0] < T and x[0] >= T - 365][-3:]
            for dd, _off, fig, wt, cls, c, dist, _rid in hist_:
                if (fig is not None and fig <= thr and c == r["code"] and abs(dist - r["dist"]) <= 3 and cls and r["cls"]
                        and r["cls"] < cls and wt and wt_now < wt):
                    cand[i] = True
                    if wt - wt_now >= 5:
                        cand5[i] = True
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 >= 4) & (p30 <= 21)
    out = ["ONE RULE - GOOD TIME CARRYING WEIGHT -> UP IN CLASS WITH LESS WEIGHT, truly-run race · 10 stiff tracks · "
           f"hurdles + chases · own time adjusted for track/trip, class, going allowance and weight ({LB_SPF} s/f a lb), "
           "fastest third · times on file for the last ~12 months only · 30-min Betfair price",
           ln(band & scope, "(every stiff-track runner 3/1-20/1 in that window - baseline)", minn=20),
           ln(band & scope & strong, "  every runner in a race with 2+ front-runners - compare", minn=20),
           ln(band & cand, "  good time + up in class + less weight (any pace)", minn=10),
           ln(band & cand & ~strong, "  ... but under 2 front-runners today - compare", minn=10),
           ln(band & cand & strong, "THE RULE: + 2+ front-runners today", minn=10),
           ln(band & cand5 & strong, "  the rule with 5lb+ less weight", minn=10),
           ln((p30 >= 4) & (p30 <= 9) & cand & strong, "  the rule at 3/1-8/1", minn=10),
           f"  ({time.time() - t0:.0f}s)"]
    return "\n".join(x for x in out if x)


def race_times_card(hist, card: dict, last: int = 5, similar: bool = False) -> str:
    """Harry 18 Dec: one race on today's card - every runner's last runs (any jumps track, times on file for the last
    ~12 months) with the RACE pace (winner's time vs that track/trip standard, after class + the day's going
    allowance: FAST / avg / SLOW at +-0.30 s/f) and the horse's OWN time, also adjusted for the weight it carried.
    Seconds are over that race's trip; minus = quicker than normal."""
    from datetime import datetime as _dt

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None
    rows = race_time_flags(hist.db, tracks=None, flat=True)
    by: dict = {}
    for r in rows:
        for rn in r["runners"]:
            hid = rn.get("horse_id")
            if hid:
                by.setdefault(hid, []).append((r, rn))
    for v in by.values():
        v.sort(key=lambda x: (x[0]["day"], x[0]["off"]))
    out = [f"{card.get('course')} {card.get('off_time')} · {card.get('race_name')} · {card.get('race_class') or ''} · "
           f"{card.get('distance_f') or card.get('dist_f') or ''} · going {card.get('going')}",
           "  each past run: date track trip going class · pos/ran beaten · weight carried · RACE pace vs normal "
           "(winner) · OWN time vs normal · OWN time weight-adjusted (each lb over 11st jumps / 9st Flat = credit) · "
           "minus = quicker · F = turf Flat, A = all-weather"
           + (" · STIFF-TRACK RUNS ONLY" if similar else " · * = stiff track")]
    # Harry 19 Dec: likely pace - each runner's usual position over its last 6 runs with a style (from 2024)
    STY = {"F": 1, "P": 2, "M": 3, "H": 4}
    usual = {}
    for rn in card.get("runners") or []:
        hid = rn.get("horse_id")
        if not hid:
            continue
        sts = [STY[x[0]] for x in hist.db.execute(
            "SELECT ru.style FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse_id=? AND ru.style IN"
            " ('F','P','M','H') ORDER BY ra.date DESC LIMIT 6", (hid,))]
        if len(sts) >= 2:
            a = sum(sts) / len(sts)
            usual[hid] = ("LEADS" if a <= 1.6 else "prominent" if a < 2.5 else "midfield" if a < 3.3 else "held up",
                          sts.count(1))
    leaders = [rn.get("horse") for rn in card.get("runners") or [] if usual.get(rn.get("horse_id"), ("",))[0] == "LEADS"]
    proms = [rn.get("horse") for rn in card.get("runners") or []
             if usual.get(rn.get("horse_id"), ("",))[0] == "prominent"]
    pace = ("STRONG - 2+ natural leaders" if len(leaders) >= 2 else
            "EVEN - one leader with prominent company" if len(leaders) == 1 and len(proms) >= 2 else
            "STEADY - one lone leader" if len(leaders) == 1 else
            "UNCERTAIN - no natural leader, could be slow" if len(proms) <= 2 else "EVEN - no leader but several prominent")
    out.append(f"  LIKELY PACE: {pace} · leaders: {', '.join(leaders) or 'none'} · prominent: "
               f"{', '.join(proms) or 'none'} (usual position over last 6 runs, style on file from 2024)")
    for rn in card.get("runners") or []:
        hid = rn.get("horse_id")
        wt = rn.get("lbs") or rn.get("weight_lbs")
        claim = rn.get("jockey_claim") or rn.get("claim") or ""
        us = usual.get(hid)
        out.append(f"  {rn.get('horse')}  · today {rn.get('weight') or wt or '?'}"
                   f" · usually {us[0] if us else '?'}"
                   f"{' (claim ' + str(claim) + ')' if claim and str(claim) not in ('0', '') else ''}"
                   f" · OR {rn.get('ofr') or rn.get('or') or '-'}")
        allr = by.get(hid, [])
        if similar:  # Harry 18 Dec: only times at SIMILAR venues (the 10 stiff tracks) count
            allr = [x for x in allr if x[0]["course"] in EXETER_GROUP]
        hist_ = allr[-last:]
        if not hist_:
            out.append("     no timed runs " + ("at the stiff tracks " if similar else "") + "on file (last ~12 months)")
            continue
        for r, me in reversed(hist_):
            d = r["dist"]
            ru = len(r["runners"])
            pos = me.get("position")
            th = secs(me.get("time"))
            try:
                w_ = float(me.get("weight_lbs"))
            except (TypeError, ValueError):
                w_ = None
            fl = r["code"] in ("F", "A")
            cut = 0.12 if fl else 0.30  # Flat races are shorter and closer: +-0.12 s/f is about 3-4 lengths at 6f
            fmt = "{:+.1f}s" if fl else "{:+.0f}s"
            race_s = "" if r.get("rating") is None else fmt.format(r['rating'] * d) + " " + (
                "FAST" if r["rating"] <= -cut else "SLOW" if r["rating"] >= cut else "avg")
            own = own_w = ""
            if r.get("rating") is not None and th:
                od = r["rating"] + (th / d - r["spf"])
                own = fmt.format(od * d)
                if w_:
                    own_w = fmt.format((od - (LB_SPF_FLAT * (w_ - 126) if fl else LB_SPF * (w_ - 154))) * d)
            wst = f"{int(w_ // 14)}st{int(w_ % 14)}" if w_ else "?"
            stf = "*" if r["course"] in EXETER_GROUP else " "
            out.append(f"    {stf}{r['day'][:10]} {r['course'][:10]:<10} {r['code']} {d:>4.1f}f {r['going'][:12]:<12} "
                       f"C{r['cls'] or '?'} · {pos}/{ru} {me.get('btn') or '-'}L · {wst} · race {race_s or '-'} · "
                       f"own {own or '-'} · own w/adj {own_w or '-'}")
    return "\n".join(out)


_C_F = re.compile(r"^(led|made (all|most|virtually all|much)|disputed (the )?lead|dsptd|set (the )?(pace|strong pace)|"
                  r"jointly led|went clear early|tried to make all|soon led|always leading)")
_C_P = re.compile(r"^(prominent|chased (the )?(clear )?leaders?|chased|tracked (the )?leaders?|tracked|close up|"
                  r"pressed (the )?leaders?|handy|with leaders?|in touch with leaders?|raced prominently|chasing)")
_C_M = re.compile(r"^(midfield|mid-division|mid division|in touch|towards rear of midfield|raced in midfield|"
                  r"held up in midfield|held up in touch)")
_C_H = re.compile(r"^(held up|in rear|towards rear|behind|always behind|rear|last|dropped in|settled in rear|"
                  r"waited with|always in rear|outpaced in rear|slowly away and behind)")


def style_from_comment(c) -> str | None:
    """Harry 20 Dec: early running style from the in-running comment (Racing API careers, back to ~2016), so Rule H
    can be tested before 2024 (when styles start on file). Looks at the first two clauses: F led, P prominent /
    tracked / chased, M midfield / in touch, H held up / rear. Checked against the 2024+ styles in the report."""
    for cl in [x.strip().lower() for x in re.split(r"[,;]", str(c or ""))[:2]]:
        cl = re.sub(r"^(keen|keen early|took keen hold|free|slowly away|awkward start|jumped left|jumped right|"
                    r"not fluent \w+|hampered start|mistake \w+)\s*(and|,)?\s*", "", cl)
        if not cl:
            continue
        if re.match(r"^in touch with (the )?leaders?", cl):
            return "P"
        for st, rx in (("M", _C_M), ("F", _C_F), ("H", _C_H), ("P", _C_P)):
            if rx.match(cl):
                return st
    return None


def pace_test(hist, horse_names: dict, loose: bool = False, refine: bool = False, similar: bool = False,
              shorter: bool = False, strong: bool = False, baseline: bool = False, longrun: bool = False) -> str:
    """Harry 19 Dec: does the PACE of a race mean anything? Pace predicted BEFORE the race from each runner's usual
    position (last 6 runs with a style, 2+ needed - same as the race-times card: avg <=1.6 leads, <2.5 prominent,
    <3.3 midfield, else held up). Race pace: STRONG = 2+ natural leaders, STEADY = one lone leader, NO LEADER = none.
    For each pace x running style: winners vs the market's expectation (A/E) and ROI at the 30-min Betfair price,
    20/1 or shorter. Jumps and Flat separately; about a quarter of the tracks held back (fixed by name) for a blind
    check. Style is on file from 2024, so this covers mid-2024 on."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    names = {}
    for hid, sq in seqs.items():
        for _dd, rid, _p, dstr, nm in sq:
            names[(rid, hid)] = (dstr, nm)
    STY = {"F": 1, "P": 2, "M": 3, "H": 4}
    hstyles: dict = {}
    agree = [0, 0, 0, 0]  # both known, same style, led per file, led per comment+file
    if longrun:  # Harry 20 Dec: styles from the in-running COMMENTS in the careers (back to ~2016), not the 2024+ file
        from .careers import _ensure as _cens, unpack as _unp
        _cens(db)
        cst: dict = {}
        for _h, raw in db.execute("SELECT horse_id, raw FROM careers"):
            try:
                rcs = _unp(raw)
            except Exception:  # noqa: BLE001
                continue
            for rc in rcs:
                rid = rc.get("race_id")
                if rid not in races:
                    continue
                for rn in rc.get("runners") or []:
                    h_ = rn.get("horse_id")
                    if h_ and (rid, h_) not in cst:
                        st_ = style_from_comment(rn.get("comment"))
                        if st_:
                            cst[(rid, h_)] = st_
        for rid, r in races.items():
            for hid, _p, _o, st in r[4]:
                c_ = cst.get((rid, hid))
                if c_ and st in STY:
                    agree[0] += 1
                    agree[1] += c_ == st
                    agree[2] += st == "F"
                    agree[3] += st == "F" and c_ == "F"
                if c_:
                    hstyles.setdefault(hid, []).append((r[0], STY[c_]))
        del cst
    else:
        for rid, r in races.items():
            for hid, _p, _o, st in r[4]:
                if st in STY:
                    hstyles.setdefault(hid, []).append((r[0], STY[st]))
    for v in hstyles.values():
        v.sort()
    scen = np.zeros(n, np.int8)  # 1 strong, 2 steady (lone leader), 3 no leader
    sty = np.zeros(n, np.int8)   # 1 leads, 2 prominent, 3 midfield, 4 held up
    jumps = np.zeros(n, bool)
    flat = np.zeros(n, bool)
    held = np.zeros(n, bool)
    grp = np.zeros(n, "U10")  # Harry 19 Dec refine: track type of the race (stiff / galloping / sharp)

    def holdout(course: str) -> bool:
        return int(hashlib.md5(course.encode()).hexdigest(), 16) % 4 == 0
    hb_tracks: dict = {"J": set(), "F": set()}
    good: dict = {}   # Harry 19 Dec: hid -> [(ord, track type)] jumps runs in a NO-LEADER race where it won / was beaten 5L or less
    todo: list = []   # (i, hid, ord, track type) - runners to check for a similar good run BEFORE this race
    jwins: dict = {}  # Harry 19 Dec: hid -> [(ord, trip in furlongs)] of its jumps WINS (all years on file)
    for rid, r in races.items():
        if r[2] in "HC":
            for hid, p_, _ov, _st in r[4]:
                if p_ == 1 and r[8]:
                    jwins.setdefault(hid, []).append((r[0], float(r[8])))
    trip = np.zeros(n)
    # Harry 19 Dec baseline: EVERY jumps runner (race pace readable or not) - track type + held-back flag
    allj = np.zeros(n, bool)
    grp_all = np.zeros(n, "U10")
    held_all = np.zeros(n, bool)
    for rid, r in races.items():
        if len(r[4]) < 5 or r[2] not in "HCF":
            continue
        if baseline and r[2] in "HC":
            for hid, *_ in r[4]:
                dn = names.get((rid, hid))
                i = idx.get((int(dn[0].replace("-", "")), dn[1])) if dn else None
                if i is not None:
                    allj[i], grp_all[i], held_all[i] = True, r[5], holdout(r[6])
        cls_ = {}
        for hid, *_ in r[4]:
            prev = [v for dd, v in hstyles.get(hid, ()) if dd < r[0]]
            if len(prev) >= 2:
                a = sum(prev[-6:]) / len(prev[-6:])
                if loose:  # Harry 19 Dec: a natural leader = LED in 2+ of its last 6 runs with a style
                    led = sum(1 for v in prev[-6:] if v == 1)
                    cls_[hid] = 1 if led >= 2 else 2 if a < 2.5 else 3 if a < 3.3 else 4
                else:
                    cls_[hid] = 1 if a <= 1.6 else 2 if a < 2.5 else 3 if a < 3.3 else 4
        if len(cls_) < max(4, len(r[4]) * 0.6):
            continue  # pace can't be read if too few runners have a known style
        nl = sum(1 for c in cls_.values() if c == 1)
        sc = 1 if nl >= 2 else 2 if nl == 1 else 3
        if sc == 3 and r[2] in "HC":
            for hid, p_, ov_, _st in r[4]:
                if p_ is not None and (p_ == 1 or (ov_ is not None and ov_ <= 5)):
                    good.setdefault(hid, []).append((r[0], r[5]))
        ho = holdout(r[6])
        if ho:
            hb_tracks["F" if r[2] == "F" else "J"].add(r[6])
        for hid, c in cls_.items():
            dn = names.get((rid, hid))
            if not dn:
                continue
            i = idx.get((int(dn[0].replace("-", "")), dn[1]))
            if i is None:
                continue
            scen[i], sty[i], held[i] = sc, c, ho
            grp[i] = r[5]
            trip[i] = float(r[8] or 0)
            todo.append((i, hid, r[0], r[5]))
            jumps[i] = r[2] in "HC"
            flat[i] = r[2] == "F"
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 > 1) & (p30 <= 21)
    if longrun:  # Harry 20 Dec: Rule H over every year, styles read from the comments
        ruleh = jumps & (scen == 3) & (sty == 2) & (grp == "sharp") & (p30 > 9) & (p30 <= 21)
        yr = np.asarray(o["day"]) // 10000
        out = ["RULE H OVER THE YEARS - jumps, SHARP track, NO NATURAL LEADER (no runner led in 2+ of its last 6 runs), "
               "back the PROMINENT racers at 8/1-20/1 (30-min Betfair price) · running styles read from the in-running "
               "COMMENTS (careers, ~2016 on) instead of the 2024+ style file · test v held-back tracks",
               f"  comment v style file check (2024+ runs with both): {agree[0]} runs · same style "
               f"{agree[1] / max(agree[0], 1):.0%} · of the runs the file says LED, comments also say led "
               f"{agree[3] / max(agree[2], 1):.0%}",
               "\nRULE H, all years:", ln(ruleh & ~held, "  test", minn=30), ln(ruleh & held, "  HELD-BACK", minn=20),
               "\nBEFORE 2024 (never seen when Rule H was built - the real out-of-sample check):",
               ln(ruleh & (yr < 2024) & ~held, "  test", minn=30), ln(ruleh & (yr < 2024) & held, "  HELD-BACK", minn=20),
               "\n2024 on (the period Rule H was found in):",
               ln(ruleh & (yr >= 2024) & ~held, "  test", minn=30), ln(ruleh & (yr >= 2024) & held, "  HELD-BACK", minn=20),
               "\nBy year (test + held-back together):"]
        for y_ in sorted({int(v) for v in yr[ruleh]}):
            out.append(ln(ruleh & (yr == y_), f"  {y_}", years=False, minn=15))
        pb = jumps & (grp == "sharp") & (p30 > 9) & (p30 <= 21)
        out += ["\nCompare - sharp jumps 8/1-20/1, pace readable (all years):",
                ln(pb & (scen == 3) & (sty == 3) & ~held, "  no leader, MIDFIELD - test", minn=30),
                ln(pb & (scen == 3) & (sty == 4) & ~held, "  no leader, HELD UP - test", minn=30),
                ln(pb & (scen != 3) & (sty == 2) & ~held, "  prominent, but a leader in the race - test", minn=30),
                f"\n  ({time.time() - t0:.0f}s)"]
        return "\n".join(x for x in out if x)
    if baseline:  # Harry 19 Dec: is Rule H's edge the PACE, or just "sharp jumps tracks at 8/1-20/1" in general?
        pb = (p30 > 9) & (p30 <= 21)
        sh = pb & (grp_all == "sharp")
        sh2 = pb & (grp == "sharp")
        SN2 = {1: "STRONG pace", 2: "STEADY (lone leader)", 3: "NO LEADER"}
        out = [("LEADER = LED IN 2+ OF ITS LAST 6 RUNS (loose)" if loose else "LEADER = strict (avg 1.6 or under)"),
               "BASELINE CHECK - SHARP jumps tracks, 8/1-20/1 at 30 min: is Rule H the pace angle, or sharp tracks in "
               "general? · test v held-back tracks",
               "\n1. EVERY jumps runner at sharp tracks, 8/1-20/1 (any pace, any style):",
               ln(allj & sh & ~held_all, "  every runner - test tracks", years=True, minn=50),
               ln(allj & sh & held_all, "  every runner - HELD-BACK tracks", years=True, minn=30),
               ln(allj & pb & (grp_all != "sharp") & ~held_all, "  (other tracks, every runner - test, compare)", minn=50),
               "\n2. BY RACE PACE (every running style):"]
        for sc_ in (3, 2, 1):
            out.append(ln(jumps & sh2 & (scen == sc_) & ~held, f"  {SN2[sc_]} - test tracks", minn=50))
            out.append(ln(jumps & sh2 & (scen == sc_) & held, f"  {SN2[sc_]} - HELD-BACK tracks", minn=30))
        out.append("\n3. NO-LEADER RACES BY RUNNING STYLE (prominent = Rule H):")
        for s_, lab in ((2, "PROMINENT (Rule H)"), (3, "midfield"), (4, "held up")):
            out.append(ln(jumps & sh2 & (scen == 3) & (sty == s_) & ~held, f"  {lab} - test tracks", minn=50))
            out.append(ln(jumps & sh2 & (scen == 3) & (sty == s_) & held, f"  {lab} - HELD-BACK tracks", minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if shorter:  # Harry 19 Dec: prominent in a no-leader jumps race + has WON over a SHORTER trip (speed to quicken)
        won_sh = np.zeros(n, bool)
        won_any = np.zeros(n, bool)
        for i, hid, od, _g in todo:
            prev = [d for o2, d in jwins.get(hid, ()) if o2 < od]
            won_any[i] = bool(prev)
            won_sh[i] = trip[i] > 0 and any(d <= trip[i] - 2 for d in prev)
        base = jumps & (scen == 3) & (sty == 2)
        sb = (grp == "sharp") & (p30 > 9) & (p30 <= 21)
        out = [("LEADER = LED IN 2+ OF ITS LAST 6 RUNS (loose)" if loose else "LEADER = strict (avg 1.6 or under)"),
               "PACE TEST - JUMPS, NO NATURAL LEADER, PROMINENT racers: HAS IT WON OVER A SHORTER TRIP? = an earlier "
               "jumps WIN at least 2f shorter than today (speed for a slow-run race) · 30-min Betfair price · test v "
               "held-back tracks"]
        for title, m0, mn in (("\nALL TRACKS, 20/1 or shorter:", band, (50, 30)),
                              ("\nSHARP TRACKS, 8/1-20/1 (the Rule H candidate):", sb, (30, 20))):
            out.append(title)
            for lab, m in (("WON OVER 2f+ SHORTER", won_sh), ("won before, but not 2f+ shorter", won_any & ~won_sh),
                           ("never won over jumps", ~won_any)):
                out.append(ln(base & m0 & m & ~held, f"  {lab} - test tracks", years=True, minn=mn[0]))
                out.append(ln(base & m0 & m & held, f"  {lab} - HELD-BACK tracks", years=True, minn=mn[1]))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if similar:  # Harry 19 Dec: prominent in a no-leader jumps race + has RUN WELL in similar conditions before
        sim = np.zeros(n, bool)
        for i, hid, od, g_ in todo:
            sim[i] = any(o2 < od and g2 == g_ for o2, g2 in good.get(hid, ()))
        base = jumps & (scen == 3) & (sty == 2)
        sb = (grp == "sharp") & (p30 > 9) & (p30 <= 21)
        out = [("LEADER = LED IN 2+ OF ITS LAST 6 RUNS (loose)" if loose else "LEADER = strict (avg 1.6 or under)"),
               "PACE TEST - JUMPS, NO NATURAL LEADER, PROMINENT racers: HAS IT RUN WELL IN SIMILAR CONDITIONS? = an "
               "earlier jumps run (since 2024) at the SAME TRACK TYPE in a race with NO NATURAL LEADER where it won or was "
               "beaten 5 lengths or less · 30-min Betfair price · test v held-back tracks",
               "\nALL TRACKS, 20/1 or shorter:",
               ln(base & band & sim & ~held, "  RAN WELL IN SIMILAR - test tracks", years=True, minn=50),
               ln(base & band & sim & held, "  RAN WELL IN SIMILAR - HELD-BACK tracks", years=True, minn=30),
               ln(base & band & ~sim & ~held, "  not (compare) - test tracks", minn=50),
               ln(base & band & ~sim & held, "  not (compare) - HELD-BACK tracks", minn=30),
               "\nSHARP TRACKS, 8/1-20/1 (the best split so far):",
               ln(base & sb & sim & ~held, "  RAN WELL IN SIMILAR - test tracks", years=True, minn=30),
               ln(base & sb & sim & held, "  RAN WELL IN SIMILAR - HELD-BACK tracks", years=True, minn=20),
               ln(base & sb & ~sim & ~held, "  not (compare) - test tracks", minn=30),
               ln(base & sb & ~sim & held, "  not (compare) - HELD-BACK tracks", minn=20),
               ln(base & sb & ~held, "  (all of them, for reference) - test tracks", minn=30),
               ln(base & sb & held, "  (all of them, for reference) - HELD-BACK tracks", minn=20),
               f"\n  ({time.time() - t0:.0f}s)"]
        return "\n".join(x for x in out if x)
    if refine:  # Harry 19 Dec: where is the jumps no-leader / prominent edge concentrated?
        # --strong: the opposite - STRONG pace (2+ natural leaders), back the HELD-UP horses
        base = jumps & (scen == 1) & (sty == 4) if strong else jumps & (scen == 3) & (sty == 2)
        out = [("LEADER = LED IN 2+ OF ITS LAST 6 RUNS (loose)" if loose else "LEADER = strict (avg 1.6 or under)"),
               ("PACE TEST - REFINE: JUMPS, STRONG PACE (2+ natural leaders), back the HELD-UP horses" if strong else
                "PACE TEST - REFINE: JUMPS, NO NATURAL LEADER, back the PROMINENT racers")
               + " · 30-min Betfair price · test tracks v held-back tracks (a split only counts if it holds on both)",
               ln(base & band & ~held, "ALL (20/1 or shorter) - test tracks", minn=50),
               ln(base & band & held, "ALL (20/1 or shorter) - HELD-BACK tracks", minn=30),
               "\nBY TRACK TYPE (20/1 or shorter):"]
        for g_, lab in (("stiff", "STIFF"), ("galloping", "GALLOPING"), ("sharp", "SHARP")):
            out.append(ln(base & band & (grp == g_) & ~held, f"  {lab} - test tracks", minn=50))
            out.append(ln(base & band & (grp == g_) & held, f"  {lab} - HELD-BACK tracks", minn=30))
        out.append("\nBY PRICE (30 min before the off):")
        for lo, hi, lab in ((1, 4, "under 3/1"), (4, 9, "3/1-8/1"), (9, 21, "8/1-20/1")):
            pm = (p30 > lo) & (p30 <= hi) if lo > 1 else (p30 > 1) & (p30 < 4)
            if lo == 4:
                pm = (p30 >= 4) & (p30 <= 9)
            out.append(ln(base & pm & ~held, f"  {lab} - test tracks", years=True, minn=50))
            out.append(ln(base & pm & held, f"  {lab} - HELD-BACK tracks", years=True, minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    SN = {1: "STRONG PACE (2+ natural leaders)", 2: "STEADY (one lone leader)", 3: "NO LEADER (likely slow)"}
    STN = {1: "leaders", 2: "prominent", 3: "midfield", 4: "held up"}
    out = [("LEADER = LED IN 2+ OF ITS LAST 6 RUNS (loose)\n" if loose else "LEADER = nearly always leads (avg 1.6 or "
            "under, strict)\n") + f"PACE TEST - pace read before the race from each runner's usual position · 30-min "
           f"Betfair price, 20/1 or "
           f"shorter · A/E = winners / what the market expected (above 1 = the market underrates them)",
           f"  held-back tracks (blind check): jumps {', '.join(sorted(hb_tracks['J'])) or '-'} · Flat "
           f"{', '.join(sorted(hb_tracks['F'])) or '-'}"]
    for cname, cm in (("JUMPS (hurdles + chases)", jumps), ("FLAT (turf + all-weather)", flat)):
        out.append(f"\n{cname}")
        out.append(ln(band & cm & (scen > 0) & ~held, "every runner, test tracks (baseline)", minn=50))
        for sc in (1, 2, 3):
            out.append(f"  {SN[sc]}: races' share of runners "
                       f"{(cm & (scen == sc)).sum() / max(1, (cm & (scen > 0)).sum()):.0%}")
            for s_ in (1, 2, 3, 4):
                m = band & cm & (scen == sc) & (sty == s_)
                out.append(ln(m & ~held, f"  {STN[s_]} - test tracks", minn=50))
                out.append(ln(m & held, f"  {STN[s_]} - HELD-BACK tracks", minn=30))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def time_best_test(hist, horse_names: dict, combo: bool = False, pace: bool = False, quality: bool = False,
                   longrun: bool = False, filters: bool = False, final: bool = False, heldup: bool = False,
                   strongrun: bool = False, midshape: str = "") -> str:
    """Harry 19 Dec: do the race TIMES pick winners the market misses? Every jumps race with times on file (results
    keep times for the last ~12 months). Each runner's figure for a past run = the race's pace rating (winner v the
    track/trip standard, after class + the day's going) + its own time behind the winner, adjusted for weight carried
    (as the race-times card). Minus = quicker. For today's race, each runner's BEST figure from its last 5 timed runs
    before today; the runner with the best figure in the race is the 'time pick'. Also the version using only runs at
    the SAME TRACK TYPE as today. Needs 3+ runners with a figure and half the field. 30-min Betfair price, test v
    held-back tracks (same split as the pace test)."""
    import hashlib
    from .courses import group as _grp
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None
    if longrun:  # Harry 20 Dec: years of times from the careers, standards fitted on earlier years only
        rows = [r for r in race_time_flags(db, tracks=None, source="careers", walk=True)
                if r["code"] in ("H", "C") and r.get("rating") is not None]
    else:
        rows = [r for r in race_time_flags(db, tracks=None) if r["code"] in ("H", "C") and r.get("rating") is not None]
    rows.sort(key=lambda r: (r["day"], r["off"]))
    from datetime import date as _date, timedelta as _td
    figs: dict = {}  # hid -> [(day, fig, track type)]
    pscen_: dict = {}  # Harry 21 Dec: race_id -> pace of that race (1 strong, 2 one leader, 3 no leader), saved baseline
    if strongrun:
        try:
            pscen_ = dict(db.execute("SELECT race_id, scen FROM pace_races"))
        except Exception:  # noqa: BLE001 - run rules --pacebase first
            pscen_ = {}
    srank = np.zeros(n, np.int8)   # Harry 21 Dec: rank on similar-track times from STRONG-PACE races only
    fastpace = np.zeros(n, np.int8)  # pace of the race where the similar-track pick ran its best time
    best = np.full(n, np.nan)
    bestsim = np.full(n, np.nan)
    rank = np.zeros(n, np.int8)       # 1 = best figure in the race, 2 = second ...
    ranksim = np.zeros(n, np.int8)
    gapsim = np.full(n, np.nan)       # similar-track pick: seconds better than the 2nd-best similar-track figure
    ranksim2 = np.zeros(n, np.int8)   # Harry 20 Dec: same SHAPE AND PROFILE (e.g. sharp-undulating), not just group
    gapsim2 = np.full(n, np.nan)
    from .courses import detail as _det
    rgrp = np.zeros(n, "U10")         # Harry 20 Dec: today's track group (sharp / galloping / stiff)
    hb2 = np.zeros(n, bool)           # Harry 20 Dec: HALF the tracks held back (fixed by name)
    rdet = np.zeros(n, "U24")         # Harry 21 Dec: today's track SHAPE (e.g. sharp-undulating)
    tscen = np.zeros(n, np.int8)      # Harry 19 Dec: today's predicted pace (1 strong, 2 lone leader, 3 no leader)
    qclose = np.zeros(n, bool)        # the pick's fast similar-track run: won or beaten 5L or less
    qhot = np.zeros(n, np.int8)       # 1 the horse that beat it won next time, 2 it didn't, 3 pick won itself, 0 unknown
    runs_by: dict = {}
    for r_ in rows:
        for rn in r_["runners"]:
            if rn.get("horse_id"):
                runs_by.setdefault(rn["horse_id"], []).append((r_["day"][:10], str(rn.get("position") or "").strip()))
    hsty: dict = {}
    if pace:  # usual position from earlier runs (style on file from 2024): led 1, prominent 2, midfield 3, held up 4
        S4 = {"F": 1, "P": 2, "M": 3, "H": 4}
        for hid_, d_, st_ in db.execute("SELECT ru.horse_id, ra.date, ru.style FROM runs ru JOIN races2 ra USING(race_id)"
                                        " WHERE ru.style IN ('F','P','M','H') ORDER BY ra.date"):
            hsty.setdefault(hid_, []).append((str(d_)[:10], S4[st_]))
    gap = np.full(n, np.nan)          # how much better than the 2nd-best figure (seconds over the trip)
    held = np.zeros(n, bool)

    def holdout(course: str) -> bool:
        return int(hashlib.md5(course.encode()).hexdigest(), 16) % 4 == 0
    i_day = 0
    while i_day < len(rows):
        day = rows[i_day]["day"][:10]
        j = i_day
        while j < len(rows) and rows[j]["day"][:10] == day:
            j += 1
        cut365 = (_date.fromisoformat(day) - _td(days=365)).isoformat()
        for r in rows[i_day:j]:  # score today's races from runs BEFORE today
            g_ = _grp(r["course"], "Hurdle")
            g2_ = _det(r["course"], "Hurdle")
            field = r["runners"]
            sc, scs, ids, simrun, scs2 = {}, {}, {}, {}, {}
            sstr: dict = {}
            for rn in field:
                hid = rn.get("horse_id")
                prev = [x for x in figs.get(hid, ()) if cut365 <= x[0] < day][-5:]  # last 5 timed runs, past year
                if prev:
                    sc[hid] = min(x[1] for x in prev)
                    sim = [x for x in prev if x[2] == g_]
                    if sim:
                        bx = min(sim, key=lambda x: x[1])
                        scs[hid] = bx[1]
                        simrun[hid] = bx
                    sst = [x[1] for x in sim if len(x) > 6 and x[6] == 1]
                    if sst:
                        sstr[hid] = min(sst)
                    sim2 = [x[1] for x in prev if x[5] == g2_]
                    if sim2:
                        scs2[hid] = min(sim2)
                nm = horse_names.get(hid) or _norm(rn.get("horse") or "")
                i = idx.get((int(day.replace("-", "")), nm))
                if i is not None:
                    ids[hid] = i
            if len(sc) < max(3, len(field) / 2):
                continue
            sc_pace = 0
            if pace:  # same reading as the pace test / rule H (loose: a leader led in 2+ of its last 6 runs)
                cls_ = {}
                for rn in field:
                    prev_s = [v for d_, v in hsty.get(rn.get("horse_id"), ()) if d_ < day][-6:]
                    if len(prev_s) >= 2:
                        cls_[rn.get("horse_id")] = 1 if prev_s.count(1) >= 2 else 2
                if len(cls_) >= max(4, len(field) * 0.6):
                    nl = sum(1 for c in cls_.values() if c == 1)
                    sc_pace = 1 if nl >= 2 else 2 if nl == 1 else 3
            order = sorted(sc, key=lambda h: sc[h])
            for k, hid in enumerate(order):
                i = ids.get(hid)
                if i is None:
                    continue
                best[i], rank[i], held[i] = sc[hid], k + 1, holdout(r["course"])
                rgrp[i], hb2[i] = g_, int(hashlib.md5(r["course"].encode()).hexdigest(), 16) % 2 == 0
                rdet[i] = g2_ or ""
                tscen[i] = sc_pace
                if k == 0 and len(order) > 1:
                    gap[i] = (sc[order[1]] - sc[hid]) * r["dist"]
            if len(scs) >= 3:
                os_ = sorted(scs, key=lambda h: scs[h])
                for k, hid in enumerate(os_):
                    i = ids.get(hid)
                    if i is not None:
                        bestsim[i], ranksim[i] = scs[hid], k + 1
                        if k == 0:
                            gapsim[i] = (scs[os_[1]] - scs[hid]) * r["dist"]
                            bx = simrun[hid]
                            fastpace[i] = bx[6] if len(bx) > 6 else 0
                            qclose[i] = bx[3]
                            wk = bx[4]
                            if wk and wk[1] == hid:
                                qhot[i] = 3  # it WON that race itself
                            elif wk:  # did the horse that beat it win its NEXT run (before today)?
                                nxt = [p_ for d2, p_ in runs_by.get(wk[1], ()) if wk[0] < d2 < day][:1]
                                qhot[i] = 0 if not nxt else (1 if nxt[0] == "1" else 2)
            if len(scs2) >= 3:
                o2 = sorted(scs2, key=lambda h: scs2[h])
                for k, hid in enumerate(o2):
                    i = ids.get(hid)
                    if i is not None:
                        ranksim2[i] = k + 1
                        if k == 0:
                            gapsim2[i] = (scs2[o2[1]] - scs2[hid]) * r["dist"]
            if strongrun and len(sstr) >= 2:
                for k, hid in enumerate(sorted(sstr, key=lambda h: sstr[h])):
                    i = ids.get(hid)
                    if i is not None:
                        srank[i] = k + 1
        for r in rows[i_day:j]:  # then add today's runs to the horses' figures
            g_ = _grp(r["course"], "Hurdle")
            g2_ = _det(r["course"], "Hurdle")
            d = r["dist"]
            wn = next((x for x in r["runners"] if str(x.get("position") or "").strip() == "1"), None)
            wkey = (day, wn.get("horse_id")) if wn else None  # Harry 19 Dec: who beat it - did that winner win again?
            for rn in r["runners"]:
                th = secs(rn.get("time"))
                try:
                    w_ = float(rn.get("weight_lbs"))
                except (TypeError, ValueError):
                    w_ = None
                if th and w_ and rn.get("horse_id"):
                    fig = r["rating"] + (th / d - r["spf"]) - LB_SPF * (w_ - 154)
                    pos_ = str(rn.get("position") or "").strip()
                    try:
                        ovb = float(str(rn.get("ovr_btn") or rn.get("btn") or "").replace("-", "") or "nan")
                    except ValueError:
                        ovb = float("nan")
                    close_ = pos_ == "1" or (ovb == ovb and ovb <= 5)
                    figs.setdefault(rn["horse_id"], []).append((day, fig, g_, close_, wkey, g2_,
                                                                pscen_.get(r.get("race_id"), 0)))
        i_day = j
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 > 1) & (p30 <= 21)
    scope = ~np.isnan(best)
    if midshape:  # Harry 21 Dec: MIDFIELD runners at one track shape + a good weight-adjusted time
        bst = np.zeros(n, np.int8)
        idx_ = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
        try:
            for d_, hid_, hn_, st_r in db.execute(
                    "SELECT pr.date, ru.horse_id, ru.horse, pn.sty FROM pace_runners pn JOIN pace_races pr"
                    " USING(race_id) JOIN runs ru ON ru.race_id = pn.race_id AND ru.horse_id = pn.horse_id"):
                i = idx_.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid_) or _norm(hn_ or "")))
                if i is not None:
                    bst[i] = st_r
        except Exception:  # noqa: BLE001 - run rules --pacebase first
            pass
        check = {"sharp-undulating": "sharp-flat", "sharp-flat": "sharp-undulating",
                 "galloping-flat": "galloping-undulating", "galloping-undulating": "galloping-flat"}.get(midshape, "")
        b = (p30 > 1) & (p30 <= 51) & (bst == 3)
        out = [f"MIDFIELD + GOOD WEIGHT-ADJUSTED TIME - {midshape} tracks (check: {check}) · midfield = usual position "
               "in its last 6 runs · time = best figure in its last 5 timed runs (past year), weight-adjusted, "
               "walk-forward standards · ranked within today's race · jumps · up to 50/1 · CLV v BSP",
               f"  midfield runners here with a time figure: {(b & (rdet == midshape) & (rank > 0)).sum()}"]
        for lab, m in (("midfield, ALL (reference)", b),
                       ("MIDFIELD + QUICKEST at similar tracks (THE IDEA)", b & (ranksim == 1)),
                       ("midfield + top 3 at similar tracks", b & (ranksim >= 1) & (ranksim <= 3)),
                       ("midfield + quickest on ANY track", b & (rank == 1)),
                       ("midfield + top 3 on any track", b & (rank >= 1) & (rank <= 3)),
                       ("midfield, NOT top 3 on any track", b & (rank > 3))):
            out.append(f"\n{lab}:")
            out.append(ln(m & (rdet == midshape), f"  {midshape}", years=True, minn=30))
            out.append(ln(m & (rdet == check), f"  {check} (check)", years=True, minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if strongrun:  # Harry 21 Dec: GOOD TIMES IN STRONG-PACE RACES at similar tracks (times from truly-run races)
        yr = np.asarray(o["day"]) // 10000
        hb2_ = hb2
        b = band & (yr >= 2025)
        out = ["GOOD TIME IN A STRONG-PACE RACE AT A SIMILAR TRACK - jumps · time figure = its best in the last 5 timed "
               "runs (past year) at tracks of the same type, weight-adjusted, walk-forward standards · STRONG PACE = 2+ "
               "natural leaders in THAT race (saved pace baseline) · 2025-26 (pace readable) · 20/1 or shorter · "
               "HALF the tracks held back",
               f"  runners with a strong-pace similar-track time: {(b & (srank > 0)).sum()} of {(b & (ranksim > 0)).sum()}"
               " with any similar-track time"]
        for lab, m in (("reference: Rule I pick (quickest at similar tracks, any race)", ranksim == 1),
                       ("QUICKEST on STRONG-PACE times only", srank == 1),
                       ("Rule I pick whose best time came in a STRONG-pace race", (ranksim == 1) & (fastpace == 1)),
                       ("Rule I pick whose best time came in a NO-LEADER race", (ranksim == 1) & (fastpace == 3)),
                       ("Rule I pick whose best time came with ONE leader", (ranksim == 1) & (fastpace == 2))):
            out.append(f"\n{lab}:")
            out.append(ln(b & m & ~hb2_, "  test", years=False, minn=30))
            out.append(ln(b & m & hb2_, "  HELD-BACK", years=False, minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if heldup:  # Harry 20 Dec: off the pace baseline - HELD-UP horses with good times at similar (same-group) tracks
        bsc = np.zeros(n, np.int8)
        bst = np.zeros(n, np.int8)
        idx_ = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
        try:
            q_ = db.execute("SELECT pr.date, ru.horse_id, ru.horse, pr.scen, pn.sty FROM pace_runners pn JOIN pace_races pr"
                            " USING(race_id) JOIN runs ru ON ru.race_id = pn.race_id AND ru.horse_id = pn.horse_id")
            for d_, hid_, hn_, sc_r, st_r in q_:
                i = idx_.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid_) or _norm(hn_ or "")))
                if i is not None:
                    bsc[i], bst[i] = sc_r, st_r
        except Exception:  # noqa: BLE001 - baseline not built yet
            pass
        base = band & (bst == 4) & (rgrp == "sharp")
        out = ["HELD-UP + GOOD TIME AT SIMILAR TRACKS - off the saved pace baseline (rules --pacebase) · jumps, SHARP "
               "tracks · time = its best figure (last 5 timed runs, past year, weight-adjusted, walk-forward standards) "
               "at tracks of the same group · 30-min Betfair price, 20/1 or shorter · HALF the tracks held back by name",
               f"  held-up runners on file with a pace read: {(bst == 4).sum()}"]
        for lab, pm in (("STRONG PACE", bsc == 1), ("ANY PACE (reference)", bsc > 0)):
            out.append(f"\n== {lab} ==")
            for lab2, m in (("all held-up", base & pm),
                            ("held-up, QUICKEST in the race at similar tracks", base & pm & (ranksim == 1)),
                            ("held-up, top 3 at similar tracks", base & pm & (ranksim >= 1) & (ranksim <= 3)),
                            ("held-up, NOT top 3 at similar tracks", base & pm & (ranksim > 3)),
                            ("held-up, no similar-track time", base & pm & (ranksim == 0))):
                out.append(f"\n{lab2}:")
                out.append(ln(m & ~hb2, "  test", years=False, minn=30))
                out.append(ln(m & hb2, "  HELD-BACK", years=False, minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if longrun and filters:  # Harry 20 Dec: side filters, chosen on 2019-24; 2025-26 locked away until --final
        yr = np.asarray(o["day"]) // 10000
        lto_, _hp, _g = lto_arrays(db, horse_names, o)
        r1 = band & (ranksim == 1) & (np.nan_to_num(gapsim) >= 3)
        r2 = band & (ranksim2 == 1) & (np.nan_to_num(gapsim2) >= 3)
        combos = (("A  rule I as is (same track GROUP, 3s+ clear)", r1),
                  ("B  rule I, no last-time-out winners", r1 & ~lto_),
                  ("C  same SHAPE + PROFILE tracks (e.g. sharp-undulating), 3s+ clear", r2),
                  ("D  same shape + profile, no LTO winners", r2 & ~lto_))
        per = (yr <= 2024) & (yr >= 2019)
        out = ["RULE I SIDE FILTERS - Harry's two filters, fixed before looking: no last-time-out winners, and the fast "
               "time at a track of the same SHAPE AND PROFILE · 20/1 or shorter, 30-min Betfair price · walk-forward "
               "standards (no look-ahead)",
               "DEVELOPMENT PERIOD 2019-2024 (pick on these) - 2025-26 locked away" if not final else
               "FINAL CHECK 2025-2026 - opened once, after choosing on 2019-24"]
        if final:
            per = yr >= 2025
        for lab, m in combos:
            out.append(f"\n{lab}:")
            out.append(ln(m & per & ~held, "  test tracks", minn=30))
            out.append(ln(m & per & held, "  HELD-BACK tracks", minn=20))
            if not final:
                won_ = o["won"].astype(bool)
                cells = []
                for y_ in range(2019, 2025):
                    my = m & per & (yr == y_)
                    k_ = int(my.sum())
                    roi_ = np.where(won_[my], (p30[my] - 1) * 0.98, -1.0).mean() * 100 if k_ else 0.0
                    cells.append(f"{y_} {roi_:+.0f}% n{k_}")
                out.append("  by year (all tracks): " + " · ".join(cells))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if longrun:  # Harry 20 Dec: rule I over every season we have prices + times for
        sim_clear = (ranksim == 1) & (np.nan_to_num(gapsim) >= 3)
        yr = np.asarray(o["day"]) // 10000
        out = ["TIMES TEST - RULE I OVER THE YEARS · times rebuilt from the horse careers · track standards + class "
               "offsets fitted on EARLIER years only (no look-ahead) · last 5 timed runs within a year · similar-track "
               "pick clear by 3s+, 20/1 or shorter at the 30-min Betfair price · test v held-back tracks",
               f"  races with a time figure: {len(rows)} ({rows[0]['day'][:10] if rows else '-'} to "
               f"{rows[-1]['day'][:10] if rows else '-'})",
               "\nRULE I, all years:", ln(band & sim_clear & ~held, "  test", minn=30),
               ln(band & sim_clear & held, "  HELD-BACK", minn=20),
               "\nRULE I by year (test + held-back together, then each):"]
        for y_ in sorted({int(v) for v in yr[band & sim_clear]}):
            m_ = band & sim_clear & (yr == y_)
            out.append(ln(m_, f"  {y_} all", years=False, minn=15))
            out.append(ln(m_ & ~held, f"  {y_} test", years=False, minn=15))
            out.append(ln(m_ & held, f"  {y_} HELD-BACK", years=False, minn=15))
        lto_, _hp, _g = lto_arrays(db, horse_names, o)  # Harry 20 Dec: rule I without last-time-out winners
        out.append("\nRULE I WITHOUT LAST-TIME-OUT WINNERS (Harry: LTO winners are overbet):")
        out.append(ln(band & sim_clear & ~lto_ & ~held, "  did NOT win LTO - test", minn=30))
        out.append(ln(band & sim_clear & ~lto_ & held, "  did NOT win LTO - HELD-BACK", minn=20))
        out.append(ln(band & sim_clear & lto_ & ~held, "  WON LTO - test", minn=30))
        out.append(ln(band & sim_clear & lto_ & held, "  WON LTO - HELD-BACK", minn=20))
        for y_ in sorted({int(v) for v in yr[band & sim_clear & ~lto_]}):
            out.append(ln(band & sim_clear & ~lto_ & (yr == y_), f"  not LTO winner, {y_}", years=False, minn=15))
        out.append("\nRULE I by price, all years:")
        out.append(ln(band & sim_clear & (p30 <= 9) & ~held, "  up to 8/1 test", years=False, minn=30))
        out.append(ln(band & sim_clear & (p30 <= 9) & held, "  up to 8/1 HELD-BACK", years=False, minn=20))
        out.append(ln(band & sim_clear & (p30 > 9) & ~held, "  8/1-20/1 test", years=False, minn=30))
        out.append(ln(band & sim_clear & (p30 > 9) & held, "  8/1-20/1 HELD-BACK", years=False, minn=20))
        out.append("\nreference - similar-track pick, any margin:")
        out.append(ln(band & (ranksim == 1) & ~held, "  test", minn=30))
        out.append(ln(band & (ranksim == 1) & held, "  HELD-BACK", minn=20))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if quality:  # Harry 19 Dec: was the fast run a GOOD run - close up, or beaten by a horse that won again?
        sim_clear = (ranksim == 1) & (np.nan_to_num(gapsim) >= 3)
        out = ["TIMES TEST - RULE I (similar-track pick, clear by 3s+) split by the QUALITY of the fast run it's picked on "
               "· CLOSE = won it or beaten 5 lengths or less · HOT = the horse that beat it won its next run · 30-min "
               "Betfair price, 20/1 or shorter · test v held-back tracks",
               "\nRULE I, all (reference):",
               ln(band & sim_clear & ~held, "  test", minn=30), ln(band & sim_clear & held, "  HELD-BACK", minn=20)]
        for lab, m in (("fast run was CLOSE (won / beaten 5L or less)", qclose),
                       ("fast run was NOT close (beaten more than 5L)", ~qclose),
                       ("it WON the fast run itself", qhot == 3),
                       ("beaten in it, the WINNER WON AGAIN next time (hot)", qhot == 1),
                       ("beaten in it, the winner did NOT win next time", qhot == 2),
                       ("beaten in it, winner hasn't run since", qhot == 0),
                       ("CLOSE or HOT (won it / within 5L / winner won again)", qclose | (qhot == 1))):
            out.append(f"\n{lab}:")
            out.append(ln(band & sim_clear & m & ~held, "  test", years=False, minn=30))
            out.append(ln(band & sim_clear & m & held, "  HELD-BACK", minn=20))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if pace:  # Harry 19 Dec: does a strongly-run race suit the horse with the quickest times?
        sim_clear = (ranksim == 1) & (np.nan_to_num(gapsim) >= 3)
        SN = {1: "STRONG pace (2+ natural leaders)", 2: "STEADY (one lone leader)", 3: "NO LEADER (likely slow)"}
        out = ["TIMES TEST - BY TODAY'S PREDICTED PACE: does a strongly run race suit the horse with the quickest "
               "times? · 30-min Betfair price, 20/1 or shorter · test v held-back tracks"]
        for lab, m in (("SIMILAR-TRACK PICK, CLEAR BY 3s+ (Rule I candidate)", sim_clear),
                       ("similar-track pick, any margin", ranksim == 1), ("time pick, any track", rank == 1)):
            out.append(f"\n{lab}:")
            for sc_ in (1, 2, 3):
                out.append(ln(band & m & (tscen == sc_) & ~held, f"  {SN[sc_]} - test", minn=30))
                out.append(ln(band & m & (tscen == sc_) & held, f"  {SN[sc_]} - HELD-BACK", minn=20))
            out.append(ln(band & m & (tscen == 0), "  (pace couldn't be read - too few styles)", minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if combo:  # Harry 19 Dec: time pick at SIMILAR tracks that is also CLEAR by 3s+ - by price, on BOTH track sets
        sim_clear = (ranksim == 1) & (np.nan_to_num(gapsim) >= 3)
        out = ["TIMES TEST - COMBO: time pick at SIMILAR tracks (same track type) that is CLEAR by 3s+ over the next "
               "best similar-track figure · 30-min Betfair price · test v held-back tracks"]
        for lab, m in (("SIMILAR-TRACK PICK, CLEAR BY 3s+ (the combo)", sim_clear),
                       ("similar-track pick, not clear (compare)", (ranksim == 1) & ~sim_clear),
                       ("similar-track pick, any margin", ranksim == 1),
                       ("pick clear by 3s+, any track", (rank == 1) & (np.nan_to_num(gap) >= 3))):
            out.append(f"\n{lab}:")
            out.append(ln(band & m & ~held, "  20/1 or shorter - test", minn=50))
            out.append(ln(band & m & held, "  20/1 or shorter - HELD-BACK", minn=30))
            for lo, hi, pl in ((1, 4, "under 3/1"), (4, 9, "3/1-8/1"), (9, 21, "8/1-20/1")):
                pm = ((p30 > 1) & (p30 < 4)) if lo == 1 else ((p30 >= 4) & (p30 <= 9)) if lo == 4 else \
                    ((p30 > 9) & (p30 <= 21))
                out.append(ln(pm & m & ~held, f"  {pl} - test", minn=30))
                out.append(ln(pm & m & held, f"  {pl} - HELD-BACK", minn=20))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    out = ["TIMES TEST - JUMPS, race times on file (last ~12 months) · each runner's BEST weight-adjusted figure from its "
           "last 5 timed runs · 'time pick' = best figure in the race · 30-min Betfair price, 20/1 or shorter · test v "
           "held-back tracks",
           ln(band & scope & ~held, "every runner with a figure (baseline) - test", minn=50)]
    for lab, m in (("TIME PICK (best figure in the race)", rank == 1), ("2nd best figure", rank == 2),
                   ("3rd best figure", rank == 3), ("4th or worse", rank >= 4),
                   ("TIME PICK, clear by 3s+ over the 2nd", (rank == 1) & (np.nan_to_num(gap) >= 3)),
                   ("TIME PICK AT SIMILAR TRACKS (same track type)", ranksim == 1)):
        out.append(f"\n{lab}:")
        out.append(ln(band & m & ~held, "  test tracks", years=False, minn=50))
        out.append(ln(band & m & held, "  HELD-BACK tracks", minn=30))
        out.append(ln((p30 > 1) & (p30 < 4) & m & ~held, "  under 3/1 - test", minn=30))
        out.append(ln((p30 >= 4) & (p30 <= 9) & m & ~held, "  3/1-8/1 - test", minn=30))
        out.append(ln((p30 > 9) & (p30 <= 21) & m & ~held, "  8/1-20/1 - test", minn=30))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def time_figs_today(db, hids: set, day: str) -> dict:
    """Harry 19 Dec rule I (live): for each horse_id in `hids`, its last 5 timed JUMPS runs before `day` as
    [(figure, track type, close, hot)] - figure as time_best_test (race pace rating + own time behind the winner,
    weight-adjusted, s/f, minus = quicker); close = won or beaten 5L or less; hot = 3 won it, 1 the winner won its
    next run, 2 it didn't, 0 not run since."""
    from .courses import group as _grp

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None
    rows = [r for r in race_time_flags(db, tracks=None) if r["code"] in ("H", "C") and r.get("rating") is not None
            and r["day"][:10] < day]
    rows.sort(key=lambda r: (r["day"], r["off"]))
    runs_by: dict = {}
    for r in rows:
        for rn in r["runners"]:
            if rn.get("horse_id"):
                runs_by.setdefault(rn["horse_id"], []).append((r["day"][:10], str(rn.get("position") or "").strip()))
    out: dict = {}
    for r in rows:
        d = r["dist"]
        g_ = _grp(r["course"], "Hurdle")
        wn = next((x for x in r["runners"] if str(x.get("position") or "").strip() == "1"), None)
        for rn in r["runners"]:
            hid = rn.get("horse_id")
            if hid not in hids:
                continue
            th = secs(rn.get("time"))
            try:
                w_ = float(rn.get("weight_lbs"))
            except (TypeError, ValueError):
                w_ = None
            if not (th and w_):
                continue
            fig = r["rating"] + (th / d - r["spf"]) - LB_SPF * (w_ - 154)
            pos_ = str(rn.get("position") or "").strip()
            try:
                ovb = float(str(rn.get("ovr_btn") or rn.get("btn") or "").replace("-", "") or "nan")
            except ValueError:
                ovb = float("nan")
            close_ = pos_ == "1" or (ovb == ovb and ovb <= 5)
            hot = 0
            if wn and wn.get("horse_id") == hid:
                hot = 3
            elif wn and wn.get("horse_id"):
                nxt = [p_ for d2, p_ in runs_by.get(wn["horse_id"], ()) if r["day"][:10] < d2 < day][:1]
                hot = 0 if not nxt else (1 if nxt[0] == "1" else 2)
            out.setdefault(hid, []).append((fig, g_, close_, hot))
    return {h: v[-5:] for h, v in out.items()}


def flat_time_test(hist, horse_names: dict) -> str:
    """Harry 19 Dec: the rule I idea on the FLAT. Each runner's figure for a past run = race pace rating (winner v the
    course+surface/trip standard, after class + the day's going) + its own time behind the winner, weight-adjusted
    (LB_SPF_FLAT s/f a lb over 9st). Today: each runner's best figure from its last 5 timed Flat runs before today
    ('time pick'), and the version using only runs on the SAME SURFACE and TRACK TYPE ('similar-track pick'). Needs
    3+ runners with a figure and half the field. Split turf v all-weather, sprints (up to 6.5f) v 7f+, and by how
    clear the pick is (1s+, 2s+). 30-min Betfair price, 20/1 or shorter, test v held-back tracks."""
    import hashlib
    from .courses import group as _grp
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None

    def tkey(r):  # similar = same surface + same track type
        c = r["code"]
        return c, _grp(r["course"] + (" (AW)" if c == "A" else ""), "Flat")
    rows = [r for r in race_time_flags(db, tracks=None, flat=True) if r["code"] in ("F", "A") and r.get("rating") is not None]
    rows.sort(key=lambda r: (r["day"], r["off"]))
    figs: dict = {}
    rank = np.zeros(n, np.int8)
    ranksim = np.zeros(n, np.int8)
    gap = np.full(n, np.nan)
    gapsim = np.full(n, np.nan)
    aw = np.zeros(n, bool)
    sprint = np.zeros(n, bool)
    held = np.zeros(n, bool)
    scored = np.zeros(n, bool)

    def holdout(course: str) -> bool:
        return int(hashlib.md5(course.encode()).hexdigest(), 16) % 4 == 0
    i_day = 0
    while i_day < len(rows):
        day = rows[i_day]["day"][:10]
        j = i_day
        while j < len(rows) and rows[j]["day"][:10] == day:
            j += 1
        for r in rows[i_day:j]:
            k_ = tkey(r)
            field = r["runners"]
            sc, scs, ids = {}, {}, {}
            for rn in field:
                hid = rn.get("horse_id")
                prev = [x for x in figs.get(hid, ()) if x[0] < day][-5:]
                if prev:
                    sc[hid] = min(x[1] for x in prev)
                    sim = [x[1] for x in prev if x[2] == k_]
                    if sim:
                        scs[hid] = min(sim)
                nm = horse_names.get(hid) or _norm(rn.get("horse") or "")
                i = idx.get((int(day.replace("-", "")), nm))
                if i is not None:
                    ids[hid] = i
            if len(sc) < max(3, len(field) / 2):
                continue
            order = sorted(sc, key=lambda h: sc[h])
            for k, hid in enumerate(order):
                i = ids.get(hid)
                if i is None:
                    continue
                rank[i], held[i], scored[i] = k + 1, holdout(r["course"]), True
                aw[i], sprint[i] = r["code"] == "A", r["dist"] <= 6.5
                if k == 0 and len(order) > 1:
                    gap[i] = (sc[order[1]] - sc[hid]) * r["dist"]
            if len(scs) >= 3:
                os_ = sorted(scs, key=lambda h: scs[h])
                for k, hid in enumerate(os_):
                    i = ids.get(hid)
                    if i is not None:
                        ranksim[i] = k + 1
                        if k == 0:
                            gapsim[i] = (scs[os_[1]] - scs[hid]) * r["dist"]
        for r in rows[i_day:j]:
            k_ = tkey(r)
            d = r["dist"]
            for rn in r["runners"]:
                th = secs(rn.get("time"))
                try:
                    w_ = float(rn.get("weight_lbs"))
                except (TypeError, ValueError):
                    w_ = None
                if th and w_ and rn.get("horse_id"):
                    fig = r["rating"] + (th / d - r["spf"]) - LB_SPF_FLAT * (w_ - 126)
                    figs.setdefault(rn["horse_id"], []).append((day, fig, k_))
        i_day = j
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 > 1) & (p30 <= 21) & scored
    gs, g_ = np.nan_to_num(gapsim), np.nan_to_num(gap)
    out = ["FLAT TIMES TEST - rule I idea on the Flat · figures weight-adjusted (9st base) · 30-min Betfair price, "
           "20/1 or shorter · test v held-back tracks · times on file for the last ~12 months"]

    def blk(title, m):
        out.append(f"\n{title}:")
        out.append(ln(band & m & ~held, "  test", years=False, minn=30))
        out.append(ln(band & m & held, "  HELD-BACK", minn=20))
    blk("time pick, any track (reference)", rank == 1)
    blk("SIMILAR-TRACK PICK (same surface + track type), any margin", ranksim == 1)
    blk("similar-track pick, 1s+ clear", (ranksim == 1) & (gs >= 1))
    blk("similar-track pick, 2s+ clear", (ranksim == 1) & (gs >= 2))
    blk("time pick, any track, 1s+ clear", (rank == 1) & (g_ >= 1))
    for lab, m in (("TURF", ~aw), ("ALL-WEATHER", aw)):
        for lab2, m2 in (("sprints 5-6f", sprint), ("7f+", ~sprint)):
            blk(f"similar-track pick 1s+ clear - {lab} {lab2}", (ranksim == 1) & (gs >= 1) & m & m2)
    sim1 = (ranksim == 1) & (gs >= 1)
    blk("similar-track pick 1s+ clear - 8/1-20/1 only", sim1 & (p30 > 9))
    blk("similar-track pick 1s+ clear - up to 8/1", sim1 & (p30 <= 9))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)



def _wsecs(t) -> float | None:
    """'6m 0.26s' / '4:3.21' / '243.2' -> seconds."""
    t = str(t or "").strip()
    m = re.match(r"^(?:(\d+)m)?\s*([\d.]+)s$", t)
    if m:
        return int(m.group(1) or 0) * 60 + float(m.group(2))
    try:
        if ":" in t:
            a, b = t.split(":")
            return int(a) * 60 + float(b)
        return float(t) if t else None
    except ValueError:
        return None


def _going_band(g: str) -> str:
    g = re.sub(r"\(.*?\)", "", str(g or "")).strip().lower()
    for k in ("heavy", "soft to heavy", "good to soft", "yielding", "soft", "good to firm", "firm", "good"):
        if g.startswith(k) or g == k:
            return {"yielding": "good to soft"}.get(k, k)
    return g or "?"


def similar_nh_tracks(course: str) -> list[str]:
    """Harry 20 Dec: jumps tracks like this one - SHARP / V Sharp / Tight AND the same profile (Fakenham: tight +
    UNDULATING, so only sharp undulating tracks). UK and Irish (geegeez tables in courses)."""
    from .courses import IRE, UK
    SH = ("Sharp", "V Sharp", "Tight")
    prof0 = UK.get((course.title(), "NH"), IRE.get(course.title(), ("", "Undulating")))[1]
    out = [c for (c, k), (shape, prof) in UK.items() if k == "NH" and shape in SH and prof == prof0]
    out += [c for c, (shape, prof) in IRE.items() if shape in SH and prof == prof0]
    if course.title() not in out:
        out.append(course.title())
    return sorted(out)


def course_times(db, course: str, since: str = "2016-01-01", similar: bool = False) -> str:
    """Harry 20 Dec: average WINNING time at one course, by race type, trip and going (all years on file, from the
    stored results + the horse careers). Winning time per race = the results' winning time, else the winner's time."""
    import statistics as _st
    from .courses import _clean
    from .factors import code as _code
    if similar:
        return _similar_times(db, course, since)
    want = _clean(course).lower()
    grp: dict = {}
    for day, rc in career_races(db, since=since, flat=True):
        if _clean(str(rc.get("course") or "")).lower() != want:
            continue
        t = _wsecs(rc.get("wtime"))
        if not t:
            w = next((r for r in rc["runners"] if str(r.get("position")) == "1"), None)
            t = _wsecs(w.get("time")) if w else None
        try:
            df = float(str(rc.get("dist_f") or "").rstrip("f"))
        except ValueError:
            continue
        if not t or df <= 0:
            continue
        c = _code(str(rc.get("type") or ""))
        grp.setdefault(({"H": "Hurdle", "C": "Chase", "B": "Bumper", "F": "Flat"}.get(c, c), df,
                        _going_band(rc.get("going"))), []).append((t, day[:4]))
    if not grp:
        return f"no races with a winning time found for {course}"
    order = ["firm", "good to firm", "good", "good to soft", "soft", "soft to heavy", "heavy"]

    def mt(x):
        return f"{int(x // 60)}:{x % 60:05.2f}"
    out = [f"{course.title()} - average WINNING time by race type, trip and going · {sum(len(v) for v in grp.values())} "
           f"races on file ({since[:4]} on) · n = races · range = fastest-slowest · per f = average seconds a furlong"]
    for (typ, df, g) in sorted(grp, key=lambda k: (k[0], k[1], order.index(k[2]) if k[2] in order else 99)):
        v = grp[(typ, df, g)]
        ts = [x for x, _ in v]
        mi, fu = int(df // 8), df % 8
        trip = f"{mi}m{fu:g}f" if fu else f"{mi}m"
        out.append(f"  {typ:<6} {trip:<7} {g:<13} n{len(v):<4} avg {mt(_st.mean(ts))}  median {mt(_st.median(ts))}  "
                   f"range {mt(min(ts))}-{mt(max(ts))}  per f {_st.mean(ts) / df:5.2f}s  ({min(y for _, y in v)}-"
                   f"{max(y for _, y in v)})")
    return "\n".join(out)


def _similar_times(db, course: str, since: str) -> str:
    """Average winning times at every track like `course` (sharp / tight, flat or undulating), jumps only:
    a summary of seconds-per-furlong by track (good ground, and good to soft), then each track's times by trip."""
    import statistics as _st
    from .courses import IRE, UK, _clean
    from .factors import code as _code
    tracks = similar_nh_tracks(course)
    want = {t.lower(): t for t in tracks}
    grp: dict = {}
    for day, rc in career_races(db, since=since):
        crs = _clean(str(rc.get("course") or "")).lower()
        if crs not in want:
            continue
        t = _wsecs(rc.get("wtime"))
        if not t:
            w = next((r for r in rc["runners"] if str(r.get("position")) == "1"), None)
            t = _wsecs(w.get("time")) if w else None
        try:
            df = float(str(rc.get("dist_f") or "").rstrip("f"))
        except ValueError:
            continue
        g = _going_band(rc.get("going"))
        if not t or df <= 0 or g not in ("good", "good to soft", "soft", "good to firm"):
            continue
        c = {"H": "Hurdle", "C": "Chase", "B": "Bumper"}.get(_code(str(rc.get("type") or "")))
        if c:
            grp.setdefault((want[crs], c, df, g), []).append(t)

    def mt(x):
        return f"{int(x // 60)}:{x % 60:05.2f}"

    def spf(track, typ, g):
        v = [t / df for (tr, ty, df, gg), ts in grp.items() if tr == track and ty == typ and gg == g
             and 15.5 <= df <= 21.5 for t in ts]  # 2m-2m5f only, so a track's mix of trips doesn't skew it
        return (_st.mean(v), len(v)) if v else (None, 0)
    ref = {(ty, g): spf(course.title(), ty, g)[0] for ty in ("Hurdle", "Chase") for g in ("good", "good to soft")}
    out = [f"TRACKS LIKE {course.upper()} (jumps, SHARP / TIGHT and the same profile - geegeez shapes, UK + IRE) · "
           f"average WINNING "
           f"times, {since[:4]} on · s/f = average seconds a furlong · vs = quicker (-) or slower (+) "
           f"than {course.title()} on the same ground, per furlong",
           "\nSUMMARY, 2m-2m5f races only (s/f, races):  hurdles good | hurdles good to soft | chases good | chases good to soft"]
    for tr in tracks:
        shape, prof = UK.get((tr, "NH")) or IRE.get(tr, ("?", "?"))
        tr_l = tr + (" (IRE)" if tr in IRE else "")
        cells = []
        for ty in ("Hurdle", "Chase"):
            for g in ("good", "good to soft"):
                m, n_ = spf(tr, ty, g)
                r_ = ref.get((ty, g))
                cells.append("-" if m is None else f"{m:.2f} n{n_}" + (f" ({m - r_:+.2f})" if r_ and tr != course.title()
                                                                        else ""))
        out.append(f"  {tr_l:<18} {shape + ' ' + prof:<20} " + " | ".join(cells))
    out.append("\nBY TRACK, TRIP AND GOING (avg winning time, races):")
    for tr in tracks:
        lines = []
        for (t_, ty, df, g) in sorted(k for k in grp if k[0] == tr):
            v = grp[(t_, ty, df, g)]
            mi, fu = int(df // 8), df % 8
            trip = f"{mi}m{fu:g}f" if fu else f"{mi}m"
            lines.append(f"    {ty:<6} {trip:<7} {g:<13} avg {mt(_st.mean(v))} n{len(v)}")
        if lines:
            out.append(f"  {tr}:")
            out += lines
    return "\n".join(out)


def lto_arrays(db, horse_names: dict, o: dict):
    """Harry 20 Dec: over steam.load rows - did the horse WIN its last run (any code, GB/IRE results since 2014)?
    Returns (lto_won, has_prev, days since that run)."""
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    lto = np.zeros(n, bool)
    prev_ = np.zeros(n, bool)
    gap = np.full(n, -1, np.int64)
    _races, seqs = _career(db, horse_names)
    del _races
    for sq in seqs.values():
        for k in range(1, len(sq)):
            od, _rid, _p, d, nm = sq[k]
            i = idx.get((int(d.replace("-", "")), nm))
            if i is not None:
                prev_[i] = True
                lto[i] = sq[k - 1][2] == 1
                gap[i] = od - sq[k - 1][0]
    return lto, prev_, gap


def lto_test(hist, horse_names: dict) -> str:
    """Harry 20 Dec: 'never back a horse that won last time out - always way overpriced (too short)'. Every runner
    with a previous run on file: last-time-out WINNERS v the rest, at the 30-min Betfair price, 2016 on."""
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    lto, has_prev, gap = lto_arrays(db, horse_names, o)
    ln = steam.reporter(o)
    p30 = o["p30"]
    kind = o["kind"]
    jumps = np.array([str(k).startswith(("Hurdle", "Chase", "Bumper")) for k in kind])
    flat = np.array([str(k).startswith("Flat") for k in kind])
    hcap = np.array([("handicap" in str(k)) and ("non-handicap" not in str(k)) for k in kind])
    yr = np.asarray(o["day"]) // 10000
    base = has_prev & (p30 > 1)
    out = ["LAST-TIME-OUT WINNERS - every runner with a previous run on file (results from 2014), 30-min Betfair price, "
           "2016 on · A/E under 1 = wins LESS often than its price says (overbet) · ROI after 2% commission",
           "\nALL PRICES:", ln(base & lto, "  won last time", minn=50), ln(base & ~lto, "  did NOT win last time", minn=50),
           "\nJUMPS v FLAT:",
           ln(base & lto & jumps, "  jumps - won LTO", minn=50), ln(base & ~lto & jumps, "  jumps - not", minn=50),
           ln(base & lto & flat, "  Flat - won LTO", minn=50), ln(base & ~lto & flat, "  Flat - not", minn=50),
           "\nHANDICAPS (up in the weights after winning) v NON-HANDICAPS:",
           ln(base & lto & hcap, "  handicap - won LTO", minn=50), ln(base & ~lto & hcap, "  handicap - not", minn=50),
           ln(base & lto & ~hcap, "  non-handicap - won LTO", minn=50),
           ln(base & ~lto & ~hcap, "  non-handicap - not", minn=50),
           "\nLTO WINNERS BY PRICE:"]
    for lo, hi, lab in ((1, 2, "odds-on"), (2, 4, "evens-3/1"), (4, 9, "3/1-8/1"), (9, 21, "8/1-20/1"), (21, 1001, "20/1+")):
        m_ = (p30 > lo) & (p30 <= hi)
        out.append(ln(base & lto & m_, f"  {lab} - won LTO", years=False, minn=50))
        out.append(ln(base & ~lto & m_, f"  {lab} - not", years=False, minn=50))
    out.append("\nLTO WINNERS BY DAYS SINCE THAT WIN:")
    for lo, hi, lab in ((0, 14, "within 2 weeks"), (15, 42, "15-42 days"), (43, 120, "6 weeks-4 months"), (121, 99999, "4 months+")):
        out.append(ln(base & lto & (gap >= lo) & (gap <= hi), f"  {lab}", years=False, minn=50))
    out.append("\nWON LTO, BY YEAR:")
    for y_ in sorted({int(v) for v in yr[base & lto]}):
        out.append(ln(base & lto & (yr == y_), f"  {y_}", years=False, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def checklist_test(hist, horse_names: dict, final: bool = False) -> str:
    """Harry 20 Dec (Fakenham day): the race-reading checklist we used, automated, points FIXED before testing:
      +2 PACE      prominent racer in a race with NO natural leader (loose leader rule, as Rule H)
      +1 C&D       has won over this course and trip (within 1f)
      +1 SIMILAR   won or beaten 5L or less at a track of the same shape AND profile (e.g. sharp-undulating)
      +1 SPEED     best weight-adjusted time in the race (last 5 timed runs, past year) AFTER today's weights
      -1 LTO       won last time out, in a handicap
      +1 SLOW WIN  today looks slow (no leader) and it has WON a slowly-run race (4s+ slow over the trip)
      +1 STAMINA   ground good to soft or softer and it has won / been beaten 5L or less at today's trip or further
    Back the top scorer in each jumps race (ties broken by the speed figure). Styles on file from 2024, so races
    2024-25 = development, 2026 locked until --final. 30-min Betfair price, test v held-back tracks."""
    import hashlib
    from datetime import date as _date, timedelta as _td
    from .courses import detail as _det
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None

    def num(x):
        try:
            return float(str(x).replace("-", "") or "nan")
        except ValueError:
            return float("nan")
    rows = [r for r in race_time_flags(db, tracks=None, source="careers", walk=True) if r["code"] in ("H", "C")]
    rows.sort(key=lambda r: (r["day"], r["off"]))
    S4 = {"F": 1, "P": 2, "M": 3, "H": 4}
    hsty: dict = {}
    for hid_, d_, st_ in db.execute("SELECT ru.horse_id, ra.date, ru.style FROM runs ru JOIN races2 ra USING(race_id)"
                                    " WHERE ru.style IN ('F','P','M','H') ORDER BY ra.date"):
        hsty.setdefault(hid_, []).append((str(d_)[:10], S4[st_]))
    lto, _hp, _g = lto_arrays(db, horse_names, o)
    hcap = np.array([("handicap" in str(k)) and ("non-handicap" not in str(k)) for k in o["kind"]])
    past: dict = {}  # hid -> [(day, course, detail, dist, won, close, fig or None, slow_won)]
    F = {k: np.zeros(n, bool) for k in ("pace", "cd", "sim", "speed", "slow", "stam")}
    score = np.full(n, -99, np.int8)
    pick = np.zeros(n, bool)
    held = np.zeros(n, bool)
    soft = ("good to soft", "soft", "heavy", "yielding", "soft to heavy", "yielding to soft")

    def holdout(course: str) -> bool:
        return int(hashlib.md5(course.encode()).hexdigest(), 16) % 4 == 0
    i_day = 0
    while i_day < len(rows):
        day = rows[i_day]["day"][:10]
        j = i_day
        while j < len(rows) and rows[j]["day"][:10] == day:
            j += 1
        if day >= "2024-01-01":
            cut365 = (_date.fromisoformat(day) - _td(days=365)).isoformat()
            for r in rows[i_day:j]:
                field = [rn for rn in r["runners"] if rn.get("horse_id")]
                if len(field) < 4:
                    continue
                d0, crs, det0 = r["dist"], r["course"], _det(r["course"], "Hurdle")
                g0 = str(r.get("going") or "").lower()
                gsoft = any(g0.startswith(s) for s in soft)
                sty = {}
                for rn in field:
                    pv = [v for d_, v in hsty.get(rn["horse_id"], ()) if d_ < day][-6:]
                    if len(pv) >= 2:
                        sty[rn["horse_id"]] = 1 if pv.count(1) >= 2 else 2 if sum(pv) / len(pv) < 2.5 else 3
                scen = 0
                if len(sty) >= max(4, 0.6 * len(field)):
                    nl = sum(1 for v in sty.values() if v == 1)
                    scen = 1 if nl >= 2 else 2 if nl == 1 else 3
                ids, sc, spd = {}, {}, {}
                for rn in field:
                    hid = rn["horse_id"]
                    nm = horse_names.get(hid) or _norm(rn.get("horse") or "")
                    i = idx.get((int(day.replace("-", "")), nm))
                    if i is None:
                        continue
                    ids[hid] = i
                    pr = [x for x in past.get(hid, ()) if x[0] < day]
                    f = {"pace": scen == 3 and sty.get(hid) == 2,
                         "cd": any(x[1] == crs and abs(x[3] - d0) <= 1 and x[4] for x in pr),
                         "sim": any(x[2] == det0 and x[5] for x in pr),
                         "slow": scen == 3 and any(x[7] for x in pr),
                         "stam": gsoft and any(x[5] and x[3] >= d0 - 0.5 for x in pr)}
                    fg = [x[6] for x in pr if x[6] is not None and x[0] >= cut365][-5:]
                    w_ = num(rn.get("weight_lbs"))
                    if fg and w_ == w_:
                        spd[hid] = min(fg) + LB_SPF * (w_ - 154)  # today's weight: more weight = slower
                    sc[hid] = f
                if len(spd) >= 3:
                    top = min(spd, key=spd.get)
                    if top in sc:
                        sc[top]["speed"] = True
                tot = {}
                for hid, f in sc.items():
                    i = ids[hid]
                    for k in F:
                        F[k][i] = bool(f.get(k))
                    s_ = 2 * f["pace"] + f["cd"] + f["sim"] + bool(f.get("speed")) + f["slow"] + f["stam"] \
                        - int(lto[i] and hcap[i])
                    score[i] = s_
                    held[i] = holdout(crs)
                    tot[hid] = (s_, -spd.get(hid, 99))
                if tot:
                    best_h = max(tot, key=tot.get)
                    if sum(1 for v in tot.values() if v == tot[best_h]) == 1:
                        pick[ids[best_h]] = True
        for r in rows[i_day:j]:  # then add today's runs to the horses' past runs
            d_ = r["dist"]
            det_ = _det(r["course"], "Hurdle")
            slow_race = r.get("rating") is not None and r["rating"] * d_ >= 4
            for rn in r["runners"]:
                hid = rn.get("horse_id")
                if not hid:
                    continue
                pos_ = str(rn.get("position") or "").strip()
                ovb = num(rn.get("ovr_btn") or rn.get("btn") or "")
                won_ = pos_ == "1"
                close_ = won_ or (ovb == ovb and ovb <= 5)
                fig = None
                th = secs(rn.get("time"))
                w_ = num(rn.get("weight_lbs"))
                if r.get("rating") is not None and th and w_ == w_:
                    fig = r["rating"] + (th / d_ - r["spf"]) - LB_SPF * (w_ - 154)
                past.setdefault(hid, []).append((day, r["course"], det_, d_, won_, close_, fig, won_ and slow_race))
        i_day = j
    ln = steam.reporter(o)
    p30 = o["p30"]
    yr = np.asarray(o["day"]) // 10000
    per = (yr >= 2026) if final else ((yr >= 2024) & (yr <= 2025))
    scored = score > -99
    band = (p30 > 1) & (p30 <= 21) & scored & per
    out = ["CHECKLIST TEST - the Fakenham race-reading, automated, points fixed before looking: +2 prominent in a "
           "no-leader race · +1 course & distance winner · +1 won/close at a same-shape track · +1 best time at today's "
           "weights · -1 LTO handicap winner · +1 won a slow race (when today looks slow) · +1 proven at the trip when "
           "good to soft or softer · back the TOP SCORER in each jumps race · 30-min Betfair price, 20/1 or shorter",
           "FINAL CHECK 2026 (opened once)" if final else "DEVELOPMENT 2024-2025 (2026 locked away)",
           "\nTOP SCORER:"]
    for lab, m in (("any score", pick), ("score 2+", pick & (score >= 2)), ("score 3+", pick & (score >= 3)),
                   ("score 4+", pick & (score >= 4))):
        out.append(ln(band & m & ~held, f"  {lab} - test", minn=30))
        out.append(ln(band & m & held, f"  {lab} - HELD-BACK", minn=20))
    out.append("\nTOP SCORER BY PRICE (any score):")
    for lo, hi, lab in ((1, 4, "up to 3/1"), (4, 9, "3/1-8/1"), (9, 21, "8/1-20/1")):
        m_ = pick & (p30 > lo) & (p30 <= hi)
        out.append(ln(band & m_ & ~held, f"  {lab} - test", minn=30))
        out.append(ln(band & m_ & held, f"  {lab} - HELD-BACK", minn=20))
    out.append("\nEACH FACTOR ON ITS OWN (every runner that has it, test + held-back):")
    for k, lab in (("pace", "prominent, no-leader race"), ("cd", "course & distance winner"),
                   ("sim", "won/close at same-shape track"), ("speed", "best time at today's weights"),
                   ("slow", "won a slow race, today slow"), ("stam", "proven at trip, soft-ish ground")):
        out.append(ln(band & F[k], f"  {lab}", minn=50))
    out.append(ln(band & lto & hcap, "  LTO handicap winner (scored -1)", minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def class_rise_test(hist, horse_names: dict, final: bool = False, pace: bool = False) -> str:
    """Harry 20 Dec: a horse UP IN CLASS today whose last run - in a LOWER class - was already run in a RAW time good
    enough for today's class. Raw = its own finishing time v the track/trip standard, after the day's going only (no
    weight or class adjustment). 'Good enough' = at least as quick as an average winner of TODAY's class (class pars
    fitted on earlier years only). His logic: the rating rises, but in better company it carries less weight.
    Jumps, 30-min Betfair price, 20/1 or shorter, test v held-back tracks. 2019-24 development, 2025-26 locked."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None
    rows = [r for r in race_time_flags(db, tracks=None, source="careers", walk=True) if r["code"] in ("H", "C")]
    rows.sort(key=lambda r: (r["day"], r["off"]))
    last: dict = {}  # hid -> (day, class, raw own s/f v standard after going, won, code)
    up = np.zeros(n, bool)
    good = np.zeros(n, bool)
    lastwon = np.zeros(n, bool)
    margin = np.full(n, np.nan)   # s/f quicker than today's class par (positive = quicker)
    steps = np.zeros(n, np.int8)
    held = np.zeros(n, bool)
    scen_ = np.zeros(n, np.int8)  # Harry 20 Dec: today's predicted pace (1 strong, 2 lone leader, 3 no leader)
    pscen = np.zeros(n, np.int8)
    if pace:  # read from the FULL fields (runs/races2) exactly as the pace test / Rule H do - careers fields are partial
        races_, seqs_ = _career(db, horse_names)
        nm_ = {}
        for hid_, sq in seqs_.items():
            for _dd, rid_, _p, dstr, nmx in sq:
                nm_[(rid_, hid_)] = (dstr, nmx)
        S4 = {"F": 1, "P": 2, "M": 3, "H": 4}
        hst: dict = {}
        for rid_, r_ in races_.items():
            for hid_, _p, _o, st in r_[4]:
                if st in S4:
                    hst.setdefault(hid_, []).append((r_[0], S4[st]))
        for v in hst.values():
            v.sort()
        for rid_, r_ in races_.items():
            if len(r_[4]) < 5 or r_[2] not in "HC":
                continue
            lead, known = 0, 0
            for hid_, *_ in r_[4]:
                pv = [v for dd, v in hst.get(hid_, ()) if dd < r_[0]][-6:]
                if len(pv) >= 2:
                    known += 1
                    lead += pv.count(1) >= 2
            if known < max(4, len(r_[4]) * 0.6):
                continue
            sc_r = 1 if lead >= 2 else 2 if lead == 1 else 3
            for hid_, *_ in r_[4]:
                dn = nm_.get((rid_, hid_))
                i = idx.get((int(dn[0].replace("-", "")), dn[1])) if dn else None
                if i is not None:
                    pscen[i] = sc_r
        del races_, seqs_, hst

    def holdout(course: str) -> bool:
        return int(hashlib.md5(course.encode()).hexdigest(), 16) % 4 == 0
    i_day = 0
    while i_day < len(rows):
        day = rows[i_day]["day"][:10]
        j = i_day
        while j < len(rows) and rows[j]["day"][:10] == day:
            j += 1
        for r in rows[i_day:j]:  # today's races: who steps up in class, and was its last time good enough?
            c0, tab = r.get("cls"), r.get("cls_tab")
            if not c0 or not tab:
                continue
            par = tab.get((r["code"], c0))
            for rn in r["runners"]:
                hid = rn.get("horse_id")
                lr = last.get(hid)
                if not hid or not lr or lr[1] is None or lr[1] <= c0:
                    continue
                nm = horse_names.get(hid) or _norm(rn.get("horse") or "")
                i = idx.get((int(day.replace("-", "")), nm))
                if i is None:
                    continue
                up[i], steps[i], lastwon[i], held[i] = True, lr[1] - c0, lr[3], holdout(r["course"])
                scen_[i] = pscen[i]
                if par is not None and lr[2] is not None and lr[4] == r["code"]:
                    margin[i] = par - lr[2]
                    good[i] = lr[2] <= par
        for r in rows[i_day:j]:  # then record today's runs as each horse's latest
            for rn in r["runners"]:
                hid = rn.get("horse_id")
                if not hid:
                    continue
                raw = None
                th = secs(rn.get("time"))
                if r.get("dev") is not None and th:
                    raw = r["dev"] + (th / r["dist"] - r["spf"]) - r.get("ga", 0.0)
                last[hid] = (day, r.get("cls"), raw, str(rn.get("position") or "").strip() == "1", r["code"])
        i_day = j
    ln = steam.reporter(o)
    p30 = o["p30"]
    yr = np.asarray(o["day"]) // 10000
    per = (yr >= 2025) if final else ((yr >= 2019) & (yr <= 2024))
    if pace:  # Harry 20 Dec: styles only readable from 2025 - develop on 2025, 2026 locked for one final check
        per = (yr >= 2026) if final else (yr == 2025)
    band = (p30 > 1) & (p30 <= 21) & per
    m2 = np.nan_to_num(margin, nan=-9)
    if pace:
        out = ["CLASS-RISE x TODAY'S PACE - up in class, last (lower-class) raw time good enough for today's class, "
               "split by today's predicted pace (styles from 2024: 2+ natural leaders = STRONG) · 30-min Betfair "
               "price, 20/1 or shorter · test v held-back tracks",
               "FINAL CHECK 2026 (opened once)" if final else "DEVELOPMENT 2025 only (pace readable from 2025; 2026 locked)"]
        for lab, m in (("ALL up in class, STRONG pace (reference)", up & (scen_ == 1)),
                       ("TIME GOOD ENOUGH + STRONG PACE (Harry's idea)", good & (scen_ == 1)),
                       ("  ... and won that lower-class race", good & lastwon & (scen_ == 1)),
                       ("time good enough, ONE leader", good & (scen_ == 2)),
                       ("time good enough, NO leader", good & (scen_ == 3)),
                       ("time NOT good enough, STRONG pace", up & ~good & ~np.isnan(margin) & (scen_ == 1))):
            out.append(f"\n{lab}:")
            out.append(ln(band & m & ~held, "  test", years=False, minn=20))
            out.append(ln(band & m & held, "  HELD-BACK", years=False, minn=15))
        out.append(f"\n  (pace read for {(up & (scen_ > 0) & band).sum()} of {(up & band).sum()} up-in-class runners in this period; "
                   f"{time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    out = ["CLASS-RISE TEST - up in class today; its last run (lower class) was run in a RAW time (own time v the "
           "standard, after the day's going - no weight/class adjustment) as quick as an average winner of TODAY's "
           "class · jumps · 30-min Betfair price, 20/1 or shorter · test v held-back tracks",
           "FINAL CHECK 2025-26 (opened once)" if final else "DEVELOPMENT 2019-2024 (2025-26 locked away)"]
    for lab, m in (("ALL horses up in class (reference)", up),
                   ("up in class, last time NOT good enough for today's class", up & ~good & ~np.isnan(margin)),
                   ("UP IN CLASS, LAST TIME GOOD ENOUGH for today's class", good),
                   ("  ... and it WON that lower-class race", good & lastwon),
                   ("  ... beat today's class par by 0.1s/f+ (about 2s over 2m4f)", good & (m2 >= 0.1)),
                   ("  ... up 2+ classes", good & (steps >= 2))):
        out.append(f"\n{lab}:")
        out.append(ln(band & m & ~held, "  test", minn=30))
        out.append(ln(band & m & held, "  HELD-BACK", minn=20))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def pace_base(hist, horse_names: dict, tracks: list | None = None, scen_pick: int = 1) -> str:
    """Harry 20 Dec: PACE FIRST. Label every jumps race with its predicted pace (strong = 2+ natural leaders, one
    leader, no leader) and every runner with its usual style (leads / prominent / midfield / held up), from the
    style file (readable from 2025), using ONLY runs before the race. Saved to tables pace_races / pace_runners so
    later tests build on it. Report: for the chosen pace, each style's A/E and ROI at the 30-min Betfair price
    (20/1 or shorter) - Harry's chosen tracks v the other sharp tracks (the check) v everywhere else."""
    t0 = time.time()
    db = hist.db
    from .courses import _clean
    from . import courses
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    names = {}
    for hid, sq in seqs.items():
        for _dd, rid, _p, dstr, nm in sq:
            names[(rid, hid)] = (dstr, nm)
    STY = {"F": 1, "P": 2, "M": 3, "H": 4}
    hst: dict = {}
    for rid, r in races.items():
        for hid, _p, _o, st in r[4]:
            if st in STY:
                hst.setdefault(hid, []).append((r[0], STY[st]))
    for v in hst.values():
        v.sort()
    db.execute("CREATE TABLE IF NOT EXISTS pace_races (race_id TEXT PRIMARY KEY, date TEXT, course TEXT, code TEXT,"
               " scen INTEGER, leaders INTEGER, known INTEGER, field INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS pace_runners (race_id TEXT, horse_id TEXT, sty INTEGER,"
               " PRIMARY KEY (race_id, horse_id))")
    scen = np.zeros(n, np.int8)
    sty = np.zeros(n, np.int8)
    crs = np.zeros(n, "U24")
    prow, rrow = [], []
    from datetime import date as _d
    for rid, r in races.items():
        if r[2] not in ("H", "C") or len(r[4]) < 5:
            continue
        cls_ = {}
        for hid, *_ in r[4]:
            pv = [v for dd, v in hst.get(hid, ()) if dd < r[0]][-6:]
            if len(pv) >= 2:
                a = sum(pv) / len(pv)
                cls_[hid] = 1 if pv.count(1) >= 2 else 2 if a < 2.5 else 3 if a < 3.3 else 4
        if len(cls_) < max(4, len(r[4]) * 0.6):
            continue
        nl = sum(1 for c in cls_.values() if c == 1)
        sc = 1 if nl >= 2 else 2 if nl == 1 else 3
        ds = _d.fromordinal(r[0]).isoformat()
        prow.append((rid, ds, r[6], r[2], sc, nl, len(cls_), len(r[4])))
        for hid, c in cls_.items():
            rrow.append((rid, hid, c))
            dn = names.get((rid, hid))
            i = idx.get((int(dn[0].replace("-", "")), dn[1])) if dn else None
            if i is not None:
                scen[i], sty[i], crs[i] = sc, c, r[6]
    db.executemany("INSERT OR REPLACE INTO pace_races VALUES (?,?,?,?,?,?,?,?)", prow)
    db.executemany("INSERT OR REPLACE INTO pace_runners VALUES (?,?,?)", rrow)
    db.commit()
    tracks = [_clean(t) for t in (tracks or [])]
    sharp = {_clean(k[0]) for k, v in courses.UK.items() if k[1] == "NH" and ("harp" in str(v) or "ight" in str(v))}
    mine = np.isin(crs, tracks) if tracks else np.zeros(n, bool)
    oth_sharp = np.isin(crs, sorted(sharp - set(tracks)))
    rest = (crs != "") & ~mine & ~oth_sharp
    p30 = o["p30"]
    band = (p30 > 1) & (p30 <= 21) & (scen == scen_pick)
    ln = steam.reporter(o)
    SN = {1: "STRONG PACE (2+ natural leaders)", 2: "ONE LEADER", 3: "NO LEADER"}
    SL = {1: "LEADS", 2: "PROMINENT", 3: "MIDFIELD", 4: "HELD UP"}
    nr = sum(1 for p_ in prow if p_[4] == scen_pick)
    nmine = sum(1 for p_ in prow if p_[4] == scen_pick and p_[2] in tracks)
    out = [f"PACE BASELINE - {SN[scen_pick]} · jumps · style = usual position in its last 6 runs before the race "
           "(leads = led in 2+) · 30-min Betfair price, 20/1 or shorter",
           f"  saved: {len(prow)} races with pace read ({nr} {SN[scen_pick].split(' (')[0].lower()}), "
           f"{len(rrow)} runner styles -> tables pace_races / pace_runners",
           f"  your tracks: {', '.join(tracks) or '-'} ({nmine} races) · CHECK = other sharp tracks: "
           f"{', '.join(sorted(sharp - set(tracks)))}"]
    for s_ in (1, 2, 3, 4):
        out.append(f"\n{SL[s_]}:")
        out.append(ln(band & (sty == s_) & mine, "  YOUR TRACKS", years=False, minn=20))
        out.append(ln(band & (sty == s_) & oth_sharp, "  other sharp (CHECK)", years=False, minn=30))
        out.append(ln(band & (sty == s_) & rest, "  everywhere else", years=False, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def hidden_form_test(hist, horse_names: dict, examples: bool = False, split: bool = False, profile: bool = False) -> str:
    """Harry 20 Dec: horses that LOOK out of form but aren't. Looks out of form = unplaced (4th or worse, or didn't
    finish) in BOTH of its last 2 jumps runs. Excuse = the pace was against it in that run (from the saved pace
    baseline): held up / midfield in a NO-LEADER race (nothing to run at), or a front-runner in a STRONG-pace race
    (cut each other's throats). Jumps today, 30-min Betfair price, 20/1 or shorter, HALF the tracks held back."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    try:
        pscen = dict(db.execute("SELECT race_id, scen FROM pace_races"))
        psty = {(r_, h_): s_ for r_, h_, s_ in db.execute("SELECT race_id, horse_id, sty FROM pace_runners")}
    except Exception:  # noqa: BLE001 - baseline not built yet (rules --pacebase)
        pscen, psty = {}, {}

    def excused(rid, hid):
        sc, st = pscen.get(rid), psty.get((rid, hid))
        if not sc or not st:
            return None  # pace unknown
        return (sc == 3 and st in (3, 4)) or (sc == 1 and st == 1)
    oof = np.zeros(n, bool)     # unplaced in both of its last 2 jumps runs
    nexc = np.full(n, -1, np.int8)  # how many of those 2 bad runs had a pace excuse (-1 = pace unknown)
    suits = np.zeros(n, bool)   # today's pace suits its style (held up in a strong pace / leader-prominent, no leader)
    held = np.zeros(n, bool)
    info: dict = {}  # i -> (course, last 2 positions, today's pace, today's style)
    prof: dict = {}
    tight = np.zeros(n, bool)   # Harry 20 Dec: both bad runs 5th or worse / didn't finish (a 4th isn't out of form)
    tsc = np.zeros(n, np.int8)
    tst = np.zeros(n, np.int8)
    sharp_ = np.zeros(n, bool)
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        for k in range(2, len(jr)):
            a, b, now = jr[k - 2], jr[k - 1], jr[k]
            if a[2] is not None and a[2] <= 3 or b[2] is not None and b[2] <= 3:
                continue
            i = idx.get((int(now[3].replace("-", "")), now[4]))
            if i is None:
                continue
            oof[i] = True
            held[i] = int(hashlib.md5(races[now[1]][6].encode()).hexdigest(), 16) % 2 == 0
            e1, e2 = excused(a[1], hid), excused(b[1], hid)
            if e1 is not None and e2 is not None:
                nexc[i] = int(e1) + int(e2)
            sc, st = pscen.get(now[1]), psty.get((now[1], hid))
            suits[i] = bool(sc and st and ((sc == 1 and st == 4) or (sc == 3 and st in (1, 2))))
            info[i] = (races[now[1]][6], a[2], b[2], sc, st)
            if profile:  # Harry 20 Dec: what CHANGED from its bad runs to today?
                ra, rb, rt = races[a[1]], races[b[1]], races[now[1]]
                GO = {"good": 0, "soft": 1, "heavy": 2}
                tg = []
                dd = float(rt[8] or 0) - float(rb[8] or 0)
                tg.append("trip UP 2f+" if dd >= 2 else "trip DOWN 2f+" if dd <= -2 else "same trip")
                g0, g1 = GO.get(rb[7]), GO.get(rt[7])
                tg.append("SOFTER ground" if g0 is not None and g1 is not None and g1 > g0 else
                          "QUICKER ground" if g0 is not None and g1 is not None and g1 < g0 else "same ground")
                tg.append("same track type" if rt[5] == rb[5] else f"track {rb[5] or '?'}->{rt[5] or '?'}")
                tg.append("class DROP" if rt[1] and rb[1] and rt[1] > rb[1] else
                          "class UP" if rt[1] and rb[1] and rt[1] < rb[1] else "same class")
                gap_ = now[0] - b[0]
                tg.append("off <3wk" if gap_ < 21 else "off 3-8wk" if gap_ <= 60 else "off 2-6mth" if gap_ <= 180
                          else "off 6mth+")
                tg.append("bad run 1st back" if b[0] - a[0] > 90 else "")
                tg.append("hurdle<->chase" if rt[2] != rb[2] else "")
                tg.append("DNF in last 2" if a[2] is None or b[2] is None else "")
                tg.append("hcap" if rt[3] else "non-hcap")
                prof[i] = [t for t in tg if t]
            tight[i] = (a[2] is None or a[2] >= 5) and (b[2] is None or b[2] >= 5)
            tsc[i], tst[i] = sc or 0, st or 0
            sharp_[i] = races[now[1]][5] == "sharp"
    ln = steam.reporter(o)
    p30 = o["p30"]
    band = (p30 > 1) & (p30 <= 21) & oof & (nexc >= 0)
    if profile:  # Harry 20 Dec: go through the races together - what changed for the winners v the losers?
        grp_ = band & (nexc == 0) & suits
        ii = [i for i in np.where(grp_)[0] if i in prof]
        W = [i for i in ii if o["won"][i] == 1]
        W.sort(key=lambda i: o["day"][i], reverse=True)
        ST = {1: "leads", 2: "prom", 4: "held up"}
        pf = lambda p_: str(p_) if p_ else "DNF"  # noqa: E731
        out = [f"OUT OF FORM + PACE SUITS - WHAT CHANGED since its bad runs · {len(W)} winners of {len(ii)} bets · "
               "each change is today v its LAST run"]
        for i in W:
            c_, a_, b_, sc_, st_ = info[i]
            d_ = str(o["day"][i])
            out.append(f"  {d_[2:4]}-{d_[4:6]}-{d_[6:]} {c_[:11]:<11} {o['name'][i][:18]:<18} {o['p30'][i]:>5.1f} "
                       f"{pf(a_)}-{pf(b_)} {ST.get(st_, '?')}: " + ", ".join(prof[i]))
        tags = sorted({t for i in ii for t in prof[i]})
        out.append("\nWINNERS v LOSERS - how often each change shows up, and its ROI (all bets with that change):")
        out.append(f"  {'change':<22} {'winners':>8} {'losers':>8} {'bets':>5} {'ROI':>7}")
        L = [i for i in ii if o["won"][i] != 1]
        for t in tags:
            bi = [i for i in ii if t in prof[i]]
            if len(bi) < 15:
                continue
            ret = sum((o["p30"][i] - 1) * 0.98 if o["won"][i] == 1 else -1 for i in bi) / len(bi)
            fw = sum(t in prof[i] for i in W) / max(1, len(W))
            fl = sum(t in prof[i] for i in L) / max(1, len(L))
            out.append(f"  {t:<22} {fw:>8.0%} {fl:>8.0%} {len(bi):>5} {ret:>+7.1%}")
        out.append("\n  (a change that's much commoner among winners than losers = worth a proper test; "
                   "ROI is 2% commission, test + held-back tracks together)")
        return "\n".join(out)
    if split:  # Harry 20 Dec: tightened (5th or worse / DNF), split by set-up, and how much of it is Rule H already
        pnl = (tsc == 3) & (tst == 2)  # prominent, no leader
        hus = (tsc == 1) & (tst == 4)  # held up, strong pace
        ruleh = pnl & sharp_ & (p30 > 9) & (p30 <= 21)
        b2 = band & (nexc == 0)
        out = ["OUT OF FORM + TODAY'S PACE SUITS - split · out of form TIGHTENED = both last 2 jumps runs 5th or worse "
               "or didn't finish · no pace excuse in those runs · 30-min Betfair price, 20/1 or shorter · HALF the "
               "tracks held back · Rule H = prominent, no leader, SHARP track, 8/1-20/1"]
        for lab, m in (("ORIGINAL (4th counts as unplaced), all set-ups - reference", suits),
                       ("TIGHTENED, all set-ups", tight & suits),
                       ("TIGHTENED, PROMINENT in a NO-LEADER race", tight & pnl),
                       ("  ... of which ALREADY Rule H bets", tight & ruleh),
                       ("  ... NOT Rule H (other tracks / prices) - the NEW part", tight & pnl & ~ruleh),
                       ("TIGHTENED, HELD UP in a STRONG-PACE race", tight & hus)):
            out.append(f"\n{lab}:")
            out.append(ln(b2 & m & ~held, "  test", years=False, minn=30))
            out.append(ln(b2 & m & held, "  HELD-BACK", years=False, minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if examples:  # Harry 20 Dec: the WINNERS from 'no excuse, today's pace suits it'
        SC = {1: "strong pace", 3: "no leader"}
        ST = {1: "leads", 2: "prominent", 4: "held up"}
        pf = lambda p_: str(p_) if p_ else "DNF"  # noqa: E731
        w = [i for i in np.where(band & (nexc == 0) & suits & (o["won"] == 1))[0]]
        w.sort(key=lambda i: o["day"][i], reverse=True)
        out = [f"OUT OF FORM + TODAY'S PACE SUITS - the {len(w)} WINNERS (newest first) · last 2 = its last two "
               "jumps finishing positions, oldest first · price = Betfair 30 min before the off"]
        for i in w:
            c_, a_, b_, sc_, st_ = info[i]
            d_ = str(o["day"][i])
            out.append(f"  {d_[:4]}-{d_[4:6]}-{d_[6:]}  {c_:<14} {o['name'][i]:<24} {o['p30'][i]:>5.1f}  "
                       f"last 2: {pf(a_)}-{pf(b_)}  · {ST.get(st_, '?')} in a {SC.get(sc_, '?')} race")
        nb = int((band & (nexc == 0) & suits).sum())
        out.append(f"\n  {len(w)} winners from {nb} bets")
        return "\n".join(out)
    out = ["HIDDEN FORM - unplaced (4th or worse / didn't finish) in BOTH last 2 jumps runs · excuse = pace against "
           "it in that run (held up/midfield with NO leader, or a front-runner in a STRONG pace) · jumps · 30-min "
           "Betfair price, 20/1 or shorter · HALF the tracks held back",
           f"  out-of-form runners with both bad runs' pace known: {(oof & (nexc >= 0)).sum()} of {oof.sum()}"]
    for lab, m in (("NO excuse in either bad run (reference)", nexc == 0),
                   ("pace excuse in ONE of the 2 bad runs", nexc == 1),
                   ("pace excuse in BOTH bad runs", nexc == 2),
                   ("excuse in 1+ AND today's pace suits it", (nexc >= 1) & suits),
                   ("no excuse, today's pace suits it", (nexc == 0) & suits)):
        out.append(f"\n{lab}:")
        out.append(ln(band & m & ~held, "  test", years=False, minn=30))
        out.append(ln(band & m & held, "  HELD-BACK", years=False, minn=30))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def blind_dnf_test(hist, horse_names: dict) -> str:
    """Harry 20 Dec: BLIND check on 2024 (unseen by the out-of-form work) of the simple frozen rule:
    a DNF (fell / unseated / pulled up / refused...) in one of its last 2 jumps runs + today's pace suits it
    (prominent in a NO-LEADER race, or held up in a STRONG-pace race). Styles = the style file where it has one,
    topped up from the in-running COMMENTS (careers). Jumps, 30-min Betfair price, 20/1 or shorter. No tweaks."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    names = {}
    for hid, sq in seqs.items():
        for _dd, rid, _p, dstr, nm in sq:
            names[(rid, hid)] = (dstr, nm)
    STY = {"F": 1, "P": 2, "M": 3, "H": 4}
    cst: dict = {}
    from .careers import _ensure as _cens, unpack as _unp
    _cens(db)
    for _h, raw in db.execute("SELECT horse_id, raw FROM careers"):
        try:
            rcs = _unp(raw)
        except Exception:  # noqa: BLE001
            continue
        for rc in rcs:
            rid = rc.get("race_id")
            if rid not in races:
                continue
            for rn in rc.get("runners") or []:
                h_ = rn.get("horse_id")
                if h_ and (rid, h_) not in cst:
                    st_ = style_from_comment(rn.get("comment"))
                    if st_:
                        cst[(rid, h_)] = st_
    hst: dict = {}
    nfile = ncom = 0
    for rid, r in races.items():
        for hid, _p, _o, st in r[4]:
            if st in STY:
                hst.setdefault(hid, []).append((r[0], STY[st]))
                nfile += 1
            elif (rid, hid) in cst:
                hst.setdefault(hid, []).append((r[0], STY[cst[(rid, hid)]]))
                ncom += 1
    del cst
    for v in hst.values():
        v.sort()
    scen = np.zeros(n, np.int8)
    sty = np.zeros(n, np.int8)
    held = np.zeros(n, bool)
    for rid, r in races.items():
        if r[2] not in ("H", "C") or len(r[4]) < 5:
            continue
        cls_ = {}
        for hid, *_ in r[4]:
            pv = [v for dd, v in hst.get(hid, ()) if dd < r[0]][-6:]
            if len(pv) >= 2:
                a = sum(pv) / len(pv)
                cls_[hid] = 1 if pv.count(1) >= 2 else 2 if a < 2.5 else 3 if a < 3.3 else 4
        if len(cls_) < max(4, len(r[4]) * 0.6):
            continue
        nl = sum(1 for c in cls_.values() if c == 1)
        sc = 1 if nl >= 2 else 2 if nl == 1 else 3
        ho = int(hashlib.md5(r[6].encode()).hexdigest(), 16) % 2 == 0
        for hid, c in cls_.items():
            dn = names.get((rid, hid))
            i = idx.get((int(dn[0].replace("-", "")), dn[1])) if dn else None
            if i is not None:
                scen[i], sty[i], held[i] = sc, c, ho
    dnf = np.zeros(n, bool)
    jumps = np.zeros(n, bool)
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        for k in range(len(jr)):
            i = idx.get((int(jr[k][3].replace("-", "")), jr[k][4]))
            if i is None:
                continue
            jumps[i] = True
            if k >= 2:
                dnf[i] = jr[k - 1][2] is None or jr[k - 2][2] is None
            elif k == 1:
                dnf[i] = jr[0][2] is None
    suits = ((scen == 3) & (sty == 2)) | ((scen == 1) & (sty == 4))
    ln = steam.reporter(o)
    p30 = o["p30"]
    yr = np.asarray(o["day"]) // 10000
    band = (p30 > 1) & (p30 <= 21) & jumps & (yr == 2024)
    rd = band & (scen > 0)
    out = ["BLIND 2024 - DNF in one of its last 2 jumps runs + TODAY'S PACE SUITS (prominent, no leader / held up, "
           "strong pace) · styles = style file + in-running comments · jumps · 30-min Betfair price, 20/1 or shorter "
           "· frozen, no tweaks",
           f"  style source: {nfile} runs from the style file, {ncom} from comments · 2024 jumps runners with the "
           f"pace read: {rd.sum()} of {band.sum()}"]
    for lab, m in (("THE RULE: DNF in last 2 + pace suits", dnf & suits),
                   ("  prominent, no leader", dnf & (scen == 3) & (sty == 2)),
                   ("  held up, strong pace", dnf & (scen == 1) & (sty == 4)),
                   ("reference: pace suits, NO DNF in last 2", ~dnf & suits),
                   ("reference: DNF in last 2, pace does NOT suit", dnf & ~suits & (scen > 0))):
        out.append(f"\n{lab}:")
        out.append(ln(band & m, "  ALL 2024", years=False, minn=20))
        out.append(ln(band & m & ~held, "  test half", years=False, minn=20))
        out.append(ln(band & m & held, "  held-back half", years=False, minn=20))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def georges_test(hist, horse_names: dict) -> str:
    """Harry 20 Dec (Georges Street, Exeter 17 Dec): a horse in the FIRST 3 IN THE BETTING 30 min before the off whose
    LAST jumps run was bad (4th or worse / didn't finish) - 'no reason it should be there' - and that has NOT been
    smashed (30-min price no more than 15% shorter than 10am). The market knows something the form doesn't show.
    Split by the likely excuse. Jumps, 2016-26, test v HALF the tracks held back."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    p30, p10 = o["p30"], o["p10"]
    mk = np.asarray(o["mkt"])
    rank = np.zeros(n, np.int16)  # place in the betting at 30 min
    order = np.lexsort((np.where(p30 > 1, p30, 1e9), mk))
    prev, r_ = None, 0
    for i in order:
        if mk[i] != prev:
            prev, r_ = mk[i], 0
        if p30[i] > 1:
            r_ += 1
            rank[i] = r_
    jumps = np.zeros(n, bool)
    bad = np.zeros(n, bool)
    good = np.zeros(n, bool)
    dnf = np.zeros(n, bool)
    firstback = np.zeros(n, bool)
    newchaser = np.zeros(n, bool)
    held = np.zeros(n, bool)
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        for k in range(1, len(jr)):
            now, last = jr[k], jr[k - 1]
            i = idx.get((int(now[3].replace("-", "")), now[4]))
            if i is None:
                continue
            jumps[i] = True
            held[i] = int(hashlib.md5(races[now[1]][6].encode()).hexdigest(), 16) % 2 == 0
            p_ = last[2]
            if p_ is not None and p_ <= 3:
                good[i] = True
                continue
            bad[i] = True
            dnf[i] = p_ is None
            firstback[i] = k >= 2 and last[0] - jr[k - 2][0] >= 60
            if races[now[1]][2] == "C":
                nch = sum(1 for x in jr[:k] if races[x[1]][2] == "C")
                newchaser[i] = nch <= 3 and any(races[x[1]][2] == "H" for x in jr[:k])
    ratio = np.where((p10 > 1) & (p30 > 1), p30 / np.where(p10 > 1, p10, 1), np.nan)
    steady = ratio >= 0.85
    smashed = ratio < 0.85
    top3 = (rank >= 1) & (rank <= 3) & jumps & (p30 > 1)
    ln = steam.reporter(o)
    out = ["GEORGES STREET TEST - in the FIRST 3 IN THE BETTING 30 min before the off · last jumps run BAD (4th or worse "
           "/ didn't finish) · NOT SMASHED = 30-min price no more than 15% shorter than 10am · jumps 2016-26 · "
           "30-min Betfair price · test v HALF the tracks held back"]
    for lab, m in (("reference: top 3, last run GOOD (1st-3rd)", top3 & good & steady),
                   ("THE IDEA: top 3, last run BAD, not smashed", top3 & bad & steady),
                   ("  ... the bad run was its FIRST BACK after 60+ days", top3 & bad & steady & firstback),
                   ("  ... it DIDN'T FINISH last time", top3 & bad & steady & dnf),
                   ("  ... NEW CHASER (3 or fewer chases, has hurdled)", top3 & bad & steady & newchaser),
                   ("  ... none of those excuses", top3 & bad & steady & ~firstback & ~dnf & ~newchaser),
                   ("compare: top 3, last run BAD, SMASHED (15%+ shorter since 10am)", top3 & bad & smashed)):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", minn=50))
        out.append(ln(m & held, "  HELD-BACK", minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def two_bad_test(hist, horse_names: dict, pace: bool = False) -> str:
    """Harry 21 Dec: TWO BAD RUNS (4th or worse / didn't finish in both of its last 2 jumps runs) at the BIGGER prices -
    outside the first 3 in the betting - and is there a HIDDEN EXCUSE for the bad runs? Jumps 2016-26, decision price
    = the report price (10am with BB_PRICE=10am), test v HALF the tracks held back. Every line shows CLV v Betfair SP."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    p30 = o["p30"]
    mk = np.asarray(o["mkt"])
    rank = np.zeros(n, np.int16)
    prev, r_ = None, 0
    for i in np.lexsort((np.where(p30 > 1, p30, 1e9), mk)):
        if mk[i] != prev:
            prev, r_ = mk[i], 0
        if p30[i] > 1:
            r_ += 1
            rank[i] = r_
    GO = {"good": 0, "soft": 1, "heavy": 2}
    jumps, bad2, held = np.zeros(n, bool), np.zeros(n, bool), np.zeros(n, bool)
    ex = {k: np.zeros(n, bool) for k in ("dnf", "firstback", "newchaser", "classdrop", "trip", "ground", "track")}
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        for k in range(2, len(jr)):
            a, b, now = jr[k - 2], jr[k - 1], jr[k]
            i = idx.get((int(now[3].replace("-", "")), now[4]))
            if i is None:
                continue
            jumps[i] = True
            held[i] = int(hashlib.md5(races[now[1]][6].encode()).hexdigest(), 16) % 2 == 0
            if (a[2] is not None and a[2] <= 3) or (b[2] is not None and b[2] <= 3):
                continue
            bad2[i] = True
            ra, rb, rt = races[a[1]], races[b[1]], races[now[1]]
            ex["dnf"][i] = a[2] is None or b[2] is None
            ex["firstback"][i] = b[0] - a[0] >= 60 or (k >= 3 and a[0] - jr[k - 3][0] >= 60)
            if rt[2] == "C":
                ex["newchaser"][i] = sum(1 for x in jr[:k] if races[x[1]][2] == "C") <= 3 and \
                    any(races[x[1]][2] == "H" for x in jr[:k])
            ex["classdrop"][i] = bool(rt[1] and ra[1] and rb[1] and rt[1] > max(ra[1], rb[1]))
            dt = float(rt[8] or 0)
            ex["trip"][i] = all(abs(dt - float(r[8] or 0)) >= 2 for r in (ra, rb)) and dt > 0
            g = GO.get(rt[7])
            ex["ground"][i] = g is not None and all(GO.get(r[7]) is not None and GO.get(r[7]) != g for r in (ra, rb))
            ex["track"][i] = bool(rt[5]) and all(r[5] and r[5] != rt[5] for r in (ra, rb))
    out_top3 = jumps & (rank > 3) & (p30 > 1)
    anyex = np.zeros(n, bool)
    for v in ex.values():
        anyex |= v
    ln = steam.reporter(o)
    if pace:  # Harry 21 Dec: + TODAY'S PACE SUITS (from the saved pace baseline - readable 2025-26 only)
        bsc = np.zeros(n, np.int8)
        bst = np.zeros(n, np.int8)
        try:
            for d_, hid_, hn_, sc_r, st_r in db.execute(
                    "SELECT pr.date, ru.horse_id, ru.horse, pr.scen, pn.sty FROM pace_runners pn JOIN pace_races pr"
                    " USING(race_id) JOIN runs ru ON ru.race_id = pn.race_id AND ru.horse_id = pn.horse_id"):
                i = idx.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid_) or _norm(hn_ or "")))
                if i is not None:
                    bsc[i], bst[i] = sc_r, st_r
        except Exception:  # noqa: BLE001 - run rules --pacebase first
            pass
        suits = ((bsc == 3) & (bst == 2)) | ((bsc == 1) & (bst == 4))
        known = bsc > 0
        yr = np.asarray(o["day"]) // 10000
        base = out_top3 & bad2 & (p30 <= 51) & (yr >= 2025)
        out = ["TWO BAD RUNS + TODAY'S PACE SUITS - outside the first 3 in the betting, up to 50/1 · both last 2 jumps "
               "runs 4th or worse / didn't finish · pace suits = prominent in a NO-LEADER race or held up in a STRONG "
               "pace (saved pace baseline) · 2025-26 only (pace readable) · test v HALF the tracks held back",
               f"  two-bad-run runners 2025-26 with the pace read: {(base & known).sum()} of {base.sum()}"]
        for lab, m in (("reference: two bad runs, pace read, any set-up", base & known),
                       ("TWO BAD RUNS + PACE SUITS", base & suits),
                       ("  ... prominent, no leader", base & (bsc == 3) & (bst == 2)),
                       ("  ... held up, strong pace", base & (bsc == 1) & (bst == 4)),
                       ("  ... and NO visible excuse", base & suits & ~anyex),
                       ("  ... and a NEW CHASER", base & suits & ex["newchaser"]),
                       ("two bad runs, pace does NOT suit", base & known & ~suits)):
            out.append(f"\n{lab}:")
            out.append(ln(m & ~held, "  test", minn=30))
            out.append(ln(m & held, "  HELD-BACK", minn=30))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    b1, b2, b3 = (p30 > 5) & (p30 <= 11), (p30 > 11) & (p30 <= 21), (p30 > 21) & (p30 <= 51)
    upto50 = (p30 > 1) & (p30 <= 51)
    out = ["TWO BAD RUNS AT BIGGER PRICES - 4th or worse / didn't finish in BOTH last 2 jumps runs · OUTSIDE the first 3 "
           "in the betting · jumps 2016-26 · test v HALF the tracks held back · CLV = price taken v Betfair SP",
           "  hidden excuse = the bad runs: a DNF · one was first back after 60+ days · today a NEW CHASER · today a "
           "CLASS DROP below both · today's trip 2f+ different from BOTH · ground different from BOTH · track type "
           "different from BOTH"]
    for lab, m in (("reference: ALL runners outside the top 3, up to 50/1", out_top3 & upto50),
                   ("TWO BAD RUNS, 4/1-10/1", out_top3 & bad2 & b1),
                   ("TWO BAD RUNS, 10/1-20/1", out_top3 & bad2 & b2),
                   ("TWO BAD RUNS, 20/1-50/1", out_top3 & bad2 & b3),
                   ("two bad runs, up to 50/1, NO hidden excuse", out_top3 & bad2 & upto50 & ~anyex),
                   ("  excuse: a DNF in the 2", out_top3 & bad2 & upto50 & ex["dnf"]),
                   ("  excuse: a bad run was FIRST BACK", out_top3 & bad2 & upto50 & ex["firstback"]),
                   ("  excuse: NEW CHASER today", out_top3 & bad2 & upto50 & ex["newchaser"]),
                   ("  excuse: CLASS DROP today", out_top3 & bad2 & upto50 & ex["classdrop"]),
                   ("  excuse: TRIP different from both", out_top3 & bad2 & upto50 & ex["trip"]),
                   ("  excuse: GROUND different from both", out_top3 & bad2 & upto50 & ex["ground"]),
                   ("  excuse: TRACK TYPE different from both", out_top3 & bad2 & upto50 & ex["track"])):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", minn=50))
        out.append(ln(m & held, "  HELD-BACK", minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def proven_bad_test(hist, horse_names: dict) -> str:
    """Harry 21 Dec: TWO BAD RUNS (4th or worse / didn't finish in both last 2 jumps runs) BUT PROVEN: in the year before
    today it WON, or was 2nd to a BETTER horse (the winner of that race won again before today). If that good run was
    at a SIMILAR track (same track type as today) - fine; if not, it needs PROOF it handles today's conditions: any
    earlier jumps run in the first 3 on the SAME ground band AND the same track type as today. Jumps, all prices up to
    50/1, the report price (10am with BB_PRICE=10am), 2026 locked by the reporter, HALF the tracks held back."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    p30 = o["p30"]
    winner_of = {rid: next((h for h, p, _o, _s in r[4] if p == 1), None) for rid, r in races.items()}
    jwins = {hid: [x[0] for x in sq if x[2] == 1 and races[x[1]][2] in ("H", "C")] for hid, sq in seqs.items()}
    bad2, held = np.zeros(n, bool), np.zeros(n, bool)
    prov_sim, prov_else_proof, prov_else_noproof, unproven = (np.zeros(n, bool) for _ in range(4))
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        for k in range(2, len(jr)):
            a, b, now = jr[k - 2], jr[k - 1], jr[k]
            if (a[2] is not None and a[2] <= 3) or (b[2] is not None and b[2] <= 3):
                continue
            i = idx.get((int(now[3].replace("-", "")), now[4]))
            if i is None:
                continue
            bad2[i] = True
            rt = races[now[1]]
            held[i] = int(hashlib.md5(rt[6].encode()).hexdigest(), 16) % 2 == 0
            good = []  # its good runs in the year before today (not the last 2): (track type, ground)
            for x in jr[:k - 2]:
                if now[0] - x[0] > 365:
                    continue
                rx = races[x[1]]
                if x[2] == 1:
                    good.append(rx)
                elif x[2] == 2:
                    w = winner_of.get(x[1])
                    if w and any(x[0] < d_ < now[0] for d_ in jwins.get(w, ())):
                        good.append(rx)
            if not good:
                unproven[i] = True
                continue
            if any(g[5] and g[5] == rt[5] for g in good):
                prov_sim[i] = True
                continue
            proof = any(x[2] is not None and x[2] <= 3 and races[x[1]][5] == rt[5] and races[x[1]][7] == rt[7]
                        and rt[7] != "?" for x in jr[:k])
            if proof:
                prov_else_proof[i] = True
            else:
                prov_else_noproof[i] = True
    ln = steam.reporter(o)
    b = bad2 & (p30 > 1) & (p30 <= 51)
    rule = prov_sim | prov_else_proof
    out = ["TWO BAD RUNS BUT PROVEN - both last 2 jumps runs 4th or worse / didn't finish · PROVEN = in the past year "
           "WON, or 2nd to a horse that WON AGAIN · if that wasn't at the same track type as today: needs a top-3 run "
           "on today's ground band AND track type · jumps · up to 50/1 · HALF the tracks held back · CLV v BSP"]
    for lab, m in (("reference: ALL two-bad-run horses", b),
                   ("THE RULE: two bad runs but proven (+ conditions check)", b & rule),
                   ("  ... proven at a SIMILAR track", b & prov_sim),
                   ("  ... proven elsewhere, WITH proof for today's ground + track", b & prov_else_proof),
                   ("compare: proven elsewhere, NO proof for today", b & prov_else_noproof),
                   ("compare: two bad runs, NOT proven in the last year", b & unproven),
                   ("THE RULE, 4/1-20/1 only", b & rule & (p30 > 5) & (p30 <= 21))):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", years=True, minn=50))
        out.append(ln(m & held, "  HELD-BACK", years=True, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def bad_but_quick_test(hist, horse_names: dict, hcap: bool = False) -> str:
    """Harry 21 Dec: RAN POORLY IN ITS LAST 3 jumps runs (4th or worse / didn't finish in all 3) BUT 2 OF THOSE 3 WERE
    GOOD FOR TIME - its own finishing time (v the track/trip standard, after the day's going; walk-forward, fitted on
    earlier years only) at least as quick as an AVERAGE WINNER of that race's class. Looks out of form on the figures,
    running well on the clock. Jumps, up to 50/1, the report price (10am with BB_PRICE=10am), 2026 locked by the
    reporter, HALF the tracks held back."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}

    def secs(t):
        try:
            t = str(t).strip()
            if ":" in t:
                m_, s_ = t.split(":")
                return int(m_) * 60 + float(s_)
            return float(t)
        except ValueError:
            return None
    rows = [r for r in race_time_flags(db, tracks=None, source="careers", walk=True) if r["code"] in ("H", "C")]
    rows.sort(key=lambda r: (r["day"], r["off"]))
    hist_: dict = {}   # hid -> [(bad?, good time? True/False/None)] its jumps runs, oldest first
    ngood = np.full(n, -1, np.int8)   # good-time runs among the last 3 (-1 = not three bad runs)
    ishc = np.zeros(n, bool)          # Harry 21 Dec: today's race is a HANDICAP
    ntimed = np.zeros(n, np.int8)
    held = np.zeros(n, bool)
    i_day = 0
    while i_day < len(rows):
        day = rows[i_day]["day"][:10]
        j = i_day
        while j < len(rows) and rows[j]["day"][:10] == day:
            j += 1
        for r in rows[i_day:j]:  # today's runners: were the last 3 all bad, and how many were good on the clock?
            for rn in r["runners"]:
                hid = rn.get("horse_id")
                last3 = hist_.get(hid, [])[-3:]
                if not hid or len(last3) < 3 or not all(b for b, _g in last3):
                    continue
                nm = horse_names.get(hid) or _norm(rn.get("horse") or "")
                i = idx.get((int(day.replace("-", "")), nm))
                if i is None:
                    continue
                ngood[i] = sum(1 for _b, g in last3 if g)
                ntimed[i] = sum(1 for _b, g in last3 if g is not None)
                held[i] = int(hashlib.md5(r["course"].encode()).hexdigest(), 16) % 2 == 0
                ishc[i] = bool(r.get("hcap"))
        for r in rows[i_day:j]:  # then record today's runs
            tab = r.get("cls_tab") or {}
            par = tab.get((r["code"], r.get("cls"))) if r.get("cls") else None
            for rn in r["runners"]:
                hid = rn.get("horse_id")
                if not hid:
                    continue
                pos = str(rn.get("position") or "").strip()
                bad = pos not in ("1", "2", "3")
                g = None
                th = secs(rn.get("time"))
                if th and par is not None and r.get("dev") is not None and pos.isdigit():
                    raw = r["dev"] + (th / r["dist"] - r["spf"]) - r.get("ga", 0.0)
                    g = raw <= par
                hist_.setdefault(hid, []).append((bad, g))
        i_day = j
    ln = steam.reporter(o)
    p30 = o["p30"]
    b = (ngood >= 0) & (p30 > 1) & (p30 <= 51)
    if hcap:
        b &= ishc
    out = [("HANDICAPS ONLY - " if hcap else "") + "BAD LAST 3, BUT QUICK - 4th or worse / didn't finish in ALL of its last 3 jumps runs · GOOD FOR TIME = own "
           "time (v standard, after going) as quick as an average WINNER of that race's class · jumps · up to 50/1 · "
           "HALF the tracks held back · CLV v BSP"]
    for lab, m in (("reference: bad last 3, ALL", b),
                   ("bad last 3, NONE good on the clock", b & (ngood == 0) & (ntimed >= 2)),
                   ("bad last 3, ONE good on the clock", b & (ngood == 1)),
                   ("THE RULE: bad last 3, 2 OR 3 good on the clock", b & (ngood >= 2)),
                   ("JUDGED (21 Dec): bad last 3, AT LEAST ONE good on the clock", b & (ngood >= 1)),
                   ("  ... all 3 good on the clock", b & (ngood == 3)),
                   ("THE RULE, 4/1-20/1 only", b & (ngood >= 2) & (p30 > 5) & (p30 <= 21))):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", years=True, minn=50))
        out.append(ln(m & held, "  HELD-BACK", years=True, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def late_sire_test(hist, horse_names: dict) -> str:
    """Harry 21 Dec: POOR HANDICAP RUNS + SIGNS OF IMPROVING - a young-ish jumps horse (5-7) with two bad runs (4th or
    worse / didn't finish in both last 2 jumps runs) running in a HANDICAP today, split by whether its SIRE's stock
    are LATE DEVELOPERS. Late-developer index (walk-forward, rebuilt each year from earlier years only): for every
    horse by the sire with jumps runs at both 5-or-younger and 7-9, its best RPR at 7-9 minus its best at 5-or-younger;
    the sire's average improvement (10+ such horses). Sires ranked into thirds each year: LATE / MIDDLE / EARLY.
    Report price (10am with BB_PRICE=10am), up to 50/1, 2026 locked by the reporter, HALF the tracks held back."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    try:
        sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    except Exception:  # noqa: BLE001
        sire = {}
    age: dict = {}
    hix: dict = {}
    Ry, Rh, Ra, Rr = [], [], [], []   # jumps runs with an RPR, as compact arrays (1GB server)
    for rid, hid, ag, rpr, d_, typ in db.execute(
            "SELECT ru.race_id, ru.horse_id, ru.age, ru.rpr, ra.date, ra.type FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ru.horse_id IS NOT NULL"):
        if ag:
            age[(rid, hid)] = int(ag)
        if ag and rpr and code(str(typ or "")) in ("H", "C"):
            Ry.append(int(str(d_)[:4]))
            Rh.append(hix.setdefault(hid, len(hix)))
            Ra.append(int(ag))
            Rr.append(float(rpr))
    Ry, Rh, Ra = (np.asarray(x, dtype=np.int64) for x in (Ry, Rh, Ra))
    Rr = np.asarray(Rr, dtype=float)
    hsire = np.array([sire.get(h_, "") for h_ in hix], dtype=object) if hix else np.zeros(0, dtype=object)
    years = sorted({o_ // 10000 for o_ in np.asarray(o["day"])})
    tier: dict = {}  # year -> {sire: 1 late / 2 middle / 3 early}
    nh = len(hix)
    for Y in years:
        m_ = Ry < Y
        yng, old = np.full(nh, -1.0), np.full(nh, -1.0)
        my = m_ & (Ra <= 5)
        np.maximum.at(yng, Rh[my], Rr[my])
        mo = m_ & (Ra >= 7) & (Ra <= 9)
        np.maximum.at(old, Rh[mo], Rr[mo])
        both = (yng > 0) & (old > 0)
        imp: dict = {}
        for h_ in np.flatnonzero(both):
            s_ = hsire[h_]
            if s_:
                imp.setdefault(s_, []).append(old[h_] - yng[h_])
        sc = {s_: float(np.mean(v)) for s_, v in imp.items() if len(v) >= 10}
        if len(sc) >= 30:
            q1, q2 = np.quantile(list(sc.values()), [1 / 3, 2 / 3])
            tier[Y] = {s_: (1 if v >= q2 else 3 if v <= q1 else 2) for s_, v in sc.items()}
    st = np.zeros(n, np.int8)   # 1 late, 2 middle, 3 early, 0 unknown
    young_ = np.zeros(n, bool)
    bad2, held = np.zeros(n, bool), np.zeros(n, bool)
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        for k in range(2, len(jr)):
            a, b, now = jr[k - 2], jr[k - 1], jr[k]
            if not races[now[1]][3]:  # today must be a HANDICAP
                continue
            if (a[2] is not None and a[2] <= 3) or (b[2] is not None and b[2] <= 3):
                continue
            i = idx.get((int(now[3].replace("-", "")), now[4]))
            if i is None:
                continue
            bad2[i] = True
            held[i] = int(hashlib.md5(races[now[1]][6].encode()).hexdigest(), 16) % 2 == 0
            ag = age.get((now[1], hid))
            young_[i] = ag is not None and 5 <= ag <= 7
            st[i] = tier.get(int(now[3][:4]), {}).get(sire.get(hid), 0)
    ln = steam.reporter(o)
    p30 = o["p30"]
    b = bad2 & (p30 > 1) & (p30 <= 51)
    out = ["POOR HANDICAP RUNS + LATE-DEVELOPING SIRE - handicap jumps today · both last 2 jumps runs 4th or worse / "
           "didn't finish · aged 5-7 · sire's stock improvement from 5-or-younger to 7-9 (best RPR, walk-forward, "
           "10+ horses) in thirds · up to 50/1 · HALF the tracks held back · CLV v BSP",
           f"  sires rated (latest year): {len(tier.get(max(tier), {})) if tier else 0}"]
    for lab, m in (("reference: two bad handicap runs, any age", b),
                   ("two bad handicap runs, aged 5-7", b & young_),
                   ("THE RULE: aged 5-7, LATE-developing sire", b & young_ & (st == 1)),
                   ("  compare: aged 5-7, MIDDLE sire", b & young_ & (st == 2)),
                   ("  compare: aged 5-7, EARLY-maturing sire", b & young_ & (st == 3)),
                   ("THE RULE, 4/1-20/1 only", b & young_ & (st == 1) & (p30 > 5) & (p30 <= 21))):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", years=True, minn=50))
        out.append(ln(m & held, "  HELD-BACK", years=True, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def midfield_test(hist, horse_names: dict, detail: str = "sharp-undulating") -> str:
    """Harry 21 Dec: everyone sees a sharp track and wants a PROMINENT racer - so do MIDFIELD runners get overlooked?
    Running style = usual position in its last 6 runs before the race (saved pace baseline, rules --pacebase):
    leads / prominent / midfield / held up. Tracks of one shape (courses.detail, e.g. sharp-undulating) v the closest
    shape as the check (sharp-flat for sharp-undulating). Jumps, up to 50/1, report price (10am with BB_PRICE=10am),
    2026 locked by the reporter. Styles are only on file from 2024, so development is ~2024-25."""
    t0 = time.time()
    db = hist.db
    from .courses import _clean, detail as _det
    o = steam.load(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sty = np.zeros(n, np.int8)
    scen = np.zeros(n, np.int8)
    det = np.zeros(n, "U24")
    cache: dict = {}
    try:
        q_ = db.execute("SELECT pr.date, pr.course, ru.horse_id, ru.horse, pr.scen, pn.sty FROM pace_runners pn"
                        " JOIN pace_races pr USING(race_id) JOIN runs ru ON ru.race_id = pn.race_id"
                        " AND ru.horse_id = pn.horse_id")
        for d_, crs, hid_, hn_, sc_r, st_r in q_:
            i = idx.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid_) or _norm(hn_ or "")))
            if i is None:
                continue
            c_ = _clean(str(crs or ""))
            if c_ not in cache:
                try:
                    cache[c_] = _det(c_, "Hurdle") or ""
                except Exception:  # noqa: BLE001
                    cache[c_] = ""
            sty[i], scen[i], det[i] = st_r, sc_r, cache[c_]
    except Exception:  # noqa: BLE001 - run rules --pacebase first
        pass
    check = {"sharp-undulating": "sharp-flat", "sharp-flat": "sharp-undulating",
             "galloping-flat": "galloping-undulating", "galloping-undulating": "galloping-flat"}.get(detail, "")
    ln = steam.reporter(o)
    p30 = o["p30"]
    b = (p30 > 1) & (p30 <= 51) & (sty > 0)
    here, chk = b & (det == detail), b & (det == check)
    SL = {1: "LEADS", 2: "PROMINENT", 3: "MIDFIELD", 4: "HELD UP"}
    tr = ", ".join(sorted({c for c, v in cache.items() if v == detail}))
    out = [f"MIDFIELD RUNNERS - {detail.upper()} tracks ({tr or '-'}) · style = usual position in its last 6 runs "
           f"(saved pace baseline) · check = {check or '-'} tracks · jumps · up to 50/1 · CLV v BSP",
           f"  runners with a style here: {here.sum()} · at the check tracks: {chk.sum()}"]
    for s_ in (3, 2, 4, 1):
        out.append(f"\n{SL[s_]}{' (THE IDEA)' if s_ == 3 else ''}:")
        out.append(ln(here & (sty == s_), f"  {detail}", years=True, minn=30))
        out.append(ln(chk & (sty == s_), f"  {check} (check)", years=True, minn=30))
    out.append("\nMIDFIELD by today's pace, " + detail + ":")
    for sc_, lab in ((1, "strong pace"), (2, "one leader"), (3, "no leader")):
        out.append(ln(here & (sty == 3) & (scen == sc_), f"  {lab}", minn=30))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def lone_ride_test(hist, horse_names: dict) -> str:
    """Harry 21 Dec: a horse with NO FORM (handicap today, both last 2 jumps runs 4th or worse / didn't finish) whose
    jockey has made the trip for THIS ONE RIDE - his only ride anywhere that day - when he usually rides 2+ on a day
    he goes racing (average over the previous 365 days, 20+ racing days; walk-forward). The jockey travelling for one
    ride says the yard wants him on it. Jumps, up to 50/1, report price (10am with BB_PRICE=10am), 2026 locked by the
    reporter, HALF the tracks held back."""
    import hashlib
    from collections import deque
    from datetime import date as _dt
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    lone_days: dict = {}  # (jockey, date) -> his usual rides per racing day (only days he had ONE ride)
    cur, win = None, deque()
    for jid, d_, k in db.execute("SELECT ru.jockey_id, ra.date, COUNT(*) FROM runs ru JOIN races2 ra USING(race_id)"
                                 " WHERE ru.jockey_id IS NOT NULL AND ru.jockey_id != '' GROUP BY ru.jockey_id, ra.date"
                                 " ORDER BY ru.jockey_id, ra.date"):
        if jid != cur:
            cur, win = jid, deque()
        od = _dt.fromisoformat(str(d_)[:10]).toordinal()
        while win and od - win[0][0] > 365:
            win.popleft()
        if k == 1 and len(win) >= 20:
            avg = sum(x[1] for x in win) / len(win)
            if avg >= 2.0:
                lone_days[(jid, str(d_)[:10])] = avg
        win.append((od, k))
    lone: dict = {}  # (race_id, horse_id) -> jockey's usual rides per day
    for rid, hid, jid, d_ in db.execute("SELECT ru.race_id, ru.horse_id, ru.jockey_id, ra.date FROM runs ru"
                                        " JOIN races2 ra USING(race_id) WHERE ru.jockey_id IS NOT NULL"):
        a_ = lone_days.get((jid, str(d_)[:10]))
        if a_:
            lone[(rid, hid)] = a_
    del lone_days
    jumps, bad2, hc, held = (np.zeros(n, bool) for _ in range(4))
    usual = np.zeros(n)
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        for k in range(len(jr)):
            now = jr[k]
            i = idx.get((int(now[3].replace("-", "")), now[4]))
            if i is None:
                continue
            jumps[i] = True
            held[i] = int(hashlib.md5(races[now[1]][6].encode()).hexdigest(), 16) % 2 == 0
            hc[i] = bool(races[now[1]][3])
            usual[i] = lone.get((now[1], hid), 0.0)
            if k >= 2:
                a, b = jr[k - 2], jr[k - 1]
                bad2[i] = not ((a[2] is not None and a[2] <= 3) or (b[2] is not None and b[2] <= 3))
    ln = steam.reporter(o)
    p30 = o["p30"]
    base = jumps & (p30 > 1) & (p30 <= 51)
    lr = usual > 0
    out = ["NO FORM + JOCKEY'S ONLY RIDE OF THE DAY - jockey has ONE ride anywhere today but usually rides 2+ on a "
           "racing day (previous 365 days, 20+ days) · no form = HANDICAP today, both last 2 jumps runs 4th or worse "
           "/ didn't finish · jumps · up to 50/1 · HALF the tracks held back · CLV v BSP",
           f"  runners with a lone-ride jockey: {(base & lr).sum()}"]
    for lab, m in (("reference: jockey's only ride of the day, any form", base & lr),
                   ("reference: no form (two bad handicap runs), any jockey", base & bad2 & hc),
                   ("THE RULE: no form + jockey's only ride of the day", base & bad2 & hc & lr),
                   ("  ... jockey usually rides 3+ a day", base & bad2 & hc & (usual >= 3)),
                   ("compare: no form, jockey has OTHER rides today", base & bad2 & hc & ~lr),
                   ("THE RULE, 4/1-20/1 only", base & bad2 & hc & lr & (p30 > 5) & (p30 <= 21))):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", years=True, minn=50))
        out.append(ln(m & held, "  HELD-BACK", years=True, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def plot_test(hist, horse_names: dict) -> str:
    """Harry 21 Dec - TRAINER INTENT in the lower grades, rule 1 'THE PLOT': a CLASS 4-5 HANDICAP today; its last 2
    jumps runs were BAD (4th or worse / didn't finish) AND in UNSUITABLE conditions (a trip band, ground or track
    type it had never won or placed on before that run); its official rating has DROPPED 5lb+ since the first of
    them; and TODAY the conditions SUIT (it has placed before at today's trip band, ground and track type).
    Decided on the 30-min price (20/1 or shorter), SETTLED AT BETFAIR SP. 2026 locked by the reporter, HALF the
    tracks held back."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    rating: dict = {}
    for rid, hid, rt in db.execute("SELECT race_id, horse_id, rating FROM runs WHERE rating IS NOT NULL"):
        if rid in races and races[rid][2] in ("H", "C"):
            rating[(rid, hid)] = float(rt)
    tb = lambda r: int(round(float(r[8] or 0) / 4.0))  # noqa: E731 - half-mile trip bands
    low, held = np.zeros(n, bool), np.zeros(n, bool)
    unsuit2, drop5, drop_any, suit3, suit2, bad2 = (np.zeros(n, bool) for _ in range(6))
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        pl_t, pl_g, pl_k = set(), set(), set()   # trip bands / ground / track types it has placed on
        uns = []                                  # per run: was it in conditions it had never placed in?
        for k, x in enumerate(jr):
            r = races[x[1]]
            uns.append(tb(r) not in pl_t or r[7] not in pl_g or r[5] not in pl_k)
            if k >= 2:
                a, b = jr[k - 2], jr[k - 1]
                i = idx.get((int(x[3].replace("-", "")), x[4]))
                if i is not None and r[3] and r[1] in (8, 9):  # handicap, Class 4 or 5
                    low[i] = True
                    held[i] = int(hashlib.md5(r[6].encode()).hexdigest(), 16) % 2 == 0
                    isbad = all(not (y[2] is not None and y[2] <= 3) for y in (a, b))
                    bad2[i] = isbad
                    unsuit2[i] = isbad and uns[k - 2] and uns[k - 1]
                    r0, rn = rating.get((a[1], hid)), rating.get((x[1], hid))
                    if r0 is not None and rn is not None:
                        drop5[i] = r0 - rn >= 5
                        drop_any[i] = True
                    s = [tb(r) in pl_t, r[7] in pl_g, r[5] in pl_k]
                    suit3[i] = all(s)
                    suit2[i] = sum(s) >= 2
            if x[2] is not None and x[2] <= 3:
                pl_t.add(tb(r))
                pl_g.add(r[7])
                pl_k.add(r[5])
    ln = steam.reporter(o)
    p30, bsp = o["p30"], o["bsp"]
    b = low & (p30 > 1) & (p30 <= 21) & (bsp > 1)
    out = ["TRAINER INTENT 1 - THE PLOT · Class 4-5 handicap · last 2 jumps runs BAD and in UNSUITABLE conditions "
           "(trip band / ground / track type never placed on before) · rating DOWN 5lb+ since · today's conditions "
           "SUIT (placed before at today's trip, ground AND track type) · decided at 30 min, 20/1 or shorter · "
           "SETTLED AT BETFAIR SP · HALF the tracks held back"]
    for lab, m in (("reference: all Class 4-5 handicappers", b),
                   ("THE PLOT: unsuited bad runs + dropped 5lb+ + suits today (all 3)", b & unsuit2 & drop5 & suit3),
                   ("  ... suits today on 2 of the 3", b & unsuit2 & drop5 & suit2),
                   ("compare: unsuited bad runs + suits today, NOT dropped 5lb", b & unsuit2 & suit3 & drop_any & ~drop5),
                   ("compare: dropped 5lb+ after bad runs in SUITABLE conditions, suits today",
                    b & bad2 & ~unsuit2 & drop5 & suit3),
                   ("compare: two bad runs, any conditions", b & bad2)):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", price=bsp, years=True, minn=50))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, years=True, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def sign_of_life_test(hist, horse_names: dict, fitness: bool = False, anysp: bool = False) -> str:
    """Harry 21 Dec (Just Forty, Lingfield): FIRST SIGN OF LIFE. A jumps MAIDEN (never won over jumps) in a HANDICAP
    today whose last run was a clear step up - completed, in the first half of the field or beaten 15L or less - at a
    BIG price (SP 16/1+), after a string of bad runs (2+ of the 3 runs before it pulled up / fell / beaten 20L+).
    Split by whether the market has noticed (today's 30-min price under half of last time's SP) and same track as
    the improved run. Decided at 30 min, 20/1 or shorter, SETTLED AT BETFAIR SP. 2026 locked by the reporter, HALF
    the tracks held back."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    sp: dict = {}
    for rid, hid, s_ in db.execute("SELECT race_id, horse_id, sp FROM runs WHERE sp IS NOT NULL AND sp > 1"):
        if rid in races and races[rid][2] in ("H", "C"):
            sp[(rid, hid)] = float(s_)
    life, maiden, hc, held, same, any_l, afterbreak = (np.zeros(n, bool) for _ in range(7))
    lastsp = np.zeros(n)
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        wins = 0
        for k in range(len(jr)):
            now = jr[k]
            if k >= 4:
                i = idx.get((int(now[3].replace("-", "")), now[4]))
                if i is not None:
                    rt = races[now[1]]
                    hc[i] = bool(rt[3])
                    maiden[i] = wins == 0
                    held[i] = int(hashlib.md5(rt[6].encode()).hexdigest(), 16) % 2 == 0
                    L = jr[k - 1]
                    rl = races[L[1]]
                    fld = len(rl[4])
                    ovr = next((ov for h_, _p, ov, _s in rl[4] if h_ == hid), None)
                    stepped = L[2] is not None and L[2] > 1 and (L[2] <= (fld + 1) // 2 or (ovr is not None and ovr <= 15))

                    def bad(x):
                        if x[2] is None:
                            return True
                        ov = next((ov for h_, _p, ov, _s in races[x[1]][4] if h_ == hid), None)
                        return ov is not None and ov >= 20
                    nbad = sum(bad(x) for x in jr[k - 4:k - 1])
                    s_ = sp.get((L[1], hid))
                    if stepped and nbad >= 2 and (anysp or (s_ and s_ >= 17)):
                        life[i] = True
                        lastsp[i] = s_ or 0.0
                        same[i] = rl[6] == rt[6]
                        # Harry 21 Dec fitness: the run of bad runs began with its first run back after 60+ days
                        afterbreak[i] = (jr[k - 4][0] - jr[k - 5][0] >= 60) if k >= 5 else False
                    any_l[i] = True
            if now[2] == 1:
                wins += 1
    ln = steam.reporter(o)
    p30, bsp = o["p30"], o["bsp"]
    b = (p30 > 1) & (p30 <= 21) & (bsp > 1) & hc & any_l
    noticed = (lastsp > 0) & (p30 <= lastsp / 2)
    if fitness and anysp:  # Harry 21 Dec: the fitness pattern WITHOUT the 16/1+ last-time SP condition
        big = lastsp >= 17
        out = ["FITNESS PATTERN, ANY PRICE LAST TIME - as the fitness pattern but last run at ANY SP · handicap today · "
               "2+ of the 3 runs before last pulled up / fell / beaten 20L+ · last run a clear step up · back at the "
               "SAME track · decided at 30 min, 20/1 or shorter · SETTLED AT BETFAIR SP · HALF the tracks held back"]
        for lab, m in (("reference: all handicappers with 4+ jumps runs", b),
                       ("JUDGED (no SP condition): the pattern + SAME track", b & life & same),
                       ("  ... last SP 16/1+ (the version that passed 2026)", b & life & same & big),
                       ("  ... last SP UNDER 16/1 (what dropping the condition adds)", b & life & same & ~big),
                       ("compare: the pattern, DIFFERENT track", b & life & ~same)):
            out.append(f"\n{lab}:")
            out.append(ln(m & ~held, "  test", price=bsp, years=True, minn=50))
            out.append(ln(m & held, "  HELD-BACK", price=bsp, years=True, minn=50))
            if _os.environ.get("BB_PRICE") == "10am":  # Harry 21 Dec: the SAME bets paid at the 10am price
                out.append(ln(m & ~held, "  test - paid at 10am", years=False, minn=50))
                out.append(ln(m & held, "  HELD-BACK - paid at 10am", years=False, minn=50))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    if fitness:  # Harry 21 Dec: it's a FITNESS pattern - maiden or not; judged line = back at the SAME track
        out = ["FITNESS PATTERN - handicap today (winners allowed) · 2+ of the 3 runs before last pulled up / fell / "
               "beaten 20L+ · last run a clear step up (completed, not a win, first half of the field or beaten 15L "
               "or less) at SP 16/1+ · JUDGED: back at the SAME track as that run · decided at 30 min, 20/1 or "
               "shorter · SETTLED AT BETFAIR SP · HALF the tracks held back"]
        for lab, m in (("reference: all handicappers with 4+ jumps runs", b),
                       ("the pattern, any track", b & life),
                       ("JUDGED: the pattern + SAME track as the improved run", b & life & same),
                       ("  ... the bad runs began after a break (60+ days) - getting fit", b & life & same & afterbreak),
                       ("  ... market noticed (today under half last SP)", b & life & same & noticed),
                       ("compare: the pattern, DIFFERENT track", b & life & ~same)):
            out.append(f"\n{lab}:")
            out.append(ln(m & ~held, "  test", price=bsp, years=True, minn=50))
            out.append(ln(m & held, "  HELD-BACK", price=bsp, years=True, minn=50))
            if _os.environ.get("BB_PRICE") == "10am":  # Harry 21 Dec: the SAME bets paid at the 10am price
                out.append(ln(m & ~held, "  test - paid at 10am", years=False, minn=50))
                out.append(ln(m & held, "  HELD-BACK - paid at 10am", years=False, minn=50))
        out.append(f"\n  ({time.time() - t0:.0f}s)")
        return "\n".join(x for x in out if x)
    out = ["FIRST SIGN OF LIFE - handicap today · jumps MAIDEN · last run a clear step up (completed, first half of the "
           "field or beaten 15L or less) at SP 16/1+ · after 2+ of the 3 runs before it pulled up / fell / beaten 20L+ "
           "· decided at 30 min, 20/1 or shorter · SETTLED AT BETFAIR SP · HALF the tracks held back"]
    for lab, m in (("reference: all handicappers with 4+ jumps runs", b),
                   ("reference: handicap MAIDENS with 4+ jumps runs", b & maiden),
                   ("THE RULE: first sign of life, maiden", b & maiden & life),
                   ("  ... market NOTICED (today under half last SP)", b & maiden & life & noticed),
                   ("  ... market NOT noticed", b & maiden & life & ~noticed),
                   ("  ... SAME track as the improved run", b & maiden & life & same),
                   ("compare: first sign of life, NOT a maiden", b & ~maiden & life)):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", price=bsp, years=True, minn=50))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, years=True, minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def bred_untried_test(hist, horse_names: dict) -> str:
    """Harry 22 Dec: BRED FOR SOMETHING IT HASN'T TRIED, at the 10am price. A hurdler / chaser with 3+ runs over jumps
    running today on GROUND (good / soft / heavy) or over a TRIP (4 bands) it has never raced on, when its SIRE's stock
    do clearly better there than they do overall (impact value 1.3x+, 100+ runs, only races before today). Picked on
    the 10am price, 20/1 or shorter, settled at Betfair SP and also shown paid at 10am. If ground AND trip are both
    new, the sire mustn't be poor (0.77x or less) at the other one. All fixed before running.
    Sires are only on file for some older runners (mostly horses still racing later), which could flatter early years:
    coverage is printed, every line is among sire-rated runners, and the judged line is repeated for full years."""
    import hashlib
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    o["p30"] = o["p10"].copy()  # this test is ALWAYS on the 10am-on-the-day price
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    try:
        sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    except Exception:  # noqa: BLE001
        sire = {}
    GOOD, BAD, MIN = 1.3, 0.77, 100
    # each jumps race -> today's runners that matter: (row in o, sire, conditions NEW to the horse, tried ones)
    who: dict = {}
    jump, has_sire, held = (np.zeros(n, bool) for _ in range(3))
    for hid, sq in seqs.items():
        seen: set = set()
        k = 0
        for x in sq:
            r = races[x[1]]
            if r[2] not in ("H", "C"):
                continue
            conds = ([("g", r[7])] if r[7] != "?" else []) + ([("t", _band(r[8]))] if r[8] else [])
            if k >= 3 and x[3] >= "2016-01-01":
                i = idx.get((int(x[3].replace("-", "")), x[4]))
                if i is not None:
                    jump[i] = True
                    has_sire[i] = bool(sire.get(hid))
                    held[i] = int(hashlib.md5(r[6].encode()).hexdigest(), 16) % 2 == 0
                    if has_sire[i]:
                        who.setdefault(x[1], []).append((i, sire[hid], [c for c in conds if c not in seen],
                                                         [c for c in conds if c in seen]))
            seen.update(conds)
            k += 1
    del idx
    rated, bred_g, bred_t, poor, avg_, tried = (np.zeros(n, bool) for _ in range(6))
    agg: dict = {}
    order = sorted((r[0], rid) for rid, r in races.items() if r[2] in ("H", "C"))
    a0 = 0
    while a0 < len(order):
        z = a0
        while z < len(order) and order[z][0] == order[a0][0]:
            z += 1
        for _d, rid in order[a0:z]:  # 1) today's runners, from the sires' records BEFORE today
            for i, s_, new, old in who.get(rid, ()):
                a = agg.get(s_)
                if not a or a["all"][0] < MIN or not a["all"][1]:
                    continue
                rated[i] = True
                base = a["all"][1] / a["all"][2]

                def rel(c):
                    v = a.get(c)
                    return v[1] / v[2] / base if v and v[0] >= MIN else None
                nr = {c: rel(c) for c in new}
                vals = [v for v in nr.values() if v is not None]
                if new and vals:
                    if max(vals) >= GOOD and min(vals) > BAD:
                        for c, v in nr.items():
                            if v is not None and v >= GOOD:
                                (bred_g if c[0] == "g" else bred_t)[i] = True
                    elif min(vals) <= BAD:
                        poor[i] = max(vals) < GOOD
                    else:
                        avg_[i] = True
                if not new:
                    tried[i] = any((rel(c) or 0) >= GOOD for c in old)
        for _d, rid in order[a0:z]:  # 2) then add today's results
            r = races[rid]
            fld = len(r[4])
            if fld < 2:
                continue
            keys = ["all"] + ([("g", r[7])] if r[7] != "?" else []) + ([("t", _band(r[8]))] if r[8] else [])
            for hid, p_, *_ in r[4]:
                s_ = sire.get(hid)
                if s_:
                    a = agg.setdefault(s_, {"all": [0, 0, 0.0]})
                    for c in keys:
                        v = a.setdefault(c, [0, 0, 0.0])
                        v[0] += 1
                        v[1] += p_ == 1
                        v[2] += 1 / fld
        a0 = z
    ln = steam.reporter(o)
    p10, bsp = o["p30"], o["bsp"]
    yr = o["day"] // 10000
    vis = (yr == steam.LOCK_YEAR) if steam.FINAL else (yr < (steam.LOCK_YEAR or 9999))
    cov = {int(y): float(has_sire[jump & (yr == y)].mean()) for y in sorted(set(yr[jump & vis]))}
    full = np.isin(yr, [y for y, c in cov.items() if c >= 0.95])
    b = rated & (p10 > 1) & (p10 <= 21) & (bsp > 1)
    bred = bred_g | bred_t
    out = ["BRED FOR SOMETHING IT HASN'T TRIED, 10am - hurdles + chases · 3+ runs over jumps · never raced over jumps on "
           "today's ground (good / soft / heavy) or over today's trip band · sire's stock win 1.3x+ as often there as "
           "they do overall (100+ runs, before today) · 20/1 or shorter at 10am · settled at Betfair SP · HALF the "
           "tracks held back",
           "  runners with a sire on file: " + " | ".join(f"{y} {c:.0%}" for y, c in cov.items())
           + "  (low years could flatter: mostly horses that raced on for years)"]
    for lab, m, yrs in (("reference: every runner with a rated sire", b, True),
                        ("JUDGED: bred for it, never tried it", b & bred, True),
                        ("  ... only years with a sire for 95%+ of runners (the fair years)", b & bred & full, True),
                        ("  ... new GROUND", b & bred_g, False), ("  ... new TRIP", b & bred_t, False),
                        ("compare: never tried it, sire AVERAGE at it", b & avg_, False),
                        ("compare: never tried it, sire POOR at it", b & poor, False),
                        ("compare: bred for it but ALREADY tried it", b & tried, False)):
        out.append(f"\n{lab}:")
        out.append(ln(m & ~held, "  test", price=bsp, years=yrs, minn=50))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, years=yrs, minn=50))
        out.append(ln(m & ~held, "  test - paid at 10am", minn=50))
        out.append(ln(m & held, "  HELD-BACK - paid at 10am", minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def raider_test(hist, horse_names: dict) -> str:
    """Harry 22 Dec (Poets Express, Pauling's one runner at Sedgefield): ONE RUNNER, MILES AWAY. Jumps race; the
    trainer's ONLY runner at the meeting (any code), at a track that had 1% or less of the trainer's jumps runners over
    the 2 years before today (100+ runners in that time, so the share means something). We have no stable locations -
    a track the trainer hardly uses stands in for 'miles away'. Picked at the 10am price, 20/1 or shorter, settled at
    Betfair SP. Splits (pattern only): the trainer's regular jockey (20%+ of its rides), and that jockey's only ride
    at the meeting. All fixed before running."""
    import hashlib
    from collections import Counter, deque
    from itertools import groupby

    from .courses import _clean
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    o["p30"] = o["p10"].copy()  # always the 10am-on-the-day price
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    known, only, rare, reg, jonly, held = (np.zeros(n, bool) for _ in range(6))
    cov: dict = {}  # year -> [jumps runners, with a trainer on file]
    win: deque = deque()  # the last 2 years' jumps runners
    tot, at, ride = Counter(), Counter(), Counter()
    clean: dict = {}
    q = db.execute("SELECT ra.date, ra.course, ra.type, ru.horse_id, ru.horse, ru.trainer_id, ru.jockey_id FROM races2 ra"
                   " JOIN runs ru USING(race_id) WHERE ra.date >= '2014-01-01' ORDER BY ra.date")
    for day, rows in groupby(q, key=lambda r: str(r[0])[:10]):
        today = date.fromisoformat(day).toordinal()
        while win and win[0][0] < today - 730:
            _d, t, c, j = win.popleft()
            tot[t] -= 1
            at[(t, c)] -= 1
            ride[(t, j)] -= 1
        rows = [(clean.setdefault(crs, _clean(str(crs or ""))), code(str(typ or "")), hid, horse, t, j)
                for _d, crs, typ, hid, horse, t, j in rows]
        meet = Counter((c, t) for c, _k, _h, _n, t, _j in rows if t)
        jmeet = Counter((c, j) for c, _k, _h, _n, _t, j in rows if j)
        jumps = [r for r in rows if r[1] in ("H", "C", "B")]
        for c, _k, hid, horse, t, j in jumps:
            cv = cov.setdefault(int(day[:4]), [0, 0])
            cv[0] += 1
            cv[1] += bool(t)
            i = idx.get((int(day.replace("-", "")), horse_names.get(hid) or _norm(horse or "")))
            if i is None or not t or tot[t] < 100:
                continue
            known[i] = True
            only[i] = meet[(c, t)] == 1
            rare[i] = at[(t, c)] <= 0.01 * tot[t]
            reg[i] = bool(j) and ride[(t, j)] >= 0.2 * tot[t]
            jonly[i] = bool(j) and jmeet[(c, j)] == 1
            held[i] = int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0
        for c, _k, _h, _n, t, j in jumps:  # only after the day is judged
            if t:
                win.append((today, t, c, j))
                tot[t] += 1
                at[(t, c)] += 1
                ride[(t, j)] += 1
    ln = steam.reporter(o)
    p10, bsp = o["p30"], o["bsp"]
    yr = o["day"] // 10000
    vis = (yr == steam.LOCK_YEAR) if steam.FINAL else (yr < (steam.LOCK_YEAR or 9999))
    b = known & (p10 > 1) & (p10 <= 21) & (bsp > 1)
    raid = b & only & rare
    ok_y = sorted(set(int(y) for y in yr[vis]))
    out = ["ONE RUNNER, MILES AWAY - jumps · the trainer's ONLY runner at the meeting · a track with 1% or less of its "
           "jumps runners in the last 2 years (100+ runners) · 20/1 or shorter at 10am · settled at Betfair SP · HALF "
           "the tracks held back",
           "  runners with a trainer on file: " + " | ".join(f"{y} {cov[y][1] / cov[y][0]:.0%}" for y in ok_y if y in cov)]
    for lab, m, yrs in (("reference: every runner from these trainers", b, True),
                        ("JUDGED: only runner, at a track it hardly uses", raid, True),
                        ("  ... with its regular jockey", raid & reg, False),
                        ("  ... with its regular jockey, on his only ride there (Poets Express type)",
                         raid & reg & jonly, False),
                        ("compare: only runner, at a track it DOES use", b & only & ~rare, False),
                        ("compare: 2+ runners, at a track it hardly uses", b & ~only & rare, False)):
        v = m & vis
        exp = (1 / bsp[v]).sum() if v.any() else 0
        out.append(f"\n{lab} · {int(o['won'][v].sum())} winners, {exp:.0f} expected from the prices:")
        out.append(ln(m & ~held, "  test", price=bsp, years=yrs, minn=50))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, years=yrs, minn=50))
    v = raid
    out.append("\nthe judged bets paid at the 10am price (old 10am prices are unreliable - don't lean on this):")
    out.append(ln(v & ~held, "  test - paid at 10am", minn=50))
    out.append(ln(v & held, "  HELD-BACK - paid at 10am", minn=50))
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)


def first_handicap_test(hist, horse_names: dict, api=None) -> str:
    """Harry 22 Dec (trainer intent 2): FIRST HANDICAP AFTER THREE QUIET RUNS. GB hurdle / chase handicap, Class 4 or
    lower; the horse's first ever handicap over jumps; its last 3 jumps runs (all non-handicaps, necessarily) were all
    unplaced (4th or worse / didn't finish) - the runs that got it a mark. Picked at the 10am price, 20/1 or shorter,
    settled at Betfair SP; since March 2025 also paid at the PROPER 10am price, with how often it beat SP. Fixed before
    running. Irish handicaps have no class on file, so they are left out."""
    import hashlib

    from . import tenam
    t0 = time.time()
    db = hist.db
    o = steam.load(db, horse_names)
    o["p30"] = o["p10"].copy()  # always the 10am-on-the-day price
    races, seqs = _career(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    keys: dict = {}  # row -> (race_id, horse_id), to price at the proper 10am price
    ex10 = np.zeros(n)
    hc4, first, quiet, longer, rested, held = (np.zeros(n, bool) for _ in range(6))
    for hid, sq in seqs.items():
        jr = [x for x in sq if races[x[1]][2] in ("H", "C")]
        hcaps = 0
        for k, now in enumerate(jr):
            r = races[now[1]]
            if r[3] and k >= 3 and (r[1] or 0) >= 8:  # level 8 = Class 4, 9 = Class 5 ...
                i = idx.get((int(now[3].replace("-", "")), now[4]))
                if i is not None:
                    hc4[i] = True
                    first[i] = hcaps == 0
                    quiet[i] = all(x[2] is None or x[2] > 3 for x in jr[k - 3:k])
                    L = jr[k - 1]
                    longer[i] = bool(r[8] and races[L[1]][8] and r[8] - races[L[1]][8] >= 3)
                    rested[i] = now[0] - L[0] >= 60
                    held[i] = int(hashlib.md5(r[6].encode()).hexdigest(), 16) % 2 == 0
                    if first[i] and quiet[i] and now[3] >= tenam.START:
                        keys[i] = (now[1], hid)
            hcaps += bool(r[3])
    ln = steam.reporter(o)
    p10, bsp = o["p30"], o["bsp"]
    yr = o["day"] // 10000
    vis = (yr == steam.LOCK_YEAR) if steam.FINAL else (yr < (steam.LOCK_YEAR or 9999))
    if api is not None:  # Harry 22 Dec: just this rule's horses, now - and never a locked year's
        tenam.fetch(db, api, [k for i, k in keys.items() if vis[i]])
    real = tenam.proper(db)
    for i, k in keys.items():
        ex10[i] = real.get(k, 0.0)
    b = hc4 & (p10 > 1) & (p10 <= 21) & (bsp > 1)
    rule = first & quiet
    out = ["FIRST HANDICAP AFTER THREE QUIET RUNS - GB hurdle / chase handicaps, Class 4 or lower · first ever handicap "
           "over jumps · last 3 jumps runs all unplaced · 20/1 or shorter at 10am · bet at Betfair SP · HALF the tracks "
           "held back"]

    def head(m, lab):
        v = m & vis
        w, e = int(o["won"][v].sum()), (1 / bsp[v]).sum() if v.any() else 0.0
        out.append(f"\n{lab}" + (f" · middle Betfair SP {np.median(bsp[v]):.1f} · {w} winners, {e:.0f} expected "
                                 f"({w / e - 1:+.0%}):" if v.any() else ":"))
    for lab, m, yrs in (("reference: every runner in these handicaps (3+ runs)", b, False),
                        ("JUDGED: first handicap after three quiet runs", b & rule, True),
                        ("  ... stepping up 3f+ in trip", b & rule & longer, False),
                        ("  ... first run for 60+ days", b & rule & rested, False),
                        ("compare: first handicap, but placed in one of its last 3", b & first & ~quiet, False),
                        ("compare: three quiet runs, NOT its first handicap", b & ~first & quiet, False)):
        head(m, lab)
        out.append(ln(m & ~held, "  test", price=bsp, years=yrs, minn=50))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, years=yrs, minn=50))
    if real:
        x = hc4 & rule & (ex10 > 1) & (ex10 <= 21) & (bsp > 1)
        head(x, "PAID AT THE PROPER 10am PRICE (from March 2025; chosen on it too)")
        out.append(ln(x & ~held, "  test - paid at 10am", price=ex10, minn=30))
        out.append(ln(x & held, "  HELD-BACK - paid at 10am", price=ex10, minn=30))
        out.append(ln(x, "  both together - paid at 10am", price=ex10, minn=30))
        wanted = [i for i in keys if vis[i]]
        out.append(f"  priced: {sum(ex10[i] > 1 for i in wanted)} of {len(wanted)} of the rule's horses had a Betfair "
                   "price at 10am; the ones over 20/1 are left out" if wanted else "")
    else:
        out.append("\nPAID AT THE PROPER 10am PRICE: not downloaded yet (oddsdl --tenam)")
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(x for x in out if x)
