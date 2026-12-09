import math
from datetime import date, timedelta

import numpy as np

from bbbot import dixoncoles as dc
from bbbot import football as fb
from bbbot import ownmodel as om


def _sim(path, open_noise, seasons=8, nt=20, seed=3):
    """True strengths drive goals AND shots on target (SOT less noisy). Pinnacle close = truth - 3% margin,
    Pinnacle open = truth plus noise of size open_noise."""
    rng = np.random.default_rng(seed)
    db = fb.connect(path)
    ph = ",".join("?" * len(fb.FIELDS))
    rows = []
    att, dfn = np.exp(rng.normal(0, 0.25, nt)), np.exp(rng.normal(0, 0.25, nt))
    for s in range(seasons):
        att = np.exp(0.7 * np.log(att) + rng.normal(0, 0.12, nt))  # strengths drift between seasons
        dfn = np.exp(0.7 * np.log(dfn) + rng.normal(0, 0.12, nt))
        start, k = date(2012 + s, 8, 1), 0
        for i in range(nt):
            for j in range(nt):
                if i == j:
                    continue
                lam, mu = 1.25 * att[i] * dfn[j], att[j] * dfn[i]
                hg, ag = rng.poisson(lam), rng.poisson(mu)
                p = dc.markets(lam, mu, 0.0)
                q = dict(p, under=1 - p["over2.5"])
                shift = rng.normal(0, open_noise)
                po = dc.markets(lam * math.exp(shift), mu * math.exp(-shift), 0.0)
                qo = dict(po, under=1 - po["over2.5"])
                c = lambda x: round(1 / (x * 1.03), 3)  # noqa: E731
                row = dict.fromkeys(fb.FIELDS)
                row.update(season=f"{(12 + s):02d}{(13 + s):02d}", div="E0",
                           date=(start + timedelta(days=3 * (k // 10))).isoformat(), home=f"T{i}", away=f"T{j}",
                           fthg=hg, ftag=ag, hst=hg + rng.poisson(3.5 * lam), ast=ag + rng.poisson(3.5 * mu),
                           hs=rng.poisson(12 * lam), as_=rng.poisson(12 * mu),
                           ph=c(qo["home"]), pd=c(qo["draw"]), pa=c(qo["away"]), pu=c(qo["under"]), po=c(qo["over2.5"]),
                           pch=c(q["home"]), pcd=c(q["draw"]), pca=c(q["away"]), pcu=c(q["under"]), pco=c(q["over2.5"]))
                k += 1
                rows.append(tuple(row[f] for f in fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
    db.commit()


def _gap(text, ver):
    line = next(x for x in text.split("\n") if x.split()[:1] == [ver] and x.split()[1][0] in "+-")
    return [float(t) for t in line.replace("/", " ").replace("·", " ").split()[1:5]]


def test_own_model_finds_a_noisy_opener(tmp_path, monkeypatch):
    monkeypatch.setattr(om, "MIN_TRAIN", 500)
    monkeypatch.setattr(om, "MIN_BLEND", 500)
    path = str(tmp_path / "f.sqlite")
    _sim(path, open_noise=0.25)
    out = om.run(path)
    s = out["summary"]
    g_goals, g_own, g_op = _gap(s, "goals-only"), _gap(s, "own"), _gap(s, "own+op")
    assert g_own[0] < g_goals[0]          # shots on target help vs goals only
    assert g_op[1] < 0                    # model + opener beats the noisy opener ...
    assert g_op[0] > 0                    # ... but not the true close
    assert "★clv" in s                    # and that shows up as CLV at the open
    assert "1X2   latest" in s and "ADDS INFO" in s.split("1X2   latest")[1].split("\n")[0]
    assert _gap(s, "blend")[1] < 0        # the Benter blend beats the noisy opener too
    assert "WHAT THE MODEL LEARNED" in s and "CALIBRATION" in out["full"]


def test_no_fake_edge_when_opener_is_sharp(tmp_path, monkeypatch):
    monkeypatch.setattr(om, "MIN_TRAIN", 500)
    monkeypatch.setattr(om, "MIN_BLEND", 500)
    path = str(tmp_path / "f.sqlite")
    _sim(path, open_noise=0.0)
    s = om.run(path)["summary"]
    assert _gap(s, "own+op")[1] > 0       # can't beat a perfect opener
    assert "no real info" in s.split("1X2   latest")[1].split("\n")[0]
    assert _gap(s, "blend")[1] > -0.002   # blend can't meaningfully beat a perfect opener
    block = s.split("BET AT THE OPEN, blend")[1].split("BET AT THE OPEN, own (")[0]
    assert "★" not in block.split("\n", 1)[1]
