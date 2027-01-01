"""Harry 1 Jan 2027: 'I'd like to test hot form ... horses that have got back to fitness, hitting the crossbar, but got beat by a better horse.' Then: 'maybe [not] won this season',
'ignore the rating', and with Soldier's Leap in front of him (2nd, 2nd, then won at Windsor that day): 'don't think we need 8 races' and what makes the winner a better horse is what it
had ALREADY shown, not only what it does next. Settled before any 2025 result was seen; the first version was never looked at.

HIT THE CROSSBAR. Jumps handicaps in Britain and Ireland, jumps season, 2025 (prices start 17 March), best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, Rule 4 off, against
Betfair SP. Everything from results before the day of the race:
  1 HIT THE CROSSBAR     2nd or 3rd last time, over hurdles or fences, beaten 5 lengths or less. If the winner won easily, measured from the 2nd instead
  2 NOT WON THIS SEASON  no win over hurdles or fences since 1 May (a win before that is fine)
  3 FIT                  ran in the last 60 days
  4 BY A BETTER HORSE    the horse that won that race has ANY ONE of these:
     HOT RACE BEFORE  in its own last jumps race before that (within a year) it beat, or was within 5 lengths of, a horse that has won over jumps since (Modus Operendi: Kelijoe, Albie Littlewood)
     HIGHLY TRIED     in the last year, that race apart, it ran in a Class 1 or graded jumps race, or won one of Class 2 or better (Fresh Perspective)
     RAN WELL SINCE   it has run since and won, was placed or got within 3 lengths

COUNTED FIRST, before any result is looked at: under 100 on either half of the tracks and it's loosened, in this order, stopping at the first that's enough:
  a. beaten 8 lengths or less   b. and ran in the last 90 days
JUDGED, written down before running:
  REAL              worth more against SP than others at the same price, on both halves and overall by more than the give or take
  A BET             and backing them all the night before beats SP outright by more than the give or take
  THE BETTER HORSE  they also beat the same sort whose winner had none of the three, by more than the give or take (50+ of those). If not, any horse just beaten last time does as well
2026 opens ONCE (BB_FINAL=1), only after a pass, at whatever step 2025 stopped on."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date

import numpy as np

from .backed import halves
from .bspguess import CAP, MAXP, read
from .factors import code
from .formlines import level
from .livecheck import main_only
from .market2h import give_take
from .rulefour import Hole, named, sized, taken_off

LEAST, COLD, CLOSE, NEAR, YEAR = 100, 50, 3.0, 5.0, 365
STEPS = (("as agreed: beaten 5 lengths or less, ran in the last 60 days", 5.0, 60), ("beaten 8 lengths or less", 8.0, 60), ("8 lengths, ran in the last 90 days", 8.0, 90))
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


class Form:
    """What's needed from the results, fetched a step at a time so it fits a small server: our horses' careers, who won their last race, the winners' careers, who ran in the winner's race
    before that, and when those horses have won."""

    def __init__(self, db, rows: list[dict]):
        self.db = db
        self.runs = self._careers({r["horse"] for r in rows})
        last = {x[1] for r in rows if (x := self.last(r["horse"], r["day"]))}
        self.first: dict = {}
        for r, h, pos, easy, ovr in self._join("race_id", last, "ru.race_id, ru.horse_id, ru.pos, ru.easy, ru.ovr", "ru.pos IN (1, 2) AND ru.nf = 0 ORDER BY ru.pos"):
            w = self.first.get(r)
            if pos == 1 and not w:
                self.first[r] = (h, bool(easy), None)
            elif pos == 2 and w and w[2] is None:
                self.first[r] = (w[0], w[1], ovr)
        self.runs |= self._careers({w[0] for w in self.first.values()} - set(self.runs))
        before = {b[1] for r, w in self.first.items() if (b := self.before(w[0], r))}
        self.field = defaultdict(list)
        for r, h, pos, ovr in self._join("race_id", before, "ru.race_id, ru.horse_id, ru.pos, ru.ovr", "ru.nf = 0 AND ru.pos IS NOT NULL"):
            self.field[r].append((h, 0.0 if pos == 1 else ovr))
        self.wins = defaultdict(list)
        for h, d, typ in self._join("horse_id", {h for v in self.field.values() for h, _o in v}, "ru.horse_id, ra.date, ra.type", "ru.pos = 1 AND ru.nf = 0"):
            if code(str(typ or "")) in OVER:
                self.wins[h].append(str(d)[:10])

    def _join(self, key: str, want: set, cols: str, where: str) -> list:
        self.db.execute("DROP TABLE IF EXISTS temp.want")
        self.db.execute("CREATE TEMP TABLE want (k TEXT PRIMARY KEY)")
        self.db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(k,) for k in want])
        return self.db.execute(f"SELECT {cols} FROM want JOIN runs ru ON ru.{key} = want.k JOIN races2 ra USING(race_id) WHERE {where}").fetchall()

    def _careers(self, horses: set) -> dict:
        """{horse: [(day, race, code, pos or None, lengths behind the winner, class level)] oldest first}."""
        out = defaultdict(list)
        for h, d, r, typ, pos, nf, ovr, cls, grade, reg in self._join("horse_id", horses, "ru.horse_id, ra.date, ru.race_id, ra.type, ru.pos, ru.nf, ru.ovr, ra.cls, ra.grade, ra.region", "1"):
            out[h].append((str(d)[:10], r, code(str(typ or "")), None if nf else pos, 0.0 if pos == 1 else ovr, level(cls, grade, str(reg or "").upper())))
        return {h: sorted(v, key=lambda x: x[0]) for h, v in out.items()}

    def last(self, horse: str, day: str):
        """Its last run before the day, if that was a 2nd or 3rd over jumps."""
        past = [x for x in self.runs.get(horse, ()) if x[0] < day]
        return past[-1] if past and past[-1][2] in OVER and past[-1][3] in (2, 3) and past[-1][4] is not None else None

    def before(self, winner: str, race: str):
        """The winner's own last jumps race before this one, within a year, if it finished."""
        seq = self.runs.get(winner, ())
        d = next((x[0] for x in seq if x[1] == race), None)
        past = [x for x in seq if d and x[0] < d and x[2] in OVER]
        return past[-1] if past and past[-1][3] is not None and past[-1][4] is not None and days(past[-1][0], d) <= YEAR else None

    def better(self, winner: str, race: str, day: str) -> dict:
        """What makes the winner of that race a better horse, as known the night before."""
        d = next(x[0] for x in self.runs[winner] if x[1] == race)
        seq = [x for x in self.runs[winner] if x[1] != race and x[0] < day]
        b, hot, tight = self.before(winner, race), False, False
        for h, ovr in self.field.get(b[1], ()) if b else ():
            if h != winner and ovr is not None and b[4] - ovr <= NEAR and any(b[0] < w < day for w in self.wins.get(h, ())):
                hot, tight = True, tight or ovr - b[4] <= NEAR
        lately = [x for x in seq if x[2] in OVER and x[5] is not None and days(x[0], day) <= YEAR]
        since = [x for x in seq if x[0] > d]
        return dict(hot=hot, tight=tight, tried=any(x[5] <= 5 or (x[5] <= 6 and x[3] == 1) for x in lately), since=any(x[3] is not None and (x[3] <= 3 or (x[4] is not None and x[4] <= CLOSE)) for x in since))


def days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def season_start(day: str) -> str:
    return f"{int(day[:4]) - (day[5:] < '05-01')}-05-01"


BLANK = dict(off=999, btn=99.0, season=False, ever=False, twice=False, hot=False, tight=False, tried=False, since=False)


def crossbar(horse: str, day: str, f: Form) -> dict:
    """What we'd know the night before about a horse that was 2nd or 3rd over jumps last time. BLANK = it wasn't."""
    x = f.last(horse, day)
    w = f.first.get(x[1]) if x else None
    if not w or w[0] == horse:
        return BLANK
    gap = lambda r, v: r[4] - v[2] if v and v[1] and v[2] is not None else r[4]  # noqa: E731
    jumps = [r for r in f.runs[horse] if r[0] < day and r[2] in OVER]
    won, prev = [r[0] for r in jumps if r[3] == 1], jumps[-2] if len(jumps) > 1 else None
    return dict(off=days(x[0], day), btn=gap(x, w), season=any(d >= season_start(day) for d in won), ever=bool(won),
                twice=bool(prev and prev[3] in (2, 3) and prev[4] is not None and prev[4] <= NEAR)) | f.better(w[0], x[1], day)


def table(rows: list[dict], f: Form) -> dict:
    got = [r | crossbar(r["horse"], r["day"], f) for r in rows]
    return {k: np.array([r[k] for r in got], object if k in ("race", "horse", "course", "day") else float if k in ("took", "paid", "bsp", "cut", "off", "btn") else bool) for k in got[0]} if got else {}


def sort_of(x: dict, step: int) -> np.ndarray:
    """Rules 1 and 3."""
    _lab, btn, off = STEPS[step]
    return (x["btn"] <= btn) & (x["off"] <= off)


def good(x: dict) -> np.ndarray:
    return x["hot"] | x["tried"] | x["since"]


def choose(x: dict) -> tuple[int, list]:
    """(the first step with enough horses, or the last; [(test half, held-back half) at each step]). Counts only."""
    held = halves(x["course"])
    n = [tuple(int((sort_of(x, s) & ~x["season"] & good(x) & h).sum()) for h in (~held, held)) for s in range(len(STEPS))]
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
    lot = kind & ~x["season"]
    A, flop = lot & good(x), lot & ~good(x)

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
    out += ["\nTHE RESULT", row("every horse", every), row("HIT THE CROSSBAR, BEATEN BY A BETTER HORSE (the rule)", A), row("the same, but the winner had none of the three", flop)]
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
            hot = f"\n  Is it the better horse? {'YES' if a - b > g else 'NOT SHOWN'}: {a - b:+.1%} better than the ones beaten by an ordinary winner (give or take {g:.1%})"
        else:
            hot = f"\n  Is it the better horse? TOO FEW beaten by an ordinary winner ({int(flop.sum())}, {COLD} needed)"
    out += ["\nTO LOOK AT ONLY", "  what made the winner a better horse (a horse can be in more than one)", row("  hot race before", lot & x["hot"]), row("  hot race before, and only horses that finished within 5 lengths of it", lot & x["tight"]),
            row("  highly tried", lot & x["tried"]), row("  ran well since", lot & x["since"]), row("  two or more of the three", lot & (x["hot"].astype(int) + x["tried"] + x["since"] >= 2)), "  our horse",
            row("  hit the crossbar twice running", A & x["twice"]), row("  never won over jumps", A & ~x["ever"]), row("  has won, but not this season", A & x["ever"]), row("  HAS won this season, the rest the same", kind & x["season"] & good(x)),
            row("  Britain", A & ~x["ire"]), row("  Ireland", A & x["ire"]), row("  Britain, Class 4 and 5", A & x["low"] & ~x["ire"])]
    return "\n".join(out + [f"\nVERDICT (written down before running): {say}{hot}"])


def run(hist_path: str, base, final: bool = False) -> str:
    def load(year):
        rows = priced(hist_path, base, year)
        if not rows:
            return {}
        db = sqlite3.connect(hist_path, timeout=120)
        db.execute("PRAGMA temp_store = FILE")
        x = table(rows, Form(db, rows))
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
