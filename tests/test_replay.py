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


def test_core_split_groups_live_and_bot(tmp_path, monkeypatch):
    from bbbot import bspbot, replay, values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    h.db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT)")
    h.db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT)")
    h.db.execute("INSERT INTO races2 VALUES ('R1', '2026-12-13')")
    for nm in ("Alba Crus", "Other One", "Puller"):
        h.db.execute("INSERT INTO runs VALUES ('R1', ?)", (nm,))
    values.log(h, [{"race_id": "c1", "horse_id": "a", "horse": "Alba Crus", "race": "S 13:59", "ours": 0.12,
                    "price": 11.0, "bookie": "PP"},
                   {"race_id": "c1", "horse_id": "b", "horse": "Other One", "race": "S 13:59", "ours": 0.12,
                    "price": 8.0, "bookie": "PP"},
                   {"race_id": "c1", "horse_id": "c", "horse": "Puller", "race": "S 13:59", "ours": 0.12,
                    "price": 6.0, "bookie": "PP"}], "2026-12-13")
    bspbot.ensure(h.db)
    h.db.execute("INSERT INTO bsppaper (day, horse_id, horse, decision, bsp) VALUES ('2026-12-13','a','Alba Crus','bet',12.0)")
    h.db.commit()
    rows = [{"horse": "Alba Crus", "pos": 1, "nf": 0}, {"horse": "Other One", "pos": 4, "nf": 0},
            {"horse": "Puller", "pos": None, "nf": 1}]
    monkeypatch.setattr(replay, "_race_rows", lambda db, rid: rows)
    monkeypatch.setattr(replay, "_backtest_tokens", lambda db, r: (
        {replay.CORE_TOK, "mark vs last win = -0/+3"} if r["horse"] == "Alba Crus" else {"mark vs last win = 7+ below"}))
    out = replay.core_split(h)
    live, bot = out.split("Paper bot")
    import re
    flat = re.sub(r" +", " ", live)
    assert "🎯 on mark to +3lb 1 bets · 1 won · +10.0pt" in flat
    assert "not 🎯 2 bets · 0 won · -2.0pt" in flat  # the pulled-up horse counts as a loser
    assert "+10.8pt" in bot
