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
