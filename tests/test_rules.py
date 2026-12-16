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
