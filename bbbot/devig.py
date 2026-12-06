"""Remove the bookmaker margin to get fair probabilities."""
from __future__ import annotations


def implied(odds: list[float]) -> list[float]:
    if any(o <= 1 for o in odds):
        raise ValueError("odds must be > 1")
    return [1 / o for o in odds]


def margin(odds: list[float]) -> float:
    return sum(implied(odds)) - 1


def proportional(odds: list[float]) -> list[float]:
    q = implied(odds)
    s = sum(q)
    return [x / s for x in q]


def power(odds: list[float], tol: float = 1e-10) -> list[float]:
    """Find k so that sum(q_i ** k) == 1. Takes more margin off longshots than favourites,
    which matches how books actually price (favourite-longshot bias)."""
    q = implied(odds)
    if abs(sum(q) - 1) < tol:
        return q
    lo, hi = (1.0, 10.0) if sum(q) > 1 else (0.1, 1.0)
    for _ in range(200):
        k = (lo + hi) / 2
        s = sum(x**k for x in q)
        if abs(s - 1) < tol:
            break
        if s > 1:
            lo = k
        else:
            hi = k
    p = [x**k for x in q]
    t = sum(p)
    return [x / t for x in p]
