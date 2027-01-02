import copy
import sqlite3
import sys
from datetime import date
from types import SimpleNamespace

import pytest

from bbbot import dartsall as D
from bbbot import dartsstat as S

SEG = {"T": "Treble", "D": "Double", "S": "Fat"}


def _v(home, *hits, score=None):
    by = [dict(throwPoints=(3 if h[0] == "T" else 2 if h[0] == "D" else 1) * int(h[1:]), segment=int(h[1:]), segmentType=SEG[h[0]] if int(h[1:]) else "Miss", throwOrdering=i) for i, h in enumerate(hits)]
    return dict(score=sum(d["throwPoints"] for d in by) if score is None else score, attempts=len(by), isHome=home, bythrow=by)


def _leg(n, win):
    """501 in 11 darts for the winner, who also throws first."""
    t, lose = ("T20", "T20", "T20"), 1 - win
    return dict(leg=n, throws=[_v(win, *t), _v(lose, *t), _v(win, *t), _v(lose, *t), _v(win, "T20", "S20", "S1"), _v(lose, "T20", "T20", "S19"), _v(win, "D20", "D10")])


def _match(mid, h=(11, "Luke Littler"), a=(12, "Ryan Searle"), score=(2, 1), day="2026-11-27", stats=True, legs=True, **more):
    m = dict(matchID=str(mid), matchDate=day, matchTime="19:00:00", startScore="501", bestOfSets="1", bestOfLegs="3", matchVenue=dict(venueID="5", venueName="Ally Pally"), matchStatus=dict(statusID="1"),
             homeParticipant=dict(participantID=str(h[0]), participantName=h[1], score=str(score[0])), awayParticipant=dict(participantID=str(a[0]), participantName=a[1], score=str(score[1])), **more)
    if stats:
        m["statistic"] = [dict(fieldName="Average 3 darts", homeValue="98.1", awayValue="95.2"), dict(fieldName="Thrown 180", homeValue="6", awayValue="6"), dict(fieldName="Thrown over 140", homeValue="3", awayValue="1"),
                          dict(fieldName="Checkouts accuracy", homeValue="40.0", awayValue="33.3", homeMade="2", homeTried="5", awayMade="1", awayTried="3"), dict(fieldName="Checkouts tried", homeValue="5", awayValue="3"),
                          dict(fieldName="Holds of throw", homeValue="2", awayValue="1")]
    if legs:
        m["score"] = dict(sets=[dict(set="1", legs=[_leg(1, 1), _leg(2, 0), _leg(3, 1)])])
    return m


def test_every_dart_adds_up():
    g = D.legs_of(7, _match(7))
    assert [x[4] for x in g["legs"]] == [1, 0, 1] and all(x[12] and x[13] for x in g["legs"]) and not g["why"]
    one = g["legs"][0]
    assert one[5:13] == (11, 9, 441, 499, 0, 2, 60, 1)            # darts each, first nine each, left each, the checkout, adds up
    first = [d for d in g["darts"] if d[2] == 1]
    assert first[-1][3:] == (7, 2, 1, 20, 10, "Double", 20, 1) and first[-2][9:] == (60, 0) and first[0][6:] == (60, 20, "Treble", 501, 0)
    assert D.on_double(50) and D.on_double(40) and D.on_double(2) and not any(map(D.on_double, (41, 42, 39, 1, 0, 60)))


def test_busts_and_legs_that_dont_add_up():
    m = _match(1, score=(1, 0))
    m["score"] = dict(sets=[dict(set=1, legs=[dict(leg=1, throws=[_v(1, "T20", "T20", "T20"), _v(0, "S1", "S1", "S1"), _v(1, "T20", "T20", "T20"), _v(0, "S1", "S1", "S1"), _v(1, "T20", "S19", "S20"), _v(0, "S1", "S1", "S1"),
                                                               _v(1, "S20", "S20", "S20", score=0), _v(0, "S1", "S1", "S1"), _v(1, "S2", "D20")])])])
    g = D.legs_of(1, m)
    assert g["legs"][0][12] == 1 and g["legs"][0][13] and g["legs"][0][11] == 42                # the bust scored nothing, and that's right
    m["score"]["sets"][0]["legs"][0]["throws"].pop()
    g = D.legs_of(1, m)
    assert g["legs"][0][12] == 0 and g["why"] == ["a leg that doesn't come down to 0"] and not D.whole(m, g["legs"], False)


def test_missing_is_never_nought():
    m = _match(1)
    st, ok, why = D.stats_of(m)
    assert ok and st["co_pct"] == [40.0, 33.3, 2, 1, 5, 3] and not why
    m["statistic"][1].update(awayValue="0")
    m["statistic"][2].update(awayValue="0")
    m["statistic"][3].update(homeValue="0.00")
    st, ok, why = D.stats_of(m)
    assert ok and st["t180"][:2] == [6, None] and st["co_pct"][:2] == [None, 33.3] and len(why) == 2
    m["statistic"][2].update(awayValue="4")
    assert D.stats_of(m)[0]["t180"][:2] == [6, 0]                                              # some 140s counted, so none really means none
    m["statistic"][0].update(awayValue="0")
    assert D.stats_of(m)[:2] == ({}, False)


class World:
    def __init__(self):
        self.calls, self.updates = [], []
        self.full = {1: _match(1), 2: _match(2, (13, "Beau Greaves"), (14, "Lisa Ashton")), 3: _match(3, day="2026-12-20", legs=False), 4: _match(4, (12, "Ryan Searle"), (11, "Luke Littler"), (1, 2), day="2026-11-28", legs=False)}
        self.full[4]["statistic"][0].update(homeValue="95.2", awayValue="98.1")

    def __call__(self, url, params):
        p = url.replace(S.BASE, "")
        self.calls.append(p)
        bare = lambda k: {a: b for a, b in self.full[k].items() if a not in ("score", "statistic")}  # noqa: E731
        if p == "leagues/":
            return dict(leagues=[dict(id="1", name="World Championship"), dict(id="2", name="PDC Women's Series"), dict(id="3", name="Old Cup")])
        if p.startswith("leagues/"):
            return dict(league=dict(id=p[8:-1], name="x", seasons=[dict(seasonID=p[8:-1] + "0", seasonName={"1": "2026", "2": "2026 W", "3": "Undated"}[p[8:-1]])]))
        if p.startswith("seasons/"):
            return dict(season=dict(seasonID=p[8:-1], seasonName="x", startDate="2026-11-01", endDate="2026-12-31", winner=dict(participantID="11")))
        if p == "matches/":
            ms = {"10": [1, 3], "20": [2], "30": [4]}[str(params["season_id"])]
            return dict(calendar=dict(seasonID=params["season_id"], matchdays=[dict(matchdayID="9", matchdayName="Final", matches=[bare(k) for k in ms] + [dict(matchID="99", matchDate="2099-01-01", homeParticipant={}, awayParticipant={})])]))
        if p.startswith("matches/"):
            return dict(match=copy.deepcopy(self.full[int(p[8:-1])]))
        if p.startswith("updates/"):
            return self.updates
        if p == "ranking/":
            return dict(ranking=[dict(playerID="11", fullName="Luke Littler", rank="1", points="£2,500,000")])
        if p.startswith("players/"):
            assert params["showstat"] == "true"
            return dict(player=dict(playerID=p[8:-1], firstName="A", lastName="B", fullName="Luke Littler", country=dict(id=1, name="England"), additionalInfo={"Laterality": "Right", "Date of Birth": "2007-01-21"}, titles=[1, 2]))
        if p.startswith("venues/"):
            return dict(venue=dict(id="5", venueName="Ally Pally", venueCity="London"))
        raise AssertionError(p)


def test_fetch_then_tidy_then_again(monkeypatch):
    monkeypatch.setenv("STATORIUM_KEY", "SECRET")
    db, w = sqlite3.connect(":memory:"), World()
    go = lambda d=date(2026, 12, 22): D.fetch(db, w, lambda s: None, today=d)  # noqa: E731
    f = go()
    assert f["n"]["new matches"] == 4 and not f["errors"] and f["n"]["people"] == 4 and f["n"]["venues"] == 1
    assert [r[0] for r in db.execute("SELECT match_id FROM st_match ORDER BY 1")] == [1, 3]                    # women's and undated ones stay out of the old tables
    assert D.tidy(db)["tidied"] == 4 and D.tidy(db)["tidied"] == 0
    got = {r[0]: r[1:] for r in db.execute("SELECT match_id, round, women, stats_ok, legs_ok, darts_ok, twin, home_id, best_legs FROM sd_match")}
    assert got == {1: ("Final", 0, 1, 1, 1, None, 11, 3), 2: ("Final", 1, 1, 1, 1, None, 13, 3), 3: ("Final", 0, 1, 0, 0, None, 11, 3), 4: ("Final", 0, 1, 0, 0, 1, 12, 3)}      # 4 is 1 again, other way round, a day later
    assert db.execute("SELECT name, hand, born, titles FROM sd_player WHERE player_id = 11").fetchone() == ("Luke Littler", "Right", "2007-01-21", 2)
    assert db.execute("SELECT * FROM sd_rank").fetchone()[1:] == (11, "Luke Littler", 1, 2500000.0)
    assert db.execute("SELECT league, name, starts, winner_id, listed, played FROM sd_season WHERE season_id = 10").fetchone() == ("World Championship", "2026", "2026-11-01", 11, 3, 2)
    t = D.report(db)
    assert "2026: 3 · 3 · 3 · 2 · 2" in t and "the same match twice: 1" in t and "nothing, every played match they list is here" in t and "SECRET" not in t and "180s counted from the visits match the 180s stat: 100% of 2" in t, t
    # later on: one comes back with its legs, one comes back emptier
    w.full[3] = _match(3, day="2026-12-20")
    w.full[1] = _match(1, stats=False, legs=False)
    w.updates = [dict(id="1", elementID=str(k), elementName="match", changes="update", lastUpd="2099-01-01 10:00:00", season_id="10") for k in (1, 3, 77)] + [dict(elementID="2", elementName="player", changes="update", lastUpd="2099-01-01")]
    w.calls.clear()
    f = go()
    assert f["n"]["matches taken again"] == 1 and "matches/2/" not in w.calls and not any(c.startswith("players/") for c in w.calls)
    assert D.tidy(db)["tidied"] == 1 and dict(db.execute("SELECT match_id, darts_ok FROM sd_match")) == {1: 1, 2: 1, 3: 1, 4: 0}
    assert db.execute("SELECT COUNT(*) FROM st_leg WHERE match_id = 3").fetchone()[0] == 3


def test_a_cancelled_key_stops_it(monkeypatch):
    monkeypatch.setenv("STATORIUM_KEY", "SECRET")
    db, w = sqlite3.connect(":memory:"), World()

    def g(url, params):
        if "/matches/" in url and not url.endswith("/matches/") or "season" in url:
            raise RuntimeError("HTTP 403 for SECRET")
        return w(url, params)
    monkeypatch.setattr(D, "GIVE_UP", 2)
    f = D.fetch(db, g, lambda s: None, today=date(2026, 12, 22))
    assert f["errors"] and "SECRET" not in str(f) and f["n"].get("new matches") is None
    monkeypatch.setattr(D, "GIVE_UP", 1)
    assert "stopped" in D.fetch(db, g, lambda s: None, today=date(2026, 12, 22))["stop"]


@pytest.mark.parametrize("flag", [[], ["--fetch"]])
def test_the_command_itself(tmp_path, monkeypatch, capsys, flag):
    from bbbot import __main__ as m
    monkeypatch.setenv("STATORIUM_KEY", "SECRET")
    w, real = World(), D.fetch
    monkeypatch.setattr(D, "fetch", lambda db, *_a: real(db, w, lambda s: None))
    monkeypatch.setattr(sys, "argv", ["bbbot", "dartsall", *flag])
    m.cmd_dartsall(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "EVERYTHING WE HOLD" in t and t.rstrip().endswith("FINISHED") and ("FETCHED: " in t) == bool(flag) and ("THE FULLEST MATCH" in t) == bool(flag), t


def test_meeting_twice_in_a_weekend_isnt_a_twin(monkeypatch):
    db = sqlite3.connect(":memory:")
    D.ensure(db)
    at = dict(league_id=1, league="Players Championships", season_id=1, season="2026 PC 1")
    a, b, c, d = _match(1), _match(2, day="2026-11-28"), _match(3, stats=False, legs=False), _match(4, stats=False, legs=False, day="2026-11-28", score=(2, 0))
    b["statistic"][0].update(homeValue="91.0")
    for k, m in ((1, a), (2, b), (3, c), (4, d)):
        D.one(db, k, m, at, None)
    assert D.twins(db) == 1 and dict(db.execute("SELECT match_id, twin FROM sd_match")) == {1: None, 2: None, 3: 1, 4: None}


def test_one_odd_record_doesnt_lose_the_rest(capsys):
    db = sqlite3.connect(":memory:")
    D.ensure(db)
    for k, m in ((1, _match(1)), (2, _match(2) | dict(score=["what"])), (3, _match(3, day="0000-00-00") | dict(matchVenue=[]))):
        db.execute("INSERT INTO st_match (match_id, league, season, raw) VALUES (?,?,?,?)", (k, "L", "2026", D.pack(m)))
    n = D.tidy(db)
    assert n["tidied"] == 2 and n["odd"] == 1 and "didn't fit" in capsys.readouterr().out and "EVERYTHING WE HOLD" in D.report(db)


def test_it_says_when_the_database_is_busy(tmp_path, capsys):
    a, b = (sqlite3.connect(tmp_path / "darts.sqlite") for _ in range(2))
    a.execute("CREATE TABLE x (y)")
    a.commit()
    a.execute("INSERT INTO x VALUES (1)")                      # never finished off
    assert not D.our_turn(b, 2, 0) and "waiting (2/2)" in capsys.readouterr().out
    a.commit()
    assert D.our_turn(b, 1, 0) and "EVERYTHING WE HOLD" in D.run(b)


def test_look_shows_whats_new_and_saves_nothing(monkeypatch):
    monkeypatch.setenv("STATORIUM_KEY", "SECRET")
    db, w = sqlite3.connect(":memory:"), World()
    D.ensure(db)
    old = _match(1)
    old["statistic"] = old["statistic"][:2]
    for t in S._dicts(old["score"], "bythrow"):
        del t["bythrow"]
    D.save_match(db, 1, old, dict(id=1, name="World Championship"), dict(id=10, name="2026"))
    before = db.total_changes
    t = D.look(db, w, lambda s: None)
    assert "newest Worlds season: 2026, 2 played, up to 2026-12-20" in t and "live: 6 of the 19 stats · 21 visits · 60 single darts" in t and "kept: 2 of the 19 stats · 21 visits · 0 single darts" in t, t
    assert "Order of Merit: 1 players" in t and "a player's record holds: playerID" in t and "SECRET" not in t and db.total_changes == before


def _full(**v):
    m = _match(1, score=(5, 6))
    m["statistic"] = [dict(fieldName=k.capitalize(), homeValue=str(v.get(f, (9, 9))[0]), awayValue=str(v.get(f, (9, 9))[1])) for k, f in D.STATS.items()]
    return m


def test_the_new_stats():
    fl = dict(avg=(94.8, 93.7), co_pct=("0.00", "0.00"), co_made=(5, 6), co_tried=(20, 15), hco=(108, 58))                     # Heta v Owen, as it came on 2 Jan
    st, ok, why = D.stats_of(_full(**fl))
    assert ok and st["co_pct"][:2] == [25.0, 40.0] and st["holds"][:2] == [9, 9] and not why
    st, ok, why = D.stats_of(_full(avg=(75.6, 78.4), co_pct=("4.00", "9.00"), hco=(100, 72), **{k: (0, 0) for k in D.EXTRA}))          # Burton v Merkx, 2024: no legs
    assert ok and not set(D.EXTRA) & set(st) and st["co_pct"][:2] == [None, 9.0] and why == ["checkout % that looks like a count"]


def test_short_records_are_taken_again_once(monkeypatch):
    monkeypatch.setenv("STATORIUM_KEY", "SECRET")
    db, w = sqlite3.connect(":memory:"), World()
    D.fetch(db, w, lambda s: None, today=date(2026, 12, 22))
    m = _match(1)
    m["statistic"] = m["statistic"][:2]
    db.execute("UPDATE st_match SET raw = ? WHERE match_id = 1", (D.pack(m),))
    db.execute("DELETE FROM st_taken")                                          # as December's download left it
    db.commit()
    D.tidy(db)
    assert D.fetch(db, w, lambda s: None, today=date(2026, 12, 22))["n"]["matches taken again"] == 2            # and number 3, which never had its legs
    assert D.tidy(db)["tidied"] == 1 and db.execute("SELECT h FROM sd_stat WHERE match_id = 1 AND field = 'holds'").fetchone() == (2,)
    assert "matches taken again" not in D.fetch(db, w, lambda s: None, today=date(2026, 12, 22))["n"]


def test_their_tv_averages_are_shown_up_and_ours_used():
    db = sqlite3.connect(":memory:")
    D.ensure(db)
    db.execute("CREATE TABLE mc_match (day, p1_name, p1_avg, p1_score, p2_name, p2_avg, p2_score)")
    g = D.legs_of(1, _match(1))
    true = [D.average({}, g["visits"], True)[i] for i in (0, 1)]
    per = [sum(v[5] for v in g["visits"] if v[4] == h) / sum(v[4] == h for v in g["visits"]) for h in (1, 0)]
    for k, lg, (x, y) in ((1, "Players Championships", true), (2, "PDC Premier League Darts", per), (3, "PDC Premier League Darts", (90.0, 91.0))):
        m = _match(k, day=f"2026-11-0{k}", legs=k < 3)
        m["statistic"][0].update(homeValue=str(x), awayValue=str(y))
        D.one(db, k, m, dict(league_id=1, league=lg, season_id=1, season="2026"), None)
        db.execute("INSERT INTO mc_match VALUES (?,?,?,?,?,?,?)", (f"2026-11-0{k}", "Ryan Searle", true[1], 1, "Luke Littler", true[0], 2))
    t = "\n".join(D.averages(db))
    assert "floor, 1 matches with every leg: +0.00 from points over darts" in t and "TV, 1 matches" in t and "+0.00 from points a visit" in t.split("TV, 1")[1].split("\n")[0], t
    assert "floor against Mastercaller: 2026 +0.00 (n1)" in t and "TV against Mastercaller: 2026 -" in t
    assert db.execute("SELECT avg_h, avg_from FROM sd_match ORDER BY match_id").fetchall() == [(true[0], "legs"), (true[0], "legs"), (90.0, "theirs")]


def test_an_older_layout_is_rebuilt():
    db = sqlite3.connect(":memory:")
    D.S.ensure(db)
    db.execute("CREATE TABLE sd_match (match_id INTEGER PRIMARY KEY, day TEXT)")
    db.execute("CREATE TABLE sd_done (match_id INTEGER PRIMARY KEY, sig INTEGER)")
    db.execute("INSERT INTO sd_done VALUES (1, 5)")
    D.ensure(db)
    assert "avg_from" in [r[1] for r in db.execute("PRAGMA table_info(sd_match)")] and not db.execute("SELECT 1 FROM sd_done").fetchone()
