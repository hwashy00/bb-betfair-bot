import sqlite3
from datetime import datetime, timedelta, timezone

from bbbot import pricelog
from bbbot import pricereal as pr
from bbbot.factors import SCHEMA

TS = datetime(2026, 12, 19, 17, 45, tzinfo=timezone.utc)


class Api:
    """History = live price x k from the hour before; a different price straight after, which must not be used."""
    def __init__(self, k):
        self.k, self.asked = k, 0

    def _get(self, path):
        self.asked += 1
        p = 4.0 + int(path[-1])
        h = [{"decimal": str(p * self.k), "changed_at": (TS - timedelta(hours=1)).isoformat()}, {"decimal": "99", "changed_at": (TS + timedelta(minutes=1)).isoformat()}]
        return {"odds": [{"bookmaker": b, "history": h} for b in ("A", "B", "C")] + [{"bookmaker": "Betfair Exchange", "history": [
            {"decimal": "500", "changed_at": (TS - timedelta(hours=1)).isoformat()}]}]}


def _db(tmp_path):
    db = sqlite3.connect(tmp_path / "history.sqlite")
    for s in SCHEMA:
        db.execute(s)
    pricelog.ensure(db)
    for n in range(12):
        reg, typ, hc = ("IRE", "Hurdle", 1) if n == 10 else ("GB", "Flat", 1) if n == 11 else ("GB", "Chase", 1)
        db.execute("INSERT INTO races2 (race_id, date, type, hcap, region) VALUES (?,'2026-12-20',?,?,?)", (f"r{n}", typ, hc, reg))
        for k in range(8):
            db.execute("INSERT INTO cardpx VALUES ('2026-12-20',?,?,?,'Ayr','','night',?,'A',?,3,?)",
                       (f"r{n}", f"h{n}_{k}", f"Horse {n} {k} (IRE)", 4.0 + k, 4.0 + k, TS.strftime("%Y-%m-%d %H:%M")))
            if (n, k) != (0, 0):  # one non-runner
                db.execute("INSERT INTO bspall VALUES ('2026-12-20',?,?,?,'Ayr','',?)", (f"m{n}", k, f"Horse {n} {k}", 5.0 + k))
    db.commit()


def test_same_prices_are_real_and_inflated_ones_are_not(tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "PAUSE", 0)
    monkeypatch.setattr(pr.add_history, "__defaults__", (0,))
    _db(tmp_path)
    api = Api(1.0)
    t = pr.run(str(tmp_path / "history.sqlite"), tmp_path, api)
    assert "80 horses on 1 days saved · 80 with a history" in t and "VERDICT: REAL" in t and "9 whole races, 72 horses" in t
    pr.run(str(tmp_path / "history.sqlite"), tmp_path, api)
    assert api.asked == 80  # kept, not asked twice
    (tmp_path / "odds10.sqlite").unlink()
    t = pr.run(str(tmp_path / "history.sqlite"), tmp_path, Api(1.2))
    assert "VERDICT: NOT THE SAME" in t and "history +20.0% on average" in t
