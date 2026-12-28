import json
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import ownlive, ownsp, pricelog, why
from tests.test_ownlive import DAY, _card, _db, _races
from tests.test_ownsp import _world


def _model():
    d, _r = _world(1, 600)
    return ownsp.fit(d, 40), d


def test_the_reasons_add_up_to_the_score_and_name_the_right_thing():
    import lightgbm as lgb
    m, d = _model()
    col = ownsp.BASE.index("rating")
    i = int(np.nanargmax(d["X"][:, col] - d["X"][:, len(ownsp.BASE) + 1]))      # the horse the made-up world likes most: high 'rating', low 'last SP'
    rows = why.explain(m, d, i)
    ix = np.flatnonzero(d["ids"] == d["ids"][i])
    s = lgb.Booster(model_str=m["trees"]).predict(ownsp.against_race(d["X"], d["ids"])[ix])
    assert abs(sum(r[1] for r in rows) - (s[list(ix).index(i)] - s.mean())) < 1e-6
    assert {rows[0][0], rows[1][0]} == {"its mark", "its SP last time"} and rows[0][1] > 0 and rows[1][1] > 0
    assert rows[0][3] == rows[0][3] and why._show("last SP", np.log(8.0)) == "8.0" and why._show("pos1", 99.0) == "didn't finish" and why._show("rating", np.nan) == "none"


def _logged(tmp_path, monkeypatch, run=True):
    m, _d = _model()
    monkeypatch.setattr(ownlive, "model", lambda *_a: m)
    races = _races()
    h = _db(tmp_path / "history.sqlite", races[:-1])
    p = str(tmp_path / "history.sqlite")
    ours = ownlive.price(p, tmp_path, [_card(races[-1])], DAY)
    row = dict(day=DAY, race=races[-1]["race_id"], course="Taunton", off="13:40", best=9.0, bookie="Coral", main={"Coral": 9.0, "Bet365": 8.0}, bet=False, whole=True)
    ownlive.log(h.db, [row | {"hid": hid, "horse": f"Horse {hid[1:]}", "ours": o, "bet": hid == "h2"} for (_r, hid), o in ours.items()], "GB")
    pricelog.ensure(h.db)
    if run:
        h.db.execute("INSERT INTO races (race_id, day, raw) VALUES (?,?,?)", (races[-1]["race_id"], DAY, json.dumps(races[-1])))
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", 1, "Horse 2", 14.2))
    h.db.commit()
    return h, p, ours, races


def test_a_race_that_has_been_run_is_rebuilt_to_the_same_price(tmp_path, monkeypatch):
    h, p, ours, races = _logged(tmp_path, monkeypatch)
    before = h.db.execute("SELECT * FROM ownlive").fetchall()
    t = why.run(h, p, tmp_path, lambda: 1 / 0, "horse 2")                 # the cards are never asked for
    mine = ours[(races[-1]["race_id"], "h2")]
    assert f"We said {mine:.1f} when the list went out. Rebuilt now: {mine:.1f}" in t and "different" not in t, t
    assert f"> Horse 2: {mine:.1f} · 9 · 14.2" in t and "· OUR BET" in t and "6 runners" in t and "each would be 6.0" in t
    assert "MADE OUR PRICE SHORTER\n" in t and "MADE OUR PRICE LONGER\n  1. its mark: 10" in t and "nan" not in t
    assert h.db.execute("SELECT * FROM ownlive").fetchall() == before
    assert "No horse called 'Nobody'" in why.run(h, p, tmp_path, None, "Nobody") and "Give a horse" in why.run(h, p, tmp_path, None, "")
    assert why.run(h, p, tmp_path, None, "Horse 2, Horse 4").count("WHY · ") == 2 and "No horse" in why.run(h, p, tmp_path, None, "Horse 2", "2026-01-01")


def test_a_race_still_to_come_uses_the_cards_and_the_command_runs(tmp_path, monkeypatch, capsys):
    h, p, ours, races = _logged(tmp_path, monkeypatch, run=False)
    monkeypatch.setattr(ownlive, "cards", lambda _api, _day: [_card(races[-1])])
    from bbbot import __main__ as m
    monkeypatch.setattr(sys, "argv", ["bbbot", "ownlive", "--why", "--horse=Horse 3"])
    m.cmd_ownlive(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), racingapi_user="", racingapi_pass="", telegram_token="", telegram_chat_id=""))
    t = capsys.readouterr().out
    mine = ours[(races[-1]["race_id"], "h3")]
    assert f"Rebuilt now: {mine:.1f}" in t and "finished" not in t and t.rstrip().endswith("FINISHED"), t
