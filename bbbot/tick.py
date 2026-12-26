"""Harry 26 Dec: 'yeah test it' - the ✅ on Rule L's evening lists.

A second opinion on each bet: the bookies' price, Rule L's price and the patterns from patterns.py mixed into one guess at SP. ✅ = the best main bookie
is 10%+ over that guess too. In Irish handicaps in 2025 those shortened 66% of the time (worth +31%), the rest 49% (+7%), but that was one split on one
year, only to look at. So it is ONLY A MARK: Rule L's bets don't change. Judged once, after 100 bets: do the ticked ones beat the others against SP?

The mix is learnt once on GB handicaps 2025-26 (ownlive --learntick) and never refitted. Until that's been run the lists go out without ticks."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import backed, nhlive, ownlive, patterns

MODEL = "value_model_tick.json"      # deploy/update.sh leaves value_model*.json alone


def learn(hist_path: str, base) -> str:
    f = Path(base) / MODEL
    if f.exists():
        return "Already learnt, and it stays as it is."
    b, T, ours = patterns.gather(hist_path, base, "GB", (2025, 2026), ownlive.quick(hist_path))
    if not b or len(b["bsp"]) < 200:
        return "Not enough GB handicaps with night-before prices to learn from."
    _txt, U, D = patterns.pairs(b, T)
    R = patterns.full(T, U + D)
    m = backed.learn(R, patterns._with_gap(b, ours), list(R)) | {"pairs": [[p[3], p[4]] for p in U + D]}
    f.write_text(json.dumps(m))
    return f"LEARNT from {len(b['bsp'])} GB handicappers, {len(m['pairs'])} pairs. Ticks start with the next list."


def saved(base) -> dict | None:
    f = Path(base) / MODEL
    return json.loads(f.read_text()) if f.exists() else None


def mixed(m: dict, d: dict, ours: dict, cards: list[dict], api, figs: dict, day: str) -> tuple[dict, float]:
    """({(race, horse_id): the mixed guess at SP}, share of the bookies' first prices found). d: ownlive.figures for these races; whole races only."""
    b, _why, had = nhlive.board(cards, api)
    keys = list(zip(b["race"], b["horse"]))
    if not keys:
        return {}, had
    at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
    ix = np.array([at.get(k, -1) for k in keys], int)
    X = np.where((ix >= 0)[:, None], d["X"][np.maximum(ix, 0)], np.nan) if at else np.full((len(ix), len(patterns.NAMES)), np.nan)
    place = ownlive.clocks([(day, r, h, c) for (r, h), c in zip(keys, b["course"])], figs)
    rank = np.array([place[(day, *k)] for k in keys])
    T = patterns.things(X, np.unique(b["race"].astype(str), return_inverse=True)[1], b["fair"], b["X"], rank)
    R = patterns.full(T, [(0, 0, 0, i, j) for i, j in m["pairs"]])
    sp = backed.guess_sp(m, R, patterns._with_gap(b, np.array([ours.get(k, np.nan) for k in keys], float)))
    return {k: float(p) for k, p in zip(keys, sp)}, had


def save(db, tab: str, rows: list[dict]) -> None:
    """The ticks of races logged this minute, so tick and price always belong to the same moment."""
    db.execute("CREATE TABLE IF NOT EXISTS owntick (tab TEXT, day TEXT, race_id TEXT, horse_id TEXT, mixed REAL, tick INTEGER, PRIMARY KEY (tab, day, race_id, horse_id))")
    db.executemany("INSERT OR IGNORE INTO owntick VALUES (?,?,?,?,?,?)",
                   [(tab, r["day"], r["race"], r["hid"], r["mixed"], int(r["tick"])) for r in rows if r.get("mixed")])
    db.commit()


def score(hist, region: str) -> str:
    if not hist.db.execute("SELECT 1 FROM sqlite_master WHERE name='owntick'").fetchone():
        return ""
    got = {(d, r, h): t for d, r, h, t in hist.db.execute("SELECT day, race_id, horse_id, tick FROM owntick WHERE tab=?", (ownlive.TAB[region],))}
    if not got:
        return ""
    yes = {k for k, t in got.items() if t}
    return "\n" + "\n".join(ownlive.score(hist, region, only=ks, label=lab) for lab, ks in (("  ✅ the mixed price agrees", yes), ("  it doesn't", set(got) - yes)))
