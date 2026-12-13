import json


def test_replay_compares_live_and_backtest(tmp_path, monkeypatch):
    from bbbot import replay, values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    h.db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT)")
    h.db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT)")
    h.db.execute("INSERT INTO races2 VALUES ('R1', '2026-12-13')")
    for nm in ("Alba Crus", "Other One"):
        h.db.execute("INSERT INTO runs VALUES ('R1', ?)", (nm,))
    values.log(h, [{"race_id": "c1", "horse_id": "a", "horse": "Alba Crus", "race": "Southwell 13:59", "ours": 0.12,
                    "price": 11.0, "bookie": "PP", "contrib": [(0.3, "won LTO = yes")]}], "2026-12-13")
    replay.log_tokens(h.db, [{"horse_id": "a", "horse": "Alba Crus", "contrib": [(0.3, "won LTO = yes"), (0.2, "x = 1")]}],
                      "2026-12-13")
    rows = [{"horse": "Alba Crus", "horse_id": "a", "pos": 1}, {"horse": "Other One", "horse_id": "b", "pos": 2}]
    monkeypatch.setattr(replay, "_race_rows", lambda db, rid: rows)
    monkeypatch.setattr(replay, "_backtest_tokens",
                        lambda db, r: {"won LTO = yes"} if r["horse"] == "Alba Crus" else set())
    model = {"tokens": ["won LTO = yes", "x = 1"], "w": [0.5, 0.4], "blend": [0.0, 0.5, 0.5], "fitted": "2026-12-13"}
    model["idx"] = {t: i for i, t in enumerate(model["tokens"])}
    out = replay.run(h, model)
    assert "2026-12-13: 1 of 1 picks matched" in out and "Alba Crus" in out and "🏆" in out
    assert "live only" in out and "x = 1" in out
    assert json.loads(h.db.execute("SELECT tokens FROM valuetokens").fetchone()[0]) == ["won LTO = yes", "x = 1"]
