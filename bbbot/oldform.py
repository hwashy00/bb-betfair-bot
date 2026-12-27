"""Harry 27 Dec: 'Do it' - teach rule L the GOOD OLD FORM (forgotten.py): it ran close to a horse that has turned out good, has been beaten since, and its
mark is no higher. On its own that gets horses backed (2025, GB and Ireland) but only breaks even. Does rule L price better for knowing it?

RULE L+ is rule L learnt again from scratch (2016-23, levelled on 2024), the same way, with two more figures a horse:
  1. has it got the good old form and is it fit - exactly the rule tested in forgotten.py
  2. how far above today's mark that form puts it (blank if it hasn't any)
Learning again shuffles the prices a little by itself, so there's a DUMMY too: the same two figures, handed out to the wrong horses. The live rule L isn't touched.

JUDGED, written down before running, on 2025, against rule L exactly as it runs live:
  1. PRICE  closer to Betfair SP than rule L (20/1 or shorter) on both halves of the GB tracks, overall by more than the give or take, and closer than the dummy
  2. BETS   6pm price 25%+ above ours, 20/1 or shorter: 100+ on each half, worth over 0 by more than the give or take on both, and worth at least as much
            a bet as rule L's on both
  3. IRELAND (its own model) has to agree: closer to SP than rule L, and the bets worth at least as much
Only if all three pass is 2026 opened, once (BB_FINAL=1). GB and Irish 2026 have been seen for rule L itself, never for this."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np

from . import bspguess, ownlive, ownsp, steam
from .backed import halves
from .bspguess import MAXP, MIN_N, value
from .forgotten import CLEAR, FIT, ability, careers
from .market2h import give_take

NAMES = ("good old form and fit", "how far the good old form is above its mark")


def figures(d: dict, days: dict, runs: dict, field: dict) -> np.ndarray:
    """The two extra figures for every runner, from results before the day of its race only."""
    out = np.full((len(d["race"]), len(NAMES)), np.nan, np.float32)
    mark, off = d["X"][:, ownsp.BASE.index("rating")], d["X"][:, ownsp.BASE.index("days_off")]
    for i, (r, h) in enumerate(zip(d["race"], d["horse"])):
        a, unwon, low = ability(h, days[r], float(mark[i]), runs, field) if r in days else (np.nan, False, False)
        good = a == a and unwon and low
        out[i] = (float(good and a >= CLEAR and off[i] <= FIT), a if good else np.nan)
    return out


def dummy(E: np.ndarray, year: np.ndarray) -> np.ndarray:
    """The same figures, the same number each year, on the wrong horses."""
    out, r = E.copy(), np.random.default_rng(11)
    for y in set(year):
        ix = np.flatnonzero(year == y)
        out[ix] = E[r.permutation(ix)]
    return out


def report(d: dict, ours, new, fake, flag, b: dict, where: str, name: str = "rule L+") -> tuple[str, bool, bool, bool]:
    """fake / flag may be None: no dummy, no group to pick out. (text, price passed on GB's terms, bets passed on GB's terms, agrees on Ireland's terms). d: the year's runners; b: the 6pm prices."""
    held, bsp, race = halves(d["course"]), d["bsp"], d["race"]
    ok = ownsp.whole(d) & (np.minimum(ours, new) <= 21)
    err = lambda p: np.abs(np.log(p / np.maximum(bsp, 1.01)))  # noqa: E731
    gain, luck = err(ours) - err(new), None if fake is None else err(ours) - err(fake)
    out = [f"{where}: {len(set(race))} races", "  1. HOW FAR FROM THE REAL SP? (20/1 or shorter)"]
    typical = lambda p, m: f"{np.exp(np.median(err(p)[m])) - 1:.1%}"  # noqa: E731
    close = []
    for lab, m in (("test", ok & ~held), ("held-back", ok & held), ("both", ok), *([] if flag is None else [("horses with the good old form", ok & flag)])):
        if m.sum() < 30:
            out.append(f"     {lab}: too few (n{int(m.sum())})")
            close.append(-1.0)
            continue
        close.append(float(gain[m].mean()))
        out.append(f"     {lab}: rule L typically {typical(ours, m)} out, {name} {typical(new, m)} · average miss {'smaller' if close[-1] > 0 else 'BIGGER'} by "
                   f"{abs(close[-1]) / err(ours)[m].mean():.2%} (give or take {give_take(gain[m], race[m]) / err(ours)[m].mean():.2%}{'' if luck is None else f'; the dummy {luck[m].mean() / err(ours)[m].mean():+.2%}'}, n{int(m.sum())})")
    sure = bool(ok.any() and close[2] > give_take(gain[ok], race[ok]))
    real = luck is None or bool(ok.any() and close[2] > luck[ok].mean())
    at = {k: i for i, k in enumerate(zip(race, d["horse"]))}
    ix = np.array([at.get(k, -1) for k in zip(b["race"], b["horse"])])
    k = ix >= 0
    ix, best, sp, rc, won, hb = ix[k], b["best"][k], b["bsp"][k], b["race"][k], b["won"][k], halves(b["course"])[k]
    v, cap = value(best, sp), best <= MAXP
    A, B, F = (None if p is None else cap & (best >= ownsp.EDGE * p[ix]) for p in (ours, new, fake))

    def row(lab, m):
        half = lambda q: f"{v[q].mean():+.1%} (give or take {give_take(v[q], rc[q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"  # noqa: E731
        return f"     {lab}: {half(m)} · test {half(m & ~hb)} · held-back {half(m & hb)}" + (
            f" · went off shorter {(sp[m] < best[m]).mean():.0%} · {int(won[m].sum())} won v {(1 / sp[m]).sum():.1f} expected" if m.any() else "")
    out += ["  2. THE BETS, worth against SP", row("RULE L as it is", A), row(name.upper(), B), *([] if F is None else [row("the dummy", F)]), row(f"bets {name} ADDED", B & ~A), row(f"bets {name} TOOK OUT", A & ~B)]
    enough = all((B & h).sum() >= MIN_N and v[B & h].mean() > give_take(v[B & h], rc[B & h]) for h in (~hb, hb))
    better = [bool((A & h).any() and (B & h).any() and v[B & h].mean() >= v[A & h].mean()) for h in (~hb, hb)]
    price, bets = min(close[:2]) > 0 and sure and real, enough and all(better)
    agrees = close[2] > 0 and bool(A.any() and B.any() and v[B].mean() >= v[A].mean())
    yn = lambda x: "yes" if x else "NO"  # noqa: E731
    out += [f"  closer to SP: test {yn(close[0] > 0)} · held-back {yn(close[1] > 0)} · by more than the give or take {yn(sure)}{'' if luck is None else f' · closer than the dummy {yn(real)}'}",
            f"  bets: hold up on their own {yn(enough)} · worth at least rule L's: test {yn(better[0])} · held-back {yn(better[1])}"]
    return "\n".join(out), price, bets, agrees


def learnt(d: dict, E: np.ndarray, f: Path) -> dict:
    """The model with these figures added; made once, then kept, so what 2026 checks is exactly what 2025 tried."""
    if f.exists():
        m = json.loads(f.read_text())
        if m.get("extra") == list(NAMES):
            return m
    tr = d["year"] <= 2024
    t = {k: v[tr] for k, v in d.items()}
    t["X"], t["ids"] = np.hstack([t["X"], E[tr]]), np.unique(t["ids"], return_inverse=True)[1]
    m = ownsp.fit(t, extra=NAMES) | dict(extra=list(NAMES))
    f.write_text(json.dumps(m))
    return m


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    print("  every jumps run since 2015, and what each horse did next", flush=True)
    db = sqlite3.connect(hist_path, timeout=120)
    runs, field = careers(db, "2015-01-01", f"{y + 1}-01-01")
    days = {r: str(d)[:10] for r, d in db.execute("SELECT race_id, date FROM races2 WHERE date >= '2016-01-01' AND date < ?", (f"{y + 1}-01-01",))}
    db.close()
    out, res = [], []
    for region, where in (("GB", f"GB HANDICAPS {y}"), ("IRE", f"IRISH HANDICAPS {y}")):
        d = ownsp.table(hist_path, base, last=f"{y + 1}-01-01", region=region)
        print(f"  {region}: who has the good old form (2016 on)", flush=True)
        E = figures(d, days, runs, field)
        F = dummy(E, d["year"])
        out.append(f"{region}, share with the good old form: " + " · ".join(f"{k} {np.mean(E[d['year'] == k, 0]):.0%}" for k in sorted(set(d["year"]))))
        got = []
        for lab, x in (("oldform", E), ("dummy", F)):
            print(f"  {region}: learning {'rule L+' if lab == 'oldform' else 'the dummy'}", flush=True)
            got.append(learnt(d, x, Path(base) / f"value_model_{lab}_{region.lower()}.json"))
        out.append(f"  rule L+ leans on most: {' · '.join(got[0]['top'])}")
        see = d["year"] == y
        e = {k: v[see] for k, v in d.items()}
        del d
        e["ids"] = np.unique(e["ids"], return_inverse=True)[1]
        ours = ownsp.apply(ownlive.model(hist_path, base, region), e)
        new, fake = (ownsp.apply(m, e | dict(X=np.hstack([e["X"], x[see]]))) for m, x in zip(got, (E, F)))
        print(f"  the bookies' prices, {region} {y}", flush=True)
        b, _w = bspguess.load(hist_path, base, y, region=region)
        t, *r = report(e, ours, new, fake, E[see, 0] == 1, b, where)
        out.append(t)
        res.append(r)
    (price, bets, _a), (_p, _b, ire) = res
    yn = lambda x: "PASSED" if x else "FAILED"  # noqa: E731
    out.append(f"JUDGED:\n  1. a better price in GB? {yn(price)}\n  2. better bets in GB? {yn(bets)}\n  3. Ireland agrees? {yn(ire)}\n  OVERALL: {yn(price and bets and ire)}")
    return (ownsp.opened(hist_path, "--oldform") + "\n" if steam.FINAL else "") + "\n\n".join(out)
