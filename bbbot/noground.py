"""Harry 30 Dec: 'do that' - how much of rule L's edge came from knowing the race-day ground?

The test priced every horse with the official ground on the DAY. The live bot has the ground on the card the NIGHT BEFORE, which is mostly the same but not always. There's
no record of what the cards said, so this is the hard version: the bot learnt again (2016-23, levelled on 2024, everything else the same) with today's ground hidden
completely - no ground, no record on it, no change of ground from last time. Live it knows more than that, so the truth lies between the two.

The evening list as it now runs (GB Class 4-5 plus Ireland, main bookies at 6pm), races that lost a runner in and paid with Rule 4 off, jumps season, 2025 and 2026.
The live model's file isn't touched.

A CHECK, not a new rule: nothing here can be switched on. Written down before running, THE GROUND ISN'T WHAT MADE IT if, with no ground at all, the list as paid is above SP
by more than the give or take in both years AND keeps at least half of what it had."""
from __future__ import annotations

import numpy as np

from . import ownlive, ownsp
from .bspguess import CAP, read
from .market2h import give_take
from .nowlist import YEARS
from .rulefour import LEAST, Hole, bets, named, sized

GROUND = ("going5", "go_runs", "go_w", "go_pl", "go_chg")


def hide(d: dict) -> dict:
    """The same runners with everything that needs today's ground blanked."""
    X = d["X"].copy()
    X[:, [ownsp.BASE.index(c) for c in GROUND]] = np.nan
    return d | dict(X=X)


def learn(hist_path: str, base, region: str) -> dict:
    print(f"  learning again without the ground, {region} (2016-23, levelled on 2024)", flush=True)
    d = ownsp.table(hist_path, base, last="2025-01-01", region=region)
    d["X"][:, [ownsp.BASE.index(c) for c in GROUND]] = np.nan          # in place: the server has 1GB
    return ownsp.fit(d)


def report(a: list[dict], b: list[dict], away: list[float]) -> str:
    """a = the bets with race-day ground, b = with none, away = how far apart the two prices are, every horse."""
    def cols(rows):
        return (np.array([min(r["paid"] / r["bsp"], CAP) - 1 for r in rows], float), np.array([r["race"] for r in rows], object), np.array([r["day"][:4] for r in rows], object),
                np.array([r["won"] for r in rows], bool), np.array([1 / r["bsp"] for r in rows], float), np.array([r["region"] for r in rows], object))

    def row(lab, c, m):
        v, race, _y, won, e, _r = c
        if m.sum() < LEAST:
            return f"  {lab}: too few (n{int(m.sum())})"
        return f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.0%}) · middle bet {np.median(v[m]):+.0%} · beat SP {(v[m] > 0).mean():.0%} · {int(won[m].sum())} won v {e[m].sum():.0f}"
    A, B = cols(a), cols(b)
    away = np.abs(np.array(away))
    ka, kb = {(r["race"], r["horse"]) for r in a}, {(r["race"], r["horse"]) for r in b}
    both, only_a, only_b = (np.array([(r["race"], r["horse"]) in kb for r in a], bool), np.array([(r["race"], r["horse"]) not in kb for r in a], bool),
                            np.array([(r["race"], r["horse"]) not in ka for r in b], bool))
    out = ["A CHECK, not a new rule", "", "RULE L WITH THE GROUND HIDDEN · the evening list as it now runs, as paid with Rule 4 off, main bookies at 6pm the night before",
           f"  hiding the ground moves our price by {np.median(away):.0%} on the middle horse, over 10% on {np.mean(away > 0.10):.0%} of them"]
    ok = []
    for lab, y in [(str(y), str(y)) for y in YEARS] + [("BOTH YEARS", None)]:
        ma, mb = (np.ones(len(a), bool), np.ones(len(b), bool)) if y is None else (A[2] == y, B[2] == y)
        if not ma.any() and not mb.any():
            continue
        out += [f"\n{lab}", row("race-day ground known (the test)", A, ma), row("NO GROUND AT ALL", B, mb)]
        if y and min(ma.sum(), mb.sum()) >= LEAST:
            was, now = A[0][ma].mean(), B[0][mb].mean()
            ok.append(now > give_take(B[0][mb], B[1][mb]) and now >= was / 2)
            out.append(f"  kept {now / was:.0%} of it" if was > 0 else "  nothing there to keep")
    out += ["\nWHERE THE DIFFERENCE IS, BOTH YEARS", row("bets both ways", A, both), row("bets only when it knew the ground", A, only_a), row("bets only when it didn't", B, only_b),
            row("no ground, GB", B, B[5] == "GB"), row("no ground, Ireland", B, B[5] == "IRE")]
    out.append("\nTHE GROUND ISN'T WHAT MADE IT: " + ("TOO FEW TO SAY" if len(ok) < len(YEARS) else "YES, IT HOLDS WITHOUT IT" if all(ok) else "NO, IT NEEDED THE GROUND"))
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    bare = {}
    a, b, away = [], [], []
    for region in ("GB", "IRE"):
        for year in YEARS:
            d = ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region)
            if not len(d["race"]):
                continue
            if region not in bare:
                bare[region] = learn(hist_path, base, region)
            ids = list(zip(d["race"], d["horse"]))
            known, blind = ownsp.apply(ownlive.model(hist_path, base, region), d), ownsp.apply(bare[region], hide(d))
            away += list(blind / known - 1)
            del d
            print(f"  the bookies' prices, {region} {year}", flush=True)
            got = read(hist_path, base, year, region=region)
            races, _why = sized(got, named(hist_path, got))
            if sum(not r[4] for r in races) < LEAST:
                continue
            h = Hole(races)
            a += bets(races, h, dict(zip(ids, known)), region)
            b += bets(races, h, dict(zip(ids, blind)), region)
    return report(a, b, away) if a and b else "No night-before prices found."
