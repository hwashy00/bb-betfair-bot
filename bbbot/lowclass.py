"""Harry 29 Dec, after Kempton's Christmas card: 'what about only testing class 4 handicaps and 5? I think this is where we could be getting the edge from, as I
look at some of these bets for class 3 and they've got no hope'.

Rule L exactly as the live list runs it (best MAIN bookie 25%+ above our price, 20/1 or shorter, 6pm the night before, jumps season), GB only: Irish races have
no class, so Ireland is shown apart. Its bets in CLASS 4 AND 5 handicaps against its bets in CLASS 1 TO 3 (Listed and graded handicaps count as Class 1).

2025 has been half seen: `--classmodels` and `--rank10` showed, to look at only and at the best price of all bookies, about +28% in Class 4-5 against +14 to +18%
higher up. So 2025 is where the idea comes from, and 2026 - never split by class - is the test.

JUDGED, written down before running, the same on each year, 100+ bets of each sort on each half of the tracks:
  1. Class 4-5 bets beat SP by more than the give or take on both halves
  2. Class 4-5 bets are worth more than Class 1-3 bets like them (same size of price and of gap to ours): on both halves, and overall by more than the give or take
Both on 2025, then one go at 2026 (BB_FINAL=1). A pass on 2026 makes the evening list Class 4-5 only in GB; every bet is still logged and scored."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import bspguess, livecheck, ownlive, ownsp, steam
from .backed import halves
from .bspguess import CAP, MAXP, MIN_N
from .laid import flag_gap
from .market2h import give_take

CLS = ownsp.BASE.index("cls")                                           # formlines.level: graded 1-3, Listed 4, then Class 1 = 5 ... Class 5 = 9
NAMES = ((1, 5, "Class 1, Listed and graded"), (6, 6, "Class 2"), (7, 7, "Class 3"), (8, 8, "Class 4"), (9, 9, "Class 5"))


def gather(hist_path: str, base, year: int) -> dict:
    db = sqlite3.connect(hist_path, timeout=120)
    days = {r: str(d)[:10] for r, d in db.execute("SELECT race_id, date FROM races2 WHERE date >= ? AND date < ?", (f"{year}-01-01", f"{year + 1}-01-01"))}
    db.close()
    out: dict = {k: [] for k in ("race", "course", "day", "region", "cls", "ours", "best", "took", "sp", "won")}
    for region in ("GB", "IRE"):
        d = ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region)
        if not len(d["race"]):
            continue
        ours = dict(zip(zip(d["race"], d["horse"]), zip(ownsp.apply(ownlive.model(hist_path, base, region), d), d["X"][:, CLS])))
        del d
        print(f"  the bookies' prices, {region} {year}", flush=True)
        b, _w = bspguess.load(hist_path, base, year, region=region)
        for i, k in enumerate(zip(b["race"], b["horse"])):
            px = livecheck.main_only(b["now"][i])
            if k in ours and px:
                o, c = ours[k]
                for col, v in zip(out, (k[0], str(b["course"][i]), days.get(k[0], ""), region, float(c), o, max(px.values()), livecheck.pick(px, o), b["bsp"][i], b["won"][i])):
                    out[col].append(v)
    return {k: np.array(v, object if k in ("race", "course", "day", "region") else bool if k == "won" else float) for k, v in out.items()}


def report(x: dict, what: str) -> str:
    held, race = halves(x["course"]), x["race"]
    bet, gb = x["took"] > 1, x["region"] == "GB"
    v = np.minimum(np.where(bet, x["took"], x["best"]) / x["sp"], CAP) - 1          # a bet at the price taken; any other horse at the best main bookie
    over = x["took"] / x["ours"]
    c = np.nan_to_num(x["cls"], nan=0.0)
    low, high = gb & (c >= 8) & (c <= 9), gb & (c >= 1) & (c <= 7)
    every = (x["best"] > 1) & (x["best"] <= MAXP)

    def row(lab, m):
        b = bet & m
        if b.sum() < 30:
            return f"  {lab}: too few (n{int(b.sum())})"
        h = lambda q: f"{v[q].mean():+.1%} ±{give_take(v[q], race[q]):.0%} (n{int(q.sum())})" if q.sum() >= 15 else f"n{int(q.sum())}"  # noqa: E731
        a = every & m
        return (f"  {lab} (n{int(b.sum())}): worth v SP {v[b].mean():+.1%} (give or take {give_take(v[b], race[b]):.1%}) · test {h(b & ~held)} · held-back {h(b & held)}\n"
                f"     middle bet {np.median(v[b]):+.0%} · went off shorter {(v[b] > 0).mean():.0%} · {int(x['won'][b].sum())} won v {(1 / x['sp'][b]).sum():.1f} expected · every horse there {v[a].mean():+.1%}")
    out = [f"IS RULE L'S EDGE IN CLASS 4 AND 5? · main bookies at 6pm the night before, {what} · {int((bet & gb).sum())} GB bets, {int((bet & gb & ~low & ~high).sum())} with no class on file",
           "  'every horse there' = backing all of them at the best main bookie, 20/1 or shorter: how far behind SP you start in those races",
           "\nJUDGED", row("CLASS 4 AND 5", low), row("CLASS 1 TO 3", high)]
    res, m = [], bet & (low | high)
    for lab, h in (("test tracks", ~held), ("held-back tracks", held), ("both", np.ones(len(v), bool))):
        q = m & h
        few = int(min((q & low).sum(), (q & high).sum()))
        g = flag_gap(v[q], low[q], x["took"][q], over[q], race[q]) if few >= 30 else (np.nan, np.nan)
        res.append((few, int((q & low).sum()), *g))
        out.append(f"  like with like, {lab}: being Class 4-5 changes the worth by " + (f"{g[0]:+.1%} (give or take {g[1]:.1%})" if g[0] == g[0] else "too few to say"))
    out.append("\nTO LOOK AT ONLY")
    out += [row(name, gb & (c >= lo) & (c <= hi)) for lo, hi, name in NAMES]
    out += [row("Ireland (no classes)", x["region"] == "IRE"), row("Class 4-5, our price under 10.0", low & (x["took"] < 10)), row("Class 4-5, 10.0 and up", low & (x["took"] >= 10)),
            row("Class 1-3, our price under 10.0", high & (x["took"] < 10)), row("Class 1-3, 10.0 and up", high & (x["took"] >= 10))]
    days = sorted({d for d in x["day"][gb]})
    if days:
        n = np.array([int((bet & low & (x["day"] == d)).sum()) for d in days])
        out.append(f"  Class 4-5 bets a day, GB: {n.mean():.1f} · none on {np.mean(n == 0):.0%} of racing days · more than 10 on {np.mean(n > 10):.0%}")
    out.append("\nJUDGED:")
    one_few = min(int((bet & low & ~held).sum()), int((bet & low & held).sum())) < MIN_N
    one = not one_few and all(v[q].mean() > give_take(v[q], race[q]) for q in (bet & low & ~held, bet & low & held))
    out.append("  1. Class 4-5 bets beat SP on both halves: " + ("TOO FEW" if one_few else "YES" if one else "NO"))
    if min(r[0] for r in res[:2]) < MIN_N:
        return "\n".join(out + [f"  2. worth more than Class 1-3 bets: TOO FEW TO JUDGE ({res[0][0]} and {res[1][0]} of the scarcer sort on the two halves; {MIN_N} needed)",
                                "  CLASS 4-5 ONLY: NOT SHOWN"])
    two = res[0][2] > 0 and res[1][2] > 0 and res[2][2] > res[2][3]
    return "\n".join(out + [f"  2. worth more than Class 1-3 bets like them: {'YES' if two else 'NO'}", f"  CLASS 4-5 ONLY: {'PASSED' if one and two else 'FAILED'}"])


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    x = gather(hist_path, base, y)
    if not len(x["race"]):
        return "No night-before prices found."
    return (ownsp.opened(hist_path, "--lowclass") + "\n" if steam.FINAL else "") + report(x, f"{y} season")
