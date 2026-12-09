import numpy as np

from bbbot.miner import Data, mine, report, simulate_wins


def _synthetic(seed=3, races=6000, planted=1.6):
    """Races of 8 at fair prices; factor tokens are random, except horses with BOTH 'a=1' and 'b=1' win more."""
    rng = np.random.default_rng(seed)
    d = Data()
    days = ["2017-05-01", "2021-05-01", "2025-05-01"]
    for r in range(races):
        p = rng.dirichlet(np.ones(8) * 2)
        toks = [{"a": int(rng.random() < .3), "b": int(rng.random() < .3), "c": int(rng.integers(3)),
                 "d": int(rng.integers(4)), "e": int(rng.random() < .5), "f": int(rng.random() < .5),
                 "g": int(rng.random() < .5)} for _ in range(8)]
        boost = np.array([(planted if t["a"] and t["b"] else 1.0) * (2.2 if t["e"] and t["f"] and t["g"] else 1.0)
                          for t in toks])
        q = p * boost / (p * boost).sum()
        win = rng.choice(8, p=q)
        for h in range(8):
            d.add(toks[h], 1 / p[h], h == win, days[r % 3], r)
    return d


def test_miner_finds_planted_pair_and_luck_is_low():
    d = _synthetic()
    rules = {"min_period_n": 80, "min_n": 300, "period_ae": 1.03, "ae": 1.10, "z": 3.0,
             "neg_period_ae": 0.97, "neg_ae": 0.88, "neg_z": -3.0}
    res = mine(d, rules=rules, shuffles=2)
    labels = [{res["names"][t] for t in r["toks"]} for r in res["found"]["pos"]]
    assert {"a = 1", "b = 1"} in labels
    tri = [{res["names"][t] for t in r["toks"]} for r in res["found"]["tri"]]
    assert {"e = 1", "f = 1", "g = 1"} in tri
    assert max(res["luck"]) <= 3 and max(res["luck3"]) <= 3
    txt = report(res, rules=rules)
    assert "TOP PAIRS" in txt and "a = 1  +  b = 1" in txt and "TOP TRIPLES" in txt


def test_simulated_winner_one_per_race():
    rng = np.random.default_rng(1)
    race = np.repeat(np.arange(50), 6)
    p = np.tile(np.array([.4, .2, .15, .1, .1, .05]), 50)
    w = simulate_wins(p, race, rng)
    assert w.reshape(50, 6).sum(1).tolist() == [1.0] * 50


def test_collect_and_run_on_small_history(tmp_path):
    import json
    import random

    from bbbot.factors import build_index
    from bbbot.history import History
    from bbbot.miner import collect, run
    from tests.test_factors import _race

    rng = random.Random(1)
    h = History(str(tmp_path / "h.sqlite"))
    horses = [f"h{i}" for i in range(8)]
    for i, day in enumerate([f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in (3, 17)]):
        rc = _race(i, day, horses, rng)
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], day, json.dumps(rc)))
    h.db.commit()
    build_index(h)
    d = collect(h)
    assert len(d.per) == 24 * 5 and set(d.per) == {2}
    assert any(n.startswith("race: class = Class 4") for n in d.names)
    assert "race: course = Newbury" in d.names and "race: trip = ≤2m1" in d.names
    txt = run(h, tmp_path, shuffles=1)
    assert "ANGLE MINER" in txt and (tmp_path / "miner_angles.json").exists()


def test_probation_angles_gate_and_report(tmp_path):
    import json

    from bbbot.history import History
    from bbbot import probation

    (tmp_path / "miner_angles.json").write_text(json.dumps(
        {"date": "2026-12-08", "luck": [10, 12], "found": 12, "angles": [{"tokens": ["a = 1"]}]}))
    angles, why = probation.load_angles(tmp_path)
    assert angles == [] and "nothing to test" in why
    (tmp_path / "miner_angles.json").write_text(json.dumps(
        {"date": "2026-12-08", "luck": [3, 5], "found": 60, "angles": [{"tokens": ["a = 1", "price = 3-5"]}]}))
    angles, _ = probation.load_angles(tmp_path)
    assert angles == [["a = 1", "price = 3-5"]]
    h = History(str(tmp_path / "h.sqlite"))
    assert "nothing logged" in probation.report(h)
    probation.log(h, [{"race_id": "r1", "horse_id": "h1", "horse": "X", "race": "Ascot 14:00",
                       "angle": "a = 1 + price = 3-5", "price": 4.5}], "2026-12-09")
    assert "none settled" in probation.report(h)
    assert "1 horses match" in probation.text([{"race": "Ascot", "horse": "X", "price": 4.5, "angle": "a"}], "tomorrow", "m")


def test_old_seasons_use_real_bsp_when_downloaded(tmp_path):
    import json
    import random

    from bbbot import factors
    from bbbot.factors import build_index, target_rows
    from bbbot.history import History
    from tests.test_factors import _race

    rng = random.Random(2)
    h = History(str(tmp_path / "h.sqlite"))
    horses = [f"h{i}" for i in range(8)]
    for i, day in enumerate([f"2019-{m:02d}-10" for m in range(1, 7)]):
        rc = _race(i, day, horses, rng)
        for rn in rc["runners"]:
            rn["sp_dec"] = rn["bsp"]
            rn["bsp"] = None
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], day, json.dumps(rc)))
    h.db.commit()
    build_index(h)
    rows = list(target_rows(h, era=("2016-01-01", "2023-12-31"), with_row=True))
    assert rows and factors.ERA_COVER["real"] == 0
    from bbbot import bfhist
    bfhist._ensure(h.db)
    r0 = rows[0][6]
    h.db.execute("INSERT INTO bfhist (market_id, sel, day, venue, name, bsp, won) VALUES ('m',1,?,?,?,7.7,0)",
                 (r0["date"], r0["course"], r0["horse"]))
    h.db.execute("INSERT INTO bfhist (market_id, sel, day, venue, name, bsp, won) VALUES ('m',2,?,?,'zz','NaN',0)",
                 (r0["date"], r0["course"]))  # Betfair's "NaN" BSP must be ignored, not crash
    h.db.commit()
    rows = list(target_rows(h, era=("2016-01-01", "2023-12-31"), with_row=True))
    assert factors.ERA_COVER["real"] >= 1  # (test names h0..h7 all normalise alike)
    assert any(b == 7.7 for _f, b, *_ in rows)


def test_class3_only_filter():
    from bbbot.miner import _is_c3
    assert _is_c3({"hcap": 1, "region": "GB", "cls": "Class 3"})
    assert not _is_c3({"hcap": 0, "region": "GB", "cls": "Class 3"})
    assert not _is_c3({"hcap": 1, "region": "GB", "cls": "Class 4"})
    assert not _is_c3({"hcap": 1, "region": "IRE", "cls": "Class 3"})
