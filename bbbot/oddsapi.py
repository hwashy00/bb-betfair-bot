"""The Odds API (the-odds-api.com) v4 client."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import requests

log = logging.getLogger(__name__)
BASE = "https://api.the-odds-api.com/v4"


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class OddsApiError(RuntimeError):
    pass


class OddsApi:
    def __init__(self, api_key: str):
        if not api_key:
            raise OddsApiError("ODDS_API_KEY must be set")
        self.key = api_key
        self.session = requests.Session()
        self.remaining: str | None = None
        self.used: str | None = None
        self.last_cost: int | None = None

    def _get(self, path: str, **params):
        params["apiKey"] = self.key
        r = self.session.get(f"{BASE}{path}", params=params, timeout=15)
        self.remaining = r.headers.get("x-requests-remaining", self.remaining)
        self.used = r.headers.get("x-requests-used", self.used)
        try:
            self.last_cost = int(r.headers.get("x-requests-last", ""))
        except ValueError:
            self.last_cost = None
        if r.status_code == 401:
            raise OddsApiError("Odds API key rejected")
        if r.status_code == 429:
            raise OddsApiError("Odds API rate limit / out of credits")
        r.raise_for_status()
        return r.json()

    def sports(self) -> list[dict]:
        """List sport keys (no credit cost)."""
        return self._get("/sports")

    def events(self, sport: str) -> list[dict]:
        """Upcoming fixtures without odds (no credit cost)."""
        return self._get(f"/sports/{sport}/events", dateFormat="iso")

    def scores(self, sport: str, days_from: int = 3) -> list[dict]:
        """Recent results (2 credits per call when days_from is set)."""
        return self._get(f"/sports/{sport}/scores", daysFrom=days_from, dateFormat="iso")

    def odds(self, sport: str, bookmakers: list[str], frm: datetime | None = None, to: datetime | None = None,
             markets: str = "h2h"):
        """Featured markets (h2h, totals, spreads). Cost: 1 credit per market per 10 bookmakers listed."""
        params = dict(bookmakers=",".join(bookmakers), markets=markets, oddsFormat="decimal", dateFormat="iso")
        if frm:
            params["commenceTimeFrom"] = iso(frm)
        if to:
            params["commenceTimeTo"] = iso(to)
        return self._get(f"/sports/{sport}/odds", **params)
