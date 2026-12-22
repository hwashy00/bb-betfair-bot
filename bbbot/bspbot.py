"""Paper BSP bot: tonight's value list, backed at Betfair SP unless the money arrives late.

From the exam (unseen 2026 races): handicap value picks at BSP +13%; the ones backed 10%+ from 10 min
before the off lost (-5%), the rest made about +21%. The bot watches each pick on Betfair:
  ~10 min before the scheduled off  -> notes the best back price
  ~1 min before                     -> over 30/1, Class 1-2 or edge 30%+ ? SKIP : BET at BSP (paper - no money)
then stores the actual BSP once the race has gone off. Results settle from the nightly results.
Every decision goes to Telegram. Runs once a day from cron and exits after the last pick.

Second paper rule (jumps only): HELD-UP horses (usual running style from their recent race comments) that
shorten 10%+ from 10 min to 1 min before the off -> paper bet at BSP. In the 2016-26 test, held-up jumpers
backed 10%+ late made about +8% at BSP (+12% when backed 20%+). Only the bets are sent to Telegram.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from .notify import OLD_ALERTS  # noqa: E402

log = logging.getLogger(__name__)

HORSE_RACING = "7"
try:
    from zoneinfo import ZoneInfo
    _LONDON = ZoneInfo("Europe/London")
except Exception:  # noqa: BLE001
    _LONDON = None
SHORTEN = 1.10  # skip if the 1-min price is 10%+ shorter than the 10-min price
MAX_PRICE = 31.0  # skip anything over 30/1 at 1 min (exam: bets +19.9% -> +25.0% at BSP with this cap)
AT_10 = timedelta(minutes=10, seconds=30)
AT_1 = timedelta(seconds=75)
GIVE_UP_BSP = timedelta(hours=3)  # BSP stays on the closed market book for a while


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)", "", str(name or "").lower()))


TABLES = {"value": "bsppaper", "holdup": "holdpaper", "flat": "flatpaper"}  # flat: GB Class 5-7 Flat list (15 Dec)
JUMPS = re.compile(r"\b(hrd|hurdle|chs|chase|nhf|inhf|bumper)\b", re.I)


def ensure(db) -> None:
    for t in TABLES.values():
        db.execute(f"CREATE TABLE IF NOT EXISTS {t} (day TEXT, race_id TEXT, horse_id TEXT, horse TEXT, race TEXT,"
                   " market_id TEXT, sel INTEGER, start TEXT, p10 REAL, p1 REAL, decision TEXT, bsp REAL,"
                   " PRIMARY KEY (day, horse_id))")
    db.commit()


def usual_styles(db, names: set[str]) -> dict[str, str]:
    """norm(horse name) -> usual running style F/P/M/H from its last 6 race comments (2+ needed)."""
    from datetime import date as _d, timedelta as _td

    from .pace import SCORE
    since = (_d.today() - _td(days=730)).isoformat()
    seen: dict[str, list] = {}
    for horse, style in db.execute("SELECT r.horse, r.style FROM runs r JOIN races2 ra USING(race_id)"
                                   " WHERE ra.date >= ? AND r.style IS NOT NULL ORDER BY ra.date DESC", (since,)):
        k = norm(horse)
        if k in names and len(seen.setdefault(k, [])) < 6:
            seen[k].append(style)
    out = {}
    for k, codes in seen.items():
        codes = [c for c in codes if c in SCORE]
        if len(codes) >= 2:
            avg = sum(SCORE[c] for c in codes) / len(codes)
            out[k] = "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"
    return out


def holdup_candidates(db, markets: list[dict]) -> list[dict]:
    """Every held-up runner in today's GB/IRE jumps WIN markets."""
    jumps = [m for m in markets if JUMPS.search(m.get("name") or "")]
    names = {norm(nm) for m in jumps for nm in m["runners"].values()}
    sty = usual_styles(db, names)
    out = []
    for m in jumps:
        hhmm = m["start"].astimezone(_LONDON).strftime("%H:%M") if _LONDON else m["start"].strftime("%H:%M")
        for sel, nm in m["runners"].items():
            if sty.get(norm(nm)) == "H":
                out.append({"kind": "holdup", "race_id": m["market_id"], "horse_id": f"bf{sel}", "horse": nm,
                            "race": f"{m['venue']} {hhmm}", "market_id": m["market_id"], "sel": int(sel),
                            "start": m["start"]})
    return out


def picks_for(db, day: str, table: str = "valuepicks") -> list[dict]:
    from .values import _ensure
    _ensure(db, table)
    rows = db.execute(f"SELECT race_id, horse_id, horse, race, ours, price, cls, flag FROM {table}"
                      " WHERE day=? AND COALESCE(watch, 0)=0", (day,)).fetchall()
    return one_per_race([{"race_id": r, "horse_id": h, "horse": n, "race": rc,
                          "edge": (px * o - 1) if (px and o) else None, "cls": c, "flag": fl or "", "night": px}
                         for r, h, n, rc, o, px, c, fl in rows])


def match(picks: list[dict], markets: list[dict]) -> list[dict]:
    """markets: [{market_id, venue, start (aware UTC), runners {sel: name}}]. A horse runs once a day,
    so its name finds it; the venue breaks the rare tie."""
    by_name: dict[str, list] = {}
    for m in markets:
        for sel, nm in m["runners"].items():
            by_name.setdefault(norm(nm), []).append((m, sel))
    out = []
    for p in picks:
        hits = by_name.get(norm(p["horse"]), [])
        if len(hits) > 1:
            course = norm(p["race"].rsplit(" ", 1)[0])
            hits = [h for h in hits if norm(h[0]["venue"])[:5] == course[:5]] or hits[:1]
        if hits:
            m, sel = hits[0]
            out.append({**p, "market_id": m["market_id"], "sel": int(sel), "start": m["start"]})
        else:
            log.warning("bspbot: %s not found on Betfair", p["horse"])
    return out


TOP_CLASS = ("C1", "C2")  # Class 1-2 handicaps: -6% at BSP, lost in 2025 AND 2026 and on the random sample
DRIFT = 1.5  # Harry: 1-min Betfair price 1.5x+ the night-before bookie price - exam: 1.5-2x -14%, 2-3x 0 from 30
MAX_EDGE = 0.30  # edge 30%+: -11% at BSP (both years, random sample -43%) - fine at night-before prices, not at BSP


def decide(p10: float | None, p1: float | None, edge: float | None = None, cls: str | None = None,
           flag: str = "", night: float | None = None) -> str:
    if not p1:
        return "missed"
    if cls in TOP_CLASS:
        return "c12"
    # edge 30%+ is BET since 14 Dec evening (exam +45% at BSP both years; tagged ⚡ and tracked in the report)
    if "flopped on comeback" in (flag or ""):  # Harry: goes well fresh but flopped on its return - our picks -37%
        return "flop"
    if "inexperienced claimer" in (flag or ""):  # 7lb/10lb claimer, 1-4 wins in 12m - our picks -16% to -67% at BSP
        return "claimer"
    if "big trip change" in (flag or ""):  # Harry 14 Dec: 4f+ trip move, our picks -40% to -83% at BSP
        return "trip"
    if "flopped when fit" in (flag or ""):  # fancied flop when already fit, after a poor run: -62% at BSP
        return "fitflop"
    if "never travelled on comeback" in (flag or ""):  # 2nd run back, comeback never travelled: -29% at BSP
        return "notrav"
    # the late-money skip was dropped 13 Dec 2026: on the random sample the skipped horses still made ~+30% at BSP
    # drifters 1.5x+ are BET since 14 Dec evening (exam +39% at BSP, live bot -13% -> -4% without the skip;
    # tagged 📉 and tracked)
    if p1 > MAX_PRICE:
        return "long"
    return "bet"


def left_out(p: dict) -> str | None:
    """Why a value pick is left out before racing (the 30/1 cap is only known at 1 min)."""
    if p.get("cls") in TOP_CLASS:
        return "Class 1-2"
    fl = p.get("flag") or ""
    if "flopped on comeback" in fl:
        return "flopped on comeback, has won fresh"
    if "inexperienced claimer" in fl:
        return "inexperienced claimer"
    if "big trip change" in fl:
        return "big trip change (4f+)"
    if "flopped when fit" in fl:
        return "flopped when fit, after a poor run"
    if "never travelled on comeback" in fl:
        return "2nd run back, never travelled on comeback"
    if p.get("max1"):
        return "2nd pick in the race (max 1 per race, biggest edge)"
    return None


def one_per_race(picks: list[dict]) -> list[dict]:
    """Max 1 bet per race: of the picks NOT already left out, the biggest edge plays; the rest get max1=True
    (exam: +20.7% vs +15.7% backing all; live list +3% -> +10%, bot -5% -> +2%)."""
    by: dict = {}
    for p in picks:
        p.pop("max1", None)
        if not left_out(p):
            by.setdefault(p.get("race"), []).append(p)
    for group in by.values():
        group.sort(key=lambda q: -(q.get("edge") or 0))
        for q in group[1:]:
            q["max1"] = True
    return picks


def tags(p: dict) -> list[str]:
    """Things the bot BETS but tracks separately (14 Dec evening: tested in the backtest, not proven live)."""
    out = []
    if (p.get("edge") or 0) >= MAX_EDGE:
        out.append("⚡ edge 30%+")
    if p.get("cls") == "IRE":
        out.append("🇮🇪 Ireland")
    if p.get("night") and p.get("p1") and p["p1"] >= p["night"] * DRIFT:
        out.append("📉 drifted 1.5x+")
    return out


def plan_text(db, day: str) -> str:
    """Today's value list as the bot will play it: bets (at BSP, unless over 30/1 at 1 min) and left-outs, by time."""
    picks = picks_for(db, day)
    try:
        flat = picks_for(db, day, "valuepicks_flat")
    except Exception:  # noqa: BLE001
        flat = []
    if not picks and not flat:
        return f"🤖 Bot plan {day}: nothing on the value list"

    def when(p):
        return str(p["race"]).rsplit(" ", 1)[-1].zfill(5)
    bets = [p for p in picks if not left_out(p)]
    outs = [p for p in picks if left_out(p)]
    lines = [f"🤖 BOT PLAN {day} · {len(bets)} paper bets at BSP (skipped at the off if over 30/1 or drifted 1.5x+ last night's price) · {len(outs)} left out"]
    for p in sorted(bets, key=when):
        e = f" +{p['edge']:.0%}" if p.get("edge") is not None else ""
        lines.append(f"  ✅ {p['race']} {p['horse']}{e}{(' · ' + p['cls']) if p.get('cls') else ''}")
    if outs:
        lines.append("Left out:")
        for p in sorted(outs, key=when):
            lines.append(f"  ⏭️ {p['race']} {p['horse']} – {left_out(p)}")
    if flat:
        fb = [p for p in flat if not p.get("max1")]
        lines.append(f"🏇 FLAT (GB Class 5-7 handicaps) · {len(fb)} paper bets at BSP (skipped at the off if over 30/1)")
        for p in sorted(flat, key=when):
            e = f" +{p['edge']:.0%}" if p.get("edge") is not None else ""
            lines.append(f"  {'⏭️' if p.get('max1') else '✅'} {p['race']} {p['horse']}{e}"
                         + (" – 2nd pick in the race" if p.get("max1") else ""))
    return "\n".join(lines)


def decide_holdup(p10: float | None, p1: float | None) -> str:
    """Held-up horse: paper bet only if the money came - 10%+ shorter at 1 min than at 10 min."""
    if not p1 or not p10:
        return "missed"
    if p1 * SHORTEN > p10:
        return "pass"
    return "long" if p1 > MAX_PRICE else "bet"


def message(p: dict) -> str:
    if p.get("kind") == "holdup":
        return (f"🐢 HELD-UP + LATE MONEY · PAPER BET at BSP · {p['race']} {p['horse']} · 10m {p['p10']:.2f} → "
                f"1m {p['p1']:.2f} ({p['p1'] / p['p10'] - 1:+.0%})")
    p10 = f"{p['p10']:.2f}" if p.get("p10") else "-"
    p1 = f"{p['p1']:.2f}" if p.get("p1") else "-"
    head = {"bet": "🏇 FLAT PAPER BET at BSP" if p.get("kind") == "flat" else "🤖 PAPER BET at BSP", "skip": "⏭️ SKIP (money came late)", "long": "⏭️ SKIP (over 30/1)",
            "c12": "⏭️ SKIP (Class 1-2)", "edge30": "⏭️ SKIP (edge 30%+)",
            "flop": "⏭️ SKIP (flopped on comeback, has won fresh)", "claimer": "⏭️ SKIP (inexperienced claimer)",
            "missed": "⚠️ missed (no price)"}
    tg = " · " + " ".join(tags(p)) if p.get("decision") == "bet" and tags(p) else ""
    mv = ""
    if p.get("p10") and p.get("p1"):
        mv = f" ({p['p1'] / p['p10'] - 1:+.0%})"
    late = " · 💰 backed late" if p.get("p10") and p.get("p1") and p["p1"] * SHORTEN <= p["p10"] else ""
    return (f"{head.get(p['decision'], '⏭️ SKIP (' + str(p['decision']) + ')')} · {p['race']} {p['horse']}"
            f" · 10m {p10} → 1m {p1}{mv}{late}{tg}")


class Bot:
    def __init__(self, bf, db, note, day: str):
        self.bf, self.db, self.note, self.day = bf, db, note, day
        ensure(db)
        # fail fast if a heavy job holds the DB: a 120s wait would miss other races' 1-min checks
        db.execute("PRAGMA busy_timeout = 3000")

    def markets(self) -> list[dict]:
        f = self.bf.filters
        now = datetime.now(timezone.utc)
        cats = self.bf.client.betting.list_market_catalogue(
            filter=f.market_filter(event_type_ids=[HORSE_RACING], market_countries=["GB", "IE"],
                                   market_type_codes=["WIN"],
                                   market_start_time=f.time_range(
                                       from_=(now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       to=(now + timedelta(hours=14)).strftime("%Y-%m-%dT%H:%M:%SZ"))),
            market_projection=["RUNNER_DESCRIPTION", "EVENT", "MARKET_START_TIME"], max_results=1000)
        out = []
        for c in cats:
            st = c.market_start_time
            if st.tzinfo is None:
                st = st.replace(tzinfo=timezone.utc)
            out.append({"market_id": c.market_id, "name": getattr(c, "market_name", "") or "",
                        "venue": (c.event.venue or c.event.name) if c.event else "",
                        "start": st, "runners": {r.selection_id: r.runner_name for r in c.runners or []}})
        return out

    def prices(self, market_ids: list[str]) -> dict:
        return self.bf.best_backs(market_ids) if market_ids else {}

    def bsps(self, market_ids: list[str]) -> dict:
        f = self.bf.filters
        out = {}
        for i in range(0, len(market_ids), 10):
            for b in self.bf.client.betting.list_market_book(
                    market_ids=market_ids[i:i + 10],
                    price_projection=f.price_projection(price_data=f.price_data(sp_available=True))):
                for r in b.runners:
                    sp = getattr(getattr(r, "sp", None), "actual_sp", None)
                    try:  # Betfair sends 'NaN' / 'Infinity' as TEXT before the SP is known (19 Dec: crashed every step)
                        sp = float(sp)
                    except (TypeError, ValueError):
                        continue
                    if sp == sp and 1 < sp < 10000:
                        out[(b.market_id, r.selection_id)] = sp
        return out

    def load(self) -> list[dict]:
        markets = self.markets()
        self._markets = markets
        try:  # LIVE paper test of the two locked rules (17 Dec 2026): 60/30/10-min best-back snapshots
            from .livetest import LiveTest
            self.live = LiveTest(self.db, self.note, self.day, markets, getattr(self, "cards", None))
            try:
                self.live.register()
            except Exception:  # noqa: BLE001 - the watchdog's list must never stop the live test
                log.exception("bspbot: livewatch list")
        except Exception:  # noqa: BLE001
            log.exception("bspbot: livetest")
            self.live = None
        picks = [{**p, "kind": "value"} for p in match(picks_for(self.db, self.day), markets)]
        try:  # the Flat list (GB Class 5-7 handicaps) - same bot, own table and tally, from 15 Dec 2026
            have = {norm(p["horse"]) for p in picks}
            picks += [{**p, "kind": "flat"} for p in match(picks_for(self.db, self.day, "valuepicks_flat"), markets)
                      if norm(p["horse"]) not in have]
        except Exception:  # noqa: BLE001
            log.exception("bspbot: flat picks")
        try:
            from .values import _ensure
            _ensure(self.db)
            # our value-list horses (watch ones too) are the main bot's job: held-up + backed late lost 19% on them
            listed = {norm(r[0]) for r in self.db.execute("SELECT horse FROM valuepicks WHERE day=?", (self.day,))}
            picks += [p for p in holdup_candidates(self.db, markets) if norm(p["horse"]) not in listed]
        except Exception:  # noqa: BLE001 - the value rule must run even if styles fail
            log.exception("bspbot: held-up candidates")
        for kind, table in TABLES.items():
            saved = {r[0]: r for r in self.db.execute(
                f"SELECT horse_id, p10, p1, decision, bsp FROM {table} WHERE day=?", (self.day,))}
            for p in picks:
                if p["kind"] != kind:
                    continue
                s = saved.get(p["horse_id"])
                p["p10"], p["p1"], p["decision"], p["bsp"] = (s[1], s[2], s[3], s[4]) if s else (None,) * 4
        return picks

    def save(self, p: dict) -> bool:
        """Write the pick. A heavy job (valuetest, downloads) can hold the history DB past the 120s timeout:
        then the row is marked dirty and written on a later pass instead of being lost (12 Dec 2026: 28 BSPs lost)."""
        try:
            self.db.execute(f"INSERT OR REPLACE INTO {TABLES[p.get('kind', 'value')]} VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (self.day, p["race_id"], p["horse_id"], p["horse"], p["race"], p["market_id"], p["sel"],
                             p["start"].isoformat(), p["p10"], p["p1"], p["decision"], p["bsp"]))
            self.db.commit()
            p.pop("_dirty", None)
            return True
        except sqlite3.OperationalError as e:
            log.warning("bspbot: couldn't save %s (%s) - will retry", p["horse"], e)
            p["_dirty"] = True
            return False

    def step(self, picks: list[dict], now: datetime) -> bool:
        """One pass. Returns True while there is still something to do."""
        # 19 Dec: the live test runs FIRST and on its own - a BSP error used to abort the whole step every 20s,
        # so the live test took 30-min prices for only 4 races all day
        if getattr(self, "live", None):
            try:
                self.live.step(now, self.prices)
            except Exception:  # noqa: BLE001
                log.exception("bspbot: livetest step")
        for p in picks:
            if p.get("_dirty"):
                self.save(p)
        due10 = [p for p in picks if p["p10"] is None and p["decision"] is None and now >= p["start"] - AT_10]
        due1 = [p for p in picks if p["decision"] is None and now >= p["start"] - AT_1]
        need = sorted({p["market_id"] for p in due10 + due1})
        books = self.prices(need)
        for p in due10:
            b = books.get(p["market_id"]) or {}
            if not b.get("inplay"):
                px = (b.get("runners") or {}).get(p["sel"])
                p["p10"] = px[0] if px else None
                self.save(p)
        for p in due1:
            b = books.get(p["market_id"]) or {}
            px = None if b.get("inplay") else (b.get("runners") or {}).get(p["sel"])
            p["p1"] = px[0] if px else None
            hold = p.get("kind") == "holdup"
            p["decision"] = (decide_holdup(p["p10"], p["p1"]) if hold
                             else "max1" if p.get("max1") and p["p1"]
                             else decide(p["p10"], p["p1"], p.get("edge"), p.get("cls"), p.get("flag", ""), p.get("night")))
            self.save(p)
            if (not hold and p["decision"] not in ("c12", "edge30", "flop", "claimer", "trip", "fitflop", "notrav", "max1")) or p["decision"] == "bet":
                if OLD_ALERTS:  # Harry 21 Dec: old model - logged, not sent
                    self.note.send(message(p))
        want_bsp = [p for p in picks if p["decision"] and p["bsp"] is None and now >= p["start"]
                    and now < p["start"] + GIVE_UP_BSP]
        if want_bsp:
            try:
                sps = self.bsps(sorted({p["market_id"] for p in want_bsp}))
                for p in want_bsp:
                    sp = sps.get((p["market_id"], p["sel"]))
                    if sp:
                        p["bsp"] = sp
                        self.save(p)
            except Exception:  # noqa: BLE001
                log.exception("bspbot: value-pick BSP")
        more_bsp = self.capture_all_bsp(now)
        return more_bsp or any(p["decision"] is None or p.get("_dirty")
                               or (p["bsp"] is None and now < p["start"] + GIVE_UP_BSP) for p in picks)

    def capture_all_bsp(self, now: datetime) -> bool:
        """Every runner's BSP in every GB/IRE win market (pricelog.bspall). True while markets are still to come."""
        from . import pricelog
        ms = getattr(self, "_markets", None) or []
        done = self.__dict__.setdefault("_bsp_done", set())
        due = [m for m in ms if m["market_id"] not in done and now >= m["start"] + timedelta(minutes=2)
               and now < m["start"] + GIVE_UP_BSP]
        if due:
            try:
                sps = self.bsps([m["market_id"] for m in due])
                pricelog.save_bsp(self.db, self.day, due, sps)
                done.update({mid for mid, _ in sps})
            except Exception:  # noqa: BLE001
                log.exception("bspbot: every-runner BSP")
        for m in ms:  # give up on a market after GIVE_UP_BSP
            if now >= m["start"] + GIVE_UP_BSP:
                done.add(m["market_id"])
        return any(m["market_id"] not in done for m in ms)

    def run(self, poll: float = 20.0, stop_hour_utc: int = 22) -> None:
        try:  # the day's plan first, so the bets can be followed (and copied) before racing
            if OLD_ALERTS:
                self.note.send(plan_text(self.db, self.day))
        except Exception:  # noqa: BLE001
            log.exception("bspbot plan")
        picks = self.load()
        if not picks and not getattr(self, "_markets", None):
            log.info("bspbot: nothing on the value list for %s", self.day)
            return
        nv = sum(p["kind"] == "value" for p in picks)
        nh = len(picks) - nv
        nf = sum(p["kind"] == "value" and (p.get("cls") in TOP_CLASS or (p.get("edge") or 0) >= MAX_EDGE
                                            or "flopped on comeback" in p.get("flag", "")
                                            or "inexperienced claimer" in p.get("flag", "")) for p in picks)
        if OLD_ALERTS:
            self.note.send(f"🤖 Paper bots on (no money): {nv} value picks ({nf} left out: Class 1-2, edge 30%+, comeback flop or inexperienced claimer) – back "
                       f"at BSP at 1 min unless over 30/1 · 🐢 {nh} held-up jumpers watched – paper bet at BSP if "
                       f"backed 10%+ from 10 min to 1 min, 30/1 or shorter.")
        while True:
            now = datetime.now(timezone.utc)
            if now.hour >= stop_hour_utc:
                break
            try:
                self.bf.keep_alive()
                if not self.step(picks, now):
                    break
            except Exception:  # noqa: BLE001
                log.exception("bspbot step")
            try:  # never sleep holding an open write - it locks history.sqlite for every other job (17 Dec)
                self.db.commit()
            except Exception:  # noqa: BLE001
                log.exception("bspbot commit")
            time.sleep(poll)
        bets = [p for p in picks if p["decision"] == "bet" and p["kind"] == "value"]
        skips = [p for p in picks if p["decision"] in ("skip", "long", "c12", "edge30", "flop", "claimer")]
        hb = [p for p in picks if p["decision"] == "bet" and p["kind"] == "holdup"]
        fb = [p for p in picks if p["decision"] == "bet" and p["kind"] == "flat"]
        if OLD_ALERTS:
            self.note.send(f"🤖 Paper bots done for {self.day}: value {len(bets)} paper bets, {len(skips)} skipped · "
                       f"🐢 held-up {len(hb)} paper bets · 🏇 Flat {len(fb)} paper bets. Results tomorrow at 17:30.")


NEW_RULES = "2026-12-15"  # LOCKED 14 Dec evening: skips Class 1-2, comeback flop, claimer, big trip change, fit flop, never travelled, max 1 per race, over 30/1; edge 30%+ / Ireland / drifters bet but tagged


def _settle(hist, table: str, decisions: tuple, since: str = "") -> dict:
    agg = {d: [0, 0, 0.0] for d in decisions}
    for _day, _hid, dec, w, pl, _p1 in _settled_rows(hist, table, decisions, since):
        a = agg[dec]
        a[0] += 1
        a[1] += w
        a[2] += pl
    return agg


def _settled_rows(hist, table: str, decisions: tuple, since: str = "") -> list:
    """(day, horse_id, decision, won, P/L at BSP, p1) for every settled row."""
    rows = hist.db.execute(f"SELECT day, race_id, horse_id, horse, decision, bsp, p1 FROM {table}"
                           f" WHERE decision IN ({','.join('?' * len(decisions))}) AND day >= ?",
                           (*decisions, since)).fetchall()
    days = {r[0] for r in rows}
    won, by_name, res_bsp = {}, {}, {}
    if days:
        for d, rc in hist.races():
            if d not in days:
                continue
            for rn in rc.get("runners") or []:
                pos = str(rn.get("position") or "").strip()
                if pos:
                    won[(rc.get("race_id"), rn.get("horse_id"))] = pos == "1"
                    by_name[(d, norm(rn.get("horse")))] = pos == "1"
                    try:
                        rb = float(rn.get("bsp") or 0)
                    except (TypeError, ValueError):
                        rb = 0.0
                    if rb > 1:
                        res_bsp[(d, norm(rn.get("horse")))] = rb
    out = []
    for day, rid, hid, horse, dec, bsp, p1 in rows:
        w = won.get((rid, hid), by_name.get((day, norm(horse))))
        # BSP the bot missed: the results feed's BSP, else the 1-min price it saw (close to BSP in the late test)
        bsp = bsp or res_bsp.get((day, norm(horse))) or p1
        if w is None or not bsp:
            continue
        out.append((day, hid, dec, int(w), (bsp - 1) * 0.98 if w else -1.0, p1))
    return out


def _tag_lines(hist, since: str) -> list[str]:
    """The bets with a ⚡/🇮🇪/📉 tag, tracked on their own (bet since 14 Dec evening, still on trial)."""
    from .values import _ensure
    _ensure(hist.db)
    vp = {(d, h): (px, o, c) for d, h, px, o, c in hist.db.execute(
        "SELECT day, horse_id, price, ours, cls FROM valuepicks")}
    agg: dict = {}
    for day, hid, _dec, w, pl, p1 in _settled_rows(hist, "bsppaper", ("bet",), since):
        px, o, c = vp.get((day, hid), (None, None, None))
        for t in tags({"edge": (px * o - 1) if (px and o) else None, "cls": c, "night": px, "p1": p1}):
            a = agg.setdefault(t, [0, 0, 0.0])
            a[0] += 1
            a[1] += w
            a[2] += pl
    return [f"of which {t}: {n} · {w} won · {pl:+.1f}pt (ROI {pl / n:+.0%})" for t, (n, w, pl) in agg.items()]


def report(hist) -> str:
    """Settled paper bets (and the skips/passes, to see whether the filter helps), from stored BSP + results."""
    ensure(hist.db)
    return (_report(hist, NEW_RULES, f"Paper bots, NEW rules since {NEW_RULES[8:]}/{NEW_RULES[5:7]}")
            + "\n" + _report(hist, "", "All days incl. old rules"))


def _report(hist, since: str, title: str) -> str:
    parts = []
    for table, labels in (("bsppaper", (("bet", "🤖 value paper bets"), ("skip", "skipped"), ("long", "skipped over 30/1"),
                                         ("c12", "skipped Class 1-2"), ("edge30", "skipped edge 30%+"),
                                         ("flop", "skipped comeback flop (won fresh)"),
                                         ("claimer", "skipped inexperienced claimer"),
                                         ("drift", "skipped drifter (1.5x+ last night's price)"),
                                         ("trip", "skipped big trip change"), ("fitflop", "skipped fit flop"),
                                         ("notrav", "skipped 2nd run back, never travelled"),
                                         ("max1", "skipped 2nd pick in race"))),
                          ("holdpaper", (("bet", "🐢 held-up backed late"), ("pass", "held-up not backed"),
                                         ("long", "held-up backed late, over 30/1"))),
                          ("flatpaper", (("bet", "🏇 Flat paper bets"), ("long", "Flat skipped over 30/1"),
                                         ("max1", "Flat skipped 2nd pick in race")))):
        agg = _settle(hist, table, tuple(k for k, _ in labels), since)
        for dec, lab in labels:
            n, w, pl = agg[dec]
            if n:
                parts.append(f"{lab}: {n} · {w} won · {pl:+.1f}pt (ROI {pl / n:+.0%})")
            if table == "bsppaper" and dec == "bet" and n:
                parts += _tag_lines(hist, since)
    return f"{title} (1pt at BSP, 2% commission) – " + (" | ".join(parts) or "nothing settled yet")


def bets_text(hist, since: str = NEW_RULES) -> str:
    """Harry 19 Dec: every paper bet the three bots made since `since`, one line each, with the result."""
    names = {"value": "🤖 VALUE paper bets (old model's picks after the skip rules)",
             "holdup": "🐢 HELD-UP + LATE MONEY paper bets (held-up jumper, 10%+ shorter 10 min -> 1 min, 30/1 or under)",
             "flat": "🏇 FLAT paper bets (GB Class 5-7 Flat list)"}
    out = [f"PAPER BETS since {since} - 1pt at BSP, 2% commission · pending = no result yet"]
    for kind, table in TABLES.items():
        try:
            rows = hist.db.execute(f"SELECT day, race_id, horse_id, horse, race, p10, p1, bsp FROM {table}"
                                   " WHERE decision='bet' AND day >= ? ORDER BY day, race", (since,)).fetchall()
        except Exception:  # noqa: BLE001
            continue
        settled = {(d, h): (w, pl) for d, h, _dec, w, pl, _p1 in _settled_rows(hist, table, ("bet",), since)}
        tot, n, wins = 0.0, 0, 0
        out.append(f"\n{names[kind]}: {len(rows)} bets")
        for day, _rid, hid, horse, race, p10, p1, bsp in rows:
            s = settled.get((day, hid))
            res = "pending" if not s else ("WON" if s[0] else "lost") + f" {s[1]:+.1f}pt"
            if s:
                n += 1
                wins += s[0]
                tot += s[1]
            out.append(f"  {day} {race or ''} {horse} · 10m {p10 or '-'} → 1m {p1 or '-'} · BSP {bsp or '-'} · {res}")
        if n:
            out.append(f"  = {n} settled · {wins} won · {tot:+.1f}pt (ROI {tot / n:+.0%})")
    return "\n".join(out)
