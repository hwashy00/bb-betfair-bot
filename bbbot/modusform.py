"""Harry 2 Jan 2027: 'what about making a prediction model that doesn't look at prices' and 'why don't we introduce look back of 5 matches' - for the MODUS Super Series.

It says who'll win and how likely, from RESULTS ONLY: no price of any kind goes in. All we have for MODUS is who beat who (no scores, no averages), so:
  THE LOOK BACKS   how good he's been over his last 5, 15 or 40 matches: who he played and whether he won, pulled towards average when there are few. Each tried by itself.
  LONG RATING      a rating that moves after every match since 2019, more for beating someone good (Elo)
  THE LOT          the long rating, plus his last 5 against it, how he's doing today and in the past week against what was expected, his record against this opponent, days off, how much we know about
                   him, and his average on Mastercaller in other events
Ratings learn from every Betfair singles match (PDC too); only MODUS matches are judged. Both players need 5+ earlier matches.

Learnt on 2020-23, the best one picked on 2024, tried on 2025. Only then is Betfair looked at.
WRITTEN DOWN BEFORE RUNNING. IT PASSES if, on 2025:
  1. it picks the winner within 1 point in 100 as often as Betfair's favourite does at the last price, on the same matches
  2. backing anyone whose last price is 10%+ bigger than ours (20/1 or shorter) wins more than the price says by more than luck (z 2 or more), 100+ bets, and is ahead in both halves of the year
Then 2026 is opened once (BB_FINAL=1), same two. To look at only: the same at the first price, and whether it adds anything when it's mixed with the price (mix settled on 2024).
Betfair looks thin on MODUS (the price changes 2 to 5 times before the off; the free files have no amounts), so a pass still needs a price you can really get."""
from __future__ import annotations

import math
from collections import defaultdict, deque
from datetime import date

import numpy as np

from .dartself import matches, name_map, norm
from .dartsmkt import stats
from .dartsmodus import find, session

LOOKS, KS, START, NEED, EDGE, MAXP, LEAST, PRIOR = (5, 15, 40), (12, 20, 32, 48), 1500.0, 5, 1.10, 21.0, 100, 3
LOT = ("long", "last5 v long", "today", "week", "against him", "days off", "known", "average")
MODELS = (("LAST 5", ("look5",)), ("LAST 15", ("look15",)), ("LAST 40", ("look40",)), ("LONG RATING", ("long",)), ("THE LOT", LOT))


def averages(db, names: set) -> dict:
    """{player: [(day, average)]} from Mastercaller, oldest first, in Betfair's spelling."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'mc_match'").fetchone():
        return {}
    rows = [(d, norm(n), a) for d, n, a in db.execute("SELECT day, p1_name, p1_avg FROM mc_match WHERE p1_avg > 20 UNION ALL SELECT day, p2_name, p2_avg FROM mc_match WHERE p2_avg > 20")]
    back = defaultdict(list)
    for bf, mc in name_map(names, {r[1] for r in rows}).items():
        back[mc].append(bf)
    out = defaultdict(list)
    for d, n, a in sorted(rows):
        for p in back.get(n, ()):
            out[p].append((d, a))
    return out


class Player:
    __slots__ = ("elo", "n", "last", "day")

    def __init__(self):
        self.elo, self.n, self.last, self.day = START, 0, deque(maxlen=max(LOOKS)), None

    def over(self, k: int) -> float:
        """How good he's been over his last k: the players he met, plus for a win, minus for a defeat."""
        got = list(self.last)[-k:]
        return (sum(o + (400 if w else -400) for o, w, _e, _s in got) + PRIOR * START) / (len(got) + PRIOR)


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def walk(ms: list[dict], avgs: dict, k: float) -> list[dict]:
    """Everything known before each MODUS match, first player minus second. ms = every match, oldest first."""
    who, met, out, at, avg = defaultdict(Player), defaultdict(float), [], defaultdict(int), {}
    times = defaultdict(int)
    for m in ms:
        a, b = (who[p] for p in m["p"])
        day, exp = m["session"], 1 / (1 + 10 ** ((b.elo - a.elo) / 400))
        for p in m["p"]:                                     # his other-event average, from days before this one
            v = avgs.get(p, ())
            while at[p] < len(v) and v[at[p]][0] < day:
                s, w = avg.get(p, (0.0, 0.0))
                avg[p] = (s * 0.95 + v[at[p]][1], w * 0.95 + 1)
                at[p] += 1
        if m["modus"] and min(a.n, b.n) >= NEED:
            f = {f"look{n}": (a.over(n) - b.over(n)) / 400 for n in LOOKS}
            f["long"] = (a.elo - b.elo) / 400
            f["last5 v long"] = f["look5"] - f["long"]
            run = lambda x, lo, hi: sum(w - e for _o, w, e, s in x.last if lo <= _days(s, day) <= hi)  # noqa: E731
            f["today"], f["week"] = run(a, 0, 0) - run(b, 0, 0), run(a, 1, 6) - run(b, 1, 6)
            key = tuple(sorted(m["p"]))
            f["against him"] = met[key] / (times[key] + PRIOR) * (1 if key[0] == m["p"][0] else -1)
            off = [math.log1p(min(max(_days(x.day, day), 0), 365)) for x in (a, b)]
            f["days off"], f["known"] = off[0] - off[1], math.log1p(a.n) - math.log1p(b.n)
            u, v = (avg.get(p) for p in m["p"])
            f["average"] = (u[0] / u[1] - v[0] / v[1]) / 10 if u and v and min(u[1], v[1]) >= PRIOR else 0.0
            out.append(dict(m, f=f))
        won = m["won"][0]
        key = tuple(sorted(m["p"]))
        met[key] += (won - exp) * (1 if key[0] == m["p"][0] else -1)
        times[key] += 1
        ea, eb = a.elo, b.elo
        a.last.append((eb, won, exp, day))
        b.last.append((ea, 1 - won, 1 - exp, day))
        a.elo, b.elo = ea + k * (won - exp), eb - k * (won - exp)
        for x in (a, b):
            x.n, x.day = x.n + 1, day
    return out


def table(rows: list[dict], names: tuple) -> np.ndarray:
    return np.array([[r["f"][c] for c in names] for r in rows], float).reshape(len(rows), len(names))


def chance(X: np.ndarray, w: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(X @ w, -8, 8)))


def learn(X: np.ndarray, y: np.ndarray, ridge: float = 1.0) -> np.ndarray:
    """No constant: swap the two players and the answer swaps too."""
    w = np.zeros(X.shape[1])
    for _ in range(30):
        p = chance(X, w)
        step = np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X + ridge * np.eye(len(w)), X.T @ (y - p) - ridge * w)
        w += step
        if np.abs(step).max() < 1e-8:
            break
    return w


def fit_to(p: np.ndarray, y: np.ndarray) -> float:
    """How badly the chances fitted: 0.693 is a coin flip, lower is better."""
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def right(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean(np.where(p == 0.5, 0.5, (p > 0.5) == (y > 0.5))))


def priced(rows: list[dict], key: str) -> np.ndarray:
    """The market's chance for the first player with the margin out, nan if either price is missing."""
    return np.array([(1 / r[key][0]) / (1 / r[key][0] + 1 / r[key][1]) if all(x and x > 1 for x in r[key]) else np.nan for r in rows])


def bets(rows: list[dict], p: np.ndarray, key: str) -> list[tuple]:
    """(day, price, won) for everyone whose price is 10%+ bigger than ours."""
    return [(r["session"], r[key][i], r["won"][i]) for r, q in zip(rows, p) for i, c in ((0, q), (1, 1 - q)) if r[key][i] and r[key][i] <= MAXP and r[key][i] * c >= EDGE]


def line(lab: str, bs: list[tuple]) -> str:
    s = stats([b[1:] for b in bs])
    return f"  {lab}: too few (n{s['n']})" if s["n"] < 30 else f"  {lab}: {s['n']} bets · {s['wins']} won, {s['ae']:.2f} times what the price says · ROI {s['roi']:+.1%} · z {s['z']:+.1f}"


def run(db, final: bool = False) -> str:
    year, head = 2026 if final else 2025, ""
    ours = {m["id"]: m for m in find(db)}
    at = dict(db.execute("SELECT market_id, COALESCE(inplay_at, sched) FROM dbf WHERE mtype = 'MATCH_ODDS'"))
    every = matches(db)
    if not ours:
        return "No MODUS matches found in the Betfair files."
    every = [m | dict(modus=m["id"] in ours, session=session(at.get(m["id"]), m["day"])) for m in every if m["day"] < f"{year + 1}"]      # matches() gives them oldest first
    avgs = averages(db, {p for m in every for p in m["p"]})
    of = lambda rows, a, z: [r for r in rows if f"{a}" <= r["session"] < f"{z + 1}"]  # noqa: E731
    won = lambda rows: np.array([r["won"][0] for r in rows], float)  # noqa: E731
    best = None
    for k in KS:
        rows = walk(every, avgs, k)
        tr = of(rows, 2020, 2023)
        if len(tr) < LEAST:
            return f"Only {len(tr)} MODUS matches to learn from."
        X = table(tr, ("long",))
        sc = fit_to(chance(X, learn(X, won(tr))), won(tr))
        if best is None or sc < best[0]:
            best = (sc, k, rows)
    _s, k, rows = best
    tr, tune, te = of(rows, 2020, 2023), of(rows, 2024, 2024), of(rows, year, year)
    if min(len(tune), len(te)) < LEAST:
        return f"Too few MODUS matches: {len(tune)} in 2024, {len(te)} in {year}."
    if final:
        db.execute("CREATE TABLE IF NOT EXISTS lock_opens (ts TEXT, test TEXT)")
        seen = db.execute("SELECT ts FROM lock_opens WHERE test = 'modusform' ORDER BY ts LIMIT 1").fetchone()
        db.execute("INSERT INTO lock_opens VALUES (datetime('now'), 'modusform')")
        db.commit()
        head = f"*** ALREADY OPENED on {seen[0][:16]}. This re-run DOES NOT COUNT. ***\n" if seen else "*** 2026 opened for the first time. Whatever it says stands. ***\n"
    asked = sum(m["modus"] and f"{year}" <= m["session"] < f"{year + 1}" for m in every)
    last, mk = {y: ~np.isnan(priced(r, "pre")) for y, r in (("tune", tune), ("te", te))}, {y: priced(r, "pre") for y, r in (("tune", tune), ("te", te))}
    out = [f"MODUS: WHO WINS, WITHOUT LOOKING AT A PRICE · learnt on {len(tr)} matches in 2020-23, picked on {len(tune)} in 2024, tried on {len(te)} in {year} ({asked - len(te)} left out, a player with under {NEED} matches)",
           f"  the long rating moves up to {k} points a match", "", f"PICKING THE WINNER (matches with a Betfair price on both): right in 2024 · right in {year} · how badly the chances fit in {year} (0.693 = a coin flip, lower is better)"]
    got = {}
    for name, cols in MODELS:
        w = learn(table(tr, cols), won(tr))
        a, b = chance(table(tune, cols), w), chance(table(te, cols), w)
        got[name] = (fit_to(a[last["tune"]], won(tune)[last["tune"]]), w, a, b)
        out.append(f"  {name}: {right(a[last['tune']], won(tune)[last['tune']]):.1%} · {right(b[last['te']], won(te)[last['te']]):.1%} · {fit_to(b[last['te']], won(te)[last['te']]):.3f}")
    y, m = won(te)[last["te"]], mk["te"][last["te"]]
    out.append(f"  BETFAIR'S LAST PRICE: {right(mk['tune'][last['tune']], won(tune)[last['tune']]):.1%} · {right(m, y):.1%} · {fit_to(m, y):.3f}")
    pick = min(got, key=lambda n: got[n][0])
    _f, w, a, b = got[pick]
    out.append(f"  <- {pick} fitted 2024 best, so that's the one used from here")
    if pick == "THE LOT":
        out.append("  what it leans on: " + ", ".join(f"{c} {v:+.2f}" for c, v in zip(LOT, w)))
    hit = bets(te, b, "pre")
    out += [f"\nBACKING ANYONE WHOSE PRICE IS 10%+ BIGGER THAN OURS, {year}", line("at the last price before the off", hit), line("   January to June", [x for x in hit if x[0][5:7] <= "06"]),
            line("   July to December", [x for x in hit if x[0][5:7] > "06"]), line("to look at only, at the first price", bets(te, b, "open"))]
    lg = lambda p: np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))[:, None]  # noqa: E731
    t, e = last["tune"], last["te"]
    mix, solo = np.hstack([lg(mk["tune"][t]), lg(a[t])]), lg(mk["tune"][t])
    wm, ws = learn(mix, won(tune)[t]), learn(solo, won(tune)[t])
    gain = fit_to(chance(lg(m), ws), y) - fit_to(chance(np.hstack([lg(m), lg(b[e])]), wm), y)
    out.append(f"  does it add anything to the price? mixed in, the chances fit {abs(gain):.4f} {'better' if gain > 0 else 'worse'} than the price alone ({wm[1]:+.2f} of ours to {wm[0]:+.2f} of Betfair's)")
    one = right(b[e], y) >= right(m, y) - 0.01
    s, halves = stats([x[1:] for x in hit]), [stats([x[1:] for x in hit if (x[0][5:7] <= "06") == h]) for h in (True, False)]
    few = s["n"] < LEAST
    two = s["z"] >= 2 and all(h["ae"] > 1 for h in halves)
    say = lambda v: "YES" if v else "NO"  # noqa: E731
    return head + "\n".join([*out, "\nVERDICT (written down before running)", f"  1. picks winners within 1 in 100 of Betfair: {say(one)}", f"  2. its bets beat the price by more than luck, both halves of the year: {'TOO FEW TO SAY' if few else say(two)}",
                             "  " + ("TOO FEW TO SAY" if few else ("PASSED - next, 2026, once" if year == 2025 else "PASSED BOTH YEARS") if one and two else "NOT GOOD ENOUGH YET" + (" - 2026 stays shut" if year == 2025 else ""))])
