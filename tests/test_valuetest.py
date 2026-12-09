import numpy as np

from bbbot import valuetest as vt


def test_conditional_logit_recovers_planted_factor():
    rng = np.random.default_rng(0)
    races, size, T = 3000, 8, 4
    n = races * size
    X = (rng.random((n, T)) < 0.3).astype(float)
    true = np.array([0.9, 0.0, -0.6, 0.0])
    s = X @ true
    race_start = np.arange(0, n, size)
    p = vt._softmax_by_race(s, race_start)
    y = np.zeros(n)
    for r in range(races):
        y[r * size + rng.choice(size, p=p[r * size:(r + 1) * size])] = 1
    rows, cols = np.nonzero(X)
    w = vt.fit_form(rows, cols, n, T, y, race_start, ridge=1.0)
    assert abs(w[0] - 0.9) < 0.2 and abs(w[2] + 0.6) < 0.2 and abs(w[1]) < 0.2


def test_design_rows_and_market_tokens_left_out():
    d = vt.RunData()
    d.add_run({"a": 1, "CORE × price": "BSP <5", "BSP vs best bookie price": "x"}, 4.0, True, "2025-05-01", "r1", "h1", 4.5)
    d.add_run({"a": 0, "b": 2}, 3.0, False, "2025-05-01", "r1", "h2", 3.0)
    assert not any("price" in n or "BSP" in n for n in d.names)
    flat, offs, *_ = d.arrays()
    keep_cols = np.arange(len(d.names))
    rows, cols = vt._design(d, np.array([1, 0]), keep_cols, flat, offs)
    assert sorted(zip(rows.tolist(), [d.names[c] for c in cols])) == [(0, "a = 0"), (0, "b = 2"), (1, "a = 1")]


def test_run_end_to_end(monkeypatch):
    rng = np.random.default_rng(1)
    d = vt.RunData()
    bk = {}
    days = ["2023-05-01", "2024-06-01", "2025-06-01", "2026-04-01"]
    for r in range(2400):
        day = days[r % 4]
        p = rng.dirichlet(np.ones(8) * 2)
        good = rng.random(8) < 0.3
        q = p * np.where(good, 1.8, 1.0)
        q /= q.sum()
        win = rng.choice(8, p=q)
        for h in range(8):
            d.add_run({"good": int(good[h]), "noise": int(rng.integers(3))}, 1 / p[h], h == win, day, f"r{r}", f"h{r}-{h}", 1 / p[h])
            if day >= "2025-03-01":
                bk[(f"r{r}", f"h{r}-{h}")] = (1.15 / p[h], "sample")
    monkeypatch.setattr(vt, "collect", lambda hist: d)
    monkeypatch.setattr(vt, "bookie_prices", lambda hist: bk)
    txt = vt.run(None, min_count=50)
    assert "OUR ODDS vs THE BOOKIES" in txt and "MORE accurate" in txt
    assert "good = 1" in txt and "gap ≥10%" in txt
