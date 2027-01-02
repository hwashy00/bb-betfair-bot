import sys
from datetime import date

import pytest

from bbbot import tennis, tennisold as t, tennisolddl as o

L = [chr(97 + i) for i in range(24)]


class Fake:
    """Two players' prices: the archive answers under its own player order, the other way round on every second match."""

    def __init__(self, limit=10 ** 9, rule=True, nested=False, refuse=None, none=False):
        self.used, self.limit, self.rule, self.nested, self.refuse, self.none, self.looked, self.days = 0, limit, rule, nested, refuse, none, [], []

    def get(self, path, **q):
        if self.used >= self.limit:
            raise o.Full()
        self.used += 1
        if "/results/" in path:
            tour, day = path.split("/")[1], path.split("/")[-1]
            self.days.append((tour, day))
            if tour == "wta":
                return dict(data=[], hasNextPage=False)
            w = date.fromisoformat(day) in [d for y in (2024, 2025) for d in t.wednesdays(y)]
            tag = int(day.replace("-", ""))
            m = lambda i, rk, a, b, ev, f=True: dict(matchKey=f"{i}-{i + 500}-{tag}-{rk}", player1Id=i, player2Id=i + 500, player1=dict(name=a), player2=dict(name=b), date=day, result="6-4 6-4", result_type="completed",  # noqa: E731
                                                     best_of=3, oddsAvailable=f, tournament=dict(rankId=rk, name=ev))
            out = [m(900, 0, "Ivo Itf", "Jan Itf", "Monastir"), m(901, 1, "Ivo Two", "Jan Two", "M25 Nottingham"), m(902, 1, "Ch A", "Ch B", "Braunschweig Challenger"), m(903, 1, "Un A", "Un B", "Somewhere"),
                   m(904, 0, "No Odds", "No Odds2", "W15 Antalya", False)]
            return dict(data=out + ([m(i, 2, f"Abe Win{x}", f"Ben Lose{x}", "Umag") for i, x in enumerate(L, 1)] if w else []), hasNextPage=False)
        if self.refuse:
            raise RuntimeError(self.refuse)
        k = q["match_key"]
        self.looked.append(k)
        assert q["year"] in (2024, 2025)
        if self.none:
            return dict(success=True, result={})
        a, b, ev, rk = k.split("-")
        flip = int(a) % 2 == 1
        ans = f"{b}-{a}-{ev}-{rk}" if flip and self.rule else k
        pr = (2.7, 1.5) if flip else (1.5, 2.7)
        res = {"Full Time Result": {"Pinnacle": [dict(od1=str(pr[0]), od2=str(pr[1]), addTime=200), dict(od1="1.9", od2="1.9", addTime=100)], "Marathonbet": [dict(od1=5, od2=5, addTime=1)]},
               "Over Under": {"Pinnacle": [dict(od1=1.8, od2=2.0, line="2.5", addTime=100)] + ([dict(od1=1.9, od2=1.9, line="22.5", addTime=100)] if rk == "1" else [])}}
        return dict(meta=dict(matchKey=ans, queryMatchKey=k), result={ans: res} if self.nested else res)


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(o, "START", date(2024, 7, 10))
    monkeypatch.setattr(o, "END", date(2024, 7, 20))
    db = tennis.connect(str(tmp_path / "tennis.sqlite"))
    for y in (2024, 2025):
        for d in t.wednesdays(y):
            for x in L:
                db.execute("INSERT INTO todds (tour, mdate, winner, loser, psw, psl) VALUES ('atp',?,?,?,1.5,2.7)", (d.isoformat(), f"Win{x} A.", f"Lose{x} B."))
    db.commit()
    return tmp_path


@pytest.mark.parametrize("nested", [False, True])
def test_downloads_the_itfs_and_knows_whose_price_it_is(base, nested):
    f = Fake(nested=nested)
    out = o.run(base, c=f)
    assert "right on 80 of 80" in out and "(0 were" not in out and "THE RULE WORKS" in out
    itf = [k for k in f.looked if k.split("-")[0] in ("900", "901")]
    assert len(itf) == len(set(itf)) == 2 * (11 + 3) and len(f.looked) == 80 + len(itf)          # not Challengers, not the unsure one, not the one without prices
    assert "2024: 36 ITF matches, 24 flagged" in out and "looked up 24 · Pinnacle winner price 24 (100%) · over/under games 12 (50%) · over/under sets 24 (100%)" in out
    assert "still to look up: 0" in out and "not sure, for example: Somewhere" in out and "ALL DONE" in out and out.endswith("FINISHED")
    assert not any(p in out for p in ("1.5 ", "2.7", "1.9", "1.8"))
    assert all(d < "2026" for _t, d in f.days)                                                  # 2026 is never asked for
    db = o.connect(base / "tennisold.sqlite")
    px = o.px_of(db, itf[0])
    assert [q[5] for q in px] == sorted(q[5] for q in px) and not any(q[3] == 5 for q in px)     # Pinnacle only
    g = Fake()
    assert "ALL DONE" in o.run(base, c=g) and g.used == 0                                       # nothing asked twice


def test_stops_at_the_limit_and_carries_on(base):
    f = Fake(limit=110)
    out = o.run(base, c=f)
    assert f.used == 110 and "Stopped at the 110 calls" in out and out.endswith("FINISHED")
    g = Fake()
    out = o.run(base, c=g)
    assert not set(f.looked) & set(g.looked) and not set(f.days) & set(g.days) and "ALL DONE" in out
    assert len(f.looked) + len(g.looked) == 108


def test_rule_that_fails_says_so(base):
    assert "THE RULE FAILS" in o.run(base, c=Fake(rule=False))


def test_trial_used_up(base):
    out = o.run(base, c=Fake(refuse="HTTP 429 on history"))
    assert "STOPPED: HTTP 429" in out and "TOO FEW TO SAY" in out and out.endswith("FINISHED")


def test_matches_without_pinnacle(base):
    out = o.run(base, c=Fake(none=True))
    assert "Pinnacle winner price 0 (0%)" in out and "ALL DONE" in out


def test_only_one_at_a_time(base):
    import fcntl
    lk = open(base / "tennisold.sqlite-lock", "w")
    fcntl.flock(lk, fcntl.LOCK_EX)
    assert "already running" in o.run(base, c=Fake())


@pytest.mark.parametrize("rk,name,want", [(0, "Antalya", "ITF"), (1, "M25 Nottingham", "ITF"), (1, "W100 Shrewsbury", "ITF"), (1, "ITF Cairo", "ITF"), (1, "$25,000 Cairo", "ITF"), (1, "Bratislava Challenger", "Challenger"),
                                          (1, "WTA 125K Bari", "Challenger"), (1, "Mystery", "not sure"), (2, "Umag", "main tour"), (5, "Davis Cup", None), (None, "x", None)])
def test_levels(rk, name, want):
    assert o.kind(dict(tournament=dict(rankId=rk, name=name))) == want


def test_pacing_and_cap():
    slept = []
    c = o.Paced("k", 2, sleep=slept.append)
    c.every = 10
    t_get, t.Client.get = t.Client.get, lambda self, path, **q: setattr(self, "used", self.used + 1) or {}
    try:
        c.get("/a/b"), c.get("/a/b")
        with pytest.raises(o.Full):
            c.get("/a/b")
    finally:
        t.Client.get = t_get
    assert 9 < slept[1] <= 10


def test_the_command_itself(base, monkeypatch, capsys):
    from bbbot.__main__ import main
    made = []
    monkeypatch.setattr(o, "Paced", lambda key, limit: made.append((key, limit)) or Fake(limit))
    monkeypatch.setenv("DB_PATH", str(base / "bbbot.sqlite"))
    monkeypatch.delenv("SPORTSAPI365_KEY", raising=False)
    monkeypatch.setenv("TENNISDB_KEY", "sekret")
    monkeypatch.setattr(sys, "argv", ["bbbot", "tennisop", "--old", "--itf"])
    main()
    monkeypatch.setattr(sys, "argv", ["bbbot", "tennisop", "--old", "--itf", "--calls=190,000"])
    main()
    out = capsys.readouterr().out
    assert made == [("sekret", 7000), ("sekret", 190000)] and "THE RULE WORKS" in out and "sekret" not in out
