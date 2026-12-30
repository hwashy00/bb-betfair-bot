import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import bygap as bg, ownlive, ownsp


def _rows(big, n=3000, seed=0):
    """big = {year: how much more a 50%+ bet is worth}; dearer horses are worth more anyway, and gaps are bigger on them."""
    r, out = np.random.default_rng(seed), []
    for k in range(n):
        y, took = 2025 + (k // 2) % 2, float(np.exp(r.uniform(np.log(4), np.log(21))))
        gap = 1.25 + r.exponential(0.12 + 0.02 * took)
        w = 0.1 + 0.08 * np.log(took) + (big[y] if gap >= 1.5 else 0) + r.normal(0, 0.3)
        out.append(dict(race=f"r{k // 2}", horse=f"h{k}", day=f"{y}-11-{1 + k // 2 % 28:02d}", region="GB" if k % 5 else "IRE", took=took, paid=took, ours=took / gap, bsp=took / (1 + max(w, -0.8)), won=r.random() < 1 / took))
    return out


def test_only_a_yes_when_both_years_say_so_at_like_prices():
    t = bg.report(_rows({2025: 0.15, 2026: 0.15}))
    assert "BOTH YEARS: YES" in t and "nan" not in t and "PASSED" not in t and "TO LOOK AT ONLY" in t and "bets a day: the whole list" in t, t
    assert "BOTH YEARS: NO" in bg.report(_rows({2025: 0.15, 2026: 0.0})) and "TOO FEW TO SAY" in bg.report(_rows({2025: 0, 2026: 0}, 60))
    assert sum("BOTH YEARS: YES" in bg.report(_rows({2025: 0, 2026: 0}, seed=s)) for s in range(10)) == 0       # dearer horses alone don't earn it
    n = lambda lab: int([u for u in t.split("\nBOTH YEARS\n")[1].split("\n") if u.startswith(f"  {lab}:")][0].split(": ")[1].split(" bets")[0])  # noqa: E731
    assert sum(n(b) for b, *_ in bg.BANDS) == n("the whole list") == 3000 and n("the whole list") - n("25% to 50% bigger") == n("ALL 50% OR MORE")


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
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--bygap"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "the whole list: 433 bets" in t and "ALL 50% OR MORE" in t and t.rstrip().endswith("FINISHED"), t
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
