"""Price refs straight from Betfair's API (alert mode) - every sport Betfair and the Odds API share.

The Odds API only carries Betfair match odds, and only for some games. With a Betfair app key
(the free delayed one is fine for phone alerts) this fills in Betfair back prices - and how much
money is available - for match odds, over/under goals and Asian handicap.
"""
from __future__ import annotations

import logging
import time

from .matcher import DRAW_NAMES, pick_event_name, pick_runner, similarity
from .scanner import Ref

log = logging.getLogger(__name__)

MATCH_ODDS = "MATCH_ODDS"
MONEY_LINE = "MONEY_LINE"
ASIAN_HANDICAP = "ASIAN_HANDICAP"

# Odds API sport key prefix -> Betfair event type id
EVENT_TYPES = {
    "soccer": "1",
    "tennis": "2",
    "cricket": "4",
    "rugbyunion": "5",
    "boxing": "6",
    "rugbyleague": "1477",
    "darts": "3503",
    "americanfootball": "6423",
    "snooker": "6422",
    "baseball": "7511",
    "basketball": "7522",
    "icehockey": "7524",
    "aussierules": "61420",
    "handball": "468328",
    "volleyball": "998917",
    "mma": "26420128",
}
WINNER_TYPES = [MATCH_ODDS, MONEY_LINE]


def sport_prefix(sport_key: str) -> str:
    return sport_key.split("_", 1)[0]
OU_LINES = [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5]


def ou_code(line: float) -> str:
    return f"OVER_UNDER_{int(round(line * 10)):02d}"


SOCCER_TYPES = [MATCH_ODDS, ASIAN_HANDICAP] + [ou_code(x) for x in OU_LINES]
MARKET_TYPES = SOCCER_TYPES  # backwards compatible name


def _has_draw(m: dict) -> bool:
    return any(name.strip().lower() in DRAW_NAMES for _, name, _ in m["runners"])


def winner_market(ref: Ref, markets: list[dict]) -> dict | None:
    """Pick the Betfair match-winner market whose shape matches Pinnacle's:
    3-way (with draw) for home/draw/away, 2-way (no draw) for home/away. MONEY_LINE preferred
    for 2-way sports where Betfair's MATCH_ODDS is a 3-way regulation-time market (ice hockey)."""
    three_way = "draw" in ref.probs
    cands = [m for m in markets if m["market_type"] in WINNER_TYPES]
    if three_way:
        cands = [m for m in cands if _has_draw(m)]
    else:
        cands = [m for m in cands if not _has_draw(m) and len(m["runners"]) == 2]
    cands.sort(key=lambda m: 0 if m["market_type"] == (MATCH_ODDS if three_way else MONEY_LINE) else 1)
    return cands[0] if cands else None


def selections_for(ref: Ref, markets: list[dict]) -> dict[str, tuple[str, int, float]]:
    """{outcome: (market_id, selection_id, handicap)} for one ref, or {} if Betfair has no match."""
    out: dict[str, tuple[str, int, float]] = {}
    if ref.market == "h2h":
        m = winner_market(ref, markets)
        if not m:
            return {}
        loose = not ref.sport.startswith("soccer")
        runners = [(sid, name) for sid, name, _ in m["runners"]]
        for oc in ref.probs:
            sid = pick_runner(runners, oc, ref.home, ref.away, loose=loose)
            if sid is not None:
                out[oc] = (m["market_id"], sid, 0.0)
        if len({sid for _, sid, _ in out.values()}) != len(out):
            return {}  # two outcomes mapped to the same runner - ambiguous, skip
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
        self._windows: dict[tuple, tuple[float, list]] = {}

    @staticmethod
    def _queries(name: str) -> list[str]:
        toks = name.split()
        qs = [name]
        if len(toks) > 1 and len(toks[-1]) >= 4:
            qs.append(toks[-1])  # surname / nickname: 'Alcaraz', 'Lakers'
        return qs

    def _window(self, etype: str, start) -> list[tuple[str, str]]:
        """All events of one sport starting within 45 min of `start` (cached 10 min per 15-min slot)."""
        slot = (etype, int(start.timestamp() // 900))
        hit = self._windows.get(slot)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        from datetime import datetime, timezone
        mid = datetime.fromtimestamp(slot[1] * 900 + 450, tz=timezone.utc)
        evs = self.bf.find_events(None, mid, window_min=53, event_type=etype)
        self._windows[slot] = (time.time(), evs)
        return evs

    def _markets_for(self, ref: Ref) -> list[dict] | None:
        hit = self._events.get(ref.event_id)
        if hit:
            at, mk = hit
            if time.time() - at < (self.HIT_TTL if mk else self.MISS_TTL):
                return mk
        mk = None
        prefix = sport_prefix(ref.sport)
        etype = EVENT_TYPES.get(prefix)
        soccer = prefix == "soccer"
        try:
            if etype:
                idx, cands = None, []
                # 1) every Betfair event of this sport around kick-off, matched on names locally:
                #    copes with 'Burgos CF' vs 'Burgos', 'Al-Zulfi FC' vs 'Al Zulfi'
                cands = self._window(etype, ref.start)
                idx = pick_event_name([n for _, n in cands], ref.home, ref.away, loose=not soccer)
                for q in ([] if idx is not None else self._queries(ref.home) + self._queries(ref.away)):
                    cands = self.bf.find_events(q, ref.start, event_type=etype)
                    idx = pick_event_name([n for _, n in cands], ref.home, ref.away, loose=not soccer)
                    if idx is not None:
                        break
                if idx is not None:
                    types = SOCCER_TYPES if soccer else WINNER_TYPES
                    mk = self.bf.event_markets(cands[idx][0], types) or None
        except Exception as e:
            log.warning("betfair lookup %s v %s: %s", ref.home, ref.away, e)
        if mk is None:
            log.info("no Betfair event for %s v %s (%s)", ref.home, ref.away, ref.sport)
        self._events[ref.event_id] = (time.time(), mk)
        return mk

    def attach(self, refs: list[Ref]) -> int:
        """Replace exchange prices on football refs with live(ish) Betfair API prices.
        Returns how many refs got Betfair prices."""
        wanted: list[tuple[Ref, dict]] = []
        for r in refs:
            if sport_prefix(r.sport) not in EVENT_TYPES:
                continue
            if not r.sport.startswith("soccer") and r.market != "h2h":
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
            r.bf_sel = {oc: (mid, sid) for oc, (mid, sid, _h) in sels.items()}
            n += 1
        return n
