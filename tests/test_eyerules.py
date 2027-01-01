import json
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import eyerules as er
from bbbot.factors import SCHEMA


def _r(day, pos=5, ovr=20.0, track="sharp", ground="good", dist=20.0, jumps=True):
    return dict(day=day, jumps=jumps, track=track, ground=ground, dist=dist, pos=pos, ovr=0.0 if pos == 1 else ovr)


def _j(runs, day="2026-01-10", track="sharp", ground="good", dist=20.0, age=7):
    return {k for k, v in er.judge(runs, day, track, ground, dist, age).items() if v}


def test_his_reasons():
    good = _r("2025-06-01", 2, 2.0)
    assert _j([good, _r("2025-12-01"), _r("2025-12-20")]) == {"form"}
    assert _j([good, _r("2025-12-01"), _r("2025-12-20", None, None)]) == {"form"}                            # pulled up is poor too
    assert _j([good, _r("2025-12-01", ovr=14.0), _r("2025-12-20")]) == set()
    assert _j([good, _r("2025-12-01", track="stiff"), _r("2025-12-20")]) == set()                             # never run well at a stiff track, and it isn't one tomorrow
    assert _j([_r("2025-05-01", 1, 0, track="stiff"), good, _r("2025-12-01", track="stiff"), _r("2025-12-20")]) == {"form"}      # it had, so no excuse
    assert _j([good, _r("2025-12-01", ground="soft"), _r("2025-12-20")]) == set()
    assert _j([_r(f"2025-1{i}-01", 4, 9.0) for i in range(3)], day="2025-12-20") == {"ground"}                  # three goes on good, never closer than 9 lengths
    assert _j([good, _r("2025-12-20")], age=10) == {"old"} and _j([good, _r("2025-12-20", 3, 4.0)], age=12) == set()
    assert _j([_r("2025-01-01", 5, 9.0), _r("2025-01-20", 2, 1.0), _r("2025-09-01", 5, 9.0)]) == {"brk"}      # its one good run came 19 days after another
    assert _j([_r("2025-01-01", 2, 1.0), _r("2025-09-01", 5, 9.0)]) == set()                                  # ran well first time out
    assert _j([good, _r("2026-01-01", 3, 4.0)], dist=22.0) == {"trip"} and _j([good, _r("2026-01-01", 3, 4.0)], dist=21.5) == set()
    assert _j([]) == set() and _j([_r("2026-01-10")]) == set()                                                # the day itself isn't known


def _rows(seed, bad=0.0, n=2600):
    r = np.random.default_rng(seed)
    out = []
    for i in range(n):
        f = {k: bool(r.random() < 0.08) for k, _l in er.REASONS}
        took = float(np.exp(r.uniform(np.log(5), np.log(20))))
        bsp = max(took / (1.25 - bad * any(f.values())) * float(np.exp(r.normal(0, 0.3))), 1.02)
        out.append(dict(race=f"r{i}", horse=f"h{i}", name=f"H{i}", day=f"{2025 + i % 2}-11-01", region="GB", n=8, lost=False, cut=0.0, ours=7.0, took=took, paid=took, bsp=bsp, won=bool(r.random() < 1 / bsp), **f))
    return out


def test_passes_only_when_his_eye_adds_something():
    t = er.report(_rows(1, 0.15))
    assert "HIS EYE WORKS - a cross on the list" in t and "nan" not in t, t
    assert "HIS EYE WORKS - LEAVE THEM OUT" in er.report(_rows(2, 0.45))
    assert sum("HIS EYE WORKS" in er.report(_rows(s)) for s in range(30)) <= 2 and "TOO FEW TO JUDGE" in er.report(_rows(3, n=300))


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    h, asked = sqlite3.connect(tmp_path / "history.sqlite"), []
    for s in SCHEMA:
        h.execute(s)
    bets = [dict({k: v for k, v in r.items() if k not in ("name", *(k for k, _l in er.REASONS))}, won=np.bool_(r["won"]), ours=np.float64(7)) for r in _rows(4, n=600)]
    for i, b in enumerate(bets):
        h.execute("INSERT INTO races2 (race_id, date, course, type, going, dist) VALUES (?,?,'Taunton','Hurdle','Good',?)", (b["race"], b["day"], 24 if i % 5 == 0 else 18))
        h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, age) VALUES (?,?,?,3,0,2,?)", (b["race"], b["horse"], b["horse"].upper(), 11 if i % 7 == 0 else 6))
        for j, d in enumerate(("2025-09-20", "2025-10-20")):
            h.execute("INSERT INTO races2 (race_id, date, course, type, going, dist) VALUES (?,?,'Taunton','Hurdle','Good',18)", (f"p{i}_{j}", d))
            h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, age) VALUES (?,?,?,6,0,?,6)", (f"p{i}_{j}", b["horse"], b["horse"].upper(), 25.0 if (i + j) % 3 else 3.0))
    h.execute("CREATE TABLE races (race_id TEXT, day TEXT, raw TEXT)")
    h.execute("INSERT INTO races VALUES ('a','2024-01-01',?)", (json.dumps(dict(runners=[dict(horse_id=b["horse"], sire="S", dam="D", damsire="G") for b in bets])),))
    h.commit()
    (tmp_path / "clouds.json").write_text(json.dumps([dict(race=b["race"], horse=b["horse"].upper()) for b in bets[:460]]))
    monkeypatch.setattr(er, "collect", lambda *_a: asked.append(1) or (bets, []))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--eyerules"])
    from bbbot import deepdive
    sent = []
    monkeypatch.setattr(deepdive, "send", lambda _t, _c, p, cap, mime: sent.append(p.name) or True)
    for _ in range(2):
        m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), telegram_token="x", telegram_chat_id="y"))
        t = capsys.readouterr().out
        assert "HARRY'S EYE AS RULES" in t and "VERDICT" in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
    assert len(asked) == 1 and "of 15" in t.split("DO THE RULES MATCH")[1] and "asking the breeding" in t and "SP" not in t.split("DO THE RULES MATCH")[1]
    import csv
    s = list(csv.reader(open(tmp_path / "crossed_off_by_the_rules.csv")))
    assert len(s) == 601 and sent == ["crossed_off_by_the_rules.csv"] * 2 and {"yes", "no"} == {r[0] for r in s[1:]} and all((r[0] == "yes") == bool(r[1]) for r in s[1:]) and sum(r[13] == "WON" for r in s) == sum(bool(b["won"]) for b in bets)
