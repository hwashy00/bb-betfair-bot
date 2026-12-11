import json

from bbbot.bfhist import LATE, parse_late


def _msg(pt, mc):
    return json.dumps({"pt": pt, "mc": [mc]})


def test_parse_late_uses_actual_off_and_last_price():
    sched_ms = 1_700_000_000_000  # scheduled off
    defn = {"marketType": "WIN", "venue": "Kelso", "marketTime": "2023-11-14T22:13:20.000Z", "inPlay": False,
            "runners": [{"id": 1, "name": "Alpha", "status": "ACTIVE"}, {"id": 2, "name": "Beta", "status": "ACTIVE"}]}
    lines = [_msg(sched_ms - 30 * 60000, {"id": "1.1", "marketDefinition": defn})]
    # Alpha steams 10.0 -> 6.0 in the last 6 minutes; race goes off 3 minutes late
    for m, p in ((12, 10.0), (6, 9.0), (4, 8.0), (2, 7.0), (0.5, 6.0)):
        lines.append(_msg(sched_ms + 3 * 60000 - int(m * 60000), {"id": "1.1", "rc": [{"id": 1, "ltp": p}]}))
    inplay = {**defn, "inPlay": True}
    lines.append(_msg(sched_ms + 3 * 60000, {"id": "1.1", "marketDefinition": inplay}))
    lines.append(_msg(sched_ms + 4 * 60000, {"id": "1.1", "rc": [{"id": 1, "ltp": 1.5}]}))  # in-running: ignored
    final = {**inplay, "runners": [{"id": 1, "name": "Alpha", "status": "WINNER", "bsp": 6.2},
                                   {"id": 2, "name": "Beta", "status": "LOSER", "bsp": 2.1}]}
    lines.append(_msg(sched_ms + 10 * 60000, {"id": "1.1", "marketDefinition": final}))
    rows = parse_late(lines)
    a = next(r for r in rows if r[4] == "Alpha")
    assert a[5] == 6.2 and a[6] == 1 and a[7] == 3.0
    snap = dict(zip([f"p{m}" for m in LATE] + ["plast"], a[8::2]))
    assert snap["p10"] == 10.0 and snap["p5"] == 9.0 and snap["p4"] == 8.0 and snap["p2"] == 7.0
    assert snap["plast"] == 6.0


def test_late_row_width_matches_table():
    import sqlite3
    from bbbot import bfhist
    db = sqlite3.connect(":memory:")
    bfhist._ensure_late(db)
    ncols = len(db.execute("PRAGMA table_info(bflate)").fetchall())
    assert ncols == 10 + 2 * len(bfhist.LATE)
    src = open(bfhist.__file__).read()
    assert "ncols = 10 + 2 * len(LATE)" in src


def test_non_runner_kept_with_flag():
    import sqlite3
    from bbbot import bfhist
    defn = {"marketType": "WIN", "venue": "Kelso", "marketTime": "2023-11-14T22:13:20.000Z", "inPlay": False,
            "runners": [{"id": 1, "name": "Alpha", "status": "WINNER", "bsp": 3.0},
                        {"id": 9, "name": "Gone", "status": "REMOVED"}]}
    rows = parse_late([_msg(1_700_000_000_000, {"id": "1.1", "marketDefinition": defn})])
    nr = next(r for r in rows if r[4] == "Gone")
    assert nr[6] == -1 and nr[5] is None
    db = sqlite3.connect(":memory:")
    bfhist._ensure_late(db)
    db.executemany(f"INSERT INTO bflate VALUES ({','.join('?' * (10 + 2 * len(LATE)))})", rows)
    assert db.execute("SELECT COUNT(*) FROM bflate WHERE won = -1").fetchone()[0] == 1
