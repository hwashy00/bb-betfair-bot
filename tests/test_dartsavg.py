import random
import sqlite3
from unittest import mock

from bbbot import dartsavg as A, dartsbf, dartsmc


def _db(n=2500, seed=3):
    """30 players with a true average; Betfair prices = noisy truth at the open; Mastercaller rows carry
    averages around each player's level, on the same days."""
    rnd = random.Random(seed)
    lvl = {f"Player {chr(65 + i // 26)}{chr(65 + i % 26)}": rnd.gauss(88, 5) for i in range(30)}
    names = list(lvl)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsmc.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        p = 1 / (1 + 10 ** (-(lvl[a] - lvl[b]) / 20))
        wa = int(rnd.random() < p)
        noisy = min(max(p + rnd.gauss(0, 0.08), 0.05), 0.95)
        year = 2019 + i * 7 // n
        day = f"{year}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        mid = f"1.{i}"
        db.execute("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")",
                   (mid, str(i), "MATCH_ODDS", day, f"{day}T12:00", f"{day}T12:00", f"{a} v {b}", "Match Odds", "GB", 0))
        db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")",
                       [(mid, 1, a, 0, wa, round(1 / noisy, 2), "", None, round(1 / p, 2), "", 9),
                        (mid, 2, b, 0, 1 - wa, round(1 / (1 - noisy), 2), "", None, round(1 / (1 - p), 2), "", 9)])
        db.execute("INSERT OR REPLACE INTO mc_match VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (day, "T", "R", "12:00", a.lower(), a, lvl[a] + rnd.gauss(0, 4), 6 if wa else 3,
                    b.lower(), b, lvl[b] + rnd.gauss(0, 4), 3 if wa else 6, 1 if wa else 2))
    return db


def test_ratings_use_only_earlier_days():
    ms = [{"day": "2024-01-02", "p": ["anna", "bob"]}, {"day": "2024-01-03", "p": ["anna", "bob"]}]
    mc = [("2024-01-02", "Anna", 100.0, "Bob", 80.0, 1)]  # same pair within 2 days -> held back (could be this match)
    out = A.attach_ratings(ms, mc, prior=85.0, prior_n=3)
    assert out[0]["an"] == (0, 0) and out[1]["an"] == (0, 0)
    mc = [("2024-01-02", "Anna", 100.0, "Carl", 80.0, 1)]  # a different opponent: counts from the next day
    out = A.attach_ratings(ms, mc, prior=85.0, prior_n=3)
    assert out[0]["ar"] == (85.0, 85.0) and out[0]["an"] == (0, 0)  # same-day result not seen yet
    assert out[1]["an"] == (1, 0) and abs(out[1]["ar"][0] - (100 + 255) / 4) < 1e-9


def test_report_learns_from_averages():
    rows, _ = A.prepare(_db())
    out = A.report(rows)
    assert "both players have Mastercaller averages" in out and "LOG LOSS" in out
    ll = {ln[2:26].strip(): float(ln[26:].split()[0]) for ln in out.splitlines()
          if ln.startswith("  ") and "(n " in ln}
    assert ll["averages alone"] < ll["Elo alone"]          # averages carry more than results
    assert ll["avg-blend (open+avg)"] < ll["market opening"]  # and fix a noisy opening price
    assert "BETS: triple (open+avg+Elo) vs OPENING" in out and "<- same picks at the last pre-play price" in out


def test_empty():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No darts matches yet" in A.run(db)


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsavg", lambda c: called.append(c)):
        m.main(["dartsavg"])
    assert called


def test_finishing_factor_rewards_winning_with_lower_average():
    ms = [{"day": "2024-02-01", "p": ["anna", "bob"]}]
    mc = [("2024-01-0%d" % d, "Anna", 90.0, "Bob", 95.0, 1) for d in range(1, 9)]  # Anna keeps winning while outscored
    out = A.attach_ratings(ms, mc)
    fa, fb = out[0]["fin"]
    assert fa > 0.1 and fb < -0.1
    assert out[0]["ar"][0] < out[0]["ar"][1]  # but her scoring rating is lower


def test_report_has_finishing_models():
    rows, _ = A.prepare(_db(3000))
    out = A.report(rows)
    assert "finishing skill" in out and "quad (+finishing)" in out
    assert "BETS: last price + finishing vs LAST PRE-PLAY price (>= 1.05 x our price" in out


def test_fin_sweep_runs():
    rows, mc = A.prepare_base(_db(3000))
    out = A.fin_sweep(rows, mc)
    assert "hl 20 trust  5 slope 0.25 · split 2023" in out and "hl 40 trust 10 slope 0.40 · split 2024" in out
    assert "edge 1.03" in out and "edge 1.12" in out
    assert "DEFAULT SETTING" in out and "BY PRICE BAND" in out


def test_cli_sweep():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsavg", lambda c: called.append(c)):
        m.main(["dartsavg", "--sweep"])
    assert called


def test_trend_in_ratings():
    ms = [{"day": "2024-03-01", "p": ["anna", "bob"]}]
    mc = [("2024-01-%02d" % d, "Anna", 85.0, "Bob", 85.0, 1) for d in range(1, 21)]
    mc += [("2024-02-%02d" % d, "Anna", 95.0, "Bob", 80.0, 1) for d in range(1, 5)]
    out = A.attach_ratings(ms, mc)
    ta, tb = out[0]["trend"]
    assert ta > 3 and tb < -1


def test_combo_report_runs():
    rows, mc = A.prepare_base(_db(3000))
    out = A.combo_report(rows, mc)
    assert "finishing + trend" in out and "trend only" in out and "PLAIN RULE" in out
    assert "split 2023" in out and "split 2024" in out


def test_lag_hides_recent_results():
    ms = [{"day": "2024-01-03", "p": ["anna", "zed"]}]
    mc = [("2024-01-02", "Anna", 100.0, "Bob", 80.0, 1)]
    assert A.attach_ratings(ms, mc)[0]["an"] == (1, 0)
    assert A.attach_ratings(ms, mc, lag=2)[0]["an"] == (0, 0)  # within 2 days: not counted


def test_twin_guard_holds_back_the_match_itself():
    # Betfair match Anna v Bob on the 3rd; Mastercaller has the same match dated the 2nd (time zones)
    ms = [{"day": "2024-01-03", "p": ["anna", "bob"]}, {"day": "2024-01-05", "p": ["anna", "carl"]}]
    mc = [("2024-01-02", "Anna", 100.0, "Bob", 80.0, 1),      # the twin: must NOT count for the 3rd
          ("2024-01-01", "Anna", 90.0, "Dave", 90.0, 1)]      # a genuine earlier match: counts
    out = A.attach_ratings(ms, mc)
    assert out[0]["an"] == (1, 0)          # Anna: only the Dave match; Bob: nothing yet
    assert out[1]["an"][0] == 2            # by the 5th the Bob match has happened and counts
