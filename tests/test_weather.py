import itertools
import random
import sqlite3
import string
from datetime import date
from types import SimpleNamespace

from bbbot import weather


def test_course_key():
    assert weather.course_key("Bangor-on-Dee") == "bangor" and weather.course_key("Newcastle (AW)") == "newcastle"
    assert weather.course_key("Great Yarmouth") == "yarmouth" and weather.course_key("The Curragh") == "curragh"
    assert weather.course_key("Chelmsford City") == "chelmsford" and weather.course_key("Ffos Las") == "ffoslas"
    assert weather.course_key("Nowhere Park") is None


def test_windows():
    hours = [f"2026-01-0{d}T{h:02d}:00" for d in (1, 2, 3) for h in range(24)]
    mm = [1.0 if (h.startswith("2026-01-02T2") or h.startswith("2026-01-03T0")) else 0.0 for h in hours]
    w = weather.windows(hours, mm)
    assert w["2026-01-03"][0] == 14.0  # 18:00 on the 2nd -> 14:00 on the 3rd


class FakeSession:
    def get(self, url, params, timeout):
        a, b = date.fromisoformat(params["start_date"]), date.fromisoformat(params["end_date"])
        days = [date.fromordinal(o).isoformat() for o in range(a.toordinal(), b.toordinal() + 1)]
        hours = [f"{d}T{h:02d}:00" for d in days for h in range(24)]
        key = "precipitation" if "archive" in url else "precipitation_previous_day1"
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                               json=lambda: {"hourly": {"time": hours, key: [0.5] * len(hours)}})


def test_download_and_rain_report(monkeypatch, tmp_path):
    monkeypatch.setattr(weather, "COURSES", {"kelso": (55.6, -2.4)})
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    db = sqlite3.connect(":memory:")
    h = SimpleNamespace(db=db)
    n = weather.download(h, date(2024, 1, 1), date(2024, 3, 31), session=FakeSession())
    assert n > 80
    row = db.execute("SELECT rain_on, rain_48, fc_on FROM weather WHERE day='2024-02-10'").fetchone()
    assert row == (10.0, 24.0, 10.0)
    # rain report on synthetic races
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT, going TEXT, region TEXT, hcap INTEGER)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse_id TEXT, horse TEXT, pos INTEGER, nf INTEGER, ovr REAL)")
    db.execute("CREATE TABLE bfhist (day TEXT, venue TEXT, name TEXT, p10am REAL, a10am REAL, p10 REAL, a10 REAL,"
               " bsp REAL, won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=3)]
    rng = random.Random(2)
    k = 0
    for d in range(1, 60):
        day = date.fromordinal(date(2024, 1, 3).toordinal() + d).isoformat()
        rid = f"r{k}"
        k += 1
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?,?,?)", (rid, day, "Kelso", "Hurdle",
                                                                  "Soft" if d % 2 else "Good", "GB", 1))
        w = rng.randrange(8)
        for hz in range(8):
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?)", (rid, f"h{hz}", f"{tags[hz]} horse",
                                                                 1 if hz == w else 5, 0, 0 if hz == w else 20))
            db.execute("INSERT INTO bfhist VALUES (?,?,?,?,?,?,?,?,?)", (day, "Kelso", f"{tags[hz]} horse", 8.0, 5,
                                                                         8.0, 1, 8.0, int(hz == w)))
    t = weather.run_rain(h)
    assert "RAIN AFTER THE GOING" in t and "10-20mm" in t and "FORECAST THE DAY BEFORE" in t


def test_nr_pace_report():
    rng = random.Random(3)
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE races2 (race_id TEXT, date TEXT, course TEXT, type TEXT)")
    db.execute("CREATE TABLE runs (race_id TEXT, horse TEXT, style TEXT)")
    db.execute("CREATE TABLE bflate (market_id TEXT, day TEXT, venue TEXT, name TEXT, p10 REAL, a10 REAL, bsp REAL,"
               " won INTEGER)")
    tags = ["".join(t) for t in itertools.product(string.ascii_lowercase, repeat=4)]
    names = iter(tags)
    for r in range(400):
        day = ["2025-02-01", "2025-03-01"][r % 2]
        horses = [next(names) for _ in range(7)]
        sty = ["F", "P", "M", "H", "H", "M", "P"]
        for i, (nm, st) in enumerate(zip(horses, sty)):
            for j in range(3):  # past runs with styles
                db.execute("INSERT INTO races2 VALUES (?,?,?,?)", (f"p{r}{i}{j}", f"2024-0{j + 1}-01", "X", "Hurdle"))
                db.execute("INSERT INTO runs VALUES (?,?,?)", (f"p{r}{i}{j}", nm, st))
        db.execute("INSERT INTO races2 VALUES (?,?,?,?)", (f"t{r}", day, "Kelso", "Hurdle"))
        w = rng.randrange(1, 7)
        for i, nm in enumerate(horses):
            won = -1 if (i == 0 and r % 2 == 0) else int(i == w)
            db.execute("INSERT INTO bflate VALUES (?,?,?,?,?,?,?,?)",
                       (f"m{r}", day, "Kelso", nm, None if won == -1 else 6.0, 1, None if won == -1 else 6.0, won))
    t = weather.run_nr(SimpleNamespace(db=db))
    assert "NON-RUNNERS CHANGING THE PACE" in t and "NONE left in the race" in t and "held up" in t


def test_download_resumes(monkeypatch):
    monkeypatch.setattr(weather, "COURSES", {"kelso": (55.6, -2.4)})
    monkeypatch.setattr(weather.time, "sleep", lambda s: None)
    db = sqlite3.connect(":memory:")
    h = SimpleNamespace(db=db)
    calls = []

    class S(FakeSession):
        def get(self, url, params, timeout):
            calls.append(url)
            return super().get(url, params, timeout)
    weather.download(h, date(2023, 1, 1), date(2023, 12, 31), session=S())
    first = len(calls)
    weather.download(h, date(2023, 1, 1), date(2023, 12, 31), session=S())
    assert len(calls) == first  # second run skips what is stored
