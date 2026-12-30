"""Harry 30 Dec: 'what's the actual roi of the model on class 4/5 instead of beating bsp'. Real winners and losers, level stakes, at the price taken the night before
with Rule 4 off (rulefour.py), so just what a bookie would have paid. GB Class 4-5 and Ireland, rule L at the main bookies, jumps season, 2025 and 2026.

TO LOOK AT ONLY: both years are open. ROI swings far more than worth v SP (one 20/1 winner pays for 20 losers), so its give or take is wide: that's why the rule is judged on SP."""
from __future__ import annotations

import numpy as np

from .bspguess import CAP
from .market2h import give_take
from .nowlist import YEARS
from .rulefour import LEAST, collect

BANDS = (("under 5/1", 0.0, 6.0), ("5/1 to 9/1", 6.0, 11.0), ("10/1 to 13/1", 11.0, 15.0), ("14/1 to 20/1", 15.0, 99.0))
STAKE = 5


def report(rows: list[dict]) -> str:
    rows = sorted(rows, key=lambda r: (r["day"], str(r["race"])))
    day, race = np.array([r["day"] for r in rows], object), np.array([r["race"] for r in rows], object)
    won, took, gb = np.array([r["won"] for r in rows], bool), np.array([r["took"] for r in rows], float), np.array([r["region"] == "GB" for r in rows], bool)
    paid, bsp = np.array([r["paid"] for r in rows], float), np.array([r["bsp"] for r in rows], float)
    got, at_sp, worth = np.where(won, paid - 1, -1.0), np.where(won, bsp - 1, -1.0), np.minimum(paid / bsp, CAP) - 1
    year = np.array([d[:4] for d in day], object)

    def row(lab, m):
        if m.sum() < LEAST:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} bets · {int(won[m].sum())} won ({won[m].mean():.0%}) · ROI {got[m].mean():+.1%} (give or take {give_take(got[m], race[m]):.0%})"
                f" · £{STAKE} on each £{STAKE * got[m].sum():+,.0f} · same horses at SP {at_sp[m].mean():+.1%} · worth v SP {worth[m].mean():+.1%}")
    out = ["TO LOOK AT ONLY: both years were already open", "", "ACTUAL PROFIT AND LOSS · rule L at the main bookies, the night before, as paid with Rule 4 off, level stakes"]
    every = np.ones(len(rows), bool)
    for lab, m in (("GB CLASS 4-5", gb), ("IRELAND", ~gb), ("THE WHOLE LIST", every)):
        out += [f"\n{lab}"] + [row(str(y), m & (year == str(y))) for y in YEARS] + [row("both years", m)]
    out += ["\nGB CLASS 4-5 BY THE PRICE TAKEN, BOTH YEARS"] + [row(b, gb & (took >= lo) & (took < hi)) for b, lo, hi in BANDS]
    out.append("\nHOW ROUGH IT GETS, GB CLASS 4-5")
    if gb.sum() >= LEAST:
        run_, worst = 0, 0
        for w in won[gb]:
            run_ = 0 if w else run_ + 1
            worst = max(worst, run_)
        days = sorted(set(day[gb]))
        bank = np.cumsum([got[gb & (day == d)].sum() for d in days])
        fall = float((np.maximum.accumulate(np.concatenate([[0.0], bank])) - np.concatenate([[0.0], bank])).max())
        months = sorted({d[:7] for d in day[gb]})
        up = sum(got[gb & np.array([d[:7] == k for d in day])].sum() > 0 for k in months)
        g = got[gb]
        spells = np.array([g[i:i + 41].mean() for i in range(len(g) - 40)]) if len(g) > 41 else np.array([])
        out += [f"  longest run of losers: about {worst}", f"  biggest fall from a high point: {fall:.0f} bets' worth (£{STAKE * fall:,.0f} at £{STAKE} each)", f"  months in profit: {up} of {len(months)}"]
        if len(spells):
            out.append(f"  any 41 bets in a row (what the live list has had): lost money {np.mean(spells < 0):.0%} of the time, down 32% or worse {np.mean(spells <= -0.32):.0%}")
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    rows, _notes = collect(hist_path, base)
    return report(rows) if rows else "No night-before prices found."
