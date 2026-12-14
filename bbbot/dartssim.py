"""Darts format simulator - exact (no random sampling), alternating throw.

Inputs: hA = chance A holds his throw (wins a leg he starts), hB = same for B. Who throws the first leg is decided
on the night (bull), so every result averages 'A first' and 'B first' 50/50.

legs format, first to n legs: throw alternates every leg.
sets format, first to n sets of first-to-`set_legs` legs: inside a set throw alternates leg by leg starting with
that set's starter; the set starter alternates set by set (PDC rules; the Worlds final-set 'two clear legs' rule
is ignored).

Every function returns the full distribution of final scores {(a, b): chance}, so match odds, handicaps,
totals and correct scores all come from the same numbers."""
from __future__ import annotations

from functools import lru_cache


def _legs(hA: float, hB: float, n: int, a_first: bool) -> dict[tuple[int, int], float]:
    """First to n legs, A throws leg 1 if a_first; throw alternates."""
    out: dict[tuple[int, int], float] = {}
    cur = {(0, 0): 1.0}
    for k in range(2 * n - 1):
        nxt: dict[tuple[int, int], float] = {}
        a_throws = (k % 2 == 0) == a_first
        p_a = hA if a_throws else 1 - hB
        for (a, b), p in cur.items():
            for (a2, b2), q in (((a + 1, b), p_a), ((a, b + 1), 1 - p_a)):
                if a2 == n or b2 == n:
                    out[(a2, b2)] = out.get((a2, b2), 0.0) + p * q
                else:
                    nxt[(a2, b2)] = nxt.get((a2, b2), 0.0) + p * q
        cur = nxt
        if not cur:
            break
    return out


def legs_match(hA: float, hB: float, n: int) -> dict[tuple[int, int], float]:
    """First to n legs, starter decided by bull (50/50)."""
    d1, d2 = _legs(hA, hB, n, True), _legs(hA, hB, n, False)
    return {k: 0.5 * d1.get(k, 0.0) + 0.5 * d2.get(k, 0.0) for k in set(d1) | set(d2)}


@lru_cache(maxsize=4096)
def _set_win(hA: float, hB: float, a_starts: bool, set_legs: int) -> float:
    d = _legs(hA, hB, set_legs, a_starts)
    return sum(p for (a, b), p in d.items() if a == set_legs)


def sets_match(hA: float, hB: float, n: int, set_legs: int = 3) -> dict[tuple[int, int], float]:
    """First to n sets (each first to set_legs legs). Set starter alternates; first set starter by bull."""
    hA, hB = round(hA, 6), round(hB, 6)
    sA = (_set_win(hA, hB, True, set_legs), _set_win(hA, hB, False, set_legs))  # A wins set if A / B starts it
    out: dict[tuple[int, int], float] = {}
    for a_first in (True, False):
        cur = {(0, 0): 1.0}
        for k in range(2 * n - 1):
            nxt: dict[tuple[int, int], float] = {}
            a_starts = (k % 2 == 0) == a_first
            p_a = sA[0] if a_starts else sA[1]
            for (a, b), p in cur.items():
                for (a2, b2), q in (((a + 1, b), p_a), ((a, b + 1), 1 - p_a)):
                    if a2 == n or b2 == n:
                        out[(a2, b2)] = out.get((a2, b2), 0.0) + 0.5 * p * q
                    else:
                        nxt[(a2, b2)] = nxt.get((a2, b2), 0.0) + p * q
            cur = nxt
            if not cur:
                break
    return out


def match_dist(hA: float, hB: float, n: int, sets: bool = False) -> dict[tuple[int, int], float]:
    return sets_match(hA, hB, n) if sets else legs_match(hA, hB, n)


# ---------------------------------------------------------------- markets from a distribution

def p_win(d) -> float:
    return sum(p for (a, b), p in d.items() if a > b)


def p_cover(d, line: float, for_a: bool) -> float:
    """Handicap: A (or B) with `line` added to his score beats the other."""
    return sum(p for (a, b), p in d.items() if ((a - b) if for_a else (b - a)) + line > 0)


def p_over(d, line: float) -> float:
    return sum(p for (a, b), p in d.items() if a + b > line)


def p_score(d, a: int, b: int) -> float:
    return d.get((a, b), 0.0)


def hold_for_match(p_match: float, n: int, sets: bool = False, throw_edge: float = 0.62) -> tuple[float, float]:
    """Hold chances (hA, hB) that give A the match chance p_match, keeping the average hold at throw_edge -
    used to turn a market price into leg chances (e.g. to compare our leg model with the market's)."""
    lo, hi = -0.45, 0.45
    for _ in range(60):
        mid = (lo + hi) / 2
        hA, hB = min(0.995, max(0.005, throw_edge + mid)), min(0.995, max(0.005, throw_edge - mid))
        if p_win(match_dist(hA, hB, n, sets)) < p_match:
            lo = mid
        else:
            hi = mid
    mid = (lo + hi) / 2
    return min(0.995, max(0.005, throw_edge + mid)), min(0.995, max(0.005, throw_edge - mid))
