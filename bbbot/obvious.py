"""Harry 22 Dec, 'outside the box': the OBVIOUS methods get priced in, and the crowd's money pushes OTHER horses out.

Step 1 (this file): give every jumps runner one point for each obvious thing in its favour and see whether horses with
lots of points really do go off too short. Every sign is worth one point and all were fixed before running. Only races
before today are used. Picked at the 10am price (20/1 or shorter), settled at Betfair SP."""
from __future__ import annotations

import hashlib
import time
from collections import Counter, deque
from datetime import date
from itertools import groupby

import numpy as np

from . import steam
from .bftest import _norm
from .factors import code

SIGNS = ("won last time out", "last 3 runs all placed (1-2-3)", "won at this course", "top rated (best RPR of last 3 v weight)",
         "trainer in form (20%+, last 14 days)", "top-10 trainer or jockey",
         "one runner sent a long way + regular jockey", "first-time headgear", "hot form (last race has worked out)",
         "low mark (at or below its last winning mark)")
JUDGE = 4  # points


class _Horse:
    __slots__ = ("pos", "won_at", "rpr", "win_mark", "geared", "last", "n")

    def __init__(self):
        self.pos = deque(maxlen=3)    # finishing positions, 99 = didn't finish
        self.won_at: set = set()
        self.rpr = deque(maxlen=3)
        self.win_mark = None
        self.geared = False
        self.last = None              # race_id of its last jumps run, if it finished
        self.n = 0


def _f(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _by_month(db, sql: str):
    """Rows in date order, a month at a time, each read finished before it's used: a long open read would stop the live
    bot saving its prices (it only waits 3 seconds)."""
    last = str(db.execute("SELECT MAX(date) FROM races2").fetchone()[0] or "")[:7]
    y, m = 2014, 1
    while f"{y}-{m:02d}" <= last:
        a = f"{y}-{m:02d}-01"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        yield from db.execute(sql, (a, f"{y}-{m:02d}-01")).fetchall()


def points(db, idx: dict, n: int, horse_names: dict) -> tuple:
    """(signs: n x 10 bool, known, held) - one pass over every jumps race in date order."""
    from .courses import _clean
    S = np.zeros((n, len(SIGNS)), bool)
    known, held = np.zeros(n, bool), np.zeros(n, bool)
    H: dict[str, _Horse] = {}
    winners: dict = {}  # race_id -> those of its first three that have won since
    placed_in: dict = {}  # horse -> last few races it was in the first three of
    w2, w1, w14 = deque(), deque(), deque()  # 2 years (raider), 1 year (big names), 14 days (in form)
    tot, at, ride = Counter(), Counter(), Counter()
    tw, jw, fr, fw = Counter(), Counter(), Counter(), Counter()
    clean: dict = {}
    q = _by_month(db,
        "SELECT ra.date, ra.race_id, ra.course, ra.type, ra.hcap, ra.cls, ra.grade, ra.region, ru.horse_id, ru.horse,"
        " ru.pos, ru.nf, ru.rpr, ru.rating, ru.wt, ru.headgear, ru.trainer_id, ru.jockey_id FROM races2 ra"
        " CROSS JOIN runs ru USING(race_id) WHERE ra.date >= ? AND ra.date < ? AND ru.horse_id IS NOT NULL"
        " ORDER BY ra.date, ra.off, ra.race_id")
    for day, rows in groupby(q, key=lambda r: str(r[0])[:10]):
        rows = list(rows)
        od = date.fromisoformat(day).toordinal()
        while w2 and w2[0][0] < od - 730:
            _d, t, c, j = w2.popleft()
            tot[t] -= 1
            at[(t, c)] -= 1
            ride[(t, j)] -= 1
        while w1 and w1[0][0] < od - 365:
            _d, t, j = w1.popleft()
            tw[t] -= 1
            jw[j] -= 1
        while w14 and w14[0][0] < od - 14:
            _d, t, w = w14.popleft()
            fr[t] -= 1
            fw[t] -= w
        big_t = {t for t, k in tw.most_common(10) if k > 0}
        big_j = {j for j, k in jw.most_common(10) if k > 0}
        for r in rows:
            clean.setdefault(r[2], _clean(str(r[2] or "")))
        meet = Counter((clean[r[2]], r[16]) for r in rows if r[16])
        jumps = [r for r in rows if code(str(r[3] or "")) in ("H", "C")]
        if day >= "2016-01-01":
            di = int(day.replace("-", ""))
            for _rid, rr in groupby(jumps, key=lambda r: r[1]):
                rr = list(rr)
                net = {}
                for r in rr:
                    h = H.get(r[8])
                    best = max((x for x in h.rpr if x), default=None) if h else None
                    if best and _f(r[14]):
                        net[r[8]] = best - _f(r[14])
                top = max(net.values()) if len(net) >= max(2, len(rr) / 2) else None
                if top is not None and sum(v == top for v in net.values()) > 1:
                    top = None
                for r in rr:
                    hid, t, j = r[8], r[16], r[17]
                    h = H.get(hid)
                    i = idx.get((di, horse_names.get(hid) or _norm(r[9] or "")))
                    if i is None or h is None or not h.n:  # a debutant has no form to be obvious about
                        continue
                    c = clean[r[2]]
                    mark = _f(r[13])
                    known[i] = True
                    held[i] = int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0
                    S[i] = (
                        h.pos[-1] == 1,
                        len(h.pos) == 3 and max(h.pos) <= 3,
                        c in h.won_at,
                        top is not None and net.get(hid) == top,
                        bool(t) and fr[t] >= 10 and fw[t] >= 0.2 * fr[t],
                        t in big_t or j in big_j,
                        bool(t and j) and tot[t] >= 100 and meet[(c, t)] == 1 and at[(t, c)] <= 0.01 * tot[t]
                        and ride[(t, j)] >= 0.2 * tot[t],
                        bool(str(r[15] or "").strip()) and not h.geared,
                        h.last is not None and any(x != hid for x in winners.get(h.last, ())),
                        bool(r[4]) and mark is not None and h.win_mark is not None and mark <= h.win_mark,
                    )
        for r in jumps:  # the day's results, only after everything today is scored
            rid, hid, t, j = r[1], r[8], r[16], r[17]
            c = clean[r[2]]
            pos = r[10] if r[10] is not None and not r[11] else None
            h = H.get(hid) or H.setdefault(hid, _Horse())
            if pos == 1:
                for old in placed_in.get(hid, ()):
                    winners.setdefault(old, set()).add(hid)
                h.won_at.add(c)
                if _f(r[13]):
                    h.win_mark = _f(r[13])
            if pos is not None and pos <= 3:
                placed_in.setdefault(hid, deque(maxlen=4)).append(rid)
            h.pos.append(pos if pos is not None else 99)
            h.rpr.append(_f(r[12]))
            h.geared = h.geared or bool(str(r[15] or "").strip())
            h.last = rid if pos is not None else None
            h.n += 1
            if t:
                w2.append((od, t, c, j))
                tot[t] += 1
                at[(t, c)] += 1
                ride[(t, j)] += 1
                w14.append((od, t, int(pos == 1)))
                fr[t] += 1
                fw[t] += pos == 1
                if pos == 1:
                    w1.append((od, t, j))
                    tw[t] += 1
                    jw[j] += 1
    return S, known, held


def test(hist, horse_names: dict) -> str:
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    o["p30"] = o["p10"].copy()  # always the 10am-on-the-day price
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    S, known, held = points(hist.db, idx, n, horse_names)
    pts = S.sum(axis=1)
    p10, bsp, won = o["p30"], o["bsp"], o["won"].astype(float)
    yr = o["day"] // 10000
    vis = (yr == steam.LOCK_YEAR) if steam.FINAL else (yr < (steam.LOCK_YEAR or 9999))
    b = known & (p10 > 1) & (p10 <= 21) & (bsp > 1)
    ln = steam.reporter(o)

    def row(m, lab):
        def roi(x):
            return f"{np.where(won[x] > 0, (bsp[x] - 1) * (1 - steam.COMM), -1.0).mean():+.1%}" if x.sum() >= 50 else "few"
        m = m & vis
        k = int(m.sum())
        if not k:
            return f"  {lab:48} none"
        w, e = int(won[m].sum()), (1 / bsp[m]).sum()
        return (f"  {lab:48} n{k:<7} {w} winners v {e:.0f} expected ({w / e - 1:+.1%}) · test {roi(m & ~held)} · held-back "
                f"{roi(m & held)} · middle SP {np.median(bsp[m]):.1f}")
    out = ["THE OBVIOUS HORSES, step 1 - do they go off too short? · hurdles + chases, at least one run over jumps · one "
           "point per obvious sign · 20/1 or shorter at 10am · bet at Betfair SP · HALF the tracks held back",
           "", row(b, "reference: every runner"), "", "BY POINTS:"]
    for k in range(6):
        out.append(row(b & (pts == k), f"{k} point{'s' if k != 1 else ''}"))
    out.append(row(b & (pts >= 6), "6+ points"))
    out += ["", f"JUDGED: {JUDGE}+ points (must do WORSE than 0-1 points on both halves):"]
    for lab, m in ((f"{JUDGE}+ points", b & (pts >= JUDGE)), ("0-1 points", b & (pts <= 1))):
        out.append(ln(m & ~held, f"  {lab} - test", price=bsp, years=True, minn=50))
        out.append(ln(m & held, f"  {lab} - HELD-BACK", price=bsp, years=True, minn=50))
    out += ["", "EACH SIGN ON ITS OWN (for the pattern only):"]
    out += [row(b & S[:, k], s) for k, s in enumerate(SIGNS)]
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(out)


def steamer_test(hist, horse_names: dict) -> str:
    """Harry 22 Dec: LATE MONEY FOR A HORSE WITH NO OBVIOUS REASON. Rule A's bets (handicap hurdle, shortened 20%+ from
    60 to 30 min, 3/1-20/1 at 30 min) split by obvious points: money for a loaded horse can be tipsters and the crowd,
    money for a plain one might be somebody who knows. JUDGED: 0-1 points. All bets settled at Betfair SP."""
    t0 = time.time()
    o = steam.load(hist.db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    S, known, held = points(hist.db, idx, n, horse_names)
    pts = S.sum(axis=1)
    p60, p30, bsp = o["p60"], o["p30"], o["bsp"]
    s60 = np.where((p60 > 1) & (p30 > 1), p60 / np.where(p30 > 1, p30, 1), 0.0)
    b = (np.char.startswith(o["kind"].astype(str), "Hurdle handicap") & known & (p30 >= 4) & (p30 <= 21) & (s60 > 0)
         & (bsp > 1))
    a = b & (s60 >= 1.20)
    yr = o["day"] // 10000
    vis = (yr == steam.LOCK_YEAR) if steam.FINAL else (yr < (steam.LOCK_YEAR or 9999))
    ln = steam.reporter(o)
    out = ["LATE MONEY, NO OBVIOUS REASON - Rule A bets (handicap hurdle, shortened 20%+ from 60 to 30 min, 3/1-20/1) "
           "split by obvious points · bet at Betfair SP · HALF the tracks held back"]

    def block(m, lab, years=True):
        v = m & vis
        if not v.any():
            out.append(f"\n{lab}: none")
            return
        w, e = int(o["won"][v].sum()), (1 / bsp[v]).sum()
        out.append(f"\n{lab} · middle Betfair SP {np.median(bsp[v]):.1f} · {w} winners, {e:.0f} expected ({w / e - 1:+.0%}):")
        out.append(ln(m & ~held, "  test", price=bsp, years=years, minn=30))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, years=years, minn=30))
    block(a, "all of Rule A")
    block(a & (pts <= 1), "JUDGED: steamers with 0-1 obvious points")
    block(a & (pts >= 2), "compare: steamers with 2+ obvious points")
    block(b & ~a & (pts <= 1), "reference: 0-1 points, NOT steamers", years=False)
    out.append("\nby points (pattern only):")
    for k in range(5):
        m = a & vis & ((pts == k) if k < 4 else (pts >= 4))
        if m.any():
            w, e = int(o["won"][m].sum()), (1 / bsp[m]).sum()
            out.append(f"  {k}{'+' if k == 4 else ''} points: {int(m.sum())} bets · {w} winners v {e:.0f} expected ({w / e - 1:+.0%})")
    out.append(f"\n  ({time.time() - t0:.0f}s)")
    return "\n".join(out)
