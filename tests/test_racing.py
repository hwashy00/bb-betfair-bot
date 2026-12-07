from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from bbbot.racing import Race, evaluate, place_probs, win_probs_from_book


def test_place_probs_sum_to_places():
    win = {i: p for i, p in enumerate([0.35, 0.2, 0.15, 0.1, 0.08, 0.07, 0.05])}
    for k in (2, 3):
        pp = place_probs(win, k)
        assert abs(sum(pp.values()) - k) < 1e-6
        assert all(pp[i] >= win[i] - 1e-12 for i in win)  # placing is at least as likely as winning
        assert all(pp[i] <= 1 for i in win)


def test_discount_lowers_favourite_place_chance_vs_harville():
    win = {i: p for i, p in enumerate([0.5, 0.2, 0.1, 0.1, 0.05, 0.05])}
    harville = place_probs(win, 3, (1, 1, 1))
    disc = place_probs(win, 3)
    assert disc[0] < harville[0] and disc[5] > harville[5]


def test_small_field_everyone_places():
    assert place_probs({1: 0.6, 2: 0.4}, 3) == {1: 1.0, 2: 1.0}


def test_win_probs_need_a_sensible_book():
    good = {1: (2.0, 100, 2.02, 100), 2: (3.0, 50, 3.05, 50), 3: (6.0, 20, 6.2, 20)}
    p = win_probs_from_book(good)
    assert p and abs(sum(p.values()) - 1) < 1e-9 and p[1] > p[2] > p[3]
    assert win_probs_from_book({1: (2.0, 5, 3.0, 5), 2: (3.0, 5, 3.1, 5)}) is None  # wide spread on a contender


def _cfg(**kw):
    base = dict(race_min_matched=10000, race_min_prob=0.15, race_min_edge=0.04, race_max_edge=0.25,
                race_min_liquidity=20, commission=0.02, paper_bankroll=500, kelly_mult=0.25, min_stake=1,
                max_stake=10)
    base.update(kw)
    return SimpleNamespace(**base)


def test_evaluate_finds_mispriced_place():
    raw = [0.3, 0.2, 0.15, 0.12, 0.09, 0.07, 0.05, 0.02]
    win_book = {i: (round(1 / q, 2), 200, round(1.02 / q, 2), 200) for i, q in enumerate(raw)}
    win = win_probs_from_book(win_book)
    fair = place_probs(win, 3)
    # place market prices everyone at fair, except horse 3 which is 20% too big
    place_book = {i: (round(1 / fair[i] * (1.2 if i == 3 else 0.97), 2), 100, None, 0) for i in win}
    race = Race("Kempton", datetime.now(timezone.utc) + timedelta(minutes=10), "1.1", "1.2", 3,
                {i: f"Horse {i}" for i in win}, 50000)
    alerts, _ = evaluate(race, win_book, place_book, _cfg())
    assert [a.sid for a in alerts] == [3]
    a = alerts[0]
    assert 0.04 <= a.ev <= 0.25 and a.stake > 0 and "to PLACE" in a.text()


def test_evaluate_skips_thin_win_market():
    race = Race("X", datetime.now(timezone.utc), "1", "2", 3, {}, 500)
    alerts, dbg = evaluate(race, {}, {}, _cfg())
    assert alerts == [] and "skip" in dbg


def test_fit_absorbs_systematic_bias_but_keeps_single_outlier():
    from bbbot.racing import fit_discount, market_place_probs

    raw = [0.3, 0.2, 0.15, 0.12, 0.09, 0.07, 0.05, 0.02]
    win = {i: q for i, q in enumerate(raw)}
    # market uses a stronger discount (0.6) than the textbook - no horse is really mispriced
    true = place_probs(win, 3, tuple(0.6 ** k for k in range(4)))
    book = {i: (round(1 / true[i] * 0.98, 3), 100, round(1 / true[i] * 1.02, 3), 100) for i in win}
    t = fit_discount(win, market_place_probs(book, 3), 3)
    assert abs(t - 0.6) < 0.05
    win_book = {i: (round(1 / q, 3), 200, round(1.01 / q, 3), 200) for i, q in enumerate(raw)}
    race = Race("Musselburgh", datetime.now(timezone.utc) + timedelta(minutes=5), "1", "2", 3,
                {i: f"H{i}" for i in win}, 60000)
    alerts, _ = evaluate(race, win_book, {i: (book[i][0], 100, book[i][2], 100) for i in win}, _cfg())
    assert alerts == []  # textbook model would have flagged the favourite here


def test_textbook_model_still_flags_what_fit_absorbs():
    from bbbot.racing import DEFAULT_LAMBDAS

    raw = [0.3, 0.2, 0.15, 0.12, 0.09, 0.07, 0.05, 0.02]
    win = {i: q for i, q in enumerate(raw)}
    true = place_probs(win, 3, tuple(0.6 ** k for k in range(4)))
    book = {i: (round(1 / true[i] * 0.98, 3), 100, round(1 / true[i] * 1.02, 3), 100) for i in win}
    win_book = {i: (round(1 / q, 3), 200, round(1.01 / q, 3), 200) for i, q in enumerate(raw)}
    race = Race("M", datetime.now(timezone.utc) + timedelta(minutes=5), "1", "2", 3, {i: f"H{i}" for i in win}, 60000)
    fitted, _ = evaluate(race, win_book, book, _cfg(), fit=True)
    textbook, _ = evaluate(race, win_book, book, _cfg(), DEFAULT_LAMBDAS, fit=False)
    assert fitted == [] and {a.sid for a in textbook} == {0, 1}  # favourites: the pattern under test
