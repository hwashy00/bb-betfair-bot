"""Harry 1 Jan 2027: 'what about narrowing it to only counting hot form at tracks that are similar with the same ground conditions?' With what he'd said on 18 Dec: 'the ones I like ran well a
few runs ago, that race was hot, had a couple of races where conditions don't suit.' (Tried then on Grade 3 hurdles at stiff tracks only, 96 bets, at the price 30 minutes before.)

BACK IN ITS CONDITIONS. Jumps handicaps in Britain and Ireland, jumps season, 2025 (prices start 17 March), best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, Rule 4 off, against
Betfair SP. Everything from results before the day of the race, and runs over hurdles and fences only:
  1 A HOT RUN         in the last year, but not last time: won or beaten 5 lengths or less, and a horse that finished in front of it, or within 5 lengths behind, has won over jumps since
  2 SAME CONDITIONS   that run was at the same type of track as tomorrow (galloping, sharp or stiff) on the same ground (good, soft or heavy)
  3 AN EXCUSE SINCE   it has run since and not won, and every one of those runs was at the wrong type of track or on the wrong ground for what it gets tomorrow
  4 FIT               ran in the last 60 days
STIFF is the usual list plus Harry's own (Exeter, Leicester). Windsor is sharp over jumps. GOOD takes in good to firm down to good to soft and yielding; the main word counts, not 'in places'.

COUNTED FIRST, before any result: under 100 on either half of the tracks and it's loosened, in this order, stopping at the first that's enough:
  a. the hot run beaten 8 lengths or less   b. and ran in the last 90 days
JUDGED, written down before running:
  REAL            worth more against SP than others at the same price, on both halves and overall by more than the give or take
  A BET           and backing them all the night before beats SP outright by more than the give or take
  THE CONDITIONS  they also beat horses with the same sort of hot run that don't get its conditions back tomorrow, by more than the give or take (50+ of those)
The eighth go at hot form, so a pass on 2025 isn't enough by itself: 2026 opens ONCE (BB_FINAL=1), only after a pass, at whatever step 2025 stopped on."""
from __future__ import annotations

import sqlite3
from collections import defaultdict

import numpy as np

from .backed import halves
from .bspguess import CAP
from .courses import _clean, group
from .crossbar import COLD, LEAST, OVER, days, like, priced
from .factors import code
from .market2h import give_take
from .rules import EXETER_GROUP, going_group

NEAR, YEAR = 5.0, 365
STEPS = (("as agreed: hot run beaten 5 lengths or less, ran in the last 60 days", 5.0, 60), ("hot run beaten 8 lengths or less", 8.0, 60), ("8 lengths, ran in the last 90 days", 8.0, 90))


def sort_of_track(course: str) -> str:
    c = _clean(course or "")
    return "stiff" if c in EXETER_GROUP else "sharp" if c == "Windsor" else group(course or "", "Hurdle")


class Form:
    def __init__(self, db, rows: list[dict]):
        self.db, self.runs, self.name, self.tomorrow = db, defaultdict(list), {}, {}
        for r, c, g in self._join("race_id", {x["race"] for x in rows}, "DISTINCT ru.race_id, ra.course, ra.going", "1"):
            self.tomorrow[r] = (sort_of_track(c), going_group(g))
        for h, n, d, r, typ, c, g, pos, nf, ovr in self._join("horse_id", {x["horse"] for x in rows}, "ru.horse_id, ru.horse, ra.date, ru.race_id, ra.type, ra.course, ra.going, ru.pos, ru.nf, ru.ovr", "1"):
            self.name[h] = n
            self.runs[h].append((str(d)[:10], r, code(str(typ or "")) in OVER, None if nf else pos, 0.0 if pos == 1 else ovr, sort_of_track(c), going_group(g), _clean(c or "")))
        for v in self.runs.values():
            v.sort(key=lambda x: x[0])
        most = max(s[1] for s in STEPS)
        want = {x[1] for r in rows for x in self.runs[r["horse"]] if x[2] and x[0] < r["day"] and days(x[0], r["day"]) <= YEAR and x[3] is not None and x[4] is not None and x[4] <= most}
        self.field, self.wins = defaultdict(list), defaultdict(list)
        for r, h, pos, ovr in self._join("race_id", want, "ru.race_id, ru.horse_id, ru.pos, ru.ovr", "ru.nf = 0 AND ru.pos IS NOT NULL"):
            self.field[r].append((h, 0.0 if pos == 1 else ovr))
        for h, d, typ in self._join("horse_id", {h for v in self.field.values() for h, _o in v}, "ru.horse_id, ra.date, ra.type", "ru.pos = 1 AND ru.nf = 0"):
            if code(str(typ or "")) in OVER:
                self.wins[h].append(str(d)[:10])

    def _join(self, key: str, want: set, cols: str, where: str) -> list:
        self.db.execute("DROP TABLE IF EXISTS temp.want")
        self.db.execute("CREATE TEMP TABLE want (k TEXT PRIMARY KEY)")
        self.db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(k,) for k in want])
        return self.db.execute(f"SELECT {cols} FROM want JOIN runs ru ON ru.{key} = want.k JOIN races2 ra USING(race_id) WHERE {where}").fetchall()

    def hot(self, horse: str, x: tuple, day: str) -> int:
        """How many that finished in front of it, or within 5 lengths behind, have won since."""
        return sum(h != horse and o is not None and o <= x[4] + NEAR and any(x[0] < w < day for w in self.wins.get(h, ())) for h, o in self.field.get(x[1], ()))


def look(horse: str, race: str, day: str, f: Form, far: float) -> dict:
    """The night before. kind: 'back' (the rule bar fitness), 'flopped' (its conditions, but a run since suited as well), 'other' (a hot run, but not in tomorrow's conditions), '' (none)."""
    out = dict(kind="", off=999, two=False, track=False, ground=False, run=None, since=[])
    every = [x for x in f.runs.get(horse, ()) if x[0] < day]
    want = f.tomorrow.get(race, ("?", "?"))
    if not every or "?" in want:
        return out
    out["off"], past, rank = days(every[-1][0], day), [x for x in every if x[2]], {"": 0, "other": 1, "flopped": 2, "back": 3}
    for i, x in enumerate(past[:-1]):
        since = past[i + 1:]
        if days(x[0], day) > YEAR or x[3] is None or x[4] is None or x[4] > far or any(s[3] == 1 for s in since):
            continue
        n = f.hot(horse, x, day)
        if not n:
            continue
        if (x[5], x[6]) != want:
            k = "other"
        else:
            k = "back" if all("?" not in s[5:7] and (s[5], s[6]) != want for s in since) else "flopped"
        if rank[k] >= rank[out["kind"]]:                                       # the latest of the best sort
            out |= dict(kind=k, two=n >= 2, track=all(s[5] != want[0] for s in since), ground=all(s[6] != want[1] for s in since), run=x, since=since)
    return out


def table(rows: list[dict], f: Form) -> dict:
    """One set of columns, with what each step makes of each horse."""
    got = []
    for r in rows:
        looks = {far: look(r["horse"], r["race"], r["day"], f, far) for far in {s[1] for s in STEPS}}
        q = r | dict(shape=f.tomorrow.get(r["race"], ("?", "?"))[0], going=f.tomorrow.get(r["race"], ("?", "?"))[1])
        for s, (_lab, far, off) in enumerate(STEPS):
            k = looks[far]
            q |= {f"kind{s}": k["kind"] if k["off"] <= off else "", f"two{s}": k["two"], f"track{s}": k["track"], f"ground{s}": k["ground"]}
        got.append(q)
    num, yes = ("took", "paid", "bsp", "cut"), ("ire", "low", "won", "lost", *(f"{c}{s}" for c in ("two", "track", "ground") for s in range(len(STEPS))))
    return {k: np.array([r[k] for r in got], float if k in num else bool if k in yes else object) for k in got[0]} if got else {}


def choose(x: dict) -> tuple[int, list]:
    """(the first step with enough horses, or the last; the counts on each half). Counts only."""
    held = halves(x["course"])
    n = [tuple(int(((x[f"kind{s}"] == "back") & h).sum()) for h in (~held, held)) for s in range(len(STEPS))]
    return next((s for s, k in enumerate(n) if min(k) >= LEAST), len(STEPS) - 1), n


def examples(rows: list[dict], f: Form, x: dict, step: int, n: int = 5) -> str:
    """A few horses that fit, spread through the year, with what it liked and what was wrong since. No results."""
    i = np.flatnonzero(x[f"kind{step}"] == "back")
    if not len(i):
        return ""
    out = ["\nHOW IT READ A FEW OF THEM (spread through the year, results left out on purpose)"]
    for j in sorted(i, key=lambda j: rows[j]["day"])[:: max(len(i) // n, 1)][:n]:
        r, want = rows[j], f.tomorrow[rows[j]["race"]]
        k = look(r["horse"], r["race"], r["day"], f, STEPS[step][1])
        h = k["run"]
        wrong = [f"{s[7]} ({' and '.join([*([f'{s[5]} track'] if s[5] != want[0] else []), *([f'{s[6]} ground'] if s[6] != want[1] else [])])})" for s in k["since"]]
        out.append(f"  {f.name.get(r['horse'], '?')}, {r['day']} at {r['course']} ({want[0]}, {want[1]}): hot run {h[0]} at {h[7]} ({h[5]}, {h[6]}), {'won' if h[3] == 1 else f'beaten {h[4]:g}L'} · wrong since: {', '.join(wrong)}")
    return "\n".join(out)


def report(x: dict, year: int, step: int, counts: list, shown: str = "") -> str:
    held, v, every = halves(x["course"]), np.minimum(x["paid"] / x["bsp"], CAP) - 1, np.ones(len(x["race"]), bool)
    got, kind = np.where(x["won"], x["paid"] - 1, -1.0), x[f"kind{step}"]
    A, B, track, ground = kind == "back", kind == "other", x[f"track{step}"], x[f"ground{step}"]

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        more = ""
        if m.sum() < len(m):
            d, c = like(v, [m], x, every)
            more = f" · against others at the same price {d[0]:+.1%} (give or take {2 * c[0, 0] ** 0.5:.1%})"
        return (f"  {lab}: {int(m.sum())} horses · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · went off shorter {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%}{more}")
    out = [f"HOT FORM, BACK IN ITS CONDITIONS · jumps handicaps, Britain and Ireland, {year}, best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, as paid with Rule 4 off"
           + ("" if year == 2026 else " · 2026 still shut"), "\nCOUNTED FIRST, before any result (test tracks, held-back tracks)"]
    out += [f"  {lab}: {a} and {b}{'  <- used' if s == step else ''}" for s, ((lab, *_), (a, b)) in enumerate(zip(STEPS, counts))]
    out += [shown, "\nTHE RESULT", row("every horse", every), row("BACK IN ITS CONDITIONS, WITH AN EXCUSE SINCE (the rule)", A), row("the same sort of hot run, but tomorrow's track or ground is different", B)]
    k, same = [int((A & h).sum()) for h in (~held, held)], ""
    if min(k) < LEAST:
        say = f"TOO FEW TO JUDGE ({k[0]} and {k[1]}, {LEAST} needed on each half)"
    else:
        (d, c), t, u = like(v, [A], x, every), like(v, [A], x, ~held)[0][0], like(v, [A], x, held)[0][0]
        out.append(f"     test tracks {t:+.1%} · held-back tracks {u:+.1%}, the rule against others at the same price")
        real = d[0] > 2 * c[0, 0] ** 0.5 and min(t, u) > 0
        say = "NOT SHOWN" if not real else ("REAL, AND A BET" if v[A].mean() > give_take(v[A], x["race"][A]) else "REAL, but not a bet by itself") + (" - next, 2026, once" if year != 2026 else "")
        if B.sum() >= COLD:
            (a, b), c = like(v, [A, B], x, every)
            g = 2 * (c[0, 0] + c[1, 1] - 2 * c[0, 1]) ** 0.5
            same = f"\n  Is it the conditions? {'YES' if a - b > g else 'NOT SHOWN'}: {a - b:+.1%} better than hot runs in other conditions (give or take {g:.1%})"
        else:
            same = f"\n  Is it the conditions? TOO FEW to compare with ({int(B.sum())}, {COLD} needed)"
    out += ["\nTO LOOK AT ONLY", row("  its conditions, but it's flopped in them since", kind == "flopped"), row("  two or more have won since", A & x[f"two{step}"]), row("  wrong track every time since", A & track),
            row("  wrong ground every time since", A & ground), *(row(f"  {s} tracks", A & (x["shape"] == s)) for s in ("galloping", "sharp", "stiff")), *(row(f"  {g} ground", A & (x["going"] == g)) for g in ("good", "soft", "heavy")),
            row("  Britain", A & ~x["ire"]), row("  Ireland", A & x["ire"]), row("  Britain, Class 4 and 5", A & x["low"] & ~x["ire"])]
    return "\n".join([o for o in out if o] + [f"\nVERDICT (written down before running): {say}{same}"])


def run(hist_path: str, base, final: bool = False) -> str:
    def load(year):
        rows = priced(hist_path, base, year)
        if not rows:
            return [], None, {}
        db = sqlite3.connect(hist_path, timeout=120)
        db.execute("PRAGMA temp_store = FILE")
        f = Form(db, rows)
        db.close()
        return rows, f, table(rows, f)
    rows, f, x = load(2025)
    if not x:
        return "Not enough night-before prices."
    step, counts = choose(x)
    if not final:
        return report(x, 2025, step, counts, examples(rows, f, x, step))
    from .ownsp import opened
    rows, f, x = load(2026)
    if not x:
        return "Not enough night-before prices in 2026."
    return opened(hist_path, "--samespot") + "\n" + report(x, 2026, step, choose(x)[1])
