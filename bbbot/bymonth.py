"""Harry 29 Dec: 'how do we know [it was] tested right' - the live list is about level after four days, the test said +20%. Is the edge fading, or is it Christmas?

Rule L exactly as the live list runs it (best MAIN bookie 25%+ above our price, 20/1 or shorter, 6pm the night before, jumps season, GB and Ireland), split by
month across both years, right up to the last day there are prices for. Next to it, every horse at the best main bookie: how far behind SP you start that month,
which is how sharp the bookies were.

TO LOOK AT ONLY. Both years were seen when rule L was tested, nothing is judged and nothing new is opened. A month is 100 to 250 bets, so each one moves about
8 to 12% by luck: look for a slide over several months, not one bad month."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import bspguess, livecheck, ownlive, ownsp
from .bspguess import CAP, MAXP
from .market2h import give_take

YEARS = (2025, 2026)


def gather(hist_path: str, base) -> dict:
    db = sqlite3.connect(hist_path, timeout=120)
    days = {r: str(d)[:10] for r, d in db.execute("SELECT race_id, date FROM races2 WHERE date >= ?", (f"{YEARS[0]}-01-01",))}
    db.close()
    out: dict = {k: [] for k in ("day", "race", "region", "best", "took", "sp", "won")}
    for region in ("GB", "IRE"):
        d = ownsp.table(hist_path, base, first=f"{YEARS[0]}-01-01", last=f"{YEARS[-1] + 1}-01-01", region=region)
        ours = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
        del d
        for y in YEARS:
            print(f"  the bookies' prices, {region} {y}", flush=True)
            b, _w = bspguess.load(hist_path, base, y, region=region)
            for i, k in enumerate(zip(b["race"], b["horse"])):
                px = livecheck.main_only(b["now"][i])
                if k in ours and px:
                    for c, v in zip(out, (days.get(k[0], ""), k[0], region, max(px.values()), livecheck.pick(px, ours[k]), b["bsp"][i], b["won"][i])):
                        out[c].append(v)
    return {k: np.array(v, object if k in ("day", "race", "region") else bool if k == "won" else float) for k, v in out.items()}


def report(x: dict) -> str:
    v_bet, v_all = np.minimum(x["took"] / x["sp"], CAP) - 1, np.minimum(x["best"] / x["sp"], CAP) - 1
    bet, every = x["took"] > 1, (x["best"] > 1) & (x["best"] <= MAXP)
    day = x["day"].astype(str)

    def line(lab, m):
        b, a = bet & m, every & m
        if b.sum() < 20:
            return f"  {lab}: only {int(b.sum())} bets"
        return (f"  {lab}: {int(b.sum())} bets · worth {v_bet[b].mean():+.1%} (give or take {give_take(v_bet[b], x['race'][b]):.0%}) · middle bet {np.median(v_bet[b]):+.0%}"
                f" · shorter {(v_bet[b] > 0).mean():.0%} · {int(x['won'][b].sum())} won v {(1 / x['sp'][b]).sum():.0f} · every horse {v_all[a].mean():+.1%}")
    out = [f"RULE L MONTH BY MONTH · main bookies at 6pm the night before, jumps season, GB and Ireland · prices on file from {min(day)} to {max(day)}",
           "  'every horse' = backing all of them at the best main bookie, 20/1 or shorter: how far behind SP you start", "", "BY MONTH"]
    for mth in sorted({d[:7] for d in day}):
        out.append(line(mth, np.char.startswith(day, mth)))
    out.append("\nBY SPELL")
    spells = [("spring 2025 (to 30 April)", "2025-01-01", "2025-05-01"), ("autumn 2025 (25 Sept to December)", "2025-09-01", "2026-01-01"), ("winter and spring 2026 (to 30 April)", "2026-01-01", "2026-05-01"),
              ("autumn 2026 (25 Sept on)", "2026-09-01", "2027-01-01")]
    for lab, a, z in spells:
        out.append(line(lab, (day >= a) & (day < z)))
    out += ["\nTHE LAST WEEKS ON FILE"]
    last = max(day)
    from datetime import date, timedelta
    end = date.fromisoformat(last)
    for wk in range(8, 0, -1):
        a, z = (end - timedelta(days=7 * wk - 1)).isoformat(), (end - timedelta(days=7 * (wk - 1))).isoformat()
        out.append(line(f"{a} to {z}", (day >= a) & (day <= z)))
    out += ["\nGB AND IRELAND, autumn 2026", line("GB", (day >= "2026-09-01") & (x["region"] == "GB")), line("Ireland", (day >= "2026-09-01") & (x["region"] == "IRE")),
            "\nCHRISTMAS, both years", line("26 to 31 December 2025", (day >= "2025-12-26") & (day <= "2025-12-31")), line("26 to 31 December 2026", (day >= "2026-12-26") & (day <= "2026-12-31"))]
    return "TO LOOK AT ONLY: both years were seen when rule L was tested\n\n" + "\n".join(out)


def run(hist_path: str, base) -> str:
    x = gather(hist_path, base)
    return report(x) if len(x["day"]) else "No night-before prices found."
