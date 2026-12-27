import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import missed, ownlive, ownsp, rules, steam, weightnow as wn
from bbbot.missed import _group
from tests.test_ownsp import _files

K = _group("Taunton", "Hurdle")


def test_todays_weight_moves_the_order():
    figs = {"a": [("2025-01-01", -0.10, K, 150.0)], "b": [("2025-01-01", -0.08, K, 160.0)], "c": [("2025-01-01", 0.5, K, 150.0)], "d": [("2025-05-01", -9.0, K, 150.0)]}
    race, hs = ["r"] * 4, ["a", "b", "c", "d"]
    old, new, swing = wn.places(race, hs, ["Taunton"] * 4, ["2025-05-01"] * 4, np.array([160.0, 150.0, 150.0, 150.0]), figs)
    assert list(old) == [1, 2, 3, 0] and list(new) == [2, 1, 3, 0]            # a was quicker, but gives b 10lb today; d's only time is this race
    assert list(swing[:3]) == [10, -10, 0]
    same = wn.places(race, hs, ["Taunton"] * 4, ["2025-05-01"] * 4, np.full(4, 154.0), figs)
    assert list(same[0]) == list(same[1])
    assert list(old) == list(missed.ranks(race, hs, ["Taunton"] * 4, ["2025-05-01"] * 4, {k: [(*x[:3], False) for x in v] for k, v in figs.items()})["any"])


def _world(tmp, edge):
    """Every horse has one old time. The one that's quickest AFTER today's weight goes off `edge` shorter than its night-before price."""
    f, h = _files(tmp)
    raw = sqlite3.connect(tmp / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r, figs = np.random.default_rng(3), {}
    for reg, crs in (("GB", ["Taunton", "Plumpton", "Fontwell", "Ludlow", "Bangor", "Market Rasen"]), ("IRE", ["Cork", "Killarney", "Wexford", "Listowel"])):
        for y in (2025, 2026):
            for k in range(700):
                off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
                rid, d, eve, c = f"{reg}{y}_{k}", off.date().isoformat(), (off - timedelta(days=1, hours=4)).isoformat(), crs[int(r.integers(0, len(crs)))]
                h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle',?,1,?)", (rid, d, off.isoformat(), reg, c))
                fig, w = r.normal(0, 0.1, 7), r.integers(140, 168, 7).astype(float)
                s, good = r.normal(0, 0.5, 7), np.zeros(7)
                good[np.argmin(fig + rules.LB_SPF * (w - 154))] = edge
                sp, bookie = 1 / ownsp.share(s + good + r.normal(0, 0.15, 7), np.zeros(7, int)), 1 / (ownsp.share(s, np.zeros(7, int)) * 1.12)
                for j in range(7):
                    hid = f"{rid}_{j}"
                    figs[hid] = [((off - timedelta(days=40)).date().isoformat(), float(fig[j]), _group(c, "Hurdle"), 154.0)]
                    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, hid, j + 1))
                    f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, wt) VALUES (?,?,?,?,?,'H',1,?,7,9,0,?)",
                              (rid, hid, d, off.isoformat(), c, float(sp[j]), w[j]))
                    o = [{"bookmaker": n, "history": [{"decimal": str(max(bookie[j], 1.05)), "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                    raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, hid, zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()
    return figs


def test_passes_only_when_todays_weight_matters(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 6.0))
    monkeypatch.setattr(rules, "race_time_flags", lambda *_a, **_k: [])
    for name, edge in (("real", 0.6), ("nothing", 0.0)):
        (tmp_path / name).mkdir()
        figs = _world(tmp_path / name, edge)
        monkeypatch.setattr(wn, "figures", lambda _r, figs=figs: figs)
        p = str(tmp_path / name / "history.sqlite")
        t = wn.run(p, tmp_path / name)
        a, b = t.split("JUDGED:\n")[1].split("\n")[:2]
        assert "GB HANDICAPS 2025" in t and "IRISH HANDICAPS 2025" in t
        if edge:
            assert a.endswith("PASSED IN GB, AND IRELAND AGREES") and b.endswith("PASSED IN GB, AND IRELAND AGREES"), t
        else:
            assert a.endswith("NO") and b.endswith("NO"), t
        assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in wn.run(p, tmp_path / name)
