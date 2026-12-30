"""Harry 30 Dec: 'we don't want to be backing first time outers from a break really.' The evening list as it now runs (GB Class 4-5 plus Ireland, rule L at the
main bookies, 6pm the night before, jumps season), split by how long the horse has been off.

Days off = since its last run of ANY kind, the flat included. (The bot's own 'days since it last ran' only counts jumps runs, so a horse that ran on the flat last
week can look like it's been off for months. Those get a row of their own.)

TO LOOK AT ONLY: both years are already open for rule L and the class cut. Written down before running, what would make it worth leaving them out: horses off 60+
days worse than the rest, like with like on price and on the gap to ours, by more than the give or take, in BOTH years."""
from __future__ import annotations

import sqlite3
from bisect import bisect_left
from collections import defaultdict
from datetime import date

import numpy as np

from .bspguess import CAP
from .classmark import LOW
from .factors import code
from .laid import flag_gap
from .market2h import give_take
from .nowlist import YEARS, collect

BREAK, LEAST = 60, 30
BANDS = (("off under 60 days", 0, 60), ("off 60 to 119 days", 60, 120), ("off 120 days or more", 120, 1e9))


def days_off(hist_path: str, race, horse, day) -> tuple[np.ndarray, np.ndarray]:
    """(days since its last run of any kind, days since its last jumps run) before `day`; nan if it has none."""
    want, any_, jump = set(horse), defaultdict(set), defaultdict(set)
    db = sqlite3.connect(hist_path, timeout=60)
    for d, typ, h in db.execute("SELECT ra.date, ra.type, ru.horse_id FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= '2014-01-01'"):
        if h in want:
            any_[h].add(str(d)[:10])
            if code(str(typ or "")) in ("H", "C"):
                jump[h].add(str(d)[:10])
    db.close()
    out = []
    for runs in (any_, jump):
        runs = {h: sorted(v) for h, v in runs.items()}
        col = []
        for h, d in zip(horse, day):
            v, d = runs.get(h, []), str(d)[:10]
            i = bisect_left(v, d)
            col.append((date.fromisoformat(d) - date.fromisoformat(v[i - 1])).days if i else np.nan)
        out.append(np.array(col, float))
    return out[0], out[1]


def report(x: dict) -> str:
    c = np.nan_to_num(x["cls"], nan=0.0)
    keep = ~np.isnan(x["main"]) & (((x["region"] == "GB") & np.isin(c, LOW)) | (x["region"] == "IRE"))
    x = {k: v[keep] for k, v in x.items()}
    took, race, day, off = x["main"], x["race"], x["day"].astype(str), x["off"]
    v, over = np.minimum(took / x["bsp"], CAP) - 1, took / x["ours"]
    away, known = np.nan_to_num(off, nan=0.0) >= BREAK, ~np.isnan(off)

    def row(lab, m):
        if m.sum() < LEAST:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.0%}) · middle bet {np.median(v[m]):+.0%} · shorter {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f}")

    def gap(m):
        m = m & known
        if min((m & away).sum(), (m & ~away).sum()) < LEAST:
            return None
        return flag_gap(v[m], away[m], took[m], over[m], race[m])
    out = ["TO LOOK AT ONLY: both years were already open", "",
           "THE LIST AS IT NOW RUNS, BY HOW LONG THE HORSE HAS BEEN OFF · GB Class 4-5 plus Ireland, rule L at the main bookies, 6pm the night before",
           "days off = since its last run of any kind, the flat included"]
    res = []
    year = {str(y): np.char.startswith(day, str(y)) for y in YEARS}
    for lab, m in [*year.items(), ("BOTH YEARS", np.ones(len(day), bool))]:
        if not m.any():
            continue
        g = gap(m)
        if lab in year:
            res.append(g)
        out += [f"\n{lab}", row("the whole list", m)] + [row(b, m & known & (off >= lo) & (off < hi)) for b, lo, hi in BANDS] + [row("no run on file", m & ~known), row("ALL off 60 days or more", m & away),
                "  like with like, being off 60+ days changes the worth by " + (f"{g[0]:+.1%} (give or take {g[1]:.1%})" if g else "too few to say")]
    mon = np.array([int(d[5:7]) for d in day])
    early = np.isin(mon, (9, 10, 11))
    out.append("\nBOTH YEARS, IS IT JUST THE TIME OF YEAR? (most are off a break in the autumn)")
    for lab, m in (("to the end of November", early), ("December on", ~early), ("GB", x["region"] == "GB"), ("Ireland", x["region"] == "IRE")):
        out += [row(f"{lab}, off under 60 days", m & known & ~away), row(f"{lab}, off 60 days or more", m & away)]
    flat = known & ~away & ~(x["jump_off"] < BREAK)
    out += ["\nBOTH YEARS", row("the bot thinks it's been off 60+ days, but it has run on the flat or in a bumper since", flat)]
    bad = len(res) == len(YEARS) and all(g is not None and g[0] < -g[1] for g in res)
    out.append(f"\nCLEARLY WORSE OFF A BREAK IN BOTH YEARS: {'YES' if bad else 'NO' if len(res) == len(YEARS) and all(res) else 'TOO FEW TO SAY'}")
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    x = collect(hist_path, base)
    if not x:
        return "No night-before prices found."
    print("  how long each horse had been off", flush=True)
    x["off"], x["jump_off"] = days_off(hist_path, x["race"], x["horse"], x["day"])
    return report(x)
