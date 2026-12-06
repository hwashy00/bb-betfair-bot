"""Price football refs straight from Betfair's API (alert mode).

The Odds API only carries Betfair match odds, and only for some games. With a Betfair app key
(the free delayed one is fine for phone alerts) this fills in Betfair back prices - and how much
money is available - for match odds, over/under goals and Asian handicap.
"""
from __future__ import annotations

import logging
import time

from .matcher import pick_event_name, pick_runner, similarity
from .scanner import Ref

log = logging.getLogger(__name__)

MATCH_ODDS = "MATCH_ODDS"
ASIAN_HANDICAP = "ASIAN_HANDICAP"
OU_LINES = [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5]


def ou_code(line: float) -> str:
    return f"OVER_UNDER_{int(round(line * 10)):02d}"


MARKET_TYPES = [MATCH_ODDS, ASIAN_HANDICAP] + [ou_code(x) for x in OU_LINES]


def selections_for(ref: Ref, markets: list[dict]) -> dict[str, tuple[str, int, float]]:
    """{outcome: (market_id, selection_id, handicap)} for one ref, or {} if Betfair has no match."""
    out: dict[str, tuple[str, int, float]] = {}
    if ref.market == "h2h":
        m = next((m for m in markets if m["market_type"] == MATCH_ODDS), None)
        if not m:
            return {}
        runners = [(sid, name) for sid, name, _ in m["runners"]]
        for oc in ref.probs:
            sid = pick_runner(runners, oc, ref.home, ref.away)
            if sid is not None:
                out[oc] = (m["market_id"], sid, 0.0)
    elif ref.market == "totals":
        m = next((m for m in markets if m["market_type"] == ou_code(ref.line)), None)
        if not m:
            return {}
        for sid, name, _ in m["runners"]:
            low = name.lower()
            if low.startswith("over"):
                out["over"] = (m["market_id"], sid, 0.0)
            elif low.startswith("under"):
                out["under"] = (m["market_id"], sid, 0.0)
    elif ref.market == "spreads":
        m = next((m for m in markets if m["market_type"] == ASIAN_HANDICAP), None)
        if not m:
            return {}
        want = {"home": (ref.home, ref.line), "away": (ref.away, -ref.line)}
        for oc, (team, hcap) in want.items():
            best, best_sc = None, 0.0
            for sid, name, h in m["runners"]:
                if abs(h - hcap) > 1e-9:
                    continue
                sc = similarity(name, team)
                if sc > best_sc:
                    best, best_sc = (m["market_id"], sid, h), sc
            if best and best_sc >= 0.7:
                out[oc] = best
    return out


class BetfairPrices:
    HIT_TTL = 6 * 3600
    MISS_TTL = 30 * 60

    def __init__(self, bf, exchange_book: str = "betfair_ex_uk"):
        self.bf = bf
        self.book = exchange_book
        self._events: dict[str, tuple[float, list[dict] | None]] = {}  # odds-api event id -> markets

    def _markets_for(self, ref: Ref) -> list[dict] | None:
        hit = self._events.get(ref.event_id)
        if hit:
            at, mk = hit
            if time.time() - at < (self.HIT_TTL if mk else self.MISS_TTL):
                return mk
        mk = None
        try:
            cands = self.bf.find_events(ref.home, ref.start) or self.bf.find_events(ref.away, ref.start)
            idx = pick_event_name([n for _, n in cands], ref.home, ref.away)
            if idx is not None:
                mk = self.bf.event_markets(cands[idx][0], MARKET_TYPES) or None
        except Exception as e:
            log.warning("betfair lookup %s v %s: %s", ref.home, ref.away, e)
        if mk is None:
            log.info("no Betfair event for %s v %s", ref.home, ref.away)
        self._events[ref.event_id] = (time.time(), mk)
        return mk

    def attach(self, refs: list[Ref]) -> int:
        """Replace exchange prices on football refs with live(ish) Betfair API prices.
        Returns how many refs got Betfair prices."""
        wanted: list[tuple[Ref, dict]] = []
        for r in refs:
            if not r.sport.startswith("soccer"):
                continue
            mk = self._markets_for(r)
            if not mk:
                continue
            sels = selections_for(r, mk)
            if len(sels) == len(r.probs):
                wanted.append((r, sels))
        if not wanted:
            return 0
        mids = sorted({mid for _, sels in wanted for mid, _, _ in sels.values()})
        try:
            books = self.bf.books_with_handicap(mids)
        except Exception as e:
            log.warning("betfair books: %s", e)
            return 0
        n = 0
        for r, sels in wanted:
            prices, sizes = {}, {}
            for oc, (mid, sid, h) in sels.items():
                b = books.get(mid)
                if not b or b["status"] != "OPEN" or b["inplay"]:
                    continue
                ps = b["runners"].get((sid, h))
                if ps:
                    prices[oc], sizes[oc] = ps
            if not prices:
                continue
            r.softs = [s for s in r.softs if s[0] != self.book] + [(self.book, oc, p) for oc, p in prices.items()]
            r.book_ages[self.book] = 0.0
            r.titles[self.book] = "Betfair"
            r.bf_sizes = sizes
            n += 1
        return n
