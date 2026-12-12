import random
import sqlite3
from types import SimpleNamespace

from bbbot import steamers


def test_market_moves_report():
    rng = random.Random(3)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, region TEXT, hcap INTEGER,"
               " field INTEGER, cls TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT)")
    db.execute("CREATE TABLE pstyle (race_id TEXT, horse_id TEXT, style TEXT)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p10am REAL, a10am REAL, p60 REAL, a60 REAL,"
               " p10 REAL, a10 REAL, bsp REAL, won INTEGER)")
    for r in range(900):
        day = ["2017-03-01", "2021-03-01", "2025-03-01"][r % 3]
        rid = f"r{r}"
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?,?,?)", (rid, day, "Kelso", "Hurdle", "GB", r % 2, 8,
                                                                     "Class 4"))
        winner = rng.randrange(8)
        for h in range(8):
            name = f"horse {chr(97 + h)} {r}"
            bsp = rng.choice([3.0, 6.0, 11.0, 21.0])
            steam = rng.random() < 0.3
            db.execute("INSERT INTO runs VALUES (?,?,?)", (rid, f"h{r}{h}", name))
            db.execute("INSERT INTO pstyle VALUES (?,?,?)", (rid, f"h{r}{h}", rng.choice("FPMH")))
            db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (day, "Kelso", name, bsp * (1.5 if steam else 1.0), 5, bsp * (1.4 if steam else 1.0), 5,
                        bsp, 1, bsp, int(h == winner)))
    txt = steamers.run(SimpleNamespace(db=db))
    assert "MARKET MOVES TEST" in txt and "steamed 30%+" in txt and "NOT front-runner" in txt
    assert "2024-26" in txt and "vs same price" in txt
    t6 = steamers.run_holdup(SimpleNamespace(db=db))
    assert "HOLD-UP MONEY" in t6 and "BY TRACK TYPE" in t6 and "BY PACE" in t6 and "PUT TOGETHER" in t6
    assert "BY RACE" in t6 and "hurdles" in t6 and "16+ runners" in t6
    db.execute("UPDATE races2 SET type = 'Flat'")
    tf = steamers.run_holdup(SimpleNamespace(db=db), "F")
    assert "FLAT / ALL-WEATHER" in tf and "won" in tf
    tp = steamers.run_pace(SimpleNamespace(db=db), "F")
    assert "FLAT EXTRAS" in tp and "lone front-runner" in tp
    assert "No Betfair" in steamers.run_holdup(SimpleNamespace(db=db), "HCB")
    db.execute("UPDATE races2 SET type = 'Hurdle'")
    t5 = steamers.run_pace(SimpleNamespace(db=db))
    assert "PACE OF THE RACE" in t5 and "3+ front-runners" in t5 and "COMBINED" in t5
    t4 = steamers.run_tracks(SimpleNamespace(db=db))
    assert "TRACKS × RUNNING STYLE" in t4 and "LAY AT BSP" in t4 and "front-runner tracks" in t4
    t3 = steamers.run_proxy(SimpleNamespace(db=db))
    assert "PROXY" in t3 and "held up" in t3
    t2 = steamers.run_bsp10(SimpleNamespace(db=db))
    assert "10 MINUTES BEFORE vs BSP" in t2 and "BSP bigger" in t2 and "9/1-20/1" in t2


def test_late_money_report():
    from bbbot.bfhist import LATE

    rng = random.Random(4)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, region TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT)")
    db.execute("CREATE TABLE pstyle (race_id TEXT, horse_id TEXT, style TEXT)")
    cols = ", ".join(f"p{m} REAL, a{m} REAL" for m in LATE)
    db.execute(f"CREATE TABLE bflate (market_id TEXT, sel INTEGER, day TEXT, venue TEXT, name TEXT, bsp REAL,"
               f" won INTEGER, late_by REAL, {cols}, plast REAL, alast REAL)")
    for r in range(900):
        day = ["2017-03-01", "2021-03-01", "2025-03-01"][r % 3]
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?)", (f"r{r}", day, "Kelso", "Chase", "GB"))
        winner = rng.randrange(8)
        for h in range(8):
            name = f"horse {chr(97 + h)} {r}"
            bsp = rng.choice([3.0, 6.0, 11.0])
            steam = rng.random() < 0.3
            p10 = bsp * (1.4 if steam else 1.0)
            vals = [p10, 1, bsp * (1.2 if steam else 1.0), 1, bsp, 1, bsp, 1, bsp, 1, bsp, 1, bsp, 0.5]
            db.execute("INSERT INTO runs VALUES (?,?,?)", (f"r{r}", f"h{r}{h}", name))
            db.execute("INSERT INTO pstyle VALUES (?,?,?)", (f"r{r}", f"h{r}{h}", rng.choice("FPMH")))
            db.execute(f"INSERT INTO bflate VALUES (?,?,?,?,?,?,?,?,{','.join('?' * 14)})",
                       ("m", h, day, "Kelso", name, bsp, int(h == winner), 2.0, *vals))
    txt = steamers.run_late(SimpleNamespace(db=db))
    assert "LATE MONEY TEST" in txt and "10 → 5 min" in txt and "NOT front-runner" in txt and "2024-26" in txt
    assert "the bot rule" in txt and "held up" in txt and "NOT stiff" in txt
    db.execute("UPDATE races2 SET type = 'Flat'")
    assert "FLAT / AW" in steamers.run_late(SimpleNamespace(db=db), "F")


def test_morning_favourite_drift():
    import itertools
    import string
    rng = random.Random(5)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, region TEXT, hcap INTEGER,"
               " cls TEXT, grade TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT)")
    db.execute("CREATE TABLE bfhist (market_id TEXT, sel INTEGER, day TEXT, venue TEXT, name TEXT, p10am REAL,"
               " a10am REAL, p10 REAL, a10 REAL, bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    for r in range(1500):
        day = ["2017-03-01", "2021-03-01", "2025-03-01"][r % 3]
        rid = f"r{r}"
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?,?,?)", (rid, day, "Kelso", "Chase", "GB", r % 2,
                                                                 ["Class 1", "Class 4"][r % 2],
                                                                 ["Grade 1", ""][r % 2]))
        prices = [2.2, 5.0, 7.0, 9.0, 15.0, 26.0]
        drift = rng.choice([0.9, 1.0, 1.15, 1.5])
        winner = 0 if rng.random() < 0.4 else rng.randrange(1, 6)
        for h, p in enumerate(prices):
            name = f"{tags[r]} {chr(97 + h)}"
            db.execute("INSERT INTO runs VALUES (?,?,?)", (rid, f"h{r}{h}", name))
            p10 = p * drift if h == 0 else p
            db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (rid, h, day, "Kelso", name, p, 5, p10, 1, p10, int(h == winner)))
    t = steamers.run_favdrift(SimpleNamespace(db=db))
    assert "MORNING FAVOURITES THAT DRIFT" in t and "drifted 40%+" in t and "evens-6/4" in t
    assert "lost favouritism" in t and "2024-26" in t and "chases" in t
    assert "n1500" in t and "Class 1" in t and "non-hcap, drifted" in t and "Grade 1" in t


def test_grade_of():
    from bbbot.factors import grade_of
    assert grade_of({"pattern": "Grade 1"}) == "Grade 1"
    assert grade_of({"race_name": "Betfair Tingle Creek Chase (Grade 1) (GBB Race)"}) == "Grade 1"
    assert grade_of({"race_name": "Listed Mares' Hurdle"}) == "Listed"
    assert grade_of({"race_name": "Handicap Chase (Class 3)"}) == ""


def test_plot_jobs():
    import itertools
    import string
    rng = random.Random(6)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, region TEXT, hcap INTEGER)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT, pos INTEGER, nf INTEGER, ovr REAL,"
               " headgear TEXT, rating REAL)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p10am REAL, a10am REAL, p10 REAL, a10 REAL,"
               " bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    k = 0
    for hz in range(1200):
        name = f"{tags[hz]} horse"
        base = ["2017", "2021", "2025"][hz % 3]
        for j, (mm, hcap) in enumerate((("01", 0), ("03", 0), ("05", 0), ("08", 1))):
            day = f"{base}-{mm}-10"
            rid = f"r{k}"
            k += 1
            db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?)", (rid, day, "Kelso", "Hurdle", "GB", hcap))
            plot = hz % 4 == 0
            pos = 9 if plot and j < 3 else rng.randint(1, 8)
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)", (rid, f"h{hz}", name, pos, 0,
                                                                     25.0 if pos > 3 else 2.0,
                                                                     "p" if plot and j == 3 else "", 100 - j))
            if hcap:
                bsp = 6.0 if plot else 10.0
                db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?,?,?)",
                           (day, "Kelso", name, 12.0 if plot else 10.0, 5, bsp, 1, bsp, int(rng.random() < (0.3 if plot else 0.08))))
    t = steamers.run_plot(SimpleNamespace(db=db))
    assert "PLOT JOBS" in t and "HANDICAP DEBUT" in t and "all 3 qualifiers poor" in t
    assert "steamed 30%+" in t and "first-time headgear" in t and "2024-26" in t


def test_tenmin_report():
    import itertools
    import string
    rng = random.Random(9)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, hcap INTEGER)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT)")
    db.execute("CREATE TABLE bfhist (market_id TEXT, day TEXT, venue TEXT, name TEXT, p60 REAL, a60 REAL, p30 REAL,"
               " a30 REAL, p10 REAL, a10 REAL, bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    for r in range(600):
        day = ["2017-03-01", "2021-03-01", "2025-03-01"][r % 3]
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?)", (f"r{r}", day, "Kelso", "Hurdle", r % 2))
        w = rng.randrange(6)
        for h in range(6):
            name = f"{tags[r]} {chr(97 + h)}"
            p = [3.0, 4.5, 6.0, 9.0, 15.0, 26.0][h] * rng.uniform(0.8, 1.25)
            db.execute("INSERT INTO runs VALUES (?,?)", (f"r{r}", name))
            db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (f"m{r}", day, "Kelso", name, p * rng.uniform(.8, 1.2), 5, p * rng.uniform(.9, 1.1), 3, p, 1,
                        p * rng.uniform(.9, 1.1), int(h == w)))
    t = steamers.run_tenmin(SimpleNamespace(db=db))
    assert "AROUND THE 10-MINUTE MARK" in t and "steady money" in t and "NEW favourite" in t
    assert "TAKE THE 10-MIN PRICE OR WAIT" in t and "2024-26" in t


def test_spgap_report():
    import itertools
    import string
    rng = random.Random(11)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, region TEXT, hcap INTEGER)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT, sp REAL)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    for r in range(900):
        day = ["2017-03-01", "2021-03-01", "2025-03-01"][r % 3]
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?)", (f"r{r}", day, "Kelso", "Hurdle", "GB", r % 2))
        w = rng.randrange(6)
        for h in range(6):
            nm = f"{tags[r]} {chr(97 + h)}"
            sp = [3.0, 4.5, 6.0, 9.0, 15.0, 26.0][h]
            db.execute("INSERT INTO runs VALUES (?,?,?)", (f"r{r}", nm, sp))
            db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?)", (day, "Kelso", nm, sp * rng.uniform(0.95, 1.4), int(h == w)))
    t = steamers.run_spgap(SimpleNamespace(db=db))
    assert "BOOKIE SP vs BETFAIR SP GAP" in t and "CLOSER than normal" in t and "2024-26" in t
