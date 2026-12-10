import datetime
import random
import string

from bbbot import tennis as tn
from bbbot import tennismodel as tm


def test_point_maths():
    assert abs(tm.game(0.6) - 0.7357) < 1e-3 and tm.game(0.5) == 0.5
    assert abs(tm.match_win(0.65, 0.65, 3) - 0.5) < 1e-9
    assert tm.match_win(0.67, 0.63, 5) > tm.match_win(0.67, 0.63, 3) > 0.5


def _sim(tmp_path, lazy_market=True, n=14000):
    """60 players with a hidden skill that sets their serve/return point chances. Outcomes follow the point maths.
    lazy_market: the bookies only price half the skill gap -> our point model should find value."""
    rnd = random.Random(11)
    db = tn.connect(str(tmp_path / "t.sqlite"))
    sn = [a + b for a in string.ascii_lowercase[:10] for b in string.ascii_lowercase[:6]]
    pl = [dict(sk=f"Pl {s.title()}", td=f"{s.title()} P.", s=rnd.gauss(0, 1)) for s in sn]
    ts, od = [], []
    d0 = datetime.date(2012, 1, 2)
    for k in range(n):
        d = d0 + datetime.timedelta(days=k // 4)
        a, b = rnd.sample(range(len(pl)), 2)
        pa, pb = 0.63 + 0.03 * pl[a]["s"], 0.63 + 0.03 * pl[b]["s"]
        true = tm.match_win(round(pa, 3), round(pb, 3), 3)
        mkt = 0.5 + 0.5 * (true - 0.5) if lazy_market else true
        a_won = rnd.random() < true
        w, lo = (a, b) if a_won else (b, a)
        pw_, pl_ = (pa, pb) if a_won else (pb, pa)
        sv = 70
        w_sw = sum(rnd.random() < pw_ for _ in range(sv))
        l_sw = sum(rnd.random() < pl_ for _ in range(sv))
        ts.append(("ATP", d.isoformat(), f"T{k // 30}", "Hard", "A", f"R{k}", 3, pl[w]["sk"], pl[lo]["sk"],
                   "6-4 6-4", sv, w_sw * 0.7, w_sw * 0.3, sv, l_sw * 0.7, l_sw * 0.3, 3, 2, 5, 3,
                   7, 2, 45, 10, 6, 2, 45, 10, 185, 185, "R", "R", 10, 20, 90))
        mw = mkt if a_won else 1 - mkt
        od.append(("ATP", d.isoformat(), f"T{k}", "Hard", "ATP250", f"R{k}", pl[w]["td"], pl[lo]["td"], "Completed",
                   round(0.97 / mw, 3), round(0.97 / (1 - mw), 3), round(0.98 / mw, 3), round(0.98 / (1 - mw), 3),
                   round(1 / mw, 3), round(1 / (1 - mw), 3), round(0.96 / mw, 3), round(0.96 / (1 - mw), 3)))
    db.executemany(f"INSERT OR REPLACE INTO ts ({tn.TS_COLS}) VALUES (" + ",".join("?" * 35) + ")", ts)
    db.executemany("INSERT OR REPLACE INTO todds VALUES (" + ",".join("?" * 17) + ")", od)
    db.commit()
    return str(tmp_path / "t.sqlite")


def _ll(txt):
    line = txt.split("log loss (lower = better): ")[1].split("\n")[0]
    return {k: float(v) for k, v in (p.split() for p in line.split(" · "))}


def test_finds_value_when_market_is_lazy(tmp_path):
    txt = tm.run(_sim(tmp_path))
    ll = _ll(txt)
    assert ll["own"] < ll["market"] and ll["blend"] < ll["market"]
    z = float(txt.split("points_model ")[1].split()[0])
    assert z > 2
    blend = txt.split(" BLEND - back")[1]
    pin = [ln for ln in blend.splitlines() if "Pinnacle" in ln and ("fav" in ln or "dog" in ln)]
    rois = [float(ln.split(" n")[1].split()[1].split("±")[0].rstrip("%")) for ln in pin]
    assert max(rois) > 5


def test_sharp_market_blend_adds_little(tmp_path):
    txt = tm.run(_sim(tmp_path, lazy_market=False))
    ll = _ll(txt)
    assert ll["blend"] <= ll["own"] + 0.002  # never much worse than own
    assert abs(ll["blend"] - ll["market"]) < 0.01
