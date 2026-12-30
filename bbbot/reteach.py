"""Harry 30 Dec: 'build it' - is the bot out of date? Our price learnt on 2016-23 and was levelled on 2024; it has been taught nothing since, and the pull has been
sliding since November (`rules --sharper`) with no fault found in the data (`ownlive --inputs`).

THE NEWER BOT: the same recipe, taught three times, each time only on races before the ones it then prices:
  2025's races          taught on everything before 1 January 2025
  January-April 2026    taught on everything before 1 January 2026
  autumn 2026 onwards   taught on everything before 1 September 2026
Each is levelled on its last 12 months, then taught once more with those 12 months in. THE BOT WE HAVE is the live model, as it is. Its file isn't touched.

The same races and prices for both: the list as it now runs (GB Class 4-5 and Ireland, main bookies at 6pm, paid with Rule 4 off), and the pull (sharper.py), which can
also use the live days from 26 December.

Written down before running. SWITCH only if all three hold:
  1. the newer bot's list is worth more than ours in 2025
  2. and in 2026
  3. its pull over November and December 2026, live days in, is 5 points or more better than ours
Otherwise the bot isn't out of date and the list stays as it is."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import livecheck, ownlive, ownsp
from .bspguess import CAP, MAXP, read
from .classmark import LOW, classes
from .market2h import give_take
from .rulefour import Hole, bets, named, sized
from .sharper import miss, pull

CUTS = (("2025-01-01", "2025-01-01", "2026-01-01"), ("2026-01-01", "2026-01-01", "2026-09-01"), ("2026-09-01", "2026-09-01", "2027-01-01"))    # taught before, prices from, to
BETTER, LEAST = 0.05, 100


def year_before(day: str) -> str:
    return f"{int(day[:4]) - 1}{day[4:]}"


def some(d: dict, m: np.ndarray) -> dict:
    out = {k: v[m] for k, v in d.items()}
    out["ids"] = np.unique(out["race"].astype(str), return_inverse=True)[1]
    return out


def teach(d: dict, before: str, rounds: int = 500) -> dict:
    """d has `day`. Only races before `before` go in: the last 12 months of them level it."""
    e = some(d, d["day"] < before)
    e["year"] = np.where(e["day"] < year_before(before), 2023, 2024)       # what fit() calls the learning years and the levelling year
    return ownsp.fit(e, rounds, last_too=True)


def both(hist_path: str, base, region: str) -> dict:
    """{(race, horse): (our price now, the newer bot's)} for every handicapper since 2025."""
    d = ownsp.table(hist_path, base, last=CUTS[-1][2], region=region)
    if not len(d["race"]):
        return {}
    db = sqlite3.connect(hist_path, timeout=60)
    day = dict(db.execute("SELECT race_id, date FROM races2 WHERE date >= '2016-01-01'"))
    db.close()
    d["day"] = np.array([str(day[r])[:10] for r in d["race"]])
    out, live = {}, ownlive.model(hist_path, base, region)
    for before, a, z in CUTS:
        m = (d["day"] >= a) & (d["day"] < z)
        if not m.any():
            continue
        print(f"  {region}: teaching it on everything before {before}", flush=True)
        new, e = teach(d, before), some(d, m)
        out |= dict(zip(zip(e["race"], e["horse"]), zip(ownsp.apply(live, e), ownsp.apply(new, e))))
    return out


def report(a: list[dict], b: list[dict], x: dict) -> str:
    """a, b = the bets with our price now and with the newer bot's; x = every horse in the list's races nobody came out of: day, race, best, sp, old, new."""
    def row(lab, rows):
        if len(rows) < 30:
            return f"  {lab}: too few (n{len(rows)})"
        v, race = np.array([min(r["paid"] / r["bsp"], CAP) - 1 for r in rows]), np.array([r["race"] for r in rows], object)
        roi = np.mean([r["paid"] - 1 if r["won"] else -1.0 for r in rows])
        return f"  {lab}: {len(rows)} bets · worth {v.mean():+.1%} (give or take {give_take(v, race):.0%}) · beat SP {(v > 0).mean():.0%} · ROI {roi:+.0%}"

    def worth(rows):
        return np.mean([min(r["paid"] / r["bsp"], CAP) - 1 for r in rows]) if len(rows) >= 30 else None
    out = ["THE BOT TAUGHT AGAIN WITH NEWER RACES, AGAINST THE ONE WE HAVE · the live model isn't touched", "", "THE LIST AS IT NOW RUNS, as paid with Rule 4 off"]
    ok = []
    for lab, p, q in (("2025", "2025-01-01", "2026-01-01"), ("2026", "2026-01-01", "2027-01-01"), ("  November and December 2026", "2026-11-01", "2027-01-01")):
        m, n = ([r for r in rows if p <= r["day"] < q] for rows in (a, b))
        out += [f"\n{lab}", row("the bot we have", m), row("the newer bot", n)]
        if lab in ("2025", "2026"):
            ok.append(None if worth(m) is None or worth(n) is None else worth(n) > worth(m))
    good = (x["best"] > 1) & (x["best"] <= MAXP) & (x["sp"] > 1)
    x = {k: v[good] for k, v in x.items()}
    day, late = x["day"].astype(str), None
    out.append("\nTHE PULL, every horse in the list's races nobody came out of (0% = we add nothing to the bookies)")
    for lab, p, q in (("spring 2025", "2025-01-01", "2025-05-01"), ("autumn 2025", "2025-09-01", "2026-01-01"), ("January to April 2026", "2026-01-01", "2026-05-01"),
                      ("September and October 2026", "2026-09-01", "2026-11-01"), ("NOVEMBER AND DECEMBER 2026, live days in", "2026-11-01", "2027-01-01"), ("the live days alone", "2026-12-26", "2027-01-01")):
        m = (day >= p) & (day < q)
        if m.sum() < LEAST:
            out.append(f"  {lab}: too few (n{int(m.sum())})")
            continue
        (o, g), (n, h) = (pull({**{k: x[k] for k in ("race", "best", "sp")}, "ours": x[k]}, m) for k in ("old", "new"))
        out.append(f"  {lab}: {int(m.sum())} horses · the bot we have {o:+.0%} (give or take {g:.0%}) · the newer bot {n:+.0%} (give or take {h:.0%})"
                   f" · from SP: {miss(x['old'][m], x['sp'][m]):.0%} and {miss(x['new'][m], x['sp'][m]):.0%}")
        if lab.startswith("NOV"):
            late = n - o
    ok.append(None if late is None else bool(late >= BETTER))
    say = lambda v: "TOO FEW TO SAY" if v is None else "YES" if v else "NO"  # noqa: E731
    out += ["\nVERDICT (written down before running)", f"  1. better list in 2025: {say(ok[0])}", f"  2. better list in 2026: {say(ok[1])}",
            f"  3. pull 5 points better over November and December: {say(ok[2])}" + ("" if late is None else f" ({late * 100:+.0f} points)"),
            "  " + ("TOO FEW TO SAY" if None in ok else "SWITCH TO THE NEWER BOT" if all(ok) else "KEEP THE ONE WE HAVE")]
    return "\n".join(out)


def run(hist, hist_path: str, base) -> str:
    a, b, x = [], [], {k: [] for k in ("day", "race", "best", "sp", "old", "new")}
    cls, live = classes(hist.db), livecheck.logged(hist)[0]
    for region in ("GB", "IRE"):
        px = both(hist_path, base, region)
        old, new, seen = {k: v[0] for k, v in px.items()}, {k: v[1] for k, v in px.items()}, set()
        for year in (2025, 2026):
            print(f"  the bookies' prices, {region} {year}", flush=True)
            got = read(hist_path, base, year, region=region)
            races, _w = sized(got, named(hist_path, got))
            if sum(not r[4] for r in races) < 30:
                continue
            h = Hole(races)
            a += bets(races, h, old, region)
            b += bets(races, h, new, region)
            for rid, rs, _b0, _b1, lost, _s in races:
                seen.add(rid)
                if lost or (region == "GB" and rs[0]["cls"] not in LOW):
                    continue
                for r in rs:
                    p, k = livecheck.main_only(r["now"]), (rid, r["horse"])
                    if p and k in px and r["bsp"]:
                        for c, v in zip(x, (r["day"], rid, max(p.values()), r["bsp"], *px[k])):
                            x[c].append(v)
        for r in live:                                                  # the price history stops on 11 December: after that, what the live list logged
            k = (r["race"], r["hid"])
            if r["region"] == region and r["race"] not in seen and r["px"] and r["sp"] > 1 and k in px and (region == "IRE" or cls.get((r["day"], r["race"])) in LOW):
                for c, v in zip(x, (r["day"], r["race"], max(r["px"].values()), r["sp"], *px[k])):
                    x[c].append(v)
    if not a or not b:
        return "No night-before prices found."
    return report(a, b, {k: np.array(v, object if k in ("day", "race") else float) for k, v in x.items()})
