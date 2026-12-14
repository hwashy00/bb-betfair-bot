import numpy as np

from bbbot import valuetest as vt


def test_conditional_logit_recovers_planted_factor():
    rng = np.random.default_rng(0)
    races, size, T = 3000, 8, 4
    n = races * size
    X = (rng.random((n, T)) < 0.3).astype(float)
    true = np.array([0.9, 0.0, -0.6, 0.0])
    s = X @ true
    race_start = np.arange(0, n, size)
    p = vt._softmax_by_race(s, race_start)
    y = np.zeros(n)
    for r in range(races):
        y[r * size + rng.choice(size, p=p[r * size:(r + 1) * size])] = 1
    rows, cols = np.nonzero(X)
    w = vt.fit_form(rows, cols, n, T, y, race_start, ridge=1.0)
    assert abs(w[0] - 0.9) < 0.2 and abs(w[2] + 0.6) < 0.2 and abs(w[1]) < 0.2


def test_design_rows_and_market_tokens_left_out():
    d = vt.RunData()
    d.add_run({"a": 1, "CORE × price": "BSP <5", "BSP vs best bookie price": "x"}, 4.0, True, "2025-05-01", "r1", "h1", 4.5)
    d.add_run({"a": 0, "b": 2}, 3.0, False, "2025-05-01", "r1", "h2", 3.0)
    assert not any("price" in n or "BSP" in n for n in d.names)
    flat, offs, *_ = d.arrays()
    keep_cols = np.arange(len(d.names))
    rows, cols = vt._design(d, np.array([1, 0]), keep_cols, flat, offs)
    assert sorted(zip(rows.tolist(), [d.names[c] for c in cols])) == [(0, "a = 0"), (0, "b = 2"), (1, "a = 1")]


def test_run_end_to_end(monkeypatch):
    rng = np.random.default_rng(1)
    d = vt.RunData()
    bk = {}
    days = ["2023-05-01", "2024-06-01", "2025-06-01", "2026-04-01"]
    for r in range(2400):
        day = days[r % 4]
        p = rng.dirichlet(np.ones(8) * 2)
        good = rng.random(8) < 0.3
        q = p * np.where(good, 1.8, 1.0)
        q /= q.sum()
        win = rng.choice(8, p=q)
        for h in range(8):
            d.add_run({"good": int(good[h]), "noise": int(rng.integers(3))}, 1 / p[h], h == win, day, f"r{r}", f"h{r}-{h}", 1 / p[h])
            d.cband.append("Class 3 handicap" if r % 2 else "Class 4 handicap")
            if day >= "2025-03-01":
                bk[(f"r{r}", f"h{r}-{h}")] = (1.15 / p[h], "sample")
    monkeypatch.setattr(vt, "collect", lambda hist, codes="HCB", low=False, high=False: d)
    monkeypatch.setattr(vt, "bookie_prices", lambda hist, when="first": bk)
    txt = vt.run(None, min_count=50)
    assert "OUR ODDS vs THE BOOKIES" in txt and "MORE accurate" in txt
    assert "good = 1" in txt and "gap ≥10%" in txt
    assert "EACH-WAY" in txt and "EW ROI" in txt
    assert "by class" in txt and "THE LIVE RULE" in txt
    assert "LAY AT BSP" in txt and "FORM ODDS ONLY" in txt and "6/4-3/1" in txt


def test_fit_live_saves_model(monkeypatch, tmp_path):
    import json
    rng = np.random.default_rng(2)
    d = vt.RunData()
    bk = {}
    for r in range(1600):
        day = ["2023-05-01", "2024-06-01", "2025-06-01", "2026-04-01"][r % 4]
        p = rng.dirichlet(np.ones(8) * 2)
        good = rng.random(8) < 0.3
        q = p * np.where(good, 1.8, 1.0)
        win = rng.choice(8, p=q / q.sum())
        for h in range(8):
            d.add_run({"good": int(good[h])}, 1 / p[h], h == win, day, f"r{r}", f"h{r}-{h}", 1 / p[h])
            if day >= "2025-03-01":
                bk[(f"r{r}", f"h{r}-{h}")] = (1.15 / p[h], "sample")
    monkeypatch.setattr(vt, "collect", lambda hist, codes="HCB", low=False, high=False: d)
    monkeypatch.setattr(vt, "bookie_prices", lambda hist, when="first": bk)
    msg = vt.fit_live(None, str(tmp_path / "m.json"), min_count=50)
    assert "Value model saved" in msg
    m = json.loads((tmp_path / "m.json").read_text())
    assert m["w"][m["tokens"].index("good = 1")] > m["w"][m["tokens"].index("good = 0")]
    assert len(m["blend"]) == 3


def test_live_value_list(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from bbbot import values
    from bbbot.history import History

    model = {"tokens": ["race: field = ≤7"], "w": [0.0], "blend": [0.0, 1.0, 0.0], "fitted": "2026-12-09"}
    model["idx"] = {"race: field = ≤7": 0}
    rc = {"race_id": "r1", "region": "GB", "course": "Hexham", "type": "Hurdle", "race_name": "Handicap Hurdle",
          "going": "Soft", "distance_f": "16", "race_class": "Class 4", "off_time": "1:31",
          "runners": [{"horse_id": f"h{i}", "horse": f"H{i}", "lbs": "150",
                       "odds": [{"decimal": str(px), "bookmaker": "Bet365"}]} for i, px in enumerate((8.0, 3.0, 30.0))]}
    monkeypatch.setattr(values, "factors_for", lambda db, t, prev: {})
    monkeypatch.setattr(values, "_prev_runs", lambda db, h, d: [])
    # blend = market only, slope 1, intercept 0 → ours = 1/price → edge 0: nothing qualifies
    h = History(str(tmp_path / "h.sqlite"))
    api = SimpleNamespace(racecards=lambda *a: [rc])
    assert values.todays(h, api, model, "2026-12-09") == []
    # model thinks everyone is twice as likely → only the 8.0 shot is inside 4/1-19/1
    model["blend"] = [0.75, 1.0, 0.0]
    picks = values.todays(h, api, model, "2026-12-09")
    assert [p["horse"] for p in picks] == ["H0"]
    values.log(h, picks, "2026-12-09")
    assert "1 logged, none settled" in values.report(h)
    rc["runners"][0]["odds"] = [{"decimal": "6.0", "bookmaker": "Bet365"}]
    mv = values.moves(h, api, model, "2026-12-09")
    assert "H0" in mv and "logged 8.00 Bet365" in mv and "now 6.00 ↓25%" in mv and "Shortened 1" in mv
    assert "H0" in values.text(picks, "today", model)
    slip = values.slip(picks, [{"race": "Ayr 2:00", "horse": "Core1", "price": 9.0, "bookie": "Bet365", "band": "Class 4",
                                "star": True},
                               {"race": "Navan 1:00", "horse": "Irish1", "price": 6.0, "bookie": "Paddy", "band": "Ireland"},
                               {"race": "Ayr 3:00", "horse": "Long1", "price": 41.0, "bookie": "Hill", "band": "Class 5-7"}])
    assert "BETTING SLIP" in slip and "Bet365 (2)" in slip and "Hexham 13:31 H0 8.00 (min" in slip
    assert "🎯⭐ Ayr 2:00 Core1 9.00 WIN" in slip and "Betfair BSP" in slip and "Irish1" in slip and "Long1" not in slip
    # reasons: a factor only this horse has shows up, shared ones don't
    model["tokens"].append("won LTO = yes")
    model["w"].append(0.5)
    model["idx"]["won LTO = yes"] = 1
    monkeypatch.setattr(values, "factors_for", lambda db, t, prev: {"won LTO": "yes"} if t["horse_id"] == "h0" else {})
    picks = values.todays(h, api, model, "2026-12-09")
    txt = values.text(picks, "today", model)
    assert "✓ won LTO = yes" in txt and "race: field" not in txt


def test_each_way_terms():
    places, frac = vt.ew_terms([4, 6, 9, 13, 13, 17, 17], [0, 0, 0, 1, 0, 1, 0])
    assert places.tolist() == [1, 2, 3, 3, 3, 4, 3]
    assert frac.tolist() == [1.0, 0.25, 0.2, 0.25, 0.2, 0.25, 0.2]


def test_bet_type_win_or_each_way():
    from bbbot.values import bet_type
    assert bet_type(6, True).startswith("WIN")
    assert bet_type(8, False).startswith("EW (8 declared")
    assert bet_type(10, False) == "EW"
    assert bet_type(14, True).startswith("EW ★")
    assert bet_type(14, False) == "EW"


def test_walk_forward_by_year(monkeypatch):
    import sqlite3
    from types import SimpleNamespace

    rng = np.random.default_rng(5)
    d = vt.RunData()
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p60 REAL, a60 REAL, bsp REAL)")
    for r in range(3200):
        yr = 2016 + r % 8
        day = f"{yr}-05-01"
        p = rng.dirichlet(np.ones(8) * 2)
        good = rng.random(8) < 0.3
        q = p * np.where(good, 1.8, 1.0)
        win = rng.choice(8, p=q / q.sum())
        for h in range(8):
            name = f"horse{chr(97 + h)}{chr(97 + r % 26)}{chr(97 + r // 26 % 26)}{chr(97 + r // 676)}"
            d.add_run({"good": int(good[h])}, 1 / p[h], h == win, day, f"r{r}", f"h{r}-{h}", 1 / p[h])
            d.key.append((day, "Kelso", name))
            d.cband.append("Class 4 handicap")
            db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?)", (day, "Kelso", name, 1 / p[h], 1.0, 1 / p[h]))
    monkeypatch.setattr(vt, "collect", lambda hist, codes="HCB", low=False, high=False: d)
    txt = vt.walk(SimpleNamespace(db=db), min_count=50, first_test=2019, min_train_races=500)
    assert "YEAR BY YEAR" in txt and "2023 ·" in txt and "ALL YEARS" in txt and "Class 4 handicap" in txt


def test_non_handicaps_are_watch_only(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from bbbot import values
    from bbbot.history import History

    model = {"tokens": [], "w": [], "blend": [0.75, 1.0, 0.0], "fitted": "x", "idx": {}}
    rc = {"race_id": "r2", "region": "GB", "course": "Ludlow", "type": "Hurdle", "race_name": "Novices' Hurdle",
          "going": "Good", "distance_f": "16", "race_class": "Class 4", "off_time": "2:00",
          "runners": [{"horse_id": "h1", "horse": "Nov", "lbs": "150", "odds": [{"decimal": "8", "bookmaker": "Bet365"}]}]}
    monkeypatch.setattr(values, "factors_for", lambda db, t, prev: {})
    monkeypatch.setattr(values, "_prev_runs", lambda db, h, d: [])
    h = History(str(tmp_path / "h.sqlite"))
    picks = values.todays(h, SimpleNamespace(racecards=lambda *a: [rc]), model, "2026-12-09")
    assert picks and picks[0]["watch"]
    txt = values.text(picks, "tomorrow", model)
    assert "(0 handicaps)" in txt and "WATCH ONLY" in txt and "Ludlow 14:00 Nov" in txt
    values.log(h, picks, "2026-12-09")
    assert "nothing logged" in values.report(h)


def test_t24_and_slip_dedupes_across_time_formats():
    from bbbot.values import slip, t24
    assert t24("1:25") == "13:25" and t24("12:05") == "12:05" and t24("11:40") == "11:40" and t24("13:25") == "13:25"
    vp = [{"race": "Doncaster 13:25", "horse": "Supreme George", "price": 8.0, "bookie": "Bet365", "ours": 0.2,
           "how": "WIN only"}]
    core = [{"race": "Doncaster 13:25", "horse": "Supreme George", "price": 8.0, "bookie": "Bet365", "band": "Class 4",
             "star": True}]
    out = slip(vp, core)
    assert out.count("Supreme George") == 1 and "💷🎯" in out


def test_results_for_a_day(tmp_path):
    import json

    from bbbot import values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    rc = {"race_id": "r1", "race_name": "Handicap Chase", "course": "Bangor",
          "runners": [{"horse_id": f"h{i}", "horse": f"H{i}", "position": str(i + 1), "bsp": "9.0", "sp_dec": "8.0"}
                      for i in range(10)]}
    h.db.execute("INSERT INTO races (day, race_id, raw) VALUES (?,?,?)", ("2026-12-10", "r1", json.dumps(rc)))
    values.log(h, [{"race_id": "r1", "horse_id": "h0", "horse": "H0", "race": "Bangor 13:00", "ours": 0.2, "price": 10.0,
                    "bookie": "Hill"},
                   {"race_id": "r1", "horse_id": "h2", "horse": "H2", "race": "Bangor 13:00", "ours": 0.1, "price": 15.0,
                    "bookie": "Sky"}], "2026-12-10")
    out = values.results(h, "2026-12-10")
    assert "🏆" in out and "H0" in out and "win +9.00" in out and "🥈" in out and "2 bets · 1 won · 2 placed" in out
    assert "win P/L +8.00pt" in out
    assert "Nothing logged" in values.results(h, "2026-12-11")
    values.log(h, [{"race_id": "r1", "horse_id": "hNR", "horse": "Gone Home", "race": "Bangor 13:00", "ours": 0.2,
                    "price": 9.0, "bookie": "Hill"}], "2026-12-10")
    out = values.results(h, "2026-12-10")
    assert "Gone Home 9.00 – non-runner, void" in out and "2 bets" in out
    values.log(h, [{"race_id": "rX", "horse_id": "hX", "horse": "Frozen Off", "race": "Doncaster 12:21", "ours": 0.2,
                    "price": 7.0, "bookie": "Hill"}], "2026-12-10")
    out = values.results(h, "2026-12-10")
    assert "Frozen Off 7.00 – meeting abandoned, void" in out and "2 bets" in out and "without a result" not in out


def test_flat_value_list(tmp_path, monkeypatch):
    from bbbot import values, valuesflat
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    rows = [{"horse_id": "h1", "horse": "Sand Dancer", "price": 8.0, "bookie": "Bet365", "ours": 0.15, "why": []},
            {"horse_id": "h2", "horse": "Short One", "price": 3.0, "bookie": "Sky", "ours": 0.5, "why": []}]
    monkeypatch.setattr(valuesflat, "price_race", lambda hist, model, rc, day, plan=None: [dict(r) for r in rows])
    cards = [{"region": "GB", "type": "Flat", "race_name": "Racing TV Handicap", "race_class": "Class 6",
              "course": "Wolverhampton", "off_time": "6:30", "race_id": "f1", "runners": [{}] * 9},
             {"region": "GB", "type": "Flat", "race_name": "Novice Stakes", "race_class": "Class 5",
              "course": "Kempton", "off_time": "5:00", "race_id": "f2", "runners": [{}] * 9},
             {"region": "GB", "type": "Flat", "race_name": "Heritage Handicap", "race_class": "Class 2",
              "course": "York", "off_time": "3:00", "race_id": "f3", "runners": [{}] * 9},
             {"region": "IRE", "type": "Flat", "race_name": "Handicap", "race_class": "", "course": "Dundalk",
              "off_time": "7:00", "race_id": "f4", "runners": [{}] * 9}]
    picks = valuesflat.todays(h, None, {"fitted": "x"}, "2026-12-12", cards)
    assert [(p["race"], p["horse"]) for p in picks] == [("Wolverhampton 18:30", "Sand Dancer")]
    assert picks[0]["how"] == "EW" and picks[0]["cls"] == "C6"
    values.log(h, picks, "2026-12-12", valuesflat.TABLE)
    assert h.db.execute("SELECT COUNT(*) FROM valuepicks_flat").fetchone()[0] == 1
    values._ensure(h.db)
    assert h.db.execute("SELECT COUNT(*) FROM valuepicks").fetchone()[0] == 0  # jumps tally untouched
    t = valuesflat.text(picks, "tomorrow", {"fitted": "x"})
    assert "FLAT value list" in t and "C6" in t and "Sand Dancer" in t
    assert "FLAT SLIP" in values.slip(picks, None, "🧾 FLAT SLIP")
    assert "FLAT value list" in values.report(h, valuesflat.TABLE, valuesflat.TITLE)


def test_slip_shows_edge_class_and_markers():
    from bbbot.values import markers, slip
    r = {"contrib": [(0.2, "plateau (OR, last 4 + today) = falling (lowest of last 5)"), (0.1, "won LTO = yes")]}
    assert markers(r, 0.35) == ["edge 30%+", "lowest mark"] and markers({"contrib": []}, 0.12) == []
    vp = [{"race": "Bangor 13:00", "horse": "Mac", "price": 15.0, "bookie": "Hill", "ours": 0.09, "how": "EW",
           "edge": 0.35, "cls": "C4", "marks": ["edge 30%+", "lowest mark"]}]
    out = slip(vp)
    assert "Mac 15.00 (min 12.22) EW · +35% · C4 ⭐ edge 30%+, lowest mark" in out


def test_harry_flags_on_slip():
    from bbbot import values
    r = {"toks": ["COMEBACK FLOP LTO × fresh record = has WON fresh", "WIN MARK × win race hot = below/on win mark, hot win"]}
    fl = values.flags(r)
    assert fl[0].startswith("⚠️") and any("hot win" in x for x in fl)
    p = {"race": "Kelso 13:00", "horse": "Fresh Flop", "price": 9.0, "bookie": "Hill", "ours": 0.13, "how": "WIN",
         "flags": fl}
    out = values.slip([p])
    assert "Fresh Flop" in out and "⚠️ flopped on comeback" in out


def test_weak_claimer_flag():
    from bbbot import values
    assert values.flags({"toks": ["CLAIMER × jockey wins = 7lb, 1-4 wins in 12m"]}) == [
        "🚩 inexperienced claimer (7lb, 1-4 wins in 12m)"]
    assert values.flags({"toks": ["CLAIMER × jockey wins = 7lb, no wins ever"]}) == []


def test_stable_jockey_flag():
    from bbbot import values
    assert values.flags({"toks": ["STABLE JOCKEY pecking order × jockey = yard's 3rd+ choice, weak"]}) == []
    assert values.flags({"toks": ["STABLE JOCKEY pecking order × jockey = rarely rides for yard, strong",
                                  "FANCIED FLOP LTO × class move = down in class"]}) == [
        "✅ good jockey booked from outside the yard", "✅ fancied flop last time, dropping in class"]


def test_report_settles_without_bsp(tmp_path):
    import json
    from bbbot import values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    values.log(h, [{"race_id": "card1", "horse_id": "x", "horse": "Outrace (IRE)", "race": "Wolverhampton (AW) 16:00",
                    "ours": 0.1, "price": 17.0, "bookie": "Sky Bet"}], "2026-12-12", "valuepicks_flat")
    rc = {"race_id": "res1", "runners": [{"horse_id": "y", "horse": "Outrace", "position": "1", "bsp": "", "sp_dec": "12"}]}
    h.db.execute("INSERT INTO races VALUES (?,?,?)", ("res1", "2026-12-12", json.dumps(rc)))
    out = values.report(h, "valuepicks_flat", "FLAT")
    assert "1 settled · 1 won · +16.0pt" in out
