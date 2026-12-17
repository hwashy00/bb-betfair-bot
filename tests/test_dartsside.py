import sqlite3
from datetime import datetime, timezone

from bbbot import dartsside as D, dartssim


class Note:
    def __init__(self):
        self.sent = []

    def send(self, t):
        self.sent.append(t)


def _setup(status="OPEN"):
    db = sqlite3.connect(":memory:")
    note = Note()
    p = 0.6
    side = {"E1": {"n": 3, "sets": True, "markets": {
        "9.cs": ("cs", [(1, "Al Ace 3-0"), (2, "Al Ace 3-1"), (3, "Bo Bull 3-0")]),
        "9.m": ("m180", [(11, "Al Ace"), (12, "Bo Bull"), (13, "Tie")]),
        "9.t": ("t180", [(21, "Over"), (22, "Under")]),
        "9.s": ("tsets", [(31, "Over"), (32, "Under")])}}}
    hA, hB = dartssim.hold_for_match(p, 3, True)
    dist = dartssim.match_dist(hA, hB, 3, True)
    fair30 = 1 / dist[(3, 0)]
    st = {"al ace": {"s180_leg": 0.40}, "bo bull": {"s180_leg": 0.15}}

    def books(ids):
        out = {}
        for mid in ids:
            if status == "CLOSED":
                rs = {(1, 0.0): {"status": "WINNER"}, 1: {"status": "WINNER"}, (11, 0.0): {"status": "WINNER"},
                      (22, 8.5): {"status": "WINNER"}, (21, 8.5): {"status": "LOSER"}}
            elif mid == "9.cs":
                rs = {(1, 0.0): {"status": "ACTIVE", "back": round(fair30 * 1.5, 2), "size": 10.0},  # value
                      1: {"status": "ACTIVE", "back": round(fair30 * 1.5, 2)},
                      (2, 0.0): {"status": "ACTIVE", "back": 3.0, "size": 10.0}, 2: {"status": "ACTIVE"}}
            elif mid == "9.m":
                rs = {(11, 0.0): {"status": "ACTIVE", "back": 2.5, "size": 20.0},  # Al hits far more: value
                      (12, 0.0): {"status": "ACTIVE", "back": 1.6, "size": 20.0},
                      (13, 0.0): {"status": "ACTIVE", "back": 9.0, "size": 5.0}}
            elif mid == "9.t":
                rs = {(21, 8.5): {"status": "ACTIVE", "back": 1.9, "size": 20.0},
                      (22, 8.5): {"status": "ACTIVE", "back": 1.9, "size": 20.0}}
            else:
                rs = {(31, 3.5): {"status": "ACTIVE", "back": 1.9, "size": 20.0},
                      (32, 3.5): {"status": "ACTIVE", "back": 1.9, "size": 20.0}}
            out[mid] = {"status": status, "inplay": False, "runners": rs}
        return out

    w = D.SideWatch(None, db, note, side_fn=lambda ids: side, books_fn=books, stats=st)
    watch = {"1.1": {"market_id": "1.1", "event": "Al Ace v Bo Bull", "event_id": "E1",
                     "runners": [(1, "Al Ace"), (2, "Bo Bull")]}}
    mo = {"1.1": {"status": "OPEN", "inplay": False, "runners": {1: {"ltp": 1 / p}, 2: {"ltp": 1 / (1 - p)}}}}
    return db, note, w, watch, mo


def test_prices_logs_and_alerts():
    db, note, w, watch, mo = _setup()
    now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    n = w.step(now, watch, mo)
    kinds = dict(db.execute("SELECT kind, COUNT(*) FROM ds_pick GROUP BY kind").fetchall())
    assert n >= 2 and kinds.get("cs") == 1 and kinds.get("m180", 0) >= 1
    row = db.execute("SELECT runner, edge, telegram FROM ds_pick WHERE kind='cs'").fetchone()
    assert row[0] == "Al Ace 3-0" and 1.45 < row[1] < 1.55 and row[2] == 1
    assert note.sent and "test - no bet placed" in note.sent[0] and "Al Ace 3-0" in note.sent[0]
    assert w.step(now, watch, mo) == 0  # logged once
    assert db.execute("SELECT COUNT(*) FROM ds_pick WHERE kind='t180_over' AND telegram=1").fetchone()[0] == 0


def test_settle_and_report():
    db, note, w, watch, mo = _setup()
    now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    w.step(now, watch, mo)
    _, _, w2, _, _ = _setup("CLOSED")
    w2.db = db
    w2._settle()
    assert db.execute("SELECT result FROM ds_pick WHERE kind='cs'").fetchone()[0] == 1
    rep = D.report(db)
    assert "SIDE-MARKET PAPER PICKS" in rep and "cs" in rep


def test_kind_of():
    assert D.kind_of("Most 180s") == "m180" and D.kind_of("Total 180s") == "t180"
    assert D.kind_of("Most 180s, Highest Checkout and Win Match") is None and D.kind_of("Correct Score") == "cs"
    assert D.kind_of("Total Sets") == "tsets" and D.kind_of("Match Odds") is None


def test_snapshot():
    from unittest import mock
    db, note, w, watch, mo = _setup()
    m = dict(watch["1.1"], start=datetime(2026, 12, 15, 12, 45, tzinfo=timezone.utc))
    side = {"E1": {"n": 3, "sets": True, "markets": {"9.m": ("m180", [(11, "Al Ace"), (12, "Bo Bull"), (13, "Tie")])}}}

    def books(bf, ids):
        out = {}
        for i in ids:
            if i == "1.1":
                out[i] = mo["1.1"] | {"status": "OPEN", "inplay": False}
            else:
                out[i] = {"status": "OPEN", "inplay": False, "runners": {
                    (11, 0.0): {"status": "ACTIVE", "back": 2.5, "size": 20.0},
                    (12, 0.0): {"status": "ACTIVE", "back": 1.6, "size": 20.0},
                    (13, 0.0): {"status": "ACTIVE", "back": 9.0, "size": 5.0}}}
        return out
    with mock.patch("bbbot.dartslive.fetch_markets", return_value=[m]), \
            mock.patch("bbbot.dartslive.fetch_books", side_effect=books), \
            mock.patch("bbbot.dartsside.fetch_side", return_value=side), \
            mock.patch("bbbot.dartslive.player_stats", return_value={"al ace": {"s180_leg": 0.4},
                                                                     "bo bull": {"s180_leg": 0.15}}):
        txt = D.snapshot(None, db)
    assert "Al Ace v Bo Bull" in txt and "MOST 180s" in txt and "👉 BET: Most 180s Al Ace @ 2.50" in txt
    assert db.execute("SELECT COUNT(*) FROM ds_pick").fetchone()[0] == 0  # logs nothing


def test_suspect_players():
    st = {"daniel larsson": {"co": 3, "s180_leg": 0.24, "avg": 87.4}, "justin hood": {"co": 42, "s180_leg": 0.26,
                                                                                         "avg": 94.8},
          "tom sykes": {"co": 40, "s180_leg": 0.33, "avg": 96}, "x y": {"co": 40, "s180_leg": 0.5, "avg": 85}}
    assert D.suspect(st, {"names": ("justin hood", "daniel larsson")}) == "Daniel Larsson"
    assert D.suspect(st, {"names": ("tom sykes", "justin hood")}) is None
    assert D.suspect(st, {"names": ("x y", "tom sykes")}) == "X Y"


def test_sets_never_counted_as_legs_and_market_check(monkeypatch):
    from bbbot import dartslive, dartsstat, darts180
    monkeypatch.setattr(darts180, "RATE_MIN", 1)
    db = sqlite3.connect(":memory:")
    dartsstat.ensure(db)
    db.executemany("INSERT INTO st_match (match_id, league, day, home, away, s180_h, s180_a, score_h, score_a, legs)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)",
                   [(1, "PDC World Darts Championship", "2025-12-20", "Al Ace", "Bo Bull", 6, 2, 3, 1, None),
                    (2, "Players Championships", "2026-03-01", "Al Ace", "Bo Bull", 3, 1, 6, 4, None)])
    st = dartslive.player_stats(db)
    assert abs(st["al ace"]["s180_leg"] - 0.3) < 1e-9  # 3 in 10 legs; the Worlds 3-1 in SETS is not '4 legs'
    ctx = {"rates": [0.3, 0.3], "legs": 16}
    bk = {"runners": {(21, 9.5): {"back": 1.9}, (22, 9.5): {"back": 1.95}}}
    rn = [(21, "Over"), (22, "Under")]
    assert D.market_total(bk, rn) == 9.5
    assert abs(D.disagree(ctx, bk, rn) - (D.K180 * 0.6 * 16 / 9.5 - 1)) < 1e-9
    assert D.disagree({"rates": [0.05, 0.05], "legs": 16}, bk, rn) < -D.DISAGREE


def test_why_no_180s_reasons():
    st = {"daniel larsson": {"co": 9, "s180_leg": 0.24, "avg": 85.0}, "owen bates": {"co": 35, "s180_leg": None,
                                                                                         "avg": 88, "n180": 4}}
    r = D.why_no_180s(st, ("daniel larsson", "owen bates", "nobody here"))
    assert any("checkout 9%" in x for x in r) and any("too high" in x for x in r)
    assert any("only 4 matches" in x for x in r) and any("Nobody Here: not in our stats" in x for x in r)


def test_breakdown_shaky_shows_numbers_but_never_bets():
    from bbbot import dartssim
    hA, hB = dartssim.hold_for_match(0.6, 3, True)
    dist = dartssim.match_dist(hA, hB, 3, True)
    m = {"runners": [(1, "Al Ace"), (2, "Bo Bull")], "event": "Al Ace v Bo Bull",
         "start": datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc)}
    b = {"runners": {1: {"back": 1.6}, 2: {"back": 2.6}}}
    s = {"markets": {"9.m": ("m180", [(11, "Al Ace"), (12, "Bo Bull"), (13, "Tie")]),
                     "9.t": ("t180", [(21, "Over"), (22, "Under")])}}
    sb = {"9.m": {"status": "OPEN", "runners": {(11, 0.0): {"back": 3.0}, (12, 0.0): {"back": 1.6},
                                                 (13, 0.0): {"back": 9.0}}},
          "9.t": {"status": "OPEN", "runners": {(21, 5.5): {"back": 1.9}, (22, 5.5): {"back": 1.9}}}}
    ctx = {"p": 0.6, "src": "market", "dist": dist, "legs": 16, "rates": [None, None], "raw": [0.4, 0.15],
           "names": ("al ace", "bo bull"), "sets": True, "n": 3}
    txt = "\n".join(D._breakdown(m, b, s, sb, ctx, ["Bo Bull: only 3 matches with 180s data (need 10)"]))
    assert "SHAKY" in txt and "EXPECTED 180s: Ace" in txt and "shaky" in txt
    assert "👉 No tested bet" in txt and "✅" not in txt
    assert "Over 5.5 180s" in txt and "never back" not in txt  # Overs priced and shown now
    ctx2 = dict(ctx, rates=[0.4, 0.15])
    txt2 = "\n".join(D._breakdown(m, b, s, sb, ctx2, []))
    assert "👉 BET: Most 180s Al Ace" in txt2 and "SHAKY" not in txt2


def test_extra_kinds_and_handicap_hco_prices():
    assert D.kind_of("Highest Checkout", True) == "hco" and D.kind_of("Highest Checkout") is None
    assert D.kind_of("Set Handicap", True) == "shcap" and D.kind_of("Handicap", True) == "hcap"
    assert D.kind_of("Most 180s, Highest Checkout and Win Match", True) is None
    from bbbot import dartssim
    hA, hB = dartssim.hold_for_match(0.7, 3, True)
    ctx = {"rates": [None, None], "dist": dartssim.match_dist(hA, hB, 3, True), "sets": True,
           "names": ("al ace", "bo bull"), "hco": (0.6, 0.02, 0.38), "legs": 15}
    p, _, label = D.SideWatch.our_p("shcap", "Al Ace", -1.5, ctx)
    assert 0 < p < 0.7 and label == "Al Ace -1.5"
    assert D.SideWatch.our_p("hcap", "Al Ace", -1.5, ctx)[0] is None  # legs handicap not priced in a sets match
    assert D.SideWatch.our_p("hco", "Bo Bull", 0.0, ctx)[0] == 0.38


def test_send_blocks_keeps_matches_whole():
    sent = []
    note = type("N", (), {"send": lambda self, t: sent.append(t)})()
    sep = "\n\n" + "━" * 40
    txt = "HEAD" + "".join(f"{sep}\n🎯 match {i}\n" + "x" * 1500 for i in range(4))
    n = D.send_blocks(txt, note)
    assert n == len(sent) >= 2 and all(len(t) <= 3800 for t in sent)
    assert all(t.count("🎯") == t.count("━" * 40) for t in sent)  # no match split across messages
