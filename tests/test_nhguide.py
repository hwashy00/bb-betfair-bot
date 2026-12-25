import sqlite3

import numpy as np

from bbbot import featuretable, nhguide, novsp, ownlive, ownsp
from tests.test_ownlive import DAY, Api, _card, _db, _races, _row


def _nov(rcs):
    return [rc | {"race_name": "X Handicap Hurdle" if k % 4 == 1 else "Maiden Hurdle" if k % 2 else "Christmas Novices' Hurdle (Grade 2)"} for k, rc in enumerate(rcs)]


def test_figures_are_the_ones_the_test_used(tmp_path, monkeypatch):
    races = _nov(_races())
    for s in "ab":
        (tmp_path / s).mkdir()
        _db(tmp_path / s / "history.sqlite", races if s == "a" else races[:-1])
    a, b = (str(tmp_path / s / "history.sqlite") for s in "ab")
    featuretable.build(sqlite3.connect(a), str(tmp_path / "a" / "features.sqlite"), {}, progress=None, prices=False)
    want = ownsp.table(a, tmp_path / "a", first=DAY, last="2026-12-27", hcap=0)
    want["X"] = np.hstack([want["X"], novsp.extras(a, want, "2026-12-27")])
    got = {}
    monkeypatch.setattr(novsp, "apply", lambda m, d: got.update(m=m, d=d) or np.full(len(d["race"]), 5.0))
    (tmp_path / "b" / nhguide.MODEL).write_text('"novices"')
    p = nhguide.price(b, tmp_path / "b", [_card(races[-1])], DAY)
    assert got["m"] == "novices" and len(p) == 6 and set(p.values()) == {(5.0, 12)}
    assert list(got["d"]["horse"]) == list(want["horse"]) and got["d"]["X"].shape == want["X"].shape == (6, len(novsp.NAMES))
    assert np.allclose(got["d"]["X"], want["X"], equal_nan=True)


def test_guide_shows_only_the_right_races_and_saves_nothing(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    nov, hcap = _nov(_races())[-1], _races()[-1] | {"race_id": "hc"}
    mk = lambda px: [_row(nov, [{b: px for b in ("Bet365", "Coral", "Betfred")}] * 6), _row(hcap, [{}] * 6),  # noqa: E731
                     _card(nov) | {"race_id": "hunt", "race_name": "Hunters' Chase"}, _card(nov) | {"race_id": "ire", "region": "IRE"}]
    monkeypatch.setattr(nhguide, "price", lambda hp, b, rcs, day: {(c["race_id"], r["horse_id"]): (4.0 + k, k) for c in rcs for k, r in enumerate(c["runners"])})
    before = h.db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    t = nhguide.run("", tmp_path, Api(mk(3.0), mk(6.0)), DAY)
    assert "NOT A BET LIST" in t and t.count("we say") == 6 and "Christmas Novices' Hurdle (Grade 2)" in t and "[Grade" not in t and "Hunters" not in t
    assert "Horse 0 (new): we say 4.0 · bookies 6 Bet365 **" in t and "Horse 1: we say 5.0 · bookies 6 Bet365\n" in t
    assert h.db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone() == before
    assert "No GB jumps non-handicaps" in nhguide.run("", tmp_path, Api(mk(3.0)[1:], []), DAY)
    assert [rc["race_id"] for rc in ownlive.wanted(mk(3.0))] == ["hc"]      # rule L still sees handicaps only
