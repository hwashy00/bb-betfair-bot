import sqlite3

import numpy as np

from bbbot import ownsp as o
from bbbot.factors import SCHEMA
from bbbot.featuretable import COLS


def _files(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for s in SCHEMA:
        h.execute(s)
    return f, h


def test_table_only_knows_what_was_known_before_the_race(tmp_path):
    f, h = _files(tmp_path)
    for rid, d, reg in (("a", "2024-10-01", "GB"), ("b", "2024-11-01", "GB"), ("c", "2024-12-01", "GB"), ("ire", "2024-12-02", "IRE"), ("lock", "2026-01-02", "GB")):
        h.execute("INSERT INTO races2 (race_id, date, off, type, region) VALUES (?,?,?,'Hurdle',?)", (rid, d, d, reg))
        n = "abc".find(rid) + 1
        h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, sp, rpr, rating, trainer_id, jockey_id) VALUES (?,'h',?,0,?,?,?,100,'T',?)",
                  (rid, 1 if rid == "c" else 4, 6.0 * n, 10.0 * n, 90 + 10 * n, "J2" if rid == "c" else "J1"))
        f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, rating) VALUES (?,'h',?,'Ayr','H',1,8,100)", (rid, d))
    f.commit()
    h.commit()
    d = o.table(str(tmp_path / "history.sqlite"), tmp_path)
    assert list(d["race"]) == ["a", "b", "c"]
    m = {c: d["X"][:, len(o.BASE) + 1 + k] for k, c in enumerate(o.MORE)}
    assert np.isnan(m["last SP"][0]) and np.allclose(np.exp(m["last SP"][1:]), [10, 20])      # never today's own SP
    assert np.allclose(m["last RPR v mark"][1:], [0, 10]) and np.allclose(m["beaten last time"][1:], [6, 12])
    assert np.isclose(m["trainer win rate"][2], o.Rate().get() * 30 / (30 + 1.998), atol=1e-4)  # two losers so far; today's win not in yet


def _world(seed=1, races=1500, know=0.9):
    """SP follows a horse's figures (which we can see); the bookies' night-before price is noisier than ours when know is high."""
    r = np.random.default_rng(seed)
    n = races * 8
    ids = np.repeat(np.arange(races), 8)
    X = np.full((n, len(o.BASE) + 1 + len(o.MORE)), np.nan, np.float32)
    a, b = r.normal(size=n), r.normal(size=n)
    X[:, o.BASE.index("rating")], X[:, len(o.BASE) + 1] = a, b
    hidden = r.normal(size=n)
    q = o.share(0.7 * know * (a - b) + (1 - know) * 1.5 * hidden, ids)
    yr = np.repeat(np.where(np.arange(races) < races * 0.6, 2020, np.where(np.arange(races) < races * 0.75, 2024, 2025)), 8)
    return dict(X=X, ids=ids, year=yr, bsp=1 / q, race=ids.astype(str).astype(object), horse=np.arange(n).astype(str).astype(object),
                course=np.array(["Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham"], object)[ids % 6]), r


def _night(d, r, noise):
    m = d["year"] == 2025
    q = o.share(np.log(1 / d["bsp"][m]) + r.normal(0, noise, m.sum()), np.unique(d["ids"][m], return_inverse=True)[1])
    p = np.maximum(1.05, 1 / (q * 1.1))
    return dict(race=d["race"][m], course=d["course"][m], bsp=d["bsp"][m], won=r.random(m.sum()) < 1 / d["bsp"][m], best=p, avg=p, fair=1 / q,
                now=[{"A": x, "B": x, "C": x} for x in p]), m


def test_price_is_level_and_passes_only_when_we_know_more_than_the_bookies():
    d, r = _world()
    sp, top = o.price_all(d, 150)
    b, m = _night(d, r, 0.35)            # sloppy bookies, and our figures explain SP
    t = o.report(b, sp[m], {}, top)
    assert "PASSED ·" in t and "rating" in " ".join(top)
    k = (sp[m] > 4) & (sp[m] < 20)
    assert abs(np.mean(sp[m][k] / b["bsp"][k]) - 1) < 0.06
    d2, r2 = _world(2, know=0.1)         # our figures explain next to nothing and the bookies are sharp
    sp2, top2 = o.price_all(d2, 60)
    b2, m2 = _night(d2, r2, 0.05)
    assert "PASSED ·" not in o.report(b2, sp2[m2], {}, top2)


def test_2026_opens_once(tmp_path, monkeypatch):
    hp = str(tmp_path / "history.sqlite")
    seen = []
    monkeypatch.setattr(o, "table", lambda h, b, last: seen.append(last) or dict(race=[], horse=[]))
    monkeypatch.setattr(o, "price_all", lambda d: ([], []))
    monkeypatch.setattr(o.bspguess, "load", lambda h, b: (dict(race=[], horse=[]), {}))
    monkeypatch.setattr(o, "report", lambda *a: "learnt 2016-23, tried on 2025 against x")
    assert "2026" not in o.run(hp, tmp_path) and seen == ["2026-01-01"]   # locked: nothing recorded
    monkeypatch.setattr(o.steam, "FINAL", True)
    t = o.run(hp, tmp_path)
    assert "opened for the first time" in t and "FINAL CHECK on 2026 against" in t and seen[-1] == "2027-01-01"
    assert "DOES NOT COUNT" in o.run(hp, tmp_path)
