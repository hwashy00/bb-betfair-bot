"""Harry 30 Dec: 'can't it work out the rule 4? ... or did we just test every bet that didn't have non-runners'. The second: every test of rule L binned the races
that lost a runner after 6pm, because everything left in them looks backed. His bets stand in those races, with Rule 4 taken off. So here they are, paid that way.

The evening list as it now runs (GB Class 4-5 plus Ireland, 25%+ bigger than ours, 20/1 or shorter, main bookies at 6pm), jumps season, both years.

HOW THE CUT IS WORKED OUT. The horse that came out isn't in the results, but it leaves a hole: at 6pm the bookies' book on the others is short by its share. The hole is
sized two ways and averaged - against the usual 6pm book for that many runners, and by how much the book on the others grew by the off. Hole -> its price -> Rule 4.
Two or more out count as one with their joint share. Tried first on races where nobody came out, by taking a horse out and seeing if the cut comes back right.
Our own price is put back to what it was with that horse in (longer by its share), or too many would look like bets.

THE OTHER WORRY. The tests spot a withdrawal from prices alone, so an outsider coming out can slip through and be counted as if nobody did - paid in full, against an SP
that had shortened. Betfair's own files name every horse removed, and the stored results may too: races those say lost one are paid with the cut here as well.

TO LOOK AT ONLY: both years are open. Written down before running, IT HOLDS UP if the bets in races that lost a runner, as paid, are above SP by more than the give or take
in both years. The line that matters most is ALL BETS AS PAID: that's what to expect."""
from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict

import numpy as np

from . import ownlive, ownsp
from .bspguess import CAP, GREW, MAXP, MIN_BK, MIN_BOOK, read
from .classmark import LOW
from .factors import _bfnorm as norm
from .market2h import give_take
from .nowlist import YEARS

LEAST = 30


def named(hist_path: str, races) -> dict:
    """{race: did a horse come out} for the races Betfair's files or the stored results can tell us about."""
    db, want, out = sqlite3.connect(hist_path, timeout=60), set(races), {}
    has = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "bflate" in has:
        first = f"{YEARS[0]}-01-01"
        market, gone = defaultdict(set), Counter()
        for mid, day, name, won in db.execute("SELECT market_id, day, name, won FROM bflate WHERE day >= ?", (first,)):
            if won == -1:
                gone[mid] += 1
            else:
                market[(str(day)[:10], norm(name))].add(mid)
        field = defaultdict(list)
        for rid, day, horse in db.execute("SELECT ra.race_id, ra.date, ru.horse FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ?", (first,)):
            if rid in want:
                field[rid].append((str(day)[:10], norm(horse or "")))
        for rid, hs in field.items():
            hit = Counter(m for h in hs for m in market.get(h, ()))
            if hit and hit.most_common(1)[0][1] > len(hs) / 2:
                out[rid] = gone[hit.most_common(1)[0][0]] > 0
    if "races" in has:
        for rid, raw in db.execute("SELECT race_id, raw FROM races WHERE day >= ?", (f"{YEARS[0]}-01-01",)):
            if rid in want:
                rc = json.loads(raw)
                if rc.get("non_runners") or any(str(r.get("position") or "").strip().upper() == "NR" for r in rc.get("runners") or []):
                    out[rid] = True
                elif "non_runners" in rc:
                    out.setdefault(rid, False)
    db.close()
    return out


def sized(races: dict, known: dict | None = None) -> tuple[list, dict]:
    """[(race, its runners, 6pm book, late book, did it lose one, did the tests spot it)], + races left out."""
    known = known or {}
    out, why = [], {"not every horse priced by 3+ bookies": 0}
    for rid, rs in races.items():
        if len(rs) < 2 or len(rs) != rs[0]["field"] or any(len(r["now"]) < MIN_BK or not r["late"] for r in rs):
            why["not every horse priced by 3+ bookies"] += 1
            continue
        for r in rs:
            r["share"] = float(np.mean([1 / p for p in r["now"].values()]))
        b0, b1 = sum(r["share"] for r in rs), sum(1 / r["late"] for r in rs)
        seen = b0 < MIN_BOOK or b1 - b0 > GREW
        out.append((rid, rs, b0, b1, seen or known.get(rid, False), seen))
    return out, why


class Hole:
    """How big a share of the book is missing, going by the races where nobody came out."""

    def __init__(self, races: list):
        ok = [(len(rs), b0, b1) for _r, rs, b0, b1, lost, _s in races if not lost]
        n, b0, b1 = (np.array(c, float) for c in zip(*ok))
        self.line = np.polyfit(n, b0, 1) if len(set(n)) > 1 else np.array([0.0, b0.mean()])
        self.eases = float(np.mean(b0 - b1))                       # books come in a bit from 6pm to the off

    def usual(self, n: int) -> float:
        return float(np.polyval(self.line, n))

    def size(self, n: int, b0: float, b1: float) -> float:
        """n, b0 = the runners left and their 6pm book."""
        return max(((self.usual(n + 1) - b0) + (b1 - b0 + self.eases)) / 2, 0.0)


def taken_off(hole: float) -> float:
    return ownlive.cut([1 / hole]) if hole > 0 else 0.0


def tryout(races: list, h: Hole) -> tuple[int, float, float, float]:
    """Take each horse in turn out of races where nobody came out: (tries the tests would have spotted, real cut, our cut, how far out on average)."""
    real, got = [], []
    for _r, rs, b0, b1, lost, _s in races:
        if lost or len(rs) < 3:
            continue
        for r in rs:
            left = b0 - r["share"]
            if left < MIN_BOOK or b1 - left > GREW:                # the book on the rest fills back up to about where it closed
                real.append(ownlive.cut([1 / r["share"]]))
                got.append(taken_off(h.size(len(rs) - 1, left, b1)))
    if not real:
        return 0, np.nan, np.nan, np.nan
    a, b = np.array(real), np.array(got)
    return len(a), float(a.mean()), float(b.mean()), float(np.abs(a - b).mean())


def bets(races: list, h: Hole, ours: dict, region: str) -> list[dict]:
    out = []
    for rid, rs, b0, b1, lost, seen in races:
        c = rs[0]["cls"]
        if region == "GB" and c not in LOW:
            continue
        hole = h.size(len(rs), b0, b1) if lost else 0.0
        away, longer = taken_off(hole), 1 / (1 - min(hole / (b0 + hole), 0.9))
        for r in rs:
            o = ours.get((rid, r["horse"]))
            if not o or not r["bsp"] or r["bsp"] <= 1:
                continue
            o *= longer
            p = max((p for n, p in r["now"].items() if ownlive._KEY.get(n.lower().replace(" ", "")) and o * ownsp.EDGE <= p <= MAXP), default=0.0)
            if p:
                out.append(dict(race=rid, horse=r["horse"], day=r["day"], region=region, n=len(rs) + int(lost), lost=lost, missed=lost and not seen, cut=away, ours=float(o), took=p, paid=1 + (p - 1) * (1 - away), bsp=r["bsp"], won=r["won"] == 1,
                                gap=any(not q["bsp"] or q["bsp"] <= 1 for q in rs)))
    return out


def report(rows: list[dict], notes: list[str]) -> str:
    x = {k: np.array([r[k] for r in rows], object if k in ("race", "horse", "day", "region") else bool if k in ("lost", "won", "gap", "missed") else float) for k in rows[0]}
    v, race, year = np.minimum(x["paid"] / x["bsp"], CAP) - 1, x["race"], np.array([d[:4] for d in x["day"]])
    lost, res = x["lost"], []

    def row(lab, m):
        if m.sum() < LEAST:
            return f"  {lab}: too few (n{int(m.sum())})"
        c = x["cut"][m]
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.0%}) · middle bet {np.median(v[m]):+.0%} · beat SP {(v[m] > 0).mean():.0%}"
                f" · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f}" + (f" · average cut {c.mean():.0%}, none on {np.mean(c == 0):.0%}" if (m & lost).sum() == m.sum() else ""))
    out = ["TO LOOK AT ONLY: both years were already open", "", "THE LIST AS IT NOW RUNS, RACES THAT LOST A RUNNER PUT BACK IN · GB Class 4-5 plus Ireland, main bookies at 6pm the night before", *notes]
    for lab, m in [(str(y), year == str(y)) for y in YEARS] + [("BOTH YEARS", np.ones(len(v), bool))]:
        if not m.any():
            continue
        out += [f"\n{lab}", row("nobody came out", m & ~lost), row("LOST A RUNNER, as paid with the cut", m & lost), row("ALL BETS AS PAID", m)]
        if lab != "BOTH YEARS":
            q = m & lost
            res.append(None if q.sum() < LEAST else v[q].mean() > give_take(v[q], race[q]))
    out += [row("lost a runner, GB", lost & (x["region"] == "GB")), row("lost a runner, Ireland", lost & (x["region"] == "IRE")),
            row("nobody came out, but a horse in the race has no SP on file (one that didn't run?)", ~lost & x["gap"]), row("nobody came out, every horse has an SP", ~lost & ~x["gap"])]
    miss, full = x["missed"], np.minimum(x["took"] / x["bsp"], CAP) - 1
    was = ~lost | miss
    out += ["\nWHAT THE TESTS HAD COUNTED (races that prices alone didn't show had lost one), paid in full",
            f"  {int(was.sum())} bets, {int(miss.sum())} of them in races that had lost a runner after all (before 6pm does no harm) · worth {full[was].mean():+.1%} as counted, {v[was].mean():+.1%} with the cut taken off"]
    out.append("\nHOLDS UP IN RACES THAT LOST A RUNNER, BOTH YEARS: " + ("TOO FEW TO SAY" if len(res) < len(YEARS) or None in res else "YES" if all(res) else "NO"))
    return "\n".join(out)


def collect(hist_path: str, base) -> tuple[list, list]:
    """Every bet on the list in both years, paid with Rule 4 off, and a line on each year."""
    rows, notes = [], []
    for year in YEARS:
        for region in ("GB", "IRE"):
            d = ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region)
            if not len(d["race"]):
                continue
            ours = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d)))
            del d
            print(f"  the bookies' prices, {region} {year}", flush=True)
            got = read(hist_path, base, year, region=region)
            known = named(hist_path, got)
            races, why = sized(got, known)
            clean = sum(not r[4] for r in races)
            if clean < LEAST:
                continue
            h = Hole(races)
            t = tryout(races, h)
            notes.append(f"  {region} {year}: {clean} races nobody came out of, {len(races) - clean} lost a runner, {sum(why.values())} left out (not enough prices)"
                         f" · {sum(r[0] in known for r in races)} checked by name, {sum(r[4] and not r[5] for r in races)} the tests had missed"
                         + (f" · trying the cut on {t[0]} made-up withdrawals: real {t[1]:.0%}, ours {t[2]:.0%}, out by {t[3]:.1%} on average" if t[0] else ""))
            rows += bets(races, h, ours, region)
    return rows, notes


def run(hist_path: str, base) -> str:
    rows, notes = collect(hist_path, base)
    return report(rows, notes) if rows else "No night-before prices found."
