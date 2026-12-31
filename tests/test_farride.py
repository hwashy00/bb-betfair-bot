import json
import sqlite3
import sys
import zlib
from collections import Counter
from types import SimpleNamespace

import numpy as np

from bbbot import farride as fr
from bbbot.__main__ import placed_label
from tests.test_nightintent import _made as _base


def test_home_is_his_main_yard_or_the_middle_of_his_rides():
    geo, who = {"Ayr": (55.0, -4.0), "Exeter": (51.0, -3.0)}, {"W": ("Williams", (51.4, -3.4))}
    at = Counter({("Ayr", "stable"): 60, ("Exeter", "stable"): 40, ("Ayr", "free"): 30, ("Exeter", "free"): 30, ("Ayr", "new"): 5, ("Exeter", "spread"): 200})
    h = fr.homes(at, Counter({("stable", "W"): 50, ("free", "W"): 8, ("new", "W"): 5, ("spread", "W"): 25}), who, geo)
    assert h["stable"] == (51.4, -3.4) and np.allclose(h["free"], (53.0, -3.5)) and "new" not in h and h["spread"] == (51.0, -3.0)      # 25 of 200 isn't his yard


def _y(seed, edge=0.0, n=120000):
    r = np.random.default_rng(seed)
    k = np.arange(n) // 10
    bsp, miles, one = np.exp(r.uniform(np.log(2.5), np.log(40), n)), r.uniform(0, 330, n), r.random(n) < 0.12
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Perth", "Kelso"], object)[k % 8], bsp=bsp, hcap_=r.random(n) < 0.6, one=one, miles_=miles,
                place_=r.integers(0, 150, n).astype(float), won=r.random(n) < 1 / bsp * np.where(one & (miles >= fr.HOURS5), 1 + edge, 1))


def _x(seed, up=0.0):
    x, r = _base(seed, one=up), np.random.default_rng(seed)
    x["miles_"] = np.where(r.random(len(x["one"])) < 0.6, 250.0, 60.0)
    x["miles_"] = np.where(x["one"], 250.0, x["miles_"])
    return x


def test_each_judged_by_itself():
    t = fr.report(_y(1, 0.3), _x(1)).split("VERDICT")[1]
    assert "at SP: HE MEANS IT" in t and "the night before: NOT SHOWN" in t
    t = fr.report(_y(2), _x(1, 0.15))
    assert "at SP: NOT SHOWN" in t and "the night before: REAL - next, 2026" in t and "nan" not in t and "7 hours plus" in t
    assert sum("HE MEANS IT" in fr.report(_y(s), {}) for s in range(10)) <= 1 and "TOO FEW TO JUDGE" in fr.report(_y(3, n=2000), {})


def test_the_label_in_the_daily_report():
    assert placed_label(809, 325, 372.7).startswith("OFF - fewer") and placed_label(929, 438, 479.6).startswith("OFF - fewer") and placed_label(100, 45, 46.1) == "on track" and placed_label(3, 0, 1.4) == "on track"
    assert placed_label(1000, 600, 500.0).startswith("OFF - more")


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    f, h = sqlite3.connect(tmp_path / "features.sqlite"), sqlite3.connect(tmp_path / "history.sqlite")
    f.execute("UPDATE features SET cls = 8")
    for k in range(120):                                                       # and two seasons before the prices start
        for y in (2023, 2024):
            for x in range(5):
                f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, won, cls) VALUES (?,?,?,'Ayr','H',1,5,?,8)", (f"o{y}_{k}", f"h{x}", f"{y}-11-{1 + k % 28:02d}", int(x == k % 5)))
    races, horses = f.execute("SELECT DISTINCT race_id, date, course FROM features").fetchall(), f.execute("SELECT race_id, horse_id FROM features").fetchall()
    f.commit()
    h.execute("CREATE TABLE IF NOT EXISTS geo (name TEXT PRIMARY KEY, lat REAL, lon REAL)")
    h.execute("CREATE TABLE IF NOT EXISTS cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    h.execute("INSERT OR REPLACE INTO geo VALUES ('Llancarfan', 51.42, -3.37)")
    for c in {x[2] for x in races}:
        h.execute("INSERT OR REPLACE INTO geo VALUES (?, 55.9, -3.0)", (fr._clean(c),))
    h.execute("INSERT INTO cards VALUES ('c','2024-01-01',?)", (zlib.compress(json.dumps(dict(runners=[dict(trainer_id="W", trainer="Williams", trainer_location="Llancarfan, Vale Of Glamorgan")])).encode()),))
    h.execute("DELETE FROM races2")
    h.execute("DELETE FROM runs")
    h.executemany("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,'',?,'Hurdle','GB')", races)
    h.executemany("INSERT INTO runs (race_id, horse_id, pos, nf, trainer_id, jockey_id) VALUES (?,?,3,0,?,?)", [(r, x, "W" if x == "h1" else "other", f"j{x}") for r, x in horses])
    h.commit()
    s = fr.signs(SimpleNamespace(db=h))
    assert 300 < s[("o2024_0", "h1")][1] < 320 and s[("o2024_0", "h2")][1] < 5                       # Glamorgan to Scotland; the others are at home
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--farride"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "ONE RIDE, FIVE HOURS FROM HOME" in t and "THE NIGHT BEFORE, 2025" in t and "GB 2025" in t and "prices, GB 2026" not in t and "at SP: TOO FEW TO JUDGE" in t and "the night before: " in t.split("VERDICT")[1] and t.rstrip().endswith("FINISHED"), t
