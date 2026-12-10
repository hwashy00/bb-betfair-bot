import random

from bbbot import football as fb
from bbbot import hotunders as hu


def _db(tmp_path, rows):
    db = fb.connect(str(tmp_path / "f.sqlite"))
    ph = ",".join("?" * len(fb.FIELDS))
    db.executemany(f"INSERT OR REPLACE INTO fb ({','.join(fb.FIELDS)}) VALUES ({ph})",
                   [[r.get(f) for f in fb.FIELDS] for r in rows])
    db.commit()
    return str(tmp_path / "f.sqlite")


def test_bands_and_gradient(tmp_path):
    """Planted: hot matches (over 1.45) only produce goals 55% of the time though priced at ~67% -> unders win.
    Cold matches priced fairly. The hot band must show a profit at every book, the cold band not."""
    rnd = random.Random(2)
    rows = []
    for k in range(4000):
        hot = k % 2 == 0
        over_p = 0.55 if hot else 0.40
        ov, un = (1.45, 2.75) if hot else (2.30, 1.62)
        goals = 3 if rnd.random() < over_p else rnd.choice([0, 1, 2])
        h = goals // 2 if goals != 1 else rnd.choice([0, 1])
        yr = 2015 if k < 2000 else 2021
        rows.append(dict(season="x", div="E0" if k % 3 else "E2", date=f"{yr}-01-01T{k}", home=f"H{k}", away=f"A{k}",
                         fthg=h, ftag=goals - h, avo=ov, avco=ov, po=ov + .02, pu=un + .02, pco=ov + .02,
                         pcu=un + .02, b365u=un, b365cu=un, avu=un, avcu=un, mxu=un + .05, mxcu=un + .05))
    txt = hu.run(_db(tmp_path, rows))
    hot = txt.split("=== OPENING PRICES ===")[1].split("OVER 1.40-1.50")[1].split("OVER 2.00+")[0]
    cold = txt.split("=== OPENING PRICES ===")[1].split("OVER 2.00+ (COLD)")[1].split("HOT (over")[0]
    pin_hot = float(hot.split("\n   Pinnacle ")[1].split()[1].split("±")[0].rstrip("%"))
    pin_cold = float(cold.split("\n   Pinnacle ")[1].split()[1].split("±")[0].rstrip("%"))
    assert pin_hot > 15 and pin_cold < 5
    assert "Pinnacle fair" in hot and "BTTS no" in hot
    assert "=== CLOSING PRICES ===" in txt and "top 5 lea" in txt and "other 17 l" in txt


def test_unknown_division_and_missing_prices_skipped(tmp_path):
    rows = [dict(season="x", div="ZZ", date="2020-01-01", home="a", away="b", fthg=0, ftag=0, avo=1.3, avu=3.0),
            dict(season="x", div="E1", date="2020-01-02", home="a", away="b", fthg=0, ftag=0)]
    txt = hu.run(_db(tmp_path, rows))
    assert "· 1 matches" in txt and "OVER < 1.40" not in txt
