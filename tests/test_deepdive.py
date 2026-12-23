import json
import sqlite3
import zlib

from bbbot import deepdive as dd
from bbbot.factors import SCHEMA
from bbbot.featuretable import COLS


def _build(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for sc in SCHEMA:
        h.execute(sc)
    h.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, day TEXT, raw TEXT)")
    h.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    for rid, day, crs in (("p", "2025-04-01", "Kelso"), ("q", "2025-04-20", "Newton Abbot"), ("a", "2025-06-01", "Newton Abbot"),
                          ("n", "2025-07-01", "Kelso"), ("z", "2026-06-01", "Newton Abbot")):
        off = f"{day}T14:00:00+01:00"
        h.execute("INSERT INTO races2 (race_id, date, off, course, type, hcap, going, dist, cls, field) VALUES (?,?,?,?,'Hurdle',1,'Good',17,'Class 5',3)",
                  (rid, day, off, crs))
        rn = []
        for k in range(3):
            pos = [1, 2, None][k]
            h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, ovr, rating, style, trainer_id, jockey_id) VALUES (?,?,?,?,?,?,?,?,?)",
                      (rid, f"h{k}", f"H{k}", pos, 4.0, 90 + (rid == "a"), "FPH"[k], f"t{k}", f"j{k}"))
            f.execute("INSERT INTO features (race_id, horse_id, horse, date, off, course, code, hcap, cls, dist, going5, field, days_off, age, rating, wt,"
                      " n_jumps, n_hcap, pos1, bsp, won, pos) VALUES (?,?,?,?,?,?,'H',1,9,17,1,3,20,6,91,?,5,5,?,?,?,?)",
                      (rid, f"h{k}", f"H{k}", day, off, crs, 160 - k, pos or 99, [4.0, 2.0, 5.0][k], int(k == 0), pos))
            line = [{"bookmaker": "Betfair Exchange", "history": [{"decimal": 6.0, "changed_at": f"{day}T11:00:00+01:00"},
                                                                 {"decimal": 5.0, "changed_at": f"{day}T12:50:00+01:00"}]}]
            o.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"h{k}", zlib.compress(json.dumps(line).encode())))
            rn.append({"horse_id": f"h{k}", "comment": f"<{rid} note {k}>", "jockey": f"Jock {k}", "trainer": f"Train {k}", "headgear": "p",
                       "headgear_run": "1", "trainer_14_days": {"percent": "25"}})
        h.execute("INSERT INTO races VALUES (?,?,?)", (rid, day, json.dumps({"runners": rn})))
        h.execute("INSERT INTO cards VALUES (?,?,?)", (rid, day, zlib.compress(json.dumps({"runners": rn}).encode())))
    for c in (f, o, h):
        c.commit()
    return str(tmp_path / "history.sqlite")


def test_full_picture_without_peeking(tmp_path):
    hp = _build(tmp_path)
    races = dd.gather(hp, tmp_path, "Newton Abbot")
    assert [r["race_id"] for r in races] == ["q", "a"]
    w = races[1]["runners"][0]
    assert w["horse"] == "H0" and [x["race_id"] for x in w["past"]] == ["q", "p"]  # nothing from its own race or after
    assert w["px"][dd.H2] == 6.0 and w["px"][dd.H1] == 5.0
    assert w["T"] == (1, 1) and w["habit"] == "usually leads" and w["lastwin"] == 90
    assert {"won at THIS track before", "higher mark than its last win", "usually leads and is the only one", "top weight"} <= set(w["things"])
    assert w["later"] == [("2025-07-01", "Kelso", 1)]  # its 2026 run stays out
    t = dd.page(races, "Newton Abbot")
    assert "&lt;q note 0&gt;" in t and "<q note" not in t and "z note" not in t and "6.0 → 5.0 → 5.0 → SP 4.0" in t
    assert "In the race: &lt;a note 0&gt;" in t


def test_comments_come_from_the_career_record(tmp_path):
    hp = _build(tmp_path)
    h = sqlite3.connect(hp)
    h.execute("UPDATE races SET raw='{\"runners\": []}'")
    h.execute("CREATE TABLE careers (horse_id TEXT PRIMARY KEY, fetched TEXT, n INTEGER, raw TEXT)")
    car = [{"race_id": r, "runners": [{"horse_id": "h1", "comment": "not mine"}, {"horse_id": "h0", "comment": f"career {r}", "jockey": "JJ"}]} for r in "pqa"]
    h.execute("INSERT INTO careers VALUES ('h0','',3,?)", (zlib.compress(json.dumps(car).encode()),))
    h.commit()
    w = dd.gather(hp, tmp_path, "Newton Abbot")[1]["runners"][0]
    assert [x["comment"] for x in w["past"]] == ["career q", "career p"] and w["today"] == "career a" and w["past"][0]["jockey"] == "JJ"


def test_run_writes_the_file_and_token_never_shows(tmp_path, monkeypatch, capsys):
    import requests
    hp = _build(tmp_path)

    def boom(url, **k):
        raise requests.ConnectionError(url)
    monkeypatch.setattr(requests, "post", boom)
    t = dd.run(hp, tmp_path, "newton abbot", "SECRET", "1")
    assert "2 races, 6 runners" in t and "2-hour price on file for 100%" in t and "NOT SENT" in t
    assert "SECRET" not in t + capsys.readouterr().out and (tmp_path / "Newton-Abbot-2025.html").exists()
    assert dd.run(hp, tmp_path, "Kelso").startswith("Track must be")


def test_four_tracks_keep_newton_abbot_apart(tmp_path, monkeypatch):
    hp = _build(tmp_path)
    for db in ("features", "history"):
        c = sqlite3.connect(tmp_path / f"{db}.sqlite")
        c.execute(f"UPDATE {'features' if db == 'features' else 'races2'} SET course='Bangor-on-Dee' WHERE race_id='a'")
        c.commit()
    t = dd.run_four(hp, tmp_path)
    assert "NEWTON ABBOT 2025: 1 races, 3 runners" in t and "BANGOR 2025: 1 races, 3 runners" in t and "at Taunton from" in t
    assert "all four: 6 ran · 2 won" in t and "OTHER THREE (the check): 1 ran · 1 won v 0.2 expected · SP +294%" in t


def test_sum_shows_profit_without_the_best_winner():
    rs = [(set(), True, 5.0, 11.0, "a"), (set(), True, 3.0, 3.0, "b"), (set(), False, 3.0, 3.0, "c"), (set(), False, 3.0, None, "d")]
    assert "2-hour +359% (+10.8 pts, +1.0 without its best winner)" in dd._sum(rs)
