"""Second price source: OddsPapi (Pinnacle) - lower-league football, Challenger/ITF tennis, more of everything.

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
# OddsPapi sport name -> (sportId, our sport prefix used by the Betfair matcher)
SPORTS = {
    "soccer": (10, "soccer"),
    "basketball": (11, "basketball"),
    "tennis": (12, "tennis"),
    "american football": (14, "americanfootball"),
    "ice hockey": (15, "icehockey"),
    "handball": (22, "handball"),
    "cricket": (27, "cricket"),
}
ALIASES = {"football": "soccer", "icehockey": "ice hockey", "ice_hockey": "ice hockey", "nhl": "ice hockey",
           "americanfootball": "american football", "american_football": "american football", "nfl": "american football"}
# preferred match-winner market id per prefix (falls back to Pinnacle's full-match moneyline)
WINNER_MARKETS = {"tennis": "121", "cricket": "271", "soccer": "101", "basketball": "111", "icehockey": "151"}
BOOK = "pinnacle"  # or "pinnacle+30" (30s-delayed Pinnacle, cheaper plans) - set via ODDSPAPI_BOOK
TENNIS_TIERS = ("Challenger", "WTA 125K", "ITF Men", "ITF Women", "ATP", "WTA")
SKIP_WORDS = ("utr", "simulated", "srl", "esoccer", "ebasketball", "virtual", "doubles", "cyber")


def canon(name: str) -> str:
    n = name.strip().lower()
    return ALIASES.get(n, n)


def prefix_of(name: str) -> str:
    n = canon(name)
    return SPORTS[n][1] if n in SPORTS else re.sub(r"[^a-z]", "", n)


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


def _pl(oc: dict) -> dict:
    return (oc.get("players") or {}).get("0") or {}


def _num(x: str) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _book_markets(bookmaker_odds: dict, book: str | None = None) -> dict:
    bo = bookmaker_odds or {}
    b = bo.get(book or BOOK) or bo.get("pinnacle") or bo.get("pinnacle+30") or {}
    return b.get("markets", {}) or {}


def _full_match(markets: dict, kind: str) -> list[tuple[str, dict]]:
    """Pinnacle full-match markets of one kind (moneyline / totals / spreads)."""
    out = []
    for k, m in markets.items():
        bid = str(m.get("bookmakerMarketId", ""))
        if "/0/" in bid and bid.rsplit("/", 1)[-1] == kind and m.get("marketActive", True) is not False:
            out.append((k, m))
    return out


def _sorted_outcomes(m: dict) -> list[tuple[str, dict]]:
    return sorted((m.get("outcomes") or {}).items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0)


def winner_prices(bookmaker_odds: dict, sport: str, book: str | None = None) -> tuple[dict, float] | None:
    """({'home': p, ['draw': p,] 'away': p}, seconds since last change). Outcome ids run in participant
    order (lowest = participant 1 = home). Football is 3-way, everything else 2-way."""
    prefix = prefix_of(sport)
    markets = _book_markets(bookmaker_odds, book)
    n_way = 3 if prefix == "soccer" else 2
    mid = WINNER_MARKETS.get(prefix)
    mk = markets.get(mid) if mid else None
    if mk is None or len(mk.get("outcomes", {})) != n_way or mk.get("marketActive") is False:
        mk = next((m for _, m in _full_match(markets, "moneyline") if len(m.get("outcomes", {})) == n_way), None)
    if not mk:
        return None
    sides = ("home", "draw", "away") if n_way == 3 else ("home", "away")
    prices, changed = {}, []
    for side, (_oid, oc) in zip(sides, _sorted_outcomes(mk)):
        pl = _pl(oc)
        if not pl.get("active", True):
            return None
        p = _num(pl.get("price"))
        if not p or p <= 1.0:
            return None
        prices[side] = p
        if pl.get("changedAt"):
            try:
                changed.append(parse_iso(pl["changedAt"]))
            except Exception:
                pass
    if len(prices) != n_way:
        return None
    age = (datetime.now(timezone.utc) - max(changed)).total_seconds() if changed else 0.0
    return prices, age


def pinnacle_flipped(bookmaker_odds: dict, sport: str, book: str | None = None) -> bool | None:
    """OddsPapi orders outcomes by its participant 1/2, but Pinnacle's own 'home'/'away' labels (used in
    handicap and totals outcome ids) can be the other way round. True = Pinnacle's home is participant 2.
    None = can't tell."""
    markets = _book_markets(bookmaker_odds, book)
    n_way = 3 if prefix_of(sport) == "soccer" else 2
    mid = WINNER_MARKETS.get(prefix_of(sport))
    mk = markets.get(mid) if mid else None
    if mk is None or len(mk.get("outcomes", {})) != n_way:
        mk = next((m for _, m in _full_match(markets, "moneyline") if len(m.get("outcomes", {})) == n_way), None)
    if not mk:
        return None
    outs = _sorted_outcomes(mk)
    first = str(_pl(outs[0][1]).get("bookmakerOutcomeId", "")).lower()
    last = str(_pl(outs[-1][1]).get("bookmakerOutcomeId", "")).lower()
    if (first, last) == ("home", "away"):
        return False
    if (first, last) == ("away", "home"):
        return True
    return None


def line_markets(bookmaker_odds: dict, kind: str, book: str | None = None) -> dict[float, dict[str, float]]:
    """Football totals / Asian handicap: {line: {outcome: price}}. bookmakerOutcomeId looks like
    '2.5/over' or '-0.5/home' (the number is the HOME handicap for spreads). x.5 lines only (no pushes)."""
    markets = _book_markets(bookmaker_odds, book)
    out: dict[float, dict[str, float]] = {}
    for _k, m in _full_match(markets, kind):
        prices, line = {}, None
        if any(_pl(oc).get("mainLine") is False for _o, oc in _sorted_outcomes(m)):
            continue  # alternate lines update late on the feed - stale prices look like value
        for _oid, oc in _sorted_outcomes(m):
            pl = _pl(oc)
            if not pl.get("active", True):
                prices = {}
                break
            parts = str(pl.get("bookmakerOutcomeId", "")).split("/")
            if len(parts) != 2:
                continue
            ln, side = _num(parts[0]), parts[1].lower()
            p = _num(pl.get("price"))
            if ln is None or not p or p <= 1.0:
                continue
            want = ("over", "under") if kind == "totals" else ("home", "away")
            if side in want:
                prices[side], line = p, ln
        if line is None or len(prices) != 2:
            continue
        if abs((abs(line) * 2) % 2 - 1) > 1e-9:  # keep x.5 only
            continue
        if not all(1.4 <= p <= 3.3 for p in prices.values()):
            continue  # main-ish lines only: Betfair's far-out lines are thin and give fake edges
        out[line] = prices
    return out


def _ref(fx: dict, prefix: str, league: str, prices: dict, market: str = "h2h", line: float | None = None) -> Ref:
    outs = list(prices)
    odds = [prices[o] for o in outs]
    return Ref(
        event_id=f"op-{fx['fixtureId']}",
        sport=f"{prefix}_op_{league}",
        home=player_name(fx.get("participant1Name")),
        away=player_name(fx.get("participant2Name")),
        start=parse_iso(fx["startTime"]),
        probs=dict(zip(outs, power(odds))),
        ref_odds=dict(prices),
        # Pinnacle's price was current when fetched (changedAt is only the last *move*)
        age_s=0.0,
        margin=margin(odds),
        titles={"pinnacle": "Pinnacle"},
        market=market,
        line=line,
    )


def build_refs(fx: dict, bookmaker_odds: dict, sport: str, league: str) -> list[Ref]:
    """Match winner for every sport; football also over/under + Asian handicap."""
    home, away = player_name(fx.get("participant1Name")), player_name(fx.get("participant2Name"))
    if not home or not away or "/" in home or "/" in away:  # doubles: Betfair naming too messy
        return []
    try:
        parse_iso(fx["startTime"])
    except Exception:
        return []
    prefix = prefix_of(sport)
    refs = []
    got = winner_prices(bookmaker_odds, sport)
    if got:
        refs.append(_ref(fx, prefix, league, got[0]))
    if prefix == "soccer":
        flipped = pinnacle_flipped(bookmaker_odds, sport)
        for line, prices in line_markets(bookmaker_odds, "totals").items():
            refs.append(_ref(fx, prefix, league, prices, "totals", line))
        if flipped is not None:  # handicaps need to know which side is which
            for line, prices in line_markets(bookmaker_odds, "spreads").items():
                if flipped:  # Pinnacle 'home' is our away: swap sides, line becomes our home's handicap
                    prices, line = {"home": prices["away"], "away": prices["home"]}, -line
                r = _ref(fx, prefix, league, prices, "spreads", line)
                h2h = refs[0] if refs and refs[0].market == "h2h" else None
                if h2h and abs(line) == 0.5:
                    # AH -0.5 is the same bet as a win: the two prices must agree or one is stale
                    fav = "home" if line < 0 else "away"
                    if abs(r.probs[fav] - h2h.probs[fav]) > 0.03:
                        continue
                refs.append(r)
    return refs


def build_ref(fx: dict, bookmaker_odds: dict, sport: str, league: str) -> Ref | None:
    return next((r for r in build_refs(fx, bookmaker_odds, sport, league) if r.market == "h2h"), None)


def consistent(ref: Ref, max_gap: float = 0.10) -> bool:
    """Betfair and Pinnacle should roughly agree. A big gap means a wrong match or swapped teams."""
    bf = {oc: p for bk, oc, p in ref.softs if bk.startswith("betfair")}
    if len(bf) != len(ref.probs) or len(bf) < 2:
        return True
    tot = sum(1 / p for p in bf.values())
    return all(abs(ref.probs[oc] - (1 / bf[oc]) / tot) <= max_gap for oc in bf)


class OddsPapi:
    def __init__(self, key: str, sports: list[str], lookahead_hours: float = 4, tiers=TENNIS_TIERS,
                 poll_seconds: float = 300, daily_budget: int = 0, book: str = ""):
        global BOOK
        if book:
            BOOK = book.strip()
        self.key = key
        self.sports = [canon(s) for s in sports if s.strip()]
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
            if r.status_code != 200:
                # never put the URL in the error: it carries the API key
                try:
                    err = r.json().get("error", {})
                    msg = f"{err.get('code')}: {err.get('message')} {err.get('details') or ''}".strip()
                except Exception:
                    msg = r.text[:200]
                raise RuntimeError(f"HTTP {r.status_code} {msg}")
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
        if sport in SPORTS:
            return SPORTS[sport][0]
        if sport not in self._sport_ids:
            try:
                for sp in _as_list(self._get("/sports")):
                    name = str(sp.get("sportName") or sp.get("name") or "").lower()
                    if name == sport:
                        self._sport_ids[sport] = int(sp.get("sportId") or sp.get("id"))
            except Exception as e:
                log.warning("oddspapi sports: %s", e)
        return self._sport_ids.get(sport)

    def wanted(self, sport: str, fx: dict) -> bool:
        cat = str(fx.get("categoryName") or "")
        low = (cat + " " + str(fx.get("tournamentName") or "")).lower()
        if any(w in low for w in SKIP_WORDS):
            return False
        if sport == "tennis":
            return cat.lower() in self.tiers
        return "women" not in low or sport != "basketball"  # Pinnacle skips most women's basketball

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
                data = self._get("/odds-by-tournaments", tournamentIds=",".join(chunk), bookmakers=BOOK)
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
            missing_1x2 = 0
            games: dict[str, set] = {}
            for f in soon:
                bo = odds.get(str(f["fixtureId"]))
                if not bo:
                    continue
                cat = f.get("categoryName") or ""
                league = slug(cat) if sport == "tennis" else slug(f"{cat} {f.get('tournamentName') or ''}")
                got = build_refs(f, bo, sport, league)
                if (sport == "soccer" and not any(r.market == "h2h" for r in got) and missing_1x2 < 10
                        and parse_iso(f["startTime"]) <= now + timedelta(hours=2)):
                    # the bulk call can leave out 1X2 - fetch the single match (capped per scan)
                    missing_1x2 += 1
                    try:
                        one = self._get("/odds", fixtureId=f["fixtureId"], bookmakers=BOOK)
                        got = build_refs(f, one.get("bookmakerOdds") or {}, sport, league) or got
                    except Exception as e:
                        log.warning("oddspapi odds %s: %s", f["fixtureId"], e)
                refs += got
                for r in got:
                    games.setdefault(r.sport, set()).add(r.event_id)
            for sp_key, ids_ in games.items():
                self.stats[sp_key] = {"credits": 0, "games": len(ids_)}
            # charge the requests to the busiest league of the sport so the scoreboard sums right
            used = self.requests - before
            if games:
                self.stats[max(games, key=lambda k: len(games[k]))]["credits"] += used
            log.info("OddsPapi %s: %d upcoming, %d with Pinnacle (%d markets), %d requests", sport, len(soon),
                     len({r.event_id for r in refs[n_before:]}), len(refs) - n_before, used)
        return refs
