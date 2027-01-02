import random
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from bbbot import dartsbf, dartsmc
from bbbot import modusform as F


def _league(path=":memory:", noise=0.0, hot=0.0, seed=1):
    """60 players, 6 a day playing each other once. noise = how wrong Betfair is about who's good; hot = a real swing in form from week to week that Betfair can't see."""
    r, db = random.Random(seed), sqlite3.connect(path)
    dartsbf.ensure(db)
    dartsmc.ensure(db)
    skill = {f"Al {chr(97 + i // 26)}{chr(97 + i % 26)}x": r.gauss(0, 0.6) for i in range(60)}
    wrong, form, k = {p: r.gauss(0, noise) for p in skill}, dict.fromkeys(skill, 0.0), 0
    for y in range(2020, 2027):
        for m in range(1, 13):
            for d in range(1, 22):
                if d % 7 == 1:
                    form = {p: r.gauss(0, hot) for p in skill}
                six, slot = r.sample(list(skill), 6), 0
                for i in range(6):
                    for j in range(i):
                        a, b, day = six[i], six[j], f"{y}-{m:02d}-{d:02d}"
                        p = 1 / (1 + np.exp(-(skill[a] + form[a] - skill[b] - form[b])))
                        q = 1 / (1 + np.exp(-(skill[a] + wrong[a] - skill[b] - wrong[b])))
                        w, k, t = int(r.random() < p), k + 1, f"{day}T{9 + slot // 3:02d}:{slot % 3 * 20:02d}+00:00"
                        slot += 1
                        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,?)", (f"1.{k}", str(k), "MATCH_ODDS", day, t, t, f"{a} v {b}", "Match Odds", "GB", 0))
                        for s, (n, c, won) in enumerate(((a, q, w), (b, 1 - q, 1 - w))):
                            db.execute("INSERT INTO dbf_run VALUES (?,?,?,?,?,?,?,?,?,?,?)", (f"1.{k}", s, n, 0, won, round(1 / c, 2), t, None, round(1 / c, 2), t, 5))
    db.commit()
    return db


@pytest.fixture(scope="module")
def sharp():
    return _league()


def test_learns_who_is_good_but_doesnt_beat_a_right_price(sharp):
    t = F.run(sharp)
    pc = lambda n: float(t.split(f"  {n}: ")[1].split(" · ")[1].rstrip("%"))  # noqa: E731
    assert pc("LONG RATING") > 60 and pc("LAST 40") > pc("LAST 5") and "NOT GOOD ENOUGH YET - 2026 stays shut" in t and "nan" not in t and "· 2026" not in t, t


def test_passes_when_betfair_has_them_wrong():
    t = F.run(_league(noise=0.7))
    assert "PASSED - next, 2026, once" in t and "better than the price alone" in t, t


def test_the_last_5_wins_when_form_is_what_matters():
    t = F.run(_league(hot=1.6, seed=3))
    pc = lambda n: float(t.split(f"  {n}: ")[1].split(" · ")[1].rstrip("%"))  # noqa: E731
    assert pc("LAST 5") > pc("LAST 40") + 2 and "<- THE LOT" in t, t


def test_only_knows_what_had_happened(sharp):
    """Turn every result from June 2024 on upside down: nothing before it may move."""
    a = sqlite3.connect(":memory:")
    sharp.backup(a)
    a.execute("UPDATE dbf_run SET won = 1 - won WHERE market_id IN (SELECT market_id FROM dbf WHERE day >= '2024-06-01')")
    ms = [[m | dict(modus=True, session=m["day"]) for m in F.matches(d)] for d in (sharp, a)]
    x, y = ({m["id"]: m["f"] for m in F.walk(v, {}, 20) if m["day"] < "2024-06-01"} for v in ms)
    assert x == y and len(x) > 5000


def test_swapping_the_players_swaps_the_answer():
    ms = [dict(id=str(i), p=["a", "b"] if i % 3 else ["b", "a"], won=[1, 0] if i % 2 else [0, 1], day=f"2024-01-{1 + i // 5:02d}", session=f"2024-01-{1 + i // 5:02d}", modus=True) for i in range(40)]
    f = F.walk(ms, {"a": [("2023-12-01", 90.0)] * 4, "b": [("2023-12-01", 80.0)] * 4}, 20)
    g = F.walk([m | dict(p=m["p"][::-1], won=m["won"][::-1]) for m in ms], {"a": [("2023-12-01", 90.0)] * 4, "b": [("2023-12-01", 80.0)] * 4}, 20)
    assert len(f) == 35 and all(abs(x["f"][c] + y["f"][c]) < 1e-9 for x, y in zip(f, g) for c in x["f"]) and abs(abs(f[0]["f"]["average"]) - 1) < 1e-9


def test_the_command_itself(tmp_path, monkeypatch, capsys, sharp):
    from bbbot import __main__ as m
    with sqlite3.connect(tmp_path / "darts.sqlite") as d:
        sharp.backup(d)
    monkeypatch.setattr(sys, "argv", ["bbbot", "dartsmodus", "--model"])
    monkeypatch.delenv("BB_FINAL", raising=False)
    go = lambda: m.cmd_dartsmodus(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"))) or capsys.readouterr().out  # noqa: E731
    assert go().rstrip().endswith("FINISHED") and not d.execute("SELECT 1 FROM sqlite_master WHERE name = 'lock_opens'").fetchone()
    monkeypatch.setenv("BB_FINAL", "1")
    assert "2026 opened for the first time" in go() and "ALREADY OPENED" in go()
