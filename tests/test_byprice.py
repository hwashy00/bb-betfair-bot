import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import byprice as bp, ownlive, ownsp
from tests.test_nowlist import _made


def test_by_the_price_taken():
    x = _made(16000)
    r = np.random.default_rng(2)
    x["ours"] = np.exp(r.uniform(np.log(2.5), np.log(14), len(x["ours"])))
    x["main"] = np.where(np.isnan(x["main"]), np.nan, x["ours"] * 1.4)
    x["bsp"] = np.where(x["ours"] * 1.4 >= 15.0, x["ours"] * 1.4 * 1.1, x["ours"] * 1.4 / 1.2)      # the big prices drift, the rest shorten
    t = bp.report(x)
    def worth(lab, part):
        ln = [u for u in t.split(f"\n{part}\n")[1].split("\n") if u.startswith(f"  {lab}:")][0]
        return float(ln.split("worth ")[1].split("%")[0])
    for part in ("2025", "2026", "BOTH YEARS"):
        assert worth("14/1 to 20/1", part) < -8 and all(19 < worth(b, part) < 21 for b in ("under 5/1", "5/1 to 9/1", "10/1 to 13/1"))
    n = lambda lab: int([u for u in t.split("\nBOTH YEARS\n")[1].split("\n") if u.startswith(f"  {lab}:")][0].split(": ")[1].split(" bets")[0])  # noqa: E731
    assert sum(n(b) for b, *_ in bp.BANDS) == n("the whole list") and "TO LOOK AT ONLY" in t and "nan" not in t and "PASSED" not in t
    assert "GB Class 4-5: " in t.split("14/1 to 20/1 only")[1] and "Ireland: " in t.split("14/1 to 20/1 only")[1]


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
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--byprice"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "\n2025\n" in t and "\n2026\n" in t and "BOTH YEARS" in t and "14/1 to 20/1" in t and t.rstrip().endswith("FINISHED"), t
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
