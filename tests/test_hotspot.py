import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import hotspot as hs
from bbbot import samespot as ss
from tests.test_samespot import RACES, RUNS, _db


def _look(races=RACES, runs=RUNS):
    return hs.look("us", "now", "2025-11-20", ss.Form(_db(races, runs), [dict(horse="us", race="now", day="2025-11-20")]))


def test_hot_not_hot_and_other():
    assert _look() == dict(kind="hot", old=True)
    cut = lambda *g: [r for r in RUNS if r[:2] not in g]  # noqa: E731
    assert _look(runs=cut(("nxt", "star")))["kind"] == "not"                                                   # the same run, but nobody has won since
    sw = lambda rid, **k: [(r, k.get("d", d), t, k.get("c", c), k.get("g", g)) if r == rid else (r, d, t, c, g) for r, d, t, c, g in RACES]  # noqa: E731
    assert _look(races=sw("now", c="Wincanton"))["kind"] == "other" and _look(races=sw("s2", g="Soft"))["kind"] == "hot"      # no excuse needed
    assert _look(races=sw("nxt", d="2025-11-20"))["kind"] == "not"                                             # a win on the day isn't known
    assert _look(races=sw("now", d="2025-11-20"), runs=cut(("s2", "us")))["kind"] == ""                        # off since February: not fit
    assert _look(runs=[("s1", "us", 1, 0) if r[:2] == ("s1", "us") else r for r in RUNS])["kind"] == ""          # won since
    assert _look(runs=cut(("s1", "us"), ("s2", "us")))["kind"] == ""                                          # never the last run


def _x(seed, hot=0.0, place=0.0, fire=0.0, n=14000):
    """hot: what the hot race adds; place: what any good run in the conditions adds; fire: what the fire mark adds."""
    r = np.random.default_rng(seed)
    k, took, z = np.arange(n) // 10, np.exp(r.uniform(np.log(3), np.log(20), n)), r.random(n)
    kind = np.where(z < 0.08, "hot", np.where(z < 0.14, "not", np.where(z < 0.3, "other", ""))).astype(object)
    f = r.random(n) < np.where(kind == "hot", 0.35, 0.03)
    up = 1 + hot * (kind == "hot") + place * np.isin(kind, ("hot", "not")) + fire * f
    bsp = np.maximum(took * np.exp(r.normal(0.1, 0.3, n)) / up, 1.02)
    return dict(race=k.astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Cork", "Hexham", "Perth", "Navan"], object)[k % 8], ire=np.isin(k % 8, (4, 7)), low=r.random(n) < 0.6, took=took, paid=took, bsp=bsp,
                won=r.random(n) < 1 / bsp, cut=np.zeros(n), lost=np.zeros(n, bool), kind=kind, old=r.random(n) < 0.7, fire=f)


def test_both_checks_have_to_pass():
    t = hs.report(_x(1, hot=0.25), 2025)
    assert "1 is it the hot race? YES" in t and "fire mark? YES" in t and "VERDICT: BOTH PASS - next, 2026, once" in t and "nan" not in t, t
    t = hs.report(_x(2, place=0.25), 2025)
    assert "1 is it the hot race? NO" in t and "fire mark? YES" in t and "NOT BOTH" in t                         # any good run in the conditions did it
    t = hs.report(_x(3, fire=0.5), 2025)
    assert "fire mark? NO" in t and "NOT BOTH" in t                                                            # it was the fire mark all along
    assert sum("BOTH PASS" in hs.report(_x(s), 2025) for s in range(20)) == 0
    assert "VERDICT: PASSED" in hs.report(_x(1, hot=0.25), 2026) and "VERDICT: FAILED" in hs.report(_x(5), 2026) and "TOO FEW" in hs.report(_x(1, hot=0.25, n=1500), 2026).split("VERDICT")[1]


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from bbbot import steam
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    h, f = sqlite3.connect(tmp_path / "history.sqlite"), sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("DELETE FROM features WHERE CAST(substr(race_id, 6) AS INTEGER) % 5 > 0")
    h.execute("DELETE FROM runs WHERE CAST(substr(race_id, 6) AS INTEGER) % 5 > 0")
    have = {t: {c[1] for c in h.execute(f"PRAGMA table_info({t})")} for t in ("runs", "races2")}
    for t, c in (("runs", "ovr"), ("runs", "horse"), ("runs", "rpr"), ("runs", "rating"), ("races2", "going")):
        if c not in have[t]:
            h.execute(f"ALTER TABLE {t} ADD COLUMN {c}")
    for c in ("rating", "days_off"):
        if c not in {q[1] for q in f.execute("PRAGMA table_info(features)")}:
            f.execute(f"ALTER TABLE features ADD COLUMN {c} REAL")
    f.execute("UPDATE features SET rating = 90, days_off = 20")
    h.execute("UPDATE runs SET ovr = (pos - 1) * 2.0, horse = horse_id, rpr = 110, rating = 90")
    h.execute("UPDATE races2 SET going = CASE WHEN CAST(substr(date, 9, 2) AS INTEGER) % 3 = 0 THEN 'Good' ELSE 'Soft' END")
    for c in (h, f):
        c.commit()
    cfg = SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--hotspot"])
    m.cmd_rules(cfg)
    t = capsys.readouterr().out
    assert "HOT FORM IN ITS CONDITIONS" in t and "THE FIRE MARK" in t and "GB 2026" not in t and "VERDICT" in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
    assert not h.execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    m.cmd_rules(cfg)
    m.cmd_rules(cfg)
    t = capsys.readouterr().out
    assert "opened for the first time" in t and "DOES NOT COUNT" in t
