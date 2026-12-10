import datetime
import random
import string

from bbbot import tennis as tn
from bbbot import tennisstyle as ty


def _sim(tmp_path, plant=True, n=9000):
    """40 players: half big servers, half returners. Fair prices from skill. Planted: big-server dog v returner fav on
    fast courts wins 15 points more often than priced, and those matches run 3 games long."""
    rnd = random.Random(7)
    db = tn.connect(str(tmp_path / "t.sqlite"))
    sn = [a + b for a in string.ascii_lowercase[:8] for b in string.ascii_lowercase[:5]]
    players = []
    for i, s_ in enumerate(sn):
        big = i % 2 == 0
        players.append(dict(sk=f"Pl {s_.title()}", td=f"{s_.title()} P.", skill=rnd.uniform(0.35, 0.65),
                            ace=rnd.uniform(0.10, 0.16) if big else rnd.uniform(0.03, 0.07),
                            ret=rnd.uniform(0.30, 0.35) if big else rnd.uniform(0.38, 0.43)))
    tours = [(f"Fast{i}", 1.4) for i in range(4)] + [(f"Mid{i}", 1.0) for i in range(4)] + \
            [(f"Slow{i}", 0.6) for i in range(4)]
    ts, od = [], []
    d0 = datetime.date(2013, 1, 7)
    for k in range(n):
        week = k // 25
        tname, mult = tours[week % len(tours)]
        tdate = d0 + datetime.timedelta(days=7 * week)
        a, b = rnd.sample(range(40), 2)
        pa = players[a]["skill"] / (players[a]["skill"] + players[b]["skill"])
        fav, dog = (a, b) if pa >= 0.5 else (b, a)
        p_dog = min(pa, 1 - pa)
        countered = players[dog]["ace"] > 0.09 and players[fav]["ace"] < 0.09 and mult > 1.2
        true_dog = p_dog + (0.15 if (plant and countered) else 0)
        dog_won = rnd.random() < true_dog
        w, lo = (dog, fav) if dog_won else (fav, dog)
        pw = (p_dog if dog_won else 1 - p_dog)
        games = 22 + (3 if (plant and countered) else 0) + rnd.choice([-2, -1, 0, 1, 2])
        extra = games - 18  # three sets 6-a b-6 6-c from the winner's side: 18 + a + b + c games
        a_ = min(4, extra)
        b_ = min(4, max(0, extra - a_))
        c_ = max(0, extra - a_ - b_)
        score = f"6-{a_} {b_}-6 6-{min(c_, 4)}"
        sv = 80
        row = ["ATP", tdate.isoformat(), tname, "Hard", "A", "R32", 3, players[w]["sk"], players[lo]["sk"], score,
               sv, 40, 12, sv, sv * (1 - players[w]["ret"]) * 0.7, sv * (1 - players[w]["ret"]) * 0.3, 3, 2, 5, 3,
               round(sv * players[w]["ace"] * mult), 2, 50, 10, round(sv * players[lo]["ace"] * mult), 2, 50, 10,
               185, 185, "R", "R", 10, 20, 90]
        # loser's return points won = winner's svpt - 1won - 2won
        row[11] = sv * (1 - players[lo]["ret"]) * 0.7
        row[12] = sv * (1 - players[lo]["ret"]) * 0.3
        ts.append(tuple(row))
        dd = (tdate + datetime.timedelta(days=k % 6)).isoformat()
        po = lambda p: round(1 / p, 3)  # noqa: E731
        od.append(("ATP", dd, tname, "Hard", "ATP250", "1st Round", players[w]["td"], players[lo]["td"],
                   "Completed", po(pw), po(1 - pw), po(pw), po(1 - pw), po(pw) * 1.02, po(1 - pw) * 1.02, po(pw),
                   po(1 - pw)))
    db.executemany(f"INSERT OR REPLACE INTO ts ({tn.TS_COLS}) VALUES (" + ",".join("?" * 35) + ")", ts)
    db.executemany("INSERT OR REPLACE INTO todds VALUES (" + ",".join("?" * 17) + ")", od)
    db.commit()
    return str(tmp_path / "t.sqlite")


def test_finds_planted_matchup(tmp_path):
    txt = ty.run(_sim(tmp_path))
    atp = txt.split("=== ATP: MAP")[1].split("=== WTA")[0]
    best = atp.split("Dogs doing best vs the market:\n")[1].splitlines()[0]
    assert "fav RET v dog BIG · FAST" in best
    wf = atp.split("WALK-FORWARD")[1]
    pin = float(wf.split("Pinnacle")[1].split()[1].split("±")[0].rstrip("%"))
    assert pin > 8
    gline = wf.split("games in those bets")[1].split("\n")[0]
    assert float(gline.split("·")[1].split()[0]) > 0.5  # planted +3 games, diluted by the noise cells
    assert "games +2." in best or "games +3." in best


def test_no_plant_no_bets_worth_having(tmp_path):
    txt = ty.run(_sim(tmp_path, plant=False))
    wf = txt.split("=== ATP: WALK-FORWARD")[1].split("===")[0]
    if "Pinnacle" in wf:
        pin = float(wf.split("Pinnacle")[1].split()[1].split("±")[0].rstrip("%"))
        assert pin < 10


def test_needs_aces():
    import tempfile
    import pathlib
    d = pathlib.Path(tempfile.mkdtemp())
    tn.connect(str(d / "t.sqlite"))
    assert "re-run tennisdl" in ty.run(str(d / "t.sqlite"))


def test_games_of():
    assert ty.games_of("6-4 7-6(5)") == 23
    assert ty.games_of("6-3 2-1 RET") is None
