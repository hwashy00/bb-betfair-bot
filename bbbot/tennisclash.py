"""Harry 2 Jan 2027: 'a database of all challenger playstyles, then look at how playstyles counter each other' - and 2026 locked off so the
test can't cheat. Men's Challengers. No bet is counted here: this is the styles, and whether they really counter each other.

2026 IS NEVER READ: results and Betfair prices stop at 31 December 2025, in the database query itself. It's for one go at a betting rule later.

THE STYLE of a player before a match = his own matches in the 365 days BEFORE it (10+ with stats, any level), each against what's normal on that
surface, then set against the other players active that month:
  power  = aces per service point
  lean   = return points won less service points won: a returner or a server, whatever his level
  length = minutes per point, the nearest thing these files have to rally length (slow walkers look like grinders too)
Five types, fixed before any result was seen:
  BIG SERVER       power in the top third, leans to serve
  GRINDER          leans to return (top third), points longer than most
  QUICK RETURNER   leans to return (top third), points shorter than most
  SHORT POINTS     not one of those, points in the shortest third
  ALL-ROUNDER      everyone else
What these files can't show: forehand, backhand, slice, net play. Saved in table cstyle, one row per player per Challenger match.

WHO COUNTERS WHO: each pair of different types, on clay and off it (20 match-ups), in points of win chance, two ways:
  'v ability' = wins against what the two players' ratings say (Elo, overall and on the surface) - do styles counter each other at all?
  'v Betfair' = wins against Betfair's price at the start, margin out - does the market miss it?

JUDGED, written down before running: the map is learnt on 2016-21, then every 2022-25 match is scored by what the map says about it, stronger
match-ups counting for more, NO picking of match-ups. REAL = over 0 by more than the give or take, and over 0 on both halves of the
tournaments. 'v ability' and 'v Betfair' each get their own answer. Only 'v Betfair' could ever make money."""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict, deque
from datetime import date, timedelta
from itertools import groupby

import numpy as np

from . import tennischall, tennissp
from .market2h import give_take
from .tennis import connect
from .tennismodel import _k

LOCK, LEARN, CHECK, MIN_MATCHES, MIN_CELL = "2026-01-01", (2016, 2021), (2022, 2025), 10, 100
TYPES = ("BIG SERVER", "GRINDER", "QUICK RETURNER", "SHORT POINTS", "ALL-ROUNDER")
MORE = ("w_svpt", "w_1won", "w_2won", "w_ace", "l_svpt", "l_1won", "l_2won", "l_ace", "minutes")
SHRINK = 300        # a match-up's figure is pulled towards 0 as if it had this many more matches at nothing


def sides(more) -> tuple | None:
    """((ace rate, service won, return won, minutes a point) for the winner, the same for the loser) - None without full stats."""
    ws, w1, w2, wa, ls, l1, l2, la, mins = more[:9]
    if any(math.isnan(x) for x in more[:8]) or ws < 20 or ls < 20:
        return None
    w, lo, per = (w1 + w2) / ws, (l1 + l2) / ls, mins / (ws + ls)
    if not 0.2 < w < 1 or not 0.1 < lo < 1:
        return None
    per = per if 0.35 <= per <= 1.3 else math.nan          # a wrong clock in the file
    return (wa / ws, w, 1 - lo, per), (la / ls, lo, 1 - w, per)


def kind(x: tuple, cut: dict) -> str:
    """The type, from (power, lean, length) and the month's cut-off points."""
    power, lean, length = x
    if power >= cut["power"][1] and lean < cut["lean_mid"]:
        return TYPES[0]
    if lean >= cut["lean"][1]:
        return TYPES[1] if length >= cut["length_mid"] else TYPES[2]
    return TYPES[3] if length <= cut["length"][0] else TYPES[4]


class Styles:
    """Everybody's last 365 days, and the type that makes them."""

    def __init__(self):
        self.q, self.normal, self.month, self.cut, self.seen = defaultdict(deque), defaultdict(lambda: [0, 0.0, 0.0, 0, 0.0]), "", None, {}

    def figures(self, p: str, d: date) -> tuple | None:
        q = self.q[p]
        while q and (d - q[0][0]).days > 365:
            q.popleft()
        length = [x[3] for x in q if not math.isnan(x[3])]
        if len(q) < MIN_MATCHES or len(length) < MIN_MATCHES // 2:
            return None
        return sum(x[1] for x in q) / len(q), sum(x[2] for x in q) / len(q), sum(length) / len(length)

    def of(self, p: str, d: date) -> tuple[str, tuple] | None:
        if d.isoformat()[:7] != self.month:                  # the cut-offs move once a month, on players seen so far
            self.month = d.isoformat()[:7]
            live = [f for who, last in self.seen.items() if (d - last).days <= 365 and (f := self.figures(who, d))]
            if len(live) >= 30:
                a = np.array(live)
                t = lambda k: tuple(np.quantile(a[:, k], (1 / 3, 2 / 3)))  # noqa: E731
                self.cut = dict(power=t(0), lean=t(1), length=t(2), lean_mid=float(np.median(a[:, 1])), length_mid=float(np.median(a[:, 2])))
            else:
                self.cut = None
        x = self.figures(p, d) if self.cut else None
        return (kind(x, self.cut), x) if x else None

    def learn(self, d: date, surface: str, who: tuple, two: tuple) -> None:
        n = self.normal[surface]                             # matches, aces, service won, matches with a clock, minutes a point
        if n[0] >= 200 and n[3] >= 50:
            for p, (ace, sv, rt, per) in zip(who, two):
                self.q[p].append((d, ace - n[1] / n[0], (rt - (1 - n[2] / n[0])) - (sv - n[2] / n[0]), per - n[4] / n[3]))
                self.seen[p] = d
        n[0] += 1
        n[1] += (two[0][0] + two[1][0]) / 2
        n[2] += (two[0][1] + two[1][1]) / 2
        if not math.isnan(two[0][3]):
            n[3] += 1
            n[4] += two[0][3]


def build(ms: list[dict], also: list | None = None) -> tuple[list[tuple], list[tuple], dict]:
    """(a row per Challenger match with both styles known, rows for cstyle, each player's last type). A day is read before it's learnt from.
    also: a list that gets the match itself for every row, in step."""
    st, elo, n = Styles(), defaultdict(float), defaultdict(int)
    out, save, latest = [], [], {}
    for day, g in groupby(ms, key=lambda m: m["day"]):
        g, d = list(g), date.fromisoformat(day)
        for m in g:
            w, lo = m["w"], m["l"]
            if not m["chall"] or w == lo:
                continue
            a, b = st.of(w, d), st.of(lo, d)
            for p, x in ((w, a), (lo, b)):
                if x and day < LOCK:
                    save.append((day, p, x[0], *(round(v, 5) for v in x[1]), len(st.q[p])))
            if not a or not b or min(n[w], n[lo]) < 10:
                continue
            s = m["surface"]
            gap = ((elo[(w, "")] - elo[(lo, "")]) + (elo[(w, s)] - elo[(lo, s)])) / 2 / 174
            fair = tennissp._pair(m["mk"][4], m["mk"][5]) if m["mk"] else None
            if also is not None:
                also.append(m)
            out.append((int(day[:4]), s == "Clay", a[0], b[0], gap, math.nan if fair is None else fair, f"{re.sub(r'[^a-z]', '', str(m['tourney']).lower())}|{day[:4]}"))
        for m in g:
            w, lo, s = m["w"], m["l"], m["surface"]
            if w == lo:
                continue
            for p in (w, lo):
                n[p] += 1
            for key in ("", s) if s else ("",):
                e = 1 / (1 + 10 ** ((elo[(lo, key)] - elo[(w, key)]) / 400))
                for p, sg in ((w, 1), (lo, -1)):
                    n[(p, key)] += 1
                    elo[(p, key)] += sg * _k(n[(p, key)]) * (1 - e)
            two = sides(m["more"]) if s else None
            if two:
                st.learn(d, s, (w, lo), two)
    end = date.fromisoformat(LOCK) - timedelta(days=1)
    for p, last in list(st.seen.items()):
        x = st.of(p, end) if (end - last).days <= 365 else None
        if x:
            latest[p] = (x[0], elo[(p, "")], x[1])
    return out, save, latest


def save_styles(db, save: list[tuple]) -> None:
    with db:
        db.execute("DROP TABLE IF EXISTS cstyle")
        db.execute("CREATE TABLE cstyle (day TEXT, player TEXT, style TEXT, power REAL, lean REAL, length REAL, matches INTEGER)")
        db.executemany("INSERT INTO cstyle VALUES (?,?,?,?,?,?,?)", save)
        db.execute("CREATE INDEX cstyle_p ON cstyle (player, day)")


def slope(gap: np.ndarray) -> float:
    """How much a rating gap is really worth, so 'ability' is a fair win chance. gap = winner's rating less the loser's."""
    k = 1.0
    for _ in range(50):
        p = 1 / (1 + np.exp(-k * gap))
        step = (gap * (1 - p)).sum() / max((gap ** 2 * p * (1 - p)).sum(), 1e-9)
        k += step
        if abs(step) < 1e-9:
            break
    return float(k)


def report(rows: list[tuple], latest: dict, n_saved: int) -> str:
    yr, clay, sw, sl, gap, fair, ev = (np.array(c, object if i in (2, 3, 6) else float) for i, c in enumerate(zip(*rows))) if rows else [np.array([])] * 7
    out = ["CHALLENGER PLAYSTYLES - who counters who. Nothing is bet or judged on money here. 2026 was not read.",
           f"  {n_saved} player-matches given a style · {len(rows)} matches with both players' styles known",
           "\n1. THE TYPES, as they stood at the end of 2025 (the highest rated of each - do these look right?)"]
    for t in TYPES:
        who = sorted((p for p, x in latest.items() if x[0] == t), key=lambda p: -latest[p][1])
        out.append(f"  {t} ({len(who)}): " + ", ".join(p.title() for p in who[:8]))
    learn = (yr >= LEARN[0]) & (yr <= LEARN[1])
    later = (yr >= CHECK[0]) & (yr <= CHECK[1])
    if learn.sum() < 500 or later.sum() < 500:
        return "\n".join(out + [f"\nNot enough matches to look at match-ups ({int(learn.sum())} up to {LEARN[1]}, {int(later.sum())} after)."])
    ability = 1 / (1 + np.exp(-slope(gap[learn]) * gap))
    order = {t: i for i, t in enumerate(TYPES)}
    # every match is turned so the first-named type is 'ours': +(1 - chance) if it won, -(1 - chance) if it lost
    first = np.array([order[a] < order[b] for a, b in zip(sw, sl)])
    other = sw != sl
    sign = np.where(first, 1.0, -1.0)
    pair = np.array([f"{'CLAY' if c else 'HARD/GRASS'}|{min(a, b, key=order.get)}|{max(a, b, key=order.get)}" for a, b, c in zip(sw, sl, clay)], object)
    half = np.array([int(hashlib.md5(e.split("|")[0].encode()).hexdigest(), 16) % 2 == 0 for e in ev], bool)
    res = {"v ability": sign * (1 - ability), "v Betfair": sign * (1 - fair)}
    has = {k: other & ~np.isnan(v) for k, v in res.items()}
    names = [f"{s}|{a}|{b}" for s in ("CLAY", "HARD/GRASS") for i, a in enumerate(TYPES) for b in TYPES[i + 1:]]
    told: dict = {k: {} for k in res}
    out.append(f"\n2. WHO COUNTERS WHO. Points of win chance to the FIRST type over what was expected: {LEARN[0]}-{LEARN[1] % 100} then {CHECK[0]}-{CHECK[1] % 100}. Same sign both times = it repeated")
    where = ""
    for nm in names:
        s, a, b = nm.split("|")
        if s != where:
            out.append(f"  {s}")
            where = s
        bits = []
        for k, v in res.items():
            m1, m2 = (has[k] & (pair == nm) & z for z in (learn, later))
            if m1.sum() >= MIN_CELL:
                told[k][nm] = float(v[m1].sum() / (m1.sum() + SHRINK))
            bits.append(f"{k} " + " then ".join(f"{v[m].mean() * 100:+.1f}" if m.sum() >= MIN_CELL else "too few" for m in (m1, m2)) + f" ({int(m1.sum())}, {int(m2.sum())})")
        out.append(f"    {a.capitalize()} v {b.lower()}: " + " · ".join(bits))
    out.append(f"\n3. DOES IT HOLD UP? Map learnt on {LEARN[0]}-{LEARN[1] % 100}, every {CHECK[0]}-{CHECK[1] % 100} match scored by it, none picked out")
    for k, v in res.items():
        w = np.array([told[k].get(p, 0.0) for p in pair])
        m = has[k] & later & (w != 0)
        if m.sum() < 500:
            out.append(f"  {k}: TOO FEW ({int(m.sum())})")
            continue
        x = w * v / np.abs(w[m]).mean()
        gt, both = give_take(x[m], ev[m]), [x[m & h].mean() for h in (half, ~half)]
        good = x[m].mean() > gt and min(both) > 0
        out.append(f"  {k}: {'REAL' if good else 'NOT SHOWN'} · {x[m].mean() * 100:+.2f} points to the side the map likes (give or take {gt * 100:.2f}, n{int(m.sum())}) · "
                   f"halves {both[0] * 100:+.2f} and {both[1] * 100:+.2f}")
    return "\n".join(out)


def look_up(db, name: str) -> str:
    try:
        got = db.execute("SELECT player, substr(day, 1, 4) y, style, COUNT(*) FROM cstyle WHERE player LIKE ? GROUP BY 1, 2, 3 ORDER BY 1, 2, 4 DESC",
                         (f"%{tennischall._who(name)}%",)).fetchall()
    except Exception:  # noqa: BLE001 - not built yet
        return "No styles saved yet - run tennisclash first."
    by = defaultdict(list)
    for p, y, s, k in got:
        by[(p, y)].append(f"{s} {k}")
    return "\n".join([f"{p.title()} {y}: " + ", ".join(v) for (p, y), v in by.items()][:40] or [f"Nobody called '{name}' with a style."])


def run(base, get=None, player: str | None = None) -> str:
    db = connect(tennissp.best_file(base))
    if player:
        return look_up(db, player)
    said = tennischall.fetch(db, get)
    if said:
        print("  " + said, flush=True)
    print("  reading every men's result up to the end of 2025", flush=True)
    ms = tennischall.matches(db, before=LOCK, more=MORE)
    print("  working out styles, a day at a time", flush=True)
    rows, save, latest = build(ms)
    if not save:
        return f"No Challenger matches with serve stats. Levels in the files: {dict(Counter(m['level'] for m in ms).most_common(8))}"
    save_styles(db, save)
    return report(rows, latest, len(save))
