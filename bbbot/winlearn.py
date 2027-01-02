"""Harry 2 Jan 2027, from a video on a rugby model ('he said about predicting outcomes before looking at odds'): 'let's go learning from winners'.

Rule L's price learns to copy Betfair SP, so if the market always gets a sort of horse wrong, ours does too. THE WINNERS BOT is the same bot taught WHO WON instead:
the same races, the same form figures and no price of any kind for today's race, GB and Irish jumps handicaps. SP in EARLIER races stays in, as it does for rule L.
  Taught on 2016-23. 2024 settles how long it learns for and how far its prices are stretched (by how well they fit 2024's winners). Never taught on 2025 or 2026.
  Winners are far noisier than SP (one horse a race, often not the best one), so it's kept simpler: smaller trees, at least 300 horses behind each answer.

Both bots then make the list the same way: GB Class 4-5 plus Ireland, main bookies at 6pm THE NIGHT BEFORE, 25%+ bigger than our price, 20/1 or shorter, paid with Rule 4 off.

WRITTEN DOWN BEFORE RUNNING. 2025 first. IT'S BETTER only if all three hold:
  1. its bets beat SP by more than the give or take on BOTH halves of the tracks, 100+ bets on each
  2. they're worth more than the bets we have now on both halves
  3. and over all by more than the give or take on the difference
If so 2026 is opened once (BB_FINAL=1), same three. If not, 2026 stays shut for it. The live model's file isn't touched either way.

To look at only: who picks winners better, and whether either price knows anything SP doesn't (mix it with SP, the mix settled on 2024: does that fit the winners better than SP alone?)."""
from __future__ import annotations

import sqlite3

import numpy as np

from . import ownlive, ownsp
from .backed import halves
from .bspguess import CAP, read
from .market2h import give_take
from .ownsp import share
from .rulefour import Hole, bets, named, sized

LEAST, ROUNDS, STEP = 100, 500, 25
STRETCH = np.arange(0.4, 2.01, 0.05)
MIX = np.arange(0.0, 1.01, 0.05)


def again(ids: np.ndarray) -> np.ndarray:
    return np.unique(ids, return_inverse=True)[1]


def fits(p: np.ndarray, won: np.ndarray, ids: np.ndarray) -> np.ndarray:
    """How well the chances fitted what happened, race by race: the log of the chance given to the winner (nearer 0 is better)."""
    return np.bincount(ids, np.where(won > 0, won * np.log(np.maximum(p, 1e-9)), 0.0))


def winners(hist_path: str, base, d: dict) -> np.ndarray:
    """1 for the winner, shared in a dead heat, by the order of d's rows."""
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    first = set(con.execute("SELECT race_id, horse_id FROM features WHERE won = 1 AND hcap = 1 AND code IN ('H','C')"))
    con.close()
    w = np.array([(r, h) in first for r, h in zip(d["race"], d["horse"])], float)
    n = np.bincount(d["ids"], w)[d["ids"]]
    return np.divide(w, n, out=np.zeros(len(w)), where=n > 0)


def usable(d: dict) -> np.ndarray:
    """Races where every horse has an SP and the winner is among them."""
    return ownsp.whole(d) & (np.bincount(d["ids"], d["won"]) > 0)[d["ids"]]


def fit(d: dict, rounds: int = ROUNDS) -> dict:
    import lightgbm as lgb
    X, ok = ownsp.against_race(d["X"], d["ids"]), usable(d)
    tr, lv = ok & (d["year"] <= 2023), ok & (d["year"] == 2024)
    won, ids = d["won"][tr], again(d["ids"][tr])

    def race_by_race(score, _ds):
        p = share(score, ids)
        return p - won, np.maximum(p * (1 - p), 1e-4)
    L, wide = X[lv], X.shape[1]
    ds = lgb.Dataset(X[tr], label=won, params={"max_bin": 127, "verbose": -1}).construct()
    del X                                                             # the server has 1GB
    m = lgb.train({"objective": race_by_race, "learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 300, "feature_fraction": 0.6, "bagging_fraction": 0.8, "bagging_freq": 1,
                   "lambda_l2": 5, "num_threads": 1, "verbose": -1, "seed": 7}, ds, rounds)
    w, k = d["won"][lv], again(d["ids"][lv])
    best = (-np.inf, STEP, 1.0)
    for n in range(STEP, rounds + 1, STEP):
        s = m.predict(L, num_iteration=n, raw_score=True)
        for a in STRETCH:
            best = max(best, (float(fits(share(a * s, k), w, k).mean()), n, float(a)))
    gain = m.feature_importance("gain", iteration=best[1])
    names = ownsp.BASE + ["hurdle"] + ownsp.MORE + [f"{c} v the race" for c in ownsp.OWN]
    return dict(trees=m.model_to_string(num_iteration=best[1]), rounds=best[1], stretch=best[2], top=[names[i] for i in np.argsort(-gain)[:8]] if len(names) == wide else [])


def apply(model: dict, d: dict) -> np.ndarray:
    import lightgbm as lgb
    s = lgb.Booster(model_str=model["trees"]).predict(ownsp.against_race(d["X"], d["ids"]), raw_score=True)
    return 1 / np.clip(share(model["stretch"] * s, d["ids"]), 0.001, 0.95)


def knows(d: dict, year: int) -> dict:
    """{who: (races, how often its favourite won, how well it fitted, gain from mixing it with SP, give or take)}. d has sp-taught and winner-taught prices as `now` and `new`."""
    ok, out = usable(d), {}
    a, b = ok & (d["year"] == 2024), ok & (d["year"] == year)
    if not a.any() or not b.any():
        return out
    ia, ib = again(d["ids"][a]), again(d["ids"][b])
    lsp = -np.log(d["bsp"])
    alone = fits(share(lsp[b], ib), d["won"][b], ib)
    for who in ("bsp", "now", "new"):
        s = -np.log(d[who])
        p = share(s[b], ib)
        most = np.zeros(ib.max() + 1)
        np.maximum.at(most, ib, p)
        top = p == most[ib]
        hit = np.bincount(ib, top * (d["won"][b] > 0)) / np.bincount(ib, top)
        mix = max(MIX, key=lambda w: fits(share((1 - w) * lsp[a] + w * s[a], ia), d["won"][a], ia).mean()) if who != "bsp" else 0.0
        g = fits(share((1 - mix) * lsp[b] + mix * s[b], ib), d["won"][b], ib) - alone
        out[who] = (int(ib.max() + 1), float(hit.mean()), float(fits(p, d["won"][b], ib).mean()), float(mix), float(g.mean()), float(2 * g.std() / np.sqrt(len(g))))
    return out


def ahead(a: list[dict], b: list[dict], times: int = 1000) -> tuple[float, float]:
    """How much more b's bets are worth than a's, and the give or take on that, drawing whole races again and again: the two lists share races."""
    val = lambda r: min(r["paid"] / r["bsp"], CAP) - 1  # noqa: E731
    races = sorted({r["race"] for r in a} | {r["race"] for r in b})
    at, t = {r: i for i, r in enumerate(races)}, np.zeros((4, len(races)))
    for k, rows in ((0, a), (2, b)):
        for r in rows:
            t[k, at[r["race"]]] += val(r)
            t[k + 1, at[r["race"]]] += 1
    g = np.random.default_rng(1)
    diff = lambda c: c[2] / max(c[3], 1) - c[0] / max(c[1], 1)  # noqa: E731
    return float(diff(t.sum(1))), float(2 * np.std([diff(t[:, g.integers(0, len(races), len(races))].sum(1)) for _ in range(times)]))


def report(a: list[dict], b: list[dict], know: dict, year: int, notes: list[str]) -> str:
    """a = the bets with our price now, b = with the winners bot's. Each row has `held` (which half of the tracks)."""
    val = lambda rows: np.array([min(r["paid"] / r["bsp"], CAP) - 1 for r in rows])  # noqa: E731

    def row(lab, rows):
        if len(rows) < 30:
            return f"  {lab}: too few (n{len(rows)})"
        v, race = val(rows), np.array([r["race"] for r in rows], object)
        roi = np.mean([r["paid"] - 1 if r["won"] else -1.0 for r in rows])
        return (f"  {lab}: {len(rows)} bets · worth {v.mean():+.1%} against SP (give or take {give_take(v, race):.0%}) · beat SP {(v > 0).mean():.0%} · {sum(r['won'] for r in rows)} won v {sum(1 / r['bsp'] for r in rows):.0f} · ROI {roi:+.0%}")
    out = [f"THE BOT TAUGHT WHO WON, AGAINST THE ONE TAUGHT SP · {year} · GB Class 4-5 plus Ireland, main bookies at 6pm THE NIGHT BEFORE, as paid with Rule 4 off", *notes, "", "THE LIST",
           row("taught SP (the bot we have)", a), row("TAUGHT WINNERS", b)]
    one, two, few = [], [], False
    for lab, h in (("half the tracks", False), ("the other half", True)):
        m, n = [r for r in a if r["held"] == h], [r for r in b if r["held"] == h]
        out += [f"\n{lab}", row("taught SP", m), row("TAUGHT WINNERS", n)]
        if len(n) < LEAST or len(m) < LEAST:
            few = True
            continue
        v = val(n)
        one.append(bool(v.mean() > give_take(v, np.array([r["race"] for r in n], object))))
        two.append(bool(v.mean() > val(m).mean()))
    ka, kb = {(r["race"], r["horse"]) for r in a}, {(r["race"], r["horse"]) for r in b}
    out += ["\nTO LOOK AT ONLY", row("both bots say bet", [r for r in a if (r["race"], r["horse"]) in kb]), row("only the one taught SP", [r for r in a if (r["race"], r["horse"]) not in kb]),
            row("only the one taught winners", [r for r in b if (r["race"], r["horse"]) not in ka])]
    if know:
        names = {"bsp": "Betfair SP itself", "now": "taught SP", "new": "TAUGHT WINNERS"}
        out.append(f"  picking winners, all {know['bsp'][0]} handicaps: " + " · ".join(f"{names[k]}: its favourite won {v[1]:.1%}" for k, v in know.items()))
        for k in ("now", "new"):
            _n, _h, _f, mix, g, pm = know[k]
            out.append(f"  does it know anything SP doesn't? {names[k]}: " + ("no, best left out of the mix" if mix == 0 else f"{mix:.0%} of it mixed with SP is {'better' if g > 0 else 'worse'} than SP alone, {'more' if abs(g) > pm else 'NOT more'} than the give or take"
                                                                                f" ({g * 1000:+.1f}, give or take {pm * 1000:.1f})"))
    if few or not a or not b:
        return "\n".join([*out, f"\nVERDICT: TOO FEW TO SAY, {LEAST} needed on each half"])
    d, pm = ahead(a, b)
    three, say = d > pm, lambda v: "YES" if v else "NO"
    good = all(one) and all(two) and three
    return "\n".join([*out, "\nVERDICT (written down before running)", f"  1. beats SP on both halves: {say(all(one))}", f"  2. better than the bot we have on both halves: {say(all(two))}",
                      f"  3. better over all by more than the give or take: {say(three)} ({d * 100:+.1f} points, give or take {pm * 100:.1f})",
                      "  " + (("BETTER IN 2025 - next, 2026, once" if year == 2025 else "BETTER IN BOTH YEARS") if good else "NOT BETTER - keep the one we have" + (", 2026 stays shut" if year == 2025 else ""))])


def run(hist_path: str, base, final: bool = False) -> str:
    year, head = 2026 if final else 2025, ""
    if final:
        db = sqlite3.connect(hist_path, timeout=120)
        db.execute("CREATE TABLE IF NOT EXISTS lock_opens (ts TEXT, test TEXT)")
        seen = db.execute("SELECT ts FROM lock_opens WHERE test='winlearn' ORDER BY ts LIMIT 1").fetchone()
        db.execute("INSERT INTO lock_opens VALUES (datetime('now'), 'winlearn')")
        db.commit()
        db.close()
        head = f"*** ALREADY OPENED on {seen[0][:16]}. This re-run DOES NOT COUNT. ***\n" if seen else "*** 2026 opened for the first time. Whatever it says stands. ***\n"
    a, b, notes, look = [], [], [], []
    for region in ("GB", "IRE"):
        d = ownsp.table(hist_path, base, last="2025-01-01", region=region)
        if not len(d["race"]):
            continue
        d["won"] = winners(hist_path, base, d)
        print(f"  {region}: teaching it who won, 2016-23 ({int((usable(d) & (d['year'] <= 2023)).sum())} runners)", flush=True)
        new, now = fit(d), ownlive.model(hist_path, base, region)
        notes.append(f"  {region}: learnt for {new['rounds']} rounds, stretched {new['stretch']:.2f} · leans on " + ", ".join(new["top"]))
        last = d["year"] == 2024
        parts = [{k: v[last] for k, v in d.items()}]
        del d
        parts.append(ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region))
        ours = []
        for e in parts:
            e["ids"] = again(e["ids"])
            if "won" not in e:
                e["won"] = winners(hist_path, base, e)
            e["now"], e["new"] = ownsp.apply(now, e), apply(new, e)
            ours.append({k: dict(zip(zip(e["race"], e["horse"]), e[k])) for k in ("now", "new")})
            look.append({k: e[k] for k in ("race", "year", "bsp", "won", "now", "new")})
        del parts
        print(f"  the bookies' prices, {region} {year}", flush=True)
        got = read(hist_path, base, year, region=region)
        races, _why = sized(got, named(hist_path, got))
        if sum(not r[4] for r in races) < 30:
            continue
        h, held = Hole(races), {r: bool(halves([rs[0]["course"]])[0]) for r, rs, *_x in races}
        for rows, k in ((a, "now"), (b, "new")):
            rows += [r | dict(held=held[r["race"]]) for r in bets(races, h, ours[1][k], region)]
    if not a or not b:
        return head + "No night-before prices found."
    z = {k: np.concatenate([e[k] for e in look]) for k in look[0]}
    z["ids"] = again(z["race"].astype(str))
    return head + report(a, b, knows(z, year), year, notes)
