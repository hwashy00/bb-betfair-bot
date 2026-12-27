"""Harry 27 Dec: 'take out 6 months a year completely - every test on jumps should be end of september to may'.

The jumps season here: 25 September to 30 April. Every test against the night-before bookie prices (bspguess.load) is scored on those months only, and the
evening lists stop outside them. The models still LEARN from every month: they know the ground, the class and how long a horse has been off.
BB_ALLYEAR=1 puts the summer back, to look at an old result as it was."""
from __future__ import annotations

import os

FROM, TO = "09-25", "04-30"


def on(day: str) -> bool:
    md = str(day)[5:10]
    return md >= FROM or md <= TO


def only() -> bool:
    return os.environ.get("BB_ALLYEAR") != "1"
