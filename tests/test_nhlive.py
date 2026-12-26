import json
import sqlite3
import zlib

import numpy as np

from bbbot import backed, featuretable, nhguide, nhlive, novsp, ownlive, pricelog
from tests.test_ownlive import DAY, _card, _db, _races, _row

NAMES3 = ("Bet365", "Coral", "Tiny Bets")
EVE, EARLY = "2026-12-25T17:00:00+00:00", "2026-12-25T09:00:00+00:00"


def _nov(rcs, **more):
    out = [rc | {"race_name": "Maiden Hurdle" if k % 2 else "Novices' Hurdle"} | more for k, rc in enumerate(rcs)]
    for rc in out:
        for r in rc["runners"]:
            r |= {"sire": f"Sire {int(r['horse_id'][1:]) % 2}", "dam": "D", "damsire": "S", "bsp": "7.0", "time": f"4:{10 + int(r['position'])}.00"}
        rc["dist_f"] = f"{rc['dist_y'] / 220:g}f"
    return out


def _odds(k):
    return [{"bookmaker": b, "decimal": str(2.5 + k + j / 2), "history": [{"decimal": str(3.5 + k), "changed_at": EARLY}, {"decimal": str(2.5 + k + j / 2), "changed_at": EVE}]}
            for j, b in enumerate(NAMES3)]


class Api:
    def __init__(self, cards, odds=None):
        self.cards, self.odds, self.asked = cards, odds or {}, []

    def _get(self, path, **_kw):
        if path.startswith("/v1/odds"):
            self.asked.append(path)
            return {"odds": self.odds.get(path.rsplit("/", 1)[1], [])}
        return {"racecards": self.cards}


def _apply(_m, d):
    return 3.0 + np.nan_to_num(d["X"]).sum(axis=1) % 9      # any difference in the figures shows up in the price


def _model(tmp):
    R = backed.reasons(np.zeros((1, len(novsp.NAMES))), np.zeros(1, int), np.ones(1), np.zeros((1, 7)), np.ones(1)) | dict.fromkeys(backed.NEW)
    n = len(R) + 9
    m = dict(names=list(R), c=[0.013 * (1 + k % 7) * (-1) ** k for k in range(n)], y0=1.0, mu=[0.0] * n, sd=[1.0] * n, cut=[-0.001, 0.001])
    (tmp / nhlive.MODEL).write_text(json.dumps(m))
    (tmp / nhguide.MODEL).write_text("{}")
    return m


def test_tonights_guess_is_the_one_the_test_would_have_made(tmp_path, monkeypatch):
    monkeypatch.setattr(novsp, "apply", _apply)
    saw, four, bg = [], backed.four, backed.background
    monkeypatch.setattr(backed, "four", lambda X, rank, sire, cut: saw.append((rank, sire)) or four(X, rank, sire, cut))
    kinds = {c: backed.missed._group(c, "Hurdle") for c in ("Taunton",)}
    times = {f"h{k}": [("2026-11-01", 0.1 * ((k * 5) % 6), kinds["Taunton"], False)] for k in range(5)} | {"h5": [(DAY, -9.0, kinds["Taunton"], False)]}
    monkeypatch.setattr(backed, "background", lambda *x: (times, bg(*x)[1]))
    for reg in ("GB", "IRE"):
        races = _nov(_races(), region=reg)
        for s in "ab":
            (tmp_path / (s + reg)).mkdir()
            _db(tmp_path / (s + reg) / "history.sqlite", races if s == "a" else races[:-1])
            db = sqlite3.connect(tmp_path / (s + reg) / "history.sqlite")
            db.executemany("INSERT OR REPLACE INTO races (race_id, day, raw) VALUES (?,?,?)", [(r["race_id"], r["date"], json.dumps(r)) for r in (races if s == "a" else races[:-1])])
            db.execute("CREATE TABLE IF NOT EXISTS careers (horse_id TEXT PRIMARY KEY, day TEXT, n INTEGER, raw BLOB)")
            db.commit()
            db.close()
        A, B = tmp_path / ("a" + reg), tmp_path / ("b" + reg)
        a, b = str(A / "history.sqlite"), str(B / "history.sqlite")
        featuretable.build(sqlite3.connect(a), str(A / "features.sqlite"), {}, progress=None, prices=False)
        f = sqlite3.connect(A / "features.sqlite")
        f.execute("UPDATE features SET bsp=7.0")
        f.commit()
        raw = sqlite3.connect(A / "odds10.sqlite")
        raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
        raw.executemany("INSERT INTO raw10 VALUES ('r12',?,?)", [(f"h{k}", zlib.compress(json.dumps(_odds(k)).encode())) for k in range(6)])
        raw.commit()
        m = _model(A)
        _model(B)
        figs, ped = backed.background(a, A)
        assert len(ped) == 6
        t, R, _typ, _c = backed.gather(a, A, reg, (2026,), figs, ped, tuple(m["cut"]))
        want = dict(zip(t["horse"], backed.guess_sp(m, R, t)))
        card = _card(races[-1])
        for k, r in enumerate(card["runners"]):
            r["odds"] = _odds(k)
        rows, why, had = nhlive.guess(b, B, Api([card]), {reg: [card]}, DAY)
        assert len(rows) == 6 and not why and had == 1.0
        for r in rows:
            i = list(t["horse"]).index(r["hid"])
            assert r["why"] == [k for k in R if R[k][i]], reg
            assert abs(r["ours"] - want[r["hid"]]) < 1e-6 and r["best"] == t["best"][i]
        assert len({tuple(r["why"]) for r in rows}) > 2 and any(backed.NEW[2] in r["why"] for r in rows)
        test, live = ({h: (int(q), float(z)) for h, q, z in zip(o, *g)} for o, g in ((t["horse"], saw[-2]), ([r["hid"] for r in rows], saw[-1])))
        assert test == live and len({z for _q, z in live.values()}) > 1 and live["h5"][0] == 0      # its only quick time is the race itself


def test_logs_quietly_and_keeps_score(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    rc = _nov(_races())[-1]
    card = _row(rc, [dict(zip(NAMES3, p)) for p in ((10.0, 11.0, 12.0), (5, 5, 5), (6, 6, 9.0), (5, 5, 5), (6, 6, 30.0), (3, 3, 3))])
    ire = json.loads(json.dumps(card)) | {"race_id": "ire", "region": "IRE", "course": "Naas"}
    hcap = json.loads(json.dumps(card)) | {"race_id": "hc", "race_name": "Handicap Hurdle"}
    thin = json.loads(json.dumps(card)) | {"race_id": "thin"}
    thin["runners"][0]["odds"] = []
    _model(tmp_path)
    monkeypatch.setattr(backed, "background", lambda *_a: ({}, {}))
    monkeypatch.setattr(nhguide, "figures", lambda *_a: {"race": [], "horse": []})
    monkeypatch.setattr(backed, "guess_sp", lambda m, R, b: np.full(len(b["race"]), 8.0))
    api = Api([card, ire, hcap, thin], {f"h{k}": _odds(k) for k in range(3)})
    t = nhlive.run(h, "", tmp_path, api, DAY, preview=True, full=True)
    assert t.count("Horse 1: 8.0") == 2 and "Horse 0: 8.0 · 12 Tiny Bets  <- PAPER BET" in t and "13:40 Naas - Novices' Hurdle" in t
    assert t.startswith("PREVIEW") and "4 bets from 2 races" in t and "not every horse priced by 3+ bookies 1" in t and "Tiny Bets 12" in t and "⚠️" not in t
    assert "first prices found for 50%" in t and len(api.asked) == 12                       # the fully priced races only
    assert not h.db.execute("SELECT COUNT(*) FROM nhlive").fetchone()[0]
    nhlive.run(h, "", tmp_path, api, DAY)
    nhlive.run(h, "", tmp_path, api, DAY)
    assert h.db.execute("SELECT COUNT(*), SUM(bet), COUNT(DISTINCT race_id) FROM nhlive").fetchone() == (12, 4, 2)
    assert not h.db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('ownlive','ownlive_ire')").fetchone()[0]
    pricelog.ensure(h.db)
    h.db.execute("INSERT INTO races (race_id, day, raw) VALUES ('r12',?,?)", (DAY, json.dumps(rc)))
    for k, sp in ((0, 10.0), (2, 9.0)):
        h.db.execute("INSERT INTO bspall VALUES (?,?,?,?,'Taunton','',?)", (DAY, "m", k, f"Horse {k}", sp))
    s = nhlive.score(h).split("\n")
    assert "of 100 bets · worth +10.0% against SP" in s[0]
    assert "main bookies only" in s[1] and "worth +10.0%" in s[1] and "last racing day logged: 2026-12-26" in s[2]
    assert nhlive.at_main({"Tiny Bets": 30.0, "Coral": 8.7}, 8.0) is None and nhlive.at_main({"Bet365": 9.0, "BoyleSports": 9.5}, 8.0) == 9.5


def test_the_command_never_builds_a_telegram_sender():
    src = open("bbbot/__main__.py").read()
    part = src[src.index('if "--nhlog" in sys.argv:  # Harry'):]
    assert part.index("return") < part.index("Notifier(") and "send" not in open("bbbot/nhlive.py").read().split('"""', 2)[2].replace("never sent", "")


def test_one_track_with_the_ground_changed_is_never_logged(tmp_path, monkeypatch):
    h = _db(tmp_path / "history.sqlite", [])
    card = _row(_nov(_races())[-1], [dict(zip(NAMES3, p)) for p in ((10.0, 11.0, 12.0), (5, 5, 5), (6, 6, 9.0), (5, 5, 5), (6, 6, 30.0), (3, 3, 3))])
    other = json.loads(json.dumps(card)) | {"race_id": "oth", "course": "Ayr"}
    _model(tmp_path)
    monkeypatch.setattr(backed, "background", lambda *_a: ({}, {}))
    seen = []
    monkeypatch.setattr(nhguide, "figures", lambda _h, _b, rcs, *_a: seen.extend((c["course"], c["going"]) for c in rcs) or {"race": [], "horse": []})
    monkeypatch.setattr(backed, "guess_sp", lambda m, R, b: np.full(len(b["race"]), 8.0))

    class Pages(Api):
        def _get(self, path, **k):
            return {"racecards": ([other] * 100 + [card])[k["skip"]:k["skip"] + 100]} if "racecards" in path else super()._get(path, **k)      # the race is on page two
    t = nhlive.run(h, "", tmp_path, Pages([]), DAY, full=True, course="Taunton", going="Soft")
    assert seen == [("Taunton", "Soft")] and "as if the ground is SOFT" in t and t.startswith("PREVIEW") and "Ayr" not in t and "Horse 1: 8.0" in t
    assert not h.db.execute("SELECT COUNT(*) FROM nhlive").fetchone()[0]
