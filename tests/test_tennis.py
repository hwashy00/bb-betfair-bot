import io
import random

from bbbot import tennis as tn


def test_names_line_up():
    assert tn.td_key("Carreno Busta P.") in tn.sk_keys("Pablo Carreno Busta")
    assert tn.td_key("Del Potro J.M.") in tn.sk_keys("Juan Martin del Potro")
    assert tn.td_key("Auger-Aliassime F.") in tn.sk_keys("Felix Auger-Aliassime")
    assert tn.td_key("Djokovic N.") in tn.sk_keys("Novak Djokovic")
    assert tn.td_key("Swiatek I.") in tn.sk_keys("Iga Świątek")
    assert tn.td_key("Djokovic N.") not in tn.sk_keys("Marko Djokovic")


def test_parsers():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["ATP", "Location", "Tournament", "Date", "Series", "Court", "Surface", "Round", "Best of", "Winner",
               "Loser", "Comment", "B365W", "B365L", "PSW", "PSL", "MaxW", "MaxL", "AvgW", "AvgL"])
    import datetime
    ws.append([1, "Doha", "Qatar Open", datetime.datetime(2023, 1, 3), "ATP250", "Outdoor", "Hard", "1st Round", 3,
               "Djokovic N.", "Murray A.", "Completed", 1.2, 4.5, 1.22, 4.8, 1.25, 5.0, 1.21, 4.4])
    buf = io.BytesIO()
    wb.save(buf)
    rows = tn.odds_rows(buf.getvalue(), "ATP")
    assert rows[0][1] == "2023-01-03" and rows[0][6] == "Djokovic N." and rows[0][11] == 1.22
    csv_text = ("tourney_id,tourney_name,surface,draw_size,tourney_level,tourney_date,match_num,winner_name,"
                "loser_name,score,best_of,round,w_svpt,w_1stWon,w_2ndWon,w_bpSaved,w_bpFaced,l_svpt,l_1stWon,"
                "l_2ndWon,l_bpSaved,l_bpFaced\n"
                "2023-1,Doha,Hard,32,A,20230102,1,Novak Djokovic,Andy Murray,6-3 6-4,3,R32,60,35,10,2,3,58,30,9,4,7\n")
    st = tn.stats_rows(csv_text, "ATP")[0]
    assert st[1] == "2023-01-02" and st[7] == "Novak Djokovic"
    share = tn._points_share(st, True)
    assert abs(share - ((35 + 10) + (58 - 30 - 9)) / 118) < 1e-9


def test_run_on_simulated_tour(tmp_path):
    """Players with fixed strength; odds fair-ish. Unlucky-loser angle should be about random here (no planted edge)."""
    rnd = random.Random(3)
    db = tn.connect(str(tmp_path / "t.sqlite"))
    import string
    sn = [a + b for a in string.ascii_lowercase[:6] for b in string.ascii_lowercase[:5]]  # 30 distinct surnames
    names = [(f"Player {s_.title()}son", f"{s_.title()}son P.") for s_ in sn]
    skill = {i: rnd.uniform(0.4, 0.6) for i in range(30)}
    ts, od = [], []
    import datetime
    d0 = datetime.date(2014, 1, 1)
    for k in range(4000):
        a, b = rnd.sample(range(30), 2)
        pa = skill[a] / (skill[a] + skill[b])
        wa = rnd.random() < pa
        w, l = (a, b) if wa else (b, a)
        pw = pa if wa else 1 - pa
        dd = (d0 + datetime.timedelta(days=k // 3)).isoformat()
        sh = 0.5 + (rnd.random() - 0.45) * 0.1
        w_sv, l_sv = 80, 80
        w_won = int(sh * 160) - (l_sv - 50)
        ts.append(("ATP", dd, f"T{k}", rnd.choice(["Hard", "Clay", "Grass"]), "A", "R32", 3, names[w][0], names[l][0],
                   "6-4 6-4", w_sv, w_won * 0.7, w_won * 0.3, l_sv, 35, 15, 3, 2, 5, 3))
        od.append(("ATP", dd, f"T{k}", ts[-1][3], "ATP250", "1st Round", names[w][1], names[l][1], "Completed",
                   round(0.95 / pw, 2), round(0.95 / (1 - pw), 2), round(0.98 / pw, 2), round(0.98 / (1 - pw), 2),
                   round(1 / pw, 2), round(1 / (1 - pw), 2), round(0.96 / pw, 2), round(0.96 / (1 - pw), 2)))
    db.executemany(f"INSERT OR REPLACE INTO ts ({tn.TS_COLS.split(', l_bps')[0]}, l_bps) VALUES (" + ",".join("?" * 20) + ")", ts)
    db.executemany("INSERT OR REPLACE INTO todds VALUES (" + ",".join("?" * 17) + ")", od)
    db.commit()
    txt = tn.run(str(tmp_path / "t.sqlite"))
    n = int(txt.split("TENNIS · ")[1].split(" ")[0])
    assert n > 3900 and f"{n} with point stats" in txt
    assert "UNLUCKY LOSER (≥50% PTS)" in txt and "Pinnacle" in txt and " p=" in txt
    assert "no exchange prices yet" in txt

    # Betfair prices = Pinnacle's on every match from 2016: BF rows appear, "Pin same" covers the same bets and the
    # exchange ROI is lower by the 2% commission on winnings
    db.execute("INSERT INTO tbf_link SELECT tour, mdate, winner, loser, 'm' || rowid, psw, psl, psw, psl, rowid % 50, "
               "1 FROM todds WHERE mdate >= '2016-01-01'")
    db.commit()
    txt = tn.run(str(tmp_path / "t.sqlite"))
    assert "Betfair: " in txt and "matches with exchange prices" in txt
    sec = txt.split("UNLUCKY LOSER (≥50% PTS)")[1].split("\n\n")[0].split("UNLUCKY LOSER (≥52%")[0]
    line = {ln.split()[0] + (" " + ln.split()[1] if ln.split()[0] in ("BF", "Pin") else ""): ln
            for ln in sec.strip().splitlines()[1:]}
    assert "BF pre-off" in line and "Pin same" in line and "BF busy" in line
    n_bf = int(line["BF pre-off"].split(" n")[1].split()[0])
    assert n_bf == int(line["Pin same"].split(" n")[1].split()[0])
    roi = lambda ln: float(ln.split(" n")[1].split()[1].split("±")[0].rstrip("%")) / 100  # noqa: E731
    assert roi(line["BF pre-off"]) < roi(line["Pin same"])


def test_odds_links_follow_the_page():
    html = ('<a HREF="hrjk-85Hyt/2026/2026.xlsx">2026</a> <a HREF="hrjk-85Hyt/2012/2012.xls">2012</a> '
            '<a href=\'hrjk-85Hyt/2025w/2025.xlsx\'>WTA</a>')
    links = tn.parse_links(html, "https://www.tennis-data.co.uk/alldata.php")
    assert (2026, "ATP", "https://www.tennis-data.co.uk/hrjk-85Hyt/2026/2026.xlsx") in links
    assert (2025, "WTA", "https://www.tennis-data.co.uk/hrjk-85Hyt/2025w/2025.xlsx") in links
    assert all(y != 2012 for y, _, _ in links)  # old .xls years skipped


def test_features_from_score():
    # winner won 7-6 6-7 7-6: loser lost 2 tiebreaks, won 1; games 19-20 for the loser
    st = [None] * 20
    st[6], st[9], st[16], st[18] = 3, "7-6(4) 6-7(2) 7-6(5)", 9, 4  # winner faced 9 bps, loser faced 4
    f = tn.features(st, False)
    assert f["tb_lost"] == 2 and f["tb_won"] == 1 and (f["gf"], f["ga"]) == (19, 20)
    assert f["bp_for"] == 9 and f["bp_against"] == 4 and f["close_decider_loss"] and not f["retired"]
    w = tn.features(st, True)
    assert w["tb_won"] == 2 and w["bp_for"] == 4 and not w["close_decider_loss"]
    # loser won more games: 0-6 7-6 7-6 from the winner's side
    st[9] = "0-6 7-6(1) 7-6(3)"
    assert tn.features(st, False)["gf"] > tn.features(st, False)["ga"]
    st[9] = "6-3 2-1 RET"
    assert tn.features(st, False)["retired"]
    st[6], st[9] = 5, "6-4 4-6 6-3 3-6 9-7"
    f = tn.features(st, False)
    assert f["close_decider_loss"] and f["tb_lost"] == 0
    st[9] = "6-4 4-6 6-1"  # best of 5 but only 3 sets: no decider
    assert not tn.features(st, False)["close_decider_loss"]


def test_grid_fires_and_reports(tmp_path):
    """A loses 6-1 6-7 6-7 (more games, 2 TBs) then plays C: WMG backs A, FADE backs C. Prices fair-ish."""
    db = tn.connect(str(tmp_path / "t.sqlite"))
    ts = [("ATP", "2020-01-06", "T1", "Hard", "A", "R32", 3, "Bob Bee", "Al Aye", "1-6 7-6(3) 7-6(5)",
           80, 40, 10, 80, 45, 12, 5, 2, 3, 1)]
    od = [("ATP", "2020-01-07", "T1", "Hard", "ATP250", "1st Round", "Bee B.", "Aye A.", "Completed",
           1.9, 1.9, 1.95, 1.95, 2.0, 2.0, 1.9, 1.9),
          ("ATP", "2020-01-14", "T2", "Hard", "ATP250", "1st Round", "Aye A.", "Cee C.", "Completed",
           2.1, 1.75, 2.2, 1.75, 2.3, 1.8, 2.1, 1.7)]
    db.executemany(f"INSERT INTO ts ({tn.TS_COLS.split(', l_bps')[0]}, l_bps) VALUES (" + ",".join("?" * 20) + ")", ts)
    db.executemany("INSERT INTO todds VALUES (" + ",".join("?" * 17) + ")", od)
    db.commit()
    txt = tn.run(str(tmp_path / "t.sqlite"), grid=True)
    wmg = txt.split(tn.WMG)[1].split(tn.FADE)[0]
    fade = txt.split(tn.FADE)[1]
    # Aye won next match at Pinnacle 2.2 -> +120%; Cee lost -> -100%
    assert " ALL  (n1)" in wmg and "+120.0%" in wmg and " BY 3+ GAMES  (n1)" in wmg and " ATP  (n1)" in wmg
    assert " WTA  (n0)" in wmg and "2020" in wmg
    assert " EVERY SET THEY LOST WAS A TB  (n1)" in fade and " 3+ TIEBREAKS LOST  (n0)" in fade  # Aye won set 1 6-1
    assert " ALL  (n1)" in fade and "-100.0%" in fade
    assert "UNLUCKY LOSER" not in txt
