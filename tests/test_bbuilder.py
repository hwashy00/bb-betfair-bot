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


def test_check_builder(tmp_path):
    from bbbot import football as fb
    path = _sim(tmp_path)
    db = fb.connect(path)
    fx = [("E0T1", "E0T2", "15:00 UTC", (0.5, 0.25, 0.25), 0.55), ("Nobody FC", "E0T3", "17:30 UTC", (0.4, 0.3, 0.3), 0.5)]
    txt = bb.check(db, fx, k=300)
    assert "E0T1 v E0T2" in txt and "corners: over 8.5 corners" in txt and "not enough history" in txt
    one = bb.check(db, fx, "home win, over 2.5 goals, BTTS yes", "t1", k=300)
    assert "can't all land" not in one and "FAIR ODDS" in one
    assert "can't all land" in bb.check(db, fx, "under 1.5 goals, BTTS yes", "t1", k=300)
    assert "didn't understand: corners lots" in bb.check(db, fx, "home win, corners lots", "t1", k=300)
    assert "can't all land" in bb.check(db, fx, "home win, under 2.5 goals, BTTS yes", "t1", k=300)


def test_betfair_fixtures_parsing():
    cats = [{"marketId": "1.1", "event": {"id": "e1", "name": "Arsenal v Chelsea"},
             "competition": {"name": "English Premier League"}, "marketStartTime": "2026-12-20T14:00:00.000Z",
             "description": {"marketType": "MATCH_ODDS"},
             "runners": [{"selectionId": 1, "runnerName": "Arsenal", "sortPriority": 1},
                         {"selectionId": 2, "runnerName": "Chelsea", "sortPriority": 2},
                         {"selectionId": 3, "runnerName": "The Draw", "sortPriority": 3}]},
            {"marketId": "1.2", "event": {"id": "e1", "name": "Arsenal v Chelsea"},
             "competition": {"name": "English Premier League"}, "marketStartTime": "2026-12-20T14:00:00.000Z",
             "description": {"marketType": "OVER_UNDER_25"},
             "runners": [{"selectionId": 4, "runnerName": "Under 2.5 Goals", "sortPriority": 1},
                         {"selectionId": 5, "runnerName": "Over 2.5 Goals", "sortPriority": 2}]},
            {"marketId": "1.3", "event": {"id": "e2", "name": "X v Y"}, "competition": {"name": "La Liga"},
             "description": {"marketType": "MATCH_ODDS"}, "runners": []}]

    def rb(sel, b, l):
        return {"selectionId": sel, "ex": {"availableToBack": [{"price": b}], "availableToLay": [{"price": l}]}}
    books = [{"marketId": "1.1", "runners": [rb(1, 1.8, 1.82), rb(2, 4.6, 4.7), rb(3, 3.9, 4.0)]},
             {"marketId": "1.2", "runners": [rb(4, 2.1, 2.12), rb(5, 1.9, 1.92)]}]

    seen = {}

    class Bet:
        def list_competitions(self, **k):
            return [{"competition": {"id": "999", "name": "English Premier League"}}]

        def list_market_catalogue(self, **k):
            seen.update(k)
            return cats

        def list_market_book(self, market_ids, **k):
            return [b for b in books if b["marketId"] in market_ids]

    class B:
        client = type("C", (), {"betting": Bet()})()
    fx = bb.betfair_fixtures(B())
    assert len(fx) == 1
    home, away, ko, f3, fo = fx[0]
    assert (home, away, ko) == ("Arsenal", "Chelsea", "14:00 UTC")
    assert seen["filter"]["competitionIds"] == ["999"] and seen["max_results"] == 200
    assert 0.53 < f3[0] < 0.56 and f3[0] > f3[1] > f3[2] and 0.51 < fo < 0.54


def test_check_uses_the_match_price(tmp_path):
    from bbbot import football as fb
    db = fb.connect(_sim(tmp_path))
    fx = [("E0T1", "E0T2", "15:00 UTC", (0.36, 0.31, 0.33), 0.42)]
    txt = bb.check(db, fx, k=300)
    assert "home win 2.78" in txt and "draw 3.23" in txt and "over 2.5 goals 2.38" in txt
    one = bb.check(db, fx, "home win", "t1", k=300)
    assert "FAIR ODDS 2.78" in one
