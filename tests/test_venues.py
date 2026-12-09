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


def test_spain_is_not_scotland(tmp_path):
    from bbbot.football import COUNTRY
    assert COUNTRY["SP1"] == "ES" and COUNTRY["SP2"] == "ES" and COUNTRY["SC0"] == "GB"
    db = fb.connect(str(tmp_path / "f.sqlite"))
    bffb._ensure(db)
    db.execute("INSERT INTO bf_mo VALUES (" + ",".join("?" * 17) + ")",
               ("9", "2023-02-05", "x", "Barcelona v Sevilla", "Barcelona", "Sevilla", "ES", 0, *([2.0] * 9)))
    row = dict.fromkeys(fb.FIELDS)
    row.update(season="2223", div="SP1", date="2023-02-05", home="Barcelona", away="Sevilla", fthg=3, ftag=0)
    db.execute(f"INSERT INTO fb VALUES ({','.join('?' * len(fb.FIELDS))})", tuple(row[f] for f in fb.FIELDS))
    db.commit()
    assert "La Liga         linked 1/1" in bffb.link(db)


def test_overrides_beat_wrong_wikidata_match(tmp_path, monkeypatch):
    db = fb.connect(str(tmp_path / "f.sqlite"))
    row = dict.fromkeys(fb.FIELDS)
    row.update(season="2223", div="P1", date="2023-02-05", home="Uniao Madeira", away="Benfica", fthg=1, ftag=1)
    db.execute(f"INSERT INTO fb VALUES ({','.join('?' * len(fb.FIELDS))})", tuple(row[f] for f in fb.FIELDS))
    db.commit()
    monkeypatch.setattr(vn, "COUNTRY_QID", {"PT": "Q45"})
    monkeypatch.setattr(vn, "fetch_clubs", lambda s, cc: [
        {"name": "U.D. Leiria", "aliases": {"Uniao Leiria"}, "lat": 39.7, "lon": -8.8, "links": 30},
        {"name": "S.L. Benfica", "aliases": {"Benfica"}, "lat": 38.75, "lon": -9.18, "links": 150}])
    monkeypatch.setattr(vn.time, "sleep", lambda *_: None)
    vn.download(db)
    geo = vn.coords(db)
    assert geo[("PT", "Uniao Madeira")] == (32.65, -16.91)
    assert vn.km(geo[("PT", "Uniao Madeira")], geo[("PT", "Benfica")]) > 900
