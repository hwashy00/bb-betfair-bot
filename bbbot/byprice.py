"""Harry 29 Dec: 'did we say over 15/1 performed poorly' - only by eye, on 34 live bets (under 15.0 +1%, 15.0 and up -33%). So: the evening list as it now runs
(GB Class 4-5 plus Ireland, rule L at the main bookies, 6pm the night before, jumps season), split by the price taken.

TO LOOK AT ONLY: both years are already open for rule L and for the class cut, and the bands were picked after seeing live bets. If the big prices are poor in
BOTH years it is worth a proper rule; one year only, or too few bets, and it is nothing."""
from __future__ import annotations

import numpy as np

from .bspguess import CAP
from .classmark import LOW
from .market2h import give_take
from .nowlist import YEARS, collect

BANDS = (("under 5/1", 0.0, 6.0), ("5/1 to 9/1", 6.0, 11.0), ("10/1 to 13/1", 11.0, 15.0), ("14/1 to 20/1", 15.0, 99.0))


def report(x: dict) -> str:
    bet = ~np.isnan(x["main"])
    x = {k: v[bet] for k, v in x.items()}
    took, race, day = x["main"], x["race"], x["day"].astype(str)
    v = np.minimum(took / x["bsp"], CAP) - 1
    c = np.nan_to_num(x["cls"], nan=0.0)
    listed = ((x["region"] == "GB") & np.isin(c, LOW)) | (x["region"] == "IRE")

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        drift = (took[m] / x["bsp"][m] < 0.8).mean()                    # went off 25%+ BIGGER than taken: the ones that hurt
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.0%}) · middle bet {np.median(v[m]):+.0%} · shorter {(v[m] > 0).mean():.0%}"
                f" · drifted right out {drift:.0%} · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f}")
    out = ["TO LOOK AT ONLY: both years were already open, and the bands were picked after seeing live bets", "",
           "THE LIST AS IT NOW RUNS, BY THE PRICE TAKEN · GB Class 4-5 plus Ireland, rule L at the main bookies, 6pm the night before",
           "'drifted right out' = went off 25% or more bigger than the price taken"]
    for lab, m in [(str(y), np.char.startswith(day, str(y))) for y in YEARS] + [("BOTH YEARS", np.ones(len(day), bool))]:
        if (m & listed).any():
            out += [f"\n{lab}", row("the whole list", m & listed)] + [row(b, m & listed & (took >= lo) & (took < hi)) for b, lo, hi in BANDS]
    big = listed & (took >= 15.0)
    out += ["\n14/1 to 20/1 only, both years", row("GB Class 4-5", big & (x["region"] == "GB")), row("Ireland", big & (x["region"] == "IRE"))]
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    x = collect(hist_path, base)
    return report(x) if x else "No night-before prices found."
