import random
from collections import deque

from bbbot import football as fb
from bbbot import formscan as fs


def test_angles_fire_correctly():
    # (pts, xpts, sotd, pwin, lost, won)
    bad_but_fine = deque([(3, 1.5, 2, .45, False, True), (1, 1.4, 1, .4, False, False),
                          (0, 1.6, 3, .5, True, False), (0, 1.7, 1, .5, True, False), (0, 1.5, 0, .45, True, False)])
    a = fs._angles(bad_but_fine, 0.5)
    assert "lost 3" in a and "lost 3, SOT ok" in a
    assert "short 3+ pts (5)" in a and "short 3+ pts, SOT ok" in a     # 7.7 expected vs 4 won
    tough = deque([(0, .6, -3, .15, True, False), (1, .7, -1, .2, False, False), (0, .5, -4, .2, True, False)])
    assert "tough run, now easier" in fs._angles(tough, 0.5)
    assert "tough run, now easier" not in fs._angles(tough, 0.3)
    lucky = deque([(3, 1.2, -2, .3, False, True)] * 3)
    assert fs._lucky(lucky) and not fs._lucky(bad_but_fine)


def test_run_report(tmp_path):
    rnd = random.Random(5)
    db = fb.connect(str(tmp_path / "f.sqlite"))
    ph = ",".join("?" * len(fb.FIELDS))
    rows, teams = [], [f"T{i}" for i in range(10)]
    for s, yr in (("1718", 2017), ("2021", 2020)):
        k = 0
        for rep in range(3):
            for h in teams:
                for a in teams:
                    if h == a:
                        continue
                    k += 1
                    row = dict.fromkeys(fb.FIELDS)
                    row.update(season=s, div="E1", date=f"{yr}-{1 + k // 28 % 12:02d}-{1 + k % 28:02d}T{rep}",
                               home=h, away=a, fthg=rnd.randint(0, 3), ftag=rnd.randint(0, 2), hst=rnd.randint(1, 8),
                               ast=rnd.randint(1, 7), ph=2.3, pd=3.3, pa=3.3, pch=2.2, pcd=3.4, pca=3.5,
                               mxch=2.35, mxca=3.7, b365h=2.25, b365d=3.3, b365a=3.3, avh=2.2, avd=3.2,
                               ava=3.2, mxh=2.4, mxd=3.5, mxa=3.5)
                    rows.append(tuple(row[f] for f in fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
    db.commit()
    txt = fs.run(str(tmp_path / "f.sqlite"))
    assert "LOST 3  (n" in txt and "FADE: WON 3, OUTSHOT" in txt and "xsCLV" in txt
    assert "  B365 open  " in txt and " p=" in txt and "    home  n" in txt
