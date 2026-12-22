import sqlite3

import numpy as np

from bbbot import shorten
from bbbot.featuretable import COLS


def test_worth_is_break_even_only_after_commission():
    w = shorten.worth(np.array([5.0, 6.0, 100.0]), np.array([5.0, 5.0, 5.0]))
    assert w[0] < 0 < w[1] and w[2] < 2  # a freak price is capped


def test_finds_the_planted_shorteners_and_keeps_2026_out(tmp_path):
    f, o = tmp_path / "features.sqlite", tmp_path / "odds10.sqlite"
    c = sqlite3.connect(f)
    c.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    x = sqlite3.connect(o)
    x.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, day TEXT, ex10 REAL, ex60 REAL, ex30 REAL, best10 REAL)")
    names = [a for a, _t in COLS]
    for i in range(6000):
        rested = i % 4 == 0  # planted: horses off 60-179 days shorten 10 -> 8, everything else drifts 10 -> 11
        yr = 2026 if i % 6 == 5 else 2025
        v = {"race_id": f"r{i}", "horse_id": f"h{i}", "date": f"{yr}-06-01", "off": f"{yr}-06-01T14:00:00+01:00",
             "course": f"T{i % 40}", "code": "H", "hcap": 1, "field": 9, "horse": f"H{i}", "pos1": 5, "pos2": 2, "pos3": 1,
             "days_off": 90 if rested else 30, "n_jumps": 6, "n_hcap": 3, "n_code": 6, "age": 7, "going5": 1, "shape": "stiff",
             "bsp": 8.0 if rested else 11.0, "won": int(i % 10 == 0)}
        c.execute(f"INSERT INTO features ({','.join(v)}) VALUES ({','.join('?' * len(v))})", list(v.values()))
        x.execute("INSERT INTO p10 VALUES (?,?,?,10.0,9,9,9.5)", (f"r{i}", f"h{i}", v["date"]))
    assert names
    c.commit()
    x.commit()
    d = shorten.load(None, str(f), str(o), 2025)
    assert len(d["bsp"]) == 5000
    t = shorten.report(d, np.zeros((5000, 10), bool))
    best = t.split("BEST 15")[1].splitlines()
    assert "off 60-179 days" in best[1] and "shortened 100%" in best[2]
    assert t.split("BOTH HALVES: ")[1] == "off 60-179 days"
    assert "test +2" in best[2]
    m = shorten.facts(d, np.zeros((5000, 10), bool))
    assert not m["down 3f+ in trip"].any() and m["race 1pm-3pm"].all()  # unknown is never True; UK time used


def test_runs_end_to_end(tmp_path):
    from bbbot.factors import SCHEMA
    test_finds_the_planted_shorteners_and_keeps_2026_out(tmp_path)
    db = sqlite3.connect(tmp_path / "history.sqlite")
    for sc in SCHEMA:
        db.execute(sc)
    db.execute("INSERT INTO races2 (race_id, date, off, course, type) VALUES ('z','2025-01-02','','Ayr','Hurdle')")
    db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES ('z','h1','H1',1,0)")
    db.execute("INSERT INTO races2 (race_id, date, off, course, type) VALUES ('y','2025-06-01','','T1','Hurdle')")
    db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES ('y','h1','H1',1,0)")
    db.commit()
    assert "EVERY HORSE" in shorten.test(db, tmp_path)


def test_best_time_reads_the_price_on_offer_at_each_moment(tmp_path):
    import json
    import zlib
    c = sqlite3.connect(tmp_path / "features.sqlite")
    c.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE odds_raw (race_id TEXT, horse_id TEXT, grp TEXT, raw BLOB)")
    # off 15:00 BST = 14:00 UTC; 10am UK = 09:00 UTC. Poor price early, fair from 2 hours out
    odds = [{"bookmaker": "Betfair Exchange", "history": [
        {"decimal": "2.0", "changed_at": "2025-06-01T12:00:00+00:00"}, {"decimal": "1.5", "changed_at": "2025-06-01T08:30:00+00:00"},
        {"decimal": "9.0", "changed_at": "2025-06-01T14:01:00+00:00"}]}]
    z = zlib.compress(json.dumps(odds).encode())
    for hid, won in (("a", 1), ("b", 0)):
        c.execute("INSERT INTO features (race_id, horse_id, date, off, field, bsp, won) VALUES ('r',?,'2025-06-01',"
                  "'2025-06-01T15:00:00+01:00',2,2.0,?)", (hid, won))
    raw.execute("INSERT INTO raw10 VALUES ('r','a',?)", (z,))
    h.execute("INSERT INTO odds_raw VALUES ('r','b','heldup',?)", (z,))
    for x in (c, raw, h):
        x.commit()
    t = shorten.best_time(str(tmp_path / "history.sqlite"), tmp_path)
    ten, two, half = (t.split(x)[1].split("\n\n")[0] for x in ("\n  10am", "\n  2 hours", "\n  30 min"))
    assert "add up to 133.3%" in ten and "add up to 133.3%" in t.split("\n  3 hours")[1].split("\n\n")[0]
    assert "add up to 100.0%" in two and "worth -1.0%" in two and "actual profit -1.0%" in half
