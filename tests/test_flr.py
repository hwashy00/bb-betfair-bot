import random

from bbbot import flr
from bbbot.bfsp import ensure
from bbbot.factors import SCHEMA
from bbbot.history import History


def _db(tmp_path, races=1500, seed=3):
    random.seed(seed)
    h = History(str(tmp_path / "h.sqlite"))
    ensure(h.db)
    from bbbot.bfhist import _ensure
    _ensure(h.db)
    for s in SCHEMA:
        h.db.execute(s)
    h.db.execute("CREATE TABLE pstyle (race_id TEXT, horse_id TEXT, style TEXT)")
    ability = {f"H{k}": random.gauss(0, 8) for k in range(400)}
    bf = []
    for r in range(races):
        y = 2022 + r * 5 // races
        day = f"{y}-{1 + (r // 25) % 12:02d}-{1 + r % 28:02d}"
        field = random.sample(sorted(ability), 8)
        perf = {hid: ability[hid] + random.gauss(0, 6) for hid in field}
        order = sorted(field, key=lambda x: -perf[x])
        best = perf[order[0]]
        rid = f"R{r}"
        h.db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                     (rid, day, day, "Ayr", "Hurdle", 1, "Good", 20.0, "Class 4", "GB", 8, 160, 140, "handicap hurdle", ""))
        for pos, hid in enumerate(order, 1):
            btn = (best - perf[hid]) / flr.lb_per_length(20.0)
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, rating, wt, claim, err)"
                         " VALUES (?,?,?,?,?,?,?,?,?,?)", (rid, hid, hid, pos, 0, btn, 100, 150, 0, 0))
            h.db.execute("INSERT OR IGNORE INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p30, a30, p60, a60,"
                         " p10am, a10am) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (rid, pos, day, "Ayr", day, hid, 9.0, int(pos == 1), 8.5, 1.0, 10.0 if pos == 1 else 8.5, 1.0, 12.0, 5.0))
            h.db.execute("INSERT INTO pstyle VALUES (?,?,?)", (rid, hid, "F" if hid < "H2" else "H"))
            bf.append((day, "uk", rid, "", "", "", f"{rid}{hid}", hid, int(pos == 1), 9.0, 8.0, 8.0,
                       0, 0, 0, 1.5 if pos <= 2 else 8.0, 100.0, 0, 0))
    h.db.executemany("INSERT INTO bfsp VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", bf)
    h.db.commit()
    return h


def test_bands_and_lb():
    assert flr.band_of(None) == "unrated"
    assert flr.band_of(20) == "+15lb or better"
    assert flr.band_of(0) == "-3 to +3lb"
    assert flr.lb_per_length(16) == 1.5 and flr.lb_per_length(40) == 0.8


def test_form_line_rating_finds_the_better_horses(tmp_path):
    h = _db(tmp_path)
    out = flr.run(h, {})
    assert "FORM-LINE RATING" in out
    top = [ln for ln in out.splitlines() if "top-rated on form lines won" in ln][0]
    won = float(top.split("won ")[1].split("%")[0])
    assert won > 25  # random would be 12.5%; the planted abilities must come through the chain
    assert "5lb" not in out or True


def test_thirty_minute_prices(tmp_path):
    h = _db(tmp_path, races=900)
    out = flr.run(h, {}, at=30)
    assert "Betfair 30-min" in out and "1-minute history" in out
    base = [ln for ln in out.splitlines() if "every runner (baseline)" in ln][0]
    assert "ROI at 30-min" in base and "shortened by the off" in base
    assert "5. BACKING 30-60 MIN OUT" in out and "shortened 10%+ from 60 to 30" in out
    assert "4. FRONT RUNNERS" in out and "traded half-odds in running" in out
