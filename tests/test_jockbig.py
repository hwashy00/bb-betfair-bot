import json
import sqlite3
import sys
import zlib
from types import SimpleNamespace

import numpy as np

from bbbot import jockbig as jb
from tests.test_jockup import _made as _base


def _made(seed, up=0.0):
    x = _base(seed, up)
    return x | dict(bigname=x["quiet"])


def test_cards_must_be_worth_something_before_2026_is_opened():
    x = _made(1, 0.5)
    t = jb.report(x, x, 20000, 500, 2025)
    assert "VERDICT (written down before running): REAL, AND A BET - next, 2026, once" in t and "yes, they show" in t and "nan" not in t and "1 in 20" in t
    assert "CAN'T TELL" in jb.report(x, x, 20000, 20, 2025) and "NO, they look written over" in jb.report(x, x, 20000, 20, 2025)
    t = jb.report(x, x, 20000, 500, 2026)
    assert t.endswith("REAL, AND A BET") and "still shut" not in t
    assert sum("REAL" in jb.report(z, z, 20000, 500, 2025).split("VERDICT")[1] for z in map(_made, range(12))) <= 1
    z = {k: v[:500] for k, v in x.items()}
    assert "TOO FEW TO JUDGE" in jb.report(z, z, 20000, 500, 2025)


def test_saving_tonights_jockeys():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, jockey_id TEXT)")
    assert "none yet" in jb.changes(db)
    race = lambda js, **k: dict(race_id="r1", region="GB", type="Hurdle", runners=[dict(horse_id=f"h{i}", jockey_id=j) for i, j in enumerate(js)]) | k  # noqa: E731
    assert jb.save(db, [race(["a", "b", None]), race(["z"], race_id="flat", type="Flat")], "2027-01-01") == 2
    assert jb.save(db, [race(["x", "b", "c"])], "2027-01-01") == 1 and "none of those" in jb.changes(db)      # the first time stands
    db.executemany("INSERT INTO runs VALUES ('r1',?,?)", [("h0", "x"), ("h1", "b"), ("h2", "c")])
    assert "1 of 3 changed by the off (33.3%) over 1 days" in jb.changes(db)


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from bbbot import steam
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    f, h = sqlite3.connect(tmp_path / "features.sqlite"), sqlite3.connect(tmp_path / "history.sqlite")
    f.execute("UPDATE features SET cls = 8")
    races, horses = f.execute("SELECT DISTINCT race_id, date, course FROM features").fetchall(), f.execute("SELECT race_id, horse_id FROM features").fetchall()
    f.commit()
    h.execute("CREATE TABLE IF NOT EXISTS cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    h.execute("DELETE FROM races2")
    h.execute("DELETE FROM runs")
    h.executemany("INSERT INTO races2 (race_id, date, off, course, type, region) VALUES (?,?,'',?,'Hurdle','GB')", races)
    h.executemany("INSERT INTO runs (race_id, horse_id, pos, nf, trainer_id, jockey_id) VALUES (?,?,3,0,'T',?)", [(r, x, f"j{x}") for r, x in horses])
    for r, d, _c in races:
        h.execute("INSERT INTO cards VALUES (?,?,?)", (r, d, zlib.compress(json.dumps(dict(runners=[dict(horse_id=x, jockey_id="other" if x == "h1" else f"j{x}") for q, x in horses if q == r])).encode())))
    h.commit()
    n, off = jb.differ(h, jb.named(h, 2025), 2025)
    assert n and 0 < off < n
    s = jb.signs(SimpleNamespace(db=h), 2025, jb.named(h, 2025))
    assert any(k[0] for (_r, x), k in s.items() if x == "h1") and not any(k[0] for (_r, x), k in s.items() if x == "h2")      # today's from the card, last time's from who rode
    go = lambda: (m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"))), capsys.readouterr().out)[1]  # noqa: E731
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--jockbig"])
    t = go()
    assert "A SWITCH TO A TOP 20 JOCKEY" in t and "prices, GB 2025" in t and "prices, GB 2026" not in t and "yes, they show" in t and "TOO FEW TO JUDGE" in t and t.rstrip().endswith("FINISHED"), t
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in go() and "DOES NOT COUNT" in go()
    assert np.isfinite(off)


def test_the_evening_save_never_stops_the_list(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from bbbot import ownlive
    monkeypatch.setattr(ownlive, "cards", lambda _a, d: [dict(race_id="r", region="GB", type="Chase", runners=[dict(horse_id="h", jockey_id="j")])])
    monkeypatch.setattr(sys, "argv", ["bbbot", "ownlive", "--jockeys", "--day=2027-01-01"])
    cfg = SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), racingapi_user="", racingapi_pass="", telegram_token="", telegram_chat_id="")
    m.cmd_ownlive(cfg)
    assert "1 jockeys saved for 2027-01-01" in capsys.readouterr().out
    monkeypatch.setattr(jb, "save", lambda *_a: 1 / 0)
    monkeypatch.setattr(sys, "argv", ["bbbot", "ownlive", "--tonight", "--preview", "--day=2027-01-01"])
    m.cmd_ownlive(cfg)
    t = capsys.readouterr().out
    assert "jockeys not saved" in t and "RULE L" in t and "FINISHED" in t, t
