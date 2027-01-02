import random
import sqlite3
import sys
from types import SimpleNamespace

from bbbot import dartsbf, dartsmc, dartsstat
from bbbot import dartsmodus as M


def _db(path=":memory:"):
    db, r = sqlite3.connect(path), random.Random(1)
    for m in (dartsbf, dartsmc, dartsstat):
        m.ensure(db)
    k = 0

    def add(day, hhmm, a, b, n_day=None):
        nonlocal k
        k += 1
        w = r.random() < 0.5
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,?)", (f"1.{k}", str(k), "MATCH_ODDS", day, f"{day}T{hhmm}+00:00", f"{day}T{hhmm}+00:00", f"{a} v {b}", "Match Odds", "GB", 0))
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,?)", (f"2.{k}", str(k), "MOST_180S", day, "", "", f"{a} v {b}", "Most 180s", "GB", 0))
        for s, (p, won) in enumerate(((a, w), (b, not w))):
            db.execute("INSERT INTO dbf_run VALUES (?,?,?,?,?,?,?,?,?,?,?)", (f"1.{k}", s, p, 0, int(won), 2.0, f"{day}T{int(hhmm[:2]) - 3:02d}:00+00:00", None, 1.95, "", 12))
    group = ["Ann Ash", "Bob Bell", "Cat Cole", "Dan Dent"]
    for y in (2023, 2024, 2026):
        for d in range(1, 29):
            slot = 0
            for _round in (1, 2):
                for i in range(4):
                    for j in range(i):
                        add(f"{y}-10-{d:02d}", f"{9 + slot // 3:02d}:{slot % 3 * 20:02d}", group[i], group[j])
                        slot += 1
            if d == 1:
                add(f"{y}-10-{d:02d}", "20:00", "Luke Littler", "Ryan Searle")                       # one match in the day: not MODUS
                add(f"{y}-10-{d:02d}", "22:00", group[0], group[1])
                db.execute("INSERT INTO st_match (match_id, day, home, away) VALUES (?,?,?,?)", (y, f"{y}-10-20", "Cat Cole", "Dan Dent"))       # a real event that day, so not MODUS
    db.execute("INSERT INTO mc_match (day, tournament, round, p1, p2, p1_name, p2_name) VALUES ('2024-10-01', 'MODUS Super Series', '', 'x', 'y', 'Luke Littler', 'Ryan Searle')")
    db.commit()
    return db


def test_picks_out_modus():
    ms = M.find(_db())
    n = {y: sum(m["day"].startswith(y) for m in ms) for y in ("2023", "2024", "2026")}
    assert n["2023"] == n["2026"] == 28 * 12 + 1 - 6 and n["2024"] == n["2023"] + 1            # 3 days round the Statorium match lose that pair twice; the one Mastercaller names goes in
    first = [m for m in ms if m["session"] == "2023-10-02"]
    assert first[0]["before"] == [0, 0] and first[-1]["before"] == [5, 5] and sum(m["met"] for m in first) == 6
    assert M.session("2024-10-02T01:10+01:00", "2024-10-02") == "2024-10-01" and M.is_modus("Modus Super Series 9") and not M.is_modus("PDC Super Series 2")


def test_2026_isnt_opened(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    db = _db(tmp_path / "darts.sqlite")
    monkeypatch.setattr(sys, "argv", ["bbbot", "dartsmodus"])
    go = lambda: m.cmd_dartsmodus(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"))) or capsys.readouterr().out  # noqa: E731
    a = go()
    assert "2026: 331 of 338" in a and "most 180s" in a and "A NORMAL DAY: 12 matches, 4 players, 6 each" in a and "3.3 hours · 12 changes" in a and a.rstrip().endswith("FINISHED") and "nan" not in a, a
    db.execute("UPDATE dbf_run SET won = 1 - won WHERE market_id IN (SELECT market_id FROM dbf WHERE day LIKE '2026%')")
    db.commit()
    assert go() == a
