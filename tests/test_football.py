import random

from bbbot import football as f

HEAD = ("Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,HTHG,HTAG,Referee,HS,AS,HST,AST,HC,AC,HY,AY,HR,AR,"
        "PSH,PSD,PSA,PSCH,PSCD,PSCA,P>2.5,P<2.5,PC>2.5,PC<2.5,AHh,PAHH,PAHA")


def _csv(div, season, teams, rnd, start_year):
    lines = [HEAD]
    day = 1
    for h in teams:
        for a in teams:
            if h == a:
                continue
            hg, ag = rnd.randint(0, 3), rnd.randint(0, 3)
            hst, ast = hg + rnd.randint(0, 4), ag + rnd.randint(0, 4)
            ph = round(rnd.uniform(1.6, 3.5), 2)
            m, mo = (day - 1) % 9, (day - 1) // 9
            d = f"{1 + mo % 28:02d}/{[8, 9, 10, 11, 12, 1, 2, 3, 4][m]:02d}/{start_year + (m >= 5)}"
            lines.append(f"{div},{d},15:00,{h},{a},{hg},{ag},0,0,Ref{day % 5},10,8,{hst},{ast},5,4,"
                         f"{rnd.randint(0, 4)},{rnd.randint(0, 4)},0,0,{ph},3.4,3.0,{ph * 1.02:.2f},3.3,2.9,"
                         "1.95,1.95,1.9,2.0,-0.25,1.95,1.95")
            day += 1
    return "\n".join(lines)


def test_parse_and_analyse(tmp_path):
    rnd = random.Random(1)
    db = f.connect(str(tmp_path / "fb.sqlite"))
    ph = ",".join("?" * len(f.FIELDS))
    big = [f"T{i}" for i in range(12)]
    small = [f"S{i}" for i in range(12)]
    for season, yr in (("2223", 2022), ("2324", 2023)):
        # S0 gets promoted into E0 in 2324
        e0 = big if season == "2223" else big[1:] + ["S0"]
        e1 = small if season == "2223" else small[1:] + ["T0"]
        for div, teams in (("E0", e0), ("E1", e1)):
            rows = f.parse(_csv(div, season, teams, rnd, yr), season, div)
            assert rows and len(rows[0]) == len(f.FIELDS)
            db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
    db.commit()
    r = dict(zip(f.FIELDS, db.execute("SELECT * FROM fb LIMIT 1").fetchone()))
    assert r["date"].startswith("2022-08") and r["pch"] > 1 and r["pu"] == 1.95 and r["ahl"] == -0.25
    txt = f.analyse(str(tmp_path / "fb.sqlite"))
    for s in ("MARKET", "LUCK", "promoted games 1-5", "REST", "REFEREES", "Premier League"):
        assert s in txt, s
    assert "COVERAGE" in f.coverage(db)


def test_bet_maths():
    m = {"ph": 2.2, "pd": 3.4, "pa": 3.6, "pch": 2.0, "pcd": 3.5, "pca": 4.0, "fthg": 1, "ftag": 0}
    clv, plc, plo = f._bet1x2(m, 0)
    assert clv > 0.05 and plc == 1.0 and abs(plo - 1.2) < 1e-9
    clv, plc, plo = f._bet1x2(m, 2)
    assert clv < 0 and plc == -1.0
    m.update(pu=2.0, po=1.9, pcu=1.8, pco=2.1, fthg=1, ftag=1)
    clv, plc, _ = f._betou(m, "u")
    assert clv > 0 and abs(plc - 0.8) < 1e-9
