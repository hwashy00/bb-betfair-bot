import random

from bbbot import dartssim as S
from bbbot.dartshcap import _first_to


def test_equal_holds_is_independent_legs():
    # if each player's hold = 1 - other's hold (same leg chance either way) it's plain first-to-n
    d = S.legs_match(0.6, 0.4, 6)  # A wins 60% of legs whoever throws
    assert abs(sum(d.values()) - 1) < 1e-12
    assert abs(S.p_win(d) - _first_to(0.6, 6)) < 1e-9


def test_symmetry_and_markets():
    d = S.legs_match(0.62, 0.62, 6)
    assert abs(S.p_win(d) - 0.5) < 1e-12
    assert abs(S.p_cover(d, 1.5, True) - S.p_cover(d, 1.5, False)) < 1e-12
    assert abs(S.p_cover(d, -0.5, True) - S.p_win(d)) < 1e-12
    assert abs(S.p_over(d, 6.5) + d[(6, 0)] + d[(0, 6)] - 1) < 1e-12  # only 6-0 / 0-6 stay under 6.5 legs
    d2 = S.legs_match(0.7, 0.55, 6)
    assert S.p_win(d2) > 0.5 and abs(S.p_cover(d2, -1.5, True) + S.p_cover(d2, 1.5, False) - 1) < 1e-12


def test_simulation_matches_exact():
    rnd = random.Random(2)
    hA, hB, n = 0.66, 0.58, 4
    wins = 0
    for _ in range(40000):
        a_first = rnd.random() < 0.5
        sa = sb = 0
        k = 0
        while sa < n and sb < n:  # sets of first to 3 legs
            a_set_start = (k % 2 == 0) == a_first
            la = lb = 0
            j = 0
            while la < 3 and lb < 3:
                a_thr = (j % 2 == 0) == a_set_start
                if rnd.random() < (hA if a_thr else 1 - hB):
                    la += 1
                else:
                    lb += 1
                j += 1
            sa, sb = sa + (la == 3), sb + (lb == 3)
            k += 1
        wins += sa == n
    exact = S.p_win(S.sets_match(hA, hB, n))
    assert abs(wins / 40000 - exact) < 0.01


def test_hold_for_match():
    hA, hB = S.hold_for_match(0.75, 6)
    assert abs(S.p_win(S.legs_match(hA, hB, 6)) - 0.75) < 1e-6 and abs((hA + hB) / 2 - 0.62) < 1e-9
    hA, hB = S.hold_for_match(0.8, 4, sets=True)
    assert abs(S.p_win(S.sets_match(hA, hB, 4)) - 0.8) < 1e-4  # sets version rounds holds for its cache
