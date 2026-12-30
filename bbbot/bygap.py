"""Harry 30 Dec: 'did we test the bigger gap, like only backing 50%'. The list as it now runs (GB Class 4-5 and Ireland, main bookies at 6pm, 20/1 or shorter, paid with
Rule 4 off), split by how far the price taken is above ours: 25-50%, 50-75%, 75-100%, double or more.

TO LOOK AT ONLY: both years are open. Written down before running: 50%+ IS CLEARLY BETTER only if those bets beat the 25-50% ones, at like prices, by more than the give or
take in BOTH years. Even then it earns a mark on the list with its own live score, not a change to what's backed."""
from __future__ import annotations

import numpy as np

from .bspguess import CAP
from .market2h import give_take
from .nowlist import YEARS
from .rulefour import LEAST, collect

BANDS = (("25% to 50% bigger", 0.0, 1.5), ("50% to 75% bigger", 1.5, 1.75), ("75% to 100% bigger", 1.75, 2.0), ("double our price or more", 2.0, 1e9))


def like(v, big, took, race) -> tuple[float, float]:
    """(how much more the big-gap bets are worth than the others at the same price taken, give or take)."""
    X = np.column_stack([np.ones(len(v)), big.astype(float), np.log(took), np.log(took) ** 2])
    inv = np.linalg.pinv(X.T @ X)
    b = inv @ X.T @ v
    e = X * (v - X @ b)[:, None]
    i = np.unique(race.astype(str), return_inverse=True)[1]
    s = np.column_stack([np.bincount(i, c) for c in e.T])
    return float(b[1]), 2 * float(np.sqrt((inv @ (s.T @ s) @ inv)[1, 1]))


def report(rows: list[dict]) -> str:
    took, paid, bsp, ours = (np.array([r[k] for r in rows], float) for k in ("took", "paid", "bsp", "ours"))
    won, race, day = np.array([r["won"] for r in rows], bool), np.array([r["race"] for r in rows], object), np.array([r["day"] for r in rows], object)
    gb, year, gap = np.array([r["region"] == "GB" for r in rows], bool), np.array([d[:4] for d in day], object), took / ours
    v, got, big = np.minimum(paid / bsp, CAP) - 1, np.where(won, paid - 1, -1.0), gap >= 1.5

    def row(lab, m):
        if m.sum() < LEAST:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.0%}) · middle bet {np.median(v[m]):+.0%} · beat SP {(v[m] > 0).mean():.0%}"
                f" · {int(won[m].sum())} won v {(1 / bsp[m]).sum():.0f} · ROI {got[m].mean():+.0%} · typical price {np.median(took[m]):.0f}")
    out = ["TO LOOK AT ONLY: both years were already open", "", "THE LIST AS IT NOW RUNS, BY HOW FAR ABOVE OUR PRICE · as paid with Rule 4 off"]
    ok = []
    for lab, m in [(str(y), year == str(y)) for y in YEARS] + [("BOTH YEARS", np.ones(len(rows), bool))]:
        if not m.any():
            continue
        out += [f"\n{lab}", row("the whole list", m)] + [row(b, m & (gap >= lo) & (gap < hi)) for b, lo, hi in BANDS] + [row("ALL 50% OR MORE", m & big)]
        g = like(v[m], big[m], took[m], race[m]) if min((m & big).sum(), (m & ~big).sum()) >= LEAST else None
        out.append("  at like prices, 50%+ against 25-50%: " + ("too few to say" if g is None else f"{g[0]:+.1%} (give or take {g[1]:.1%})"))
        if lab != "BOTH YEARS":
            ok.append(None if g is None else g[0] > g[1])
            days = sorted(set(day[m]))
            out.append(f"  bets a day: the whole list {m.sum() / len(days):.1f} · 50%+ only {(m & big).sum() / len(days):.1f}")
    out += ["\nBOTH YEARS, 50% OR MORE", row("GB Class 4-5", big & gb), row("Ireland", big & ~gb), row("taken under 10/1", big & (took < 11)), row("taken at 10/1 or bigger", big & (took >= 11)),
            "BOTH YEARS, 25% TO 50%", row("taken under 10/1", ~big & (took < 11)), row("taken at 10/1 or bigger", ~big & (took >= 11))]
    out.append("\n50%+ IS CLEARLY BETTER, BOTH YEARS: " + ("TOO FEW TO SAY" if len(ok) < len(YEARS) or None in ok else "YES" if all(ok) else "NO"))
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    rows, _notes = collect(hist_path, base)
    return report(rows) if rows else "No night-before prices found."
