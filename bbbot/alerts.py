"""Alert mode: find Betfair Exchange value from the Odds API feed and send it to your phone.

Needs no Betfair API key - both Pinnacle and Betfair Exchange prices come from the Odds API.
You place the bet yourself, so every alert says the lowest odds still worth taking.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from .pricing import ev_after_commission, stake_size
from .scanner import OUTCOMES, Ref, sport_label

log = logging.getLogger(__name__)


def min_odds_for_edge(p: float, edge: float, commission: float) -> float:
    """Lowest back odds where EV after commission still >= edge."""
    return 1 + (edge + 1 - p) / (p * (1 - commission))


@dataclass
class BetAlert:
    ref: Ref
    outcome: str
    price: float
    ev: float
    min_odds: float
    stake: float

    @property
    def key(self) -> str:
        return f"{self.ref.event_id}:{self.outcome}"

    @property
    def selection(self) -> str:
        return {"home": self.ref.home, "away": self.ref.away, "draw": "The Draw"}[self.outcome]

    def text(self) -> str:
        fair = 1 / self.ref.probs[self.outcome]
        ko = self.ref.start.strftime("%a %d %b %H:%M")
        stake = f"£{self.stake:.2f}" if self.stake else "below min stake"
        return (
            f"🟢 BACK {self.selection} @ {self.price:.2f}\n"
            f"Take {self.min_odds:.2f} or better · don't bet below\n"
            f"Fair {fair:.2f} · EV {self.ev * 100:+.1f}% after commission\n"
            f"Stake {stake}\n"
            f"{self.ref.home} v {self.ref.away} · KO {ko} UTC\n"
            f"Betfair Exchange › {sport_label(self.ref.sport)}"
        )


def exchange_alerts(refs: list[Ref], cfg) -> list[BetAlert]:
    out = []
    for r in refs:
        if r.age_s > cfg.max_ref_age_s:
            continue
        ex_age = r.book_ages.get(cfg.exchange_book)
        if ex_age is None or ex_age > cfg.max_exchange_age_s:
            continue
        mins_to_ko = (r.start.timestamp() - time.time()) / 60
        if mins_to_ko < cfg.min_minutes_to_start:
            continue
        prices = {oc: pr for bk, oc, pr in r.softs if bk == cfg.exchange_book}
        for oc in r.probs:
            price = prices.get(oc)
            if not price or not (cfg.min_odds <= price <= cfg.max_odds):
                continue
            p = r.probs[oc]
            ev = ev_after_commission(p, price, cfg.commission)
            if ev > cfg.max_edge:
                log.warning("ignoring suspicious edge %+.1f%% %s v %s %s", ev * 100, r.home, r.away, oc)
                continue
            if ev < cfg.min_edge:
                continue
            stake = stake_size(cfg.paper_bankroll, p, price, cfg.commission, cfg.kelly_mult,
                               cfg.min_stake, cfg.max_stake)
            out.append(BetAlert(r, oc, price, ev, min_odds_for_edge(p, cfg.min_edge, cfg.commission), stake))
    out.sort(key=lambda a: a.ev, reverse=True)
    return out


def record_alert(ledger, a: BetAlert) -> bool:
    """Log the alert as a notional bet at the alerted price so report/CLV work. False if already logged."""
    if ledger.already_bet(a.ref.event_id, OUTCOMES.index(a.outcome), "alert"):
        return False
    ledger.add_bet(
        bb_id=f"{a.ref.event_id}:{a.outcome}:{int(time.time() // 60)}",
        mode="alert",
        market_id=a.ref.event_id,
        selection_id=OUTCOMES.index(a.outcome),
        runner=a.selection,
        event=f"{a.ref.sport}|{a.ref.home} v {a.ref.away}",
        price=a.price,
        stake=a.stake or 1.0,
        p=a.ref.probs[a.outcome],
        ev=a.ev,
    )
    return True


def result_from_score(game: dict) -> str | None:
    """home / draw / away from an Odds API /scores entry, or None if not finished."""
    if not game.get("completed") or not game.get("scores"):
        return None
    s = {x["name"]: float(x["score"]) for x in game["scores"]}
    h, a = s.get(game["home_team"]), s.get(game["away_team"])
    if h is None or a is None:
        return None
    return "home" if h > a else "away" if a > h else "draw"


def settle_alerts(ledger, api, commission: float) -> int:
    """Settle mode=alert rows using the Odds API scores endpoint (2 credits per league checked)."""
    rows = [r for r in ledger.unsettled() if r["mode"] == "alert"]
    by_sport: dict[str, list] = {}
    for r in rows:
        sport = (r["event"] or "").split("|", 1)[0]
        if sport:
            by_sport.setdefault(sport, []).append(r)
    done = 0
    for sport, items in by_sport.items():
        try:
            games = {g["id"]: g for g in api.scores(sport, days_from=3)}
        except Exception as e:
            log.warning("scores %s: %s", sport, e)
            continue
        for r in items:
            g = games.get(r["market_id"])
            res = result_from_score(g) if g else None
            if res is None:
                continue
            won = OUTCOMES[r["selection_id"]] == res
            profit = r["stake"] * (r["price"] - 1) * (1 - commission) if won else -r["stake"]
            ledger.settle(r["id"], "WINNER" if won else "LOSER", round(profit, 2))
            done += 1
    return done
