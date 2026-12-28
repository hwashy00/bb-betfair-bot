import sqlite3
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

import numpy as np

from bbbot import livetest, nightrules as nr, steam
from bbbot.factors import SCHEMA
from bbbot.history import History

TYPES = (("Novices' Hurdle", "Hurdle", 0, "novices'"), ("Handicap Hurdle", "Hurdle", 1, "open handicap"), ("Handicap Chase", "Chase", 1, "open handicap"),
         ("Maiden Hurdle", "Hurdle", 0, "maiden"), ("Beginners' Chase", "Chase", 0, "beginners'"))
CRS = ("Exeter", "Taunton", "Ayr", "Sandown", "Plumpton", "Wetherby")


class Note:
    def send(self, _m):
        pass


def _hist(tmp, seed=3, today=60):
    """Two years of made-up racing up to yesterday, then `today` races for today with their results on file as well: nobody may use those."""
    r, h = np.random.default_rng(seed), History(str(tmp / "history.sqlite"))
    for s in SCHEMA:
        h.db.execute(s)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    H = [f"h{k}" for k in range(120)]
    h.db.executemany("INSERT INTO horsesire VALUES (?,?)", [(x, f"S{k % 6}") for k, x in enumerate(H)])
    day0, races = date.today(), []
    for k in range(700 + today):
        d = day0 if k >= 700 else day0 - timedelta(days=int(700 - k))
        nm, typ, hc, rt = TYPES[int(r.integers(0, 5))] if k >= 700 or k % 4 else ("X", "Flat", 0, "")
        crs, hs = CRS[int(r.integers(0, 6))], [H[i] for i in r.choice(120, 9, replace=False)]
        off = datetime.combine(d, time(12), timezone.utc) + timedelta(minutes=6 * (k - 700) if k >= 700 else 0)
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, hcap, going, dist, region, field, rtype) VALUES (?,?,?,?,?,?,'Soft',16.5,'GB',9,?)", (f"r{k}", d.isoformat(), off.isoformat(), crs, typ, hc, rt))
        for j, x in enumerate(r.permutation(hs)):
            nf = int(r.random() < 0.3)
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, sp, style) VALUES (?,?,?,?,?,?,?,?)",
                         (f"r{k}", x, f"Horse {x}", None if nf else j + 1, nf, None if nf else j * 5.0, float(r.choice([5, 9, 21, 34])), str(r.choice(list("FPPMMHHHH")))))
        if k >= 700:
            races.append((f"r{k}", nm, typ, crs, off, {x: float(np.round(np.exp(r.uniform(np.log(2.5), np.log(30))), 1)) for x in hs}))
    h.db.commit()
    return h, races, day0.isoformat()


def _both(tmp, seed):
    h, races, day = _hist(tmp, seed)
    got = nr.walk(h.db, {r[0]: r[5] for r in races}, {})
    for t in ("runs", "races2"):                                                       # the live code runs before today's results exist
        h.db.execute(f"DELETE FROM {t} WHERE race_id IN ({','.join('?' * len(races))})", [r[0] for r in races])
    cards = [dict(race_id=i, race_name=nm, type=typ, course=c, off_dt=off.isoformat(), going="Soft", distance_f="16.5", region="GB",
                  runners=[dict(horse_id=x, horse=f"Horse {x}") for x in px]) for i, nm, typ, c, off, px in races]
    mk = [dict(market_id=i, name=f"{nm} {typ}", venue=c, start=off, runners={k: f"Horse {x}" for k, x in enumerate(px)}) for i, nm, typ, c, off, px in races]
    book = {i: {"runners": {k: (p, 1.0) for k, p in enumerate(px.values())}} for i, *_r, px in races}
    lt = livetest.LiveTest(h.db, Note(), day, mk, cards)
    lt._step({"p30": mk}, lambda ids: {i: book[i] for i in ids})
    live, mine = defaultdict(set), defaultdict(set)
    for rule, mid, horse in h.db.execute("SELECT rule, market_id, horse FROM livetest WHERE rule NOT IN ('A','B')"):
        live[rule].add((mid, horse.split()[-1]))
    for k, rules in got.items():
        for x in rules:
            mine[x].add(k)
    return dict(live), dict(mine)


def test_the_same_bets_as_the_live_code(tmp_path):
    seen = set()
    for seed in range(3, 11):
        (tmp_path / str(seed)).mkdir()
        live, mine = _both(tmp_path / str(seed), seed)
        assert live == mine, seed
        seen |= set(mine)
    assert seen >= set("CDEFHJK")


def test_rule_g_and_i():
    st = dict(sire={"a": "S", "b": "T"}, agg={}, flat={"S": [30, 20], "T": [30, 5]}, placed=set(), last={"q0": 1}, style={}, jumps={})
    info = dict(code="H", hcap=False, going="Soft", dist=20.0, course="Taunton", rtype="juvenile")
    assert nr.picks(info, {"a": 6.0, "b": 6.0, "c": 6.0, "d": 6.0}, st, "2025-11-01", {})["G"] == ["a"]
    assert nr.picks(info, {"a": 12.0, "b": 6.0, "c": 6.0, "d": 6.0}, st, "2025-11-01", {})["G"] == []                 # over 8/1
    figs = {f"q{k}": [("2025-05-01", 0.5 * k, "sharp", False), ("2025-11-01", -9.0, "sharp", False), ("2023-05-01", -9.0, "sharp", False)] for k in range(4)}
    px = {f"q{k}": 6.0 for k in range(4)}
    assert nr.picks(info, px, st, "2025-11-01", figs)["I"] == []                                                      # quickest, but it won last time out
    assert nr.picks(info, px, dict(st, last={}), "2025-11-01", figs)["I"] == ["q0"]                                   # that day's and old times aren't used


def _b(seed, good=0.0, n=9000):
    r = np.random.default_rng(seed)
    p = np.exp(r.uniform(np.log(2.5), np.log(20), n))
    k = np.arange(n) // 9
    pick = r.random(n) < 0.06
    sp = p * np.exp(r.normal(0.1, 0.3, n)) / (1 + good * pick)
    b = dict(race=k.astype(str).astype(object), horse=np.arange(n).astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham"], object)[k % 6],
             bsp=np.maximum(sp, 1.1), won=r.random(n) < 1 / np.maximum(sp, 1.1), region=np.full(n, "GB", object), hcap=np.ones(n, int), main=p)
    return b, {(b["race"][i], b["horse"][i]): {"K"} | ({"C"} if i % 40 == 0 else set()) for i in np.flatnonzero(pick)}


def test_only_a_rule_that_beats_sp_passes():
    t = nr.report(*_b(1, 0.4), "x")
    assert "  K: PASSED" in t and "  C: TOO FEW" in t and "  D: TOO FEW" in t and "nan" not in t, t
    assert "  K: FAILED" in nr.report(*_b(2), "x")
    assert nr.report(*_b(1, 0.4), "x", "K").count("RULE ") == 1


def test_2026_needs_a_rule_named(tmp_path, monkeypatch):
    monkeypatch.setattr(steam, "FINAL", True)
    h = History(str(tmp_path / "history.sqlite"))
    assert "only opened for a rule that has passed" in nr.run(h, tmp_path)
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()


def test_runs_on_the_real_tables(tmp_path, monkeypatch):
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    c = sqlite3.connect(tmp_path / "history.sqlite")
    c.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    c.commit()
    c.close()
    t = nr.run(History(str(tmp_path / "history.sqlite")), tmp_path)
    assert "EVERY HORSE, 20/1 or shorter\n  2" in t.replace("  1", "  2") and "JUDGED" in t and t.count("TOO FEW") + t.count("FAILED") + t.count("PASSED") == 9
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in nr.run(History(str(tmp_path / "history.sqlite")), tmp_path, "K")


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    """28 Dec: every piece worked and the command still fell over, because nothing had ever run it."""
    import sys
    from types import SimpleNamespace

    from bbbot import __main__ as m
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    c = sqlite3.connect(tmp_path / "history.sqlite")
    c.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    c.commit()
    c.close()
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--nightrules"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "RULE K" in t and "JUDGED" in t and t.rstrip().endswith("FINISHED")
