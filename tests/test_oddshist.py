from datetime import datetime, timezone

from bbbot.oddshist import first_show, price_at

ODDS = [
    {"bookmaker": "A", "history": [
        {"changed_at": "2026-12-07T12:48:00+00:00", "decimal": "1.36"},
        {"changed_at": "2026-12-07T09:03:00+00:00", "decimal": "1.4"},
        {"changed_at": "2026-12-06T18:02:00+00:00", "decimal": "1.5"},
        {"changed_at": "2026-12-06T00:00:00+00:00", "decimal": "SP"}]},
    {"bookmaker": "B", "history": [
        {"changed_at": "2026-12-07T09:30:00+00:00", "decimal": "1.45"},
        {"changed_at": "2026-12-06T19:00:00+00:00", "decimal": "1.44"}]},
]


def test_price_at_and_first_show():
    assert price_at(ODDS, datetime(2026, 12, 7, 10, tzinfo=timezone.utc)) == 1.45
    assert price_at(ODDS, datetime(2026, 12, 7, 13, tzinfo=timezone.utc)) == 1.45
    assert price_at(ODDS, datetime(2026, 12, 6, 18, 30, tzinfo=timezone.utc)) == 1.5
    assert first_show(ODDS)[0] == 1.5
