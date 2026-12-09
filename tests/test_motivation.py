import random

from bbbot import football as fb
from bbbot import motivation as mv


def _table(pts):
    return {t: [p, 0, 34] for t, p in pts.items()}


def test_status_labels():
    total = {t: 38 for t in "ABCDEFGHIJ"}  # 4 games left each
    pts = dict(A=80, B=70, C=60, D=55, E=50, F=48, G=40, H=38, I=20, J=10)
    t = _table(pts)
    # good line = 3rd, 2 relegation places (I, J)
    assert mv.status("J", t, total, 3, 2) == "dead"        # 10 + 12 < 38 (H, safe) -> relegated
    assert mv.status("E", t, total, 3, 2) == "alive"       # 50+12 >= 60 -> 3rd still reachable, but 10 pts off
    t["E"][0] = 45
    assert mv.status("E", t, total, 3, 2) == "dead"        # 57 < 60 can't reach 3rd; 20+12 < 45 can't go down
    assert mv.status("I", t, total, 3, 2) == "dead"        # 20 + 12 < 38 (last safe team) -> already down
    t["I"][0] = 30
    assert mv.status("I", t, total, 3, 2) == "fight"
    assert mv.status("H", t, total, 3, 2) == "alive"       # drop team on 30 could catch H (38) but 8 pts away
    t["H"][0] = 34
    assert mv.status("H", t, total, 3, 2) == "fight"       # now within 6 of the drop zone
    assert mv.status("D", t, total, 3, 2) == "chase"       # 55 vs 3rd on 60 - reachable and within 6
    assert mv.status("A", t, total, 3, 2) == "dead"        # 4th (D 55 +12 = 67) can't catch A on 80


def test_run_on_a_simulated_league(tmp_path):
    rnd = random.Random(2)
    db = fb.connect(str(tmp_path / "f.sqlite"))
    teams = [f"T{i}" for i in range(12)]
    ph = ",".join("?" * len(fb.FIELDS))
    rows = []
    for s, yr in (("1718", 2017), ("1819", 2018), ("1920", 2019), ("2021", 2020)):
        k = 0
        for h in teams:
            for a in teams:
                if h == a:
                    continue
                k += 1
                row = dict.fromkeys(fb.FIELDS)
                row.update(season=s, div="E0", date=f"{yr}-{8 + k // 40:02d}-{1 + k % 28:02d}", home=h, away=a,
                           fthg=rnd.randint(0, 3), ftag=rnd.randint(0, 2), ph=2.2, pd=3.3, pa=3.4, pch=2.1, pcd=3.4,
                           pca=3.5, pu=1.9, po=1.95, pcu=1.92, pco=1.93, mxch=2.25, mxcd=3.6, mxca=3.7,
                           mxcu=2.0, mxco=2.0)
                rows.append(tuple(row[f] for f in fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
    db.commit()
    txt = mv.run(str(tmp_path / "f.sqlite"))
    assert "ALL LATE" in txt and "Matches labelled" in txt
    assert "2021" not in [r["season"] for r, _, _ in mv.scan(db)]  # latest (unfinished) season skipped
    assert any(k in txt for k in ("FIGHT V DEAD", "CHASE V DEAD", "DEAD V DEAD", "BOTH MOTIVATED"))
