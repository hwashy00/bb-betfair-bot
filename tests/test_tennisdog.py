import json

from test_tennisclash import _sim

from bbbot import tennis as tn
from bbbot import tennisdog as td


def test_passes_only_when_countering_dogs_are_missed_and_2026_is_shut(tmp_path):
    for name, clash, priced, want in (("a", True, False, "PASSED"), ("b", True, True, "FAILED"), ("c", False, False, "FAILED")):
        base = tmp_path / name
        base.mkdir()
        get, typ = _sim(base / "tennis.sqlite", clash, priced, n=50000 if name == "a" else 24000, size=2.0)
        if name == "a":     # countering pairs play longer; some lines on file
            kind = {td.tennischall._who(p): t for p, t in typ.items()}
            db = tn.connect(str(base / "tennis.sqlite"))
            td.tennischall.fetch(db, get)
            pairs = {"GRINDER", "BIG SERVER"}
            db.create_function("clash", 2, lambda w, x: {kind[td.tennischall._who(w)], kind[td.tennischall._who(x)]} == pairs)
            db.execute("UPDATE tch SET score='7-6(5) 6-7(4) 7-5' WHERE clash(winner, loser) AND tdate >= '2022'")
            rows = db.execute("SELECT market_id, day, p1, p2 FROM tbf WHERE day LIKE '2018-0%' LIMIT 300").fetchall()
            runners = [{"id": 11, "name": "Under", "hc": 22.5}, {"id": 12, "name": "Over", "hc": 22.5}]
            db.execute("UPDATE tbf SET event = p1 || ' v ' || p2")
            for i, (mid, day, a, b) in enumerate(rows):
                px = json.dumps({"11|22.5": 1.95, "12|22.5": 1.98} if i < 200 else {"12|22.5": 1.98})
                db.execute("INSERT INTO tbf_mkt VALUES (?,?,?,?,?,?,?,?,?,?)", (f"g{mid}", "COMBINED_TOTAL", day, day, f"{a} v {b}", "X", json.dumps({"runners": runners}), px, px, 4))
            db.commit()
        t = td.run(base, get)
        j = t[t.index("JUDGED:"):].split("\n")[1]
        assert j.strip().startswith(want), t
        if name == "a":
            assert "grinder over big server" in t.split("hard/grass")[0] and "big server over grinder" in t.split("hard/grass")[1].split("\n")[0]
            g = [float(x.split(": ")[1].split(" ")[0]) for x in t[t.index("3. OVERS"):].split("\n")[1:3]]
            assert g[0] > g[1] + 0.5 and g[0] > 1, t
            assert "300 with a games market" in t and "2 hours before 200, at the start 200" in t, t
            db.execute("UPDATE tch SET winner=loser, loser=winner WHERE tdate >= '2026'")
            db.execute("UPDATE tbf SET winner=1-winner, e1=1.01, e2=50 WHERE day >= '2026'")
            db.commit()
            assert td.run(base) == t
        else:
            assert "none fetched yet" in t


def test_retirements_have_no_games():
    assert td.games_of("6-4 3-1 RET") is None and td.games_of("7-6(4) 6-4") == 23
