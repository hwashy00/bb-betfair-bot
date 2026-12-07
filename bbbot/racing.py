"""Horse racing on the Betfair Exchange alone: place-market value from the win market.

The win market is the sharpest price on Betfair. From it we get each horse's chance of winning, turn
that into its chance of finishing in the places (discounted Harville: plain Harville over-rates
favourites for 2nd/3rd), and compare with the Place market. Back when the place price beats fair by
enough after commission. Closing line = the place market's Betfair SP, so CLV is exact.

No bookmakers, nothing to get restricted. Alerts only; you place the bet.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .pace import STYLE_ICON
from .pricing import ev_after_commission, stake_size

log = logging.getLogger(__name__)

HORSE_RACING = "7"
# Lo & Bacon-Shone style discount: weight of a horse for 2nd / 3rd / 4th place is p ** lambda
DEFAULT_LAMBDAS = (1.0, 0.81, 0.65, 0.55)


# ---------- maths ----------
def place_probs(win: dict, places: int, lambdas=DEFAULT_LAMBDAS) -> dict:
    """{runner: P(finishes in the first `places`)} from win probabilities (exact, all orderings)."""
    ids = [k for k, p in win.items() if p > 0]
    places = max(1, min(places, len(ids)))
    if places >= len(ids):
        return {k: 1.0 for k in win}
    lam = list(lambdas) + [lambdas[-1]] * places
    powered = [{k: win[k] ** lam[pos] for k in ids} for pos in range(places)]
    out = {k: 0.0 for k in win}

    def walk(pos: int, used: tuple, prob: float) -> None:
        w = powered[pos]
        rest = sum(v for k, v in w.items() if k not in used)
        if rest <= 0:
            return
        for k, v in w.items():
            if k in used:
                continue
            p = prob * v / rest
            if p < 1e-9:
                continue
            out[k] += p
            if pos + 1 < places:
                walk(pos + 1, used + (k,), p)

    walk(0, (), 1.0)
    return out


def win_probs_from_book(runners: dict) -> dict | None:
    """runners = {sid: (back, back_size, lay, lay_size)} -> normalised win probs from the mid price.
    None if the market isn't tight enough to trust."""
    raw = {}
    for sid, (back, _bs, lay, _ls) in runners.items():
        if back and lay:
            if lay / back - 1 > 0.25 and 1 / back > 0.05:  # wide spread on a horse that matters
                return None
            raw[sid] = (1 / back + 1 / lay) / 2
        elif back:
            raw[sid] = 1 / back
        elif lay:
            raw[sid] = 1 / lay
        else:
            raw[sid] = 0.002  # unpriced outsider
    tot = sum(raw.values())
    if not (0.95 <= tot <= 1.06):  # book too far from 100%: prices not settled yet
        return None
    return {k: v / tot for k, v in raw.items()}


def market_place_probs(place_book: dict, places: int) -> dict | None:
    """Place market's own view: mid of back/lay, scaled so the chances add up to `places`."""
    raw = {}
    for sid, (back, _bs, lay, _ls) in place_book.items():
        if back and lay:
            raw[sid] = (1 / back + 1 / lay) / 2
        elif back:
            raw[sid] = 1 / back
    if len(raw) < len(place_book) * 0.7:
        return None
    tot = sum(raw.values())
    return {k: v * places / tot for k, v in raw.items()} if tot > 0 else None


def fit_discount(win: dict, market: dict, places: int) -> float:
    """One-number fit: lambdas = (1, t, t^2, ...). Picks the t that makes the model agree best with the
    place market overall, so a systematic model bias isn't mistaken for value; single-horse
    mispricings still stand out. Lo & Bacon-Shone's 0.81/0.65 is t ~ 0.81."""
    best_t, best_err = 0.81, float("inf")
    t = 0.40
    while t <= 1.2001:
        pp = place_probs(win, places, tuple(t ** k for k in range(places + 1)))
        err = sum((pp[k] - market[k]) ** 2 for k in market if k in pp)
        if err < best_err:
            best_t, best_err = t, err
        t += 0.02
    return best_t


# ---------- one race ----------
@dataclass
class Race:
    venue: str
    start: datetime
    win_id: str
    place_id: str
    places: int
    names: dict  # sid -> horse
    win_matched: float = 0.0


@dataclass
class PlaceAlert:
    race: Race
    sid: int
    horse: str
    price: float
    fair: float  # fair place odds
    p: float
    ev: float
    available: float
    stake: float
    min_odds: float
    field_size: int
    style: str | None = None  # F / P / M / H from pace.py

    @property
    def key(self) -> str:
        return f"race:{self.race.place_id}:{self.sid}"

    def text(self) -> str:
        r = self.race
        return (
            f"🐎 BACK {self.horse} to PLACE @ {self.price:.2f}\n"
            f"Take {self.min_odds:.2f} or better · don't bet below\n"
            f"Fair {self.fair:.2f} · EV {self.ev * 100:+.1f}% after commission\n"
            f"Stake £{self.stake:.2f} · £{self.available:.0f} available\n"
            f"{r.venue} {r.start:%H:%M} UTC · {r.places} places · {self.field_size} runners\n"
            + (f"Runs: {STYLE_ICON[self.style]}\n" if self.style in STYLE_ICON else "") +
            f"Betfair Exchange › Horse Racing › To Be Placed"
        )


def evaluate(race: Race, win_book: dict, place_book: dict, cfg, lambdas=DEFAULT_LAMBDAS,
             fit: bool | None = None) -> tuple[list, dict]:
    """(alerts, debug rows). Books: {sid: (back, back_size, lay, lay_size)} for ACTIVE runners."""
    debug = {}
    if race.win_matched < cfg.race_min_matched:
        return [], {"skip": f"win market only £{race.win_matched:.0f} matched"}
    ids = [s for s in win_book if s in place_book]
    if len(ids) < race.places + 2:
        return [], {"skip": "field too small"}
    win = win_probs_from_book({s: win_book[s] for s in ids})
    if not win:
        return [], {"skip": "win market not tight"}
    if (getattr(cfg, "race_fit", True) if fit is None else fit):
        mkt = market_place_probs({s: place_book[s] for s in ids}, race.places)
        if mkt:
            t = fit_discount(win, mkt, race.places)
            lambdas = tuple(t ** k for k in range(race.places + 1))
            debug["_fit"] = t
    plc = place_probs(win, race.places, lambdas)
    alerts = []
    for sid in ids:
        p = plc[sid]
        back, size = place_book[sid][0], place_book[sid][1]
        debug[sid] = (race.names.get(sid, str(sid)), win[sid], p, back)
        if not back or p < cfg.race_min_prob:
            continue
        ev = ev_after_commission(p, back, cfg.commission)
        if ev < cfg.race_min_edge or ev > cfg.race_max_edge or size < cfg.race_min_liquidity:
            continue
        stake = min(stake_size(cfg.paper_bankroll, p, back, cfg.commission, cfg.kelly_mult,
                               cfg.min_stake, cfg.max_stake), int(size * 100) / 100)
        min_odds = 1 + (cfg.race_min_edge + 1 - p) / (p * (1 - cfg.commission))
        alerts.append(PlaceAlert(race, sid, race.names.get(sid, str(sid)), back, 1 / p, p, ev, size, stake,
                                 min_odds, len(ids)))
    alerts.sort(key=lambda a: a.ev, reverse=True)
    return alerts, debug


# ---------- Betfair plumbing ----------
class RaceScanner:
    def __init__(self, bf, cfg):
        self.bf = bf
        self.cfg = cfg
        self.lambdas = tuple(cfg.race_lambdas) or DEFAULT_LAMBDAS
        self._cat: tuple[float, list[Race]] = (0.0, [])
        self.last_scan = 0.0
        self.last_summary = "no race scan yet"
        self.shadow: list[PlaceAlert] = []  # textbook-model alerts from the last scan (logged, not sent)

    def due(self) -> bool:
        return time.time() - self.last_scan >= self.cfg.race_poll_seconds

    def races(self) -> list[Race]:
        """UK/IRE (by default) races with both a WIN and a PLACE market, starting in the next ~25 min."""
        at, cached = self._cat
        if time.time() - at < 300:
            return cached
        f = self.bf.filters
        now = datetime.now(timezone.utc)
        cats = self.bf.client.betting.list_market_catalogue(
            filter=f.market_filter(
                event_type_ids=[HORSE_RACING],
                market_countries=self.cfg.race_countries,
                market_type_codes=["WIN", "PLACE"],
                market_start_time=f.time_range(
                    from_=(now - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    to=(now + timedelta(minutes=25)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ),
            ),
            market_projection=["RUNNER_DESCRIPTION", "EVENT", "MARKET_START_TIME", "MARKET_DESCRIPTION"],
            max_results=200,
        )
        by_key: dict[tuple, dict] = {}
        for c in cats:
            mtype = getattr(c.description, "market_type", None) if c.description else None
            k = (c.event.id if c.event else "", c.market_start_time)
            d = by_key.setdefault(k, {"venue": (c.event.venue or c.event.name) if c.event else "?",
                                      "start": c.market_start_time, "names": {}})
            d[mtype] = c.market_id
            for r in c.runners or []:
                d["names"][r.selection_id] = r.runner_name
        out = []
        for d in by_key.values():
            if "WIN" in d and "PLACE" in d:
                st = d["start"]
                if st.tzinfo is None:
                    st = st.replace(tzinfo=timezone.utc)
                out.append(Race(d["venue"], st, d["WIN"], d["PLACE"], 0, d["names"]))
        out.sort(key=lambda r: r.start)
        self._cat = (time.time(), out)
        return out

    def _books(self, market_ids: list[str]) -> dict:
        f = self.bf.filters
        out = {}
        for i in range(0, len(market_ids), 40):
            books = self.bf.client.betting.list_market_book(
                market_ids=market_ids[i:i + 40],
                price_projection=f.price_projection(price_data=f.price_data(ex_best_offers=True)),
            )
            for b in books:
                runners = {}
                for r in b.runners:
                    if r.status != "ACTIVE":
                        continue
                    atb = r.ex.available_to_back if r.ex else []
                    atl = r.ex.available_to_lay if r.ex else []
                    runners[r.selection_id] = (
                        atb[0].price if atb else None, float(atb[0].size) if atb else 0.0,
                        atl[0].price if atl else None, float(atl[0].size) if atl else 0.0,
                    )
                out[b.market_id] = {"status": b.status, "inplay": bool(b.inplay), "runners": runners,
                                    "winners": int(getattr(b, "number_of_winners", 0) or 0),
                                    "matched": float(getattr(b, "total_matched", 0) or 0)}
        return out

    def scan(self, debug: bool = False) -> tuple[list[PlaceAlert], list]:
        """Alerts for races starting within race_window_min. With debug, also per-race detail."""
        self.last_scan = time.time()
        now = datetime.now(timezone.utc)
        soon = [r for r in self.races()
                if now < r.start <= now + timedelta(minutes=self.cfg.race_window_min)]
        if not soon:
            self.last_summary = f"{now:%H:%M} UTC – no races in the next {self.cfg.race_window_min:g} min"
            return [], []
        books = self._books([m for r in soon for m in (r.win_id, r.place_id)])
        alerts, details, shadow = [], [], []
        for r in soon:
            wb, pb = books.get(r.win_id), books.get(r.place_id)
            if not wb or not pb or wb["status"] != "OPEN" or pb["status"] != "OPEN" or wb["inplay"]:
                continue
            r.places = pb["winners"] or 3
            r.win_matched = wb["matched"]
            got, dbg = evaluate(r, wb["runners"], pb["runners"], self.cfg, self.lambdas)
            alerts += got
            # same race through the other model, for a head-to-head CLV comparison
            other, _ = evaluate(r, wb["runners"], pb["runners"], self.cfg, DEFAULT_LAMBDAS,
                                fit=not getattr(self.cfg, "race_fit", True))
            shadow += other
            if debug:
                details.append((r, dbg))
        self.shadow = shadow
        self.last_summary = (f"{now:%H:%M} UTC – {len(soon)} races checked, {len(alerts)} place alert(s)")
        log.info("racing: %d races in the next %g min, %d alert(s)", len(soon), self.cfg.race_window_min,
                 len(alerts))
        return alerts, details

    # ---- closing line + results ----
    def place_sps(self, market_ids: list[str]) -> dict:
        """{market_id: {sid: actual BSP}} once the place market has gone in-play/closed."""
        f = self.bf.filters
        out = {}
        # SP_TRADED is heavy (Betfair's per-call data limit): actual SP comes with SP_AVAILABLE, 10 a call
        for i in range(0, len(market_ids), 10):
            try:
                books = self.bf.client.betting.list_market_book(
                    market_ids=market_ids[i:i + 10],
                    price_projection=f.price_projection(price_data=f.price_data(sp_available=True)),
                )
            except Exception as e:
                log.warning("place SP batch: %s", e)
                continue
            for b in books:
                sps = {}
                for r in b.runners:
                    sp = getattr(getattr(r, "sp", None), "actual_sp", None)
                    if sp and sp > 1:
                        sps[r.selection_id] = float(sp)
                if sps:
                    out[b.market_id] = sps
        return out


def record_race_alert(ledger, a: PlaceAlert, mode: str = "race") -> bool:
    """mode 'race' = the model that sends alerts; 'race_alt' = the other model, logged silently."""
    if ledger.already_bet(a.race.place_id, a.sid, mode):
        return False
    ledger.add_bet(
        bb_id=f"{a.race.place_id}:{a.sid}:{int(time.time() // 60)}",
        mode=mode,
        market_id=a.race.place_id,
        selection_id=a.sid,
        runner=f"{a.horse} (place)",
        event=f"horseracing|{a.race.venue} {a.race.start:%H:%M}",
        price=a.price,
        stake=a.stake or 1.0,
        p=a.p,
        ev=a.ev,
        phase=a.style or "n/a",  # running style, so CLV can be split by it
        bf_ref=f"{a.race.place_id}/{a.sid}",
    )
    return True


def close_and_settle(ledger, rs: RaceScanner, commission: float) -> tuple[int, int]:
    """Store the place BSP as the closing price, then settle finished races. Returns (closed, settled)."""
    rows = [r for r in ledger.unsettled() if r["mode"] in ("race", "race_alt", "race_skip")]
    if not rows:
        return 0, 0
    mids = sorted({r["market_id"] for r in rows})
    closed = 0
    try:
        sps = rs.place_sps(mids)
    except Exception as e:
        log.warning("place SP: %s", e)
        sps = {}
    for mid, by_sid in sps.items():
        for sid, sp in by_sid.items():
            ledger.record_closing(mid, {str(sid): 1 / sp})
        closed += 1
    settled = 0
    have_close = {r["market_id"] for r in rows
                  if ledger._close_p(r["market_id"], str(r["selection_id"])) is not None}
    for r in rows:
        # wait for the place SP before settling (once settled we stop asking), unless it's old
        placed = datetime.fromisoformat(r["placed_at"])
        if placed.tzinfo is None:
            placed = placed.replace(tzinfo=timezone.utc)
        if r["market_id"] not in have_close and datetime.now(timezone.utc) - placed < timedelta(hours=3):
            continue
        try:
            res = rs.bf.runner_result(r["market_id"], int(r["selection_id"]))
        except Exception as e:
            log.warning("race result %s: %s", r["market_id"], e)
            continue
        if res == "WINNER":  # placed
            profit = r["stake"] * (r["price"] - 1) * (1 - commission)
        elif res == "LOSER":
            profit = -r["stake"]
        elif res == "REMOVED":
            profit = 0.0
        else:
            continue
        ledger.settle(r["id"], res, round(profit, 2))
        settled += 1
    return closed, settled
