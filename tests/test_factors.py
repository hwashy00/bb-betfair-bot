import json
import random

from bbbot.factors import build_index, factor_test, target_rows
from bbbot.history import History


def _race(i, day, horses, rng, course="Newbury", rtype="Hurdle", name="Handicap Hurdle"):
    runners = []
    for pos, h in enumerate(rng.sample(horses, 5), 1):
        runners.append({"horse_id": h, "horse": h + (" (FR)" if h == "h1" else ""), "position": str(pos),
                        "ovr_btn": str(0 if pos == 1 else pos * 2), "or": str(100 + int(h[1:])), "rpr": str(100 + pos),
                        "bsp": str(2 + pos), "weight_lbs": str(150 + int(h[1:])), "age": "6",
                        "comment": "made all, eased" if pos == 1 else "held up, mistake 3 out, stayed on"})
    return {"race_id": f"r{i}", "date": day, "off_dt": day + "T14:00", "course": course, "type": rtype,
            "race_name": name, "going": "Soft" if i % 2 else "Good", "dist_f": "16f", "region": "GB",
            "class": "Class 4", "runners": runners}


def test_index_and_factor_test(tmp_path):
    rng = random.Random(1)
    h = History(str(tmp_path / "h.sqlite"))
    horses = [f"h{i}" for i in range(8)]
    days = [f"2026-{m:02d}-{d:02d}" for m in range(1, 13) for d in (3, 17)]
    for i, day in enumerate(days):
        course = ["Newbury", "Fontwell", "Sandown"][i % 3]
        rc = _race(i, day, horses, rng, course=course, rtype="Chase" if i > 12 else "Hurdle")
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], day, json.dumps(rc)))
    h.db.execute("CREATE TABLE careers (horse_id TEXT PRIMARY KEY, fetched TEXT, n INTEGER, raw TEXT)")
    old = [_race(100 + j, f"2025-{m:02d}-10", horses, rng, rtype="NH Flat", name="Bumper") for j, m in enumerate((3, 4, 5))]
    h.db.execute("INSERT INTO careers VALUES ('h1','x',3,?)", (json.dumps(old),))
    h.db.commit()
    info = build_index(h)
    assert info["races"] == 27 and info["runs"] == 27 * 5
    rows = list(target_rows(h))
    assert len(rows) == 24 * 5
    first = [f for f, *_ in rows if "days since run" in f]
    assert any(f.get("mark vs last win") for f in first)
    assert any("LTO race hot × close" in f for f in first)
    assert any("chase debut, hurdle runs" in f for f in first)
    txt = factor_test(h, min_n=5)
    assert "conditions gate" in txt and "A/E" in txt


def test_model_and_diag(tmp_path):
    from bbbot.factors import diag, model_test
    rng = random.Random(2)
    h = History(str(tmp_path / "m.sqlite"))
    horses = [f"h{i}" for i in range(10)]
    for i in range(120):
        day = f"2026-{1 + i // 11:02d}-{1 + i % 11 * 2:02d}"
        rc = _race(i, day, horses, rng, course=["Newbury", "Fontwell", "Sandown"][i % 3])
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], day, json.dumps(rc)))
    h.db.commit()
    build_index(h)
    txt = model_test(h, min_n=20)
    assert "log-loss" in txt and "market slope" in txt
    assert "runs" in diag(h)


def test_flat_draw_factors(tmp_path):
    import json as _j
    import random as _r

    from bbbot.factors import build_index, target_rows
    from bbbot.history import History

    rng = _r.Random(5)
    h = History(str(tmp_path / "h.sqlite"))
    horses = [f"h{i}" for i in range(8)]
    for i, day in enumerate([f"2026-{m:02d}-05" for m in range(1, 10)]):
        rc = _race(i, day, horses, rng)
        rc["type"] = "Flat"
        rc["runners"] += [{"horse_id": f"x{i}{k}", "horse": f"x{i}{k}", "position": str(6 + k), "bsp": "20",
                           "weight_lbs": "130", "age": "4", "comment": "held up"} for k in range(3)]
        for k, rn in enumerate(rc["runners"]):
            rn["draw"] = str(k + 1)
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], day, _j.dumps(rc)))
    h.db.commit()
    build_index(h)
    assert h.db.execute("SELECT COUNT(*) FROM runs WHERE draw IS NOT NULL").fetchone()[0] > 0
    toks = {f.get("draw third") for f, *_ in target_rows(h, codes="F")}
    assert {"low", "high"} <= toks


def test_old_index_without_draw_column_still_works(tmp_path):
    from bbbot.factors import run_sql, RUN_SQL
    from bbbot.history import History

    h = History(str(tmp_path / "h.sqlite"))
    h.db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT)")
    assert "NULL AS draw" in run_sql(h.db)
    assert run_sql(h.db, RUN_SQL) != RUN_SQL


def test_top_grade_track_fit_token():
    from bbbot.factors import _track_fit
    t = {"course": "Cheltenham", "type": "Chase", "going": "Soft", "dist": 20.0, "cls": "Class 2"}
    prev = [{"course": "Cheltenham", "type": "Chase", "going": "Soft", "dist": 24.0, "pos": 2, "nf": 0, "err": 0},
            {"course": "Newbury", "type": "Chase", "going": "Good", "dist": 20.0, "pos": 1, "nf": 0, "err": 0}]
    f = _track_fit(t, prev, "stiff")
    assert f["TOP-GRADE track fit"] == "5-6" and f["TOP-GRADE stays further, stiff track"] == "yes"


def test_usual_style_matches_pstyle_rule():
    from bbbot.factors import usual_style
    assert usual_style([{"style": "F"}]) is None
    assert usual_style([{"style": "F"}, {"style": "F"}, {"style": "P"}]) == "F"
    assert usual_style([{"style": "H"}, {"style": None}, {"style": "M"}, {"style": "H"}]) == "H"



def test_sire_fences_reads_sirestat(tmp_path):
    import sqlite3
    from bbbot import factors
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE horsesire (horse_id TEXT PRIMARY KEY, sire TEXT)")
    db.execute("CREATE TABLE sirestat (sire TEXT PRIMARY KEY, hn INT, hw INT, hg INT, cn INT, cw INT, cg INT)")
    db.execute("INSERT INTO horsesire VALUES ('h1', 'Chaser Sire')")
    db.execute("INSERT INTO sirestat VALUES ('Chaser Sire', 200, 20, 50, 100, 15, 40)")  # 25% vs 40% good runs
    db.execute("INSERT INTO sirestat VALUES ('Thin', 10, 1, 2, 5, 1, 1)")
    assert factors._sire_fences(db, {"horse_id": "h1"}) == "sire better over fences"
    assert factors._sire_fences(db, {"horse_id": "x", "sire": "Thin"}) == "sire: too few runs"
    assert factors._sire_fences(db, {"horse_id": "x"}) == "unknown sire"


def test_sire_kind_jumps_flat_chase():
    import sqlite3
    from bbbot import factors
    factors._SIRE_KIND.clear()
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE sirestat (sire TEXT PRIMARY KEY, hn INT, hw INT, hg INT, cn INT, cw INT, cg INT, fn INT)")
    db.execute("INSERT INTO sirestat VALUES ('Chasey', 100, 10, 30, 100, 15, 45, 5)")
    db.execute("INSERT INTO sirestat VALUES ('Jumpy', 100, 10, 30, 100, 15, 30, 5)")
    db.execute("INSERT INTO sirestat VALUES ('Flatty', 20, 1, 5, 10, 1, 3, 400)")
    db.execute("INSERT INTO sirestat VALUES ('Dual', 60, 5, 15, 20, 2, 5, 60)")
    assert [factors.sire_kind(db, s) for s in ("Chasey", "Jumpy", "Flatty", "Dual", None, "Nobody")] == \
        ["chase sire", "jumps sire", "flat sire", "dual", "unknown", "unknown"]
