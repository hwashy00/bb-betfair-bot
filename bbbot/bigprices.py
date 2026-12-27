"""Harry 27 Dec: 'also with taking night before prices i think its okay to take up to 30/1'.

Rule L exactly as it runs live (same model, 6pm price 25%+ above ours), but ONLY the bets it leaves alone now: over 20/1 and up to 30/1. Judged on their
own, so the shorter ones can't hide a bad result.

JUDGED, written down before running, on GB 2025. Both, on both halves of the tracks:
  1. at the best price anywhere: 100+ bets a half, worth over 0 against SP by more than the give or take
  2. at the main bookies one at a time (every bet at every one of them, averaged): the same. At these prices one small firm on its own can be miles out
Then IRELAND 2025 (its own model) has to agree: both of those above 0, on 30+ bets. Only then is 2026 opened, once (BB_FINAL=1).
SP is the yardstick, so winners are shown next to what SP expected: at 25/1 a year has too few to judge anything by."""
from __future__ import annotations

import numpy as np

from . import bspguess, ownlive, ownsp, steam
from .backed import halves
from .bspguess import MAXP, MIN_N, value
from .irish import main_bookies
from .market2h import give_take

TOP = 31.0


def losing_run(won: np.ndarray) -> int:
    best = now = 0
    for w in won:
        now = 0 if w else now + 1
        best = max(best, now)
    return best


def report(b: dict, sp: np.ndarray, where: str) -> tuple[str, bool | None, bool | None]:
    """(text, passed as GB has to (None = too few), agrees as Ireland has to (None = too few)). sp: our price, nan if not priced."""
    best, bsp, race, won, held = b["best"], b["bsp"], b["race"], b["won"], halves(b["course"])
    v, big = value(best, bsp), best >= ownsp.EDGE * np.nan_to_num(sp, nan=1e9)

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        h = lambda q: f"{v[q].mean():+.1%} (give or take {give_take(v[q], race[q]):.1%}, n{int(q.sum())})" if q.sum() >= 15 else f"too few (n{int(q.sum())})"  # noqa: E731
        return (f"  {lab}: worth v SP {h(m)}\n     test {h(m & ~held)} · held-back {h(m & held)}\n     went off shorter {(bsp[m] < best[m]).mean():.0%} · middle price {np.median(best[m]):.0f} -> SP {np.median(bsp[m]):.0f}"
                f" · {int(won[m].sum())} won v {(1 / bsp[m]).sum():.1f} expected · longest losing run {losing_run(won[m])}")
    J = big & (best > MAXP) & (best <= TOP)
    lines, one = main_bookies(b, sp, lo=MAXP, hi=TOP)
    out = [where, row("OVER 20/1, UP TO 30/1 (judged)", J), "     main bookies one at a time: " + " · ".join(lines),
           "  TO LOOK AT ONLY", row("  every horse at those prices", (best > MAXP) & (best <= TOP)), row("  rule L's bets from 12/1 to 20/1", big & (best >= 13) & (best <= MAXP)),
           row("  rule L's bets as they are now, up to 20/1", big & (best <= MAXP))]
    a = [J & ~held, J & held]
    if min(q.sum() for q in a) < MIN_N:
        gb = None
    else:
        gb = all(v[q].mean() > give_take(v[q], race[q]) for q in a) and all(one)
    if J.sum() < 30:
        return "\n".join(out), gb, None
    w = [value(np.array([p]), np.array([b["bsp"][k]]))[0] for k, p in prices(b, sp)]
    return "\n".join(out), gb, bool(v[J].mean() > 0 and w and np.mean(w) > 0)


def prices(b: dict, sp: np.ndarray) -> list[tuple]:
    """[(row, price)] - every main bookie's price that is a bet in this band."""
    from .ownlive import _KEY
    return [(k, p) for k, (now, o) in enumerate(zip(b["now"], sp)) if o == o for nm, p in now.items() if _KEY.get(nm.lower().replace(" ", "")) and MAXP < p <= TOP and p >= ownsp.EDGE * o]


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    out, res = [], []
    for region, where in (("GB", f"GB HANDICAPS {y}"), ("IRE", f"IRISH HANDICAPS {y}")):
        d = ownsp.table(hist_path, base, first=f"{y}-01-01", last=f"{y + 1}-01-01", region=region)
        at = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
        print(f"  the bookies' prices, {region} {y}", flush=True)
        b, _w = bspguess.load(hist_path, base, y, region=region)
        t, *r = report(b, np.array([at.get(k, np.nan) for k in zip(b["race"], b["horse"])], float), where)
        out.append(t)
        res.append(r)
    gb, ire = res[0][0], res[1][1]
    out.append("JUDGED: are the 20/1 to 30/1 shots bets? " + ("TOO FEW in GB" if gb is None else "NO - keep the limit at 20/1" if not gb else "PASSED IN GB, " + (
        "but too few in Ireland to say" if ire is None else "AND IRELAND AGREES" if ire else "but Ireland doesn't back it up")))
    return (ownsp.opened(hist_path, "--bigprices") + "\n" if steam.FINAL else "") + "\n\n".join(out)
