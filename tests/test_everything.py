import json
import sqlite3
import zlib

import numpy as np

from bbbot import everything as ev
from bbbot import shorten
from bbbot.factors import SCHEMA


def test_search_keeps_the_real_pair_and_shows_flukes_fading():
    rng = np.random.default_rng(4)
    n = 12000
    held = np.arange(n) % 2 == 0
    F = {f"noise {k}": rng.random(n) < 0.3 for k in range(40)}
    F["last run: led"] = rng.random(n) < 0.1
    w = rng.normal(-0.09, 0.35, n)
    real = F["noise 1"] & F["noise 2"]
    w[real] += 0.25  # only the two together
    r = np.clip(1 / (1 + w), 0.3, 3)
    t = ev.search(F, w, w, r, held, list(F), {"trainer": 1.0})
    pairs = t.split("BEST 15 PAIRS:")[1]
    assert pairs.strip().splitlines()[0].strip() == "noise 1 + noise 2"
    good = t.split("WORTH MORE THAN IT COST ON BOTH:")[1]
    assert good.strip().splitlines()[0].strip() == "noise 1 + noise 2"
    assert "HOW MUCH SURVIVED" in t and "last run: led" in t.split("ONE TO WATCH")[1].split("BEST 15 PAIRS")[0]


def test_extras_reads_cards_and_only_earlier_runs(tmp_path):
    hp = tmp_path / "history.sqlite"
    db = sqlite3.connect(hp)
    for sc in SCHEMA:
        db.execute(sc)
    db.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    card = {"runners": [{"horse_id": "h1", "trainer": "T A", "jockey": "J B(5)", "wind_surgery_run": "1", "spotlight": "Well handicapped",
                         "prev_trainers": [{"trainer": "Old", "change_date": "2025-10-01"}], "trainer_14_days": {"percent": "30"}},
                        {"horse_id": "h2", "trainer": "T A", "jockey": "J C"}]}
    db.execute("INSERT INTO cards VALUES ('r2','2025-11-01',?)", (zlib.compress(json.dumps(card).encode()),))
    for rid, day in (("r1", "2025-10-01"), ("r2", "2025-11-01"), ("r3", "2025-12-01")):
        db.execute("INSERT INTO races2 (race_id, date, type) VALUES (?,?,'Hurdle')", (rid, day))
    for rid, j, btn, trav, sp in (("r1", "ja", 2.0, 1, 20.0), ("r2", "jb", 0.0, 0, 5.0), ("r3", "jb", 30.0, 0, 5.0)):
        db.execute("INSERT INTO runs (race_id, horse_id, horse, jockey_id, btn, trav, sp, claim) VALUES (?,'h1','H1',?,?,?,?,5)", (rid, j, btn, trav, sp))
    db.commit()
    d = {"bsp": np.array([5.0, 5.0]), "race_id": np.array(["r2", "r2"], object), "horse_id": np.array(["h1", "h2"], object),
         "date": np.array(["2025-11-01"] * 2, object), "course": np.array(["Ayr"] * 2, object), "ex10": np.array([6.0, 6.0])}
    F, cover = ev.extras(str(hp), d)
    on = {k for k, m in F.items() if m[0]}
    assert {"wind op since last run", "new trainer in the last 90 days", "trainer runs 2+ in the race", "last run: travelled well",
            "different jockey from last time", "beaten less than 3L last time", "half its last SP or shorter", "jockey claims 5lb+",
            "trainer 25%+ winners last 14 days (card)", "Saturday"} <= on
    assert "beaten 20L+ last time" not in on and "same jockey as last time" not in on and not F["wind op since last run"][1]
    assert cover["trainer"] == 1.0


def test_run_end_to_end_on_cached_prices(tmp_path, monkeypatch):
    n = 400
    from tests.test_shorten import _hunt_data
    d = _hunt_data(n, True)
    d.update(race_id=np.array([f"r{i}" for i in range(n)], object), horse_id=np.array([f"h{i}" for i in range(n)], object),
             horse=np.array([f"H{i}" for i in range(n)], object), date=np.full(n, "2025-06-01", object),
             shape=np.array(["sharp-flat", "galloping-flat"] * (n // 2), object))
    db = sqlite3.connect(tmp_path / "history.sqlite")
    for sc in SCHEMA:
        db.execute(sc)
    db.commit()
    monkeypatch.setattr(shorten, "load_at", lambda *a: d)
    t = ev.run(str(tmp_path / "history.sqlite"), tmp_path)
    assert "*** GALLOPING TRACKS ONLY ***" in t and "n200 " in t.split("EVERY HORSE")[1]
    assert "*** SHARP TRACKS ONLY ***" in ev.run(str(tmp_path / "history.sqlite"), tmp_path, "sharp")
