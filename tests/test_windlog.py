import csv
import sqlite3
import sys
from datetime import date, timedelta
from types import SimpleNamespace

from bbbot import windlog as wl
from bbbot.factors import SCHEMA


class Web:
    """Open-Meteo: a gale every day whose date is a multiple of 5, from 1pm to 5pm."""
    def __init__(self, blank=()):
        self.asked, self.blank = [], blank

    def get(self, url, params=None, timeout=0):
        self.asked.append((url, params))
        a = date.fromisoformat(params["start_date"]) if "start_date" in params else date.today() - timedelta(days=16)
        b = date.fromisoformat(params["end_date"]) if "end_date" in params else date.today()
        t, g = [], []
        for i in range((b - a).days + 1):
            d = a + timedelta(days=i)
            for h in range(24):
                t.append(f"{d}T{h:02d}:00")
                g.append(None if url == wl.ARCHIVE and str(d) in self.blank else 50.0 if d.day % 5 == 0 and 13 <= h <= 17 else 12.0)
        js = dict(hourly=dict(time=t, wind_gusts_10m=g, wind_speed_10m=g, wind_direction_10m=[225] * len(t)))
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: js)


def _db(tmp_path):
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for s in SCHEMA:
        h.execute(s)
    return h


def _race(h, rid, day, off, runs, course="Exeter", typ="Chase", region="GB"):
    h.execute("INSERT INTO races2 (race_id, date, off, course, type, region, field, dist, going, hcap) VALUES (?,?,?,?,?,?,?,19,'Good',1)", (rid, day, off, course, typ, region, len(runs)))
    h.executemany("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, rpr) VALUES (?,?,?,?,?,?,?)", [(rid, x, x.title(), p, int(p is None), (p or 1) * 2.0, r) for x, p, r in runs])


def test_the_hour_around_the_off_and_the_usual_from_before(tmp_path):
    h = _db(tmp_path)
    for i, d in enumerate(("2025-11-01", "2025-11-08", "2025-11-22")):
        _race(h, f"old{i}", d, "14:00", [("gale", 3, 100), ("calm", 2, 110), ("new", 4, 90)][:2 if i else 3])
    _race(h, "w", "2026-12-15", "2026-12-15T12:40:00+00:00", [("gale", 2, 108), ("calm", 5, 95), ("new", 3, 99), ("fell", None, None)])      # the 1 o'clock figure covers 12.40
    _race(h, "early", "2026-12-15", "11:30", [("gale2", 1, 100)])
    _race(h, "us", "2026-12-15", "2:00", [("gale3", 1, 100)], region="USA")
    _race(h, "flat", "2026-12-20", "2:00", [("gale", 1, 60)], course="Lingfield (AW)", typ="Flat")
    h.commit()
    web = Web()
    n, missed = wl.download(h, "2026-01-01", "2026-12-31", web, 0)
    assert n == 2 and not missed and len(web.asked) == 2
    wl.download(h, "2026-01-01", "2026-12-31", web, 0)
    assert len(web.asked) == 2                                                                 # nothing is fetched twice
    t = wl.build(h, "2026-01-01", "2026-12-31", str(tmp_path / "w.csv"))
    got = {(x, r): (u, d, k) for r, x, u, d, k in h.execute("SELECT race_id, horse_id, usual, diff, how FROM windrun")}
    assert got[("gale", "w")] == (100, 8, "WELL") and got[("calm", "w")] == (110, -15, "BADLY") and got[("new", "w")] == (None, None, "?") and got[("fell", "w")][2] == "BADLY"
    assert got[("gale", "flat")] == (None, None, "WELL") and len(got) == 5                      # jumps ratings don't count on the Flat; 11.30 was calm; no America
    assert "2026-12-15 Exeter · 50mph SW · 1 races, 4 runners · 1 / 2" in t and "TOO FEW TO SAY" in t and "nan" not in t
    rows = list(csv.reader(open(tmp_path / "w.csv")))
    assert len(rows) == 6 and len({len(r) for r in rows}) == 1 and rows[1][10] == "Gale"
    assert "Gale ✅ · 2 of 4 · +8 on its usual" in wl.look(h, "2026-12-15", None) and "2 runs" in wl.look(h, None, "gale")


def test_days_the_archive_hasnt_got_yet(tmp_path):
    h, d = _db(tmp_path), str(date.today() - timedelta(days=2))
    _race(h, "r", d, "14:00", [("a", 1, 100)])
    web = Web(blank=(d,))
    assert wl.download(h, d, d, web, 0)[0] == 1 and web.asked[1][0] == wl.RECENT


def test_does_it_repeat():
    from collections import Counter
    ran = {True: Counter(WELL=30, USUAL=70), False: Counter(WELL=300, USUAL=700)}
    go = lambda a, b: wl.report([], {(True, True): a, (True, False): b, (False, True): [1, 5], (False, False): [1, 5]}, ran, "a", "b", 1, 0)  # noqa: E731
    assert "YES, wind form repeats" in go([80, 200], [250, 1000]) and "NOT SHOWN" in go([55, 200], [250, 1000]) and "TOO FEW TO SAY" in go([40, 90], [250, 1000])


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    import requests
    from bbbot import __main__ as m
    from bbbot import deepdive
    h = _db(tmp_path)
    end = date.today() - timedelta(days=1)
    for i in range(300):
        d = str(end - timedelta(days=i))
        _race(h, f"r{i}", d, "14:00", [(f"h{k}", k + 1, 100 + (i * 7 + k * 3) % 13) for k in range(6)])
    h.commit()
    web, sent = Web(), []
    monkeypatch.setattr(requests, "Session", lambda: web)
    monkeypatch.setattr(wl.time, "sleep", lambda _s: None)
    monkeypatch.setattr(deepdive, "send", lambda _t, _c, p, cap, mime: sent.append((p.name, mime)) or True)
    cfg = SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), telegram_token="x", telegram_chat_id="y")
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--windlog"])
    m.cmd_rules(cfg)
    t = capsys.readouterr().out
    assert sent == [("windlog.csv", "text/csv")] and "RAN WELL IN THE WIND TWICE OR MORE" in t and "IS IT A REAL LIKING?" in t and "gone to your Telegram" in t and t.rstrip().endswith("FINISHED"), t
    day = h.execute("SELECT day FROM windrun LIMIT 1").fetchone()[0]
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--windlog", f"--day={day}"])
    m.cmd_rules(cfg)
    assert "14:00 Exeter · Chase 19f" in capsys.readouterr().out


def test_todays_runners(tmp_path, monkeypatch, capsys):
    import requests
    from bbbot import __main__ as m
    from bbbot import ownlive
    h = _db(tmp_path)
    for i, d in enumerate(("2025-11-01", "2025-11-08", "2025-11-22")):
        _race(h, f"o{i}", d, "14:00", [("gale", 3, 100)])
    _race(h, "w", "2026-12-15", "14:00", [("gale", 2, 108), ("bad", None, None)])
    h.commit()
    web = Web()
    wl.download(h, "2026-01-01", "2026-12-31", web, 0)
    wl.build(h, "2026-01-01", "2026-12-31", str(tmp_path / "w.csv"))
    rs = [dict(horse_id=x, horse=x.title(), number=str(i)) for i, x in enumerate(("bad", "gale", "never"))]
    cards = [dict(course="Exeter", region="GB", type="Chase", off_dt="2027-01-05T13:10:00+00:00", runners=rs), dict(course="Lingfield (AW)", region="GB", type="Flat", off_dt="2027-01-05T14:00:00+00:00", runners=rs),
             dict(course="Wincanton", region="GB", type="Chase", race_status="Abandoned", off_dt="2027-01-05T14:00:00+00:00", runners=rs)]
    monkeypatch.setattr(ownlive, "cards", lambda _a, _d: cards)
    monkeypatch.setattr(requests, "Session", lambda: web)
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--windlog", "--today", "--day=2027-01-05"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), racingapi_user="", racingapi_pass="", telegram_token="", telegram_chat_id=""))
    t = capsys.readouterr().out
    assert "13:10 Exeter · gusts 50mph SW forecast 💨" in t and t.index("Gale\n    ✅ 15/12/26 Exeter 14:00") < t.index("Bad\n    ❌") and "Never" not in t and "Lingfield" not in t and "Wincanton" not in t and "2 runners today" in t, t
