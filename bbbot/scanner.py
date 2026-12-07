"""Our own value detection: Pinnacle fair price vs live Betfair back price.

Flow per poll:
  Odds API (Pinnacle h2h) -> de-vig (power) -> fair p for home/draw/away
  -> map each fixture to its Betfair Match Odds market (cached)
  -> one batched Betfair price call for all markets
  -> EV after commission per outcome -> candidates for the engine
Optional: soft UK books from the same Odds API call -> manual value alerts.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .devig import margin, power
from .matcher import pick_event_name, pick_runner
from .oddsapi import parse_iso
from .pricing import ev_after_commission
from .signals import Signal

log = logging.getLogger(__name__)
OUTCOMES = ("home", "draw", "away", "over", "under")  # index order is stored in the ledger - don't reorder
THREE_WAY = ("home", "draw", "away")
TWO_WAY = ("home", "away")

SPORT_LABELS = {
    "soccer": "Football › Match Odds",
    "basketball": "Basketball › Moneyline",
    "americanfootball": "American Football › Moneyline",
    "icehockey": "Ice Hockey › Moneyline",
    "baseball": "Baseball › Moneyline",
    "tennis": "Tennis › Match Odds",
    "mma": "MMA › Match Odds",
    "boxing": "Boxing › Match Odds",
    "rugbyleague": "Rugby League › Match Odds",
    "rugbyunion": "Rugby Union › Match Odds",
    "cricket": "Cricket › Match Odds",
    "aussierules": "Aussie Rules › Match Odds",
    "darts": "Darts › Match Odds",
}


def sport_label(sport_key: str) -> str:
    return SPORT_LABELS.get(sport_key.split("_", 1)[0], sport_key.split("_", 1)[0].title() + " › Match Odds")


@dataclass
class Ref:
    event_id: str
    sport: str
    home: str
    away: str
    start: datetime
    probs: dict[str, float]
    ref_odds: dict[str, float]
    age_s: float
    margin: float
    softs: list[tuple[str, str, float]] = field(default_factory=list)  # (book_key, outcome, price)
    titles: dict[str, str] = field(default_factory=dict)  # book_key -> display name
    book_ages: dict[str, float] = field(default_factory=dict)  # book_key -> seconds since update
    bf_sizes: dict[str, float] = field(default_factory=dict)  # outcome -> £ available on Betfair (API only)
    bf_sel: dict[str, tuple[str, int]] = field(default_factory=dict)  # outcome -> (market_id, selection_id)
    market: str = "h2h"  # h2h | totals | spreads
    line: float | None = None  # totals: goals/points line; spreads: HOME team's handicap

    @property
    def key(self) -> str:
        """Unique id for this market. h2h keeps the bare event id (backwards compatible)."""
        return self.event_id if self.market == "h2h" else f"{self.event_id}|{self.market}|{self.line:g}"

    def selection(self, outcome: str) -> str:
        if self.market == "totals":
            return f"{outcome.title()} {self.line:g}"
        if self.market == "spreads":
            return f"{self.home} {self.line:+g}" if outcome == "home" else f"{self.away} {-self.line:+g}"
        return {"home": self.home, "away": self.away, "draw": "The Draw"}[outcome]

    def market_label(self) -> str:
        football = self.sport.startswith("soccer")
        if self.market == "totals":
            return f"Over/Under {self.line:g} Goals" if football else f"Total Points {self.line:g}"
        if self.market == "spreads":
            return "Asian Handicap" if football else "Handicap"
        return sport_label(self.sport).split(" › ", 1)[1]


@dataclass
class Candidate:
    ref: Ref
    outcome: str
    market_id: str
    selection_id: int
    price: float
    size: float
    ev: float

    def to_signal(self) -> Signal:
        p = self.ref.probs[self.outcome]
        minute = int(time.time() // 60)
        return Signal(
            bb_id=f"{self.ref.event_id}:{self.outcome}:{minute}",
            home=self.ref.home,
            away=self.ref.away,
            odds=self.price,
            value_pct=(self.price * p - 1) * 100,
            league=self.ref.sport,
            bet_type=self.outcome,
            start_time=self.ref.start,
            links=[f"betfair/market/{self.market_id}?selectionId={self.selection_id}"],
            p_fair=p,
            outcome=self.outcome,
            raw={"event_id": self.ref.event_id, "ref_odds": self.ref.ref_odds, "ref_age_s": self.ref.age_s},
        )


@dataclass
class Alert:
    ref: Ref
    outcome: str
    book: str
    price: float
    ev: float

    @property
    def key(self) -> str:
        return f"{self.ref.key}:{self.outcome}:{self.book}"

    def text(self) -> str:
        team = self.ref.selection(self.outcome)
        fair = 1 / self.ref.probs[self.outcome]
        ko = self.ref.start.strftime("%a %H:%M")
        return (f"VALUE {self.book}: {team} @ {self.price:.2f} (fair {fair:.2f}, EV {self.ev*100:+.1f}%)\n"
                f"{self.ref.home} v {self.ref.away} · {ko} UTC")


def _names(ev: dict, name: str) -> str | None:
    if name == ev["home_team"]:
        return "home"
    if name == ev["away_team"]:
        return "away"
    if name.lower() == "draw":
        return "draw"
    return None


def _is_half(line: float | None) -> bool:
    """x.5 lines only: no pushes or split (quarter) stakes."""
    return line is not None and abs((abs(line) * 2) % 2 - 1) < 1e-9


def _parse_market(ev: dict, mk: dict) -> dict:
    """{line: {outcome: price}} for one bookmaker market. Spreads lines are expressed as the HOME handicap."""
    key = mk.get("key")
    out: dict = {}
    for o in mk.get("outcomes", []):
        try:
            price = float(o["price"])
        except (KeyError, TypeError, ValueError):
            continue
        name, pt = o.get("name", ""), o.get("point")
        if key == "h2h":
            oc, line = _names(ev, name), None
        elif key == "totals":
            oc = name.lower() if name.lower() in ("over", "under") else None
            line = float(pt) if pt is not None else None
        elif key == "spreads":
            oc = _names(ev, name)
            if oc not in ("home", "away") or pt is None:
                continue
            line = float(pt) if oc == "home" else -float(pt)
        else:
            continue
        if oc is None:
            continue
        out.setdefault(line, {})[oc] = price
    return out


def _complete(market: str, prices: dict) -> tuple | None:
    ks = set(prices)
    if market == "h2h":
        return THREE_WAY if ks == set(THREE_WAY) else TWO_WAY if ks == set(TWO_WAY) else None
    if market == "totals":
        return ("over", "under") if ks == {"over", "under"} else None
    if market == "spreads":
        return ("home", "away") if ks == {"home", "away"} else None
    return None


def build_refs(ev: dict, ref_book: str, now: datetime | None = None) -> list[Ref]:
    """One Ref per (market, line) that the reference book prices, with every other book's
    price on exactly the same market and line attached."""
    now = now or datetime.now(timezone.utc)
    per_book: dict[str, dict] = {}  # book -> market -> (line_map, age)
    titles: dict[str, str] = {}
    for bk in ev.get("bookmakers", []):
        titles[bk["key"]] = bk.get("title") or bk["key"]
        for mk in bk.get("markets", []):
            ts = mk.get("last_update") or bk.get("last_update")
            age = (now - parse_iso(ts)).total_seconds() if ts else None
            per_book.setdefault(bk["key"], {})[mk.get("key")] = (_parse_market(ev, mk), age)

    refs = []
    for market, (lines, age) in per_book.get(ref_book, {}).items():
        if age is None:
            continue
        for line, prices in lines.items():
            if market != "h2h" and not _is_half(line):
                continue
            outs = _complete(market, prices)
            if not outs:
                continue
            odds = [prices[o] for o in outs]
            softs, ages = [], {}
            for book, mkts in per_book.items():
                if book == ref_book or market not in mkts:
                    continue
                b_lines, b_age = mkts[market]
                for oc, pr in b_lines.get(line, {}).items():
                    softs.append((book, oc, pr))
                if line in b_lines and b_age is not None:
                    ages[book] = b_age
            refs.append(Ref(
                event_id=ev["id"],
                sport=ev.get("sport_key", ""),
                home=ev["home_team"],
                away=ev["away_team"],
                start=parse_iso(ev["commence_time"]),
                probs=dict(zip(outs, power(odds))),
                ref_odds=dict(prices),
                age_s=age,
                margin=margin(odds),
                softs=softs,
                titles={b: titles[b] for b, _, _ in softs},
                book_ages=ages,
                market=market,
                line=line,
            ))
    return refs


def build_ref(ev: dict, ref_book: str, now: datetime | None = None) -> Ref | None:
    """Match-result Ref only (used by the automatic Betfair path)."""
    return next((r for r in build_refs(ev, ref_book, now) if r.market == "h2h"), None)


class Scanner:
    MAP_TTL_HIT = 6 * 3600
    MAP_TTL_MISS = 30 * 60

    def __init__(self, cfg, bf, api):
        self.cfg = cfg
        self.bf = bf
        self.api = api
        self._map: dict[str, tuple[float, str | None, dict[str, int]]] = {}
        self._events: dict[str, list[datetime]] = {}
        self._events_at = 0.0
        self._last_fetch: dict[str, float] = {}
        self.fetch_stats: dict[str, dict] = {}
        self.dead: set[str] = set()  # leagues auto-trim says to skip (rechecked once a day)
        self._all: list[str] = []
        self._sports_at = 0.0
        self.last_refs: list[Ref] = []

    # ---- which sports to watch ----
    def sport_list(self) -> list[str]:
        """SPORT_KEYS=all -> every in-season head-to-head sport the Odds API lists (free call, cached 6h)."""
        keys = [k.lower() for k in self.cfg.sport_keys]
        if keys in (["none"], ["off"], []):  # The Odds API switched off (OddsPapi only)
            return []
        if keys != ["all"]:
            return self.cfg.sport_keys
        if time.time() - self._sports_at > 6 * 3600 or not self._all:
            try:
                excl = {e.lower() for e in self.cfg.exclude_sports}
                self._all = [
                    sp["key"] for sp in self.api.sports()
                    if sp.get("active") and not sp.get("has_outrights")
                    and sp["key"].split("_", 1)[0] not in excl and sp["key"] not in excl
                ]
                self._sports_at = time.time()
                log.info("watching %d sports/leagues", len(self._all))
            except Exception as e:
                log.warning("sports list: %s", e)
                pass
        return self._all

    def _refresh_events(self) -> None:
        if time.time() - self._events_at <= 30 * 60:
            return
        for sp in self.sport_list():
            try:
                self._events[sp] = [parse_iso(e["commence_time"]) for e in self.api.events(sp)]
            except Exception as e:
                log.warning("events %s: %s", sp, e)
            time.sleep(0.2)
        self._events_at = time.time()

    # ---- credit-saving: only pay for odds on leagues with games soon ----
    def active_sports(self) -> list[str]:
        self._refresh_events()
        now = datetime.now(timezone.utc)
        horizon = self.cfg.lookahead_hours * 3600
        return [
            sp for sp, starts in self._events.items()
            if any(0 < (t - now).total_seconds() <= horizon for t in starts)
        ]

    def due_sports(self) -> list[str]:
        """Smart polling: fast when a game in that league kicks off soon (team news / late money),
        slow otherwise."""
        self._refresh_events()
        now = datetime.now(timezone.utc)
        horizon = self.cfg.lookahead_hours * 3600
        fast_window = self.cfg.fast_window_min * 60
        last = self._last_fetch
        due = []
        for sp, starts in self._events.items():
            ahead = [(t - now).total_seconds() for t in starts]
            ahead = [a for a in ahead if 0 < a <= horizon]
            if not ahead:
                continue
            interval = self.cfg.fast_poll_seconds if min(ahead) <= fast_window else self.cfg.slow_poll_seconds
            if sp in self.dead:
                interval = max(interval, 24 * 3600)  # dead league: one recheck a day
            if time.time() - last.get(sp, 0) >= interval - 5:
                due.append(sp)
        return due

    def fetch_refs(self, sports: list[str]) -> list[Ref]:
        now = datetime.now(timezone.utc)
        books = [self.cfg.ref_book] + list(self.cfg.alert_books)
        if self.cfg.mode == "alert" and self.cfg.exchange_book not in books:
            books.append(self.cfg.exchange_book)
        refs = []
        self.fetch_stats = {}
        for sp in sports:
            try:
                mk = self.cfg.markets_soccer if (sp.startswith("soccer") and self.cfg.markets_soccer) else self.cfg.markets
                evs = self.api.odds(sp, books, frm=now, to=now + timedelta(hours=self.cfg.lookahead_hours),
                                    markets=mk)
            except Exception as e:
                log.warning("odds %s: %s", sp, e)
                continue
            self._last_fetch[sp] = time.time()
            cost = getattr(self.api, "last_cost", None)
            if cost is None:  # estimate: 1 credit per market per 10 bookmakers
                cost = len(mk.split(",")) * -(-len(books) // 10)
            self.fetch_stats[sp] = {"credits": cost, "games": len(evs)}
            for ev in evs:
                refs.extend(build_refs(ev, self.cfg.ref_book, now))
        log.info("refs %d from %d leagues (credits left %s)", len(refs), len(sports), self.api.remaining)
        self.last_refs = refs
        return refs

    # ---- Betfair mapping (cached) ----
    def _resolve(self, r: Ref) -> tuple[str | None, dict[str, int]]:
        hit = self._map.get(r.event_id)
        if hit:
            at, mid, sels = hit
            ttl = self.MAP_TTL_HIT if mid else self.MAP_TTL_MISS
            if time.time() - at < ttl:
                return mid, sels
        mid, sels = None, {}
        try:
            cands = self.bf.search_match_odds(r.home, r.start, window_hours=0.5) or self.bf.search_match_odds(
                r.away, r.start, window_hours=0.5)
            idx = pick_event_name([c.event_name for c in cands], r.home, r.away)
            if idx is not None:
                info = cands[idx]
                for oc in OUTCOMES:
                    sel = pick_runner(info.runners, oc, r.home, r.away)
                    if sel is not None:
                        sels[oc] = sel
                if len(sels) == 3:
                    mid = info.market_id
        except Exception as e:
            log.warning("betfair map %s v %s: %s", r.home, r.away, e)
        if mid is None:
            log.info("no Betfair market for %s v %s", r.home, r.away)
        self._map[r.event_id] = (time.time(), mid, sels)
        return mid, sels

    # ---- main ----
    def evaluate(self, refs: list[Ref]) -> tuple[list[Candidate], list[dict]]:
        """Returns (candidates over MIN_EDGE, full table of every priced outcome)."""
        cfg = self.cfg
        # automatic Betfair path: football match odds only
        fresh = [r for r in refs if r.age_s <= cfg.max_ref_age_s and r.market == "h2h"
                 and set(r.probs) == set(THREE_WAY)]
        mapped = []
        for r in fresh:
            mid, sels = self._resolve(r)
            if mid:
                mapped.append((r, mid, sels))
        books = self.bf.best_backs([m for _, m, _ in mapped]) if mapped else {}
        cands, table = [], []
        for r, mid, sels in mapped:
            bk = books.get(mid)
            if not bk or bk["status"] != "OPEN" or (bk["inplay"] and not cfg.allow_inplay):
                continue
            for oc, sel in sels.items():
                if sel not in bk["runners"]:
                    continue
                price, size = bk["runners"][sel]
                p = r.probs[oc]
                ev = ev_after_commission(p, price, cfg.commission)
                row = dict(event=f"{r.home} v {r.away}", outcome=oc, fair=1 / p, bf=price, size=size, ev=ev,
                           ref_age=r.age_s, start=r.start)
                table.append(row)
                if cfg.min_edge <= ev <= cfg.max_edge:
                    cands.append(Candidate(r, oc, mid, sel, price, size, ev))
                elif ev > cfg.max_edge:
                    log.warning("ignoring suspicious edge %+.1f%% %s %s (stale/mismatch?)", ev * 100, row["event"], oc)
        cands.sort(key=lambda c: c.ev, reverse=True)
        return cands, table

    def soft_alerts(self, refs: list[Ref]) -> list[Alert]:
        """Soft-book prices beating Pinnacle fair. Manual bets only - never automated."""
        out = []
        for r in refs:
            if r.age_s > self.cfg.max_ref_age_s:
                continue
            for book, oc, price in r.softs:
                if book == self.cfg.exchange_book or oc not in r.probs:
                    continue
                ev = price * r.probs[oc] - 1  # no commission at a bookie
                if self.cfg.alert_min_edge <= ev <= self.cfg.max_edge:
                    out.append(Alert(r, oc, r.titles.get(book, book), price, ev))
        return out
