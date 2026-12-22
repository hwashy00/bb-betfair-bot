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
