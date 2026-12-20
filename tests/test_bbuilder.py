import math
import random

import numpy as np

from bbbot import bbuilder as bb
from bbbot import football as fb


def _sim(tmp_path, seasons=range(2016, 2024)):
    """Two leagues, 20 teams. Planted link: when the home side wins there are ~3 more corners."""
    rnd = random.Random(5)
    np_r = np.random.default_rng(5)
    db = fb.connect(str(tmp_path / "f.sqlite"))
    rows = []
    for div in ("E0", "D1"):
        teams = [f"{div}T{i}" for i in range(20)]
        strength = {t: rnd.gauss(0, 0.4) for t in teams}
        for y in seasons:
            season = f"{y % 100:02d}{(y + 1) % 100:02d}"
            day = 0
            for rnd_ in range(19):
                rnd.shuffle(teams)
                for h, a in zip(teams[:10], teams[10:]):
                    lh = 1.45 * np.exp(strength[h] - strength[a])
                    la = 1.15 * np.exp(strength[a] - strength[h])
                    gh, ga = np_r.poisson(lh), np_r.poisson(la)
                    # fair 1X2 / over 2.5 from the Poisson model
                    ph = sum(np.exp(-lh) * lh ** i / math.factorial(i) * np.exp(-la) * la ** j / math.factorial(j)
                             for i in range(10) for j in range(10) if i > j)
                    pd = sum(np.exp(-lh) * lh ** i / math.factorial(i) * np.exp(-la) * la ** i / math.factorial(i)
                             for i in range(10))
                    pa = 1 - ph - pd
                    lt = lh + la
                    po = 1 - np.exp(-lt) * (1 + lt + lt * lt / 2)
                    c = np_r.poisson(9 + (3 if gh > ga else 0))
                    hc = np_r.binomial(c, 0.55)
                    cards = np_r.poisson(4)
                    hy = np_r.binomial(cards, 0.5)
                    date = f"{y}-08-{1 + day // 10:02d}" if day < 300 else f"{y + 1}-01-{1 + (day - 300) // 10:02d}"
                    date = f"{y}-{8 + day // 60:02d}-{1 + (day % 60) // 3:02d}"
                    day += 1
                    rows.append(dict(season=season, div=div, date=date, home=h, away=a, fthg=gh, ftag=ga, hc=hc,
                                     ac=c - hc, hy=hy, ay=cards - hy, hr=0, ar=0, referee=f"Ref{rnd.randint(0, 15)}",
                                     pch=1 / ph, pcd=1 / pd, pca=1 / pa, pco=1 / po, pcu=1 / (1 - po)))
    ph = ",".join("?" * len(fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb ({','.join(fb.FIELDS)}) VALUES ({ph})",
                   [[r.get(f) for f in fb.FIELDS] for r in rows])
    db.commit()
    return str(tmp_path / "f.sqlite")


def test_legs_settle():
    by = {nm: fn for _, nm, fn in bb.LEGS}
    assert by["home or draw"](1, 1, 0, 0) and not by["away win"](2, 1, 0, 0)
    assert by["over 2.5 goals"](2, 1, 0, 0) and by["under 2.5 goals"](1, 1, 0, 0)
    assert by["BTTS no"](0, 3, 0, 0) and by["over 9.5 corners"](0, 0, 10, 0) and by["under 3.5 cards"](0, 0, 0, 3)
    assert all(bb.GROUP[i] != bb.GROUP[j] for i, j in bb.PAIRS)


def test_finds_planted_link(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "TEST_FROM", "2122")
    monkeypatch.setattr(bb, "K", 300)
    txt = bb.run(_sim(tmp_path))
    two = txt.split("2-LEG BUILDERS")[1].split("3-LEG")[0]
    ll = two.split("log loss")[1].split("\n")[0]
    mult, sim = float(ll.split("multiply")[1].split()[0]), float(ll.split("similar")[1].split()[0])
    assert sim < mult
    worst = txt.split("WHERE MULTIPLYING IS MOST WRONG")[1]
    top = "\n".join(worst.splitlines()[1:6])
    assert "corners" in top and ("home win" in top or "away" in top or "draw" in top)


def test_impossible_builders_left_out():
    nm = {n: i for i, (_, n, _) in enumerate(bb.LEGS)}
    assert not bb.possible((nm["under 1.5 goals"], nm["BTTS yes"]))
    assert not bb.possible((nm["draw"], nm["under 2.5 goals"], nm["BTTS no"])) is False  # 0-0 is fine
    assert bb.possible((nm["draw"], nm["under 2.5 goals"], nm["BTTS no"]))
    assert (nm["under 1.5 goals"], nm["BTTS yes"]) not in bb.PAIRS
