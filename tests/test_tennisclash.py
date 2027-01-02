import datetime
import math
import random
from unittest import mock

import bbbot.__main__ as m
from bbbot import tennis as tn
from bbbot import tennisclash as cl

HEAD = ("tourney_name,surface,tourney_level,tourney_date,round,best_of,winner_name,loser_name,score,w_svpt,w_1stWon,w_2ndWon,l_svpt,l_1stWon,l_2ndWon,"
        "w_ace,l_ace,minutes,winner_rank,loser_rank")
# hidden truth: ace rate, service won, return won, minutes a point
TRUE = {"BIG SERVER": (.13, .68, .31, .62), "GRINDER": (.03, .58, .43, .80), "QUICK RETURNER": (.04, .58, .43, .62), "SHORT POINTS": (.06, .62, .38, .60),
        "ALL-ROUNDER": (.06, .62, .38, .74)}


def _sim(path, clash, priced_in, n=24000, seed=5, size=0.9):
    """Grinders beat big servers on clay and lose to them off it (or there's no such thing); Betfair knows (priced_in) or doesn't."""
    r = random.Random(seed)
    db = tn.connect(str(path))
    db.execute("INSERT INTO tbf_link VALUES ('ATP','2016-01-01','A B.','C D.','x',2,2,2,2,5,1)")
    names = [f"{a}{b}x {c}{d}{e}son" for a in "Ab" for b in "aeiou" for c in "BDFG" for d in "aeo" for e in "kl"][:200]
    typ = {w: list(TRUE)[i % 5] for i, w in enumerate(names)}
    sk = {w: r.gauss(0, 0.6) for w in names}
    lg = lambda x: 1 / (1 + math.exp(-x))  # noqa: E731
    lines, bf = {}, []
    for k in range(n):
        d = datetime.date(2014, 1, 6) + datetime.timedelta(days=int(k * 4560 / n))      # into mid-2026
        mon = d - datetime.timedelta(days=d.weekday())
        a, b = r.sample(names, 2)
        clay = k % 2 == 0
        edge = 0.0
        if clash and {typ[a], typ[b]} == {"GRINDER", "BIG SERVER"}:
            edge = (1 if typ[a] == "GRINDER" else -1) * (1 if clay else -1) * size
        true = lg(sk[a] - sk[b] + edge)
        price = true if priced_in else lg(sk[a] - sk[b])
        if r.random() > true:
            a, b, price = b, a, 1 - price
        st = []
        for p in (a, b):
            x = TRUE[typ[p]]
            st.append((max(0, r.gauss(x[0], .015)), x[1] + r.gauss(0, .02) - (.03 if clay else 0)))
        sa = st[0][1] - (TRUE[typ[b]][2] - .38)
        sb = st[1][1] - (TRUE[typ[a]][2] - .38)
        mins = 160 * (TRUE[typ[a]][3] + TRUE[typ[b]][3]) / 2 + (8 if clay else 0)
        lines.setdefault(mon.year, []).append(
            f"City{k % 40}x{'abcdefghij'[k % 10]},{'Clay' if clay else 'Hard'},C,{mon:%Y%m%d},R{k},3,{a},{b},6-4 6-4,80,{80 * sa * .7:.2f},{80 * sa * .3:.2f},80,{80 * sb * .7:.2f},{80 * sb * .3:.2f},"
            f"{80 * st[0][0]:.2f},{80 * st[1][0]:.2f},{mins:.1f},100,120")
        flip = k % 2
        px = [1 / price, 1 / (1 - price)] * 2
        bf.append((str(k), d.isoformat(), d.isoformat(), "", b if flip else a, a if flip else b, "", flip, *((px[1], px[0], px[3], px[2]) if flip else px), 50))
    db.executemany("INSERT INTO tbf VALUES (" + ",".join("?" * 13) + ")", bf)
    db.commit()
    db.close()
    return {f"atp_{y}": (lambda v=v: HEAD + "\n" + "\n".join(v)) for y, v in lines.items()}, typ


def _verdicts(t):
    return {k: next(x for x in t.split("\n") if x.startswith(f"  {k}: ")).split(": ")[1].split(" ·")[0] for k in ("v ability", "v Betfair")}


def test_finds_a_real_clash_says_whether_betfair_knows_and_never_sees_2026(tmp_path):
    for name, clash, priced, want in (("a", True, False, ("REAL", "REAL")), ("b", True, True, ("REAL", "NOT SHOWN")), ("c", False, False, ("NOT SHOWN", "NOT SHOWN"))):
        base = tmp_path / name
        base.mkdir()
        get, typ = _sim(base / "tennis.sqlite", clash, priced)
        t = cl.run(base, get)
        v = _verdicts(t)
        assert (v["v ability"], v["v Betfair"]) == want, t
        db = tn.connect(str(base / "tennis.sqlite"))
        assert db.execute("SELECT MAX(day) FROM cstyle").fetchone()[0] < "2026"
        if name == "a":
            got = {p: s for p, s in db.execute("SELECT player, style FROM cstyle WHERE day > '2025-10' GROUP BY player")}
            big = [p for p in typ if typ[p] == "BIG SERVER" and cl.tennischall._who(p) in got]
            assert big and sum(got[cl.tennischall._who(p)] == "BIG SERVER" for p in big) > 0.9 * len(big)
            line = next(x for x in t[t.index("  CLAY"):].split("\n") if "Big server v grinder" in x)
            assert line.split("v ability ")[1].startswith("-"), line            # on clay the server comes off worse
            # wreck every 2026 result and price: not one character may change
            db.execute("UPDATE tch SET w_ace=79, winner=loser, loser=winner WHERE tdate >= '2026'")
            db.execute("UPDATE tbf SET winner=1-winner, pre1=1.01, pre2=50 WHERE day >= '2026'")
            db.commit()
            assert cl.run(base) == t
            assert "BIG SERVER" in cl.run(base, player=big[0]) and "Nobody" in cl.run(base, player="zzzz")


def test_a_style_never_uses_todays_match(tmp_path):
    get, _ = _sim(tmp_path / "tennis.sqlite", True, False, n=5000)
    db = tn.connect(str(tmp_path / "tennis.sqlite"))
    cl.tennischall.fetch(db, get)
    ms = cl.tennischall.matches(db, before=cl.LOCK, more=cl.MORE)
    a = cl.build(ms)
    last = max(x["day"] for x in ms)
    for x in ms:
        if x["day"] == last:
            x["more"][3], x["w"], x["l"] = 70.0, x["l"], x["w"]
    b = cl.build(ms)
    assert sorted(a[1]) == sorted(b[1]) and a[0][:-60] == b[0][:-60]


def test_the_command_runs():
    with mock.patch.object(m, "Config") as cfg, mock.patch("bbbot.tennisclash.run", return_value="ok") as go:
        cfg.from_env.return_value = cfg
        cfg.db_path = "/tmp/x.sqlite"
        with mock.patch.object(m.sys, "argv", ["bbbot", "tennisclash", "--player=Smith"]):
            m.main(["tennisclash", "--player=Smith"])
    assert go.call_args.kwargs["player"] == "Smith"
