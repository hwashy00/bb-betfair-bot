"""Darts LIVE PAPER TEST - test mode only: nothing is ever bet. Telegram alerts; Harry bets by hand if he wants.

Model (backtested: last price + finishing + form trend, 2023-26 A/E ~1.10 at 5%, ~1.16 at 8%):
  our chance = logistic(a x logit(market from last traded prices) + g x finishing gap + h x form-trend gap)
  finishing  = matches won beyond what the match's own averages implied (Mastercaller, half-life 20, trust 10)
  form trend = recent 3-dart average (half-life 3) minus long-run (40), once a player has 15+ matches
  a, g, h are refitted each morning on all history (Betfair prices + Mastercaller results) before today.

Loop (cron ~09:30 UTC, stops STOP_HOUR_UTC): every POLL seconds
  - Betfair darts MATCH_ODDS markets due to start (darts start times are placeholders - a whole session is listed
    at the first match's time - so a market stays on the watch list from START_AHEAD before its listed time
    until it turns in-play)
  - prices both players from the last traded prices; for each player the best BACK price and the money there
  - records an alert (once per player per market) when back price >= EDGE_LOG x our fair price; Telegram only
    at >= EDGE_ALERT. Keeps updating the last pre-play prices until the market goes in-play.
  - settles alerted markets from the closed market book.
Everything goes in darts.sqlite (table dl_alert), never history.sqlite. `dartslive --report` = summary."""
from __future__ import annotations

import logging
from collections import defaultdict
import math
import time
from datetime import datetime, timedelta, timezone

from .dartself import _logit, name_map, norm

log = logging.getLogger(__name__)

DARTS = "3503"
EDGE_LOG = 1.05      # record (silent)
EDGE_ALERT = 1.08    # Telegram
CAP = 10.0
POLL = 120.0
START_AHEAD = timedelta(minutes=20)
LOOKBACK = timedelta(hours=10)   # placeholder start times: a session's later matches can be hours after the time listed
STOP_HOUR_UTC = 23
MIN_MC = 20          # Mastercaller matches each player needs before we trust finishing / trend
FIN_HL, FIN_TRUST = 20, 10
DEFAULT_WEIGHTS = (1.0, 1.5, 0.02)  # (a, g, h) - backtest values, used if the morning refit can't run


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS dl_alert (market_id TEXT, sel INTEGER, day TEXT, event TEXT,
                  name TEXT, opp TEXT, listed_start TEXT, alert_at TEXT, our_p REAL, fair REAL,
                  back REAL, back_size REAL, ltp REAL, edge REAL, telegram INTEGER,
                  fin REAL, fin_opp REAL, trend REAL, trend_opp REAL,
                  pre_back REAL, pre_ltp REAL, pre_at TEXT, inplay_at TEXT,
                  result INTEGER, settled_at TEXT, PRIMARY KEY (market_id, sel))""")
    db.execute("CREATE INDEX IF NOT EXISTS dl_alert_day ON dl_alert (day)")
    db.execute("CREATE TABLE IF NOT EXISTS dl_meta (key TEXT PRIMARY KEY, value TEXT)")
    db.commit()


# ---------------------------------------------------------------- model state

class Model:
    """Current finishing / trend / match counts for every Mastercaller player + the fitted weights."""

    def __init__(self, state: dict, targets: set, weights=DEFAULT_WEIGHTS):
        self.state, self.targets, self.weights = state, targets, weights
        self._map: dict[str, str] = {}

    @classmethod
    def build(cls, db, refit: bool = True) -> "Model":
        from .dartsavg import _fit3, _mc_rows, attach_ratings, prepare_base
        mc = _mc_rows(db)
        names = sorted({norm(x) for r in mc for x in (r[1], r[3])})
        probe = [{"day": "9999-12-31", "p": [n, n]} for n in names]
        cur = attach_ratings(probe, mc, fin_hl=FIN_HL, fin_prior_n=FIN_TRUST)
        state = {r["p"][0]: {"fin": r["fin"][0], "trend": r["trend"][0], "n": r["an"][0]} for r in cur}
        ensure(db)
        weights = DEFAULT_WEIGHTS
        saved = db.execute("SELECT value FROM dl_meta WHERE key = 'weights'").fetchone()
        if saved:
            weights = tuple(float(x) for x in saved[0].split(","))
        if refit:
            try:
                rows, mc2 = prepare_base(db)
                if rows:
                    r2 = attach_ratings(rows, mc2, fin_hl=FIN_HL, fin_prior_n=FIN_TRUST)
                    weights = tuple(_fit3(r2, datetime.now(timezone.utc).date().isoformat()))
                    db.execute("INSERT OR REPLACE INTO dl_meta VALUES ('weights', ?)",
                               (",".join(str(w) for w in weights),))
                    db.commit()
            except Exception as e:  # noqa: BLE001
                log.warning("darts refit failed, using saved/backtest weights: %s", e)
        return cls(state, set(names), weights)

    def player(self, betfair_name: str) -> dict | None:
        n = norm(betfair_name)
        if n not in self._map:
            self._map.update(name_map({n}, self.targets))
            self._map.setdefault(n, None)
        mc = self._map.get(n)
        st = self.state.get(mc) if mc else None
        return st if st and st["n"] >= MIN_MC else None

    def chance(self, ltp0: float, ltp1: float, p0: dict, p1: dict) -> float:
        a, g, h = self.weights
        pm = (1 / ltp0) / (1 / ltp0 + 1 / ltp1)
        z = a * _logit(pm) + g * (p0["fin"] - p1["fin"]) + h * (p0["trend"] - p1["trend"])
        return 1 / (1 + math.exp(-z))


# ---------------------------------------------------------------- Betfair calls (thin, injectable for tests)

def fetch_markets(bf, now: datetime, ahead: timedelta = START_AHEAD) -> list[dict]:
    f = bf.filters
    cats = bf.client.betting.list_market_catalogue(
        filter=f.market_filter(event_type_ids=[DARTS], market_type_codes=["MATCH_ODDS"],
                               market_start_time=f.time_range(
                                   from_=(now - LOOKBACK).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                   to=(now + ahead).strftime("%Y-%m-%dT%H:%M:%SZ"))),
        market_projection=["EVENT", "RUNNER_DESCRIPTION", "MARKET_START_TIME", "COMPETITION"],
        max_results=500)
    return [{"market_id": c.market_id, "event": c.event.name if c.event else "",
             "event_id": c.event.id if c.event else "",
             "competition": c.competition.name if getattr(c, "competition", None) else "",
             "start": c.market_start_time.replace(tzinfo=timezone.utc) if c.market_start_time else None,
             "runners": [(r.selection_id, r.runner_name) for r in c.runners]} for c in cats]


def fetch_books(bf, market_ids: list[str]) -> dict[str, dict]:
    """{market_id: {"status", "inplay", "runners": {sel: {"status", "back", "size", "ltp"}}}}"""
    f = bf.filters
    out = {}
    for i in range(0, len(market_ids), 40):
        books = bf.client.betting.list_market_book(
            market_ids=market_ids[i:i + 40],
            price_projection=f.price_projection(price_data=f.price_data(ex_best_offers=True)))
        for b in books:
            rs = {}
            for r in b.runners:
                atb = r.ex.available_to_back if r.ex else []
                info = {"status": r.status, "back": atb[0].price if atb else None,
                        "size": float(atb[0].size) if atb else 0.0, "ltp": r.last_price_traded}
                rs[r.selection_id] = info
                rs[(r.selection_id, float(r.handicap or 0))] = info  # line markets (Over/Under x.5) share ids
            out[b.market_id] = {"status": b.status, "inplay": bool(b.inplay), "runners": rs}
    return out


# ---------------------------------------------------------------- the loop

class Live:
    def __init__(self, bf, db, note, model: Model, markets_fn=None, books_fn=None, hcap=None, side=None, money=None):
        self.bf, self.db, self.note, self.model = bf, db, note, model
        self.hcap = hcap  # dartshcaplive.HcapWatch: leg-handicap paper test riding the same loop
        self.side = side  # dartsside.SideWatch: correct score / total sets / 180s paper picks, same loop
        self.money = money  # dartsmoney.Watch: how much money is there before each match (2 Jan), same loop
        self.markets_fn = markets_fn or (lambda now: fetch_markets(bf, now))
        self.books_fn = books_fn or (lambda ids: fetch_books(bf, ids))
        self.watch: dict[str, dict] = {}
        ensure(db)

    def step(self, now: datetime) -> int:
        """One pass. Returns how many new alerts were recorded."""
        for m in self.markets_fn(now):
            if len(m["runners"]) == 2 and "- test" not in m["event"].lower():
                self.watch.setdefault(m["market_id"], dict(m))
        open_ids = [mid for mid, m in self.watch.items() if not m.get("done")]
        if not open_ids:
            self._settle()
            return 0
        books = self.books_fn(open_ids)
        new = 0
        for mid in open_ids:
            m, b = self.watch[mid], books.get(mid)
            if not b or b["status"] == "CLOSED":
                m["done"] = True
                continue
            if b["inplay"]:
                self._went_inplay(mid, now)
                m["done"] = True
                continue
            if b["status"] != "OPEN":
                continue
            new += self._price(m, b, now)
        if self.hcap:
            try:
                new += self.hcap.step(now, self.watch, books)
            except Exception as e:  # noqa: BLE001
                log.warning("darts handicap pass failed: %s", e, exc_info=True)
        if self.side:
            try:
                new += self.side.step(now, self.watch, books, self.model)
            except Exception as e:  # noqa: BLE001
                log.warning("darts side-market pass failed: %s", e, exc_info=True)
        self._settle()
        return new

    def _price(self, m, b, now) -> int:
        (s0, n0), (s1, n1) = m["runners"]
        r0, r1 = b["runners"].get(s0), b["runners"].get(s1)
        if not r0 or not r1 or r0["status"] != "ACTIVE" or r1["status"] != "ACTIVE":
            return 0
        # keep the last pre-play prices of any alerted runner up to date
        for sel, r in ((s0, r0), (s1, r1)):
            self.db.execute("UPDATE dl_alert SET pre_back = ?, pre_ltp = ?, pre_at = ? WHERE market_id = ? AND sel = ?",
                            (r["back"], r["ltp"], now.isoformat(timespec="seconds"), m["market_id"], sel))
        self.db.commit()
        if not (r0["ltp"] and r1["ltp"]):
            return 0
        p0, p1 = self.model.player(n0), self.model.player(n1)
        if not p0 or not p1:
            return 0
        c0 = self.model.chance(r0["ltp"], r1["ltp"], p0, p1)
        new = 0
        for sel, name, opp, r, pi, me, them in ((s0, n0, n1, r0, c0, p0, p1), (s1, n1, n0, r1, 1 - c0, p1, p0)):
            back = r["back"]
            if not back or not (1.01 <= back <= CAP) or back * pi < EDGE_LOG:
                continue
            exists = self.db.execute("SELECT 1 FROM dl_alert WHERE market_id = ? AND sel = ?",
                                     (m["market_id"], sel)).fetchone()
            if exists:
                continue
            edge = back * pi
            tele = int(edge >= EDGE_ALERT)
            self.db.execute("""INSERT INTO dl_alert (market_id, sel, day, event, name, opp, listed_start, alert_at,
                               our_p, fair, back, back_size, ltp, edge, telegram, fin, fin_opp, trend, trend_opp,
                               pre_back, pre_ltp, pre_at)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (m["market_id"], sel, now.date().isoformat(), m["event"], name, opp,
                             m["start"].isoformat(timespec="minutes") if m["start"] else None,
                             now.isoformat(timespec="seconds"), pi, 1 / pi, back, r["size"], r["ltp"], edge, tele,
                             me["fin"], them["fin"], me["trend"], them["trend"], back, r["ltp"],
                             now.isoformat(timespec="seconds")))
            self.db.commit()
            new += 1
            if tele:
                self.note.send(
                    f"🎯 DARTS paper (test - no bet placed)\nBack {name} @ {back:.2f} (£{r['size']:.0f} there)\n"
                    f"v {opp} · our price {1 / pi:.2f} · edge +{(edge - 1) * 100:.0f}%\n"
                    f"finishing {me['fin']:+.2f} v {them['fin']:+.2f} · form {me['trend']:+.1f} v {them['trend']:+.1f}"
                    f"\nlast traded {r['ltp']:.2f}")
        return new

    def _went_inplay(self, mid, now) -> None:
        self.db.execute("UPDATE dl_alert SET inplay_at = COALESCE(inplay_at, ?) WHERE market_id = ?",
                        (now.isoformat(timespec="seconds"), mid))
        self.db.commit()

    def _settle(self) -> None:
        todo = [r[0] for r in self.db.execute("SELECT DISTINCT market_id FROM dl_alert WHERE result IS NULL")]
        if not todo:
            return
        try:
            books = self.books_fn(todo)
        except Exception as e:  # noqa: BLE001
            log.warning("darts settle failed: %s", e)
            return
        for mid, b in books.items():
            if b["status"] != "CLOSED":
                continue
            for sel, r in b["runners"].items():
                if isinstance(sel, tuple):  # (runner, line) copies, for the handicap markets: match odds go by the runner
                    continue
                res = 1 if r["status"] == "WINNER" else 0 if r["status"] == "LOSER" else -1
                self.db.execute("UPDATE dl_alert SET result = ?, settled_at = datetime('now') "
                                "WHERE market_id = ? AND sel = ? AND result IS NULL", (res, mid, sel))
        self.db.commit()

    def run(self, stop_hour_utc: int = STOP_HOUR_UTC, poll: float = POLL) -> None:
        log.info("darts live paper test on · weights a=%.2f g=%.2f h=%.3f · %d players rated",
                 *self.model.weights, sum(1 for s in self.model.state.values() if s["n"] >= MIN_MC))
        while datetime.now(timezone.utc).hour < stop_hour_utc:
            try:
                self.bf.keep_alive()
                if self.money:
                    try:
                        self.money.step(datetime.now(timezone.utc))
                    except Exception as e:  # noqa: BLE001
                        log.warning("darts money pass failed: %s", e)
                n = self.step(datetime.now(timezone.utc))
                if n:
                    log.info("darts: %d new paper alerts", n)
            except Exception as e:  # noqa: BLE001
                log.warning("darts live pass failed: %s", e)
            finally:  # 2 Jan: a pass that trips halfway through a write kept the whole database locked while it slept
                self.db.commit()
            time.sleep(poll)
        self._settle()


# ---------------------------------------------------------------- report

def report(db, since: str | None = None) -> str:
    """Paper results: at the alert back price (what you'd have got) and at the last pre-play prices."""
    from .dartsmkt import COMM
    ensure(db)
    where = "WHERE result IN (0, 1)" + (" AND day >= ?" if since else "")
    rows = db.execute(f"SELECT edge, back, back_size, pre_back, pre_ltp, result, telegram FROM dl_alert {where}",
                      (since,) if since else ()).fetchall()
    pending = db.execute("SELECT COUNT(*) FROM dl_alert WHERE result IS NULL").fetchone()[0]
    out = [f"🎯 DARTS PAPER TEST{' since ' + since if since else ''} - settled {len(rows)}, waiting {pending}"]

    def line(label, sel, idx):
        bets = [(r[idx], r[5]) for r in sel if r[idx]]
        if not bets:
            return f"  {label}: no bets"
        n = len(bets)
        wins = sum(w for _, w in bets)
        pnl = sum((p - 1) * (1 - COMM) if w else -1 for p, w in bets)
        exp = sum(1 / p for p, _ in bets)
        return f"  {label}: {n} bets · {wins} won · {pnl:+.1f}pt (ROI {pnl / n:+.0%}) · A/E {wins / exp:.2f}"

    for lab, sel in (("Telegram alerts (8%+)", [r for r in rows if r[6]]),
                     ("logged only (5-8%)", [r for r in rows if not r[6]])):
        out.append(lab)
        out.append(line("at the alert back price", sel, 1))
        out.append(line("at the last pre-play back", sel, 3))
        out.append(line("at the last traded price", sel, 4))
        clv = [(r[1] / r[4] - 1) for r in sel if r[1] and r[4]]
        if clv:
            out.append(f"  closing line value: beat the last traded price before the off in "
                       f"{sum(c > 0 for c in clv) / len(clv):.0%} of alerts · average {sum(clv) / len(clv):+.1%} "
                       f"(consistently positive = the edge is real, even through losing runs)")
        sizes = sorted(r[2] for r in sel if r[2] is not None)
        if sizes:
            out.append(f"  money at the alert price: median £{sizes[len(sizes) // 2]:.0f} · "
                       f"£20+ in {sum(s >= 20 for s in sizes) / len(sizes):.0%} · £100+ in "
                       f"{sum(s >= 100 for s in sizes) / len(sizes):.0%}")
    return "\n".join(out)


# ---------------------------------------------------------------- match card (every match, with EV)

COMM = 0.02


def ev(back: float, p: float) -> float:
    """Expected profit per £1 backed at `back` if our chance p is right, after commission on winnings."""
    return p * (back - 1) * (1 - COMM) - (1 - p)


_NOT_MAIN = ("youth", "junior", "jdc", "senior", "women", "ladies", "cup", "matchplay", "grand prix")


def _comp_match(wanted: str, name: str) -> bool:
    """'world championship' matches 'World Darts Championship 2027' / 'PDC World Championship', not the youth,
    women's, seniors' or JDC ones. Any other wanted text: plain substring."""
    n = name.lower()
    if wanted == "world championship":
        return "world" in n and "championship" in n and not any(x in n for x in _NOT_MAIN)
    return wanted in n


def card(markets: list[dict], books: dict, model: Model, competition: str | None = "world championship",
         now: datetime | None = None) -> str:
    """Every upcoming (not in-play) match: both players' best back, our fair price and EV, best value first.
    competition=None: all darts. Built on the CURRENT last traded prices - most reliable close to the start."""
    now = now or datetime.now(timezone.utc)
    lines, unrated = [], []
    for m in markets:
        if len(m["runners"]) != 2 or "- test" in m["event"].lower():
            continue
        if competition and not _comp_match(competition, m.get("competition") or ""):
            continue
        b = books.get(m["market_id"])
        if not b or b["inplay"] or b["status"] != "OPEN":
            continue
        (s0, n0), (s1, n1) = m["runners"]
        r0, r1 = b["runners"].get(s0), b["runners"].get(s1)
        if not r0 or not r1 or not (r0["ltp"] and r1["ltp"]):
            continue
        p0, p1 = model.player(n0), model.player(n1)
        start = m["start"].strftime("%a %H:%M") if m["start"] else ""
        if not p0 or not p1:
            unrated.append(f"{n0} v {n1} ({start})")
            continue
        c0 = model.chance(r0["ltp"], r1["ltp"], p0, p1)
        sides = []
        for name, r, p in ((n0, r0, c0), (n1, r1, 1 - c0)):
            e = ev(r["back"], p) if r["back"] else None
            sides.append((e if e is not None else -9, name, r["back"], r["size"], 1 / p))
        best = max(sides)[0]
        txt = f"{n0} v {n1} · {start}\n" + "\n".join(
            f"  {'✅' if e >= 0.05 else '·'} {name}: back {bk or 0:.2f} (£{sz:.0f}) · ours {fair:.2f} · EV {e:+.0%}"
            for e, name, bk, sz, fair in sides)
        lines.append((best, txt))
    lines.sort(key=lambda x: -x[0])
    head = (f"🎯 DARTS MATCH CARD{' - ' + competition.title() if competition else ''} · {now:%a %d %b %H:%M} UTC\n"
            f"Test model (last price + finishing + form). EV per £1 after 2% commission; ✅ = +5% or better.\n"
            f"Unproven on the Worlds (sets, stage) - small stakes. Most reliable close to the start.")
    if not lines:
        return head + "\n\nNo upcoming rated matches open right now."
    body = "\n\n".join(t for _, t in lines)
    tail = ("\n\nNot rated (too few matches on record): " + "; ".join(unrated)) if unrated else ""
    return head + "\n\n" + body + tail


def send_card(bf, db, note, competition: str | None = "world championship", hours: float = 36) -> str:
    model = Model.build(db, refit=False)
    now = datetime.now(timezone.utc)
    markets = fetch_markets(bf, now, ahead=timedelta(hours=hours))
    books = fetch_books(bf, [m["market_id"] for m in markets]) if markets else {}
    txt = card(markets, books, model, competition, now)
    for i in range(0, len(txt), 3800):
        note.send(txt[i:i + 3800])
    return txt


# ---------------------------------------------------------------- stats card (Statorium) for upcoming matches

STATS_RECENT = 20


def player_stats(db, recent: int = STATS_RECENT) -> dict:
    """norm(name) -> recent Statorium form: average, 180s per leg, checkout %, matches used."""
    from .dartsstat import ensure as st_ensure
    st_ensure(db)
    from .dartspress import is_sets
    rows = db.execute("""SELECT day, home, away, avg_h, avg_a, s180_h, s180_a, coacc_h, coacc_a, score_h, score_a,
                                legs, league FROM st_match WHERE day != '' ORDER BY day""").fetchall()
    per = {}
    for day, h, a, ah, aa, sh, sa, ch, ca, gh, ga, legs, league in rows:
        # sets formats: the score is in SETS - never count sets as legs (it blew 180s-per-leg rates up)
        n_legs = legs or (((gh or 0) + (ga or 0)) if not is_sets(league) else 0)
        for name, avg, s180, co in ((h, ah, sh, ch), (a, aa, sa, ca)):
            per.setdefault(norm(name), []).append((avg, s180, co, n_legs))
    # 180s rate exactly as backtested in darts180.attach_rates: every earlier match, weighted to recent
    # (half-life RATE_HL matches), and no rate until RATE_MIN matches with 180s data
    from .darts180 import RATE_HL, RATE_MIN
    dec = 0.5 ** (1 / RATE_HL)
    out = {}
    for name, ms in per.items():
        last = ms[-recent:]
        avgs = [x[0] for x in last if x[0]]
        s180 = legs = 0.0
        n180 = 0
        for x in ms:
            if x[1] is not None and x[3]:
                s180, legs, n180 = s180 * dec + x[1], legs * dec + x[3], n180 + 1
        cos = [x[2] for x in last if x[2]]  # 0 = not recorded, not a 0% night
        out[name] = {"n": len(last), "avg": sum(avgs) / len(avgs) if avgs else None, "n180": n180,
                     "s180_leg": s180 / legs if legs and n180 >= RATE_MIN else None,
                     "s180_raw": s180 / legs if legs else None,  # same rate with no minimum - display only
                     "co": sum(cos) / len(cos) if cos else None}
    return out


def _fmt(st) -> str:
    if not st:
        return "no Statorium history"
    parts = [f"avg {st['avg']:.1f}" if st["avg"] else "avg -",
             f"180s/leg {st['s180_leg']:.2f}" if st["s180_leg"] is not None else "180s/leg -",
             f"checkout {st['co']:.0f}%" if st["co"] is not None else "checkout -"]
    return " · ".join(parts) + f" ({st['n']} matches)"


def fetch_180_markets(bf, event_ids: list[str]) -> dict:
    """event id -> [(market name, [(runner, best back, size)])] for every market with '180' in its name."""
    if not event_ids:
        return {}
    f = bf.filters
    cats = bf.client.betting.list_market_catalogue(
        filter=f.market_filter(event_ids=event_ids), market_projection=["EVENT", "RUNNER_DESCRIPTION"],
        max_results=500)
    cats = [c for c in cats if "180" in (c.market_name or "")]
    books = fetch_books(bf, [c.market_id for c in cats]) if cats else {}
    out = defaultdict(list)
    for c in cats:
        b = books.get(c.market_id, {}).get("runners", {})
        rs = []
        for r in c.runners:
            hc = float(r.handicap or 0)
            info = b.get((r.selection_id, hc)) or b.get(r.selection_id) or {}
            label = f"{r.runner_name} {hc:g}" if hc else r.runner_name
            rs.append((label, info.get("back"), info.get("size")))
        rs = [x for x in rs if x[1]]  # only lines with a price
        if rs:
            out[c.event.id if c.event else ""].append((c.market_name, rs))
    return out


LEGS_GUESS = 15  # a World Championship best-of-5-sets match is usually 13-18 legs


def most_180s(lam_a: float, lam_b: float, cap: int = 40) -> tuple[float, float, float]:
    """P(A hits more 180s), P(tie), P(B more) if each player's count is Poisson with the given expected counts."""
    def pmf(lam):
        p, out = math.exp(-lam), []
        for k in range(cap):
            out.append(p)
            p *= lam / (k + 1)
        return out
    a, b = pmf(lam_a), pmf(lam_b)
    tie = sum(x * y for x, y in zip(a, b))
    more_a = sum(a[i] * sum(b[:i]) for i in range(cap))
    return more_a, tie, max(0.0, 1 - more_a - tie)


def _hc_line(hc, books, m, k0, k1, n0, n1) -> str | None:
    """Fair highest-checkout prices from dartshco's model, needs live match odds and both players' form."""
    from .dartshco import hc_prob
    if not hc or not hc[0] or not books:
        return None
    model, form = hc
    bk = books.get(m["market_id"], {}).get("runners", {})
    (s0, _), (s1, _) = m["runners"]
    b0, b1 = (bk.get(s0) or {}).get("back"), (bk.get(s1) or {}).get("back")
    if not b0 or not b1:
        return None
    pm = (1 / b0) / (1 / b0 + 1 / b1)
    pa, pt, pb = hc_prob(model, None, None, pm)
    return (f"  highest checkout fair (from match odds, tested): {n0} {pa:.0%} (fair {1 / pa:.2f}) · tie {pt:.0%} · "
            f"{n1} {pb:.0%} (fair {1 / pb:.2f}) - back only above fair")


def stats_card(markets, stats, m180, competition="world championship", hc=None, books=None) -> str:
    names = set(stats)
    lines = []
    for m in markets:
        if len(m["runners"]) != 2 or "- test" in m["event"].lower():
            continue
        if competition and not _comp_match(competition, m.get("competition") or ""):
            continue
        (_, n0), (_, n1) = m["runners"]
        nm = name_map({norm(n0), norm(n1)}, names)
        s0, s1 = stats.get(nm.get(norm(n0), "")), stats.get(nm.get(norm(n1), ""))
        start = m["start"].strftime("%a %H:%M") if m["start"] else ""
        txt = [f"{n0} v {n1} · {start}", f"  {n0}: {_fmt(s0)}", f"  {n1}: {_fmt(s1)}"]
        if s0 and s1 and min(s0["n"], s1["n"]) >= 10 and s0["s180_leg"] and s1["s180_leg"]:
            pa, pt, pb = most_180s(s0["s180_leg"] * LEGS_GUESS, s1["s180_leg"] * LEGS_GUESS)
            txt.append(f"  rough most-180s chance (~{LEGS_GUESS} legs, untested): {n0} {pa:.0%} (fair {1 / pa:.2f}) · "
                       f"tie {pt:.0%} (fair {1 / pt:.2f}) · {n1} {pb:.0%} (fair {1 / pb:.2f})")
        hl = _hc_line(hc, books, m, nm.get(norm(n0), ""), nm.get(norm(n1), ""), n0, n1)
        if hl:
            txt.append(hl)
        for mname, rs in m180.get(m.get("event_id", ""), []):
            txt.append(f"  {mname}: " + " · ".join(f"{r} {b:.2f} (£{z:.0f})" if b else f"{r} -" for r, b, z in rs))
        lines.append("\n".join(txt))
    head = ("📊 DARTS STATS CARD - last 20 matches on record (Statorium)\n"
            "180s/leg x legs played = expected 180s. Checkout = checkout accuracy.\n"
            "Highest checkout: a big finish is close to a coin flip, so underdogs get the higher checkout far more "
            "often than they win the match - compare the fair price with the bookies by hand.")
    return head + "\n\n" + ("\n\n".join(lines) if lines else "No upcoming matches found.")


def send_stats_card(bf, db, note, competition="world championship", hours: float = 36) -> str:
    now = datetime.now(timezone.utc)
    markets = fetch_markets(bf, now, ahead=timedelta(hours=hours))
    ev_ids = sorted({m.get("event_id") for m in markets if m.get("event_id")})
    try:
        m180 = fetch_180_markets(bf, ev_ids)
    except Exception as e:  # noqa: BLE001
        log.warning("180s markets failed: %s", e)
        m180 = {}
    try:
        books = fetch_books(bf, [m["market_id"] for m in markets])
    except Exception as e:  # noqa: BLE001
        log.warning("match odds failed: %s", e)
        books = {}
    try:
        from .dartshco import live_hc
        hc = live_hc(db)
    except Exception as e:  # noqa: BLE001
        log.warning("highest checkout model failed: %s", e)
        hc = None
    txt = stats_card(markets, player_stats(db), m180, competition, hc, books)
    for i in range(0, len(txt), 3800):
        note.send(txt[i:i + 3800])
    return txt
