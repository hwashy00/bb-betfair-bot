import json
import sqlite3
import zlib

import numpy as np

from bbbot import backed, featuretable, ownlive, ownsp, patterns, pricelog, tick
from bbbot.courses import group
from tests.test_nhlive import Api, _odds
from tests.test_ownlive import DAY, _card, _db, _races, _row


def _apply(_m, d):
    return 3.0 + np.nan_to_num(d["X"]).sum(axis=1) % 9


def _model(tmp):
    T = patterns.things(np.zeros((1, len(patterns.NAMES))), np.zeros(1, int), np.ones(1), np.zeros((1, 7)), np.zeros(1, int))
    pair = ["quickest on times at similar tracks", "20+ runs over jumps"], ["ran well at this sort of track", "beaten 20+ lengths last time"]
    R = list(patterns.full(T, [(0, 0, 0, *p) for p in pair]))
    n = backed.design({k: np.zeros(1, bool) for k in R}, np.zeros((1, 9)), np.ones(1)).shape[1]
    m = dict(names=R, c=[0.013 * (1 + k % 7) * (-1) ** k for k in range(n)], y0=1.0, mu=[0.0] * n, sd=[1.0] * n, pairs=list(pair))
    (tmp / tick.MODEL).write_text(json.dumps(m))
    return m


def test_the_mixed_price_tonight_is_the_one_the_test_would_have_made(tmp_path, monkeypatch):
    monkeypatch.setattr(ownsp, "apply", _apply)
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    kind = group("Taunton", "Hurdle")
    figs = {f"h{k}": [("2026-11-01", 0.1 * ((k * 5) % 6), kind, False)] for k in range(5)}
    for reg in ("GB", "IRE"):
        A, B = tmp_path / ("a" + reg), tmp_path / ("b" + reg)
        races = [rc | {"region": reg} for rc in _races()]
        for p, rs in ((A, races), (B, races[:-1])):
            p.mkdir()
            _db(p / "history.sqlite", rs)
        a, b = str(A / "history.sqlite"), str(B / "history.sqlite")
        featuretable.build(sqlite3.connect(a), str(A / "features.sqlite"), {}, progress=None, prices=False)
        f = sqlite3.connect(A / "features.sqlite")
        f.execute("UPDATE features SET bsp=7.0")
        f.commit()
        raw = sqlite3.connect(A / "odds10.sqlite")
        raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
        raw.executemany("INSERT INTO raw10 VALUES ('r12',?,?)", [(f"h{k}", zlib.compress(json.dumps(_odds(k)).encode())) for k in range(6)])
        raw.commit()
        m = _model(B)
        t, T, ours = patterns.gather(a, A, reg, (2026,), figs)
        R = patterns.full(T, [(0, 0, 0, *p) for p in m["pairs"]])
        want = dict(zip(t["horse"], backed.guess_sp(m, R, patterns._with_gap(t, ours))))
        card = _card(races[-1])
        for k, r in enumerate(card["runners"]):
            r["odds"] = _odds(k)
        d = ownlive.figures(b, B, [card], DAY, reg)
        got, had = tick.mixed(tick.saved(B), d, ownlive.price(b, B, [card], DAY, reg), [card], Api([card]), figs, DAY)
        assert len(got) == 6 == len(want) and had == 1.0
        for (_r, h), p in got.items():
            assert abs(p - want[h]) < 1e-6
        assert T["quickest on times at similar tracks"].sum() == 1 and len({round(p, 4) for p in got.values()}) == 6


def test_the_tick_is_only_a_mark(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    rc = _races()[-1]
    card = _row(rc, [{b: 5.0 for b in ("Bet365", "Coral", "Betfred")}] * 6)
    api = Api([card])
    monkeypatch.setattr(ownlive, "price", lambda hp, b, rcs, day, region="GB": {(c["race_id"], r["horse_id"]): 3.5 for c in rcs for r in c["runners"]})
    monkeypatch.setattr(ownlive, "quick", lambda _p: {})
    monkeypatch.setattr(ownlive, "figures", lambda *_a: {"race": [], "horse": []})
    sent = []
    t = ownlive.run(h, "", tmp_path, api, DAY, sent.append, preview=True)      # not learnt yet
    assert "6 bets" in t and "✅" not in t and not sent
    _model(tmp_path)
    monkeypatch.setattr(backed, "guess_sp", lambda m, R, b: 1 / 0)
    t = ownlive.run(h, "", tmp_path, api, DAY, sent.append, preview=True)      # broken: same six bets, no ticks
    assert "6 bets" in t and "✅" not in t
    monkeypatch.setattr(backed, "guess_sp", lambda m, R, b: np.array([4.0, 4.0, 5.0, 5.0, 5.0, 5.0]))
    ownlive.run(h, "", tmp_path, api, DAY, sent.append)
    assert "6 bets" in sent[0] and sent[0].count("✅\n") == 2 and "Horse 0 ✅\n" in sent[0]
    assert h.db.execute("SELECT COUNT(*), SUM(bet) FROM ownlive").fetchone() == (6, 6)
    monkeypatch.setattr(backed, "guess_sp", lambda m, R, b: np.full(6, 1.5))
    ownlive.run(h, "", tmp_path, api, DAY, sent.append)                        # a second run can't change the ticks
    assert h.db.execute("SELECT COUNT(*), SUM(tick) FROM owntick").fetchone() == (6, 2)
    pricelog.ensure(h.db)
    h.db.execute("INSERT INTO races (race_id, day, raw) VALUES ('r12',?,?)", (DAY, json.dumps(rc)))
    for k in range(6):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", k, f"Horse {k}", 4.0 if k < 2 else 8.0))
    a, b = tick.score(h, "GB").strip("\n").split("\n")
    assert "agrees SO FAR: 2 of" in a and "+25.0%" in a and "doesn't SO FAR: 4 of" in b and "-37.5%" in b
    assert not tick.score(h, "IRE")


def test_a_race_logged_before_the_ticks_never_gets_them_later(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    card = _row(_races()[-1], [{b: 5.0 for b in ("Bet365", "Coral", "Betfred")}] * 6)
    monkeypatch.setattr(ownlive, "price", lambda hp, b, rcs, day, region="GB": {(c["race_id"], r["horse_id"]): 3.5 for c in rcs for r in c["runners"]})
    monkeypatch.setattr(ownlive, "quick", lambda _p: {})
    monkeypatch.setattr(ownlive, "figures", lambda *_a: {"race": [], "horse": []})
    ownlive.run(h, "", tmp_path, Api([card]), DAY)
    _model(tmp_path)
    ownlive.run(h, "", tmp_path, Api([card]), DAY)
    assert not h.db.execute("SELECT COUNT(*) FROM owntick").fetchone()[0]


def test_learns_once(tmp_path, monkeypatch):
    from tests.test_patterns import PAIR, _world
    monkeypatch.setattr(ownlive, "quick", lambda _p: {})
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 6.0))
    _world(tmp_path, 0.6)
    p = str(tmp_path / "history.sqlite")
    assert "LEARNT" in tick.learn(p, tmp_path) and "stays as it is" in tick.learn(p, tmp_path)
    m = tick.saved(tmp_path)
    assert " + ".join(m["pairs"][0]) == PAIR and len(m["c"]) == len(m["mu"])
