import csv
import json
import sqlite3
import sys
import zlib
from types import SimpleNamespace

import numpy as np

from bbbot import eyerules as er
from bbbot import nochance as nc
from bbbot.careers import pack
from bbbot.factors import SCHEMA


def _r(day, pos=5, ovr=40.0, field=8, how="", track="galloping", ground="soft", jumps=True):
    return dict(race=day, day=day, jumps=jumps, course="Ayr", track=track, ground=ground, field=field, pos=None if how else pos, ovr=0.0 if pos == 1 else ovr, how=how)


def _n(runs, step=1, track="galloping", ground="soft"):
    return nc.no_chance(runs, "2027-01-02", track, ground, step)


def test_a_shocker():
    assert nc.shocker(_r("a", 7, 12.0, 7)) and nc.shocker(_r("a", 7, None, 7)) and nc.shocker(_r("a", 5, 30.0)) and nc.shocker(_r("a", how="PU"))
    assert not nc.shocker(_r("a", 7, 4.0, 7)) and not nc.shocker(_r("a", 5, 29.0)) and not nc.shocker(_r("a", 1, 0, 1)) and not nc.shocker(_r("a", 3, 12.0, 4))


def test_from_the_clouds_and_his_excuses():
    clouds = [_r("2025-11-01", 2, 3.0, 5), _r("2026-02-10", 6, 20.0, 6), _r("2026-10-24", 3, 10.0, 4, track="sharp", ground="good"), _r("2026-12-16", 7, 25.0, 7)]
    assert _n(clouds) and _n(clouds, 2)
    assert not _n(clouds, ground="good") and _n(clouds, 2, ground="good")              # soft isn't an excuse at step 2: it had run well on it
    assert not _n(clouds[1:], 2, ground="good") and not _n(clouds, track="stiff")     # never run well on soft, so it is
    a, b, c = (_r(f"2026-1{i}-01") for i in range(3))
    good = _r("2026-09-01", 1)
    assert _n([a, b, c]) and not _n([b, c]) and _n([good, b, c]) and not _n([good, good | dict(day="2026-09-02"), c])
    fall = _r("2026-12-20", how="F")
    assert _n([good, b, c, fall]) and not _n([b, c, fall]) and not _n([b, c, _r("2026-12-20", how="?")])    # skipped, so the run before is used, and there have to be three left
    assert _n([good, a, _r("2026-12-20", how="PU")]) and not _n([good, b, _r("2027-01-02")]) and not _n([a, b, c], ground="?")
    assert nc.soft("Heavy") == nc.soft("Soft, Good to Soft in places") == "soft" and nc.soft("Good to Soft") == "good"


def _rows(seed, bad=0.0, n=2600, share=0.12):
    r, out = np.random.default_rng(seed), []
    for i in range(n):
        s1 = bool(r.random() < share)
        took = float(np.exp(r.uniform(np.log(5), np.log(20))))
        bsp = max(took / (1.25 - bad * s1) * float(np.exp(r.normal(0, 0.3))), 1.02)
        out.append(dict(race=f"r{i}", horse=f"h{i}", name=f"H{i}", day=f"{2025 + i % 2}-11-01", region="GB", n=8, lost=False, cut=0.0, ours=7.0, took=took, paid=took, bsp=bsp, won=bool(r.random() < 1 / bsp), s1=s1, s2=s1 or r.random() < 0.1, top=bool(r.random() < 0.2)))
    return out


def test_passes_only_when_they_are_worse():
    t, step = nc.report(_rows(1, 0.25))
    assert "VERDICT (written down before running): NO-CHANCERS ARE WORSE BETS" in t and step == 1 and "nan" not in t, t
    assert sum("ARE WORSE BETS" in nc.report(_rows(s))[0] for s in range(30)) <= 2
    assert nc.report(_rows(2, share=0.04))[1] == 2 and nc.report(_rows(3, n=300)) [1] == 0 and "TOO FEW" in nc.report(_rows(3, n=300))[0]


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from bbbot import deepdive
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for s in SCHEMA:
        h.execute(s)
    h.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, day TEXT, raw TEXT)")
    h.execute("CREATE TABLE oldraces (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    h.execute("CREATE TABLE careers (horse_id TEXT PRIMARY KEY, fetched TEXT, n INTEGER, raw TEXT)")
    bets = [{k: v for k, v in r.items() if k not in ("name", "s1", "s2", "top")} for r in _rows(4, n=1600)]
    want = set()
    for i, b in enumerate(bets):
        h.execute("INSERT INTO races2 (race_id, date, course, type, going, dist, field, wmax, wmin) VALUES (?,?,'Ayr','Chase','Soft',16,8,166,150)", (b["race"], b["day"]))
        h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, wt) VALUES (?,?,?,3,0,2,?)", (b["race"], b["horse"], b["horse"].upper(), 166 if i % 6 == 0 else 155))
        own, kind = [], i // 2 % 4          # 0 = two pulled up, 1 = one pulled up and a fall, 2 = two pulled up on good, 3 = fine
        for j, d in enumerate(("2025-07-20", "2025-08-20", "2025-09-20", "2025-10-20")):
            rid, end = f"p{i}_{j}", {0: ("PU", "PU"), 1: ("PU", "F"), 2: ("PU", "PU"), 3: ("3", "3")}[kind][j - 2] if j > 1 else "3"
            h.execute("INSERT INTO races2 (race_id, date, course, type, going, dist, field) VALUES (?,?,'Ayr','Chase',?,16,8)", (rid, d, "Good" if kind == 2 and j > 1 else "Heavy"))
            h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,?,?)", (rid, b["horse"], b["horse"].upper(), None if end.isalpha() else 3, int(end.isalpha()), None if end.isalpha() else 12.0))
            raw = json.dumps(dict(runners=[dict(horse_id=b["horse"], position=end)]))
            if i % 3:          # the other third of horses only have their own career record
                h.execute(*(("INSERT INTO races VALUES (?,?,?)", (rid, d, raw)) if j % 2 else ("INSERT INTO oldraces VALUES (?,?,?)", (rid, d, zlib.compress(raw.encode())))))
            own.append(dict(json.loads(raw), race_id=rid))
        h.execute("INSERT INTO careers VALUES (?,?,?,?)", (b["horse"], "", 4, pack(own)))
        if kind == 0:
            want.add(b["horse"].upper())
    h.commit()
    (tmp_path / "lbets.json").write_text(json.dumps(bets))
    (tmp_path / "clouds.json").write_text(json.dumps([dict(race=b["race"], horse=b["horse"].upper()) for b in bets[:460]]))
    sent = []
    monkeypatch.setattr(er, "collect", lambda *_a: 1 / 0)          # the saved bets are used
    monkeypatch.setattr(deepdive, "send", lambda _t, _c, p, cap, mime: sent.append(p.name) or True)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--nochance"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), telegram_token="x", telegram_chat_id="y"))
    t = capsys.readouterr().out
    assert "NO-CHANCERS, ON RULE L'S LIST" in t and "VERDICT" in t and "nan" not in t and t.rstrip().endswith("FINISHED") and "AGAINST HIS 15 CALLS" in t and "PU 2000 · F 400\n" in t and "cannot tell" not in t, t
    s = list(csv.reader(open(tmp_path / "no_chancers.csv")))
    assert sent == ["no_chancers.csv"] and {r[0] for r in s[1:]} == want and "2025-10-20 Ayr soft PU" in s[1][4]
