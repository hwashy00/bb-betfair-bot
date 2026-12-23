from datetime import datetime, timedelta, timezone

from bbbot import livetest
from bbbot.factors import SCHEMA
from bbbot.history import History


class Note:
    def __init__(self):
        self.sent = []

    def send(self, m):
        self.sent.append(m)


def test_steamer_and_rule6_logged(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    for rid, d, pos, st in (("A", "2026-11-01", 1, "P"), ("B", "2026-12-01", 5, "H")):
        h.db.execute("INSERT INTO races2 (race_id, date, off) VALUES (?,?,?)", (rid, d, d))
        h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, style) VALUES (?,?,?,?,0,?)",
                     (rid, "X", "Got A Dream", pos, st))
    h.db.commit()
    start = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
    m1 = {"market_id": "1.1", "name": "2m1f Hcap Hrd", "venue": "Exeter", "start": start, "runners": {7: "Steamy"}}
    m2 = {"market_id": "1.2", "name": "2m4f Hcap Chs", "venue": "Exeter", "start": start, "runners": {9: "Got A Dream"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m1, m2])
    px = {"p60": {7: 10.0, 9: 9.0}, "p30": {7: 8.0, 9: 9.0}, "p10": {7: 8.0, 9: 8.0}}
    for snap, mins in (("p60", 58), ("p30", 28), ("p10", 8)):
        books = {"1.1": {"inplay": False, "runners": {7: (px[snap][7], 50)}},
                 "1.2": {"inplay": False, "runners": {9: (px[snap][9], 50)}}}
        lt.step(start - timedelta(minutes=mins), lambda ids, b=books: b)
    rules = {r[0] for r in h.db.execute("SELECT rule FROM livetest")}
    assert rules == {"A", "B"} and len(note.sent) == 1 and "RULE B" in note.sent[0]
    assert "paper bets yet" not in livetest.report(h)


def test_rule_c_stiff_novice(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("INSERT INTO races2 (race_id, date, off, course) VALUES ('A','2026-11-01','2026-11-01','Chepstow')")
    h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES ('A','X','Proven One',2,0)")
    h.db.commit()
    start = datetime(2026, 12, 17, 13, 15, tzinfo=timezone.utc)
    m = {"market_id": "1.3", "name": "2m1f Mdn Hrd", "venue": "Exeter", "start": start,
         "runners": {5: "Proven One", 6: "Never There"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m])
    lt.step(start - timedelta(minutes=28), lambda ids: {"1.3": {"inplay": False, "runners": {5: (6.0, 20), 6: (5.0, 20)}}})
    got = [r[0] for r in h.db.execute("SELECT horse FROM livetest WHERE rule='C'")]
    assert got == ["Proven One"] and "STIFF-TRACK NOVICE" in note.sent[0]
    assert livetest.is_stiff_novice("3m Nov Chs", "Cheltenham") and not livetest.is_stiff_novice("2m Hcap Hrd", "Exeter")


def test_rule_d_pedigree_says_shorter(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    sires = ["S1", "S2", "S3", "S6"]
    for s in sires:
        h.db.execute("INSERT INTO horsesire VALUES (?,?)", ("old" + s, s))
        h.db.execute("INSERT INTO horsesire VALUES (?,?)", ("new" + s, s))
    wins = ["S6"] * 15 + ["S1"] * 6 + ["S2"] * 3 + ["S3"]
    for k, w in enumerate(wins):
        rid = f"R{k}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, dist, going) VALUES "
                     "(?,'2025-01-01','2025-01-01','Wincanton','Hurdle',16.0,'Good')", (rid,))
        for s in sires:
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,?,0)",
                         (rid, "old" + s, "Old " + s, 1 if s == w else 2))
    h.db.commit()
    start = datetime(2026, 12, 17, 13, 50, tzinfo=timezone.utc)
    card = {"course": "Exeter", "type": "Hurdle", "distance_f": "16.0", "going": "Good To Soft",
            "off_dt": start.isoformat(),
            "runners": [{"horse_id": "new" + s, "horse": f"Horse {s} (IRE)"} for s in sires]}
    m = {"market_id": "1.4", "name": "2m1f Nov Hrd", "venue": "Exeter", "start": start,
         "runners": {1: "Horse S1", 2: "Horse S2", 3: "Horse S3", 6: "Horse S6"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m], [card])
    book = {"1.4": {"inplay": False, "runners": {1: (2.0, 9), 2: (3.0, 9), 3: (5.0, 9), 6: (10.0, 9)}}}
    lt.step(start - timedelta(minutes=28), lambda ids: book)
    got = [r[0] for r in h.db.execute("SELECT horse FROM livetest WHERE rule='D'")]
    assert got == ["Horse S6"] and any("RULE D" in s and "PEDIGREE says shorter" in s for s in note.sent)


def test_rule_e_best_pedigree_novice_hurdle(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    sires = ["S1", "S2", "S3", "S6"]
    for s in sires:
        h.db.execute("INSERT INTO horsesire VALUES (?,?)", ("old" + s, s))
        h.db.execute("INSERT INTO horsesire VALUES (?,?)", ("new" + s, s))
    wins = ["S6"] * 15 + ["S1"] * 6 + ["S2"] * 3 + ["S3"]
    for k, w in enumerate(wins):
        rid = f"R{k}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, dist, going) VALUES "
                     "(?,'2025-01-01','2025-01-01','Wincanton','Hurdle',16.0,'Good')", (rid,))
        for s in sires:
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,?,0)",
                         (rid, "old" + s, "Old " + s, 1 if s == w else 2))
    h.db.commit()
    start = datetime(2026, 12, 17, 13, 50, tzinfo=timezone.utc)
    card = {"course": "Exeter", "race_name": "Exeter Novices' Hurdle", "off_time": "1:50", "type": "Hurdle", "distance_f": "16.0", "going": "Good To Soft",
            "off_dt": start.isoformat(),
            "runners": [{"horse_id": "new" + s, "horse": f"Horse {s} (IRE)"} for s in sires]}
    m = {"market_id": "1.4", "name": "2m1f Nov Hrd", "venue": "Exeter", "start": start,
         "runners": {1: "Horse S1", 2: "Horse S2", 3: "Horse S3", 6: "Horse S6"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m], [card])
    book = {"1.4": {"inplay": False, "runners": {1: (2.0, 9), 2: (3.0, 9), 3: (5.0, 9), 6: (10.0, 9)}}}
    lt.step(start - timedelta(minutes=28), lambda ids: book)
    got = [r[0] for r in h.db.execute("SELECT horse FROM livetest WHERE rule='E'")]
    assert got == ["Horse S6"] and any("RULE E" in s for s in note.sent)
    assert any("RULE E today" in s and "Horse S6" in s for s in note.sent)
    assert h.db.execute("SELECT score FROM livetest WHERE rule='E'").fetchone()[0] > 1.5
    assert any("sire score" in s and "above 1.5" in s for s in note.sent)
    lst = livetest.rule_e_list(lt.ped)
    assert len(lst) == 1 and "Exeter" in lst[0] and "Horse S6" in lst[0]


def test_rule_f_galloping_3_to_8(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    sires = ["S1", "S2", "S3", "S6"]
    for s in sires:
        h.db.execute("INSERT INTO horsesire VALUES (?,?)", ("old" + s, s))
        h.db.execute("INSERT INTO horsesire VALUES (?,?)", ("new" + s, s))
    wins = ["S6"] * 15 + ["S1"] * 6 + ["S2"] * 3 + ["S3"]
    for k, w in enumerate(wins):
        rid = f"R{k}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, dist, going) VALUES "
                     "(?,'2025-01-01','2025-01-01','Wincanton','Hurdle',16.0,'Good')", (rid,))
        for s in sires:
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,?,0)",
                         (rid, "old" + s, "Old " + s, 1 if s == w else 2))
    h.db.commit()
    start = datetime(2026, 12, 17, 13, 50, tzinfo=timezone.utc)
    card = {"course": "Ffos Las", "race_name": "Exeter Novices' Hurdle", "off_time": "1:50", "type": "Hurdle", "distance_f": "16.0", "going": "Good To Soft",
            "off_dt": start.isoformat(),
            "runners": [{"horse_id": "new" + s, "horse": f"Horse {s} (IRE)"} for s in sires]}
    m = {"market_id": "1.4", "name": "2m1f Nov Hrd", "venue": "Ffos Las", "start": start,
         "runners": {1: "Horse S1", 2: "Horse S2", 3: "Horse S3", 6: "Horse S6"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m], [card])
    book = {"1.4": {"inplay": False, "runners": {1: (2.0, 9), 2: (3.0, 9), 3: (5.0, 9), 6: (8.0, 9)}}}
    lt.step(start - timedelta(minutes=28), lambda ids: book)
    rules = [r[0] for r in h.db.execute("SELECT rule FROM livetest")]
    assert rules == ["F"] and any("RULE F today" in s and "Horse S6" in s for s in note.sent)


def test_rule_g_flat_bred_sharp(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    h.db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    for hid, s in (("oldF", "SF"), ("oldJ", "SJ"), ("newF", "SF"), ("newJ", "SJ"), ("x1", "SJ"), ("x2", "SJ")):
        h.db.execute("INSERT INTO horsesire VALUES (?,?)", (hid, s))
    for k in range(25):
        for hid, typ in (("oldF", "Flat"), ("oldJ", "Hurdle")):
            rid = f"{hid}{k}"
            h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, dist, going) VALUES "
                         "(?,'2025-01-01','2025-01-01','Wolverhampton',?,16.0,'Good')", (rid, typ))
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,1,0)", (rid, hid, hid))
    h.db.commit()
    start = datetime(2026, 12, 17, 14, 20, tzinfo=timezone.utc)
    card = {"course": "Taunton", "race_name": "Taunton Maiden Hurdle", "type": "Hurdle", "distance_f": "16.0",
            "going": "Good", "off_dt": start.isoformat(),
            "runners": [{"horse_id": hid, "horse": nm} for hid, nm in
                        (("newF", "Speedy (FR)"), ("newJ", "Stout"), ("x1", "Other One"), ("x2", "Other Two"))]}
    m = {"market_id": "1.7", "name": "2m Mdn Hrd", "venue": "Taunton", "start": start,
         "runners": {1: "Speedy", 2: "Stout", 3: "Other One", 4: "Other Two"}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-17", [m], [card])
    assert any("RULE G today" in s and "Speedy (100% Flat)" in s for s in note.sent)
    txt = livetest.all_runners_text(lt.ped)
    assert "Stout" in txt and "Other Two" in txt and "FLAT-BRED" in txt
    book = {"1.7": {"inplay": False, "runners": {1: (6.0, 9), 2: (5.0, 9), 3: (3.0, 9), 4: (8.0, 9)}}}
    lt.step(start - timedelta(minutes=28), lambda ids: book)
    assert [r[0] for r in h.db.execute("SELECT horse FROM livetest")] == ["Speedy"]
    assert any("RULE G" in s and "100% on the Flat" in s for s in note.sent)


def test_rule_h_prominent_no_leader_sharp(tmp_path):
    from datetime import date as _d
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    styles = {"Pace Pal": "P", "Sitter": "H", "Mid One": "M", "Prom Two": "P", "Backer": "H", "Shorty": "P"}
    k = 0
    for nm, st in styles.items():
        for j in range(4):
            k += 1
            d = (_d.today() - timedelta(days=30 + j)).isoformat()
            h.db.execute("INSERT INTO races2 (race_id, date, off, course, type) VALUES (?,?,?,'Fontwell','Hurdle')",
                         (f"r{k}", d, d))
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, style) VALUES (?,?,?,2,0,?)",
                         (f"r{k}", nm, nm, st))
    h.db.commit()
    start = datetime(2026, 12, 19, 14, 20, tzinfo=timezone.utc)
    m = {"market_id": "1.8", "name": "2m4f Hcap Hrd", "venue": "Fontwell", "start": start,
         "runners": {i + 1: nm for i, nm in enumerate(styles)}}
    note = Note()
    lt = livetest.LiveTest(h.db, note, "2026-12-19", [m])
    book = {"1.8": {"inplay": False, "runners": {1: (12.0, 9), 2: (6.0, 9), 3: (10.0, 9), 4: (15.0, 9),
                                                  5: (11.0, 9), 6: (4.0, 9)}}}
    lt.step(start - timedelta(minutes=28), lambda ids: book)
    got = sorted(r[0] for r in h.db.execute("SELECT horse FROM livetest WHERE rule='H'"))
    assert got == ["Pace Pal", "Prom Two"]  # prominent at 8/1-20/1; Shorty prominent but 3/1
    assert any("RULE H" in s for s in note.sent)


def test_rule_i_pick_quickest_similar_track_clear():
    race = {"g": "sharp", "dist": 16.0,
            "ids": {"fast": "h1", "slow": "h2", "mid": "h3", "other": "h4"},
            "figs": {"h1": [(-0.5, "sharp", False, 2), (0.3, "stiff", True, 3)],
                     "h2": [(0.1, "sharp", True, 3)], "h3": [(-0.2, "sharp", True, 1)], "h4": [(0.0, "stiff", True, 0)]},
            "sty": {"h1": 1, "h2": 2, "h3": 2, "h4": 1}}
    runners = {1: "Fast", 2: "Slow", 3: "Mid", 4: "Other"}
    got = livetest.rule_i_pick(runners, {1: 8.0, 2: 5.0, 3: 4.0, 4: 6.0}, race)
    assert got and got[0][0] == 1 and abs(got[0][2] - 4.8) < 1e-6 and got[0][3] is False and got[0][5] == "strong"
    assert livetest.rule_i_pick(runners, {1: 30.0, 2: 5.0, 3: 4.0, 4: 6.0}, race) == []  # bigger than 20/1
    race["figs"]["h3"] = [(-0.4, "sharp", True, 1)]  # only 1.6s clear now
    assert livetest.rule_i_pick(runners, {1: 8.0, 2: 5.0, 3: 4.0, 4: 6.0}, race) == []


def test_lto_winners_last_run_only(tmp_path):
    import sqlite3
    db = sqlite3.connect(str(tmp_path / "x.sqlite"))
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, pos INTEGER)")
    db.executemany("INSERT INTO races2 VALUES (?,?)", [("r1", "2026-11-01"), ("r2", "2026-12-01"), ("r3", "2026-12-25")])
    db.executemany("INSERT INTO runs VALUES (?,?,?)", [("r1", "a", 1), ("r2", "a", 4), ("r1", "b", 3), ("r2", "b", 1),
                                                       ("r3", "c", 1)])
    assert livetest.lto_winners(db, {"a", "b", "c"}, "2026-12-20") == {"b"}


def test_rule_j_pick():
    from bbbot.livetest import rule_j_pick
    run = {1: "Aa", 2: "Bb", 3: "Cc", 4: "Dd", 5: "Ee"}
    px = {1: 5.0, 2: 8.0, 3: 12.0, 4: 30.0, 5: 4.0}
    sty = {"aa": (0, 2.0, 6), "bb": (1, 2.2, 6), "cc": (0, 3.5, 6), "dd": (0, 2.0, 6), "ee": (0, 2.9, 6)}
    dnf = {"aa": True, "bb": False, "cc": True, "dd": True}
    assert rule_j_pick(run, px, sty, dnf) == [(1, 5.0, "prominent, no leader")]
    sty2 = {"aa": (3, 1.2, 6), "bb": (2, 1.5, 6), "cc": (0, 3.5, 6), "dd": (0, 2.0, 6), "ee": (0, 2.9, 6)}
    assert rule_j_pick(run, px, sty2, dnf) == [(3, 12.0, "held up, strong pace")]
    assert rule_j_pick(run, px, dict(sty2, bb=(0, 2.0, 6)), dnf) == []


def test_rule_k_fitness_list(tmp_path):
    import sqlite3
    from bbbot.factors import SCHEMA
    from bbbot.livetest import fitness_list
    db = sqlite3.connect(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        db.execute(sc)
    # oldest -> newest: a run after a 90-day break, PU, beaten 30L, PU, then 5th of 9 at 22/1 at Lingfield
    runs = [("2026-05-01", 3, 0, 2, 5.0, "Fontwell"), ("2026-07-30", None, 1, None, 33.0, "Uttoxeter"),
            ("2026-09-01", 7, 0, 30, 40.0, "Haydock"), ("2026-10-15", None, 1, None, 50.0, "Fontwell"),
            ("2026-12-12", 5, 0, 12, 23.0, "Lingfield")]
    for k, (d, pos, nf, ovr, sp, crs) in enumerate(runs):
        db.execute("INSERT INTO races2 (race_id,date,course,type,field) VALUES (?,?,?,?,?)", (f"R{k}", d, crs, "Chase", 9))
        db.execute("INSERT INTO runs (race_id,horse_id,horse,pos,nf,ovr,sp) VALUES (?,?,?,?,?,?,?)",
                   (f"R{k}", "h1", "Just Forty", pos, nf, ovr, sp))
    got = fitness_list(db, {"justforty"}, "2026-12-22")
    assert got["justforty"][:2] == ("Lingfield", 23.0) and got["justforty"][2] is True


def test_health_counts_priced_races_and_rule_a_moves():
    import sqlite3

    from bbbot import livetest
    db = sqlite3.connect(":memory:")
    livetest.ensure(db)
    db.execute("CREATE TABLE runs (race_id, horse_id, horse)")
    db.execute("CREATE TABLE races2 (race_id, date, off, type, hcap)")
    db.execute("CREATE TABLE bspall (day, market_id, sel, horse, venue, start, bsp)")
    db.execute("CREATE TABLE bfhist (market_id, sel, day, name, won, p60, a60, p30, a30)")
    for r in (1, 2):
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,1)", (f"r{r}", "2026-12-18", "", "Hurdle"))
        for s in (1, 2, 3):
            db.execute("INSERT INTO runs VALUES (?,?,?)", (f"r{r}", f"h{r}{s}", f"Horse {r}{s} (IRE)"))
            db.execute("INSERT INTO bspall VALUES (?,?,?,?,?,?,?)", ("2026-12-18", f"m{r}", s, f"Horse {r}{s}", "", "", 5))
    for s, p60 in ((1, 6.0), (2, 5.5), (3, 5.0)):  # race 1 only: 20%, 10%, 0% shorter at 5.0
        db.execute("INSERT INTO livepx VALUES ('2026-12-18','m1',?,'p60',?)", (s, p60))
        db.execute("INSERT INTO livepx VALUES ('2026-12-18','m1',?,'p30',5.0)", (s,))
    db.execute("INSERT INTO races2 VALUES ('o','2025-05-01','','Hurdle',1)")
    for s, p60 in ((1, 6.0), (2, 5.0)):
        db.execute("INSERT INTO runs VALUES ('o',?,?)", (f"o{s}", f"Old {s}"))
        db.execute("INSERT INTO bfhist VALUES ('x',?,'2025-05-01',?,0,?,1,5.0,1)", (s, f"Old {s}", p60))
    t = livetest.health(db)
    assert "2 races (2 jumps) · priced at 60m 1, 30m 1, 10m 0" in t
    assert "handicap hurdles: 2, with both prices 1 · 3/1-20/1 runners 3 · shortened 10%+ 2, 15%+ 1, 20%+ (Rule A) 1" in t
    assert "1 of 2 shortened 20%+ (50.0%) v live on best-back prices 33.3%" in t


def test_rule_a_scored_at_sp_beside_the_30_minute_price(tmp_path):
    import json
    h = History(str(tmp_path / "h.sqlite"))
    assert "no bets logged" in livetest.rule_a_sp(h)
    from bbbot import pricelog
    pricelog.ensure(h.db)
    # horse, rule, 30-min price, SP, finishing position (None = no result on file)
    for k, (nm, rule, taken, sp, pos) in enumerate((("Good Thing (IRE)", "A", 8.0, 10.0, "1"), ("Also Ran", "A", 5.0, 4.0, "3"),
                                                    ("Not Yet", "A", 6.0, None, None), ("No Price", "A", 6.0, None, "1"),
                                                    ("Other Rule", "K", 9.0, 9.0, "1"))):
        h.db.execute("INSERT INTO livetest (day, rule, market_id, sel, horse, venue, race, start, p60, p30, taken) VALUES"
                     " ('2026-12-20',?,?,?,?,'Ayr','2m Hcap Hrd',?,?,?,?)", (rule, f"1.{k}", k, nm, f"2026-12-20T1{k}:00:00+00:00", 11.0, taken, taken))
        if sp:
            h.db.execute("INSERT INTO bspall VALUES ('2026-12-20',?,?,?,'Ayr','',?)", (f"1.{k}", k, nm, sp))
        if pos:
            h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", (f"r{k}", "2026-12-20", json.dumps(
                {"date": "2026-12-20", "runners": [{"horse": nm, "position": pos}]})))
    h.db.commit()
    t = livetest.rule_a_sp(h, bets=True)
    head = t.splitlines()[0]
    assert "2 of 100 bets · 1 won v 0.3 expected" in head or "2 of 100 bets · 1 won v 0.4 expected" in head
    assert "at SP +7.8 pts" in head and "30-min price +5.9 pts" in head and "1 with no result yet" in head and "1 with no SP" in head
    assert "Good Thing (IRE) · 60 min 11.00 -> 30 min 8.00 -> SP 10.00 · WON" in t and "Other Rule" not in t
    assert "RULE A AT SP" in livetest.report(h)
