"""Thin wrapper over betfairlightweight for the calls the bot needs."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

SOCCER_EVENT_TYPE = "1"


@dataclass
class MarketInfo:
    market_id: str
    event_name: str
    start_time: datetime | None
    runners: list[tuple[int, str]]


@dataclass
class Quote:
    status: str
    inplay: bool
    runner_status: str
    back_price: float | None
    back_size: float


class Betfair:
    KEEPALIVE_SECS = 10 * 60

    def __init__(self, username: str, password: str, app_key: str, certs_dir: str, login_mode: str = "cert"):
        import betfairlightweight
        from betfairlightweight import filters

        self.filters = filters
        self.client = betfairlightweight.APIClient(username, password, app_key=app_key, certs=certs_dir)
        self._last_keepalive = 0.0
        self.login_mode = login_mode

    # --- session ---
    def _do_login(self) -> None:
        if self.login_mode == "interactive":
            self.client.login_interactive()
        else:
            self.client.login()

    def login(self) -> None:
        self._do_login()
        self._last_keepalive = time.time()
        log.info("Betfair login ok")

    def keep_alive(self) -> None:
        if time.time() - self._last_keepalive > self.KEEPALIVE_SECS:
            try:
                self.client.keep_alive()
            except Exception:  # session expired - log in again
                log.warning("keep_alive failed, re-logging in")
                self._do_login()
            self._last_keepalive = time.time()

    # --- account ---
    def available_balance(self) -> float:
        return float(self.client.account.get_account_funds().available_to_bet_balance)

    def settled_profit_since(self, since: datetime, strategy_ref: str) -> float:
        f = self.filters
        res = self.client.betting.list_cleared_orders(
            bet_status="SETTLED",
            customer_strategy_refs=[strategy_ref],
            settled_date_range=f.time_range(from_=since.strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        return float(sum(o.profit or 0 for o in res.orders))

    # --- markets ---
    @staticmethod
    def _to_info(cat) -> MarketInfo:
        return MarketInfo(
            market_id=cat.market_id,
            event_name=cat.event.name if cat.event else "",
            start_time=cat.market_start_time.replace(tzinfo=timezone.utc) if cat.market_start_time else None,
            runners=[(r.selection_id, r.runner_name) for r in cat.runners],
        )

    def market_by_id(self, market_id: str) -> MarketInfo | None:
        f = self.filters
        cats = self.client.betting.list_market_catalogue(
            filter=f.market_filter(market_ids=[market_id]),
            market_projection=["EVENT", "RUNNER_DESCRIPTION", "MARKET_START_TIME", "MARKET_DESCRIPTION"],
            max_results=1,
        )
        if not cats:
            return None
        cat = cats[0]
        if cat.description and cat.description.market_type != "MATCH_ODDS":
            return None
        return self._to_info(cat)

    def search_match_odds(self, query: str, start: datetime | None, window_hours: float = 3) -> list[MarketInfo]:
        f = self.filters
        now = datetime.now(timezone.utc)
        if start:
            frm, to = start - timedelta(hours=window_hours), start + timedelta(hours=window_hours)
        else:
            frm, to = now - timedelta(hours=3), now + timedelta(days=7)
        cats = self.client.betting.list_market_catalogue(
            filter=f.market_filter(
                text_query=query,
                event_type_ids=[SOCCER_EVENT_TYPE],
                market_type_codes=["MATCH_ODDS"],
                market_start_time=f.time_range(
                    from_=frm.strftime("%Y-%m-%dT%H:%M:%SZ"), to=to.strftime("%Y-%m-%dT%H:%M:%SZ")
                ),
            ),
            market_projection=["EVENT", "RUNNER_DESCRIPTION", "MARKET_START_TIME"],
            max_results=25,
        )
        return [self._to_info(c) for c in cats]

    def quote(self, market_id: str, selection_id: int) -> Quote | None:
        f = self.filters
        books = self.client.betting.list_market_book(
            market_ids=[market_id],
            price_projection=f.price_projection(price_data=f.price_data(ex_best_offers=True)),
        )
        if not books:
            return None
        book = books[0]
        for r in book.runners:
            if r.selection_id == selection_id:
                atb = r.ex.available_to_back if r.ex else []
                return Quote(
                    status=book.status,
                    inplay=bool(book.inplay),
                    runner_status=r.status,
                    back_price=atb[0].price if atb else None,
                    back_size=float(atb[0].size) if atb else 0.0,
                )
        return None

    def best_backs(self, market_ids: list[str]) -> dict[str, dict]:
        """Batch best back prices. Returns {market_id: {"status", "inplay", "runners": {sel: (price, size)}}}."""
        f = self.filters
        out: dict[str, dict] = {}
        for i in range(0, len(market_ids), 40):  # EX_BEST_OFFERS weight 5 -> 40 markets per call
            books = self.client.betting.list_market_book(
                market_ids=market_ids[i : i + 40],
                price_projection=f.price_projection(price_data=f.price_data(ex_best_offers=True)),
            )
            for b in books:
                runners = {}
                for r in b.runners:
                    atb = r.ex.available_to_back if r.ex else []
                    if r.status == "ACTIVE" and atb:
                        runners[r.selection_id] = (atb[0].price, float(atb[0].size))
                out[b.market_id] = {"status": b.status, "inplay": bool(b.inplay), "runners": runners}
        return out

    # --- used by alert mode to price football markets straight from Betfair ---
    def find_events(self, query: str | None, start: datetime, window_min: float = 45,
                    event_type: str = SOCCER_EVENT_TYPE) -> list[tuple[str, str]]:
        """[(event_id, event_name)] for events matching query (None = every event) that start near `start`."""
        f = self.filters
        res = self.client.betting.list_events(
            filter=f.market_filter(
                event_type_ids=[event_type],
                text_query=query or None,
                market_start_time=f.time_range(
                    from_=(start - timedelta(minutes=window_min)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    to=(start + timedelta(minutes=window_min)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ),
            )
        )
        return [(r.event.id, r.event.name) for r in res if r.event]

    def event_markets(self, event_id: str, market_types: list[str]) -> list[dict]:
        """Markets of the given types for one event, with runners [(selection_id, name, handicap)]."""
        f = self.filters
        cats = self.client.betting.list_market_catalogue(
            filter=f.market_filter(event_ids=[event_id], market_type_codes=market_types),
            market_projection=["RUNNER_DESCRIPTION", "MARKET_DESCRIPTION"],
            max_results=100,
        )
        out = []
        for c in cats:
            mtype = c.description.market_type if c.description else ""
            out.append({
                "market_id": c.market_id,
                "market_type": mtype,
                "runners": [(r.selection_id, r.runner_name, float(r.handicap or 0)) for r in c.runners],
            })
        return out

    def books_with_handicap(self, market_ids: list[str]) -> dict[str, dict]:
        """{market_id: {"status", "inplay", "runners": {(selection_id, handicap): (price, size)}}}."""
        f = self.filters
        out: dict[str, dict] = {}
        for i in range(0, len(market_ids), 40):
            books = self.client.betting.list_market_book(
                market_ids=market_ids[i : i + 40],
                price_projection=f.price_projection(price_data=f.price_data(ex_best_offers=True)),
            )
            for b in books:
                runners = {}
                for r in b.runners:
                    atb = r.ex.available_to_back if r.ex else []
                    if r.status == "ACTIVE" and atb:
                        runners[(r.selection_id, float(r.handicap or 0))] = (atb[0].price, float(atb[0].size))
                out[b.market_id] = {"status": b.status, "inplay": bool(b.inplay), "runners": runners}
        return out

    def runner_result(self, market_id: str, selection_id: int) -> str | None:
        """WINNER / LOSER / REMOVED once the market is CLOSED, else None."""
        books = self.client.betting.list_market_book(market_ids=[market_id])
        if not books or books[0].status != "CLOSED":
            return None
        for r in books[0].runners:
            if r.selection_id == selection_id:
                return r.status
        return None

    # --- orders ---
    def back(self, market_id: str, selection_id: int, price: float, size: float, strategy_ref: str) -> dict:
        """Fill-or-kill limit back: whatever matches now stays, the rest is cancelled. Nothing left hanging."""
        f = self.filters
        instruction = f.place_instruction(
            order_type="LIMIT",
            selection_id=selection_id,
            side="BACK",
            limit_order=f.limit_order(
                size=size, price=price, persistence_type="LAPSE", time_in_force="FILL_OR_KILL"
            ),
        )
        res = self.client.betting.place_orders(
            market_id=market_id, instructions=[instruction], customer_strategy_ref=strategy_ref
        )
        rep = res.place_instruction_reports[0] if res.place_instruction_reports else None
        return {
            "status": res.status,
            "error": res.error_code or (rep.error_code if rep else None),
            "bet_id": rep.bet_id if rep else None,
            "size_matched": float(rep.size_matched or 0) if rep else 0.0,
            "avg_price": float(rep.average_price_matched or 0) if rep else 0.0,
        }
