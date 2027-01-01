import sys
from datetime import datetime
from types import SimpleNamespace

import numpy as np

from bbbot import windyears as wy
from tests.test_windlog import Web, _db, _race


def _pairs(seed, wind=0.0, form=0.0, n=3000):
    r = np.random.default_rng(seed)
    a, c = r.random(n) < 0.33, r.random(n) < 0.33
    return list(zip((np.arange(n) // 2).astype(str), a, c, r.random(n) < 0.3 + wind * a + form * (a | c)))


def test_only_wind_over_and_above_form_counts():
    say = lambda p: wy.verdict(wy.repeat(p))  # noqa: E731
    assert say(_pairs(1, wind=0.2)).startswith("REAL")
    assert "no more than a good run on a calm day" in say(_pairs(2, form=0.2)) and "doesn't make another one likelier" in say(_pairs(3))
    assert "TOO FEW" in say(_pairs(4, wind=0.3, n=150)) and sum(say(_pairs(s)).startswith("REAL") for s in range(40)) <= 2


def _years(h):
    for y in (2023, 2024, 2025):
        for m in (1, 2, 3, 10, 11, 12):
            for i, d in enumerate((3, 5, 8, 10, 14, 20)):
                _race(h, f"{y}{m}{d}", f"{y}-{m:02d}-{d:02d}", "14:00", [(f"h{k}", k + 1, 100 + (i * 7 + k * 5 + m) % 17) for k in range(6)])
    _race(h, "summer", "2025-07-05", "14:00", [("h1", 1, 100)])
    _race(h, "flat", "2025-10-07", "14:00", [("h1", 1, 100)], course="Ascot", typ="Flat")
    h.commit()


def test_carries_on_newest_first_and_stops_when_told(tmp_path):
    h = _db(tmp_path)
    _years(h)
    todo_ = lambda: wy.wanted(h, "2023-01-01", "2025-12-31") if h.execute(wy.WIND) else 0  # noqa: E731
    first = todo_()
    assert len(first) == 4 and first[0][1][-1] == "2025-12-20" and all("summer" not in str(b) and b[0] == "exeter" for b in first)
    web, slept = Web(), []
    real, n = web.get, [0]

    def get(url, params=None, timeout=0):
        n[0] += 1
        if n[0] == 1:
            return SimpleNamespace(status_code=429, text="Minutely API request limit exceeded", json=dict)
        if n[0] == 4:
            return SimpleNamespace(status_code=429, text="Daily API request limit exceeded", json=dict)
        return real(url, params, timeout)
    web.get = get
    assert wy.download(h, "2023-01-01", "2025-12-31", web, slept.append) == 2 and slept[0] == 65 and len(todo_()) == 2
    assert wy.download(h, "2023-01-01", "2025-12-31", web, slept.append, now=lambda: datetime(2027, 1, 1, 17, 30)) == 2       # never during the evening list
    assert wy.download(h, "2023-01-01", "2025-12-31", web, slept.append) == 0 and not todo_()


def test_last_windy_and_the_calm_one_before_it(tmp_path):
    h = _db(tmp_path)
    for i, d in enumerate(("2024-10-01", "2024-10-02", "2024-10-03")):
        _race(h, f"o{i}", d, "14:00", [("a", 3, 100)], course="Nowhere")
    for rid, d, pos, rpr in (("c1", "2024-11-01", 1, 110), ("w1", "2024-11-05", 4, 90), ("c2", "2024-11-12", 5, 80), ("w2", "2024-11-20", 1, 112)):
        _race(h, rid, d, "14:00", [("a", pos, rpr)])
    h.commit()
    wy.download(h, "2024-11-01", "2024-12-31", Web(), lambda _s: None)
    d = wy.collect(h, "2024-11-01", "2024-12-31")
    assert d["pairs"][40.0] == [("a", False, True, True)] and d["bands"]["40mph or more"]["runs"] == 2 and d["bands"]["under 20mph"]["runs"] == 2


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    import requests
    from bbbot import __main__ as m
    h = _db(tmp_path)
    _years(h)
    monkeypatch.setattr(requests, "Session", Web)
    monkeypatch.setattr(wy, "busy", lambda _n=None: False)
    monkeypatch.setattr(wy.run, "__defaults__", ("2016-01-01", "2025-12-31", None, lambda _s: None, None))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--windyears"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "WHERE DOES WIND START TO MATTER?" in t and "40mph+ (JUDGED)" in t and "VERDICT (written down before running): " in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
    assert h.execute("SELECT COUNT(*) FROM windrun WHERE day < '2025-01-01'").fetchone()[0] > 50
