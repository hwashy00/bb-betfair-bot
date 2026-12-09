import math

import numpy as np

from bbbot import dixoncoles as dc
from bbbot import football as fb
from bbbot import gapmodel as gm


def test_rating_update_matches_the_paper():
    rows = [{"season": "1213", "home": "A", "away": "B", "hs": 10, "as_": 4},
            {"season": "1213", "home": "B", "away": "A", "hs": 6, "as_": 6}]
    x = gm._ratings(rows, "shots", 0.5, 0.5, 0.5)
    assert x[0] == 4 * 8.0  # everyone starts at the league's mean home shots (8)
    # match 1: A (home) 10 shots vs expected 8 (+2), B 4 vs 8 (-4); lam*phi = 0.25 to each rating.
    # match 2 feature = B home attack (8-1) + A away defence (8-1) + A away attack (8+0.5) + B home defence (8+0.5)
    assert math.isclose(x[1], 31.0)


def test_logit_fit_recovers_coefficients():
    rng = np.random.default_rng(1)
    x = rng.normal(size=20000)
    y = (rng.random(20000) < 1 / (1 + np.exp(-(0.3 + 1.5 * x)))).astype(float)
    b = gm.logit_fit(np.column_stack([np.ones_like(x), x]), y)
    assert abs(b[0] - 0.3) < 0.06 and abs(b[1] - 1.5) < 0.08


def _sim(path, seasons=6, nt=20, seed=4, soft_noise=0.0):
    """Shots carry real info about goals; Pinnacle = truth, 'best' = truth + noise (a soft, mispriced book)."""
    rng = np.random.default_rng(seed)
    db = fb.connect(path)
    ph = ",".join("?" * len(fb.FIELDS))
    att, dfn, rows = np.exp(rng.normal(0, .3, nt)), np.exp(rng.normal(0, .3, nt)), []
    for s in range(seasons):
        k = 0
        for i in range(nt):
            for j in range(nt):
                if i == j:
                    continue
                lam, mu = 1.3 * att[i] * dfn[j], att[j] * dfn[i]
                po = dc.markets(lam, mu, 0)["over2.5"]
                noisy = min(max(po + rng.normal(0, soft_noise), 0.05), 0.95)
                row = dict.fromkeys(fb.FIELDS)
                row.update(season=f"{12 + s:02d}{13 + s:02d}", div="E0", date=f"{2012 + s}-{8 + k // 100:02d}-{1 + k % 28:02d}",
                           home=f"T{i}", away=f"T{j}", fthg=rng.poisson(lam), ftag=rng.poisson(mu),
                           hs=rng.poisson(9 * lam), as_=rng.poisson(9 * mu), hst=rng.poisson(3 * lam),
                           ast=rng.poisson(3 * mu), hc=rng.poisson(4 * lam), ac=rng.poisson(4 * mu),
                           avo=round(1 / (po * 1.05), 3), avu=round(1 / ((1 - po) * 1.05), 3),
                           po=round(1 / (po * 1.02), 3), pu=round(1 / ((1 - po) * 1.02), 3),
                           pco=round(1 / (po * 1.02), 3), pcu=round(1 / ((1 - po) * 1.02), 3),
                           mxo=round(1 / noisy, 3), mxu=round(1 / (1 - noisy), 3))
                k += 1
                rows.append(tuple(row[f] for f in fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
    db.commit()


def test_finds_a_soft_book_but_not_pinnacle(tmp_path, monkeypatch):
    monkeypatch.setattr(gm, "SHUFFLES", 100)
    monkeypatch.setattr(gm, "MIN_FIT", 300)
    path = str(tmp_path / "f.sqlite")
    _sim(path, soft_noise=0.08)
    out = gm.run(path)
    s = out["summary"]
    assert "SHOTS+CORNERS" in s and "BY LEAGUE" in s and "CHOSEN" in out["full"]
    line = next(x for x in s.split("SHOTS\n")[1].split("\n") if x.strip().startswith("best open"))
    assert "ROI +" in line           # a noisy 'best' price is beatable
    pin = next(x for x in s.split("SHOTS\n")[1].split("\n") if x.strip().startswith("Pinnacle open"))
    assert "ROI -" in pin or pin.strip().endswith("-")  # the true price isn't
