import random

import numpy as np

from bbbot import steam
from bbbot.bfhist import _ensure
from bbbot.history import History


def test_tick_down():
    assert list(steam.tick_down(np.array([5.0, 12.0, 2.5, 1.5]))) == [4.9, 11.5, 2.48, 1.49]


def test_steamers_found(tmp_path):
    random.seed(2)
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    rows = []
    for r in range(3000):
        day = f"{2016 + r // 300}-{1 + r % 12:02d}-{1 + r % 28:02d}"
        steamer = r % 8
        w = [3.0 if k == steamer else 1.0 for k in range(8)]
        win = random.choices(range(8), weights=w)[0]
        for k in range(8):
            p60 = 9.0
            p30 = 6.5 if k == steamer else 9.5
            rows.append((f"M{r}", k, day, "Ayr", day, f"h{r}_{k}", 9.0, int(k == win), 9.0, 5, p60, 1, p30, 1))
    h.db.executemany("INSERT INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am, p60, a60,"
                     " p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    h.db.commit()
    out = steam.run(h, {})
    line = [ln for ln in out.splitlines() if "shortened 20%+ " in ln and "n" in ln][0]
    assert "ROI +" in line


def test_no_form_section(tmp_path):
    from bbbot.factors import SCHEMA
    h = History(str(tmp_path / "h.sqlite"))
    _ensure(h.db)
    for sc in SCHEMA:
        h.db.execute(sc)
    rows = []
    for r in range(400):
        day = f"{2016 + r // 40}-{1 + r % 12:02d}-{1 + r % 28:02d}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, type, hcap) VALUES (?,?,?,?,?)",
                     (f"R{r}", day, day, "Flat", 0))
        for k in range(8):
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse) VALUES (?,?,?)", (f"R{r}", f"H{r}_{k}", f"h{r}_{k}"))
            rows.append((f"M{r}", k, day, "Ayr", day, f"h{r}_{k}", 9.0, int(k == 0), 9.0, 5, 12.0 if k == 0 else 9.0,
                         1, 8.0 if k == 0 else 9.5, 1))
    h.db.executemany("INSERT INTO bfhist (market_id, sel, day, venue, off, name, bsp, won, p10am, a10am, p60, a60,"
                     " p30, a30) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    h.db.commit()
    out = steam.run(h, {})
    line = [ln for ln in out.splitlines() if "DEBUT (never run) - shortened 20%+" in ln][0]
    assert "n400" in line and "ROI +" in line
