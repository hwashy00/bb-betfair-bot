import io
import json
import sqlite3
import zipfile

from bbbot import bfcricket as bc
from bbbot import cricsheet as cs

T0 = 1_700_000_000_000
START = "2023-11-14T22:13:20.000Z"


def _match(mtype="T20", winner="Surrey", gender="male"):
    def ball(bat, bowl, r=0, extras=None, wk=None):
        d = {"batter": bat, "bowler": bowl, "non_striker": "x",
             "runs": {"batter": r, "extras": sum((extras or {}).values()), "total": r + sum((extras or {}).values())}}
        if extras:
            d["extras"] = extras
        if wk:
            d["wickets"] = [wk]
        return d
    return {"info": {"dates": ["2023-06-01"], "event": {"name": "Vitality Blast"}, "gender": gender,
                     "match_type": mtype, "overs": 20, "season": "2023", "teams": ["Surrey", "Essex"],
                     "toss": {"winner": "Essex", "decision": "field"}, "venue": "The Oval", "city": "London",
                     "outcome": {"winner": winner, "by": {"runs": 3}},
                     "players": {"Surrey": ["A", "B"], "Essex": ["C", "D"]},
                     "registry": {"people": {"A": "pa", "B": "pb", "C": "pc", "D": "pd"}}},
            "innings": [
                {"team": "Surrey", "overs": [{"over": 0, "deliveries": [
                    ball("A", "C", 4), ball("A", "C", 0, {"wides": 1}), ball("A", "C", 1),
                    ball("B", "C", 0, wk={"player_out": "B", "kind": "caught"}),
                    ball("A", "C", 0, wk={"player_out": "A", "kind": "run out"})]}]},
                {"team": "Essex", "target": {"runs": 7, "overs": 20}, "overs": [{"over": 0, "deliveries": [
                    ball("C", "A", 2), ball("C", "A", 0, {"legbyes": 1})]}]},
                {"team": "Essex", "super_over": True, "overs": [{"over": 0, "deliveries": [ball("C", "A", 6)]}]}]}


def test_cricsheet_parse_totals_and_players():
    row, prow = cs.parse(_match(), "123")
    (mid, day, _, comp, g, mt, ov, t1, t2, venue, city, tw, td, win, res, meth, bat1,
     r1, w1, b1, r2, w2, b2, tgt) = row
    assert (day, comp, mt, bat1, win, res, tgt) == ("2023-06-01", "Vitality Blast", "T20", "Surrey", "Surrey", "win", 7)
    assert (r1, w1, b1) == (6, 2, 4)       # wide counts as a run, not a legal ball; super over ignored
    assert (r2, w2, b2) == (3, 0, 2)
    p = {r[3]: r for r in prow}
    assert p["A"][4:7] == (5, 3, 1)        # batting: runs, balls faced (not the wide), out (run out)
    assert p["C"][7:10] == (4, 6, 1)       # bowling: legal balls, runs incl wide, run out not credited
    assert p["A"][7:10] == (2, 2, 0)       # leg-bye not charged to the bowler (super over ignored)
    assert p["A"][2] == "pa"


def test_cricsheet_skips_tests_and_builds(tmp_path):
    assert cs.parse(_match(mtype="Test"), "1") is None
    zp = tmp_path / "all.zip"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("123.json", json.dumps(_match()))
        z.writestr("124.json", json.dumps(_match(mtype="Test")))
        z.writestr("README.txt", "x")
    db = cs.connect(str(tmp_path / "c.sqlite"))
    assert cs.build(db, str(zp)) == (1, 1)
    assert cs.build(db, str(zp)) == (0, 1)  # resumable
    assert "Vitality Blast" in cs.summary(db) or "Cricsheet stored: T20 1" in cs.summary(db)


def _defn(inplay=False, status=("ACTIVE", "ACTIVE"), names=("Surrey", "Essex"), draw=False):
    rs = [{"id": 1, "name": names[0], "sortPriority": 1, "status": status[0]},
          {"id": 2, "name": names[1], "sortPriority": 2, "status": status[1]}]
    if draw:
        rs.append({"id": 3, "name": "The Draw", "sortPriority": 3, "status": "LOSER"})
    return {"marketType": "MATCH_ODDS", "marketTime": START, "eventName": f"{names[0]} v {names[1]}",
            "countryCode": "GB", "inPlay": inplay, "runners": rs}


def _lines(msgs):
    return io.StringIO("\n".join(json.dumps(m) for m in msgs))


def test_bfcricket_parse_snapshots_and_inplay_path():
    h = 3600 * 1000
    msgs = [
        {"pt": T0 - 30 * h, "mc": [{"id": "1.9", "marketDefinition": _defn(),
                                    "rc": [{"id": 1, "ltp": 1.9}, {"id": 2, "ltp": 2.1}]}]},
        {"pt": T0 - 5 * h, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 1.8}, {"id": 2, "ltp": 2.2}]}]},
        {"pt": T0 - 1 * h, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 1.7}]}]},
        {"pt": T0, "mc": [{"id": "1.9", "marketDefinition": _defn(inplay=True)}]},
        {"pt": T0 + 65_000, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 1.5}, {"id": 2, "ltp": 3.0}]}]},
        {"pt": T0 + 90 * 60000, "mc": [{"id": "1.9", "rc": [{"id": 1, "ltp": 1.1}]}]},
        {"pt": T0 + 200 * 60000, "mc": [{"id": "1.9", "marketDefinition": _defn(True, ("WINNER", "LOSER"))}]},
    ]
    r = bc.parse(_lines(msgs))
    assert len(r) == bc.NCOL
    (mid, day, _, ev, cc, nrun, r1, r2, win, o1, o2, d1, d2, e1, e2, pre1, pre2, pre3, ticks, ip_at, ip, dw) = r
    assert (mid, nrun, r1, r2, win, dw) == ("1.9", 2, "Surrey", "Essex", 0, 0)
    assert (o1, d1, e1, pre1) == (1.9, 1.9, 1.8, 1.7)
    assert (o2, d2, e2, pre2, pre3) == (2.1, 2.1, 2.2, 2.2, None)
    assert json.loads(ip) == [[1, 1.5, 3.0], [90, 1.1, None]]
    assert ticks == 5


def test_bfcricket_draw_runner_and_non_match_odds():
    msgs = [{"pt": T0 - 1000, "mc": [{"id": "1.2", "marketDefinition": _defn(draw=True),
                                      "rc": [{"id": 3, "ltp": 4.5}]}]}]
    r = bc.parse(_lines(msgs))
    assert r[5] == 3 and r[17] == 4.5
    d = _defn()
    d["marketType"] = "TOP_BATSMAN"
    assert bc.parse(_lines([{"pt": T0, "mc": [{"id": "1.3", "marketDefinition": d}]}])) is None


def test_names_gender_and_similarity():
    assert bc.gender("Surrey Women") == "female" and bc.gender("Surrey W") == "female"
    assert bc.gender("Western Province") == "male"
    assert bc.tokens("Kings XI Punjab") == bc.tokens("Punjab Kings")
    assert bc.sim(bc.tokens("Royal Challengers Bangalore"), bc.tokens("Royal Challengers Bengaluru")) == 0.5


def test_link_matches_gender_flip_and_winner(tmp_path):
    db = cs.connect(str(tmp_path / "c.sqlite"))
    bc.ensure(db)
    for mid, g, win in (("m1", "male", "Surrey"), ("w1", "female", "Essex")):
        m = _match(gender=g, winner=win)
        row, _ = cs.parse(m, mid)
        db.execute("INSERT INTO cm VALUES (" + ",".join("?" * 24) + ")", row)
    base = [None] * bc.NCOL
    men = list(base)
    men[:9] = ["1.1", "2023-06-01", "", "", "GB", 2, "Essex", "Surrey", 1]   # flipped order, Surrey won
    women = list(base)
    women[:9] = ["1.2", "2023-06-02", "", "", "GB", 2, "Surrey Women", "Essex Women", 1]  # next day (UTC), Essex won
    db.executemany("INSERT INTO cbf VALUES (" + ",".join("?" * bc.NCOL) + ")", [men, women])
    out = bc.link(db)
    got = {r[0]: r[1:] for r in db.execute("SELECT * FROM cbf_link")}
    assert got == {"1.1": ("m1", 1, 1), "1.2": ("w1", 0, 1)}
    assert "linked 2/2" in out
