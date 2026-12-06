"""Decide and act on each signal."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from .config import Config
from .ledger import Ledger, today_start
from .matcher import extract_ids, pick_event_name, pick_runner
from .pricing import ev_after_commission, stake_size
from .signals import Signal

log = logging.getLogger(__name__)


class Engine:
    def __init__(self, cfg: Config, bf, ledger: Ledger):
        self.cfg = cfg
        self.bf = bf
        self.ledger = ledger

    # ---- helpers ----
    def _skip(self, s: Signal, reason: str, **kw) -> None:
        log.info("SKIP %-22s %s", reason, s.label)
        self.ledger.decide(s.bb_id, "skip", reason, **kw)

    def _bankroll(self) -> float:
        return self.bf.available_balance() if self.cfg.live else self.cfg.paper_bankroll

    def _resolve(self, s: Signal, outcome: str):
        """Returns (MarketInfo, selection_id) or (None, reason)."""
        market_id, sel_from_link = extract_ids(s.links)
        if market_id:
            info = self.bf.market_by_id(market_id)
            if info is None:
                return None, "market_not_match_odds"
        else:
            cands = self.bf.search_match_odds(s.home, s.start_time) or self.bf.search_match_odds(s.away, s.start_time)
            idx = pick_event_name([c.event_name for c in cands], s.home, s.away)
            if idx is None:
                return None, "event_not_found"
            info = cands[idx]

        ids = {sid for sid, _ in info.runners}
        if sel_from_link in ids:
            return info, sel_from_link
        sel = pick_runner(info.runners, outcome, s.home, s.away)
        if sel is None:
            return None, "runner_not_found"
        return info, sel

    def _risk_ok(self, stake: float) -> str | None:
        cfg = self.cfg
        if cfg.kill_switch_on():
            return "kill_switch"
        staked, n, pnl = self.ledger.today_totals(cfg.mode)
        if cfg.live:
            try:
                pnl = self.bf.settled_profit_since(today_start(), cfg.strategy_ref)
            except Exception as e:  # fall back to ledger figure
                log.warning("cleared orders lookup failed: %s", e)
        if pnl <= -cfg.daily_loss_limit:
            return "daily_loss_limit"
        if n >= cfg.daily_max_bets:
            return "daily_max_bets"
        if staked + stake > cfg.daily_max_staked:
            return "daily_max_staked"
        return None

    # ---- main ----
    def process(self, s: Signal) -> str:
        cfg = self.cfg
        if self.ledger.seen(s.bb_id):
            return "seen"
        self.ledger.add_signal(s.bb_id, s.label, s.raw)

        if cfg.kill_switch_on():
            self._skip(s, "kill_switch")
            return "kill_switch"
        if cfg.bb_betfair_bookmaker_ids and s.bookmaker_id not in cfg.bb_betfair_bookmaker_ids:
            self._skip(s, "not_betfair")
            return "not_betfair"

        outcome = s.outcome or cfg.outcome_for(s.bet_type)
        if outcome is None:
            self._skip(s, f"unmapped_bet_type:{s.bet_type}")
            return "unmapped_bet_type"

        if s.start_time:
            mins = (s.start_time - datetime.now(timezone.utc)).total_seconds() / 60
            if mins < cfg.min_minutes_to_start and not cfg.allow_inplay:
                self._skip(s, "too_close_to_start")
                return "too_close_to_start"

        info, sel = self._resolve(s, outcome)
        if info is None:
            self._skip(s, sel)
            return sel
        mid = info.market_id
        runner = dict(info.runners).get(sel, "?")

        if self.ledger.already_bet(mid, sel, cfg.mode):
            self._skip(s, "already_bet", market_id=mid, selection_id=sel)
            return "already_bet"

        q = self.bf.quote(mid, sel)
        if q is None or q.status != "OPEN" or q.runner_status != "ACTIVE":
            self._skip(s, "market_not_open", market_id=mid, selection_id=sel)
            return "market_not_open"
        if q.inplay and not cfg.allow_inplay:
            self._skip(s, "inplay", market_id=mid, selection_id=sel)
            return "inplay"
        if q.back_price is None:
            self._skip(s, "no_back_price", market_id=mid, selection_id=sel)
            return "no_back_price"

        price = q.back_price
        if not (cfg.min_odds <= price <= cfg.max_odds):
            self._skip(s, "odds_out_of_range", market_id=mid, selection_id=sel, price=price)
            return "odds_out_of_range"

        # Re-price with the LIVE Betfair price, not BetBurger's stale one.
        p = s.p
        ev = ev_after_commission(p, price, cfg.commission)
        if ev < cfg.min_edge:
            self._skip(s, "edge_below_min", market_id=mid, selection_id=sel, price=price, ev=ev)
            return "edge_below_min"
        if ev > cfg.max_edge:
            self._skip(s, "edge_suspicious", market_id=mid, selection_id=sel, price=price, ev=ev)
            return "edge_suspicious"

        stake = stake_size(self._bankroll(), p, price, cfg.commission, cfg.kelly_mult, cfg.min_stake, cfg.max_stake)
        stake = min(stake, int(q.back_size * 100) / 100)
        if stake < cfg.min_stake:
            self._skip(s, "stake_below_min", market_id=mid, selection_id=sel, price=price, ev=ev)
            return "stake_below_min"

        if (why := self._risk_ok(stake)) is not None:
            self._skip(s, why, market_id=mid, selection_id=sel, price=price, ev=ev, stake=stake)
            return why

        row = dict(
            bb_id=s.bb_id, mode=cfg.mode, market_id=mid, selection_id=sel, runner=runner,
            event=info.event_name, p=p, ev=ev,
        )
        if not cfg.live:
            log.info("PAPER BACK %s £%.2f @ %.2f  EV %+.1f%%  (%s)", runner, stake, price, ev * 100, info.event_name)
            self.ledger.add_bet(price=price, stake=stake, bet_id=None, **row)
            self.ledger.decide(s.bb_id, "paper_bet", "", mid, sel, price, ev, stake)
            return "paper_bet"

        res = self.bf.back(mid, sel, price, stake, cfg.strategy_ref)
        if res["size_matched"] <= 0:
            self._skip(s, f"not_matched:{res['error'] or res['status']}", market_id=mid, selection_id=sel,
                       price=price, ev=ev, stake=stake)
            return "not_matched"
        log.info("BACKED %s £%.2f @ %.2f  EV %+.1f%%  bet %s", runner, res["size_matched"], res["avg_price"],
                 ev * 100, res["bet_id"])
        self.ledger.add_bet(price=res["avg_price"], stake=res["size_matched"], bet_id=res["bet_id"], **row)
        self.ledger.decide(s.bb_id, "bet", "", mid, sel, res["avg_price"], ev, res["size_matched"])
        return "bet"

    def settle(self) -> int:
        """Settle paper and live rows in the ledger once markets close."""
        done = 0
        for row in self.ledger.unsettled():
            result = self.bf.runner_result(row["market_id"], row["selection_id"])
            if result is None:
                continue
            if result == "WINNER":
                profit = row["stake"] * (row["price"] - 1) * (1 - self.cfg.commission)
            elif result == "LOSER":
                profit = -row["stake"]
            else:  # REMOVED / void
                profit = 0.0
            self.ledger.settle(row["id"], result, round(profit, 2))
            done += 1
        return done
