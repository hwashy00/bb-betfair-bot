import json
import sqlite3
import zlib

import numpy as np

from bbbot import ownlive, ownsp, rank10 as rk, steam
from tests.test_forgotten import _world


def test_racecard_facts():
    raw = zlib.compress(json.dumps({"runners": [{"horse_id": "a", "wind_surgery_run": "1", "prev_trainers": [{"trainer": "Old", "change_date": "2025-06-01"}]}, {"horse_id": "b"}]}).encode())
    assert rk.carded(raw, "a", "2025-04-09") == (True, True) and rk.carded(raw, "a", "2025-07-01") == (True, False)      # moved, but has run since
    assert rk.carded(raw, "b", "2025-04-09") == rk.carded(raw, "zz", "") == rk.carded(b"junk", "a", "") == (False, False)


def test_only_main_bookies_and_prices_we_would_take():
    best, share, above = rk.facts({"Coral": 9.0, "Betfred": 6.0, "Tiny Bets": 19.0, "Sky Bet": 34.0}, 6.0)
    assert best == 9.0 and abs(share - 2 / 3) < 1e-9 and above == above
    assert rk.facts({"Tiny Bets": 9.0}, 5.0) is None and rk.facts({"Coral": 26.0}, 5.0) is None


def test_ten_a_day():
    day = np.array(["a"] * 15 + ["b"] * 4, object)
    bet, by = np.ones(19, bool), np.arange(19.0)
    bet[14] = False
    got = rk.ten(day, bet, by)
    assert list(np.flatnonzero(got)) == [*range(4, 14), 15, 16, 17, 18]


def _made(seed, matters, n_days=70, a_day=60):
    """60 horses a day 10%+ too big. SP follows the gap a little, and good old form a lot if it `matters`."""
    r = np.random.default_rng(seed)
    n = n_days * a_day
    over, X = np.exp(r.uniform(np.log(1.1), np.log(1.7), n)), np.zeros((n, len(rk.NAMES)))
    best = np.exp(r.uniform(np.log(5), np.log(18), n))
    X[:, 0], X[:, 1], X[:, 2], X[:, 5] = np.log(over), np.log(best), r.random(n) < 0.3, r.random(n)
    edge = 0.2 * X[:, 0] + (0.35 * X[:, 2] if matters else 0)
    tracks = np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)
    race = np.arange(n) // 2
    return dict(race=race.astype(str).astype(object), course=tracks[race % 8], day=np.array([f"2025-11-{k // a_day:03d}" for k in range(n)], object), best=best, bsp=best / np.exp(edge + r.normal(0, 0.45, n)),
                won=r.random(n) < 0.1, over=over, X=X, card=np.ones(n, bool))


def test_passes_only_when_there_is_more_to_it_than_the_gap():
    from bbbot.backed import halves

    def go(x):
        h = halves(x["course"])
        assert 0 < h.sum() < len(h)
        return rk.report(x, np.where(h, rk.scores(x, ~h), rk.scores(x, h)), np.ones(len(h), bool), 2025)
    t = go(_made(1, True))
    assert "PASSED - the score picks a better ten" in t and "good old form: worth" in t and "racecards found for 100%" in t
    assert sum("PASSED" in go(_made(s, False)) for s in range(12)) <= 1


def test_the_whole_run(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 5.0))
    monkeypatch.setattr(rk, "MOST", 4)                       # the made-up days are small
    monkeypatch.setattr(rk.ten, "__defaults__", (4,))
    _world(tmp_path, 0.6)
    p = str(tmp_path / "history.sqlite")
    t = rk.run(p, tmp_path)
    assert "JUMPS SEASON 2025" in t and "JUDGED:" in t and "nan" not in t and "good old form: worth" in t, t
    assert "racecards found for 0%" in t and not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    t = rk.run(p, tmp_path)
    assert "opened for the first time" in t and "JUMPS SEASON 2026" in t
