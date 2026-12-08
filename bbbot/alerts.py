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


# Minutes before the start that line-ups / key team news are usually out
NEWS_MINUTES = {"soccer": 65, "americanfootball": 95, "icehockey": 60, "basketball": 35}


def news_phase(sport: str, start, now=None) -> str:
    """'after' (team news should be out), 'before', or 'n/a' for sports without a fixed news time."""
    mins = NEWS_MINUTES.get(sport.split("_", 1)[0])
    if mins is None:
        return "n/a"
    now = now or time.time()
    to_start = (start.timestamp() - now) / 60
    return "after" if to_start <= mins else "before"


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
    available: float | None = None  # £ on Betfair at this price (Betfair API only)
    phase: str = "n/a"  # before / after team news

    @property
    def key(self) -> str:
        return f"{self.ref.key}:{self.outcome}"

    @property
    def selection(self) -> str:
        return self.ref.selection(self.outcome)

    def text(self) -> str:
        fair = 1 / self.ref.probs[self.outcome]
        ko = self.ref.start.strftime("%a %d %b %H:%M")
        stake = f"£{self.stake:.2f}" if self.stake else "below min stake"
        if self.available is not None:
            stake += f" · £{self.available:.0f} available"
        return (
            f"🟢 BACK {self.selection} @ {self.price:.2f}\n"
            f"Take {self.min_odds:.2f} or better · don't bet below\n"
            f"Fair {fair:.2f} · EV {self.ev * 100:+.1f}% after commission\n"
            f"Stake {stake}\n"
            f"{self.ref.home} v {self.ref.away} · KO {ko} UTC\n"
            + {"before": "🕐 Before line-ups – team news could move this\n",
               "after": "✅ After line-ups\n"}.get(self.phase, "") +
            f"Betfair Exchange › {sport_label(self.ref.sport).split(' › ')[0]} › {self.ref.market_label()}"
            + (f"\n⚠️ Big edge ({self.ev * 100:.0f}%) on a main line is unusual – CHECK Pinnacle's price "
               f"for {self.selection} first; if it's near {self.price:.2f}, skip (data/line error)"
               if self.ev > 0.08 else "")
            + f"\nPinnacle shown in feed: {self.ref.ref_odds.get(self.outcome, 0):.2f}"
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
            avail = r.bf_sizes.get(oc)
            if avail is not None:
                if avail < cfg.min_stake:
                    continue  # nothing really there to back
                stake = min(stake, int(avail * 100) / 100)
            phase = news_phase(r.sport, r.start)
            if cfg.after_news_only and phase == "before":
                continue
            out.append(BetAlert(r, oc, price, ev, min_odds_for_edge(p, cfg.min_edge, cfg.commission), stake, avail,
                                phase))
    out.sort(key=lambda a: a.ev, reverse=True)
    return out


def record_alert(ledger, a: BetAlert) -> bool:
    """Log the alert as a notional bet at the alerted price so report/CLV work. False if already logged."""
    bf_ref = "/".join(map(str, a.ref.bf_sel[a.outcome])) if a.outcome in a.ref.bf_sel else None
    if ledger.already_bet(a.ref.key, OUTCOMES.index(a.outcome), "alert") or ledger.already_bf(bf_ref, "alert"):
        return False
    ledger.add_bet(
        bb_id=f"{a.ref.key}:{a.outcome}:{int(time.time() // 60)}",
        mode="alert",
        market_id=a.ref.key,
        selection_id=OUTCOMES.index(a.outcome),
        runner=a.selection,
        event=f"{a.ref.sport}|{a.ref.home} v {a.ref.away}",
        price=a.price,
        stake=a.stake or 1.0,
        p=a.ref.probs[a.outcome],
        ev=a.ev,
        phase=a.phase,
        bf_ref=bf_ref,
    )
    return True


def _scores(game: dict) -> tuple[float, float] | None:
    if not game.get("completed") or not game.get("scores"):
        return None
    s = {x["name"]: float(x["score"]) for x in game["scores"]}
    h, a = s.get(game["home_team"]), s.get(game["away_team"])
    if h is None or a is None:
        return None
    return h, a


def result_from_score(game: dict) -> str | None:
    """home / draw / away from an Odds API /scores entry, or None if not finished."""
    sc = _scores(game)
    if sc is None:
        return None
    h, a = sc
    return "home" if h > a else "away" if a > h else "draw"


def outcome_won(game: dict, market: str, line: float | None, outcome: str) -> bool | None:
    sc = _scores(game)
    if sc is None:
        return None
    h, a = sc
    if market == "totals":
        return (h + a > line) if outcome == "over" else (h + a < line)
    if market == "spreads":
        diff = h + line - a  # home handicap applied
        return diff > 0 if outcome == "home" else diff < 0
    return result_from_score(game) == outcome


def _split_key(market_id: str) -> tuple[str, str, float | None]:
    if "|" not in market_id:
        return market_id, "h2h", None
    ev, market, line = market_id.split("|")
    return ev, market, float(line)


def settle_alerts(ledger, api, commission: float) -> int:
    """Settle mode=alert rows using the Odds API scores endpoint (2 credits per league checked)."""
    rows = [r for r in ledger.unsettled() if r["mode"] == "alert"]
    by_sport: dict[str, list] = {}
    for r in rows:
        sport = (r["event"] or "").split("|", 1)[0]
        if sport and "_op_" not in sport:  # OddsPapi games settle from Betfair (settle_from_betfair)
            by_sport.setdefault(sport, []).append(r)
    done = 0
    for sport, items in by_sport.items():
        try:
            games = {g["id"]: g for g in api.scores(sport, days_from=3)}
        except Exception as e:
            log.warning("scores %s: %s", sport, e)
            continue
        for r in items:
            ev_id, market, line = _split_key(r["market_id"])
            g = games.get(ev_id)
            won = outcome_won(g, market, line, OUTCOMES[r["selection_id"]]) if g else None
            if won is None:
                continue
            profit = r["stake"] * (r["price"] - 1) * (1 - commission) if won else -r["stake"]
            ledger.settle(r["id"], "WINNER" if won else "LOSER", round(profit, 2))
            done += 1
    return done


def settle_from_betfair(ledger, bf, commission: float) -> int:
    """Settle alerts that the Odds API can't score (OddsPapi tennis/cricket) from the Betfair market result."""
    rows = [r for r in ledger.unsettled() if r["mode"] == "alert" and "_op_" in (r["event"] or "")]
    done = 0
    for r in rows:
        ref = r["bf_ref"] if "bf_ref" in r.keys() else None
        if not ref or "/" not in ref:
            continue
        mid, sid = ref.split("/", 1)
        try:
            res = bf.runner_result(mid, int(sid))
        except Exception as e:
            log.warning("betfair result %s: %s", ref, e)
            continue
        if res == "WINNER":
            profit = r["stake"] * (r["price"] - 1) * (1 - commission)
        elif res == "LOSER":
            profit = -r["stake"]
        elif res == "REMOVED":
            profit = 0.0
        else:
            continue
        ledger.settle(r["id"], res, round(profit, 2))
        done += 1
    return done
