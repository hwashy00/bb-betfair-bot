from bbbot import anglelab as al
from bbbot import bffb
from bbbot import football as fb
from bbbot import venues as vn


def test_distance_and_match():
    assert 250 < vn.km((51.5549, -0.1084), (53.4631, -2.2913)) < 265  # Arsenal -> Old Trafford ≈ 258km as the crow flies
    clubs = [{"name": "Manchester United F.C.", "aliases": {"Man United"}, "lat": 53.46, "lon": -2.29, "links": 120},
             {"name": "Manchester City F.C.", "aliases": set(), "lat": 53.48, "lon": -2.2, "links": 110},
             {"name": "Plymouth Argyle F.C.", "aliases": set(), "lat": 50.38, "lon": -4.15, "links": 40}]
    c, s = vn.best_match("Man United", clubs)
    assert c["name"].startswith("Manchester United") and s >= 0.9
    c, s = vn.best_match("Plymouth", clubs)
    assert c["name"].startswith("Plymouth") and s >= 0.75


def test_rest_from_schedule():
    dates = ["2023-01-01", "2023-01-04", "2023-01-07", "2023-01-10"]
    assert al._rest(dates, "2023-01-10") == (3, 2)  # previous game 3 days ago; 2 games in the 8 days before
    assert al._rest(dates, "2023-01-01") == (None, 0)


def test_schedules_use_all_competitions(tmp_path):
    db = fb.connect(str(tmp_path / "f.sqlite"))
    bffb._ensure(db)
    row = lambda mid, day, h, a: (mid, day, day + "T15:00", f"{h} v {a}", h, a, "GB", 0, *([2.0] * 9))  # noqa: E731
    db.executemany("INSERT INTO bf_mo VALUES (" + ",".join("?" * 17) + ")", [
        row("1", "2023-01-07", "Man Utd", "Chelsea"),          # league (linked)
        row("2", "2023-01-10", "Man Utd", "Charlton"),         # cup - not in football-data
        row("3", "2023-01-14", "Chelsea", "Man Utd")])
    db.execute("INSERT INTO bf_link VALUES ('E0','2023-01-07','Man United','Chelsea','1')")
    db.commit()
    s = bffb.schedules(db, "E0")
    assert s["Man United"] == ["2023-01-07", "2023-01-10", "2023-01-14"]
    assert al._rest(s["Man United"], "2023-01-14") == (4, 2)  # the cup game counts
