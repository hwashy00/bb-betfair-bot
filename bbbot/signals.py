"""Turn a raw BetBurger value-bet response into Signal objects.

BetBurger's JSON isn't fully documented publicly, so field lookups try several
likely key names. Run `python -m bbbot dump` once and check a real response;
if a field lives under a different key, add it to the candidate lists below.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .pricing import fair_prob

VALUE_KEYS = ("value_percent", "percent", "value", "overvalue")
START_KEYS = ("started_at", "start_at", "event_start", "start_time", "starts_at")
LINK_KEYS = ("direct_link", "bookmaker_event_direct_link", "bookmaker_event_link", "link", "url")


@dataclass
class Signal:
    bb_id: str
    home: str
    away: str
    odds: float
    value_pct: float
    league: str | None = None
    sport_id: int | None = None
    bet_type: str | None = None
    bet_param: float | None = None
    bookmaker_id: int | None = None
    start_time: datetime | None = None
    links: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    p_fair: float | None = None  # set by our own scanner; overrides BetBurger value%
    outcome: str | None = None  # home | away | draw, set by our own scanner

    @property
    def p(self) -> float:
        return self.p_fair if self.p_fair is not None else fair_prob(self.odds, self.value_pct)

    @property
    def label(self) -> str:
        return f"{self.home} v {self.away} [type {self.bet_type}] @ {self.odds} (+{self.value_pct:.1f}%)"


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def _parse_time(v: Any) -> datetime | None:
    if v is None:
        return None
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            ts = float(v)
            if ts > 1e12:  # milliseconds
                ts /= 1000
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OSError):
        return None


def _value_index(payload: dict) -> dict[str, float]:
    """Some responses put value% in a separate list keyed by bet id."""
    src = payload.get("source") or {}
    items = (src.get("value_bets") if isinstance(src, dict) else None) or payload.get("value_bets") or []
    out = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        bid = it.get("bet_id") or it.get("id")
        val = _first(it, VALUE_KEYS)
        if bid is not None and val is not None:
            out[str(bid)] = float(val)
    return out


def parse_response(payload: dict) -> tuple[list[Signal], list[tuple[dict, str]]]:
    """Returns (signals, rejects) where rejects are (raw_bet, reason)."""
    signals: list[Signal] = []
    rejects: list[tuple[dict, str]] = []
    values = _value_index(payload)

    for b in payload.get("bets") or []:
        if not isinstance(b, dict):
            continue
        if b.get("is_value_bet") is False:
            continue
        bid = b.get("id")
        if bid is None:
            rejects.append((b, "no_id"))
            continue
        try:
            odds = float(b.get("koef"))
        except (TypeError, ValueError):
            rejects.append((b, "no_odds"))
            continue
        val = _first(b, VALUE_KEYS)
        if val is None:
            val = values.get(str(bid))
        if val is None:
            rejects.append((b, "no_value_pct"))
            continue
        home, away = b.get("home"), b.get("away")
        if not home or not away:
            rejects.append((b, "no_teams"))
            continue

        param = b.get("market_and_bet_type_param")
        bt = b.get("market_and_bet_type")
        signals.append(
            Signal(
                bb_id=str(bid),
                home=str(home),
                away=str(away),
                odds=odds,
                value_pct=float(val),
                league=b.get("league") or b.get("league_name"),
                sport_id=b.get("sport_id"),
                bet_type=str(bt) if bt is not None else None,
                bet_param=float(param) if param not in (None, "") else None,
                bookmaker_id=b.get("bookmaker_id"),
                start_time=_parse_time(_first(b, START_KEYS)),
                links=[str(b[k]) for k in LINK_KEYS if b.get(k)],
                raw=b,
            )
        )
    return signals, rejects
