import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsco as C, dartsmc, dartsstat


def test_attach_checkout_earlier_only_and_twin_guard():
    ms = [{"day": "2024-01-03", "p": ["anna", "bob"]}, {"day": "2024-01-10", "p": ["anna", "carl"]}]
    st = [("2024-01-01", "Anna", "Dave", 40.0, 30.0), ("2024-01-02", "Anna", "Bob", 90.0, 10.0)]  # 2nd = twin
    out = C.attach_checkout(ms, st)
    assert out[0]["co"][0] == 40.0 and out[0]["co_n"] == (1, 0)
    assert out[1]["co_n"][0] == 2 and out[1]["co"][0] > 40.0


def _db(n=3000, seed=5):
    rnd = random.Random(seed)
    skill = {f"Player {chr(65 + i // 26)}{chr(65 + i % 26)}": (rnd.gauss(0, 0.6), rnd.gauss(40, 6)) for i in range(30)}
    names = list(skill)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsmc.ensure(db)
    dartsstat.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        year = 2019 + i * 7 // n
        day = f"{year}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        # market knows scoring but not finishing: true chance adds checkout-% gap
        pm = 1 / (1 + 2.718 ** -(skill[a][0] - skill[b][0]))
        z = (skill[a][0] - skill[b][0]) + 0.08 * (skill[a][1] - skill[b][1])
        p = 1 / (1 + 2.718 ** -z)
        wa = int(rnd.random() < p)
        mid = f"1.{i}"
        db.execute("INSERT INTO dbf VALUES (" + ",".join("?" * 10) + ")",
                   (mid, str(i), "MATCH_ODDS", day, f"{day}T12:00", f"{day}T12:00", f"{a} v {b}", "Match Odds", "GB", 0))
        db.executemany("INSERT INTO dbf_run VALUES (" + ",".join("?" * 11) + ")",
                       [(mid, 1, a, 0, wa, round(1 / pm, 2), "", None, round(1 / pm, 2), "", 9),
                        (mid, 2, b, 0, 1 - wa, round(1 / (1 - pm), 2), "", None, round(1 / (1 - pm), 2), "", 9)])
        db.execute("INSERT OR REPLACE INTO mc_match VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (day, "T", f"R{i}", "12:00", a.lower(), a, 90.0, 6 if wa else 3, b.lower(), b, 90.0,
                    3 if wa else 6, 1 if wa else 2))
        db.execute("INSERT INTO st_match (match_id, day, home, away, coacc_h, coacc_a) VALUES (?,?,?,?,?,?)",
                   (i, day, a, b, skill[a][1] + rnd.gauss(0, 8), skill[b][1] + rnd.gauss(0, 8)))
    return db


def test_report_finds_checkout_edge():
    out = C.run(_db())
    assert "REAL CHECKOUT %" in out and "split 2024" in out and "PLAIN RULE" in out
    gains = {}
    for ln in out.splitlines():
        if "log-loss gain" in ln:
            gains.setdefault(ln.split("log-loss")[0].strip(), float(ln.split()[-1]))
    assert gains["checkout %"] > 0.005  # the synthetic market ignores finishing; checkout % should fix that


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsco", lambda c: called.append(c)):
        m.main(["dartsco"])
    assert called
