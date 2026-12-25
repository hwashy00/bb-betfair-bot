import json
import math
import random
import zlib
from datetime import date, datetime, timedelta, timezone

import numpy as np

from bbbot import tennis as tn
from bbbot import tennischall as tc
from bbbot import tennisopdl as dl
from bbbot import tennisopen as to

U = timezone.utc
HEAD = "tourney_name,surface,tourney_level,tourney_date,round,best_of,winner_name,loser_name,score,w_svpt,w_1stWon,w_2ndWon,l_svpt,l_1stWon,l_2ndWon,winner_rank,loser_rank"


def _rows(start, *hp):
    return [(start - timedelta(hours=h), p, a) for h, p, a in hp]


def test_moments_use_only_what_was_showing_and_never_in_play():
    start = datetime(2026, 7, 10, 13, tzinfo=U)                       # 2pm in summer time
    a = _rows(start, (20, 2.5, True), (9, 2.5, False), (6.5, 2.2, True), (2, 2.0, True), (-1, 9.0, True))
    b = _rows(start, (19, 1.55, True), (6.5, 1.7, True), (2, 1.85, True), (-1, 1.01, True))
    got, last = to.moments((a, b), start)
    assert got[0][:2] == (2.2, 1.7) and got[0][2] == 6                # 8am UK = 7am UTC
    assert got[1][:2] == (2.5, 1.55) and got[1][2] == 17              # 9pm the night before
    assert got[2][:2] == (2.5, 1.55) and got[2][2] == 19              # up once BOTH players are
    assert math.isclose(last, (1 / 2.0) / (1 / 2.0 + 1 / 1.85))
    assert to.showing(a, start - timedelta(hours=8)) is None          # suspended
    early = datetime(2026, 1, 10, 7, tzinfo=U)
    assert to.moments((_rows(early, (12, 2.0, True)), _rows(early, (12, 1.9, True))), early)[0][0] is None    # over before 8am


def test_towns_and_names():
    assert to.city("ATP Challenger Nonthaburi 2, Thailand Men Singles") == to.city("Nonthaburi 2 CH") == "nonthaburi"
    n = to.Names([dict(day="2025-01-01", w="pablo carreno busta", l="jo smith"), dict(day="2025-01-01", w="jon smith", l="juan cerundolo")])
    assert n.find("Carreño Busta, Pablo") == "pablo carreno busta" and n.find("P Carreno Busta") == "pablo carreno busta"
    assert n.find("Smith, Jo") == "jo smith" and n.find("J Smith") is None and n.find("Nobody, At") is None


def _world(base, slow, n=9000, seed=4):
    """Fixed skills. Pinnacle ends near the truth; early on it's either well off (slow) or already there. The archive stops in June."""
    r = random.Random(seed)
    db = tn.connect(str(base / "tennis.sqlite"))
    db.execute("INSERT INTO tbf_link VALUES ('ATP','2016-01-01','A B.','C D.','x',2,2,2,2,5,1)")
    who = [f"{a}{b}x {c}{d}son" for a in "Ab" for b in "aeiou" for c in "BDFG" for d in "aeo"]
    sk = {w: r.gauss(0, 0.8) for w in who}
    lg = lambda x: 1 / (1 + math.exp(-x))  # noqa: E731
    op = dl.connect(str(base / "tennisop.sqlite"))
    lines, bf = {}, []
    flip = lambda w: f"{w.split()[1]}, {w.split()[0]}"  # noqa: E731
    for k in range(n):
        d = date(2015, 1, 5) + timedelta(days=int(k * 4330 / n))
        mon = d - timedelta(days=d.weekday())
        a, b = r.sample(who, 2)
        pre = lg(sk[a] - sk[b] + r.gauss(0, 0.05 if slow else 0.3))
        won = r.random() < pre
        w, lo, pw = (a, b, pre) if won else (b, a, 1 - pre)
        town = f"City{'abcdefghijklmnopqrst'[k % 20]}"
        if d < date(2026, 6, 1):
            lines.setdefault(mon.year, []).append(f"{town} CH,Clay,C,{mon:%Y%m%d},R32,3,{w},{lo},6-4 6-4,60,30,10,60,28,8,{max(1, 150 + int(50 * -sk[w]))},{max(1, 150 + int(50 * -sk[lo]))}")
        bf.append((str(k), d.isoformat(), d.isoformat(), "", w, lo, "", 0, 1 / pw, 1 / (1 - pw), 1 / pw, 1 / (1 - pw), 50))
        if d.year == 2026:
            e = lg(sk[a] - sk[b] + r.gauss(0, 0.45)) if slow else pre
            st = datetime(d.year, d.month, d.day, 14, tzinfo=U)
            px = {o: [[(st - timedelta(hours=h)).isoformat(), 1 / (q * 1.05), True] for h, q in ((20, x), (3, y), (-1, 0.99))] for o, x, y in (("121", e, pre), ("122", 1 - e, 1 - pre))}
            raw = {"trueStartTime": (st + timedelta(minutes=20)).isoformat()}
            op.execute("INSERT INTO fx VALUES (?,?,?,?,?,?)", (f"f{k}", st.isoformat(), flip(a), flip(b), f"ATP Challenger {town}, X Men Singles", json.dumps(raw)))
            op.execute("INSERT INTO px VALUES (?,?,?,?)", (f"f{k}", "pinnacle+30", 6, zlib.compress(json.dumps(px).encode())))
    db.executemany("INSERT INTO tbf VALUES (" + ",".join("?" * 13) + ")", bf)
    db.commit()
    op.commit()
    tc.fetch(db, {f"atp_{y}": (lambda v=v: HEAD + "\n" + "\n".join(v)) for y, v in lines.items()})


def test_right_answer_both_ways_and_the_lock_holds(tmp_path, capsys):
    for name, slow in (("a", True), ("b", False)):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, slow, n=16000)
        t = to.run(tmp_path / name)
        assert ("\n  PASSED" in t) == slow, t
        assert "2026-08" in t and "2026-09" not in t and "January-August" in t, t
        said = capsys.readouterr().out
        assert "archive runs to 2026-05-31" in said and "Betfair results on from there to 2026-08-31" in said, said
        every = float(t.split("every player: test ")[1].split("%")[0])
        assert -9 < every < 5


def test_asking_gives_the_same_figures_as_the_model_was_taught_on(tmp_path):
    _world(tmp_path, True, n=3000)
    ms = tc.matches(tn.connect(str(tmp_path / "tennis.sqlite")))
    plain = tc.build(ms)
    pick = [m for m in ms if m["mk"] and m["day"] > "2024"][:40]
    ask = {}
    for m in pick:
        a, b = sorted((m["w"], m["l"]))
        ask.setdefault(m["day"], []).append((m["mk"][1], a, b, m["surface"]))
    got = tc.build(ms, ask)
    assert np.allclose(got["X"], plain["X"])
    at = {i: k for k, i in enumerate(plain["id"])}
    hit = [i for i in got["asked"] if i in at]
    assert len(hit) > 30
    for i in hit:
        assert np.allclose(got["asked"][i][:9], plain["X"][at[i]][:9])     # all but the ranking, which is the last one seen
