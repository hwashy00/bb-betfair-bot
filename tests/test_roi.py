import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import ownlive, ownsp, roi


def _r(k, won, paid=5.0, region="GB", year=2025):
    return dict(race=f"r{year}{region}{k}", horse="h", day=f"{year}-11-{1 + k % 28:02d}", region=region, won=won, took=paid + 1, paid=paid, bsp=4.0)


def test_the_sums():
    rows = [_r(k, k % 4 == 0) for k in range(40)] + [_r(k, k % 5 == 0, year=2026) for k in range(40)] + [_r(k, False, region="IRE", year=y) for y in (2025, 2026) for k in range(40)]
    t = roi.report(rows)
    a = t.split("\nGB CLASS 4-5\n")[1].split("\n")
    assert a[0].startswith("  2025: 40 bets · 10 won (25%) · ROI +25.0%") and "£5 on each £+50 · same horses at SP +0.0% · worth v SP +25.0%" in a[0]
    assert a[1].startswith("  2026: 40 bets · 8 won (20%) · ROI +0.0%") and a[2].startswith("  both years: 80 bets · 18 won (22%) · ROI +12.5%")
    assert "  both years: 80 bets · 0 won (0%) · ROI -100.0%" in t.split("\nIRELAND\n")[1] and "nan" not in t and "TO LOOK AT ONLY" in t and "PASSED" not in t
    assert "14/1 to 20/1: too few (n0)" in t and "5/1 to 9/1: 80 bets" in t and "months in profit: " in t


def test_the_rough_patches():
    rows = [dict(_r(0, w), race=f"r{k:03d}", day=f"2025-11-{1 + k // 10:02d}") for k, w in enumerate([True] * 10 + [False] * 30 + [True] * 10)]
    t = roi.report(rows)
    assert "longest run of losers: about 30" in t and "biggest fall from a high point: 30 bets' worth (£150" in t and "months in profit: 1 of 1" in t
    assert "any 41 bets in a row (what the live list has had): lost money 0%" in t


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("UPDATE features SET cls = 9")
    f.commit()
    f.close()
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--roi"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "ACTUAL PROFIT AND LOSS" in t and "  2025: 433 bets" in t and "  2026: " in t and t.rstrip().endswith("FINISHED"), t
    assert np.isfinite(float(t.split("ROI ")[1].split("%")[0]))
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
