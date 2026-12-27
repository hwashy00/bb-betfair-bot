import json
import random
import sqlite3

from bbbot import raceguide as rg
from bbbot.factors import SCHEMA
from bbbot.history import History

DAY = "2026-12-26"
BASE = {"Kempton": 14.4, "Taunton": 14.8, "Newbury": 14.1}      # seconds a furlong
CLASS = {2: -0.2, 4: 0.1, 5: 0.2}


def _t(s):
    return f"{int(s // 60)}:{s % 60:05.2f}"


def _world(path):
    """Three tracks, wet and dry days, better classes quicker. 'Quick' runs 0.3 s/f quicker than a Class 2 winner on a wet day at slow Taunton;
    'Slow' runs 0.2 slower than one on a dry day at quick Newbury, in a faster time on the clock."""
    h = History(str(path))
    for s in SCHEMA:
        h.db.execute(s)
    r = random.Random(1)
    n = 0
    for m in range(150):
        crs = list(BASE)[m % 3]
        day, wet = f"{2020 + m // 25}-{1 + (m % 25) // 3:02d}-{1 + m % 28:02d}", m % 2
        for k in range(6):
            n += 1
            cls, f = (2, 4, 5)[k % 3], 16.0 + 4 * (k // 3)
            spf = BASE[crs] + 0.04 * (f - 16) + CLASS[cls] + 0.6 * wet + r.gauss(0, 0.05)
            rs = [{"horse_id": f"w{n}", "horse": f"W{n}", "position": "1", "time": _t(spf * f), "weight_lbs": "158"}]
            par = spf - r.gauss(0, 0.001) + CLASS[2] - CLASS[cls]
            if m == 145 and k == 0:
                rs = [{"horse_id": "quick", "horse": "Quick", "position": "1", "time": _t((par - 0.3) * f), "weight_lbs": "158"}]
            if m == 146 and k == 0:
                rs.append({"horse_id": "slow", "horse": "Slow", "position": "2", "time": _t((par + 0.2) * f), "weight_lbs": "158"})
            raw = {"race_id": f"r{n}", "date": day, "course": crs, "type": "Hurdle", "dist_f": f"{f}f", "going": "Soft" if wet else "Good", "race_name": "Novices' Hurdle",
                   "class": f"Class {cls}", "off": f"{k + 1}:00", "runners": rs}
            h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", (f"r{n}", day, json.dumps(raw)))
    for hid, st in (("quick", "FFP"), ("slow", "HHH")):
        for k, s in enumerate(st):
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, region) VALUES (?,?,?,'Hurdle','GB')", (hid + str(k), f"2026-0{k + 1}-01", ""))
            h.db.execute("INSERT INTO runs (race_id, horse_id, style) VALUES (?,?,?)", (hid + str(k), hid, s))
    h.db.commit()


class Api:
    def _get(self, path, **k):
        rs = [{"horse_id": i, "horse": n, "lbs": "158", "number": str(j)} for j, (i, n) in enumerate((("slow", "Slow"), ("quick", "Quick"), ("new", "Newcomer")), 1)]
        def rc(rid, crs, hr, typ="Hurdle"):
            return {"race_id": rid, "course": crs, "type": typ, "race_name": "Maiden Hurdle", "race_class": "Class 2", "going": "Good", "distance_f": "16", "off_dt": f"{DAY}T{hr}:45:00+00:00", "runners": rs}
        return {"racecards": [rc("a", "Kempton", 12), rc("b", "Kempton", 14), rc("c", "Newbury", 12), rc("d", "Kempton (AW)", 18, "Flat")]}


def test_one_page_from_our_own_times(tmp_path, capsys):
    p = str(tmp_path / "history.sqlite")
    _world(p)
    t = rg.run(p, Api(), DAY, "Kempton", "12:45")
    print(t)
    assert t.count("=" * 34) == 1 and "12:45 Kempton · Maiden Hurdle" in t and "2m · 3 runners · Class 2 · ground Good" in t
    c2 = next(x for x in t.split("\n") if x.startswith("  Class 2: average"))
    assert "average 3:47" in c2 and "on good" in c2                                     # 14.2 s/f x 16
    tn = next(x for x in t.split("\n") if x.startswith("  Taunton"))
    assert "slower" in tn and 5.0 < float(tn.split("(")[1].split("s")[0]) < 8.0 and "Newbury" not in t.split("2. SIMILAR")[1].split("3. THE")[0]
    h = t.split("3. THE HORSES")[1].split("4. PACE")[0]
    assert h.index("Quick") < h.index("Slow") and "No times near this trip: Newcomer" in h
    q, s = (float(h.split(f"  {n}: best ")[1].split("s ")[0]) for n in ("Quick", "Slow"))
    assert abs(q - 4.8) < 1.3 and abs(s - 3.2) < 1.3 and "s quicker" in h.split("Quick: best")[1][:16] and "s slower" in h.split("Slow: best")[1][:16]
    assert "Quick: led" in t and "Slow: held up" in t and "Newcomer: not known" in t and "Has led before: Quick" in t


def test_whole_meeting_with_the_ground_changed(tmp_path):
    p = str(tmp_path / "history.sqlite")
    _world(p)
    t = rg.run(p, Api(), DAY, "Kempton", going="Soft")
    assert t.count("=" * 34) == 2 and "ground Soft (yours)" in t and "on soft" in t and "Flat" not in t
    assert "No jumps race found" in rg.run(p, Api(), DAY, "Ayr")
    assert rg.run(p, Api(), DAY, "Kempton", "2:45").count("=" * 34) == 1
    assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='ownlive'").fetchone()


def test_weight_and_chase_debutants():
    run = dict(speed=0.0, lbs=158.0, code="H", course="Kempton", day="2026-11-01", dist=16.0, going="Good")
    assert abs(rg.secs(run, 0.0, 16.0, 158.0)) < 1e-9 and rg.secs(run, 0.0, 16.0, 148.0) < 0 < rg.secs(run, 0.0, 16.0, 168.0)      # less weight today = quicker
    t = rg.horses([{"horse_id": "x", "horse": "X", "lbs": "158"}], {"x": [run]}, {"C": 0.0, "H": 0.1}, "Kempton", "C", 16.0)
    assert "X (hurdles only): best 1.6s quicker" in t[0]


def test_short_sheet_for_two_tracks(tmp_path):
    p = str(tmp_path / "history.sqlite")
    _world(p)
    t = rg.run(p, Api(), DAY, "Kempton,Newbury", brief=True)
    assert t.count("Maiden Hurdle") == 3 and "Newbury" in t and "MINUS = QUICKER" in t and "SIMILAR" not in t
    k = t.split("12:45 Kempton")[1].split("Maiden Hurdle")[1]
    q = next(x for x in k.split("\n") if x.startswith("  Quick: led"))
    assert "best -4" in q and "(Taunton Jul 25)" in q and "Slow: held up \u00b7 no time near this trip at a sharp track" in k
    n = t.split("12:45 Newbury")[1]
    assert "Quick: led \u00b7 no time" in n and "Slow: held up \u00b7 best +3" in n      # Newbury gallops: only its own sort counts there
    e = rg.run(p, Api(), DAY, "Kempton", "12:45", brief=True, every=True)
    assert "Slow: held up \u00b7 best +3" in e and "SAME SORT" not in e


def test_a_two_mile_time_says_nothing_about_three_miles():
    run = dict(speed=-1.0, lbs=158.0, code="C", course="Cork", day="2026-11-01", dist=17.0, going="Soft")
    r = {"horse_id": "x", "horse": "X", "lbs": "158"}
    assert rg.timed(r, {"x": [run]}, {"C": 0.0, "H": 0.0}, "C", 24.0)[0] == []
    assert len(rg.timed(r, {"x": [run]}, {"C": 0.0, "H": 0.0}, "C", 18.0)[0]) == 0      # near enough, but 1 s/f quicker than the usual winner is a wrong time
    assert len(rg.timed(r, {"x": [run | {"speed": -0.4}]}, {"C": 0.0, "H": 0.0}, "C", 18.0)[0]) == 1
    assert "No times near this trip: X" in rg.horses([r], {"x": [run]}, {"C": 0.0, "H": 0.0}, "Kempton", "C", 24.0)[0]


def test_times_are_read_once_a_day(tmp_path, capsys):
    p = str(tmp_path / "history.sqlite")
    _world(p)
    a = rg.run(p, Api(), DAY, "Kempton", brief=True)
    assert "reading every race time" in capsys.readouterr().out
    assert rg.run(p, Api(), DAY, "Kempton", brief=True) == a and "reading every" not in capsys.readouterr().out
    (tmp_path / "racetimes.pkl").write_bytes(b"half")
    assert rg.run(p, Api(), DAY, "Kempton", brief=True) == a and "reading every" in capsys.readouterr().out


def test_last_seven_times(tmp_path):
    p = str(tmp_path / "history.sqlite")
    _world(p)
    t = rg.run(p, Api(), DAY, "Kempton", "12:45", last=True)
    q = t.split("  Quick: ")[1].split("\n")
    assert q[0].startswith("led") and "won 1 of these: 1 in a quick race" in q[0] and q[1].startswith("    WON -4") and "Taunton* 2m, soft, Jul 25" in q[1]
    assert "  Slow: held up \u00b7 no wins in these\n    2nd +3" in t and "Newbury 2m, good" in t and "Newcomer: not known \u00b7 no times" in t


def test_last_seven_are_newest_first_and_never_stretched():
    rows = [dict(code="C", cls=3, hcap=True, speed=0.0)] * 30
    run = lambda k, **z: dict(speed=0.1, race=0.5, lbs=158.0, code="C", cls=3, hcap=True, course="Wetherby", day=f"2026-0{9 - k}-01", dist=16.0, going="Good", pos="1") | z  # noqa: E731
    rs = [{"horse_id": "x", "horse": "X", "lbs": "158"}]
    out = rg.lastruns(rs, {"x": [run(0), run(1, dist=24.0, race=-0.5, pos="2"), run(2, speed=-0.9, race=0.0), *[run(3)] * 6]}, {}, rows, 3, True, "Wetherby", "C")
    assert len(out) == 9 and "won 6 of these: 5 in a slow race, 1 in a normal race" in out[1]
    assert out[2].startswith("    WON +1.6 \u00b7 Wetherby* 2m, good, Sep 26 \u00b7 slow race") and out[3].startswith("    2nd +2.4 ") and "3m" in out[3] and "quick race" in out[3]
    assert "too quick to trust" in out[4]
