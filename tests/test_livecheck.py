import json
import sqlite3
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from bbbot import livecheck as lc, ownlive, ownsp, pricelog
from bbbot.factors import _add_race
from tests.test_ownlive import DAY, _card, _db, _races

LIST = datetime(2026, 12, 25, 17, 50, tzinfo=timezone.utc)


def _many(n=10):
    """13 races for each of n groups of horses; the last of each is on DAY."""
    out = []
    for g in range(n):
        for rc in _races():
            rc = json.loads(json.dumps(rc))
            rc["race_id"] = f"g{g}{rc['race_id']}"
            for r in rc["runners"]:
                r["horse_id"], r["horse"] = f"g{g}{r['horse_id']}", f"Horse {g} {r['horse'][-1]}"
            out.append(rc)
    return out


class Api:
    """Price histories: `mult` x the live price until 5pm, and a big price that only turns up in the morning."""
    def __init__(self, px, mult=1.0):
        self.px, self.mult, self.asked = px, mult, 0

    def _get(self, path, **_k):
        self.asked += 1
        rid, hid = path.split("/")[-2:]
        p = self.px[(rid, hid)]
        return {"odds": [{"bookmaker": b, "history": [{"decimal": str(p * self.mult), "changed_at": (LIST - timedelta(hours=1)).isoformat()},
                                                      {"decimal": "99", "changed_at": (LIST + timedelta(hours=15)).isoformat()}]} for b in ("Bet365", "Coral", "Tiny Bets")]}


@pytest.mark.parametrize("indexed", [True, False])
def test_live_and_test_agree_unless_something_is_wrong(tmp_path, monkeypatch, indexed):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    col = len(ownsp.BASE) + 1 + ownsp.MORE.index("best of last 6 RPRs v mark")
    monkeypatch.setattr(ownsp, "apply", lambda m, d: 8.0 + np.nan_to_num(d["X"][:, col].astype(float)) / 20 + np.nan_to_num(d["X"][:, col + 1].astype(float)))
    races = _many()
    today, old = [r for r in races if r["date"] == DAY], [r for r in races if r["date"] != DAY]
    h = _db(tmp_path / "history.sqlite", old)
    p = str(tmp_path / "history.sqlite")
    ours = ownlive.price(p, tmp_path, [_card(rc) for rc in today], DAY)
    assert len(ours) == 60 and len(set(ours.values())) > 20
    pricelog.ensure(h.db)
    h.db.execute(ownlive.TABLE)
    px = {k: round(v * (1.5 if i % 3 == 0 else 0.9), 1) for i, (k, v) in enumerate(ours.items())}
    names = {(rc["race_id"], r["horse_id"]): r["horse"] for rc in today for r in rc["runners"]}
    for n, (k, o) in enumerate(ours.items()):
        h.db.execute("INSERT INTO ownlive VALUES (?,?,?,?,'Taunton','13:40',?,?,'Coral',?,?,?)", (DAY, *k, names[k], o, px[k], json.dumps({"Bet365": px[k], "Coral": px[k]}), int(px[k] >= 1.25 * o), LIST.strftime("%Y-%m-%d %H:%M")))
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", n, names[k], 10.0))
    today[-1]["runners"].pop()                                                    # one race lost a runner: left out
    for rc in races:
        h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", (rc["race_id"], rc["date"], json.dumps(rc)))
        if indexed and rc["date"] == DAY:
            _add_race(h.db, rc, 1)
    h.db.commit()
    a = Api(px)
    t = lc.run(h, p, tmp_path, a, season=False)
    assert "9 races where every horse ran, 54 horses" in t and "our price: MATCHES · the bookies' prices: MATCH" in t and a.asked == 54, t
    assert "LIVE, as logged: 18 " in t and "THE TEST'S WAY (its price, 6pm history): 18 " in t and "18 horses are on both lists" in t and "nan" not in t
    lc.run(h, p, tmp_path, a, season=False)
    assert a.asked == 54                                                          # the histories are kept
    (tmp_path / "livecheck.sqlite").unlink()
    h.db.execute("UPDATE ownlive SET ours = ours * 1.2")
    t = lc.run(h, p, tmp_path, Api(px, 1.1), season=False)
    assert "our price: DOES NOT MATCH · the bookies' prices: DO NOT MATCH" in t
    s = dict(day=np.array([f"2025-12-{1 + k // 10:02d}" for k in range(300)], object), race=np.array([f"r{k // 5}" for k in range(300)], object), ours=np.full(300, 8.0), best=np.full(300, 12.0),
             took=np.where(np.arange(300) % 3 == 0, 12.0, 0.0), sp=np.full(300, 10.0))
    rows, res = lc.logged(h)
    lc.priced(p, tmp_path, rows, res)
    lc.histories(rows, str(tmp_path / "livecheck.sqlite"), Api(px))
    u = lc.report(rows, lc.complete(h.db), s)
    assert "18 bets in a row, wherever you start: worth" in u and "26 to 29 December 2025: 13 · worth +20.0%" in u and "nan" not in u, u
    print(u)
    assert not h.db.execute("SELECT COUNT(*) FROM ownlive WHERE ours IS NULL").fetchone()[0]


def test_nothing_run_yet(tmp_path):
    assert "No logged races" in lc.run(_db(tmp_path / "history.sqlite", []), "", tmp_path, None)


def test_the_season_to_compare_with(tmp_path, monkeypatch):
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: d["X"][:, ownsp.BASE.index("age")].astype(float) / 1.0)
    _world(tmp_path, 10.0)
    s = lc.season_bets(str(tmp_path / "history.sqlite"), tmp_path)
    assert len(s["race"]) > 1000 and set(s["took"]) == {0.0, 13.0} and all(d.startswith("2025") for d in s["day"])      # 2026 is never read
    assert "worth" in lc._line("x", s["took"], s["sp"], s["race"])
