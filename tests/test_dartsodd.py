import math
import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsstat, dartsodd as O


def _db(n=5000, seed=11):
    rnd = random.Random(seed)
    skill = {f"Player {chr(65 + i)}": rnd.gauss(0, 1) for i in range(24)}
    rate = {k: rnd.uniform(0.15, 0.4) for k in skill}
    names = list(skill)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        day = f"{2019 + i * 7 // n}-{1 + (i // 40) % 12:02d}-{1 + i % 28:02d}"
        venue = ("Players Championships", f"{day[:4]} PC {i % 30 + 1:02d} " + ("Barnsley" if i % 2 else "Wigan"))
        hot = 1.3 if i % 2 == 0 else 1.0  # Wigan runs hot
        p = 1 / (1 + math.exp(-(skill[a] - skill[b])))
        fa, fb = skill[a] + rnd.gauss(0, 1), skill[b] + rnd.gauss(0, 1)  # form on the night drives everything
        win_a = fa > fb
        legs = 10
        ca = sum(rnd.random() < rate[a] * hot * (1.3 if win_a else 0.8) for _ in range(legs))
        cb = sum(rnd.random() < rate[b] * hot * (0.8 if win_a else 1.3) for _ in range(legs))
        ha, hb = (rnd.randint(60, 140), rnd.randint(20, 120)) if win_a else (rnd.randint(20, 120), rnd.randint(60, 140))
        db.execute("INSERT INTO st_match (match_id, league, season, day, home, away, score_h, score_a, legs, s180_h, "
                   "s180_a, hco_h, hco_a, avg_h, avg_a) VALUES (?,?,?,?,?,?,?,?,10,?,?,?,?,90,90)",
                   (i, venue[0], venue[1], day, a, b, 6 if win_a else 4, 4 if win_a else 6, ca, cb, ha, hb))
        ev = f"E{i}"
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{i}", ev, "MATCH_ODDS", day, "", "",
                                                                      f"{a} v {b}", "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, a, int(win_a), 1 / p, 1 / p), (f"1.{i}", 2, b, int(not win_a), 1 / (1 - p),
                                                                    1 / (1 - p))])
        if i % 3 == 0:  # a combo market priced by MULTIPLYING the three chances (ignores that they go together)
            qa, qb = 0.5 + (p - 0.5) * 0.6, 0.5 - (p - 0.5) * 0.6
            all_a = win_a and ca > cb and ha > hb
            all_b = (not win_a) and cb > ca and hb > ha
            db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"2.{i}", ev, "SPECIAL", day, "", "",
                                                                          f"{a} v {b}",
                                                                          "Most 180s, Highest Checkout and Win Match",
                                                                          "GB"))
            db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                           [(f"2.{i}", 1, a, int(all_a), round(1 / (p * qa * qa), 2), round(1 / (p * qa * qa), 2)),
                            (f"2.{i}", 2, b, int(all_b), round(1 / ((1 - p) * qb * qb), 2),
                             round(1 / ((1 - p) * qb * qb), 2))])
    return db


def test_combos_and_venues():
    out = O.run(_db())
    # joint well above the product for the favourite band
    line = next(ln for ln in out.splitlines() if ln.strip().startswith("70-80%"))
    parts = line.split()
    assert float(parts[-2].rstrip("%")) > float(parts[-1].rstrip("%")) + 5
    model = next(ln for ln in out.splitlines() if "MODEL edge 1.10 " in ln and "fav" not in ln and "dog" not in ln)
    assert float(model.split("A/E")[1].split()[0]) > 1.2
    assert "PC Wigan" in out and "PC Barnsley" in out
    corr = float(out.split("correlation ")[1].split()[0]) if "correlation" in out else None
    w = next(ln for ln in out.splitlines() if "PC Wigan" in ln).split()
    bz = next(ln for ln in out.splitlines() if "PC Barnsley" in ln).split()
    assert float(w[3]) > float(bz[3]) + 0.15  # Wigan runs hot (players' own rates soak up part of it)
    assert corr is None or corr > -1


def test_helpers_and_cli():
    assert O.venue_of("Players Championships", "2021 PC 29 Barnsley") == "PC Barnsley"
    assert O.venue_of("Players Championships", "2019 PC 16 Milton Keynes") == "PC Milton Keynes"
    assert O.venue_of("Czech Darts Open", "2024") == "Czech Darts Open"
    r = ("2025-01-01", "", "", "A", "B", 6, 4, 10, 3, 1, 120, 80, 95, 90)
    assert O._did_all(r, True) is True and O._did_all(r, False) is False
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsodd", lambda c: called.append(c)):
        m.main(["dartsodd"])
    assert called
