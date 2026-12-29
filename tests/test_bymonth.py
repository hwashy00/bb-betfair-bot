import sys
from types import SimpleNamespace

import numpy as np

from bbbot import bymonth as bm, ownlive, ownsp


def _made(fade=0.0, n=6000):
    r = np.random.default_rng(4)
    days = np.array([f"2026-{m:02d}-{d:02d}" for m in (1, 2, 3, 4, 10, 11, 12) for d in range(1, 29)], object)[r.integers(0, 196, n)]
    best = np.exp(r.uniform(np.log(3), np.log(25), n))
    took = np.where(r.random(n) < 0.3, best, 0.0)
    late = np.array([d >= "2026-11-01" for d in days])
    sp = best / np.where(took > 0, 1.2 - fade * late, 0.87) * np.exp(r.normal(0, 0.05, n))
    return dict(day=days, race=np.array([f"{d}{k % 6}" for k, d in enumerate(days)], object), region=np.where(np.arange(n) % 4 == 0, "IRE", "GB").astype(object),
                best=best, took=took, sp=sp, won=r.random(n) < 1 / sp)


def test_a_fade_shows_and_a_steady_edge_doesnt():
    def by_month(t):
        rows = [ln for ln in t.split("\nBY MONTH\n")[1].split("\nBY SPELL")[0].strip().split("\n")]
        return {ln.split(":")[0].strip(): float(ln.split("worth ")[1].split("%")[0]) for ln in rows}
    a, b = by_month(bm.report(_made())), by_month(bm.report(_made(0.2)))
    assert list(a) == ["2026-01", "2026-02", "2026-03", "2026-04", "2026-10", "2026-11", "2026-12"] and all(17 < v < 23 for v in a.values())
    assert all(17 < b[m] < 23 for m in list(b)[:5]) and all(-3 < b[m] < 3 for m in ("2026-11", "2026-12"))
    t = bm.report(_made())
    assert "prices on file from 2026-01-01 to 2026-12-28" in t and "every horse -" in t and "2026-12-22 to 2026-12-28:" in t and "26 to 31 December 2025: only 0 bets" in t and "nan" not in t
    assert "TO LOOK AT ONLY" in t and "PASSED" not in t and "FAILED" not in t


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    monkeypatch.delenv("BB_ALLYEAR", raising=False)                               # the season only, as on the server
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--bymonth"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "  2025-04: " in t and "  2026-12: " in t and "2025-07" not in t and "autumn 2026 (25 Sept on): " in t and t.rstrip().endswith("FINISHED"), t
    assert "worth +3" in t and "every horse" in t                                   # the made-up world: the one horse rule L backs is 13.0 against an SP near 10
