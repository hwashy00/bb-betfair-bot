import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import bybreak as bb, ownlive, ownsp
from tests.test_nowlist import _made
from tests.test_ownsp import _files


def _x(worse, n=16000):
    x, r = _made(n), np.random.default_rng(4)
    x["off"] = r.choice([20.0, 45.0, 90.0, 200.0, np.nan], n, p=[0.4, 0.25, 0.15, 0.18, 0.02])
    x["jump_off"] = np.where(r.random(n) < 0.1, 300.0, x["off"])
    p = x["ours"] * 1.4
    x["bsp"] = p / 1.2 * np.where(np.isin(x["day"].astype("U4"), worse) & (np.nan_to_num(x["off"]) >= 60), 1.2, 1) * np.exp(r.normal(0, 0.15, n))
    return x


def test_only_a_yes_when_both_years_say_so():
    t = bb.report(_x(("2025", "2026")))
    assert "IN BOTH YEARS: YES" in t and "nan" not in t and "PASSED" not in t and "TO LOOK AT ONLY" in t, t
    assert "IN BOTH YEARS: NO" in bb.report(_x(("2025",))) and "IN BOTH YEARS: NO" in bb.report(_x(())) and "TOO FEW TO SAY" in bb.report(_x((), 160))
    both = t.split("\nBOTH YEARS\n")[1].split("\n")
    n = lambda lab: int([u for u in both if u.startswith(f"  {lab}:")][0].split(": ")[1].split(" bets")[0])  # noqa: E731
    assert sum(n(b) for b, *_ in bb.BANDS) + n("no run on file") == n("the whole list") and n("off 60 to 119 days") + n("off 120 days or more") == n("ALL off 60 days or more")


def test_days_off_counts_the_flat_and_never_today_or_later(tmp_path):
    _f, h = _files(tmp_path)
    for rid, d, typ in (("a", "2025-01-01", "Hurdle"), ("b", "2025-09-20", "Flat"), ("c", "2025-10-10", "Chase"), ("d", "2025-11-10", "Hurdle")):
        h.execute("INSERT INTO races2 (race_id, date, off, type, region) VALUES (?,?,?,?,'GB')", (rid, d, d, typ))
        h.execute("INSERT INTO runs (race_id, horse_id) VALUES (?,'h')", (rid,))
    h.commit()
    any_, jump = bb.days_off(str(tmp_path / "history.sqlite"), ["c", "a", "c"], ["h", "h", "new"], ["2025-10-10", "2025-01-01", "2025-10-10"])
    assert any_[0] == 20 and jump[0] == 282 and np.isnan(any_[1:]).all() and np.isnan(jump[1:]).all()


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
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--bybreak"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "\n2025\n" in t and "\n2026\n" in t and "off under 60 days: " in t and t.rstrip().endswith("FINISHED"), t
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
