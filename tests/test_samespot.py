import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import samespot as ss
from bbbot.factors import SCHEMA


def _db(races, runs):
    h = sqlite3.connect(":memory:")
    for s in SCHEMA:
        h.execute(s)
    h.executemany("INSERT INTO races2 (race_id, date, type, region, course, going, cls) VALUES (?,?,?,'GB',?,?,?)", [(*r, "Class 3")[:6] if len(r) == 5 else r for r in races])
    h.executemany("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,?,?)", [(r, x, x.title(), p, int(p is None), o) for r, x, p, o in runs])
    return h


RACES = [("hot", "2025-01-10", "Chase", "Chepstow", "Soft, Heavy in places"), ("s1", "2025-02-10", "Chase", "Taunton", "Soft"), ("s2", "2025-10-20", "Chase", "Exeter", "Good to Soft"),
         ("nxt", "2025-03-01", "Hurdle", "Ayr", "Good"), ("now", "2025-11-20", "Chase", "Exeter", "Soft")]
RUNS = [("hot", "us", 3, 4.0), ("hot", "star", 1, 0), ("hot", "mid", 4, 8.0), ("hot", "far", 5, 30.0), ("s1", "us", 6, 40.0), ("s2", "us", 5, 11.0), ("nxt", "star", 1, 0), ("now", "us", 1, 0)]


def _look(races=RACES, runs=RUNS, far=5.0):
    f = ss.Form(_db(races, runs), [dict(horse="us", race="now", day="2025-11-20")])
    return ss.look("us", "now", "2025-11-20", f, far)


def test_likes_it_and_what_was_wrong_since():
    k = _look()
    assert k["kind"] == "back" and k["off"] == 31 and k["run"][1] == "hot" and not k["track"] and not k["ground"] and not k["two"]      # Taunton sharp, then Exeter on good
    sw = lambda rid, **k: [(r, k.get("d", d), t, k.get("c", c), k.get("g", g)) if r == rid else (r, d, t, c, g) for r, d, t, c, g in RACES]  # noqa: E731
    assert _look(races=sw("s2", g="Soft"))["kind"] == "flopped"                                                # its conditions, and it flopped
    assert _look(races=sw("now", c="Wincanton"))["kind"] == _look(races=sw("now", g="Heavy"))["kind"] == "other"
    assert _look(races=sw("s2", g=""))["kind"] == "flopped" and _look(races=sw("now", g=None))["kind"] == ""       # can't tell isn't an excuse
    assert _look(races=sw("hot", d="2024-11-01"))["kind"] == "" and _look(races=sw("nxt", d="2025-11-20"))["kind"] == ""      # too long ago; the star's win not known yet
    cut = lambda *g: [r for r in RUNS if r[:2] not in g]  # noqa: E731
    assert _look(runs=cut(("s1", "us"), ("s2", "us")))["kind"] == ""                                          # last time out doesn't count
    assert _look(runs=[("s1", "us", 1, 0) if r[:2] == ("s1", "us") else r for r in RUNS])["kind"] == ""        # it has won since
    w = lambda who: _look(runs=[("nxt", who, 1, 0) if r[:2] == ("nxt", "star") else r for r in RUNS])["kind"]  # noqa: E731
    assert w("mid") == "back" and w("far") == ""                                                              # 4 lengths behind it counts, 26 doesn't
    assert _look(runs=[("hot", "us", 3, 7.0) if r[:2] == ("hot", "us") else r for r in RUNS])["kind"] == "" and _look(runs=[("hot", "us", 3, 7.0) if r[:2] == ("hot", "us") else r for r in RUNS], far=8.0)["kind"] == "back"
    assert ss.sort_of_track("Exeter") == ss.sort_of_track("Leicester") == "stiff" and ss.sort_of_track("Windsor") == "sharp" and ss.sort_of_track("Wincanton") == "galloping"


def test_harrys_excuses():
    ran = lambda pos, ovr: [("s2", "us", pos, ovr) if r[:2] == ("s2", "us") else r for r in RUNS]  # noqa: E731
    assert _look(runs=ran(5, 12.0))["kind"] == "back" and _look(runs=ran(5, 13.0))["kind"] == _look(runs=ran(None, None))["kind"] == "flopped"        # right track, wrong ground: within 12 lengths
    was = lambda course, going, cls, day="2024-06-01", pos=2, ovr=2.0: _look(races=[*RACES, ("old", day, "Chase", course, going, cls)], runs=[*RUNS, ("old", "us", pos, ovr)])["kind"]  # noqa: E731
    assert was("Ludlow", "Good", "Class 3") == was("Ludlow", "Good", "Class 4") == was("Ludlow", "Good", None) == "flopped"                            # it had run well at a sharp track
    assert was("Ludlow", "Good", "Class 5") == "back"                                                          # two classes lower doesn't count
    assert was("Ludlow", "Good", "Class 3", pos=5, ovr=9.0) == "back"                                          # it hadn't run well there
    assert was("Ludlow", "Good", "Class 3", day="2025-11-01", pos=3, ovr=3.0) == "back"                        # a good sharp run AFTER the bad one doesn't take the excuse away...
    assert was("Wincanton", "Good", "Class 3") == "flopped" and was("Wincanton", "Good", "Class 5") == "back"   # the same for ground


def test_the_examples_say_why_and_never_how_it_did():
    rows = [dict(horse="us", race="now", day="2025-11-20", course="Exeter", ire=False, low=True, took=9.0, paid=9.0, bsp=5.0, won=True, cut=0.0, lost=False)]
    f = ss.Form(_db(RACES, RUNS), rows)
    t = ss.examples(rows, f, ss.table(rows, f), 0)
    assert "Us, 2025-11-20 at Exeter (stiff, soft): hot run 2025-01-10 at Chepstow (stiff, soft), beaten 4L" in t and "Taunton (sharp track; 6th, beaten 40L), Exeter (good ground; 5th, beaten 11L)" in t and "9.0" not in t and "WON" not in t


def _x(seed, up=0.0, both=False, n=14000):
    r = np.random.default_rng(seed)
    k, took, z = np.arange(n) // 10, np.exp(r.uniform(np.log(3), np.log(20), n)), r.random(n)
    kind = np.where(z < 0.03, "back", np.where(z < 0.08, "other", np.where(z < 0.1, "flopped", ""))).astype(object)
    bsp = np.maximum(took * np.exp(r.normal(0.1, 0.3, n)) / np.where((kind == "back") | (both & (kind == "other")), 1 + up, 1), 1.02)
    x = dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Cork", "Hexham", "Perth", "Navan"], object)[k % 8], ire=np.isin(k % 8, (4, 7)), low=r.random(n) < 0.6, took=took, paid=took,
             bsp=bsp, won=r.random(n) < 1 / bsp, cut=np.zeros(n), lost=np.zeros(n, bool), shape=np.array(["galloping", "sharp", "stiff"], object)[k % 3], going=np.array(["good", "soft", "heavy"], object)[k % 3])
    for s in range(3):
        x |= {f"kind{s}": kind, f"two{s}": r.random(n) < 0.3, f"track{s}": r.random(n) < 0.5, f"ground{s}": r.random(n) < 0.5}
    return x


def _say(x):
    s, n = ss.choose(x)
    return ss.report(x, 2025, s, n)


def test_what_passes():
    t = _say(_x(1, 0.4))
    assert "REAL, AND A BET - next, 2026, once" in t and "Is it the conditions? YES" in t and "nan" not in t and "<- used" in t, t
    t = _say(_x(2, 0.4, both=True))
    assert "REAL" in t.split("VERDICT")[1] and "Is it the conditions? NOT SHOWN" in t
    assert sum("REAL" in _say(_x(s)).split("VERDICT")[1] for s in range(30)) <= 2 and "TOO FEW TO JUDGE" in _say(_x(3, n=3000))


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from bbbot import steam
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    h, f = sqlite3.connect(tmp_path / "history.sqlite"), sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("DELETE FROM features WHERE CAST(substr(race_id, 6) AS INTEGER) % 5 > 0")                       # five horses in a thousand races each is nothing like real life, and slow
    f.commit()
    h.execute("DELETE FROM runs WHERE CAST(substr(race_id, 6) AS INTEGER) % 5 > 0")
    have = {t: {c[1] for c in h.execute(f"PRAGMA table_info({t})")} for t in ("runs", "races2")}
    for t, c in (("runs", "ovr"), ("runs", "horse"), ("races2", "going")):
        if c not in have[t]:
            h.execute(f"ALTER TABLE {t} ADD COLUMN {c}")
    h.execute("UPDATE runs SET ovr = (pos - 1) * 2.0, horse = horse_id")
    h.execute("UPDATE races2 SET going = CASE WHEN CAST(substr(date, 9, 2) AS INTEGER) % 3 = 0 THEN 'Good' ELSE 'Soft' END")
    h.commit()
    cfg = SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--samespot"])
    m.cmd_rules(cfg)
    t = capsys.readouterr().out
    assert "BACK IN ITS CONDITIONS" in t and "COUNTED FIRST" in t and "GB 2026" not in t and "VERDICT" in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
    monkeypatch.setattr(steam, "FINAL", True)
    m.cmd_rules(cfg)
    m.cmd_rules(cfg)
    t = capsys.readouterr().out
    assert "opened for the first time" in t and "DOES NOT COUNT" in t
