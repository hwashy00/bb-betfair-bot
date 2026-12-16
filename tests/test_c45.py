import random

from bbbot import c45, valuetest as vt
from bbbot.bfsp import ensure
from bbbot.history import History


def test_c45_walk_forward_finds_a_planted_edge(tmp_path, monkeypatch):
    random.seed(5)
    h = History(str(tmp_path / "h.sqlite"))
    ensure(h.db)
    d = vt.RunData()
    rows = []
    for r in range(2600):
        y = 2023 + r // 900
        day = f"{y}-{1 + (r // 75) % 12:02d}-{1 + r % 28:02d}"
        edge = [k % 4 == 0 for k in range(8)]
        w = [2.0 if e else 1.0 for e in edge]
        win = random.choices(range(8), weights=w)[0]
        for k in range(8):
            toks = {"race type (all runners)": "handicap hurdle"}
            if edge[k]:
                toks["INTENT quick return (≤14 days)"] = "after a good run"
            else:
                toks["days since run"] = "31-60"
            nm = f"h{r}_{k}"
            d.add_run(toks, 0.0, k == win, day, f"R{r}", nm, 9.0, None, 8, 1)
            d.key.append((day, "Ayr", nm))
            d.cband.append("Class 4 handicap")
            rows.append((day, "uk", f"E{r}", "", "", "", f"S{r}{k}", nm, int(k == win), 9.0, 9.0, 9.0,
                         0, 0, 0, 0, 100.0, 0, 0))
    h.db.executemany("INSERT INTO bfsp VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    h.db.commit()
    monkeypatch.setattr(c45, "_collect_all", lambda hist: d)
    out = c45.run(h, {}, min_count=10)
    assert "CLASS 4/5 HANDICAP HURDLES" in out and "INTENT quick return" in out
    best = [ln for ln in out.splitlines() if "10%+ better than near-off" in ln][0]
    assert "ROI at BSP +" in best  # the planted edge (x2 chance at a flat 8/1) is found walk-forward
