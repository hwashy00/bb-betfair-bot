"""EV and stake maths, all after Betfair commission on net winnings."""
from __future__ import annotations

import math


def fair_prob(odds: float, value_pct: float) -> float:
    """BetBurger value% = (odds * p - 1) * 100  =>  p = (1 + value%/100) / odds."""
    if odds <= 1:
        raise ValueError("odds must be > 1")
    return (1 + value_pct / 100.0) / odds


def net_odds(odds: float, commission: float) -> float:
    """Profit per £1 if it wins, after commission."""
    return (odds - 1) * (1 - commission)


def ev_after_commission(p: float, odds: float, commission: float) -> float:
    """Expected profit per £1 staked."""
    return p * net_odds(odds, commission) - (1 - p)


def kelly_fraction(p: float, odds: float, commission: float) -> float:
    b = net_odds(odds, commission)
    if b <= 0:
        return 0.0
    return max(0.0, (b * p - (1 - p)) / b)


def stake_size(
    bankroll: float,
    p: float,
    odds: float,
    commission: float,
    kelly_mult: float,
    min_stake: float,
    max_stake: float,
) -> float:
    """Fractional Kelly, capped, rounded down to pence. Returns 0 if below min stake."""
    raw = bankroll * kelly_mult * kelly_fraction(p, odds, commission)
    raw = min(raw, max_stake)
    s = math.floor(round(raw * 100, 6)) / 100
    return s if s >= min_stake else 0.0
