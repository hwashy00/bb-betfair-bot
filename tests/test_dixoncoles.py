import math
from datetime import date, timedelta

import numpy as np

from bbbot import dixoncoles as dc
from bbbot import football as fb


def test_markets_are_probabilities():
    p = dc.markets(1.5, 1.1, -0.1)
    assert abs(p["home"] + p["draw"] + p["away"] - 1) < 1e-9
    assert 1 > p["over1.5"] > p["over2.5"] > p["over3.5"] > 0
    assert 0 < p["btts"] < 1
    # negative rho = more 0-0 / 1-1 than plain Poisson
    assert dc.score_matrix(1.2, 1.0, -0.15)[0, 0] > dc.score_matrix(1.2, 1.0, 0.0)[0, 0]


def _simulate(path, seasons=4, nt=20, seed=0, odds_noise=0.0):
    rng = np.random.default_rng(seed)
    att = np.exp(rng.normal(0, 0.25, nt))
    dfn = np.exp(rng.normal(0, 0.25, nt))
    home = 1.25
    db = fb.connect(path)
    ph = ",".join("?" * len(fb.FIELDS))
    rows = []
    for s in range(seasons):
        start = date(2018 + s, 8, 1)
        k = 0
        for i in range(nt):
            for j in range(nt):
                if i == j:
                    continue
                lam, mu = home * att[i] * dfn[j], att[j] * dfn[i]
                hg, ag = rng.poisson(lam), rng.poisson(mu)
                p = dc.markets(lam, mu, -0.05)
                pr = lambda q: round(1 / (q * 1.03 * math.exp(rng.normal(0, odds_noise))), 3)  # noqa: E731
                d = (start + timedelta(days=3 * (k // 10))).isoformat()
                k += 1
                row = dict.fromkeys(fb.FIELDS)
                row.update(season=f"{(18 + s):02d}{(19 + s):02d}", div="E0", date=d, home=f"T{i}", away=f"T{j}",
                           fthg=hg, ftag=ag, ph=pr(p["home"]), pd=pr(p["draw"]), pa=pr(p["away"]),
                           pch=pr(p["home"]), pcd=pr(p["draw"]), pca=pr(p["away"]),
                           pu=pr(1 - p["over2.5"]), po=pr(p["over2.5"]),
                           pcu=pr(1 - p["over2.5"]), pco=pr(p["over2.5"]))
                rows.append(tuple(row[f] for f in fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
    db.commit()
    return att, dfn


def test_fit_recovers_true_strengths(tmp_path):
    path = str(tmp_path / "f.sqlite")
    true_att, true_dfn = _simulate(path)
    db = fb.connect(path)
    preds = list(dc.predict_league(db, "E0"))
    assert len(preds) > 1200  # first ~200 games used to warm up
    home, rho, rat = dc.predict_league.ratings["E0"]
    assert 1.1 < home < 1.45
    est = {t: (sc, cn) for t, sc, cn in rat}
    a = np.array([est[f"T{i}"][0] for i in range(20)])
    d = np.array([est[f"T{i}"][1] for i in range(20)])
    assert np.corrcoef(a, true_att)[0, 1] > 0.85
    assert np.corrcoef(d, true_dfn)[0, 1] > 0.85


def test_backtest_runs_and_market_wins(tmp_path):
    # Pinnacle here is the TRUE model minus a 3% margin: our estimated model must not "beat" it
    path = str(tmp_path / "f.sqlite")
    _simulate(path)
    out = dc.backtest(path)
    s = out["summary"]
    for k in ("BET AT PINNACLE CLOSE", "LOG LOSS", "UNDER 2.5", "WHAT BEATS THE CLOSE"):
        assert k in s, k
    assert "CALIBRATION" in out["full"] and "CURRENT RATINGS" in out["full"]
    ll_line = next(line for line in s.split("\n") if line.strip().startswith("Premier League") and "1X2" in line)
    assert "+0.0" in ll_line  # model slightly worse than the truth, as it should be
    db = fb.connect(path)
    assert db.execute("SELECT COUNT(*) FROM dc_pred").fetchone()[0] > 1200
    assert all(len(c) <= 3900 for c in dc.chunks(out["full"]))
