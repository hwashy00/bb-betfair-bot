import json
import sqlite3

import numpy as np

from bbbot import bspguess, ownlive, season, seasoncheck as sc
from tests.test_bigprices import _world


def test_the_season():
    assert all(season.on(d) for d in ("2025-09-25", "2025-12-27", "2026-01-01", "2026-04-30", "2026-04-30T14:00:00+00:00"))
    assert not any(season.on(d) for d in ("2026-05-01", "2026-07-15", "2026-09-24"))


def test_tests_leave_the_summer_out(tmp_path, monkeypatch):
    _world(tmp_path, 19.0)
    p = str(tmp_path / "history.sqlite")
    db = sqlite3.connect(p)
    days = dict(db.execute("SELECT race_id, date FROM races2"))
    seen = lambda **k: {days[r][:10] for r in bspguess.load(p, tmp_path, 2025, **k)[0]["race"]}  # noqa: E731
    everything = seen()
    assert any(not season.on(d) for d in everything)
    monkeypatch.delenv("BB_ALLYEAR")
    assert seen() == {d for d in everything if season.on(d)} and seen(summer=True) == everything


def test_ten_a_day_and_the_look_back():
    n = 60
    x = dict(race=np.arange(n).astype(str).astype(object), course=np.array(["Ayr", "Taunton"] * 30, object), best=np.full(n, 10.0), bsp=np.full(n, 8.0), won=np.zeros(n, bool),
             over=np.linspace(1.3, 2.5, n), day=np.array(["2025-11-01"] * 45 + ["2025-07-01"] * 15, object), region=np.array(["GB"] * n, object))
    top = sc.topped(x)
    assert top.sum() == 20 and set(np.flatnonzero(top)) == set(range(35, 45)) | set(range(50, 60))
    t = sc.report(x, "2025-11-02")
    assert "2025 season: worth v SP +25.0%" in t and "the ones left out: worth v SP +25.0%" in t and "most 45" in t


def test_one_message_with_ten_at_most():
    db = sqlite3.connect(":memory:")
    assert "0 bets from 0 GB and 0 Irish" in ownlive.tonight(db, "2026-12-28")
    for t in ("ownlive", "ownlive_ire"):
        db.execute(ownlive.TABLE.replace("ownlive", t))
    db.execute("CREATE TABLE owntick (tab TEXT, day TEXT, race_id TEXT, horse_id TEXT, mixed REAL, tick INTEGER)")
    put = lambda t, k, ours, best, bet=1: db.execute(f"INSERT INTO {t} VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (  # noqa: E731
        "2026-12-28", f"r{k}", f"h{k}", f"Horse{k}", "Ayr", f"13:{k:02d}", ours, best, "Coral", json.dumps({"Coral": best, "Betfred": ours, "Bet365": 34.0}), bet, ""))
    for k in range(9):
        put("ownlive", k, 5.0, 7.0 + k / 10)
    for k in range(10, 13):
        put("ownlive_ire", k, 5.0, 12.0)
    put("ownlive", 20, 5.0, 5.1, bet=0)
    db.execute("INSERT INTO owntick VALUES ('ownlive_ire', '2026-12-28', 'r10', 'h10', 5, 1)")
    assert ownlive.tonight(db, "2026-12-28").count("we say") == 12 and "here are" not in ownlive.tonight(db, "2026-12-28")      # no limit unless one is asked for
    t = ownlive.tonight(db, "2026-12-28", 10)
    assert "12 bets from 10 GB and 3 Irish handicaps - here are the 10" in t and t.count("we say") == 10 and "The other 2 are saved" in t
    assert "Horse0\n" not in t and "Horse1\n" not in t and "Horse2\n" in t and "Horse10 ⭐ \u2705" in t and "Horse20" not in t     # the two smallest gaps go
    assert "Coral 12" in t and "Betfred" not in t and "Bet365" not in t                                                       # only prices that are bets
    assert t.index("Horse2\n") < t.index("Horse10") and "here are" not in ownlive.tonight(db, "2026-12-28", 20)
    sent = []
    ownlive.post(t, sent.append)
    assert len(sent) == 1
