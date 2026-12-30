import json
import sqlite3
from datetime import date, timedelta

import numpy as np

from bbbot import corecheck, featuretable, ownlive, ownsp, pricelog
from bbbot.factors import SCHEMA, _add_race, build_index
from bbbot.history import History

DAY = "2026-12-26"


def _result(rid, day, k, rng, cls="Class 4", course="Taunton"):
    order = rng.permutation(6)
    return {"race_id": rid, "date": day, "off_dt": f"{day}T13:40:00+00:00", "course": course, "type": "Hurdle", "race_name": "X Handicap Hurdle",
            "going": "Good To Soft", "dist_y": 4400 + 220 * (k % 3), "class": cls, "region": "GB",
            "runners": [{"horse_id": f"h{h}", "horse": f"Horse {h}", "position": str(order[h] + 1), "ovr_btn": str(3.0 * order[h]), "or": str(100 + h + k % 4),
                         "rpr": str(105 + h), "sp_dec": str(3.0 + h), "weight_lbs": str(140 + 2 * h), "age": str(6 + h % 4), "trainer_id": f"t{h % 3}",
                         "jockey_id": f"j{(h + k) % 4}", "jockey_claim_lbs": str(3 * (h % 2)), "comment": ""} for h in range(6)]}


def _card(rc):
    """The same race as a racecard: no result, card spellings of the fields."""
    ren = {"or": "ofr", "weight_lbs": "lbs"}
    rs = [{ren.get(k, k): v for k, v in r.items() if k not in ("position", "ovr_btn", "rpr", "sp_dec", "comment")} for r in rc["runners"]]
    return {"race_id": rc["race_id"], "off_dt": rc["off_dt"], "course": rc["course"], "type": rc["type"], "race_name": rc["race_name"], "going": rc["going"],
            "distance_f": str(rc["dist_y"] / 220), "race_class": rc["class"], "region": rc["region"], "runners": rs}


def _db(path, races):
    h = History(str(path))
    for s in SCHEMA:
        h.db.execute(s)
    for rc in races:
        _add_race(h.db, rc, 1)
    h.db.commit()
    return h


def _races():
    rng = np.random.default_rng(3)
    d0 = date.fromisoformat(DAY)
    return [_result(f"r{k:02d}", (d0 - timedelta(days=25 * (12 - k))).isoformat(), k, rng, course=("Taunton", "Ayr", "Exeter")[k % 3]) for k in range(13)]


def test_tomorrows_figures_are_the_ones_the_test_used(tmp_path):
    races = _races()
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    _db(tmp_path / "a" / "history.sqlite", races)            # the race has been run: the way the backtest saw it
    a = str(tmp_path / "a" / "history.sqlite")
    featuretable.build(sqlite3.connect(a), str(tmp_path / "a" / "features.sqlite"), {}, progress=None, prices=False)
    want = ownsp.table(a, tmp_path / "a", first=DAY, last="2026-12-27")
    _db(tmp_path / "b" / "history.sqlite", races[:-1])       # the night before: only the card
    b = str(tmp_path / "b" / "history.sqlite")
    x, y = ownlive.to_rows([_card(races[-1])], DAY)
    fp = str(tmp_path / "b" / "t.sqlite")
    featuretable.build(sqlite3.connect(b), fp, {}, write_from=DAY, progress=None, extra=x, prices=False)
    got = ownsp.table(b, tmp_path / "b", first=DAY, last="2026-12-27", feats=fp, extra=y, extra_gb={"r12"})
    assert ownlive.filled(x, y) == "cards complete" and "mark 0%" in ownlive.filled([r[:19] + (None,) for r in x], y)
    assert "ground 0% · no ground for" in ownlive.filled([r[:6] + ("",) + r[7:] for r in x], y)
    assert list(got["horse"]) == list(want["horse"]) and len(got["horse"]) == 6
    assert np.allclose(got["X"], want["X"], equal_nan=True) and np.isfinite(want["X"][:, len(ownsp.BASE) + 1]).all()


def _row(rc, px):
    c = _card(rc)
    for r, p in zip(c["runners"], px):
        r["odds"] = [{"bookmaker": b, "decimal": str(v)} for b, v in p.items()]
    return c


def test_bets_need_a_main_bookie_25_percent_over_and_the_first_list_stands(tmp_path):
    h = _db(tmp_path / "history.sqlite", [])
    rc = _races()[-1]
    base = {"Bet365": 6.0, "William Hill": 6.0, "Tiny Bets": 6.0}
    card = _row(rc, [base | {"William Hill": 10.0}, base | {"Tiny Bets": 30.0}, base | {"BoyleSports": 9.9}, base | {"Bet365": 26.0}, base,
                     base | {"Betfair Exchange": 50.0}])
    ours = {("r12", f"h{k}"): p for k, p in enumerate((8.0, 8.0, 8.0, 8.0, 4.0, 8.0))}
    rows, skipped = ownlive.choose([card], ours, DAY)
    assert [r["horse"] for r in rows if r["bet"]] == ["Horse 0", "Horse 4"] and not skipped     # 9.9 is under 10.0; 26.0 is over 20/1
    t = ownlive.text(rows, skipped, DAY)
    assert "RULE L" in t and "PAPER ONLY. 2 bets" in t and "13:40 Taunton - Horse 0\n  we say 8.0 · back at 10.0 or bigger\n  William Hill 10" in t
    assert ownlive.log(h.db, rows) == 6 and ownlive.log(h.db, [r | {"best": 99} for r in rows]) == 0
    assert "2 waiting for results" in ownlive.score(h)
    pricelog.ensure(h.db)
    h.db.execute("INSERT INTO races (race_id, day, raw) VALUES ('r12',?,?)", (DAY, json.dumps(rc)))
    for k, sp in ((0, 8.0), (4, 6.0)):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", k, f"Horse {k}", sp))
    s = ownlive.score(h)
    assert "2 of 100 bets · worth +12.5% against SP" in s and "went off shorter than taken 50%" in s
    rc["runners"].pop()                                       # one of them didn't run after all
    h.db.execute("UPDATE races SET raw=?", (json.dumps(rc),))
    assert "0 of 100 bets · 2 in races that lost a runner" in ownlive.score(h)
    thin = _row(_races()[-1], [{"Bet365": 6.0}] * 6)
    rows, skipped = ownlive.choose([thin], ours, DAY)
    assert skipped == ["13:40 Taunton (0 of 6 horses priced)"] and not any(r["bet"] for r in rows) and ownlive.log(h.db, rows) == 0
    assert "Horse 0: we say 8.0 · best main bookie 6 Bet365" in ownlive.every_price(rows) and "0 bets from 0" in ownlive.text(rows, skipped, DAY)
    none, _s = ownlive.choose([_card(_races()[-1])], ours, DAY)
    assert "Horse 0: we say 8.0 · no bookie price yet" in ownlive.every_price(none)
    assert ownlive.choose([thin], {}, DAY) == ([], ["13:40 Taunton (we have no price)"])


class Api:
    def __init__(self, first, later):
        self.pages, self.calls = [first, later], 0

    def _get(self, path, date, limit, skip):
        self.calls += 1
        return {"racecards": self.pages[min(self.calls, 2) - 1]}


def test_run_prices_first_then_reads_the_bookies(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    rc = _races()[-1]
    early, late = _row(rc, [{b: 5.0 for b in ("Bet365", "Coral", "Betfred")}] * 6), _row(rc, [{b: 12.0 for b in ("Bet365", "Coral", "Betfred")}] * 6)
    ire = _card(rc) | {"race_id": "ire", "region": "IRE"}
    nov = _card(rc) | {"race_id": "nov", "race_name": "Novices' Hurdle"}
    monkeypatch.setattr(ownlive, "price", lambda hp, b, rcs, day, region="GB": {(c["race_id"], r["horse_id"]): 6.0 for c in rcs for r in c["runners"]})
    sent = []
    t = ownlive.run(h, "", tmp_path, Api([early, ire, nov], [late, ire, nov]), DAY, sent.append, preview=True, full=True)
    assert t.startswith("PREVIEW") and not sent and "6 bets from 1" in t and "we say 6.0 · best main bookie 12" in t
    assert h.db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='ownlive'").fetchone()[0] == 0
    ownlive.run(h, "", tmp_path, Api([early], [late]), DAY, sent.append)
    assert "RULE L" in sent[0] and h.db.execute("SELECT SUM(bet), MIN(best) FROM ownlive").fetchone() == (6, 12.0)
    assert "No GB jumps handicaps" in ownlive.run(h, "", tmp_path, Api([ire], [ire]), DAY, sent.append)


def test_core_check_reads_the_angle(tmp_path):
    h = History(str(tmp_path / "history.sqlite"))
    mk = lambda rid, d, pos, btn, mark: {"race_id": rid, "date": d, "off_dt": d, "course": "Newbury", "type": "Hurdle", "race_name": "Handicap Hurdle", "going": "Soft",  # noqa: E731
                                         "dist_f": "16f", "region": "GB", "class": "Class 4", "runners": [
                                             {"horse_id": "x", "horse": "Xavi", "position": pos, "ovr_btn": btn, "or": mark, "bsp": "8"}]}
    for rc in (mk("r1", "2025-06-01", "1", "0", "110"), mk("r2", "2025-11-01", "9", "30", "108"), mk("r3", "2025-12-01", "8", "25", "106"),
               mk("r4", "2026-01-10", "4", "9", "106")):
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], rc["date"], json.dumps(rc)))
    h.db.commit()
    build_index(h)
    assert corecheck.is_core(h.db, "r4", "x") == (True, True) and corecheck.is_core(h.db, "r2", "x")[0] is False


def test_ireland_is_its_own_list_and_reserves_stay_off_it(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    rc = _races()[-1]
    gb = _row(rc, [{b: 12.0 for b in ("Bet365", "Coral", "Betfred")}] * 6)
    ire = json.loads(json.dumps(gb)) | {"race_id": "ire", "region": "IRE", "course": "Leopardstown", "race_class": ""}
    for k, r in enumerate(ire["runners"]):
        r["number"] = str(k + 1)
    ire["runners"][5] |= {"number": "R1", "odds": []}          # a reserve no bookie has priced mustn't knock the race out
    assert len(ownlive.runners(ire)) == 5 and ownlive.filled(*ownlive.to_rows([ire], DAY)) == "cards complete"
    assert {r[10] for r in ownlive.to_rows([ire, gb], DAY)[0]} == {"GB", "IRE"}
    seen = []

    def price(hp, b, rcs, day, region="GB"):
        seen.append(region)
        return {(c["race_id"], r["horse_id"]): 6.0 for c in rcs for r in c["runners"]}
    monkeypatch.setattr(ownlive, "price", price)
    sent = []
    ownlive.run(h, "", tmp_path, Api([gb, ire], [gb, ire]), DAY, sent.append)
    ownlive.run(h, "", tmp_path, Api([gb, ire], [gb, ire]), DAY, sent.append, region="IRE")
    assert seen == ["GB", "IRE"] and "RULE L · OUR" in sent[0] and "RULE L IRELAND" in sent[1] and "5 bets from 1 Irish jumps handicaps" in sent[1]
    assert h.db.execute("SELECT COUNT(*), MIN(race_id), MAX(race_id) FROM ownlive").fetchone() == (6, "r12", "r12")
    assert h.db.execute("SELECT COUNT(*), MIN(race_id), MAX(race_id) FROM ownlive_ire").fetchone() == (5, "ire", "ire")
    assert "RULE L SO FAR" in ownlive.score(h) and "RULE L IRELAND SO FAR" in ownlive.score(h, "IRE")


def test_irish_prices_come_from_the_irish_model_and_match_the_test(tmp_path):
    races = [rc | {"region": "IRE", "class": ""} for rc in _races()]
    for s in ("a", "b"):
        (tmp_path / s).mkdir()
        _db(tmp_path / s / "history.sqlite", races if s == "a" else races[:-1])
    a, b = (str(tmp_path / s / "history.sqlite") for s in ("a", "b"))
    featuretable.build(sqlite3.connect(a), str(tmp_path / "a" / "features.sqlite"), {}, progress=None, prices=False)
    want = ownsp.table(a, tmp_path / "a", first=DAY, last="2026-12-27", region="IRE")
    got = {}
    real, ownsp_apply = ownsp.table, ownsp.apply
    try:
        ownsp.apply = lambda m, d: got.update(m=m, d=d) or np.full(len(d["race"]), 5.0)
        (tmp_path / "b" / "value_model_ownsp.json").write_text('"gb"')
        (tmp_path / "b" / "value_model_ownsp_ire.json").write_text('"ire"')
        p = ownlive.price(b, tmp_path / "b", [_card(races[-1])], DAY, "IRE")
    finally:
        ownsp.table, ownsp.apply = real, ownsp_apply
    assert got["m"] == "ire" and len(p) == 6 and np.allclose(got["d"]["X"], want["X"], equal_nan=True)


def test_the_clock_is_only_a_mark(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    rc = _races()[-1]
    card = _row(rc, [{b: 12.0 for b in ("Bet365", "Coral", "Betfred")}] * 6)
    monkeypatch.setattr(ownlive, "price", lambda hp, b, rcs, day, region="GB": {(c["race_id"], r["horse_id"]): 6.0 for c in rcs for r in c["runners"]})
    monkeypatch.setattr(ownlive, "quick", lambda _p: 1 / 0)
    sent = []
    ownlive.run(h, "", tmp_path, Api([card], [card]), DAY, sent.append)                 # times broken: the same six bets still go out
    assert "PAPER ONLY. 6 bets" in sent[0] and "⏱" not in sent[0] and not ownlive.clock_score(h, "GB")
    from bbbot.courses import group
    kind = group("Taunton", "Hurdle")
    figs = {f"h{k}": [("2026-11-01", k / 10, kind, False)] for k in range(4)} | {"h5": [(DAY, -9.0, kind, False)]}      # h5's quick time is this very race
    monkeypatch.setattr(ownlive, "quick", lambda _p: figs)
    ownlive.run(h, "", tmp_path, Api([card], [card]), DAY, sent.append)
    assert "PAPER ONLY. 6 bets" in sent[1] and "Horse 0 ⏱\n" in sent[1] and "Horse 1 ⏱\n" in sent[1] and sent[1].count("⏱\n") == 2
    assert h.db.execute("SELECT COUNT(*), SUM(place IN (1,2)) FROM ownclock").fetchone() == (6, 2)      # the list logged before the clock came in gets its marks too
    assert "6 waiting for results" in ownlive.score(h)
    a, b = ownlive.clock_score(h, "GB").strip("\n").split("\n")
    assert "quickest two" in a and "2 waiting" in a and "the rest" in b and "4 waiting" in b


def test_the_tally_fetches_results_the_evening_job_hasnt_got_yet(tmp_path):
    from datetime import date, timedelta
    h = _db(tmp_path / "history.sqlite", [])
    y, t, m = ((date.today() + timedelta(days=k)).isoformat() for k in (-1, 0, 1))
    row = dict(race="r", hid="h0", horse="Horse 0", course="Taunton", off="1:00", ours=5.0, best=8.0, bookie="Coral", main={"Coral": 8.0}, bet=True, whole=True)
    for d in (y, t, m):
        ownlive.log(h.db, [row | {"day": d, "race": "r" + d}], "GB")
    asked = []

    class Results:
        def _get(self, path, **k):
            asked.append((path, k.get("start_date")))
            d = k.get("start_date") or t
            return {"results": [{"race_id": "r" + d, "date": d, "runners": [{"horse": "Horse 0", "horse_id": "h0", "position": "1"}]}]}
    assert len(ownlive.settle(h, Results())) == 2 and asked == [("/v1/results", y), ("/v1/results/today", None)]      # never tomorrow
    assert not h.db.execute("SELECT 1 FROM days WHERE day IN (?,?)", (y, t)).fetchone()                                # so the evening job fetches them again
    pricelog.ensure(h.db)
    h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (y, "m", 1, "Horse 0", 4.0))
    assert "SO FAR: 1 of 100 bets · worth +100.0%" in ownlive.score(h)

    class Broken:
        def _get(self, *_a, **_k):
            raise OSError("down")
    assert "couldn't fetch" in ownlive.settle(h, Broken())[0]


def test_the_days_bets_one_by_one_agree_with_the_tally(tmp_path):
    h = _db(tmp_path / "history.sqlite", [])
    assert "no bets logged" in ownlive.daysheet(h, DAY)
    row = dict(hid="", course="Taunton", off="13:40", ours=5.0, best=8.0, bookie="Coral", main={"Coral": 8.0}, bet=True, whole=True, day=DAY)
    names = {"r1": ("A", "B", "C"), "r2": ("D", "E"), "r3": ("F",)}
    ownlive.log(h.db, [row | {"race": r, "hid": x, "horse": f"Horse {x}", "bet": x != "C"} for r, xs in names.items() for x in xs], "GB")
    pricelog.ensure(h.db)
    res = {"r1": (("A", "1"), ("B", "PU"), ("C", "2")), "r2": (("D", "1"),)}                       # E came out, r3 not in yet
    for r, xs in res.items():
        rc = {"race_id": r, "date": DAY, "runners": [{"horse": f"Horse {x}", "position": p} for x, p in xs]}
        h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", (r, DAY, json.dumps(rc)))
    for k, (x, b) in enumerate((("A", 5.0), ("B", 10.0), ("D", 4.0))):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", k, f"Horse {x}", b))
    t = ownlive.daysheet(h, DAY)
    assert "Horse A ⭐: took 8 Coral, SP 5 · WON · +60%" in t and "Horse B ⭐: took 8 Coral, SP 10 · PU · -20%" in t and "Horse C" not in t
    assert "Horse D ⭐: took 8 Coral, SP 4 · WON · not in the main total, the race lost a runner · you'd be paid 7.3, +82%" in t and "Horse E ⭐: took 8 Coral, no SP yet · non-runner · not in the main total" in t and "Horse F ⭐: took 8 Coral, no SP yet · no result yet" in t
    assert "2 of 5 counted · beat SP with 1 · worth +20.0% · 1 won · one point on each: +6.0 at the prices taken, +2.9 at SP" in t
    assert "2 of 100 bets · worth +20.0%" in ownlive.score(h)
    # E (8.0, so 10% off the winnings) came out: D is paid 1 + 7 x 0.9 = 7.3. F has no result yet, E is a stake back
    r = ownlive.paid(h)
    assert len(r) == 3 and [round(x["price"], 2) for x in r] == [8.0, 8.0, 7.3]
    assert "3 bets, 1 with the price cut" in ownlive.paid_line(r, "X") and "2 won" in ownlive.paid_line(r, "X") and "£5 on each: £+62" in ownlive.paid_line(r, "X")


def test_rule_4_cuts():
    assert [ownlive.cut([p]) for p in (2.0, 2.5, 4.0, 5.0, 6.5, 10.0, 15.0, 17.0)] == [.45, .40, .25, .20, .15, .10, .05, 0]
    assert abs(ownlive.cut([4.0, 10.0]) - .35) < 1e-9 and ownlive.cut([1.1, 2.0]) == .90 and ownlive.cut([]) == 0
