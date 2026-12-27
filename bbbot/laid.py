"""Harry 27 Dec: 'if you can get the price on Betfair it may potentially be a red flag ... people must be laying it, people laying early probably think it will drift'.

Rule L's bets as they are (a main bookie 25%+ bigger than our price, 20/1 or shorter, 6pm the night before, jumps season, GB and Ireland), split in two by Betfair
Exchange at the same moment:
  RED FLAG   Betfair, after 2% commission, is 25%+ bigger than our price as well: somebody is laying it at a price we call too big
  CLEAR      it isn't: only the bookies are too big
Both are taken at the BOOKIE'S price, so Betfair is only a warning here, never the bet.

A horse far above our price at the bookies will usually be big on Betfair too, and big gaps and big prices do better or worse by themselves. So what's judged is the
gap between the two sorts after allowing for the size of the price and how far the bookie is above ours. The plain figures are shown as well.

JUDGED, written down before running, on 2025, 100+ bets of each sort on each half of the tracks:
  red-flag bets are worth less against SP than clear ones like them, on both halves, and overall by more than the give or take
A pass earns a warning mark on the list with a score of its own; the bets stay as they are. 2026 opens once (BB_FINAL=1), after a pass."""
from __future__ import annotations

import numpy as np

from . import ownsp, steam
from .backed import halves
from .bspguess import CAP, MIN_N
from .market2h import give_take
from .snipe import ODD, gather, net


def flag_gap(v: np.ndarray, red: np.ndarray, price: np.ndarray, over: np.ndarray, race: np.ndarray) -> tuple[float, float]:
    """(how much a red flag takes off the worth, give or take), like with like on price and on the gap to ours. A race is one piece of evidence."""
    X = np.column_stack([np.ones(len(v)), red.astype(float), np.log(price), np.log(over)])
    A = np.linalg.pinv(X.T @ X)
    c = A @ X.T @ v
    _u, i = np.unique(race.astype(str), return_inverse=True)
    S = np.zeros((i.max() + 1, X.shape[1]))
    np.add.at(S, i, X * (v - X @ c)[:, None])
    return float(c[1]), 2 * float(np.sqrt((A @ (S.T @ S) @ A)[1, 1]))


def report(x: dict, what: str) -> str:
    bet = ~np.isnan(x["main"])
    x = {k: v[bet] for k, v in x.items()}
    held, race, p, sp = halves(x["course"]), x["race"], x["main"], x["bsp"]
    v, over = np.minimum(p / sp, CAP) - 1, p / x["ours"]
    ex = net(x["six"])
    has = ~np.isnan(ex)
    red, clear = has & (np.nan_to_num(ex) >= ownsp.EDGE * x["ours"]), has & (np.nan_to_num(ex) < ownsp.EDGE * x["ours"])

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        h = lambda q: f"{v[q].mean():+.1%}" if q.sum() >= 15 else "too few"  # noqa: E731
        return (f"  {lab} (n{int(m.sum())}): worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}; test {h(m & ~held)}, held-back {h(m & held)})\n     went off shorter {(sp[m] < p[m]).mean():.0%}"
                f" · middle: took {np.median(p[m]):.1f}, SP {np.median(sp[m]):.1f}, {np.median(over[m]) - 1:.0%} above ours · {int(x['won'][m].sum())} won v {(1 / sp[m]).sum():.1f} expected")
    out = [f"IS IT A RED FLAG WHEN YOU CAN GET THE PRICE ON BETFAIR? · rule L's bets at the main bookies, 6pm the night before, {what} · {int(bet.sum())} bets, {has.mean():.0%} with a Betfair price",
           "\nJUDGED", row("RED FLAG: Betfair 25%+ above our price too", red), row("CLEAR: only the bookies are", clear)]
    ok, res = red | clear, []
    for lab, h in (("test tracks", ~held), ("held-back tracks", held), ("both", np.ones(len(p), bool))):
        q = ok & h
        few = min((red & h).sum(), (clear & h).sum())
        g = flag_gap(v[q], red[q], p[q], over[q], race[q]) if few >= 30 else (np.nan, np.nan)
        res.append((few, *g))
        out.append(f"  like with like, {lab}: " + (f"a red flag changes the worth by {g[0]:+.1%} (give or take {g[1]:.1%})" if g[0] == g[0] else "too few"))
    out.append("\nTO LOOK AT ONLY: Betfair (after commission) against the bookie's price you'd take")
    r = np.nan_to_num(ex / p)
    for lab, lo, hi in (("Betfair under 75% of it", 1e-9, .75), ("75-85%", .75, .85), ("85-95%", .85, .95), ("95-105%, about the same", .95, 1.05), ("5-50% bigger than the bookie", 1.05, ODD), ("50%+ bigger (pennies?)", ODD, 1e9)):
        out.append(row(lab, has & (r >= lo) & (r < hi)))
    for lab, m in (("GB", x["region"] == "GB"), ("Ireland", x["region"] == "IRE"), ("price under 10.0", p < 10), ("price 10.0 and up", p >= 10)):
        out += [row(f"{lab}, red flag", red & m), row(f"{lab}, clear", clear & m)]
    out.append("\nJUDGED:")
    if min(f for f, *_g in res[:2]) < MIN_N:
        return "\n".join(out + [f"  TOO FEW TO JUDGE ({', '.join(str(int(f)) for f, *_g in res[:2])} of the scarcer sort on the two halves; {MIN_N} needed)"])
    good = res[0][1] < 0 and res[1][1] < 0 and res[2][1] < -res[2][2]
    return "\n".join(out + [f"  a price you can get on Betfair is a red flag: {'PASSED' if good else 'FAILED'}"])


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    x = gather(hist_path, base, y)
    if not len(x["race"]):
        return "No runners found."
    return (ownsp.opened(hist_path, "--laid") + "\n" if steam.FINAL else "") + report(x, f"{y} season, GB and Ireland")
