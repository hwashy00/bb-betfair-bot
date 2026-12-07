"""Second price source: OddsPapi (Pinnacle) for the tennis and cricket The Odds API doesn't cover.

The Odds API only has Grand Slams and ATP/WTA 1000/500 tennis. OddsPapi carries Pinnacle on
Challenger, ITF and WTA 125 matches and on far more cricket. We take Pinnacle's match-winner price
from here, de-vig it, and let the Betfair API supply the Betfair price (same as every other sport).

Requests are counted, not credits: one call returns every Pinnacle market for every fixture in up
to ~10 tournaments. Refs get sport keys like 'tennis_op_challenger' so the Betfair matcher and the
scoreboard treat them like any other league, and event ids start with 'op-'.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from .devig import margin, power
from .oddsapi import parse_iso
from .scanner import Ref

log = logging.getLogger(__name__)

BASE = "https://api.oddspapi.io/v4"
# match-winner market id per sport: outcome id N = participant 1, N+1 = participant 2
WINNER_MARKETS = {"tennis": "121", "cricket": "271"}
DEFAULT_SPORT_IDS = {"tennis": 12}
TENNIS_TIERS = ("Challenger", "WTA 125K", "ITF Men", "ITF Women", "ATP", "WTA")
SKIP_WORDS = ("utr", "simulated", "srl", "esoccer", "virtual", "doubles")


def is_op(sport_key: str) -> bool:
    return "_op_" in sport_key


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:40] or "other"


def player_name(name: str) -> str:
    """'Tabacco, Giorgio' -> 'Giorgio Tabacco' (Betfair order). Team names pass through."""
    name = (name or "").strip()
    if name.count(",") == 1:
        last, first = (x.strip() for x in name.split(","))
        if first and last:
            return f"{first} {last}"
    return name


def _as_list(x) -> list:
    if isinstance(x, list):
        return x
    if isinstance(x, dict):
        for k in ("data", "results", "items", "fixtures", "sports"):
            if isinstance(x.get(k), list):
                return x[k]
        if "fixtureId" in x:
            return [x]
    return []


def winner_prices(bookmaker_odds: dict, sport: str, book: str = "pinnacle") -> tuple[dict, float] | None:
    """({'home': price, 'away': price}, seconds since last change) from one fixture's bookmakerOdds."""
    markets = (bookmaker_odds or {}).get(book, {}).get("markets", {}) or {}
    mid = WINNER_MARKETS.get(sport)
    mk = markets.get(mid) if mid else None
    if mk is None:  # fallback: Pinnacle's full-match moneyline
        for k, m in markets.items():
            bid = str(m.get("bookmakerMarketId", ""))
            if bid.startswith("line/") and bid.endswith("/0/moneyline") and len(m.get("outcomes", {})) == 2:
                mid, mk = k, m
                break
    if not mk or mk.get("marketActive") is False:
        return None
    outs = mk.get("outcomes", {}) or {}
    if len(outs) != 2:
        return None
    prices, changed = {}, []
    for side, oid in zip(("home", "away"), sorted(outs, key=lambda x: int(x) if str(x).isdigit() else 0)):
        pl = (outs[oid].get("players") or {}).get("0") or {}
        if not pl.get("active", True):
            return None
        try:
            prices[side] = float(pl["price"])
        except (KeyError, TypeError, ValueError):
            return None
        ts = pl.get("changedAt")
        if ts:
            try:
                changed.append(parse_iso(ts))
            except Exception:
                pass
    if any(p <= 1.0 for p in prices.values()):
        return None
    age = (datetime.now(timezone.utc) - max(changed)).total_seconds() if changed else 0.0
    return prices, age


def build_ref(fx: dict, bookmaker_odds: dict, sport: str, league: str) -> Ref | None:
    got = winner_prices(bookmaker_odds, sport)
    if not got:
        return None
    prices, _changed_age = got
    home, away = player_name(fx.get("participant1Name")), player_name(fx.get("participant2Name"))
    if not home or not away or "/" in home or "/" in away:  # doubles: Betfair naming too messy
        return None
    try:
        start = parse_iso(fx["startTime"])
    except Exception:
        return None
    odds = [prices["home"], prices["away"]]
    probs = power(odds)
    return Ref(
        event_id=f"op-{fx['fixtureId']}",
        sport=f"{sport}_op_{league}",
        home=home,
        away=away,
        start=start,
        probs={"home": probs[0], "away": probs[1]},
        ref_odds=dict(prices),
        # Pinnacle's price was current when we fetched it (changedAt is only the last *move*)
        age_s=0.0,
        margin=margin(odds),
        titles={"pinnacle": "Pinnacle"},
    )


def consistent(ref: Ref, max_gap: float = 0.15) -> bool:
    """Betfair and Pinnacle should roughly agree. A big gap means a wrong match or swapped players."""
    bf = {oc: p for bk, oc, p in ref.softs if bk.startswith("betfair")}
    if len(bf) != 2:
        return True
    tot = sum(1 / p for p in bf.values())
    return all(abs(ref.probs[oc] - (1 / bf[oc]) / tot) <= max_gap for oc in bf)


class OddsPapi:
    def __init__(self, key: str, sports: list[str], lookahead_hours: float = 4, tiers=TENNIS_TIERS,
                 poll_seconds: float = 300, daily_budget: int = 0):
        self.key = key
        self.sports = [s.strip().lower() for s in sports if s.strip()]
        self.lookahead_h = lookahead_hours
        self.tiers = {t.lower() for t in tiers}
        self.poll_seconds = poll_seconds
        self.s = requests.Session()
        self.requests = 0  # since start
        self.last_call = 0.0
        self.last_scan = 0.0
        self.account: dict = {}
        self._sport_ids: dict[str, int] = {}
        self._fixtures: dict[str, tuple[float, list[dict]]] = {}
        self.stats: dict[str, dict] = {}
        self.daily_budget = daily_budget  # 0 = unlimited
        self.fixtures_ttl = 1800 if not daily_budget else 3 * 3600  # small plans: fixture list every 3h
        if daily_budget and daily_budget < 30:  # free plan: a few scans spread over the day
            self.poll_seconds = max(poll_seconds, 4 * 3600)
        self._day = time.strftime("%Y-%m-%d", time.gmtime())
        self.today = 0  # requests made today

    # --- http ---
    def _get(self, path: str, **params):
        params["apiKey"] = self.key
        for _ in range(4):
            gap = 1.1 - (time.time() - self.last_call)
            if gap > 0:
                time.sleep(gap)
            self.last_call = time.time()
            day = time.strftime("%Y-%m-%d", time.gmtime())
            if day != self._day:
                self._day, self.today = day, 0
            self.today += 1
            r = self.s.get(f"{BASE}{path}", params=params, timeout=25)
            self.requests += 1
            if r.status_code == 429:
                try:
                    wait = r.json().get("error", {}).get("retryMs", 2000) / 1000
                except Exception:
                    wait = 2
                time.sleep(min(wait, 30) + 0.3)
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"OddsPapi {path}: rate limited")

    def refresh_account(self) -> dict:
        try:
            a = self._get("/account")
            self.account = a if isinstance(a, dict) else {}
        except Exception as e:
            log.warning("oddspapi account: %s", e)
        return self.account

    def quota_text(self) -> str:
        a = self.account or {}
        flat = {}
        for k, v in a.items():
            if isinstance(v, dict):
                flat.update(v)
            else:
                flat[k] = v
        used = flat.get("request_count") or flat.get("requestCount") or flat.get("requests_used") or flat.get("used")
        limit = flat.get("request_limit") or flat.get("requestLimit") or flat.get("limit")
        if limit:
            return f"OddsPapi: {used if used is not None else '?'} of {limit} requests this month"
        b = f" · {self.today}/{self.daily_budget} today" if self.daily_budget else ""
        return f"OddsPapi: {self.requests} requests since start{b}"

    # --- data ---
    def sport_id(self, sport: str) -> int | None:
        if sport in self._sport_ids:
            return self._sport_ids[sport]
        if not self._sport_ids:
            try:
                for s in _as_list(self._get("/sports")):
                    name = str(s.get("sportName") or s.get("name") or s.get("slug") or "").lower()
                    sid = s.get("sportId") or s.get("id")
                    for want in self.sports:
                        if want in name and want not in self._sport_ids and sid is not None:
                            self._sport_ids[want] = int(sid)
            except Exception as e:
                log.warning("oddspapi sports: %s", e)
        return self._sport_ids.get(sport) or DEFAULT_SPORT_IDS.get(sport)

    def wanted(self, sport: str, fx: dict) -> bool:
        cat = str(fx.get("categoryName") or "")
        low = (cat + " " + str(fx.get("tournamentName") or "")).lower()
        if any(w in low for w in SKIP_WORDS):
            return False
        if sport == "tennis":
            return cat.lower() in self.tiers
        return True

    def fixtures(self, sport: str) -> list[dict]:
        """Upcoming fixtures with odds, cached 30 min."""
        hit = self._fixtures.get(sport)
        if hit and time.time() - hit[0] < self.fixtures_ttl:
            return hit[1]
        sid = self.sport_id(sport)
        if sid is None:
            return []
        today = datetime.now(timezone.utc).date()
        fl = _as_list(self._get("/fixtures", sportId=sid, **{"from": today.isoformat(),
                                                               "to": (today + timedelta(days=2)).isoformat()}))
        fl = [f for f in fl if f.get("hasOdds") and self.wanted(sport, f)]
        self._fixtures[sport] = (time.time(), fl)
        return fl

    def _odds_for(self, tournament_ids: list) -> dict[str, dict]:
        """fixtureId -> bookmakerOdds (Pinnacle only), batched by tournament."""
        out: dict[str, dict] = {}
        ids = sorted({str(t) for t in tournament_ids if t is not None})
        for i in range(0, len(ids), 5):  # API max 5 tournaments per call
            chunk = ids[i:i + 5]
            try:
                data = self._get("/odds-by-tournaments", tournamentIds=",".join(chunk), bookmakers="pinnacle")
            except Exception as e:
                log.warning("oddspapi odds %s: %s", chunk, e)
                continue
            for fx in _as_list(data):
                if fx.get("fixtureId"):
                    out[str(fx["fixtureId"])] = fx.get("bookmakerOdds") or {}
        return out

    def budget_left(self) -> int | None:
        if not self.daily_budget:
            return None
        if time.strftime("%Y-%m-%d", time.gmtime()) != self._day:
            return self.daily_budget
        return max(0, self.daily_budget - self.today)

    def due(self) -> bool:
        left = self.budget_left()
        if left is not None and left < 3:  # a scan needs ~3+ requests
            return False
        return time.time() - self.last_scan >= self.poll_seconds

    def fetch_refs(self, only_ids: set[str] | None = None) -> list[Ref]:
        """Pinnacle refs for fixtures starting within the lookahead (or just only_ids, for closing prices)."""
        self.last_scan = time.time()
        self.stats = {}
        left = self.budget_left()
        if left is not None and left < 2:
            log.info("OddsPapi daily budget used (%d) - skipping", self.daily_budget)
            return []
        now = datetime.now(timezone.utc)
        horizon = now + timedelta(hours=self.lookahead_h)
        refs: list[Ref] = []
        for sport in self.sports:
            before = self.requests
            try:
                fl = self.fixtures(sport)
            except Exception as e:
                log.warning("oddspapi fixtures %s: %s", sport, e)
                continue
            soon = []
            for f in fl:
                try:
                    st = parse_iso(f["startTime"])
                except Exception:
                    continue
                if not (now < st <= horizon):
                    continue
                if only_ids is not None and f"op-{f['fixtureId']}" not in only_ids:
                    continue
                soon.append(f)
            if not soon:
                continue
            odds = self._odds_for([f.get("tournamentId") for f in soon])
            n_before = len(refs)
            for f in soon:
                bo = odds.get(str(f["fixtureId"]))
                if not bo:
                    continue
                league = slug(f.get("categoryName") or "") if sport == "tennis" else slug(
                    f.get("tournamentName") or f.get("categoryName") or "")
                r = build_ref(f, bo, sport, league)
                if r:
                    refs.append(r)
            for r in refs[n_before:]:
                st = self.stats.setdefault(r.sport, {"credits": 0, "games": 0})
                st["games"] += 1
            # charge the requests to the first league of the sport so the scoreboard sums right
            used = self.requests - before
            first = next((r.sport for r in refs[n_before:]), None)
            if first:
                self.stats[first]["credits"] += used
            log.info("OddsPapi %s: %d upcoming, %d with Pinnacle, %d requests", sport, len(soon),
                     len(refs) - n_before, used)
        return refs
