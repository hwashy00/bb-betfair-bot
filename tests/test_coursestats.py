from bbbot import coursestats
from bbbot.bfhist import _ensure
from bbbot.factors import SCHEMA
from bbbot.history import History


def test_course_report(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    _ensure(h.db)
    for r in range(120):
        d = f"{2018 + r // 30}-01-{1 + r % 28:02d}"
        h.db.execute("INSERT INTO races2 (race_id, date, off, course, type, going, dist, field) VALUES (?,?,?,?,?,?,?,?)",
                     (f"R{r}", d, d, "Exeter", "Hurdle", "Good" if r % 2 else "Soft", 17.0, 6))
        for k in range(6):
            h.db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, sp, style, age, trainer_id) VALUES"
                         " (?,?,?,?,0,?,?,?,?)", (f"R{r}", f"H{r}_{k}", f"h{r}x{k}", k + 1, 2.0 + k,
                                                  "F" if k == 0 else "H", 6, "T1"))
            h.db.execute("INSERT INTO bfhist (market_id, sel, day, name, p30, a30, won) VALUES (?,?,?,?,?,?,?)",
                         (f"R{r}", k, d, f"h{r}x{k}", 3.0 + k, 1.0, int(k == 0)))
    h.db.commit()
    out = coursestats.run(h, "Exeter", {"T1": "Paul Nicholls"})
    assert "COURSE REPORT · EXETER" in out and "favourite" in out and "Paul Nicholls" in out
    fr = [ln for ln in out.splitlines() if "front runner" in ln][0]
    assert "100% won" in fr

    w = coursestats.run(h, "Exeter", {"T1": "Paul Nicholls"}, winners=True)
    assert w.startswith("WINNERS AT EXETER")
