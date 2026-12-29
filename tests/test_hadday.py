import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import hadday as hd, ownlive, ownsp
from bbbot.factors import SCHEMA


def _made(seed, flag=0.0, n=4000):
    r = np.random.default_rng(seed)
    ours, over = np.exp(r.uniform(np.log(3), np.log(14), n)), 1.25 * np.exp(r.exponential(0.15, n))
    main = np.minimum(ours * over, 21.0)
    L = dict(sp=np.exp(r.uniform(np.log(2), np.log(30), n)), beaten=r.uniform(0, 30, n), dnf=r.random(n) < 0.15, front=r.random(n) < 0.4, second=np.zeros(n, bool),
             hot=np.zeros(n, bool), has=np.ones(n, bool))
    L["beaten"][L["dnf"]] = np.nan
    L["hot"][:40] = True
    red = (L["sp"] <= 6) & (L["dnf"] | (np.nan_to_num(L["beaten"], nan=-1) >= 10)) & ~L["hot"]
    sp = main / (1.2 + flag * red) * np.exp(r.normal(0, 0.35, n))
    k = np.arange(n) // 2
    x = dict(race=k.astype(str).astype(object), horse=np.arange(n).astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)[k % 8],
             day=np.full(n, "2025-11-01", object), region=np.full(n, "GB", object), ours=ours, bookie=main, bsp=sp, won=r.random(n) < 1 / sp, six=main, any=main, big=main, main=main.copy())
    x["main"][::10] = np.nan
    return x, L


def test_passes_only_for_a_real_red_flag():
    t = hd.report(*_made(1, -0.3), "x")
    assert t.endswith("red flag: PASSED") and "3600 bets" in t and "nan" not in t and "10+ lengths (n" in t and "let off, second to a horse that has won since:" in t, t
    assert sum(hd.report(*_made(s), "x").endswith("PASSED") for s in range(20)) <= 2
    assert hd.report(*_made(2, 0.3), "x").endswith("FAILED")
    assert "TOO FEW TO JUDGE" in hd.report(*_made(3, -0.3, 600), "x")


def test_the_last_run_over_jumps_and_the_let_off(tmp_path):
    db = sqlite3.connect(tmp_path / "h.sqlite")
    for s in SCHEMA:
        db.execute(s)
    races = [("a", "2025-10-01", "Hurdle"), ("b", "2025-10-20", "Flat"), ("c", "2025-11-05", "Chase"), ("w", "2025-10-25", "Hurdle"), ("late", "2025-11-20", "Hurdle")]
    db.executemany("INSERT INTO races2 (race_id, date, off, type) VALUES (?,?,?,?)", [(r, d, d, t) for r, d, t in races])
    runs = [("a", "x", 2, 0, 12.0, 4.5, "F"), ("a", "star", 1, 0, 0.0, 3.0, "H"), ("a", "y", 5, 0, 30.0, 9.0, "H"), ("a", "z", None, 1, None, 5.0, "P"),
            ("b", "x", 1, 0, 0.0, 2.0, None), ("c", "x", 1, 0, 0.0, 2.5, "F"), ("w", "star", 1, 0, 0.0, 2.0, "P"), ("late", "star", 1, 0, 0.0, 2.0, "P")]
    db.executemany("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, sp, style) VALUES (?,?,?,?,?,?,?)", runs)
    L = hd.last_runs(db, ["x", "x", "x", "y", "z", "new"], ["2025-11-01", "2025-10-24", "2025-11-10", "2025-11-01", "2025-11-01", "2025-11-01"])
    assert list(L["sp"][:2]) == [4.5, 4.5] and list(L["beaten"][:3]) == [12.0, 12.0, 0.0]         # the Flat run in between isn't a run over jumps
    assert list(L["hot"]) == [True, False, False, False, False, False]                          # second to 'star', who won again on 25 Oct: before 1 Nov, not before 24 Oct
    assert L["when"][0] == "2025-10-01" and L["pos"][0] == 2 and L["when"][2] == "2025-11-05" and L["when"][5] == ""
    assert L["front"][0] and not L["front"][3] and L["dnf"][4] and np.isnan(L["beaten"][4]) and list(L["has"]) == [True] * 5 + [False]


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--hadday"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "FANCIED LAST TIME AND FLOPPED" in t and "100% with a last run on file" in t and "TOO FEW TO JUDGE" in t and t.rstrip().endswith("FINISHED"), t
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()


def test_the_list_to_check_by_eye(tmp_path):
    db = sqlite3.connect(tmp_path / "h.sqlite")
    for s in SCHEMA:
        db.execute(s)
    x, L = _made(1, -0.3, 400)
    L["when"], L["where"], L["pos"] = np.full(400, "2025-10-01", object), np.full(400, "Ayr", object), np.where(L["dnf"], np.nan, 5.0)
    db.executemany("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,?,0)", [(r, h, f"Horse {h}", 1 + int(h) % 3) for r, h in zip(x["race"], x["horse"])])
    t = hd.show(db, x, L)
    red = hd.flagged(x, L)
    assert f"25 OF THE {int(red.sum())} RED-FLAG BETS" in t and t.count("  last run: 1 Oct 2025 Ayr, SP ") == 25 and t.count("  took ") == 25 and "nan" not in t, t
    names = [ln.split(" - Horse ")[1] for ln in t.split("\n") if " - Horse " in ln]
    assert len(set(names)) == 25 and all(red[int(n)] for n in names) and hd.show(db, x, L) == t          # every one a red-flag bet; the same 25 each time
    assert "didn't finish" in t and "beaten " in t and "WON" in t


def test_the_list_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    c = sqlite3.connect(tmp_path / "history.sqlite")
    c.execute("UPDATE runs SET sp = 3.0, ovr = 15.0, horse = 'Dobbin' WHERE horse_id = 'h4'")       # the horse rule L backs there: fancied and well beaten every time
    c.commit()
    c.close()
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--hadday", "--sample"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "RED-FLAG BETS, picked at random" in t and t.count(" - Dobbin") == 25 and "SP 3, beaten 15 lengths, finished 5" in t and t.rstrip().endswith("FINISHED"), t


def test_the_spread_shows_when_a_few_bets_carry_the_average(tmp_path):
    db = sqlite3.connect(tmp_path / "h.sqlite")
    for s in SCHEMA:
        db.execute(s)
    x, L = _made(1, 0.0, 400)
    bet = np.flatnonzero(~np.isnan(x["main"]))
    x["bsp"][bet] = x["main"][bet] * 1.1                                  # every bet drifts 10% ...
    x["bsp"][bet[:10]] = x["main"][bet[:10]] / 4                          # ... but ten of them we took at four times the SP
    db.executemany("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,1,0)", [(x["race"][i], x["horse"][i], f"Mover {i}") for i in bet[:10]])
    t = hd.spread(db, x, L)
    n = len(bet)
    assert f"ALL RULE L'S BETS: {n} bets · average {(10 * 2 - (n - 10) / 11) / n:+.1%} · the middle bet -9.1% · went off shorter {10 / n:.0%}" in t, t
    assert "without the 10 biggest shorteners: -9.1%" in t and "took 3 times the SP or more (counted as 3 times): 10" in t and "we took double the SP or more: 10 (" in t
    assert t.count(" - Mover ") == 10 and "· WON" in t and "THE RED-FLAG BETS" in t and "nan" not in t


def test_the_spread_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--hadday", "--spread"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "ALL RULE L'S BETS: " in t and "THE 10 BIGGEST SHORTENERS OF ALL" in t and t.rstrip().endswith("FINISHED"), t
