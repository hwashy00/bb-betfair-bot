"""Harry 1 Jan 2027, on rule L's list: 'some horses it's picking I just think no chance' and 'From The Clouds looks an awful bet'. Six ran, our prices went from 4.0 to 7.5, the bookies' from 3.5
to 12, and we had From The Clouds joint last: he was only a bet because our prices were squashed together. In a small field that could make outsiders look like value when they're just outsiders.

The list as it runs (GB Class 4-5 plus Ireland, rule L at the main bookies, 6pm the night before, jumps season), as paid with Rule 4 off, 2025 and 2026. Both years are already open for
rule L, so this can't pass anything new, only show a hole. Runners = at 6pm, so a race that lost one counts it.
  SMALL FIELD        7 runners or fewer
  AN OUTSIDER TO US  our own price is longer than an even share of the race (longer than 6.0 in a six-runner race): we only back it because the bookies are longer still
WRITTEN DOWN BEFORE RUNNING, each by itself, 100+ bets in both years:
  A HOLE = worth less than the other bets at the same price taken, in both years, and over both by more than the give or take. Then it gets a mark on the list and is judged live.
  AND if that lot doesn't beat SP in either year, it's worth leaving out, not just marking."""
from __future__ import annotations

import numpy as np

from .bspguess import CAP
from .crossbar import like
from .market2h import give_take
from .rulefour import YEARS, collect

LEAST, SMALL = 100, 7
BANDS = (("7 runners or fewer", 0, 7), ("8 to 11", 8, 11), ("12 or more", 12, 99))


def columns(rows: list[dict]) -> dict:
    x = {k: np.array([r[k] for r in rows], float) for k in ("n", "ours", "took", "paid", "bsp", "cut")} | {k: np.array([r[k] for r in rows], bool) for k in ("won", "lost")}
    return x | dict(race=np.array([r["race"] for r in rows], object), ire=np.array([r["region"] == "IRE" for r in rows], bool), year=np.array([str(r["day"])[:4] for r in rows]))


def report(x: dict) -> str:
    v, got, every = np.minimum(x["paid"] / x["bsp"], CAP) - 1, np.where(x["won"], x["paid"] - 1, -1.0), np.ones(len(x["race"]), bool)
    small, out_ = x["n"] <= SMALL, x["ours"] > x["n"]

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · middle bet {np.median(v[m]):+.0%} · beat SP {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%} · average price {x['took'][m].mean():.1f}, ours {x['ours'][m].mean():.1f}")
    txt = ["RULE L'S LIST BY SIZE OF FIELD · GB Class 4-5 plus Ireland, main bookies at 6pm THE NIGHT BEFORE, as paid with Rule 4 off · both years were already open for rule L"]
    for lab, m in [*((str(y), x["year"] == str(y)) for y in YEARS), ("BOTH YEARS", every)]:
        txt += [f"\n{lab}", row("every bet", m), *(row(b, m & (x["n"] >= lo) & (x["n"] <= hi)) for b, lo, hi in BANDS), row("an outsider to us as well", m & out_), row("not an outsider to us", m & ~out_)]
    txt += ["\nBOTH TOGETHER, both years", row("small field, an outsider to us (From The Clouds)", small & out_), row("small field, not an outsider to us", small & ~out_), row("bigger field, an outsider to us", ~small & out_),
            row("bigger field, not an outsider to us", ~small & ~out_), "\nWRITTEN DOWN BEFORE RUNNING"]
    for lab, f in (("SMALL FIELDS", small), ("OUTSIDERS TO US AS WELL", out_)):
        k = [int((f & (x["year"] == str(y))).sum()) for y in YEARS]
        if min(k) < LEAST or min(int((~f & (x["year"] == str(y))).sum()) for y in YEARS) < LEAST:
            txt.append(f"  {lab}: TOO FEW TO JUDGE ({k[0]} and {k[1]}, {LEAST} needed each year)")
            continue
        b, c = like(v, [f], x, every)
        g, by = 2 * float(c[0, 0] ** 0.5), [float(like(v, [f], x, x["year"] == str(y))[0][0]) for y in YEARS]
        hole = b[0] < -g and max(by) < 0
        poor = all(v[f & (x["year"] == str(y))].mean() <= 0 for y in YEARS)
        txt.append(f"  {lab}: {'A HOLE' + (' - worth leaving out' if poor else ' - worth a mark, but they still beat SP' if all(v[f & (x['year'] == str(y))].mean() > 0 for y in YEARS) else ' - worth a mark') if hole else 'NO HOLE'}"
                   f" · against the other bets at the same price {b[0]:+.1%} (give or take {g:.1%}) · " + " · ".join(f"{y} {d:+.1%}" for y, d in zip(YEARS, by)))
    return "\n".join(txt)


def run(hist_path: str, base) -> str:
    rows, _notes = collect(hist_path, base)
    return report(columns(rows)) if rows else "No night-before prices found."
