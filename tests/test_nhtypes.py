import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import nhguide, nhtypes as nt, novsp, ownsp
from tests.test_ownsp import _files


def test_types():
    k = nt.kind
    assert k("C", "novices'", "Grade 1") == k("C", "beginners'", "") == "novice chases" and k("H", "novices'", "") == "novice hurdles"
    assert k("H", "maiden", "") == "maiden hurdles" and k("H", "juvenile", "Grade 2") == "juvenile hurdles" and k("H", "mares'", "") == "mares' races"
    assert k("C", "other non-handicap", "Grade 1") == k("H", "mares'", "Listed") == "Graded and Listed (not novices)" and k("H", "other non-handicap", "") == "everything else"


def _world(good, seed=1, races=1400):
    """We know the runners in the `good` types better than the bookies do, and are lost in the rest."""
    r = np.random.default_rng(seed)
    n, ids = races * 8, np.repeat(np.arange(races), 8)
    typ = np.array(nt.TYPES, object)[ids % 7]
    s = r.normal(0, 0.8, n)
    bsp = 1 / ownsp.share(s, ids)
    ours = 1 / ownsp.share(s + r.normal(0, 1, n) * np.where(np.isin(typ, good), 0.2, 0.9), ids)
    fair = 1 / ownsp.share(s + r.normal(0, 0.45, n), ids)
    now = [{"Bet365": f / 1.1, "William Hill": f / 1.12, "Tiny": f / 1.05} for f in fair]
    b = dict(race=ids.astype(str).astype(object), course=np.full(n, "Ayr", object), bsp=bsp, fair=fair, best=fair / 1.05, now=now)
    return b, ours, r.random(n) < 0.2, typ, {"novice chases": 90}


def test_picks_only_what_we_can_price():
    t = nt.report(*_world(["novice chases"]))
    assert "THE PICK: NOVICE CHASES - try it in Ireland" in t and "also met" not in t and "Irish races to try it on: 90" in t and "proves nothing" in t, t
    t = nt.report(*_world(["novice chases", "maiden hurdles"]))
    assert "also met the mark" in t
    assert all("THE PICK: NONE" in nt.report(*_world([], s)) for s in range(5))


def test_whole_run_from_files(tmp_path, monkeypatch):
    f, h = _files(tmp_path)
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    for y in (2025, 2026):
        for k in range(120):
            off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k)
            rid, d, ire = f"r{y}_{k}", off.date().isoformat(), k % 4 == 0
            typ, rt = ("Chase", "novices'") if k % 2 else ("Hurdle", "maiden")
            h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course, rtype, grade) VALUES (?,?,?,?,?,0,'Ayr',?,'')", (rid, d, off.isoformat(), typ, "IRE" if ire else "GB", rt))
            eve = (off - timedelta(days=1, hours=4)).isoformat()
            for j in range(5):
                h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, f"h{j}", j + 1))
                f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won) VALUES (?,?,?,?,'Ayr',?,0,5,5,?,0)",
                          (rid, f"h{j}", d, off.isoformat(), typ[0], j))
                o = [{"bookmaker": n, "history": [{"decimal": "4.5", "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"h{j}", zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()
    (tmp_path / nhguide.MODEL).write_text("{}")
    monkeypatch.setattr(novsp, "apply", lambda _m, d: np.full(len(d["race"]), 3.0))
    t = nt.run(str(tmp_path / "history.sqlite"), tmp_path)
    assert "ALL OF THEM: 180 races, 900 horses · first run over jumps 20%" in t and "NOVICE CHASES: 120 races, 600 horses" in t and "MAIDEN HURDLES: 60 races" in t, t
    assert "Irish races to try it on: 60" in t and "main bookies one at a time: -10.0%" in t and "THE PICK: NONE" in t, t
