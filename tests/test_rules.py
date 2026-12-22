import random

from bbbot import rules
from bbbot.bfhist import _ensure
from bbbot.factors import SCHEMA
from bbbot.history import History


def test_hot_form_twist(tmp_path):
    """Planted: horses that beat a 'next-time-out winner at the same class' win more often today."""
    random.seed(1)
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    bf = []
    # race A (day 1): X beats Y. race B (day 5): Y wins (Class 4). race C (day 20): X runs (Class 4) and should qualify
    for r in range(300):
        y0 = 2017 + r // 60
        d1, d2, d3 = f"{y0}-01-{1 + r % 9:02d}", f"{y0}-03-{1 + r % 9:02d}", f"{y0}-06-{1 + r % 9:02d}"
        X, Y, Z = f"X{r}", f"Y{r}", f"Z{r}"
        for rid, d, field in ((f"A{r}", d1, [(X, 1), (Y, 2)]), (f"B{r}", d2, [(Y, 1), (Z, 2)]),
                              (f"C{r}", d3, [(X, 1 if r % 3 == 0 else 2), (Z, 2 if r % 3 == 0 else 1)])):
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course) VALUES (?,?,?,?,?,?,?,?)",
                         (rid, d, d, "Flat", 1, "Class 4", "GB", "Ayr"))
            for hid, pos in field:
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,?,0)",
                             (rid, hid, hid.lower(), pos))
                bf.append((rid, hash(hid) % 10000, d, "Ayr", d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1,
                           6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run(h, {})
    line = [ln for ln in out.splitlines() if "WON NEXT TIME OUT at today's grade" in ln][0]
    assert "n300" in line
    sim = [ln for ln in out.splitlines() if "SIMILAR TRACK to today" in ln][0]
    assert "n300" in sim  # all at Ayr = same track group


def test_rule2_just_beaten_by_hot_horse(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    bf = []
    # A: X beats Y. B: W beats Y by a neck (Y 2nd). C: W wins again. D (Exeter, good): X runs -> qualifies
    for r in range(200):
        y0 = 2017 + r // 40
        days = [f"{y0}-0{m}-{1 + r % 9:02d}" for m in (1, 2, 3, 6)]
        X, Y, W, Z = f"X{r}", f"Y{r}", f"W{r}", f"Z{r}"
        plan = [(f"A{r}", days[0], [(X, 1, 0), (Y, 2, 2)], "Ayr"), (f"B{r}", days[1], [(W, 1, 0), (Y, 2, 0.3)], "Ayr"),
                (f"C{r}", days[2], [(W, 1, 0), (Z, 2, 4)], "Ayr"), (f"D{r}", days[3], [(X, 1, 0), (Z, 2, 1)], "Exeter")]
        for rid, d, field, course in plan:
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", (rid, d, d, "Hurdle", 1, "Class 4", "GB", course, "Good"))
            for hid, pos, ovr in field:
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,?)",
                             (rid, hid, hid.lower(), pos, ovr))
                bf.append((rid, hash(hid) % 10000, d, course, d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1,
                           6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run2(h, {})
    good = out.split("GOOD GROUND")[1].split("SOFT GROUND")[0]
    line = [ln for ln in good.splitlines() if "just beaten by a hot horse (didn't win)" in ln][0]
    assert "n200" in line


def test_rule3_back_to_track_type(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    bf = []
    for r in range(150):
        y0 = 2017 + r // 30
        days = [f"{y0}-0{m}-{1 + r % 9:02d}" for m in (1, 3, 6)]
        X, Y = f"X{r}", f"Y{r}"
        plan = [(f"A{r}", days[0], "Chepstow", [(X, 1), (Y, 2)]), (f"B{r}", days[1], "Kempton", [(Y, 1), (X, 2)]),
                (f"C{r}", days[2], "Exeter", [(X, 1), (Y, 2)])]
        for rid, d, course, field in plan:
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", (rid, d, d, "Hurdle", 1, "Class 4", "GB", course, "Good"))
            for hid, pos in field:
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,1)",
                             (rid, hid, hid.lower(), pos))
                bf.append((rid, hash(hid) % 10000, d, course, d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1,
                           6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run3(h, {})
    line = [ln for ln in out.split("GOOD GROUND")[1].splitlines() if "last run at a SHARP track" in ln][0]
    assert "n150" in line and "ROI +" in line


def test_rule4_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    bf = []
    for r in range(150):
        y0 = 2017 + r // 30
        d1, d2 = f"{y0}-01-{1 + r % 9:02d}", f"{y0}-03-{1 + r % 9:02d}"
        field1 = [(f"X{r}", 7, 30)] + [(f"O{r}_{k}", k + 1, k * 2) for k in range(6)]
        for rid, d, course, field in ((f"A{r}", d1, "Chepstow", field1),
                                      (f"B{r}", d2, "Exeter", [(f"X{r}", 1, 0), (f"O{r}_0", 2, 3)])):
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", (rid, d, d, "Hurdle", 1, "Class 4", "GB", course, "Good"))
            for hid, pos, ovr in field:
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,?)",
                             (rid, hid, hid.lower(), pos, ovr))
                bf.append((rid, hash(hid) % 10000, d, course, d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1,
                           6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run4(h, {})
    sec = out.split("TODAY AT AN EXETER-TYPE TRACK · GOOD GROUND")[1]
    line = [ln for ln in sec.splitlines() if "beaten 25+ lengths" in ln][0]
    assert "n150" in line and "ROI +" in line


def test_rule5_style_switch(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE pstyle (race_id TEXT, horse_id TEXT, style TEXT)")
    bf = []
    for r in range(120):
        d1, d2 = f"2024-0{1 + r % 5}-{1 + r % 9:02d}", f"2024-0{1 + r % 5}-{15 + r % 9:02d}"
        X, Y = f"X{r}", f"Y{r}"
        for rid, d, field in ((f"A{r}", d1, [(Y, 1, "P"), (X, 2, "H")]), (f"B{r}", d2, [(X, 1, "P"), (Y, 2, "P")])):
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", (rid, d, d, "Hurdle", 1, "Class 4", "GB", "Exeter", "Good"))
            for hid, pos, st in field:
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, style) VALUES (?,?,?,?,0,1,?)",
                             (rid, hid, hid.lower(), pos, st))
                h.db.execute("INSERT INTO pstyle VALUES (?,?,?)", (rid, hid, "P"))
                bf.append((rid, hash(hid) % 10000, d, "Exeter", d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1,
                           6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run5(h, {})
    line = [ln for ln in out.split("ALL JUMPS:")[1].splitlines() if "USUALLY UP WITH THE PACE, dropped" in ln][0]
    assert "n120" in line and "ROI +" in line


def test_rule6_pattern(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    bf = []
    for r in range(60):
        ds = [f"2024-0{m}-{1 + r % 9:02d}" for m in (1, 2, 3)]
        X, Y = f"X{r}", f"Y{r}"
        plan = ((f"A{r}", ds[0], [(X, 1, "F"), (Y, 2, "H")]), (f"B{r}", ds[1], [(Y, 1, "P"), (X, 2, "H")]),
                (f"C{r}", ds[2], [(X, 1, "P"), (Y, 2, "H")]))
        for rid, d, field in plan:
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", (rid, d, d, "Hurdle", 1, "Class 4", "GB", "Exeter", "Good"))
            for hid, pos, st in field:
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, style) VALUES (?,?,?,?,0,1,?)",
                             (rid, hid, hid.lower(), pos, st))
                bf.append((rid, hash(hid) % 10000, d, "Exeter", d, hid.lower(), 6.0, int(pos == 1), 8.0, 5, 7.0, 1,
                           6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run6(h, {})
    line = [ln for ln in out.splitlines() if "pattern + backed since 10am" in ln][0]
    assert "n60" in line and "ROI +" in line


def test_rule7_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    bf = []
    for r in range(150):
        y0 = 2017 + r // 30
        ds = [f"{y0}-0{m}-{1 + r % 9:02d}" for m in (1, 2, 3)]
        X, Y = f"X{r}", f"Y{r}"
        for rid, d, field in ((f"A{r}", ds[0], [(X, 1), (Y, 2)]), (f"B{r}", ds[1], [(Y, 1), (X, 2)]),
                              (f"C{r}", ds[2], [(X, 1), (Y, 2)])):
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going)"
                         " VALUES (?,?,?,?,?,?,?,?,?)", (rid, d, d, "Hurdle", 1, "Class 4", "GB", "Exeter", "Good"))
            for hid, pos in field:
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,3)",
                             (rid, hid, hid.lower(), pos))
                bf.append((rid, hash(hid) % 10000, d, "Exeter", d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1,
                           6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run7(h, {})
    line = [ln for ln in out.splitlines() if "WON, then BEATEN (finished)" in ln][0]
    assert "n150" in line and "ROI +" in line


def test_locked_report_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.commit()
    out = rules.run_locked(h, {})
    assert out.startswith("LOCKED RULES") or "no Betfair" in out or "A)" in out


def test_pedigree_runs(tmp_path):
    random.seed(4)
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    bf = []
    for r in range(400):
        d = f"{2016 + r // 50}-{1 + r % 12:02d}-{1 + r % 28:02d}"
        course = "Exeter" if r % 2 else "Kempton"
        field = [f"S{r}_{k}" for k in range(3)] + [f"N{r}_{k}" for k in range(3)]
        # Stiffy's stock win at Exeter, never at Kempton
        winner = field[r % 3] if course == "Exeter" else (field[3 + r % 3] if r % 5 else field[0])
        h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going, dist)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?)", (f"R{r}", d, d, "Hurdle", 1, "Class 4", "GB", course, "Good", 20))
        for pos, hid in enumerate([winner] + [x for x in field if x != winner], 1):
            h.db.execute("INSERT OR IGNORE INTO horsesire VALUES (?,?)", (hid, "Stiffy" if hid[0] == "S" else "Flatty"))
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,?)",
                         (f"R{r}", hid, hid.lower(), pos, pos * 2.0))
            bf.append((f"R{r}", pos, d, course, d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1, 6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.run8(h, {})
    line = [ln for ln in out.splitlines() if "sire's stock 30%+ better at stiff tracks" in ln][0]
    assert "ROI +" in line


def test_novice_profiles_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    bf = []
    for r in range(80):
        d = f"{2017 + r // 20}-{1 + r % 12:02d}-{1 + r % 28:02d}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going, dist, rtype)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (f"R{r}", d, d, "Hurdle", 0, "Class 4", "GB", "Exeter",
                                                         "Good", 17, "novices'"))
        for pos in range(1, 7):
            hid = f"H{r}_{pos}"
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,1)",
                         (f"R{r}", hid, hid.lower(), pos))
            bf.append((f"R{r}", pos, d, "Exeter", d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1, 6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.novice_profiles(h, {})
    base = out.split("NOVICE HURDLES · GOOD GROUND")[1].splitlines()[1]
    assert "n480" in base


def test_track_proven_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    bf = []
    for r in range(100):
        y0 = 2017 + r // 20
        for rid, d, course, field in ((f"A{r}", f"{y0}-01-{1 + r % 9:02d}", "Chepstow", [("X", 2), ("Y", 1)]),
                                      (f"B{r}", f"{y0}-03-{1 + r % 9:02d}", "Exeter", [("X", 1), ("Y", 2)])):
            h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going, dist, rtype)"
                         " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (rid, d, d, "Hurdle", 0, "Class 4", "GB", course, "Good",
                                                             17, "novices'"))
            for hx, pos in field:
                hid = f"{hx}{r}"
                h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,1)",
                             (rid, hid, hid.lower(), pos))
                bf.append((rid, pos, d, course, d, hid.lower(), 6.0, int(pos == 1), 6.0, 5, 6.0, 1, 6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.track_proven_novices(h, {})
    line = [ln for ln in out.splitlines() if "PLACED before at this type of track" in ln][0]
    assert "n200" in line


def test_best_pedigree_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    h.db.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    bf = []
    for r in range(200):
        d = f"{2023 + r // 60}-{1 + r % 12:02d}-{1 + r % 28:02d}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going, dist, rtype)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (f"R{r}", d, d, "Hurdle", 0, "Class 4", "GB", "Exeter", "Good",
                                                         17, "maiden"))
        h.db.execute("INSERT INTO cards VALUES (?,?,?)", (f"R{r}", d, b""))
        for k in range(5):
            hid = f"H{r}_{k}"
            h.db.execute("INSERT INTO horsesire VALUES (?,?)", (hid, "Good2m" if k == 0 else f"S{k}"))
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,1)",
                         (f"R{r}", hid, hid.lower(), k + 1))
            bf.append((f"R{r}", k, d, "Exeter", d, hid.lower(), 6.0, int(k == 0), 6.0, 5, 6.0, 1, 6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.best_pedigree_race(h, {})
    assert "BEST PEDIGREE + PLACED AT A STIFF TRACK" in out
    assert "PEDIGREE RANK 3+ ABOVE MARKET RANK" in rules.best_pedigree_race(h, {}, swing=True)
    assert "NOVICE-TYPE RACES ONLY" in rules.best_pedigree_race(h, {}, novices=True)
    assert "NOVICE HURDLES ONLY" in rules.best_pedigree_race(h, {}, novices=True, hurdles_only=True)
    assert "FLAT-BRED" in rules.flat_bred(h, {}, tracks=("Exeter",))
    assert "NOVICE CHASE" in rules.novice_chase_switch(h, {}, tracks=("Exeter",))
    assert "FIRST TIME OVER FENCES" in rules.chase_debut(h, {})
    assert "SHOULD SUIT CHASING" in rules.chase_debut_suits(h, {})
    assert "HURDLE RUNS BEFORE SWITCHING" in rules.chase_debut_suits(h, {}, by_hurdles=True)
    assert "GRADE 3 HURDLE" in rules.hot_g3(h, {})
    assert "GOOD TIME CARRYING WEIGHT" in rules.time_weight_rule(h, {})
    assert "PACE TEST" in rules.pace_test(h, {})
    assert "LED IN 2+" in rules.pace_test(h, {}, loose=True)
    assert "REFINE" in rules.pace_test(h, {}, loose=True, refine=True)
    assert "SIMILAR CONDITIONS" in rules.pace_test(h, {}, loose=True, similar=True)
    assert "SHORTER TRIP" in rules.pace_test(h, {}, loose=True, shorter=True)
    assert "STRONG PACE" in rules.pace_test(h, {}, loose=True, refine=True, strong=True)
    assert "BASELINE CHECK" in rules.pace_test(h, {}, loose=True, baseline=True)
    assert "TIMES TEST" in rules.time_best_test(h, {})
    assert "COMBO" in rules.time_best_test(h, {}, combo=True)
    assert "PREDICTED PACE" in rules.time_best_test(h, {}, pace=True)
    assert "QUALITY" in rules.time_best_test(h, {}, quality=True)
    assert "FLAT TIMES" in rules.flat_time_test(h, {})
    assert "OVER THE YEARS" in rules.time_best_test(h, {}, longrun=True)
    assert "SIDE FILTERS" in rules.time_best_test(h, {}, longrun=True, filters=True)
    assert "RULE H OVER THE YEARS" in rules.pace_test(h, {}, loose=True, longrun=True)
    assert "no races" in rules.course_times(h.db, "fakenham")
    assert "LAST-TIME-OUT" in rules.lto_test(h, {})
    assert "CHECKLIST" in rules.checklist_test(h, {})
    assert "CLASS-RISE" in rules.class_rise_test(h, {})
    assert "PACE" in rules.class_rise_test(h, {}, pace=True)
    assert "PACE BASELINE" in rules.pace_base(h, {}, ["Taunton"])
    assert "HELD-UP" in rules.time_best_test(h, {}, heldup=True)
    assert "STRONG-PACE" in rules.time_best_test(h, {}, strongrun=True)
    assert "HIDDEN FORM" in rules.hidden_form_test(h, {})
    assert "WINNERS" in rules.hidden_form_test(h, {}, examples=True)
    assert "split" in rules.hidden_form_test(h, {}, split=True)
    assert "CHANGED" in rules.hidden_form_test(h, {}, profile=True)
    assert "BLIND 2024" in rules.blind_dnf_test(h, {})
    assert "GEORGES" in rules.georges_test(h, {})
    assert "TWO BAD" in rules.two_bad_test(h, {})
    assert "PROVEN" in rules.proven_bad_test(h, {})
    assert "QUICK" in rules.bad_but_quick_test(h, {})
    assert "LATE-DEVELOPING" in rules.late_sire_test(h, {})
    assert "MIDFIELD" in rules.midfield_test(h, {})
    assert "THREE QUIET RUNS" in rules.first_handicap_test(h, {})
    assert "MILES AWAY" in rules.raider_test(h, {})
    assert "HASN'T TRIED" in rules.bred_untried_test(h, {})
    assert "ONLY RIDE" in rules.lone_ride_test(h, {})
    assert "THE PLOT" in rules.plot_test(h, {})
    assert "SIGN OF LIFE" in rules.sign_of_life_test(h, {})
    assert "FITNESS PATTERN" in rules.sign_of_life_test(h, {}, fitness=True)
    assert "ANY PRICE" in rules.sign_of_life_test(h, {}, fitness=True, anysp=True)
    assert "MIDFIELD + GOOD" in rules.time_best_test(h, {}, midshape="sharp-undulating")
    assert "PACE SUITS" in rules.two_bad_test(h, {}, pace=True)
    assert "TRACKS LIKE" in rules.course_times(h.db, "fakenham", similar=True)


def test_young_pedigree_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    h.db.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    bf = []
    for r in range(200):
        d = f"{2023 + r // 60}-{1 + r % 12:02d}-{1 + r % 28:02d}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap, cls, region, course, going, dist, rtype)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (f"R{r}", d, d, "Hurdle", 0, "Class 4", "GB", "Exeter", "Good",
                                                         17, "maiden"))
        h.db.execute("INSERT INTO cards VALUES (?,?,?)", (f"R{r}", d, b""))
        for k in range(5):
            hid = f"H{r}_{k}"
            h.db.execute("INSERT INTO horsesire VALUES (?,?)", (hid, "Young" if k == 0 else f"S{k}"))
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr) VALUES (?,?,?,?,0,1)",
                         (f"R{r}", hid, hid.lower(), k + 1))
            bf.append((f"R{r}", k, d, "Exeter", d, hid.lower(), 6.0, int(k == 0), 6.0, 5, 6.0, 1, 6.0, 1))
    h.db.executemany("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am,"
                     " p60, a60, p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    out = rules.best_pedigree_young(h, {})
    line = [ln for ln in out.splitlines() if "BEST SIRE for young horses" in ln][0]
    assert "ROI +" in line


def test_bb_price_10am_swaps_price(tmp_path, monkeypatch):
    from bbbot import steam
    from bbbot.bfhist import _ensure
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    h.db.execute("INSERT INTO bfhist (market_id,sel,day,venue,off,name,bsp,won,p10am,a10am,p60,a60,p30,a30) "
                 "VALUES ('m',1,'2024-01-01','X','2024-01-01','a',5,1,7.0,5,6.0,1,5.0,1)")
    h.db.commit()
    assert steam.load(h.db, {})["p30"][0] == 5.0
    monkeypatch.setenv("BB_PRICE", "10am")
    assert steam.load(h.db, {})["p30"][0] == 7.0


def test_feature_table_no_lookahead(tmp_path):
    import sqlite3, datetime
    from bbbot.bfhist import _ensure
    from bbbot.factors import SCHEMA
    from bbbot.history import History
    from bbbot import featuretable
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    # horse A: 3 runs at Fontwell (sharp-undulating): 1st, PU, 2nd; then today
    days = ["2016-01-10", "2016-03-01", "2016-06-15", "2016-07-01"]
    for k, d in enumerate(days):
        h.db.execute("INSERT INTO races2 (race_id,date,off,course,type,hcap,going,dist,cls) VALUES (?,?,?,?,?,?,?,?,?)",
                     (f"R{k}", d, "1:00", "Fontwell", "Hurdle", 1, "Soft", 18, "Class 4"))
        res = [(1, 0), (None, 1), (2, 0), (1, 0)][k]
        h.db.execute("INSERT INTO runs (race_id,horse_id,horse,pos,nf,ovr,wt,age,rating) VALUES (?,?,?,?,?,?,?,?,?)",
                     (f"R{k}", "A", "Aaa", res[0], res[1], 0 if res[0] == 1 else 3, 150, 6, 100 + k))
        h.db.execute("INSERT INTO runs (race_id,horse_id,horse,pos,nf,ovr,wt,age,rating) VALUES (?,?,?,?,?,?,?,?,?)",
                     (f"R{k}", f"B{k}", f"Bbb{k}", 2 if res[0] == 1 else 1, 0, 2, 160, 7, 110))
    h.db.commit()
    fp = str(tmp_path / "f.sqlite")
    r = featuretable.build(h.db, fp, {}, progress=None)
    assert r["rows"] == 8
    con = sqlite3.connect(fp)
    row = con.execute("SELECT pos1,pos2,pos3,dnf3,lto_won,n_jumps,shp_runs,shp_w,go_runs,days_off,last_firstback,"
                      "won,rating_chg2 FROM features WHERE race_id='R3' AND horse_id='A'").fetchone()
    # last 3 before today (newest first): 2, PU(99), 1 · not LTO winner · 3 jumps runs · all at this shape, 1 win
    assert row[:9] == (2, 99, 1, 1, 0, 3, 3, 1, 3)
    assert row[9] == 16 and row[10] == 1 and row[11] == 1 and row[12] == 2.0
    first = con.execute("SELECT n_jumps, pos1, days_off FROM features WHERE race_id='R0' AND horse_id='A'").fetchone()
    assert first == (0, None, None)   # nothing known before its first run
    assert "FACTOR TABLE" in featuretable.summary(fp)


def test_racemodel_finds_planted_edge(tmp_path):
    import sqlite3, numpy as np
    from bbbot import featuretable, racemodel
    rng = np.random.default_rng(1)
    path = str(tmp_path / "f.sqlite")
    con = sqlite3.connect(path)
    cols = [c for c, _ in featuretable.COLS]
    con.execute("CREATE TABLE features (" + ", ".join(f"{c} {t}" for c, t in featuretable.COLS) + ")")
    rows = []
    for r in range(3000):
        k = 6
        ab = rng.normal(0, 1, k)
        sp = rng.integers(0, 3, k)
        pt = np.exp(ab + 0.8 * sp / 2); pt /= pt.sum()
        pm = np.exp(ab); pm /= pm.sum()
        w = rng.choice(k, p=pt)
        for i in range(k):
            d = dict.fromkeys(cols)
            d.update(race_id=f"R{r:05d}", date=f"{2016 + r * 10 // 3000}-06-01", course="Fontwell",
                     shape="sharp-undulating", code="H", hcap=1, n_jumps=5, n_hcap=3, n_code=5, shp_runs=2,
                     shp_pl=int(sp[i]), shp_w=0, shp_rw=0, grp_runs=0, grp_w=0, grp_pl=0, grp_rw=0, shpgo_runs=0,
                     shpgo_pl=0, go_runs=0, go_w=0, go_pl=0, trip_runs=0, trip_w=0, trip_pl=0, hot_w=0, hot_n=0,
                     fresh=0, fresh_runs=0, fresh_pl=0, lto_won=0, last_ranwell=0, last_topweight=0,
                     last_excused=0, last_firstback=0, age=7, wt=150, p10am=float(1 / pm[i]), p30=float(1 / pm[i]), bsp=float(1 / pm[i]), won=int(i == w), field=k)
            rows.append(tuple(d[c] for c in cols))
    con.executemany("INSERT INTO features VALUES (" + ",".join("?" * len(cols)) + ")", rows)
    con.commit()
    con.close()
    out = racemodel.run(path)
    assert "model better" in out and "exact shape: place rate +" in out


def test_bred_untried_finds_new_ground_the_sire_likes(tmp_path, monkeypatch):
    import numpy as np

    from bbbot import steam
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    k = 0

    def race(day, going, runners, course="Exeter"):
        nonlocal k
        k += 1
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, going, dist, region) VALUES (?,?,?,?,'Hurdle',?,16.0,'GB')",
                     (f"r{k}", day, day, course, going))
        for hid, pos in runners:
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,?,0)", (f"r{k}", hid, hid, pos))
            h.db.execute("INSERT OR IGNORE INTO horsesire VALUES (?,?)", (hid, "Mudlark" if hid[0] == "m" else "Other"))
    for i in range(300):  # Mudlark's stock: win 1 in 20 on good, 1 in 2 on soft
        race(f"2019-{i % 12 + 1:02d}-{i % 28 + 1:02d}", "Good", [(f"m{i}", 1 if i % 20 == 0 else 3), (f"o{i}", 2), (f"p{i}", 4), (f"q{i}", 5)])
        race(f"2020-{i % 12 + 1:02d}-{i % 28 + 1:02d}", "Soft", [(f"mm{i}", 1 if i % 2 else 3), (f"oo{i}", 2), (f"pp{i}", 4), (f"qq{i}", 5)])
    rows = []
    for i in range(120):
        for j in range(3):  # a: three runs on good only; b: one of its three was already on soft
            race(f"2021-0{j + 1}-{i % 28 + 1:02d}", "Good", [(f"ma{i}", 4), (f"mb{i}", 4)] if j else [(f"ma{i}", 4)])
        race(f"2021-01-{i % 28 + 1:02d}", "Soft", [(f"mb{i}", 5), (f"z{i}", 4)])
        day = f"2022-0{i % 6 + 1}-{i % 28 + 1:02d}"
        race(day, "Soft", [(f"ma{i}", 1), (f"mb{i}", 2), (f"oa{i}", 3)], course=f"T{i % 9}")
        rows += [(day, f"ma{i}", 1), (day, f"mb{i}", 0)]
    h.db.commit()
    m = len(rows)
    o = {"won": np.array([r[2] for r in rows]), "day": np.array([int(r[0].replace("-", "")) for r in rows]),
         "name": np.array([r[1] for r in rows]), "mkt": np.repeat(np.arange(m // 2), 2), "p30": np.zeros(m),
         "p10": np.full(m, 6.0), "bsp": np.full(m, 5.0)}
    monkeypatch.setattr(steam, "load", lambda *a, **kw: o)
    t = rules.bred_untried_test(h, {})
    import re as _re
    count = lambda lab: sum(int(x) for x in _re.findall(r" n(\d+) .*(?:test|ROI)", t.split(lab)[1].split("\n\n")[0])[:2])  # noqa: E731
    assert "2022 100%" in t
    assert count("JUDGED") == 120 and "ROI -" not in t.split("JUDGED")[1].split("\n\n")[0]
    assert count("ALREADY tried it") == 120 and "ROI +" not in t.split("ALREADY tried it")[1].split("\n\n")[0]


def test_raider_one_runner_at_a_track_the_trainer_hardly_uses(tmp_path, monkeypatch):
    import re

    import numpy as np

    from bbbot import steam
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    k = 0

    def run(day, course, horses, typ="Hurdle"):
        nonlocal k
        k += 1
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type) VALUES (?,?,?,?,?)", (f"r{k}", day, day, course, typ))
        for hid, tr, jk in horses:
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, trainer_id, jockey_id, pos, nf) VALUES (?,?,?,?,?,2,0)",
                         (f"r{k}", hid, hid, tr, jk))
    rows = []
    for i in range(300):  # the trainer's normal business is all at Exeter
        run(f"2020-{i % 12 + 1:02d}-{i % 28 + 1:02d}", "Exeter", [(f"base{i}", "T", "J")])
    for i in range(160):
        day = f"2021-{i % 8 + 1:02d}-{i % 28 + 1:02d}"
        far = f"Far{i}"
        run(day, far, [(f"lone{i}", "T", "J")])  # one runner, never been: judged
        run(day, f"Two{i}", [(f"pair{i}", "T", "J")])
        run(day, f"Two{i}", [(f"mate{i}", "T", "X")], typ="Flat")  # a Flat runner there counts as a second runner
        rows += [(day, f"lone{i}", 1 if i % 2 else 0), (day, f"pair{i}", 0)]
    h.db.commit()
    m = len(rows)
    o = {"won": np.array([r[2] for r in rows]), "day": np.array([int(r[0].replace("-", "")) for r in rows]),
         "name": np.array([r[1] for r in rows]), "mkt": np.arange(m), "p30": np.zeros(m), "p10": np.full(m, 6.0),
         "bsp": np.full(m, 5.0)}
    monkeypatch.setattr(steam, "load", lambda *a, **kw: o)
    t = rules.raider_test(h, {})

    def count(lab):
        return sum(int(x) for x in re.findall(r" n(\d+) ", t.split(lab)[1].split("\n\n")[0]))
    assert "80 winners, 32 expected" in t.split("JUDGED")[1].split("\n")[0] and count("JUDGED") == 160
    assert count("(Poets Express type)") == 160
    assert count("compare: 2+ runners") == 160 and count("at a track it DOES use") == 0


def test_first_handicap_after_three_quiet_runs(tmp_path, monkeypatch):
    import re
    import sqlite3

    import numpy as np

    from bbbot import steam
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    k = 0

    def run(hid, day, hcap, pos, cls="Class 4", course="Exeter"):
        nonlocal k
        k += 1
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, hcap, cls, region, dist) VALUES"
                     " (?,?,?,?,'Hurdle',?,?,'GB',16.0)", (f"r{k}", day, day, course, hcap, cls))
        h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,?,0)", (f"r{k}", hid, hid, pos))
        return f"r{k}"
    rows, real = [], []
    for i in range(120):
        d = i % 28 + 1
        day = f"2025-06-{d:02d}"
        kinds = {"q": ((0, 6), (0, 5), (0, 9)), "p": ((0, 6), (0, 2), (0, 9)), "s": ((1, 6), (0, 5), (0, 9)),
                 "c": ((0, 6), (0, 5), (0, 9))}  # quiet / placed once / had a handicap / Class 3 today
        for g, prev in kinds.items():
            for m, (hc, pos) in enumerate(prev):
                run(f"{g}{i}", f"2025-0{m + 2}-{d:02d}", hc, pos)
            rid = run(f"{g}{i}", day, 1, 1, cls="Class 3" if g == "c" else "Class 5", course=f"T{i % 9}")
            rows.append((day, f"{g}{i}", int(g == "q" and i % 2 == 0)))
            real.append((rid, f"{g}{i}", day, 8.0))
    h.db.commit()
    n = len(rows)
    o = {"won": np.array([r[2] for r in rows]), "day": np.full(n, 0), "name": np.array([r[1] for r in rows]),
         "mkt": np.arange(n), "p30": np.zeros(n), "p10": np.full(n, 6.0), "bsp": np.full(n, 5.0)}
    o["day"] = np.array([int(r[0].replace("-", "")) for r in rows])
    monkeypatch.setattr(steam, "load", lambda *a, **kw: {**o})
    cnt = lambda t, lab: sum(int(x) for x in re.findall(r" n(\d+) ", t.split(lab)[1].split("\n\n")[0]))  # noqa: E731
    t = rules.first_handicap_test(h, {})
    assert "60 winners, 24 expected" in t.split("JUDGED")[1].split("\n")[0] and cnt(t, "JUDGED") == 120
    assert cnt(t, "but placed in one") == 120 and cnt(t, "NOT its first handicap") == 120 and "not downloaded yet" in t
    c = sqlite3.connect(str(tmp_path / "odds10.sqlite"))
    c.execute("CREATE TABLE p10 (race_id TEXT, horse_id TEXT, day TEXT, ex10 REAL)")
    c.executemany("INSERT INTO p10 VALUES (?,?,?,?)", real)
    c.commit()
    c.close()
    t = rules.first_handicap_test(h, {})
    assert "beat BSP 100%" in t.split("PROPER 10am")[1] and "CLV v BSP +60.0%" in t
    (tmp_path / "odds10.sqlite").unlink()  # --now: only the rule's own horses are asked for
    asked = []

    class Api:
        def _get(self, p):
            asked.append(p.split("/")[-1])
            return {"odds": [{"bookmaker": "Betfair Exchange", "history": [
                {"decimal": "7.0", "changed_at": "2025-01-01T08:00:00+00:00"}]}]}
    from bbbot import tenam
    monkeypatch.setattr(tenam, "PAUSE", 0)
    monkeypatch.setattr(tenam.fetch, "__defaults__", (0,))
    h.db.execute("UPDATE races2 SET off = date || 'T14:00:00+00:00'")
    t = rules.first_handicap_test(h, {}, api=Api())
    assert len(asked) == 120 and all(a[0] == "q" for a in asked)
    assert "priced: 120 of 120" in t and "CLV v BSP +40.0%" in t
