import json
import sqlite3
import zlib

import requests

from bbbot import tenam
from bbbot.factors import SCHEMA


def _odds(ex_early, ex_late):
    return [{"bookmaker": "Betfair Exchange", "history": [
                {"decimal": str(ex_early), "changed_at": "2025-12-01T09:30:00+00:00"},
                {"decimal": str(ex_late), "changed_at": "2025-12-01T10:30:00+00:00"}]},
            {"bookmaker": "Bet365", "history": [{"decimal": "2.0", "changed_at": "2025-12-01T08:00:00+00:00"}]}]


def test_download_resumes_and_uses_the_price_on_offer_at_10am(tmp_path):
    hp, op = str(tmp_path / "h.sqlite"), str(tmp_path / "o.sqlite")
    db = sqlite3.connect(hp)
    for sc in SCHEMA:
        db.execute(sc)
    db.execute("CREATE TABLE odds_raw (race_id TEXT, horse_id TEXT, grp TEXT, raw BLOB, PRIMARY KEY (race_id, horse_id))")
    for rid, typ, day in (("r1", "Hurdle", "2025-12-01"), ("r2", "NH Flat", "2025-12-01"), ("r3", "Flat", "2025-12-01"),
                          ("r4", "Chase", "2026-02-01"), ("r5", "Chase", "2025-01-01")):
        db.execute("INSERT INTO races2 (race_id, date, off, course, type) VALUES (?,?,?,'Exeter',?)",
                   (rid, day, f"{day}T14:00:00+00:00", typ))
        for h in "ab":
            db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,?,1,0)", (rid, h, h))
    db.execute("INSERT INTO odds_raw VALUES ('r1','a','heldup',?)", (zlib.compress(json.dumps(_odds(1.9, 7)).encode()),))
    db.commit()
    db.close()
    asked = []

    class Api:
        def _get(self, p):
            asked.append(p[9:])
            if p.endswith("r1/b") and asked.count("r1/b") == 1:
                raise requests.ConnectionError("dropped")  # tried again
            if p.endswith("r4/b"):
                raise RuntimeError("HTTP 404")
            return {"odds": _odds(2.0, 9)}
    msg = tenam.download(hp, op, Api(), pause=0)
    assert asked == ["r1/b", "r1/b", "r4/a", "r4/b", "r2/a", "r2/b"]  # no Flat, nothing before March 2025, bumpers last
    assert "fetched 4, failed 1" in msg
    t = tenam.build(hp, op)
    o = sqlite3.connect(op)
    assert dict(o.execute("SELECT horse_id, ex10 FROM p10 WHERE race_id='r1'")) == {"a": 1.9, "b": 2.0}  # not the 10:30 price
    assert "2025: 4 runners · history stored 100% · Betfair price at 10am 100%" in t and "2 races fully priced" in t
    asked.clear()
    tenam.download(hp, op, Api(), pause=0)
    assert asked == ["r4/b"]


def test_verify_compares_api_with_our_own_prices(tmp_path, monkeypatch):
    from bbbot import livetest
    db = sqlite3.connect(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        db.execute(sc)
    livetest.ensure(db)
    db.execute("CREATE TABLE bspall (day, market_id, sel, horse)")
    db.execute("INSERT INTO races2 (race_id, date, off, course, type) VALUES ('r1','2025-12-01','2025-12-01T14:00:00+00:00','Ayr','Hurdle')")
    for s, h in ((1, "Big Al"), (2, "Wee Jo")):
        db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES ('r1',?,?,1,0)", (f"h{s}", h + " (IRE)"))
        db.execute("INSERT INTO bspall VALUES ('2025-12-01','m1',?,?)", (s, h))
        for snap in ("p60", "p30"):
            db.execute("INSERT INTO livepx VALUES ('2025-12-01','m1',?,?,?)", (s, snap, 2.0 if s == 1 else 1.6))
    db.execute("INSERT INTO livetest (day, rule, market_id, sel, horse, taken) VALUES ('2025-12-01','I','m1',1,'Big Al',2.5)")
    db.commit()

    class Api:
        def _get(self, p):
            return {"odds": _odds(2.5, 2.0)}
    monkeypatch.setattr(tenam.fetch, "__defaults__", (0,))
    t = tenam.verify(db, Api(), ["2025-12-01"])
    assert "60 min: 2 runners" in t and "within 5% of ours 50%" in t and "ours 112.5%, API 100.0%" in t
    assert "ours 2.50 · API 2.50" in t
