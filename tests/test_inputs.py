import json
import sys
from datetime import date, timedelta
from types import SimpleNamespace

from bbbot import inputs as ip, ownlive, ownsp, pace
from tests.test_ownsp import _files

TODAY = date(2026, 12, 30)


def _race(day, late=False, now=False, altered=False):
    """`late`: the last 14 days' ratings weren't there when we stored them. `now`: what the feed says today."""
    n = (TODAY - day).days
    rs = [dict(horse_id=f"h{k}", performance_rating=("-" if late and n <= 14 and k < 3 and not now else str(100 + k + (3 if altered and now and k % 3 == 0 else 0))), sp_dec="5.0", ovr_btn="3", trainer_id="t", jockey_id="j",
               position=str(k + 1), **{"or": "110"}) for k in range(10)]
    return dict(race_id=f"r{day}", type="Hurdle", date=day.isoformat(), runners=rs)


class Api:
    def __init__(self, **k):
        self.k, self.asked = k, 0

    def _get(self, path, start_date=None, **_k):
        assert path == "/v1/results"
        self.asked += 1
        d = date.fromisoformat(start_date)
        if (TODAY - d).days > 365 or d == self.k.get("refuse"):
            raise RuntimeError('HTTP 422 {"detail":"Validation error - start date must be 12 months or less in the past"}')
        return dict(results=[_race(d, now=True, **{a: b for a, b in self.k.items() if a != "refuse"}), dict(race_id="flat", type="Flat", runners=[dict(horse_id="x")])])


def _stored(h, **k):
    h.execute("CREATE TABLE IF NOT EXISTS races (race_id TEXT PRIMARY KEY, day TEXT, raw TEXT)")
    for n in (*range(1, 22), 34, 339, 369):
        d = TODAY - timedelta(days=n)
        h.execute("INSERT INTO races VALUES (?,?,?)", (f"r{d}", d.isoformat(), json.dumps(_race(d, **k))))
    h.commit()


def _nums(**k):
    return [dict(dict(name=c, n=(500, 400), was=0.9, now=0.9, mean=(1.0, 1.0), moved=0.0, counts=0.02), **k.get(c.replace(" ", "_"), {})) for c in ownsp.BASE + ["hurdle"] + ownsp.MORE]


def test_ratings_late_or_altered(tmp_path, monkeypatch):
    monkeypatch.setattr(ip.time, "sleep", lambda *_a: None)
    for i, (k, late, alt) in enumerate(((dict(late=True), "YES", "NO"), (dict(altered=True), "NO", "YES"), ({}, "NO", "NO"))):
        (tmp_path / str(i)).mkdir()
        _f, h = _files(tmp_path / str(i))
        _stored(h, **k)
        api = Api(**k)
        t = ip.report(ip.again(h, api, TODAY), _nums())
        assert f"TURN UP LATE: {late}" in t and f"GET CHANGED AFTERWARDS: {alt}" in t and "nothing out of the ordinary" in t and api.asked == 23, t      # only days we have are asked for
        assert "1 to 7 days ago (70 runners, 0 we never got)" in t and h.execute("SELECT COUNT(*) FROM races").fetchone()[0] == 24 and "about 11 months ago (10 runners" in t
        if late == "YES":
            assert "stored for 70%, there now for 100%" in t
        if alt == "YES":
            assert "(40%), by 3.0 on average" in t


def test_one_day_refused_loses_only_that_day(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ip.time, "sleep", lambda *_a: None)
    _f, h = _files(tmp_path)
    _stored(h)
    o = ip.again(h, Api(refuse=TODAY - timedelta(days=3)), TODAY)
    assert o[ip.GROUPS[0]]["runners we never got"][0] == 60 and "2026-12-27: the feed wouldn't say (HTTP 422" in capsys.readouterr().out


def test_no_ratings_found_is_not_a_no(tmp_path, monkeypatch):
    """30 Dec: looked under the wrong name, found 0% then and now, and said NO twice."""
    monkeypatch.setattr(ip.time, "sleep", lambda *_a: None)
    _f, h = _files(tmp_path)
    _stored(h)
    monkeypatch.setattr(ip, "_get", lambda r, k: None if k == "rpr" else ip._v(r.get(k)))
    t = ip.report(ip.again(h, Api(), TODAY), _nums())
    assert t.count("CANNOT TELL") == 2
    assert ip._v("-") is None and ip._v("101") == 101.0


def test_a_number_that_has_changed_is_named():
    t = ip.report({g: {w: [0] * 5 for w in [x for x, _ in ip.WHAT] + ["runners we never got"]} for g in ip.GROUPS},
                  _nums(last_RPR_v_mark=dict(now=0.7, counts=0.1), days_off=dict(moved=0.3, mean=(40.0, 60.0))))
    assert "last Racing Post rating against today's mark: there for 90% -> 70%" in t and "SINCE LAST YEAR: 2 of" in t and "nothing out of the ordinary" not in t and "nothing stored" in t
    assert t.index("last Racing Post rating") < t.index("counts for 2% of our price")


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    f, h = _files(tmp_path)
    _stored(h, late=True)
    for y in (2025, 2026):
        for r in range(40):
            rid = f"{y}_{r}"
            h.execute("INSERT INTO races2 (race_id, date, off, type, region) VALUES (?,?,?,'Hurdle','GB')", (rid, f"{y}-11-{1 + r % 28:02d}", ""))
            for k in range(5):
                h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, f"q{k}", k + 1))
                f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, cls, age, wt) VALUES (?,?,?,'Ayr','H',1,5,?,?,?)", (rid, f"q{k}", f"{y}-11-{1 + r % 28:02d}", 9 if r else 7, 5 + k % 3, 150 if y == 2025 or k else None))
    f.commit()
    h.commit()
    monkeypatch.setattr(ip.time, "sleep", lambda *_a: None)
    monkeypatch.setattr(ip, "date", type("D", (date,), {"today": classmethod(lambda c: TODAY)}))
    monkeypatch.setattr(pace, "RacingApi", lambda *_a: Api(late=True))
    monkeypatch.setattr(ownlive, "model", lambda *_a: {"trees": "nonsense"})
    monkeypatch.setattr(sys, "argv", ["bbbot", "ownlive", "--inputs"])
    m.cmd_ownlive(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), racingapi_user="u", racingapi_pass="p", telegram_token="", telegram_chat_id=""))
    t = capsys.readouterr().out
    assert "TURN UP LATE: YES" in t and "195 horses last year, 195 this" in t and "weight (lb): there for 100% -> 80%" in t and t.rstrip().endswith("FINISHED"), t
