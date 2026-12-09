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


def test_exchanges_left_out_of_best_bookie_price():
    from bbbot.history import bookie_prices
    from bbbot.oddshist import first_show

    odds = [{"bookmaker": "Matchbook", "history": [{"decimal": "70", "changed_at": "2026-01-01T18:00:00+00:00"}]},
            {"bookmaker": "Betfair Exchange", "history": [{"decimal": "60", "changed_at": "2026-01-01T18:00:00+00:00"}]},
            {"bookmaker": "William Hill", "history": [{"decimal": "41", "changed_at": "2026-01-01T18:05:00+00:00"}]}]
    assert first_show(odds)[0] == 41.0
    card = [{"bookmaker": "Smarkets", "decimal": "26"}, {"bookmaker": "Bet365", "decimal": "18.5"}]
    assert max(bookie_prices(card)) == (18.5, "Bet365")
