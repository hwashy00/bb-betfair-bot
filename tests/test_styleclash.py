import random

from bbbot import football, styleclash, xg


def _db():
    db = football.connect(":memory:")
    xg._ensure(db)
    random.seed(3)
    teams = [f"T{i}" for i in range(12)]
    press = {t: random.uniform(7, 15) for t in teams}
    d = 0
    for yr in range(14, 26):
        season = f"{yr:02d}{yr + 1:02d}"
        for rnd in range(22):
            random.shuffle(teams)
            for i in range(0, 12, 2):
                h, a = teams[i], teams[i + 1]
                d += 1
                date = f"20{yr}-{(d // 28) % 12 + 1:02d}-{d % 28 + 1:02d}"
                date = f"{2000 + yr + d // 1000}-{d % 12 + 1:02d}-{d % 28 + 1:02d}-{d:06d}"
                # pressing makes the OPPONENT foul less and shoot less; both pressing -> more shots
                hs = max(0, random.gauss(13 + 20 / press[h] - 10 / press[a] + 15 / (press[h] * press[a]) * 10, 3))
                as_ = max(0, random.gauss(11 + 20 / press[a] - 10 / press[h] + 15 / (press[h] * press[a]) * 10, 3))
                vals = {"season": season, "div": "E0", "date": date, "home": h, "away": a, "fthg": int(hs > as_ + 2) + random.randint(0, 1), "ftag": int(as_ > hs + 2),
                        "hs": round(hs), "as_": round(as_), "hst": round(hs / 3), "ast": round(as_ / 3),
                        "hf": round(random.gauss(11, 2)), "af": round(random.gauss(11, 2)),
                        "ph": 2.2, "pd": 3.4, "pa": 3.3, "hc": round(hs / 2.5), "ac": round(as_ / 2.5),
                        "hy": random.randint(0, 4), "ay": random.randint(0, 4)}
                cols = ",".join(f'"{k}"' for k in vals)
                db.execute(f"INSERT INTO fb ({cols}) VALUES ({','.join('?' * len(vals))})", list(vals.values()))
                db.execute("INSERT INTO xg VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           ("E0", date, h, a, hs / 10, as_ / 10, hs / 11, as_ / 11, press[h], press[a], hs / 2, as_ / 2))
    return db


def test_report_runs_and_style_helps():
    out = styleclash.report(_db())
    assert "SHOTS (per team per match" in out and "M1 + style clash" in out and "BLIND check" in out
    line = next(l for l in out.splitlines() if "M1 + style clash" in l)
    assert "gap closed" in line


def test_preview():
    out = styleclash.preview(_db(), "T1", "T2")
    assert "T1 v T2" in out and "shots on target" in out


def test_without_understat():
    db = _db()
    db.execute("DELETE FROM xg")
    out = styleclash.report(db)
    assert "FOOTBALL-DATA ONLY" in out and "M1 + style clash" in out
    assert "WITHOUT" in styleclash.preview(db, "T1", "T2")


def test_links_report():
    out = styleclash.links_report(_db())
    assert "LINK TEST A" in out and "UNDERDOG SHOTS OVER" in out and "LIFT" in out


def test_similar():
    out = styleclash.similar_report(_db(), "T1", "T2", k=60, odds="1.8,3.8,4.5")
    assert "most similar past" in out and "WIN + T1 SOT OVER" in out and "closest examples" in out
