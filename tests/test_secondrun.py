import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import market2h, secondrun as sr
from bbbot.featuretable import COLS

EXIGUUS = [("2026-11-01", "Hurdle", 12, 101.0), ("2026-04-05", "Hurdle", 3, 41.0), ("2026-03-15", "Hurdle", 6, 41.0),
           ("2025-12-04", "NH Flat", 5, 15.0), ("2025-02-18", "NH Flat", 4, 29.0)]


def test_exiguus_fits_and_near_misses_do_not():
    assert sr.group(EXIGUUS, "2026-12-26") == sr.RULE
    assert sr.group(EXIGUUS + [("2026-12-26", "Hurdle", 1, 17.0), ("2027-01-05", "Hurdle", 1, 3.0)], "2026-12-26") == sr.RULE  # never sees the day itself or after
    assert sr.group(EXIGUUS, "2027-01-02") is None                                              # over 60 days since
    r = EXIGUUS[1:]
    assert sr.group([("2026-11-01", "Hurdle", 12, 33.0)] + r, "2026-12-26") == sr.FANCIED
    assert sr.group([("2026-11-01", "Hurdle", None, 34.0)] + r, "2026-12-26") == sr.RULE        # pulled up counts, 33/1 counts
    assert sr.group([("2026-11-01", "Hurdle", 3, 101.0)] + r, "2026-12-26") is None             # placed
    assert sr.group([("2026-11-01", "Hurdle", 9, None)] + r, "2026-12-26") is None              # no SP on file
    assert sr.group([("2026-11-01", "Flat", 9, 101.0)] + r, "2026-12-26") is None
    assert sr.group([("2026-11-20", "Hurdle", 9, 51.0)] + EXIGUUS, "2026-12-26") == sr.NOBREAK  # third run back


def _data(edge, seed=1, n=8000):
    r = np.random.default_rng(seed)
    X = r.normal(size=(n, len(market2h.NAMES)))
    g = np.array([None, sr.RULE, sr.NOBREAK, sr.FANCIED], object)[r.choice(4, n, p=[0.76, 0.08, 0.08, 0.08])]
    ex = r.uniform(3, 30, n)
    bsp = np.maximum(1.05, ex * np.exp(0.10 + r.normal(0, 0.2, n) - (0.35 * (g == sr.RULE) if edge else 0)))
    course = np.array(["Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham"], object)[r.integers(0, 6, n)]
    d = dict(X=X, ex=ex, bsp=bsp, won=r.random(n) < 1 / bsp, course=course, race=np.array([f"r{k // 8}" for k in range(n)], object),
             cls=r.integers(7, 10, n).astype(float), n_hcap=r.integers(0, 3, n).astype(float))
    return d, g


def test_passes_a_planted_edge_only():
    t = sr.report(*_data(True), {})
    assert t.endswith("PASSED") and "20/1 to 30/1 at 2 hours" in t
    assert not any(sr.report(*_data(False, s), {}).endswith("PASSED") for s in range(5))
    d, g = _data(True)
    g[g == sr.RULE] = None
    assert "TOO FEW TO JUDGE (0 test, 0 held-back" in sr.report(d, g, {})


def test_run_from_the_files(tmp_path, monkeypatch):
    off = datetime(2025, 12, 26, 13, 47, tzinfo=timezone.utc)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    o = sqlite3.connect(tmp_path / "odds10.sqlite")
    o.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, region TEXT, type TEXT)")
    h.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, pos INTEGER, sp REAL)")
    h.execute("INSERT INTO races2 VALUES ('now','2025-12-26','GB','Hurdle')")
    for rid, d in (("a", "2025-11-01"), ("b", "2025-04-05")):
        h.execute("INSERT INTO races2 VALUES (?,?,'GB','Hurdle')", (rid, d))
        h.execute("INSERT INTO runs VALUES (?,'h0',12,101.0)", (rid,))
    for k, p in enumerate((29.0, 3.0, 3.0, 3.0, 35.0)):
        f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, field, bsp, won, cls, n_hcap) VALUES"
                  " ('now',?,'2025-12-26',?,'Ayr','H',1,5,4.0,0,8,0)", (f"h{k}", off.isoformat()))
        hist = [{"decimal": str(p), "changed_at": (off - timedelta(minutes=300)).isoformat()}]
        o.execute("INSERT INTO raw10 VALUES ('now',?,?)", (f"h{k}", zlib.compress(json.dumps(
            [{"bookmaker": b, "history": hist} for b in ("Betfair Exchange", "A", "B", "C")]).encode())))
    for c in (f, o, h):
        c.commit()
    got = {}
    monkeypatch.setattr(sr, "report", lambda d, g, why: got.update(ex=list(d["ex"]), g=list(g)) or "ok")
    assert sr.run(str(tmp_path / "history.sqlite"), tmp_path) == "ok"
    assert got == {"ex": [29.0, 3.0, 3.0, 3.0], "g": [sr.RULE, None, None, None]}  # 34/1 left out, 28/1 kept
