import sqlite3

from bbbot import usshots


def _data():
    shots = {"h": [{"id": "1", "minute": "10", "result": "Goal", "player_id": "7", "player": "Isak", "xG": "0.4"},
                   {"id": "2", "minute": "30", "result": "SavedShot", "player_id": "7", "player": "Isak", "xG": "0.1"},
                   {"id": "3", "minute": "50", "result": "BlockedShot", "player_id": "8", "player": "Wirtz"}],
             "a": [{"id": "4", "minute": "60", "result": "MissedShots", "player_id": "9", "player": "Tel"},
                   {"id": "5", "minute": "70", "result": "OwnGoal", "player_id": "10", "player": "Gomez"},
                   {"id": "6", "minute": "80", "result": "ShotOnPost", "player_id": "9", "player": "Tel"}]}
    rost = {"h": {"a": {"player_id": "7", "player": "Isak", "time": "90", "shots": "2", "goals": "1", "xG": "0.5",
                        "key_passes": "1", "position": "FW", "team_id": "87"},
                  "b": {"player_id": "8", "player": "Wirtz", "time": "75", "shots": "1", "goals": "0", "xG": "0.05",
                        "key_passes": "3", "position": "AMC", "team_id": "87"}},
            "a": {"c": {"player_id": "9", "player": "Tel", "time": "90", "shots": "2", "goals": "0", "xG": "0.2",
                        "key_passes": "0", "position": "FW", "team_id": "82"}}}
    return {"shots": shots, "rosters": rost}


def test_sot_and_game_state():
    # final 2-0: own goal at 70' must count for HOME (listed under away side) - the flip check finds it
    srows, prows = usshots.rows_for("m1", _data(), 2, 0)
    before = {r[0]: (r[10], r[11]) for r in srows}
    assert before["1"] == (0, 0) and before["2"] == (1, 0) and before["6"] == (2, 0)
    sot = {r[1]: r[8] for r in prows}
    assert sot == {"7": 2, "8": 0, "9": 0}  # goal + saved = 2; blocked, missed, post = 0
    mins = {r[1]: r[6] for r in prows}
    assert mins["8"] == 75


def test_store_and_coverage():
    db = sqlite3.connect(":memory:")
    usshots.ensure(db)
    srows, prows = usshots.rows_for("m1", _data(), 2, 0)
    db.execute("INSERT INTO us_match VALUES ('m1','EPL','2627','2026-12-19','Liverpool','Tottenham',2,0,1.2,0.6)")
    db.executemany("INSERT INTO us_shot VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", srows)
    db.executemany("INSERT INTO us_player VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", prows)
    out = usshots.coverage(db)
    assert "2627: 1 matches · 6 shots · 3 player rows · 2 on target" in out
