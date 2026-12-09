import random

from bbbot import anglelab as al
from bbbot import football as fb


def test_helpers():
    assert al.short_ok({"short5": 3.5, "sot5": 0.6}) and not al.short_ok({"short5": 3.5, "sot5": 0.2})
    assert al.lucky({"won3": 3, "sot3": -0.4}) and not al.lucky({"won3": 3, "sot3": -0.4}, 3, -1.0)
    assert al._form([(3, 1.5, -1, 1)] * 5)["short5"] == -7.5


def test_lab_runs(tmp_path):
    rnd = random.Random(9)
    db = fb.connect(str(tmp_path / "f.sqlite"))
    ph = ",".join("?" * len(fb.FIELDS))
    teams = [f"T{i}" for i in range(10)]
    rows = []
    for s, yr in (("1617", 2016), ("1718", 2017), ("2021", 2020), ("2122", 2021)):
        k = 0
        for rep in range(2):
            for h in teams:
                for a in teams:
                    if h == a:
                        continue
                    k += 1
                    row = dict.fromkeys(fb.FIELDS)
                    row.update(season=s, div="E1", date=f"{yr}-{1 + k // 28 % 12:02d}-{1 + k % 28:02d}T{rep}{k:03d}",
                               home=h, away=a, fthg=rnd.randint(0, 3), ftag=rnd.randint(0, 2), hst=rnd.randint(1, 8),
                               ast=rnd.randint(1, 7), ph=2.3, pd=3.3, pa=3.3, pch=2.2, pcd=3.4, pca=3.5, b365h=2.25,
                               b365d=3.3, b365a=3.3, avh=2.2, avd=3.2, ava=3.2, mxh=2.4, mxd=3.5, mxa=3.5,
                               b365o=1.9, b365u=1.9, avo=1.88, avu=1.9, mxo=2.0, mxu=2.0)
                    rows.append(tuple(row[f] for f in fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
    db.commit()
    txt = al.run(str(tmp_path / "f.sqlite"))
    assert "ANGLE LAB" in txt and "SHORT 3+/5, SOT ≥0.5" in txt and "B365 open" in txt and " p=" in txt
    assert "SIX-POINTER: DRAW" in txt or "six-pointer: draw: no bets" in txt
