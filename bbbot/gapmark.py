"""The ⭐ on Rule L's list (Harry 30 Dec: 'did we test the bigger gap, like only backing 50%'): the best main bookie is 50% or more above our price when the list is made.
`rules --bygap`, the list's test bets as paid: 50%+ worth +39.0% (2025) and +31.7% (2026), 25-50% +18.2% and +12.2%; at like prices +20.6% and +20.0% better.
Both years were already open, so it's only a mark: every bet stays on the list and counts the same.

Written down before the first list that carried it, GB Class 4-5 and Ireland, as they'd be paid: after 100 ⭐ bets, are they worth more against SP than the rest of the list?
Bets logged before that (26 December on) are in the score too: the price and ours were saved at the time, so nothing about them is hindsight but the idea."""
from __future__ import annotations

from . import ownlive
from .classmark import LOW, classes

STAR, BIG, TARGET = "⭐", 1.5, 100


def big(best, ours) -> bool:
    return bool(best and ours) and best / ours >= BIG - 1e-9


def score(hist) -> str:
    """The ⭐ bets against the rest of the list (a GB race whose class we couldn't read is on the list)."""
    cls = classes(hist.db)
    rows = [r for r in ownlive.paid(hist) if r["region"] == "IRE" or cls.get((r["day"], r["race"])) in (None, *LOW)]
    if not rows:
        return ""
    yes, no = ([r for r in rows if big(r["best"], r["ours"]) is w] for w in (True, False))
    return ownlive.paid_line(yes, f"{STAR} 50%+ ABOVE OUR PRICE, on the list ({len(yes)} of {TARGET})") + "\n" + ownlive.paid_line(no, "   the rest of the list, 25% to 50%")
