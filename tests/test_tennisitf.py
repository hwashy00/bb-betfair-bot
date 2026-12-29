import datetime
import random

from bbbot import tennis as tn
from bbbot import tennisitf as ti

HEAD = "tourney_name,surface,tourney_level,tourney_date,round,best_of,winner_name,loser_name,score,w_svpt,w_1stWon,w_2ndWon,l_svpt,l_1stWon,l_2ndWon,winner_rank,loser_rank"


def _sim(path, n=3000, seed=4):
    """Men's M15 (every match on Betfair, half of them with a stale one-sided price) and M25 (none on Betfair); a few women's W75."""
    r = random.Random(seed)
    db = tn.connect(str(path))
    db.execute("INSERT INTO tbf_link VALUES ('ATP','2016-01-01','A B.','C D.','x',2,2,2,2,5,1)")
    who = [f"{a}x {c}{d}{b}son" for a in "Ab" for b in "aeiou" for c in "BDFG" for d in "aeo"]
    men, women, bf = {}, {}, []
    for k in range(n):
        d = datetime.date(2023, 1, 2) + datetime.timedelta(days=int(k * 1400 / n))
        mon = d - datetime.timedelta(days=d.weekday())
        a, b = r.sample(who, 2)
        m15 = k % 3 > 0
        men.setdefault(mon.year, []).append(f"M{15 if m15 else 25} City{k},Hard,{15 if m15 else 25},{mon:%Y%m%d},{'Q1' if k % 4 == 0 else 'R32'},3,{a},{b},6-4 6-4,,,,,,,300,400")
        if k % 10 == 0:
            women.setdefault(mon.year, []).append(f"W75 Town{k},Clay,,{mon:%Y%m%d},R16,3,W{a},W{b},6-1 6-1,,,,,,,90,95")
        if m15:
            flip, stale = k % 2, k % 6 == 1
            px = [9.0 if stale else 1.8, 2.25, 1.6, 2.7]
            bf.append((str(k), d.isoformat(), d.isoformat(), "", b if flip else a, a if flip else b, "", flip, *((px[1], px[0], px[3], px[2]) if flip else px), 10 + k % 100))
    db.executemany("INSERT INTO tbf VALUES (" + ",".join("?" * 13) + ")", bf)
    db.commit()
    db.close()
    get = {f"atp/atp_matches_futures_{y}.csv": (lambda v=v: HEAD + "\n" + "\n".join(v)) for y, v in men.items()}
    get.update({f"wta/wta_matches_qual_itf_{y}.csv": (lambda v=v: HEAD + "\n" + "\n".join(v)) for y, v in women.items()})
    get["atp/atp_matches_2024.csv"] = lambda: 1 / 0             # a main-tour file must never be opened
    get["atp/atp_matches_futures_2009.csv"] = lambda: 1 / 0     # nor one from before FIRST
    return get


def test_counts_by_grade_and_stale_prices_dont_count(tmp_path):
    get = _sim(tmp_path / "tennis.sqlite")
    t = ti.run(tmp_path, get, range(2023, 2027))
    assert "nothing judged" in t and "MEN'S ITF" in t and "WOMEN'S ITF" in t, t
    m15 = next(x for x in t.split("\n") if x.strip().startswith("M15:"))
    m25 = next(x for x in t.split("\n") if x.strip().startswith("M25:"))
    assert "2000 matches" in m15 and "(100%)" in m15 and "priced at both times 1500 (75%)" in m15, m15   # 1 in 4 of them has a stale pair
    assert "1000 matches" in m25 and "on Betfair 0 (0%)" in m25 and "price changes" not in m25, m25
    assert "typically" in m15 and "W75 300" in t                # women's grade read from the tournament name; too few to show in full
    assert "qualifying rounds" in t and "with serve stats 0%" in t
    db = tn.connect(str(tmp_path / "tennis.sqlite"))
    assert db.execute("SELECT COUNT(*) FROM ts").fetchone()[0] == 0                      # main-tour table untouched
    n = db.execute("SELECT COUNT(*) FROM tit").fetchone()[0]
    old = {k: v for k, v in get.items() if str(datetime.date.today().year) not in k}
    boom = {k: (lambda: 1 / 0) for k in old}
    assert ti.fetch(db, boom) == "" and db.execute("SELECT COUNT(*) FROM tit").fetchone()[0] == n    # finished years are not fetched twice


def test_locked_year_gives_counts_but_no_price_move(tmp_path):
    get = _sim(tmp_path / "tennis.sqlite")
    db = tn.connect(str(tmp_path / "tennis.sqlite"))
    ti.fetch(db, get)
    a, b = ti.count(db, "tit", "ATP", 2025)["M15"], ti.count(db, "tit", "ATP", 2026)["M15"]
    assert a["move"] and b["both"] > 0 and b["move"] == []
    assert ti.grade("WTA", "", "W100 Paris") == "W100" and ti.grade("ATP", "25", "x") == "M25" and ti.grade("WTA", "PM", "Madrid") == "level 'PM'"
