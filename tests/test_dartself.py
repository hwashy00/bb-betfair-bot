import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartself as e


def _db(n=3000, seed=1):
    """Synthetic league: 30 players with true strengths; market prices = true prob, slightly noisy."""
    rnd = random.Random(seed)
    skill = {f"Player {chr(65 + i // 26)}{chr(65 + i % 26)}": rnd.gauss(0, 200) for i in range(30)}
    names = list(skill)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        p = 1 / (1 + 10 ** (-(skill[a] - skill[b]) / 400))
        wa = int(rnd.random() < p)
        noisy = min(max(p + rnd.gauss(0, 0.05), 0.05), 0.95)
        year = 2019 + i * 7 // n
        day = f"{year}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        mid = f"1.{i}"
        db.execute("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")",
                   (mid, str(i), "MATCH_ODDS", day, f"{day}T12:{i % 60:02d}", f"{day}T12:{i % 60:02d}",
                    f"{a} v {b}", "Match Odds", "GB", 0))
        db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")",
                       [(mid, 1, a, 0, wa, round(1 / noisy, 2), "", None, round(1 / p, 2), "", 9),
                        (mid, 2, b, 0, 1 - wa, round(1 / (1 - noisy), 2), "", None, round(1 / (1 - p), 2), "", 9)])
    return db


def test_matches_filters_and_orders():
    db = _db(50)
    db.execute("UPDATE dbf_run SET won=-1 WHERE market_id='1.3' AND sel=2")
    db.execute("UPDATE dbf SET event='x - test' WHERE market_id='1.4'")
    ms = e.matches(db)
    assert len(ms) == 48 and all(sum(m["won"]) == 1 for m in ms)
    assert [m["day"] for m in ms] == sorted(m["day"] for m in ms)


def test_market_prob_and_elo_direction():
    assert abs(e.market_prob([2.0, 2.0]) - 0.5) < 1e-9 and e.market_prob([None, 2.0]) is None
    ms = [{"day": "2019-01-01", "p": ["a", "b"], "won": [1, 0], "open": [2, 2], "pre": [2, 2], "id": str(i)}
          for i in range(10)]
    out = e.elo_pass(ms, 32)
    assert out[0]["elo"] == 0.5 and out[-1]["elo"] > 0.7 and out[-1]["n"] == (9, 9)


def test_report_runs_and_elo_learns():
    db = _db()
    out = e.run(db)
    assert "fitted on train: K=" in out and "LOG LOSS" in out and "BETS: elo vs Betfair OPENING" in out
    assert "vs same price" in out and "ALL" in out
    ll = {line.split()[0] + line.split()[1]: float(line.split()[-3]) for line in out.splitlines()
          if line.startswith("  ") and "(n " in line}
    assert ll["Eloalone"] < 0.69  # better than a coin flip on a learnable league


def test_not_enough_data():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No darts matches yet" in e.run(db)
    assert "Need matches both before and after" in e.report(
        [{"day": "2026-11-01", "p": ["a", "b"], "won": [1, 0], "open": [2, 2], "pre": [2, 2], "id": "1"}])


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartself", lambda c: called.append(c)):
        m.main(["dartself"])
    assert called


def test_hours_and_dissect():
    assert e._hours("2026-11-14T13:00+00:00", "2026-11-15T13:00+00:00") == 24
    assert e._hours(None, "2026-11-15T13:00+00:00") is None
    r = {"won": [1, 0], "am10": [6.5, 1.2], "pre": [5.0, 1.25], "open_h": [30.0, 30.0], "ticks": [3, 3]}
    r2 = {"won": [0, 1], "am10": [4.0, 1.4], "pre": [4.0, 1.4], "open_h": [2.0, 2.0], "ticks": [20, 20]}
    out = "\n".join(e._dissect([(r, 0, 6.0), (r2, 0, 6.0)], {}))
    assert "open 5.00-10.00        n2" in out
    assert "opened 12-36h before" in out and "opened <3h before off" in out
    assert "<5 pre-play trades" in out and "15+ trades" in out
    lines = {ln.strip().split("  ")[0]: ln for ln in out.splitlines()}
    assert " n1 " in lines["still ~there at 10am"] and " n1 " in lines["gone by 10am (-5%+)"]
    assert "@10am price" in out
    assert e._dissect([], {}) == []


def test_sweep_runs():
    out = e.sweep(e.matches(_db()))
    assert "split 2023 · min 10" in out and "split 2024 · min 40" in out
    assert "edge 1.05 cap 10" in out and "edge 1.10 cap 50" in out and "edge 1.30 cap 10" in out
    assert "A/E@pre" in out or "no bets" in out


def test_blend_open_bets_respects_cap_and_split():
    r = {"day": "2024-05-01", "n": (30, 30), "open": [12.0, 1.05], "pre": [11.0, 1.06], "won": [1, 0], "diff": 0.0}
    f = {"a": 0.5, "b": 0.0}  # heavy shrink: the 12.0 outsider looks big
    assert e.blend_open_bets([r], f, "2024-01-01", 20, 1.10, 10.0) == []
    assert e.blend_open_bets([r], f, "2024-01-01", 20, 1.10, 50.0) == [("2024-05-01", 12.0, 1, 11.0)]
    assert e.blend_open_bets([r], f, "2025-01-01", 20, 1.10, 50.0) == []
    assert e._sum([])["n"] == 0


def test_cli_sweep_flag():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartself", lambda c: called.append(c)):
        m.main(["dartself", "--sweep"])
    assert called


def test_norm_folds_accents_hyphens_titles():
    assert e.norm("Sebastian Białecki") == "sebastian bialecki"
    assert e.norm("José Justicia") == "jose justicia"
    assert e.norm("Viktor Tingström") == "viktor tingstrom"
    assert e.norm("Andreas Toft-Jørgensen") == "andreas toft jorgensen"
    assert e.norm("Kai-Fan Leung") == "kai fan leung"
    assert e.norm("Trina Gulliver MBE") == "trina gulliver"
    assert e.norm("William O'Connor") == "william oconnor"
    assert e.norm("Karel Sedláček") == "karel sedlacek"


def test_name_map_exact_then_initial_surname_if_unique():
    targets = {"robert owen", "martin c thomas", "jonathan worsley", "jon smith", "james smith", "luke littler"}
    got = e.name_map({"rob owen", "martin thomas", "jon worsley", "j smith", "john smith", "luke littler", "x"}, targets)
    assert got["rob owen"] == "robert owen" and got["martin thomas"] == "martin c thomas"
    assert got["jon worsley"] == "jonathan worsley" and got["luke littler"] == "luke littler"
    assert "john smith" not in got and "j smith" not in got and "x" not in got  # ambiguous / unknown: left alone
