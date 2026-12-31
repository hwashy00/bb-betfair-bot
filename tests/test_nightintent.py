import json
import sqlite3
import sys
import zlib
from types import SimpleNamespace

import numpy as np

from bbbot import nightintent as ni


def _made(seed, **up):
    r, n = np.random.default_rng(seed), 9000
    k = np.arange(n) // 9
    took = np.exp(r.uniform(np.log(3), np.log(20), n))
    s = dict(far=r.random(n) < 0.25)
    s["far1"], s["small"], s["one"] = s["far"] & (r.random(n) < 0.5), s["far"] & (r.random(n) < 0.35), r.random(n) < 0.2
    s["onerare"] = s["one"] & (r.random(n) < 0.6)
    s["onefar"] = r.random(n) < 0.12
    w = -0.13 - 0.03 * np.log(took) + r.normal(0, 0.35, n) + sum(np.where(s[c], v, 0) for c, v in up.items())
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Perth", "Kelso"], object)[k % 8], day=np.full(n, "2025-11-01", object), took=took, paid=took,
                bsp=took / (1 + np.maximum(w, -0.8)), won=r.random(n) < 1 / took, cut=np.zeros(n), lost=np.zeros(n, bool), home=np.ones(n, bool), rider=np.ones(n, bool), patch=np.ones(n, bool), **s)


def test_real_and_a_bet_are_two_things():
    say = lambda **up: ni.report(_made(1, **up)).split("VERDICT")[1]  # noqa: E731
    t = say(one=0.1)
    assert "his only ride: REAL, but not a bet by itself" in t and "any yard, 110+ miles: NOT SHOWN" in t
    assert "a small yard, 110+ miles: REAL, AND A BET" in say(small=0.5)
    assert sum(ni.report(_made(s)).count(": REAL") for s in range(12)) <= 4
    x = _made(2)
    t = ni.report({k: v[:900] for k, v in x.items()})
    assert "TOO FEW TO JUDGE" in t and "nan" not in t


def test_a_jockeys_patch():
    geo = {"Ayr": (55.0, -4.0), "Exeter": (51.0, -3.0)}
    p = ni.patches(ni.Counter({("Ayr", "north"): 30, ("Exeter", "north"): 10, ("Ayr", "new"): 19, ("Nowhere", "lost"): 50}), geo)
    assert set(p) == {"north"} and np.allclose(p["north"], (54.0, -3.75))


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    f, h = sqlite3.connect(tmp_path / "features.sqlite"), sqlite3.connect(tmp_path / "history.sqlite")
    f.execute("UPDATE features SET cls = 8")
    races = f.execute("SELECT DISTINCT race_id, date, course FROM features").fetchall()
    horses = f.execute("SELECT race_id, horse_id FROM features").fetchall()
    f.commit()
    h.execute("CREATE TABLE IF NOT EXISTS geo (name TEXT PRIMARY KEY, lat REAL, lon REAL)")
    h.execute("CREATE TABLE IF NOT EXISTS cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    h.execute("INSERT OR REPLACE INTO geo VALUES ('Ditcheat', 51.1, -2.5)")
    for c in {x[2] for x in races}:
        h.execute("INSERT OR REPLACE INTO geo VALUES (?, 55.46, -4.6)", (ni._clean(c),))
    h.execute("INSERT INTO cards VALUES ('c','2024-01-01',?)", (zlib.compress(json.dumps(dict(runners=[dict(trainer_id="far", trainer="Far", trainer_location="Ditcheat, Somerset")])).encode()),))
    h.execute("DELETE FROM races2")
    h.execute("DELETE FROM runs")
    h.executemany("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,'',?,'Hurdle','GB')", races)
    h.executemany("INSERT INTO runs (race_id, horse_id, pos, nf, trainer_id, jockey_id) VALUES (?,?,3,0,?,?)", [(r, x, "far" if x == "h1" else "other", f"j{x}") for r, x in horses])
    h.commit()
    seen, real = [], ni.read
    monkeypatch.setattr(ni, "read", lambda p, b, year, **k: seen.append(year) or real(p, b, year, **k))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--nightintent"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert seen == [2025] and "INTENT AT THE NIGHT-BEFORE PRICE" in t and "EVERY HORSE: " in t and t.count("NOT SHOWN") + t.count("TOO FEW TO JUDGE") + t.count(": REAL") == 6 and t.rstrip().endswith("FINISHED"), t
    far = int(t.split("TRAINER: any yard, 110+ miles\n  with it: ")[1].split(" horses")[0])
    assert far * 5 == int(t.split("EVERY HORSE: ")[1].split(" horses")[0])                                          # one of the five in every race
