"""Harry 1 Jan 2027: 'I'd like to test hot form on horses that haven't won, especially lightly raced, unexposed ones. Horses that have got back to fitness, hitting the crossbar, but got
beat by a better horse.' Then: 'don't have to have not won, but maybe [not] won this season', 'and ignore the rating'.

HIT THE CROSSBAR. Jumps handicaps in Britain and Ireland, jumps season, 2025 (prices start 17 March), best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, Rule 4 off, against
Betfair SP. Everything from results before the day of the race:
  1 NOT WON THIS SEASON  no win over hurdles or fences since 1 May (a win before that is fine)
  2 LIGHTLY RACED        8 runs or fewer over hurdles and fences
  3 FIT                  ran in the last 60 days
  4 HIT THE CROSSBAR     2nd or 3rd last time, over hurdles or fences, beaten 5 lengths or less. If the winner won easily, measured from the 2nd instead
  5 BY A BETTER HORSE    that winner has run since and won, was placed or got within 3 lengths, at least once ('not even win, just runs well')

COUNTED FIRST, before any result is looked at: under 100 on either half of the tracks and it's loosened one step at a time, in this order, stopping at the first that's enough:
  a. 12 runs or fewer   b. and beaten 8 lengths or less   c. and ran in the last 90 days
JUDGED, written down before running:
  REAL          worth more against SP than others at the same price, on both halves and overall by more than the give or take
  A BET         and backing them all the night before beats SP outright by more than the give or take
  THE HOT FORM  they also beat the same sort whose winner has run since and flopped every time, by more than the give or take (50+ of those). If not, it's just lightly raced placed horses
2026 opens ONCE (BB_FINAL=1), only after a pass, at whatever step 2025 stopped on."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date

import numpy as np

from .backed import halves
from .bspguess import CAP, MAXP, read
from .factors import code
from .livecheck import main_only
from .market2h import give_take
from .rulefour import Hole, named, sized, taken_off

LEAST, COLD, CLOSE = 100, 50, 3.0
STEPS = (("as agreed: 8 runs or fewer, beaten 5 lengths or less, ran in the last 60 days", 8, 5.0, 60), ("12 runs or fewer", 12, 5.0, 60), ("12 runs, beaten 8 lengths or less", 12, 8.0, 60),
         ("12 runs, 8 lengths, ran in the last 90 days", 12, 8.0, 90))
OVER = ("H", "C")


def priced(hist_path: str, base, year: int) -> list[dict]:
    """Every jumps handicapper at 20/1 or shorter with a main bookie at 6pm the night before, as paid with Rule 4 off."""
    out = []
    for region in ("GB", "IRE"):
        print(f"  the bookies' prices, {region} {year}", flush=True)
        got = read(hist_path, base, year, region=region)
        races, _why = sized(got, named(hist_path, got))
        if sum(not r[4] for r in races) < 30:
            print(f"  {region}: not enough priced races", flush=True)
            continue
        hole = Hole(races)
        for rid, rs, b0, b1, lost, _seen in races:
            away = taken_off(hole.size(len(rs), b0, b1)) if lost else 0.0
            for r in rs:
                p = max(main_only(r["now"]).values(), default=0.0)
                if 1 < p <= MAXP and r["bsp"] and r["bsp"] > 1:
                    out.append(dict(race=rid, horse=r["horse"], course=r["course"], day=r["day"], ire=region == "IRE", low=r["cls"] in (8, 9), took=p, paid=1 + (p - 1) * (1 - away), bsp=r["bsp"],
                                    won=r["won"] == 1, cut=away, lost=lost))
    return out


def records(db, horses: set) -> tuple[dict, dict]:
    """({horse: [(day, race, code, pos or None, lengths behind the winner)] oldest first}, {race: (winner, won easily, how far back the 2nd was)}) for these horses and whoever beat them."""
    def runs(hs):
        db.execute("DROP TABLE IF EXISTS temp.want")
        db.execute("CREATE TEMP TABLE want (h TEXT PRIMARY KEY)")
        db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(h,) for h in hs])
        out = defaultdict(list)
        for h, d, r, typ, pos, nf, ovr in db.execute("SELECT ru.horse_id, ra.date, ru.race_id, ra.type, ru.pos, ru.nf, ru.ovr FROM want JOIN runs ru ON ru.horse_id = want.h JOIN races2 ra USING(race_id)"):
            out[h].append((str(d)[:10], r, code(str(typ or "")), None if nf else pos, 0.0 if pos == 1 else ovr))
        return {h: sorted(v, key=lambda x: x[0]) for h, v in out.items()}
    mine = runs(horses)
    near = {x[1] for v in mine.values() for x in v if x[3] in (2, 3) and x[2] in OVER}
    db.execute("DROP TABLE IF EXISTS temp.near")
    db.execute("CREATE TEMP TABLE near (r TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO near VALUES (?)", [(r,) for r in near])
    first: dict = {}
    for r, h, pos, easy, ovr in db.execute("SELECT ru.race_id, ru.horse_id, ru.pos, ru.easy, ru.ovr FROM near JOIN runs ru ON ru.race_id = near.r WHERE ru.pos IN (1, 2) AND ru.nf = 0 ORDER BY ru.pos"):
        w = first.get(r)
        if pos == 1 and not w:
            first[r] = (h, bool(easy), None)
        elif pos == 2 and w and w[2] is None:
            first[r] = (w[0], w[1], ovr)
    return mine | {h: v for h, v in runs({w[0] for w in first.values()} - set(mine)).items()}, first


def season_start(day: str) -> str:
    return f"{int(day[:4]) - (day[5:] < '05-01')}-05-01"


def crossbar(horse: str, day: str, runs: dict, first: dict) -> dict | None:
    """What we'd know the night before about a horse that was 2nd or 3rd over jumps last time. None = it wasn't."""
    past = [r for r in runs.get(horse, ()) if r[0] < day]
    if not past or past[-1][2] not in OVER or past[-1][3] not in (2, 3) or past[-1][4] is None:
        return None
    d, rid, _c, _pos, ovr = past[-1]
    w = first.get(rid)
    if not w or w[0] == horse:
        return None
    jumps = [r for r in past if r[2] in OVER]
    won = [r[0] for r in jumps if r[3] == 1]
    since = [r for r in runs.get(w[0], ()) if d < r[0] < day]
    well = any(r[3] is not None and (r[3] <= 3 or (r[4] is not None and r[4] <= CLOSE)) for r in since)
    return dict(n=len(jumps), off=(date.fromisoformat(day) - date.fromisoformat(d)).days, btn=ovr - w[2] if w[1] and w[2] is not None else ovr, season=any(x >= season_start(day) for x in won), ever=bool(won),
                ran=bool(since), hot=well)


def table(rows: list[dict], runs: dict, first: dict) -> dict:
    blank = dict(n=99, off=999, btn=99.0, season=False, ever=False, ran=False, hot=False)
    got = [r | (crossbar(r["horse"], r["day"], runs, first) or blank) for r in rows]
    return {k: np.array([r[k] for r in got], object if k in ("race", "horse", "course", "day") else float if k in ("took", "paid", "bsp", "cut", "n", "off", "btn") else bool) for k in got[0]} if got else {}


def sort_of(x: dict, step: int) -> np.ndarray:
    """Rules 1 to 4 bar the season's wins."""
    _lab, n, btn, off = STEPS[step]
    return (x["n"] <= n) & (x["btn"] <= btn) & (x["off"] <= off)


def choose(x: dict) -> tuple[int, list]:
    """(the first step with enough horses, or the last; [(test half, held-back half) at each step]). Counts only."""
    held = halves(x["course"])
    n = [tuple(int((sort_of(x, s) & ~x["season"] & x["hot"] & h).sum()) for h in (~held, held)) for s in range(len(STEPS))]
    return next((s for s, k in enumerate(n) if min(k) >= LEAST), len(STEPS) - 1), n


def like(v, flags: list, x: dict, m) -> tuple[np.ndarray, np.ndarray]:
    """How much more each flagged lot is worth than others at the same price in the same country: (amounts, their covariance), whole races at a time."""
    lt, race = np.log(x["took"][m]), x["race"][m].astype(str)
    X = np.column_stack([*(f[m].astype(float) for f in flags), np.ones(int(m.sum())), lt, lt ** 2, x["ire"][m].astype(float), x["lost"][m].astype(float), x["cut"][m]])
    inv = np.linalg.pinv(X.T @ X)
    b = inv @ X.T @ v[m]
    e, i = X * (v[m] - X @ b)[:, None], np.unique(race, return_inverse=True)[1]
    s = np.column_stack([np.bincount(i, c) for c in e.T])
    k = len(flags)
    return b[:k], (inv @ (s.T @ s) @ inv)[:k, :k]


def report(x: dict, year: int, step: int, counts: list) -> str:
    held, v, every = halves(x["course"]), np.minimum(x["paid"] / x["bsp"], CAP) - 1, np.ones(len(x["race"]), bool)
    got = np.where(x["won"], x["paid"] - 1, -1.0)
    kind = sort_of(x, step)
    A, flop = kind & ~x["season"] & x["hot"], kind & ~x["season"] & x["ran"] & ~x["hot"]

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        more = ""
        if m.sum() < len(m):
            d, c = like(v, [m], x, every)
            more = f" · against others at the same price {d[0]:+.1%} (give or take {2 * c[0, 0] ** 0.5:.1%})"
        return (f"  {lab}: {int(m.sum())} horses · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · went off shorter {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%}{more}")
    out = [f"HIT THE CROSSBAR, BEATEN BY A BETTER HORSE · jumps handicaps, Britain and Ireland, {year}, best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, as paid with Rule 4 off"
           + ("" if year == 2026 else " · 2026 still shut"), "\nCOUNTED FIRST, before any result (test tracks, held-back tracks)"]
    out += [f"  {lab}: {a} and {b}{'  <- used' if s == step else ''}" for s, ((lab, *_), (a, b)) in enumerate(zip(STEPS, counts))]
    out += ["\nTHE RESULT", row("every horse", every), row("HIT THE CROSSBAR, HOT (the rule)", A), row("the same, but the winner has flopped since", flop)]
    k, hot = [int((A & h).sum()) for h in (~held, held)], ""
    if min(k) < LEAST:
        say = f"TOO FEW TO JUDGE ({k[0]} and {k[1]}, {LEAST} needed on each half)"
    else:
        (d, c), t, u = like(v, [A], x, every), like(v, [A], x, ~held)[0][0], like(v, [A], x, held)[0][0]
        out.append(f"     test tracks {t:+.1%} · held-back tracks {u:+.1%}, against others at the same price")
        real = d[0] > 2 * c[0, 0] ** 0.5 and min(t, u) > 0
        say = "NOT SHOWN" if not real else ("REAL, AND A BET" if v[A].mean() > give_take(v[A], x["race"][A]) else "REAL, but not a bet by itself") + (" - next, 2026, once" if year != 2026 else "")
        if flop.sum() >= COLD:
            (a, b), c = like(v, [A, flop], x, every)
            g = 2 * (c[0, 0] + c[1, 1] - 2 * c[0, 1]) ** 0.5
            hot = f"\n  Is it the hot form? {'YES' if a - b > g else 'NOT SHOWN'}: {a - b:+.1%} better than the ones whose winner flopped (give or take {g:.1%})"
        else:
            hot = f"\n  Is it the hot form? TOO FEW whose winner flopped ({int(flop.sum())}, {COLD} needed)"
    out += ["\nTO LOOK AT ONLY", row("never won over jumps", A & ~x["ever"]), row("has won, but not this season", A & x["ever"]), row("HAS won this season, the rest the same", kind & x["season"] & x["hot"]),
            row("the winner hasn't run again yet", kind & ~x["season"] & ~x["ran"]), row("Britain", A & ~x["ire"]), row("Ireland", A & x["ire"]), row("Britain, Class 4 and 5", A & x["low"] & ~x["ire"])]
    return "\n".join(out + [f"\nVERDICT (written down before running): {say}{hot}"])


def run(hist_path: str, base, final: bool = False) -> str:
    def load(year):
        rows = priced(hist_path, base, year)
        if not rows:
            return {}
        db = sqlite3.connect(hist_path, timeout=120)
        db.execute("PRAGMA temp_store = FILE")
        x = table(rows, *records(db, {r["horse"] for r in rows}))
        db.close()
        return x
    x = load(2025)
    if not x:
        return "Not enough night-before prices."
    step, counts = choose(x)
    if not final:
        return report(x, 2025, step, counts)
    from .ownsp import opened
    x = load(2026)
    if not x:
        return "Not enough night-before prices in 2026."
    return opened(hist_path, "--crossbar") + "\n" + report(x, 2026, step, choose(x)[1])
