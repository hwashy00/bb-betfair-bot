import json

from bbbot.history import History, report, runner_rows


def test_backtest_uses_only_previous_runs(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    def race(day, rid, winner_bsp, comments):
        rc = {"race_id": rid, "course": "Kempton", "type": "Flat", "going": "Standard", "dist_f": "6f",
              "runners": [{"horse_id": "A", "position": "1", "bsp": winner_bsp, "comment": comments[0]},
                          {"horse_id": "B", "position": "2", "bsp": "3.0", "comment": comments[1]}]}
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rid, day, json.dumps(rc)))
    race("2026-01-01", "r1", "4.0", ["Made all", "Held up in rear"])
    race("2026-01-08", "r2", "4.0", ["Led until 1f out", "Held up"])
    race("2026-01-15", "r3", "4.0", ["Made all", "Settled at the back"])
    h.db.commit()
    rows = list(runner_rows(h))
    assert [r["style"] for r in rows if r["day"] < "2026-01-15"] == ["?", "?", "?", "?"]  # not enough history yet
    last = [r for r in rows if r["day"] == "2026-01-15"]
    assert {r["style"] for r in last} == {"F", "H"}
    assert "by running style" in report(h, min_n=1)


def test_edge_finder_runs(tmp_path):
    from bbbot.history import edge_finder, stats

    s = stats([{"bsp": 2.0, "won": True}, {"bsp": 2.0, "won": False}])
    assert s["n"] == 2 and abs(s["ae"] - 1.0) < 1e-9 and abs(s["z"]) < 1e-9
    h = History(str(tmp_path / "e.sqlite"))
    assert "not enough history" in edge_finder(h)
