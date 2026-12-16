import random
from unittest import mock

from bbbot import dartsspread as S, dartsbf
from tests.test_darts180 import _db


def _rows(n=400, seed=3):
    """Statorium rows: 'Steady Sam' hits 3 every match, 'Boom Bob' 0 or 6, others Poisson-ish."""
    rnd = random.Random(seed)
    rows = []
    for i in range(n):
        day = f"{2019 + i * 7 // n}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        a, b = ("Steady Sam", "Boom Bob") if i % 2 else ("Boom Bob", "Steady Sam")
        ca = 3 if a == "Steady Sam" else rnd.choice((0, 6))
        cb = 3 if b == "Steady Sam" else rnd.choice((0, 6))
        rows.append((day, a, b, ca, cb, 6, 4, 10))
    return rows


def test_spread_separates_steady_from_boom_bust():
    out, nxt = S.attach_spread([], _rows())
    assert not out and nxt
    late = [r for r in nxt if r[0] >= "2023"]
    # steady player's spread far below 1, boom-bust far above
    sps = sorted(sp for _, sp, _, _ in late)
    assert sps[0] < 0.3 and sps[-1] > 2.0
    ct = S.cuts(nxt)
    assert ct and S.group(0.0, ct) == "steady" and S.group(9.0, ct) == "boom-bust" and S.group(None, ct) is None
    assert any("boom-bust" in ln for ln in S.h0_report(nxt, ct))


def test_no_leak_spread_uses_only_earlier_matches():
    rows = _rows(60)
    ms = [{"day": rows[-1][0], "p": ["steady sam", "boom bob"]}]
    a, _ = S.attach_spread(ms, rows)
    b, _ = S.attach_spread(ms, rows[:-1])  # the same-day twin record must not change the pre-match spread
    assert a[0]["spread"] == b[0]["spread"]


def test_run_and_cli():
    out = S.run(_db(n=600))
    assert "STEADY v BOOM-OR-BUST" in out and "H0" in out and "H2  match Total 180s" in out
    import sqlite3
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No 180s markets" in S.run(db)
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsspread", lambda c: called.append(c)):
        m.main(["dartsspread"])
    assert called
