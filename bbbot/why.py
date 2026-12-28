"""Harry 28 Dec, after Just An Artist (we said 6.0, went off 14.2, pulled up): 'why did it pick this' ... 'yeah then can go through'.

`ownlive --why --horse="Just An Artist"` (several: commas; another day: --day=). For a horse on rule L's lists: its race as we priced it, then the things that
pushed our price shorter and the things that pushed it longer, biggest first.

How: the model's score for a horse is a sum of one amount per figure (LightGBM's own breakdown, exact). A price comes from the horse's score against the others
in its race, so each amount is taken against the race's average. A figure and the same figure 'v the race' are added together. The % is roughly what that one
thing did to the price with the rest left alone; they don't add up exactly.

The race is rebuilt the way the list built it: from the results if it has been run (nothing after its day counts), from the cards if it hasn't. A rebuilt price a
little different from the logged one is normal (the day's ground, a horse coming out); both are shown. Nothing is logged, changed or sent."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from . import featuretable, ownlive, ownsp
from .livetest import norm

SHOW = 6
GROUND = ("heavy", "soft", "good to soft", "good", "firm")
PLAIN = {
    "pos1": "where it finished last time", "pos2": "where it finished the time before", "pos3": "where it finished three runs ago",
    "dnf3": "times it didn't finish in its last 3", "lto_won": "won last time", "last_ranwell": "ran well last time (won or within 5 lengths)",
    "last_topweight": "carried top weight last time", "last_excused": "poor last run at a kind of track it has never placed at",
    "last_firstback": "last run was its first after a break", "hot_w": "others from its last race that have won since",
    "hot_n": "others from its last race that have run since", "days_off": "days since it last ran", "fresh_runs": "runs after a break",
    "fresh_pl": "places after a break", "n_jumps": "runs over jumps", "n_hcap": "runs in handicaps", "n_code": "runs over today's obstacles",
    "shp_runs": "runs at this exact shape of track", "shp_w": "wins at this shape of track", "shp_pl": "places at this shape of track",
    "shp_rw": "ran well at this shape of track", "grp_runs": "runs at this kind of track", "grp_w": "wins at this kind of track",
    "grp_pl": "places at this kind of track", "grp_rw": "ran well at this kind of track", "go_runs": "runs on this ground", "go_w": "wins on this ground",
    "go_pl": "places on this ground", "trip_runs": "runs at this trip", "trip_w": "wins at this trip", "trip_pl": "places at this trip",
    "trip_chg": "change of trip from last time (furlongs)", "go_chg": "change of ground from last time", "cls_chg": "change of class from last time",
    "age": "age", "wt": "weight (lb)", "rating": "its mark", "rating_chg2": "mark change over its last 2 runs", "sire_sr": "its sire's win rate over jumps",
    "hurdle": "hurdle or chase", "last SP": "its SP last time", "SP before that": "its SP the time before", "shortest of last 3 SPs": "its shortest SP in the last 3",
    "last RPR v mark": "last Racing Post rating against today's mark", "best of last 3 RPRs v mark": "best rating of its last 3 against today's mark",
    "best of last 6 RPRs v mark": "best rating of its last 6 against today's mark", "trainer win rate": "trainer's win rate", "jockey win rate": "jockey's win rate",
    "jockey change": "jockey better or worse than last time's", "claim": "jockey's claim (lb)", "beaten last time": "lengths beaten last time",
    "average beaten, last 3": "average lengths beaten, last 3"}
AS_PRICE = {"last SP", "SP before that", "shortest of last 3 SPs"}
AS_RATE = {"trainer win rate", "jockey win rate", "sire_sr"}
RACE = "the race itself (ground, class, trip, field size)"


def _show(name: str, v: float) -> str:
    if v != v:
        return "none"
    if name in AS_PRICE:
        return f"{np.exp(v):.1f}"
    if name in AS_RATE:
        return f"{v:.0%}"
    if name in ("pos1", "pos2", "pos3") and v >= 99:
        return "didn't finish"
    return f"{v:+.1f}" if "chg" in name or "v mark" in name or name == "jockey change" else f"{v:.1f}".rstrip("0").rstrip(".")


def explain(model: dict, d: dict, i: int) -> list[tuple]:
    """[(plain name, share of the score against the race, its figure, the others' average)] for runner i, biggest effect first. The shares add up to the horse's
    score less the race's average score, exactly."""
    import lightgbm as lgb
    cols = ownsp.BASE + ["hurdle"] + ownsp.MORE
    names = cols + [f"{c} v the race" for c in ownsp.OWN]
    X = ownsp.against_race(d["X"], d["ids"])
    ix = np.flatnonzero(d["ids"] == d["ids"][i])
    C = lgb.Booster(model_str=model["trees"]).predict(X[ix], pred_contrib=True)[:, :len(names)]
    rel = dict(zip(names, C[list(ix).index(i)] - C.mean(0)))
    out, race = [], 0.0
    others = [j for j in ix if j != i]
    for k, c in enumerate(cols):
        if c in ownsp.RACE_LEVEL or c == "hurdle":
            race += rel[c]
            continue
        rest = d["X"][others, k].astype(float)
        out.append((PLAIN.get(c, c), float(rel[c] + rel.get(f"{c} v the race", 0.0)), c, float(d["X"][i, k]),
                    float(np.nanmean(rest)) if np.isfinite(rest).any() else np.nan))
    out.append((RACE, float(race), "", np.nan, np.nan))
    return sorted(out, key=lambda x: -abs(x[1]))


def find(db, name: str, day: str | None = None) -> dict | None:
    """The newest logged race with a horse of that name (part of a name will do)."""
    key, hit = norm(name), None
    for region in ("GB", "IRE"):
        tab = ownlive.TAB[region]
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (tab,)).fetchone():
            continue
        for d, rid, hid, horse, crs, off in db.execute(f"SELECT day, race_id, horse_id, horse, course, off FROM {tab}" + (" WHERE day=?" if day else ""), (day,) if day else ()):
            k = norm(horse)
            if key and (k == key or key in k) and (hit is None or (k == key, d) > (hit["exact"], hit["day"])):
                hit = dict(region=region, tab=tab, day=d, race=rid, hid=hid, horse=horse, course=crs, off=off, exact=k == key)
    return hit


def table(hist, hist_path: str, base, api, f: dict, results: dict) -> dict:
    """The day's figures for the horse's region, built as the list built them."""
    day, region = f["day"], f["region"]
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    ids = {r for r, in hist.db.execute(f"SELECT DISTINCT race_id FROM {f['tab']} WHERE day=?", (day,))}
    if f["race"] not in results:                                         # not run yet: from the cards, like the evening list
        rcs = [rc for rc in ownlive.wanted(ownlive.cards(api, day), region) if rc["race_id"] in ids]
        return ownlive.figures(hist_path, base, rcs, day, region)
    db = sqlite3.connect(hist_path, timeout=120)
    have = {r for r, in db.execute("SELECT race_id FROM races2 WHERE date >= ?", (day,))}
    new = [dict(rc, date=day, runners=[r for r in rc.get("runners") or [] if str(r.get("position") or "").strip().upper() != "NR"])
           for rid, rc in results.items() if rid in ids and rid not in have and str(rc.get("region") or "").upper() == region]
    a, b = ownlive.to_rows(new, day)
    with tempfile.TemporaryDirectory() as tmp:
        fp = str(Path(tmp) / "f.sqlite")
        featuretable.build(db, fp, {}, write_from=day, progress=None, extra=a, prices=False)
        db.close()
        return ownsp.table(hist_path, base, first=day, last=nxt, feats=fp, extra=b, extra_gb={rc["race_id"] for rc in new}, region=region)


def sheet(hist, model: dict, d: dict, f: dict, results: dict) -> str:
    db, day = hist.db, f["day"]
    at = {(r, h): k for k, (r, h) in enumerate(zip(d["race"], d["horse"]))}
    i = at.get((f["race"], f["hid"]))
    logged = {h: (n, o, max(json.loads(px).values(), default=0.0), bet) for h, n, o, px, bet in
              db.execute(f"SELECT horse_id, horse, ours, prices, bet FROM {f['tab']} WHERE day=? AND race_id=?", (day, f["race"]))}
    sp = {norm(h): b for h, b in db.execute("SELECT horse, bsp FROM bspall WHERE substr(day, 1, 10)=? AND bsp > 1", (day,))} \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='bspall'").fetchone() else {}
    pos = {r.get("horse_id"): str(r.get("position") or "").strip() for r in (results.get(f["race"]) or {}).get("runners") or []}
    now = dict(zip(d["horse"][d["ids"] == d["ids"][i]], ownsp.apply(model, d)[d["ids"] == d["ids"][i]])) if i is not None else {}

    def end(h):
        p = pos.get(h)
        return "" if not pos else " · non-runner" if p is None or p.upper() == "NR" else " · WON" if p == "1" else f" · finished {p}" if p.isdigit() else f" · {p}"
    out = [f"WHY · {f['horse']} · {f['off']} {f['course']}, {date.fromisoformat(day):%A %d %B} · {len(logged)} runners",
           "", "THE RACE: our price · best main bookie · Betfair SP"]
    for h, (n, o, best, bet) in sorted(logged.items(), key=lambda x: x[1][1]):
        s = sp.get(norm(n))
        out.append(f"{'>' if h == f['hid'] else ' '} {n}: {o:.1f} · {best:g} · {f'{s:.1f}' if s else '-'}{end(h)}{' · OUR BET' if bet else ''}")
    out.append(f"  if they all had the same chance, each would be {len(logged):.1f}")
    if i is None:
        return "\n".join(out + ["", "Couldn't rebuild this race's figures, so no reasons."])
    mine, was = float(now[f["hid"]]), logged[f["hid"]][1]
    gone = len(now) != len(logged)
    out += ["", f"We said {was:.1f} when the list went out. Rebuilt now: {mine:.1f}" + (
        f" ({len(logged) - len(now)} came out, so it's a different race)" if gone else " (a different price: the reasons below are for this one)" if abs(mine / was - 1) > 0.1 else "")]
    rows = explain(model, d, i)

    def lines(sign):
        got = [r for r in rows if r[1] * sign > 0.01][:SHOW]
        return [f"  {k}. {name}" + (f": {_show(c, v)} (the others {_show(c, avg)})" if c else "") + f" · about {abs(np.exp(-s) - 1):.0%} {'shorter' if s > 0 else 'longer'}"
                for k, (name, s, c, v, avg) in enumerate(got, 1)] or ["  nothing much"]
    out += ["", "MADE OUR PRICE SHORTER", *lines(1), "", "MADE OUR PRICE LONGER", *lines(-1), "",
            "Each % is roughly what that one thing did by itself. They don't add up exactly."]
    return "\n".join(out)


def run(hist, hist_path: str, base, api_of, names: str, day: str | None = None) -> str:
    """api_of: called only if a race hasn't been run yet (the cards are needed)."""
    out, cache, results = [], {}, None
    for name in [n.strip() for n in names.split(",") if n.strip()]:
        f = find(hist.db, name, day)
        if not f:
            out.append(f"No horse called '{name}' on rule L's lists" + (f" on {day}" if day else "") + ". Check the spelling: part of the name will do.")
            continue
        if results is None:
            results = {}
            for _d, rc in hist.races():
                results[rc.get("race_id")] = rc
        k = (f["region"], f["day"], f["race"] in results)
        if k not in cache:
            print(f"  rebuilding {f['day']}'s figures ({f['region']})", flush=True)
            cache[k] = table(hist, hist_path, base, None if k[2] else api_of(), f, results)
        out.append(sheet(hist, ownlive.model(hist_path, base, f["region"]), cache[k], f, results))
    return ("\n\n" + "=" * 30 + "\n\n").join(out) if out else "Give a horse: --horse=\"Just An Artist\""
