import json
from datetime import datetime, timedelta, timezone

from bbbot import laidmark as lm, ownlive, pricelog
from tests.test_oldmark import DAY, _race
from tests.test_ownlive import _db


class Api:
    """Betfair's price for each horse an hour before the list was logged, and a silly one in the morning."""
    def __init__(self, ex):
        self.ex, self.asked = ex, []

    def _get(self, path, **_k):
        hid = path.split("/")[-1]
        self.asked.append(hid)
        now = datetime.now(timezone.utc)
        if self.ex[hid] == "down":
            return {"odds": []}
        h = [{"decimal": str(self.ex[hid]), "changed_at": (now - timedelta(hours=1)).isoformat()}] if self.ex[hid] else []
        return {"odds": [{"bookmaker": "Betfair Exchange", "history": h + [{"decimal": "99", "changed_at": (now + timedelta(hours=15)).isoformat()}]},
                         {"bookmaker": "Betfair Sportsbook", "history": [{"decimal": "50", "changed_at": (now - timedelta(hours=1)).isoformat()}]}]}


def test_marks_what_somebody_is_laying(tmp_path):
    h = _db(tmp_path / "history.sqlite", [])
    row = dict(day=DAY, race="t", course="Taunton", off="13:40", ours=8.0, best=12.0, bookie="Coral", main={"Coral": 12.0}, whole=True)
    ownlive.log(h.db, [row | {"hid": x, "horse": f"Horse {x}", "bet": x != "nobet"} for x in ("big", "just", "small", "none", "down", "nobet")], "GB")
    before = h.db.execute("SELECT * FROM ownlive").fetchall()
    api = Api({"big": 12.5, "just": 10.1, "small": 8.4, "none": None, "down": "down", "nobet": 30})
    assert lm.mark(h.db, api, 0) == 4 and "nobet" not in api.asked
    assert dict(h.db.execute("SELECT horse_id, red FROM ownlaid")) == {"big": 1, "just": 0, "small": 0, "none": None}      # 10.1 pays 9.9 after commission: under 10.0
    api.asked.clear()
    api.ex["down"] = 20.0
    assert lm.mark(h.db, api, 0) == 1 and api.asked == ["down"]                                       # only the one that couldn't be fetched
    t = ownlive.tonight(h.db, DAY)
    assert "Horse big ⭐ ⚠️\n" in t and "Horse down ⭐ ⚠️\n" in t and "Horse just ⭐\n" in t and "Horse small ⭐\n" in t and "Horse none ⭐\n" in t  # Harry 29 Dec: a ⚠️ is a mark, they all go in
    assert "5 bets from" in t and "left out" not in t and "The other" not in t and "here are" not in t and "⚠️ = Betfair is too big as well" in t and t.count("we say") == 5
    assert ownlive.tonight(h.db, DAY, 2).count("we say") == 2 and "here are the 2" in ownlive.tonight(h.db, DAY, 2)
    assert h.db.execute("SELECT * FROM ownlive").fetchall() == before
    pricelog.ensure(h.db)
    names = ("big", "just", "small", "none", "down", "nobet")
    h.db.execute("INSERT INTO races (race_id, day, raw) VALUES ('t',?,?)", (DAY, json.dumps(_race("t", DAY, [(x, n + 1, n, 100, 100) for n, x in enumerate(names)]))))
    for n, x in enumerate(names):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", n, f"Horse {x}", 16.0 if x in ("big", "down") else 8.0))
    s = lm.score(h).split("\n")
    assert "(2 of 100): 2 bets" in s[0] and "worth -25.0%" in s[0] and "clear, only the bookies are: 2 bets" in s[1] and "worth +50.0%" in s[1]
    assert "Horse big ⭐ ⚠️: took 12" in ownlive.daysheet(h, DAY) and "Horse just ⭐: took 12" in ownlive.daysheet(h, DAY)


def test_nothing_marked_yet(tmp_path):
    h = _db(tmp_path / "history.sqlite", [])
    assert lm.score(h) == "" and lm.marked(h.db) == {} and lm.mark(h.db, None) == 0
