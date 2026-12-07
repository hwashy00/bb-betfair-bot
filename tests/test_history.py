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


def test_pedigree_report(tmp_path):
    from bbbot.history import pedigree_report

    h = History(str(tmp_path / "p.sqlite"))
    for i in range(30):
        rc = {"race_id": f"b{i}", "course": "Punchestown", "type": "NH Flat", "dist_y": "3520",
              "runners": [{"horse_id": f"x{i}", "sire": "Walk In The Park", "position": "1", "bsp": "5.0"},
                          {"horse_id": f"y{i}", "sire": "Mount Nelson", "position": "2", "bsp": "2.0"}]}
        h.db.execute("INSERT INTO races VALUES (?,?,?)", (rc["race_id"], f"2026-0{1 + i // 10}-1{i % 10}",
                                                         json.dumps(rc)))
    h.db.commit()
    out = pedigree_report(h, min_n=25)
    assert "Walk In The Park" in out and out.index("Walk In The Park") < out.index("Mount Nelson")


def test_pedigree_model_scores_good_sire_higher():
    from bbbot.history import PedigreeModel

    rows = []
    for i in range(60):
        rows.append({"sire": "Good Sire", "damsire": "X", "going": "soft/heavy", "bsp": 6.0, "won": i % 3 == 0,
                     "debut": True})
        rows.append({"sire": "Bad Sire", "damsire": "X", "going": "soft/heavy", "bsp": 6.0, "won": False,
                     "debut": True})
    m = PedigreeModel().fit(rows)
    good = m.score("Good Sire", "X", "soft/heavy", True)
    bad = m.score("Bad Sire", "X", "soft/heavy", True)
    unknown = m.score("Never Seen", "?", "good", False)
    assert good > 1.3 and bad < 0.8 and abs(unknown - 1.0) < 1e-9


def test_pedigree_model_test_needs_data(tmp_path):
    from bbbot.history import pedigree_model_test

    assert "not enough" in pedigree_model_test(History(str(tmp_path / "m.sqlite")))


def test_bumpers_text_and_logging(tmp_path):
    from bbbot.history import bumpers_text, log_picks, picks_report

    b = [{"race": "Punchestown 15:40", "going": "Soft",
          "runners": [(1.45, "Debut Star", "No Risk At All", "Presenting", True, "h1"),
                      (0.92, "Plodder", "Vadamos", "Old Vic", False, "h2")]}]
    txt = bumpers_text(b)
    assert "Debut Star" in txt and "Plodder" not in txt and "debut" in txt
    h = History(str(tmp_path / "l.sqlite"))
    assert log_picks(h, b) == 2
    assert "no settled" in picks_report(h)


def test_intraday_bias_runs(tmp_path):
    from bbbot.history import intraday_bias_test

    h = History(str(tmp_path / "b.sqlite"))
    assert "no data" in intraday_bias_test(h)
