from datetime import datetime as datetime_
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


def _hunt_data(n, planted, seed=3):
    rng = np.random.default_rng(seed)
    nan = np.full(n, np.nan)
    d = {k: nan.copy() for k in ("going5", "pos1", "pos2", "pos3", "dnf3", "last_ranwell", "last_topweight", "last_excused",
                                 "days_off", "n_hcap", "n_code", "shp_runs", "shp_w", "go_runs", "go_w", "trip_runs",
                                 "trip_w", "trip_chg", "go_chg", "cls_chg", "age", "rating_chg2")}
    d.update(course=np.array([f"T{i % 40}" for i in range(n)], object), shape=np.full(n, "", object),
             code=np.full(n, "H", object), off=np.full(n, "2025-06-01T14:00:00+00:00", object), hcap=np.ones(n),
             field=np.full(n, 9.0), n_jumps=np.full(n, 5.0))
    true = rng.uniform(3, 12, n)
    gap = rng.uniform(-0.3, 0.25, n)  # Betfair against the bookies, who are right
    d["ex10"] = np.minimum(true * np.exp(gap if planted else rng.permutation(gap)), 21)
    d["avg_now"] = d["best10"] = true * (1 if planted else np.exp(gap))
    d["am_ex"] = d["am_avg"] = d["am_best"] = d["ex10"]
    d["bsp"] = true * np.exp(rng.normal(0, 0.1, n))
    d["won"] = (rng.random(n) < 1 / d["bsp"]).astype(float)
    return d


def test_hunt_finds_a_real_signal_and_not_a_fake_one():
    n = 12000
    S = np.zeros((n, 10), bool)
    t = shorten.hunt_report(_hunt_data(n, True), S)
    j = t.split("JUDGED")[1]
    assert "worth: test +" in j and "held-back +" in j and "gap to the" in j.split("LEANS ON")[1]
    fake = _hunt_data(n, False)
    rng = np.random.default_rng(9)
    fake["ex10"] = fake["bsp"] * 0.9 * np.exp(rng.normal(0, 0.05, n))  # everything 10% short, nothing to find
    fake["avg_now"] = fake["best10"] = fake["ex10"] * np.exp(rng.normal(0, 0.1, n))
    fake["am_ex"] = fake["am_avg"] = fake["ex10"] * np.exp(rng.normal(0, 0.1, n))
    assert "nothing was rated 0 or better" in shorten.hunt_report(fake, S)


def test_bookies_and_no_peeking_at_10am_for_early_races():
    from datetime import timezone, timedelta
    t = datetime_(2025, 6, 1, 12, tzinfo=timezone.utc)
    odds = [{"bookmaker": f"B{k}", "history": [{"decimal": str(4 + k), "changed_at": (t - timedelta(hours=1)).isoformat()},
                                              {"decimal": "50", "changed_at": (t + timedelta(hours=1)).isoformat()}]} for k in range(3)]
    assert shorten.bookies_at(odds, [t, t - timedelta(hours=2)]) == [(6.0, 5.0), (0.0, 0.0)]


def test_backed_list_shows_the_biggest_moves_on_test_tracks_only(tmp_path):
    import hashlib
    import json
    side = {c: int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 for c in ("Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham")}
    test_, held = next(c for c, s in side.items() if s == 1), next(c for c, s in side.items() if s == 0)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, ex10 REAL)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, day TEXT, raw TEXT)")
    for k, (nm, crs, day, ten, sp) in enumerate((("Big Mover", test_, "2025-12-06", 12.0, 5.0), ("Drifter", test_, "2025-12-06", 5.0, 9.0),
                                                 ("Hidden", held, "2025-12-06", 12.0, 4.0), ("Too New", test_, "2026-12-06", 12.0, 4.0))):
        f.execute("INSERT INTO features (race_id, horse_id, horse, date, off, course, code, hcap, field, pos1, pos2, pos3, days_off,"
                  " n_jumps, n_hcap, n_code, trip_chg, bsp, won, pos) VALUES (?,?,?,?,?,?,'H',1,9,99,12,4,30,6,2,6,4,?,1,1)",
                  (f"r{k}", f"h{k}", nm, day, f"{day}T13:10:00+00:00", crs, sp))
        o.execute("INSERT INTO p10 VALUES (?,?,?)", (f"r{k}", f"h{k}", ten))
        h.execute("INSERT INTO races VALUES (?,?,?)", (f"r{k}", day, json.dumps(
            {"going": "Soft", "runners": [{"horse_id": f"h{k}", "trainer": "A Trainer", "jockey": "A Jockey"}]})))
    for c in (f, o, h):
        c.commit()
    t = shorten.backed_list(str(tmp_path / "history.sqlite"), tmp_path)
    assert "Big Mover · 12.0 -> 5.0 · WON" in t and "form 40X · 30 days off · A Trainer / A Jockey" in t and "up 4f" in t
    assert not any(x in t for x in ("Drifter", "Hidden", "Too New")) and "13:10" in t


def test_race_day_shows_every_runner_side_by_side(tmp_path):
    import hashlib
    import json
    import zlib
    crs = next(c for c in ("Ayr", "Exeter", "Taunton", "Plumpton") if int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 1)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, ex10 REAL)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    for rid, day, cls in (("a", "2025-11-05", 8), ("b", "2025-11-05", 9), ("c", "2025-11-06", 8), ("d", "2025-11-05", 7), ("e", "2026-11-05", 8)):
        for k, (ten, sp) in enumerate(((10.0, 5.0), (4.0, 6.0), (6.0, 6.1))):
            f.execute("INSERT INTO features (race_id, horse_id, horse, date, off, course, code, hcap, cls, dist, going5, field, pos1,"
                      " n_jumps, n_hcap, n_code, bsp, won, pos) VALUES (?,?,?,?,?,?,'H',1,?,20,3,3,5,6,2,6,?,?,?)",
                      (rid, f"{rid}{k}", f"{rid.upper()} Horse{k}", day, f"{day}T14:00:00+00:00", crs, cls, sp, int(k == 1), k + 1))
            o.execute("INSERT INTO p10 VALUES (?,?,?)", (rid, f"{rid}{k}", ten))
        h.execute("INSERT INTO cards VALUES (?,?,?)", (rid, day, zlib.compress(json.dumps(
            {"runners": [{"horse_id": f"{rid}{k}", "trainer": "T One", "jockey": "J One"} for k in range(3)]}).encode())))
    for c in (f, o, h):
        c.commit()
    hp = str(tmp_path / "history.sqlite")
    t = shorten.race_day(hp, tmp_path)
    assert "Wednesday 05 November 2025" in t and "2 races · 6 horses · 2 backed (10%+ shorter), 0 of those won" in t
    assert "BACKED  10.0 -> 5.0 · A Horse0 (1)" in t and "drifted 4.0 -> 6.0 · A Horse1 (WON)" in t and "T One / J One" in t
    assert "Class 5 handicap hurdle · 2.5 miles · soft" in t and "D Horse" not in t
    o.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    line = [{"bookmaker": "Betfair Exchange", "history": [
        {"decimal": p, "changed_at": f"2025-11-05T{hh}:00+00:00"} for p, hh in (("9.0", "11:30"), ("6.0", "12:45"))]}]
    for rid in "ab":
        for k in range(3):
            o.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}{k}", zlib.compress(json.dumps(line).encode())))
    o.commit()
    late = shorten.race_day(hp, tmp_path, late=True)
    assert "BACKED  9.0 -> 6.0 -> 5.0 · A Horse0 (1)" in late and "2 were backed 10%+ in the last hour alone" in late
    assert "locked" in shorten.race_day(hp, tmp_path, "2026-11-05") and "C Horse0" in shorten.race_day(hp, tmp_path, "2025-11-06")


def test_quick_back_month_then_whole(tmp_path):
    import hashlib
    side = lambda c: int(hashlib.md5(c.encode()).hexdigest(), 16) % 2  # noqa: E731
    pool = ("Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham")
    t_, h_ = next(c for c in pool if side(c) == 1), next(c for c in pool if side(c) == 0)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, ex10 REAL)")
    # course, date, days, last pos, class, SP from 10.0
    for k, (c, d, days, pos1, cls, sp) in enumerate((
            (t_, "2025-11-03", 14, 2, 8, 5.0), (t_, "2025-11-04", 15, 3, 9, 12.0), (t_, "2025-11-05", 9, 1, 8, 10.0),
            (t_, "2025-11-05", 9, 99, 8, 10.0), (t_, "2025-11-05", 9, 2, 7, 5.0), (h_, "2025-11-05", 9, 2, 8, 5.0),
            (t_, "2025-03-20", 9, 2, 8, 5.0), (t_, "2026-11-05", 9, 2, 8, 5.0), (t_, "2025-06-05", 9, 3, 8, 5.0))):
        f.execute("INSERT INTO features (race_id, horse_id, horse, date, off, course, hcap, cls, days_off, pos1, bsp, won, pos)"
                  " VALUES (?,?,?,?,?,?,1,?,?,?,?,?,1)", (f"r{k}", f"h{k}", f"Horse{k}", d, d, c, cls, days, pos1, sp, int(k == 0)))
        o.execute("INSERT INTO p10 VALUES (?,?,10.0)", (f"r{k}", f"h{k}"))
    f.commit()
    o.commit()
    t = shorten.quick_back(tmp_path)
    assert "THE RULE: 2nd/3rd, within 14 days: 1 horses · backed 100%" in t and "1 won, +8.8 pts" in t and "HELD-BACK" not in t
    assert "Horse0 (WON)" in t and "2nd 14 days ago" in t and "every horse in these races: 4 horses" in t
    w = shorten.quick_back(tmp_path, "2025-03-17", "2026-12-31", both=True)
    assert "within 14 days: 2 horses" in w and w.count("THE RULE: ") == 2 and "within 14 days: 1 horses" in w.split("HELD-BACK")[1]


def test_hunt_title_at_one_hour():
    t = shorten.hunt_report(_hunt_data(3000, True), np.zeros((3000, 10), bool), 60)
    assert t.startswith("THE 1-HOUR HUNT - which horses are worth backing 1 hour before the off?")
