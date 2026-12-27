import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import forgotten as fg, ownlive, ownsp, steam
from tests.test_ownsp import _files


def _r(day, rid, won=False, btn=0.0, rpr=None, mark=None, done=True):
    return (day, rid, won, done, 0.0 if won else btn, rpr, mark)


def test_ability_reads_only_what_was_known_and_never_the_last_race():
    star = [_r("2025-03-10", "fw", True, rpr=135), _r("2025-05-01", "g1", True, rpr=145)]
    runs = {"k": [_r("2025-03-10", "fw", btn=5.0, rpr=130, mark=127), _r("2025-11-28", "nb", btn=20.0, rpr=110, mark=127)], "star": star}
    field = {"fw": ["k", "star"], "nb": ["k"], "g1": ["star"]}
    a = lambda day="2025-12-27", mark=127, runs=runs, field=field: fg.ability("k", day, mark, runs, field)  # noqa: E731
    assert a() == (145 - 5 - 127, True, True)
    assert a(mark=130)[2] is False                                     # mark has gone up
    assert np.isnan(a("2025-04-20")[0])                                # its only run back then WAS its last, and the star hadn't won again
    assert np.isnan(a("2026-04-01")[0])                                # over a year ago
    assert np.isnan(a(mark=None)[0])
    far = {**runs, "k": [_r("2025-03-10", "fw", btn=7.0, mark=127), runs["k"][1]]}
    assert np.isnan(a(runs=far)[0])                                    # beaten too far
    beat = {**runs, "k": [_r("2025-03-10", "fw", True, mark=127), runs["k"][1]], "star": [_r("2025-03-10", "fw", btn=9.0), star[1]]}
    assert a(runs=beat)[0] == 18                                       # it beat the star: nothing added for how far
    assert np.isnan(a(runs={**runs, "star": [star[0], _r("2025-12-27", "g1", True, rpr=145)]})[0])   # the star's win is the same day: not known
    won = {**runs, "k": [runs["k"][0], _r("2025-06-01", "x", True), runs["k"][1]]}
    assert a(runs=won)[1] is False                                     # it has won since, so nobody forgot it


def test_out_of_form_is_the_same_rules_without_the_ability():
    runs = {"k": [_r("2025-03-10", "a", btn=3.0, mark=100), _r("2025-05-01", "b", btn=20.0, mark=98)], "o": [_r("2025-03-10", "a", True)]}
    field = {"a": ["k", "o"], "b": ["k"]}
    assert fg.out_of_form("k", "2025-06-01", 98, runs, field) == (True, True)
    assert fg.out_of_form("k", "2025-06-01", 101, runs, field) == (False, False)            # mark has gone up
    assert fg.out_of_form("k", "2025-06-01", None, runs, field) == (False, False)
    assert fg.out_of_form("k", "2025-06-01", 98, {**runs, "o": [*runs["o"], _r("2025-05-20", "z", True)]}, field) == (True, False)   # it worked out
    assert fg.out_of_form("k", "2025-06-01", 98, {**runs, "k": [runs["k"][0], _r("2025-05-01", "b", True)]}, field) == (False, False)


def _world(tmp, edge, also=0.0):
    """One horse in seven ran close to a later winner two runs back. It goes off `edge` shorter than its night-before price.
    Another has the same record, but the horse it ran close to never won again; that one goes off `also` shorter."""
    f, h = _files(tmp)
    raw = sqlite3.connect(tmp / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r = np.random.default_rng(3)

    def race(rid, d, reg, c, hcap=0):
        h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle',?,?,?)", (rid, d, d, reg, hcap, c))

    def ran(rid, hid, pos, ovr, rpr, mark=None):
        h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, rpr, rating) VALUES (?,?,?,0,?,?,?)", (rid, hid, pos, ovr, rpr, mark))
    for reg, crs in (("GB", ["Taunton", "Plumpton", "Fontwell", "Ludlow", "Bangor", "Market Rasen"]), ("IRE", ["Cork", "Killarney", "Wexford", "Listowel"])):
        for y in (2025, 2026):
            for k in range(700):
                off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
                rid, d, eve, c = f"{reg}{y}_{k}", off.date().isoformat(), (off - timedelta(days=1, hours=4)).isoformat(), crs[int(r.integers(0, len(crs)))]
                ago = lambda n: (off - timedelta(days=n)).date().isoformat()  # noqa: B023,E731
                race(rid, d, reg, c, 1)
                hid, star = f"{rid}_0", f"{rid}_star"
                race(rid + "a", ago(200), reg, c)
                ran(rid + "a", star, 1, 0, 120)
                ran(rid + "a", hid, 2, 3, 112, 100)
                race(rid + "b", ago(150), reg, c)
                ran(rid + "b", star, 1, 0, 130)
                race(rid + "c", ago(30), reg, c)
                ran(rid + "c", hid, 6, 25, 80, 100)
                race(rid + "e", ago(210), reg, c)
                ran(rid + "e", f"{rid}_dud", 1, 0, 100)
                ran(rid + "e", f"{rid}_1", 2, 3, 98, 100)
                ran(rid + "c", f"{rid}_1", 7, 40, 80, 100)
                s, good = r.normal(0, 0.5, 7), np.zeros(7)
                good[0], good[1] = edge, also
                sp, bookie = 1 / ownsp.share(s + good + r.normal(0, 0.15, 7), np.zeros(7, int)), 1 / (ownsp.share(s, np.zeros(7, int)) * 1.12)
                for j in range(7):
                    ran(rid, f"{rid}_{j}", j + 1, j, 100, 100)
                    f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, rating, days_off) VALUES (?,?,?,?,?,'H',1,?,7,9,0,100,30)",
                              (rid, f"{rid}_{j}", d, off.isoformat(), c, float(sp[j])))
                    o = [{"bookmaker": n, "history": [{"decimal": str(max(bookie[j], 1.05)), "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                    raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}_{j}", zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()


def test_passes_only_when_the_bookies_forget(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 6.0))
    for name, edge in (("real", 0.6), ("nothing", 0.0)):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, edge)
        p = str(tmp_path / name / "history.sqlite")
        t = fg.run(p, tmp_path / name)
        a, b = t.split("JUDGED:\n")[1].split("\n")[:2]
        if edge:
            assert a.endswith("PASSED IN GB, AND IRELAND AGREES") and b.endswith("PASSED IN GB, AND IRELAND AGREES"), t
        else:
            assert a.endswith("NO") and b.endswith("NO"), t
        assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in fg.run(p, tmp_path / name)


def test_why_tells_the_old_form_from_just_being_out_of_form(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 6.0))
    monkeypatch.setattr(steam, "FINAL", True)                                                # even then it stays on 2025 and opens nothing
    for name, edge, also, ends in (("form", 0.6, 0.0, "YES IN GB, AND IRELAND AGREES"), ("both", 0.5, 0.5, "NO, being out of form does it")):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, edge, also)
        p = str(tmp_path / name / "history.sqlite")
        t = fg.run_why(p, tmp_path / name)
        assert t.endswith(ends) and "GB HANDICAPS 2025" in t, t
        assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
