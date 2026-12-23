from datetime import datetime

from bbbot import nightbefore as nb
from tests.test_deepdive import _build


def test_moments_are_uk_time_the_day_before():
    m = nb.moments(datetime.fromisoformat("2025-06-01T14:00:00+01:00"))
    assert [x.isoformat() for x in m[:2]] == ["2025-05-31T18:00:00+01:00", "2025-05-31T21:00:00+01:00"]
    assert m[4] == datetime.fromisoformat("2025-06-01T12:00:00+01:00")


def test_nothing_is_priced_before_the_first_change(tmp_path):
    rows = nb.load(_build(tmp_path), tmp_path)
    assert len(rows) == 6 and rows[0]["ex"] == [0.0, 0.0, 0.0, 0.0, 6.0] and round(rows[0]["first"]) == 3
    t = nb.report(rows)
    assert "9pm the night before: 0% of runners priced · 0 of 2 whole races" in t and "2 hours before: 100% of runners priced" in t


def test_value_needs_whole_races():
    r = [dict(race=f"r{k}", bsp=2.0, first=20.0, ex=[2.0, 2.0, 2.0, 2.0, 2.2], bk=[0.0] * 5) for k in range(5) for _ in range(2)]
    t = nb.report(r)
    assert "9pm the night before: 100% of runners priced · 5 of 5 whole races · book 100% · bigger than SP 0% · value -1%" in t
    assert "2 hours before: 100% of runners priced · 5 of 5 whole races · book 91% · bigger than SP 100% · value +9%" in t
