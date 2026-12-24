import datetime
import math
import random

import numpy as np

from bbbot import tennis as tn
from bbbot import tennischall as tc

HEAD = "tourney_name,surface,tourney_level,tourney_date,round,best_of,winner_name,loser_name,score,w_svpt,w_1stWon,w_2ndWon,l_svpt,l_1stWon,l_2ndWon,winner_rank,loser_rank"


def _sim(path, slow, n=9000, seed=3):
    """Weekly Challengers. Betfair ends near the truth; 2 hours before it is well off (slow) or already there."""
    r = random.Random(seed)
    db = tn.connect(str(path))
    db.execute("INSERT INTO tbf_link VALUES ('ATP','2016-01-01','A B.','C D.','x',2,2,2,2,5,1)")
    who = [f"{a}{b}x {c}{d}son" for a in "Ab" for b in "aeiou" for c in "BDFG" for d in "aeo"]
    sk = {w: r.gauss(0, 0.8) for w in who}
    lg = lambda x: 1 / (1 + math.exp(-x))  # noqa: E731
    lines, bf = {}, []
    for k in range(n):
        d = datetime.date(2015, 1, 5) + datetime.timedelta(days=int(k * 4300 / n))
        mon = d - datetime.timedelta(days=d.weekday())
        a, b = r.sample(who, 2)
        pre = lg(sk[a] - sk[b] + r.gauss(0, 0.05 if slow else 0.3))
        early = lg(sk[a] - sk[b] + r.gauss(0, 0.35)) if slow else pre
        if r.random() > pre:
            a, b, pre, early = b, a, 1 - pre, 1 - early
        lvl, rd = ("C", "R32") if k % 5 else ("A", "Q1")
        lines.setdefault(mon.year, []).append(f"City{'abcdefghijklmnop'[k % 16]},Hard,{lvl},{mon:%Y%m%d},{rd},3,{a},{b},6-4 6-4,60,30,10,60,28,8,{100 + int(50 * -sk[a])},{100 + int(50 * -sk[b])}")
        flip = k % 2
        p = [1 / early, 1 / (1 - early), 1 / pre, 1 / (1 - pre)]
        bf.append((str(k), d.isoformat(), d.isoformat(), "", b if flip else a, a if flip else b, "", flip, *((p[1], p[0], p[3], p[2]) if flip else p), 5 + k % 90))
        bf.append((f"w{k}", d.isoformat(), d.isoformat(), "", "Some Woman", "Other Woman", "", 0, 2, 2, 2, 2, 5))
    db.executemany("INSERT INTO tbf VALUES (" + ",".join("?" * 13) + ")", bf)
    db.commit()
    db.close()
    return {f"atp_{y}": (lambda v=v: HEAD + "\n" + "\n".join(v)) for y, v in lines.items()}


def test_challengers_only_and_right_answer_both_ways(tmp_path):
    for name, slow in (("a", True), ("b", False)):
        (tmp_path / name).mkdir()
        t = tc.run(tmp_path / name, _sim(tmp_path / name / "tennis.sqlite", slow))
        assert ("PASSED ·" in t) == slow and "busier markets over 0 too" in t and "CHALLENGER" in t, t
        assert "2026" not in t                                  # locked year not even counted
        y24 = next(x for x in t.split("\n")[0].split(" · ") if x.startswith("2024")).split()[1].split("/")
        assert int(y24[0]) > 0.97 * int(y24[1])                 # nearly every match found on Betfair
        db = tn.connect(str(tmp_path / name / "tennis.sqlite"))
        assert db.execute("SELECT COUNT(*) FROM ts").fetchone()[0] == 0 and tc.fetch(db, None) == ""   # main-tour table untouched; not fetched twice


def test_today_never_goes_in_and_undated_matches_wait(tmp_path):
    p = tmp_path / "tennis.sqlite"
    get = _sim(p, True, n=2500)
    db = tn.connect(str(p))
    tc.fetch(db, get)
    a = tc.build(tc.matches(db))
    last = db.execute("SELECT MAX(day) FROM tbf").fetchone()[0]
    db.execute("UPDATE tbf SET e1=1.5, e2=3.0, pre1=1.5, pre2=3.0 WHERE day=?", (last,))
    b = tc.build(tc.matches(db))
    assert np.allclose(a["X"], b["X"]) and not np.allclose(a["pre"], b["pre"]) and a["X"].shape[1] == len(tc.FEATS) and np.isfinite(a["X"]).all()
    db.execute("DELETE FROM tbf WHERE market_id='100'")
    m = [x for x in tc.matches(db) if x["mk"] is None and x["day"] > "2015"]
    assert m and all(x["share"] is not None for x in m)
