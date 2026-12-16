import random

from bbbot import bftest, valuetest as vt
from bbbot.history import History


def test_bftest_runs_end_to_end(tmp_path, monkeypatch):
    random.seed(4)
    h = History(str(tmp_path / "h.sqlite"))
    from bbbot.bfsp import ensure
    ensure(h.db)
    d = vt.RunData()
    rows = []
    for r in range(1500):
        year = 2018 if r < 900 else (2023 if r < 1100 else 2025)
        day = f"{year}-03-{1 + r % 28:02d}"
        win = random.randrange(6)
        for k in range(6):
            good = k % 3 == 0
            toks = {"good = yes" if good else "good = no": 1, "trip": 1}
            nm = f"h{r}_{k}"
            d.add_run(toks, 0.0, k == win, day, f"R{r}", nm, 6.0, None, 6, 1)
            d.key.append((day, "Ayr", nm))
            d.cband.append("Class 4 handicap")
            if year >= 2023:
                b = random.uniform(5, 15)
                rows.append((day, "uk", f"E{r}", "", "", "", f"S{r}{k}", nm, int(k == win), b, b * 0.95, b * 1.05,
                             0, 0, 0, 0, 100.0, 0, 0))
    h.db.executemany("INSERT INTO bfsp VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    h.db.commit()
    monkeypatch.setattr(bftest, "_collect_all", lambda hist: d)
    out = bftest.run(h, {}, min_count=10)
    assert "CLEAN BETFAIR BACKTEST" in out and "M1 MODEL VALUE" in out and "M3 Harry's skip rules ALONE" in out
