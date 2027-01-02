"""CLI.

Own value detection (SOURCE=oddsapi, default):
  python -m bbbot sports    # list Odds API sport keys (free)
  python -m bbbot scan      # one-off: Pinnacle fair vs Betfair for games in the next LOOKAHEAD_HOURS
  python -m bbbot run       # main loop (paper unless MODE=live)

BetBurger (SOURCE=betburger):
  python -m bbbot dump      # save one raw BetBurger response to dumps/
  python -m bbbot inspect   # list bet types seen, to fill BET_TYPE_OUTCOMES

Both:
  python -m bbbot settle    # settle closed markets in the ledger
  python -m bbbot report    # P&L, ROI, avg EV, CLV, skip reasons
"""
from __future__ import annotations

import argparse
import json
import re
import logging
import os
import sys
import time
from pathlib import Path
from collections import Counter

from .config import Config
from .ledger import Ledger
from .signals import parse_response

log = logging.getLogger("bbbot")


def _bb(cfg: Config):
    from .betburger import BetBurgerClient

    return BetBurgerClient(cfg.bb_url, cfg.bb_token, cfg.bb_filter_id, cfg.bb_per_page, cfg.dump_dir)


def _bf(cfg: Config):
    from .betfair import Betfair

    bf = Betfair(cfg.bf_username, cfg.bf_password, cfg.bf_app_key, cfg.bf_certs_dir, cfg.bf_login)
    bf.login()
    return bf


def cmd_dump(cfg: Config) -> None:
    payload = _bb(cfg).fetch(dump=True)
    signals, rejects = parse_response(payload)
    print(f"bets: {len(payload.get('bets') or [])}  parsed: {len(signals)}  rejected: {len(rejects)}")
    for raw, why in rejects[:5]:
        print("  reject", why, "keys:", sorted(raw.keys()))
    if payload.get("bets"):
        print("first bet keys:", sorted(payload["bets"][0].keys()))
    print("top-level keys:", sorted(payload.keys()))


def cmd_inspect(cfg: Config, rounds: int = 5) -> None:
    bb = _bb(cfg)
    seen: Counter = Counter()
    examples: dict[str, str] = {}
    for i in range(rounds):
        signals, _ = parse_response(bb.fetch())
        for s in signals:
            seen[s.bet_type] += 1
            examples.setdefault(s.bet_type, f"{s.home} v {s.away} @ {s.odds} param={s.bet_param} links={s.links[:1]}")
        if i < rounds - 1:
            time.sleep(cfg.poll_seconds)
    print("bet_type  count  example  -> mapped outcome")
    for bt, n in seen.most_common():
        print(f"{bt:>8}  {n:>5}  {examples[bt]}  -> {cfg.outcome_for(bt)}")
    print('\nMap win/draw types in .env, e.g. BET_TYPE_OUTCOMES={"1":"home","2":"away","3":"draw"}')


def _scanner(cfg: Config, bf):
    from .oddsapi import OddsApi
    from .scanner import Scanner

    return Scanner(cfg, bf, OddsApi(cfg.odds_api_key))


def cmd_sports(cfg: Config) -> None:
    from .oddsapi import OddsApi

    for sp in OddsApi(cfg.odds_api_key).sports():
        if sp.get("group") == "Soccer" or sp["key"].startswith("soccer"):
            mark = "*" if sp["key"] in cfg.sport_keys else " "
            print(f"{mark} {sp['key']:<40} {sp.get('title', '')}")
    print("\n* = in SPORT_KEYS")


def cmd_scan_alerts(cfg: Config) -> None:
    from .alerts import exchange_alerts
    from .pricing import ev_after_commission
    from .scanner import OUTCOMES

    sc = _scanner(cfg, None)
    sports = sc.active_sports()
    if not sports:
        print(f"no games in the next {cfg.lookahead_hours}h for SPORT_KEYS")
        return
    refs = sc.fetch_refs(sports)
    if cfg.bf_app_key and cfg.bf_username:
        from .bfprices import BetfairPrices

        n = BetfairPrices(_bf(cfg), cfg.exchange_book).attach(refs)
        print(f"Betfair API priced {n} football markets")
    rows = []
    for r in refs:
        ex = {oc: pr for bk, oc, pr in r.softs if bk == cfg.exchange_book}
        for oc in r.probs:
            if oc in ex:
                rows.append((ev_after_commission(r.probs[oc], ex[oc], cfg.commission), 1 / r.probs[oc], ex[oc], oc,
                             f"{r.home} v {r.away}", r.age_s, r.book_ages.get(cfg.exchange_book, -1)))
    rows.sort(reverse=True)
    print(f"{len(refs)} fixtures, {len(rows)} outcomes with Betfair prices\n")
    print(f"{'EV':>7}  {'fair':>6}  {'BF':>6}  {'pinAge':>6}  {'bfAge':>6}  outcome  event")
    for ev, fair, bf, oc, name, pa, ba in rows[:25]:
        print(f"{ev*100:+6.1f}%  {fair:6.2f}  {bf:6.2f}  {pa:5.0f}s  {ba:5.0f}s  {oc:<7}  {name}")
    alerts = exchange_alerts(refs, cfg)
    print(f"\n{len(alerts)} alert(s) would be sent:")
    for a in alerts:
        print("\n" + a.text())
    print(f"\nOdds API credits left: {sc.api.remaining}")


def cmd_scan(cfg: Config) -> None:
    if cfg.mode == "alert":
        cmd_scan_alerts(cfg)
        return
    sc = _scanner(cfg, _bf(cfg))
    sports = sc.active_sports()
    if not sports:
        print(f"no games in the next {cfg.lookahead_hours}h for SPORT_KEYS")
        return
    refs = sc.fetch_refs(sports)
    stale = sum(r.age_s > cfg.max_ref_age_s for r in refs)
    cands, table = sc.evaluate(refs)
    table.sort(key=lambda r: r["ev"], reverse=True)
    print(f"{len(refs)} fixtures, {stale} stale Pinnacle prices skipped, {len(table)} outcomes priced on Betfair\n")
    print(f"{'EV':>7}  {'fair':>6}  {'BF':>6}  {'£avail':>7}  outcome  event")
    for r in table[:25]:
        flag = " <<" if cfg.min_edge <= r["ev"] <= cfg.max_edge else ""
        print(f"{r['ev']*100:+6.1f}%  {r['fair']:6.2f}  {r['bf']:6.2f}  {r['size']:7.0f}  {r['outcome']:<7}  "
              f"{r['event']}  {r['start']:%a %H:%M}{flag}")
    for a in sc.soft_alerts(refs):
        print("\n" + a.text())
    print(f"\nOdds API credits left: {sc.api.remaining}")


def _run_oddsapi(cfg: Config, bf, ledger, engine) -> None:
    from .notify import Notifier

    sc = _scanner(cfg, bf)
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    log.info("est. Odds API credits/month: ~%d (check your plan)", cfg.monthly_credit_estimate())
    note.send(f"bbbot started ({cfg.mode}), {len(cfg.sport_keys)} leagues")
    last_settle = 0.0
    last_report_day = None
    while True:
        if cfg.kill_switch_on():
            log.warning("kill switch file '%s' present - idling", cfg.kill_switch_file)
            time.sleep(10)
            continue
        t0 = time.time()
        try:
            bf.keep_alive()
            sports = sc.active_sports()
            if sports:
                refs = sc.fetch_refs(sports)
                for r in refs:
                    ledger.record_closing(r.event_id, r.probs, r.start)
                cands, _ = sc.evaluate(refs)
                for c in cands:
                    try:
                        out = engine.process(c.to_signal())
                        if out in ("paper_bet", "bet"):
                            note.send(f"{out.upper()}: {c.ref.home} v {c.ref.away} {c.outcome} @ {c.price}"
                                      f" EV {c.ev*100:+.1f}%")
                    except Exception:
                        log.exception("error processing candidate")
                for a in sc.soft_alerts(refs):
                    note.once(a.key, a.price, a.text())
            else:
                log.info("no games within %sh - sleeping", cfg.lookahead_hours)
            if time.time() - last_settle > 300:
                engine.settle()
                last_settle = time.time()
            if cfg.auto_trim and time.time() - last_trim > 3600:
                sc.dead = ledger.dead_leagues(cfg.trim_min_credits)
                if sc.dead:
                    log.info("auto-trim: %d dead leagues checked once a day: %s", len(sc.dead), ",".join(sorted(sc.dead)))
                last_trim = time.time()
            now = time.gmtime()
            if now.tm_hour == cfg.daily_report_hour and last_report_day != now.tm_yday:
                note.send(f"Daily report\n{report_text(cfg)}\n\n{league_text(cfg, top=6)}"
                          f"\nOdds API credits left: {sc.api.remaining}")
                last_report_day = now.tm_yday
        except Exception:
            log.exception("loop error")
        time.sleep(max(5.0, cfg.odds_poll_seconds - (time.time() - t0)))


def betfair_reachability() -> str:
    """Probe Betfair's login server with dummy details to see if this server's location is allowed.
    No real credentials are used."""
    import requests

    try:
        r = requests.post(
            "https://identitysso.betfair.com/api/login",
            headers={"X-Application": "reachability-check", "Accept": "application/json"},
            data={"username": "reachability-check", "password": "x"},
            timeout=15,
        )
        body = r.text[:200].replace("\n", " ")
        return f"HTTP {r.status_code}: {body}"
    except Exception as e:
        return f"error: {e}"


def _run_alerts(cfg: Config) -> None:
    from .alerts import exchange_alerts, record_alert, settle_alerts, settle_from_betfair
    from .notify import Notifier
    from .oddspapi import OddsPapi, consistent, is_op
    from .racing import RaceScanner, close_and_settle, record_race_alert


    sc = _scanner(cfg, None)
    ledger = Ledger(cfg.db_path)
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    bfp = None
    if cfg.bf_app_key and cfg.bf_username:
        try:
            from .bfprices import BetfairPrices

            bf = _bf(cfg)
            bfp = BetfairPrices(bf, cfg.exchange_book)
            log.info("Betfair API connected - all sports priced from Betfair (football also over/under + handicaps)")
        except Exception as e:
            log.error("Betfair login failed (%s) - carrying on with Odds API prices only", e)
            note.send(f"⚠️ Betfair login failed: {e}. Alerts continue using Odds API prices only.")
    rs = RaceScanner(bfp.bf, cfg) if (bfp and cfg.racing) else None
    if rs:
        log.info("racing on: %s, place value in the last %g min", ",".join(cfg.race_countries), cfg.race_window_min)
    last_race_close = 0.0
    _ped_file = Path(cfg.db_path).resolve().parent / "last_daily_racing.txt"
    try:  # remember across restarts, so updates don't resend the daily racing message
        ped_day = _ped_file.read_text().strip()
    except OSError:
        ped_day = ""
    pace = None
    if rs and cfg.racingapi_user and cfg.racingapi_pass:
        from .pace import RacingApi

        pace = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, str(Path(cfg.db_path).resolve().parent))
        log.info("running styles from The Racing API on")
    op = None
    if cfg.oddspapi_key and bfp:
        op = OddsPapi(cfg.oddspapi_key, cfg.oddspapi_sports, cfg.lookahead_hours, cfg.oddspapi_tiers,
                      cfg.oddspapi_poll_seconds, cfg.oddspapi_daily_budget, cfg.oddspapi_book)
        log.info("OddsPapi on (%s) – %s", ",".join(op.sports), op.quota_text())
    elif cfg.oddspapi_key:
        log.warning("ODDSPAPI_KEY set but Betfair API is off - OddsPapi needs Betfair API prices, skipping")
    if not (cfg.telegram_token and cfg.telegram_chat_id):
        log.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set - alerts only go to the log")
    log.info("alert mode, est. Odds API credits/month: ~%d", cfg.monthly_credit_estimate())
    watching = "all sports" if [k.lower() for k in cfg.sport_keys] == ["all"] else f"{len(cfg.sport_keys)} leagues"
    note.send(f"bbbot started (alerts), {watching}, every {int(cfg.fast_poll_seconds)}s near KO / "
              f"{int(cfg.slow_poll_seconds)}s otherwise" + (" · Betfair API on" if bfp else "")
              + (f" · OddsPapi {'+'.join(op.sports)}" if op else "") + ((" · 🐎 racing" + ("" if cfg.race_send else " (test mode, silent)")) if rs else ""))
    paused_file = Path(cfg.db_path).resolve().parent / "PAUSED"
    last_settle, last_report_day, last_trim = 0.0, None, 0.0
    last_scan = "no scan yet"
    close_fetch: dict[str, float] = {}
    was_active = None
    while True:
        t0 = time.time()
        for cmd in note.commands():
            if cmd in ("/off", "/pause", "/stop"):
                paused_file.touch()
                note.send("⏸ Paused. No scanning, no credits used. Send /on to resume.")
            elif cmd in ("/on", "/resume", "/start"):
                paused_file.unlink(missing_ok=True)
                note.send("▶️ Scanning again.")
            elif cmd == "/status":
                state = "⏸ paused" if paused_file.exists() else (
                    "▶️ running" if cfg.in_active_hours() else f"💤 outside active hours ({cfg.hours_today()})")
                note.send(f"{state}\nLast scan: {last_scan}\nOdds API credits left: {sc.api.remaining}"
                          + (f"\n{op.quota_text()}" if op else "")
                          + (f"\n🐎 {rs.last_summary}" if rs else ""))
            elif cmd == "/report":
                note.send(report_text(cfg))
            elif cmd == "/card" and rs:
                try:
                    from .history import History
                    from .pace import RacingApi
                    from .tissue import price_card

                    base = Path(cfg.db_path).resolve().parent
                    note.send(price_card(History(str(base / "history.sqlite")),
                                         RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), rs.bf,
                                         str(base / "tissue.json"), cfg.race_countries, only_next=3))
                except Exception as e:  # noqa: BLE001
                    note.send(f"card failed: {e}")
            elif cmd in ("/miner", "/minerc3"):
                c3 = cmd == "/minerc3"
                f = Path(cfg.db_path).resolve().parent / ("miner_c3_report.txt" if c3 else "miner_report.txt")
                txt = f.read_text() if f.exists() else "No miner run yet."
                for i in range(0, len(txt), 3900):
                    note.send(txt[i:i + 3900])
            elif cmd == "/sports":
                note.send(sports_text(cfg))
            elif cmd == "/leagues":
                note.send(league_text(cfg, top=25))
            elif cmd == "/alerts":
                note.send(alerts_text(cfg))
            elif cmd == "/races":
                note.send(alerts_text(cfg, mode="race"))
            elif cmd == "/help":
                note.send("/on – start scanning\n/off – pause (saves credits)\n/status – what it's doing\n"
                          "/report – P&L and CLV so far\n/leagues – which leagues earn their credits (7 days)\n"
                          "/card – our odds vs Betfair, next 3 NH races\n/miner – latest angle-miner results\n/minerc3 – Class 3 handicap miner\n/sports – sports only: CLV, by sport, last alerts\n/alerts – sports alerts with CLV\n/races – racing alerts with CLV")
        active = not paused_file.exists() and not cfg.kill_switch_on() and cfg.in_active_hours()
        if was_active is not None and active != was_active and not paused_file.exists():
            note.send("▶️ Active hours – scanning." if active else "💤 Outside active hours – paused till later.")
        was_active = active
        if not active:
            # Asleep (not paused): keep closing prices fresh for games we alerted on, so CLV stays honest
            if cfg.track_closing and not paused_file.exists() and not cfg.kill_switch_on():
                try:
                    due = ledger.tracked_due(cfg.close_window_min)
                    op_ids = set().union(*[ids for sp, ids in due.items() if is_op(sp)]) if due else set()
                    if op and op_ids and time.time() - close_fetch.get("oddspapi", 0) >= cfg.close_poll_seconds:
                        close_fetch["oddspapi"] = time.time()
                        got = op.fetch_refs(only_ids=op_ids)
                        for r in got:
                            ledger.record_closing(r.key, r.probs, r.start)
                        log.info("closing-line update OddsPapi: %d of %d alerted games", len(got), len(op_ids))
                    for sp, ids in due.items():
                        if is_op(sp):
                            continue
                        if time.time() - close_fetch.get(sp, 0) < cfg.close_poll_seconds:
                            continue
                        close_fetch[sp] = time.time()
                        n = 0
                        for r in sc.fetch_refs([sp]):
                            if r.event_id in ids:
                                ledger.record_closing(r.key, r.probs, r.start)
                                n += 1
                        log.info("closing-line update %s: %d markets for %d alerted games", sp, n, len(ids))
                except Exception:
                    log.exception("closing tracker")
            time.sleep(15)
            continue
        if rs and rs.due():
            try:
                bfp.bf.keep_alive()
                today_s = time.strftime("%Y-%m-%d", time.gmtime())
                if pace and ped_day != today_s:
                    ped_day = today_s
                    try:
                        _ped_file.write_text(today_s)
                    except OSError:
                        pass
                    try:  # keep 12 months of results fresh, then rate today's bumpers on pedigree
                        from .history import History, bumpers_text, log_picks, todays_bumpers

                        hist = History(str(Path(cfg.db_path).resolve().parent / "history.sqlite"))
                        hist.download(pace, days=4)
                        bumpers = todays_bumpers(hist, pace)
                        log_picks(hist, bumpers)
                        note.send(bumpers_text(bumpers))
                    except Exception as e:
                        log.warning("bumper pedigree: %s", e)
                if pace and pace.day != time.strftime("%Y-%m-%d", time.gmtime()):
                    try:
                        pace.refresh()
                    except Exception as e:
                        log.warning("pace refresh: %s", e)
                    pace.day = time.strftime("%Y-%m-%d", time.gmtime())  # once a day, even on failure
                race_alerts, _ = rs.scan()
                for a in race_alerts + rs.shadow:
                    if pace:
                        a.style = pace.style(a.horse)
                for a in race_alerts:
                    if a.style and a.style in cfg.race_skip_styles:
                        record_race_alert(ledger, a, mode="race_skip")  # logged, not sent
                        continue
                    is_new = record_race_alert(ledger, a)
                    if cfg.race_send and (is_new or a.key in note.sent):
                        note.once(a.key, a.price, a.text())
                for a in rs.shadow:
                    record_race_alert(ledger, a, mode="race_alt")
            except Exception:
                log.exception("racing scan")
        if rs and time.time() - last_race_close > 60:
            try:
                c_, s_ = close_and_settle(ledger, rs, cfg.commission)
                if c_ or s_:
                    log.info("racing: closing SP for %d races, settled %d alerts", c_, s_)
            except Exception:
                log.exception("racing close/settle")
            last_race_close = time.time()
        try:
            sports = sc.due_sports()
            op_due = bool(op and op.due())
            if sports or op_due:
                refs = sc.fetch_refs(sports) if sports else []
                stats = dict(sc.fetch_stats) if sports else {}
                op_refs = []
                if op_due:
                    try:
                        op_refs = op.fetch_refs()
                        stats.update(op.stats)
                    except Exception:
                        log.exception("oddspapi scan failed")
                if bfp:
                    try:
                        bfp.bf.keep_alive()
                        n_bf = bfp.attach(refs + op_refs)
                        log.info("Betfair API priced %d of %d markets", n_bf, len(refs) + len(op_refs))
                    except Exception:
                        log.exception("betfair pricing failed")
                if op_refs:
                    # same Betfair market already covered by the Odds API (e.g. big ATP events): keep that one
                    taken = {(mid, r.market, r.line) for r in refs for mid, _ in r.bf_sel.values()}
                    bad = {r.event_id for r in op_refs if r.market == "h2h" and not consistent(r)}
                    for r in op_refs:
                        if r.event_id in bad and r.market == "h2h":
                            log.warning("OddsPapi/Betfair disagree, skipping %s v %s", r.home, r.away)
                    keep = [r for r in op_refs if r.event_id not in bad and consistent(r)
                            and not any((mid, r.market, r.line) in taken for mid, _ in r.bf_sel.values())]
                    log.info("OddsPapi: %d markets, %d on Betfair, %d used", len(op_refs),
                             sum(bool(r.bf_sel) for r in op_refs), len(keep))
                    refs = refs + keep
                    sports = list(sports) + sorted({r.sport for r in keep})
                for r in refs:
                    ledger.record_closing(r.key, r.probs, r.start)
                alerts = exchange_alerts(refs, cfg)
                new_by_sport: dict[str, int] = {}
                for a in alerts:
                    is_new = record_alert(ledger, a)
                    if is_new:
                        new_by_sport[a.ref.sport] = new_by_sport.get(a.ref.sport, 0) + 1
                        ledger.track_event(a.ref.event_id, a.ref.sport, a.ref.start)
                    if is_new or a.key in note.sent:  # no repeats after a restart; re-alert only if price improves
                        note.once(a.key, a.price, a.text())
                for sp, st in stats.items():
                    sp_refs = [r for r in refs if r.sport == sp]
                    ledger.add_league_stats(sp, st["credits"], st["games"], len(sp_refs),
                                            sum(cfg.exchange_book in r.book_ages for r in sp_refs),
                                            new_by_sport.get(sp, 0))
                for a in sc.soft_alerts(refs):
                    note.once(a.key, a.price, a.text())
                games = len({r.event_id for r in refs})
                by_mkt = {}
                for r in refs:
                    m_ = by_mkt.setdefault(r.market, [0, 0])
                    m_[0] += 1
                    m_[1] += cfg.exchange_book in r.book_ages
                mk_txt = ", ".join(f"{k} {v[0]} ({v[1]} on Betfair)" for k, v in sorted(by_mkt.items()))
                log.info("scanned %d leagues: %d games | %s | %d alert(s)", len(sports), games, mk_txt, len(alerts))
                last_scan = (f"{time.strftime('%H:%M', time.gmtime())} UTC – {len(sports)} leagues, "
                             f"{games} games, {mk_txt}, {len(alerts)} alert(s)")
            elif not sc.active_sports():
                log.info("no games within %sh - waiting", cfg.lookahead_hours)
            if time.time() - last_settle > 3 * 3600:
                n = settle_alerts(ledger, sc.api, cfg.commission)
                if bfp:
                    try:
                        n += settle_from_betfair(ledger, bfp.bf, cfg.commission)
                    except Exception:
                        log.exception("betfair settle")
                if n:
                    log.info("settled %d alerts", n)
                last_settle = time.time()
            if cfg.auto_trim and time.time() - last_trim > 3600:
                sc.dead = ledger.dead_leagues(cfg.trim_min_credits)
                if sc.dead:
                    log.info("auto-trim: %d dead leagues checked once a day: %s", len(sc.dead), ",".join(sorted(sc.dead)))
                last_trim = time.time()
            now = time.gmtime()
            if now.tm_hour == cfg.daily_report_hour and last_report_day != now.tm_yday:
                note.send(f"Daily report\n{report_text(cfg)}\n\n{league_text(cfg, top=6)}"
                          f"\nOdds API credits left: {sc.api.remaining}"
                          + (f"\n{op.quota_text()}" if op else ""))
                last_report_day = now.tm_yday
        except Exception:
            log.exception("loop error")
        # short sleeps so Telegram commands get answered quickly
        end = t0 + max(10.0, min(60.0, cfg.fast_poll_seconds / 2))
        while time.time() < end:
            time.sleep(5)
            if note.token and time.time() < end - 5:
                got = note.commands()
                if got:
                    note.pending.extend(got)
                    break


def cmd_run(cfg: Config) -> None:
    from .betburger import BetBurgerError
    from .engine import Engine

    if cfg.mode == "alert":
        _run_alerts(cfg)
        return

    if cfg.source == "oddsapi":
        if cfg.live:
            log.warning("*** LIVE MODE - real money ***")
        bf, ledger = _bf(cfg), Ledger(cfg.db_path)
        _run_oddsapi(cfg, bf, ledger, Engine(cfg, bf, ledger))
        return

    if cfg.live:
        log.warning("*** LIVE MODE - real money ***")
    bb, bf, ledger = _bb(cfg), _bf(cfg), Ledger(cfg.db_path)
    engine = Engine(cfg, bf, ledger)
    backoff = cfg.poll_seconds
    last_settle = 0.0
    while True:
        if cfg.kill_switch_on():
            log.warning("kill switch file '%s' present - idling", cfg.kill_switch_file)
            time.sleep(10)
            continue
        try:
            bf.keep_alive()
            signals, _ = parse_response(bb.fetch())
            for s in signals:
                try:
                    engine.process(s)
                except Exception:
                    log.exception("error processing %s", s.label)
            if time.time() - last_settle > 300:
                engine.settle()
                last_settle = time.time()
            backoff = cfg.poll_seconds
        except BetBurgerError as e:
            log.error("%s", e)
            backoff = min(backoff * 2, 120)
        except Exception:
            log.exception("loop error")
            backoff = min(backoff * 2, 120)
        time.sleep(backoff)


def cmd_settle(cfg: Config) -> None:
    from .engine import Engine

    if cfg.mode == "alert":
        from .alerts import settle_alerts
        from .oddsapi import OddsApi

        print(f"settled {settle_alerts(Ledger(cfg.db_path), OddsApi(cfg.odds_api_key), cfg.commission)} alerts")
        return

    n = Engine(cfg, _bf(cfg), Ledger(cfg.db_path)).settle()
    print(f"settled {n} bets")


def placed_label(n: int, w: int, e: float) -> str:
    """on track only while luck could explain the gap (2.5 standard errors). It used to allow 25% either way: 325 placed v 373 expected on 809 said 'on track'."""
    return "on track" if abs(w - e) <= max(2.0, 2.5 * (max(e * (1 - e / n), 0.0)) ** 0.5) else ("OFF - fewer than the model says" if w < e else "OFF - more than the model says")


def report_text(cfg: Config, reasons: bool = True) -> str:
    ledger = Ledger(cfg.db_path)
    lines = []
    rows = ledger.report()
    if not rows:
        lines.append("no bets yet")
    for r in rows:
        roi = (r["pnl"] / r["settled_staked"] * 100) if r["settled_staked"] else 0.0
        lines.append(
            f"[{r['mode']}] bets {r['n']} (settled {r['settled']})  staked £{r['staked'] or 0:.2f}  "
            f"P&L £{r['pnl']:.2f}  ROI {roi:+.1f}%  avg EV {(r['avg_ev'] or 0) * 100:+.1f}%"
        )
    n, clv = ledger.clv("alert")
    if n:
        lines.append(f"CLV vs Pinnacle close: {clv*100:+.2f}% over {n} bets (positive = real edge)")
    rn, rclv = ledger.clv("race")
    if rn:
        lines.append(f"🐎 Racing CLV vs place SP: {rclv*100:+.2f}% over {rn} alerts")
    for m, label in (("race", "sent model"), ("race_alt", "other model")):
        n_, w_, e_ = ledger.placed_vs_expected(m)
        if n_:
            lines.append(f"🐎 {label}: placed {w_} of {n_} · model expected {e_:.1f} "
                         f"({placed_label(n_, w_, e_)})")
    split = ledger.clv_by_phase("race")
    names = {"F": "front", "P": "prominent", "M": "midfield", "H": "hold-up", "n/a": "unknown"}
    parts = [f"{names[k]} {split[k][1]*100:+.1f}% ({split[k][0]})" for k in ("F", "P", "M", "H", "n/a") if k in split]
    if rn and len(parts) > 1:
        lines.append("🐎 CLV by running style: " + " · ".join(parts))
    kn, kclv = ledger.clv("race_skip")
    if kn:
        lines.append(f"🐎 Skipped front-runners (not sent): {kclv*100:+.2f}% CLV over {kn}")
    an, aclv = ledger.clv("race_alt")
    if rn or an:
        sent, other = ("fitted", "textbook") if cfg.race_fit else ("textbook", "fitted")
        lines.append(f"🐎 Model test: {sent} (sent) {rclv*100:+.2f}% ({rn}) vs {other} (silent) "
                     f"{aclv*100:+.2f}% ({an})")
    lines += _timing_lines(ledger)
    if reasons:
        top = ledger.reject_reasons()[:6]
        if top:
            lines.append("top skip reasons: " + ", ".join(f"{r['reason']} {r['n']}" for r in top))
    return "\n".join(lines)


def _timing_lines(ledger) -> list[str]:
    split = ledger.clv_by_phase("alert")
    parts = [f"{label} {split[k][1]*100:+.1f}% ({split[k][0]})"
             for k, label in (("before", "before line-ups"), ("after", "after line-ups"), ("n/a", "other sports"))
             if k in split]
    return ["CLV by timing: " + " · ".join(parts)] if parts else []


def sports_text(cfg: Config) -> str:
    """Sports only: CLV vs Pinnacle close, timing split, by sport, last alerts."""
    ledger = Ledger(cfg.db_path)
    n, clv = ledger.clv("alert")
    lines = ["⚽🎾 SPORTS"]
    lines.append(f"CLV vs Pinnacle close: {clv*100:+.2f}% over {n} alerts (positive = real edge)" if n
                 else "No closing prices yet")
    lines += _timing_lines(ledger)
    board = [b for b in ledger.league_board(30) if b["clv_n"]]
    if board:
        lines.append("By competition (30 days): " + " · ".join(
            f"{b['sport']} {b['clv']*100:+.1f}% ({b['clv_n']})" for b in sorted(board, key=lambda b: -b["clv_n"])[:10]))
    lines.append("")
    lines.append(alerts_text(cfg, limit=10))
    return "\n".join(lines)


def league_text(cfg: Config, top: int = 10) -> str:
    board = Ledger(cfg.db_path).league_board(7)
    if not board:
        return "League scoreboard: no data yet"
    lines = ["League scoreboard (7 days): alerts · CLV · credits · Betfair coverage"]
    live = [b for b in board if b["alerts"] > 0]
    for b in live[:top]:
        clv = f"CLV {b['clv']*100:+.1f}% ({b['clv_n']})" if b["clv_n"] else "CLV –"
        lines.append(f"• {b['sport']}: {b['alerts']} alerts · {clv} · {b['credits']}cr · BF {b['bf_pct']:.0f}%")
    dead = sorted((b for b in board if b["alerts"] == 0), key=lambda x: -x["credits"])
    if dead:
        spent = sum(b["credits"] for b in dead)
        lines.append(f"No alerts: {len(dead)} leagues, {spent} credits"
                     + (" – top: " + ", ".join(f"{b['sport']} ({b['credits']})" for b in dead[:5]) if dead else ""))
    if cfg.auto_trim:
        lines.append(f"Auto-trim ON: leagues with {cfg.trim_min_credits}+ credits and no alerts are checked once a day")
    return "\n".join(lines)


def alerts_text(cfg: Config, limit: int = 15, mode: str = "alert") -> str:
    rows = Ledger(cfg.db_path).recent_alerts(limit, mode)
    if not rows:
        return "No alerts yet" if mode == "alert" else "No racing alerts yet"
    close = "Pinnacle closing fair" if mode == "alert" else "place SP"
    lines = [f"Last {len(rows)} alerts: price you got → {close} · CLV · result"]
    for r in rows:
        clv = f"{r['clv']*100:+.1f}%" if r["clv"] is not None else "no close yet"
        fair = f"{r['close_fair']:.2f}" if r["close_fair"] else "?"
        res = r["result"] if r["profit"] is None else f"{r['result']} £{r['profit']:+.2f}"
        tag = {"before": " 🕐", "after": " ✅"}.get(r.get("phase") or "", "")
        lines.append(f"• {r['bet']} @ {r['price']:.2f} → {fair} · {clv} · {res}{tag}\n   {r['game']} ({r['when']} UTC)")
    vals = [r["clv"] for r in rows if r["clv"] is not None]
    if vals:
        pos = sum(v > 0 for v in vals)
        lines.append(f"Beat the close on {pos}/{len(vals)} · average CLV {sum(vals)/len(vals)*100:+.1f}%")
    return "\n".join(lines)


def cmd_report(cfg: Config) -> None:
    print(report_text(cfg))
    print()
    print(league_text(cfg, top=50))
    print()
    print(alerts_text(cfg, limit=30))


def cmd_opscan(cfg: Config) -> None:
    """One OddsPapi pass (Challenger/ITF tennis + cricket) priced against Betfair. Places nothing."""
    from .alerts import exchange_alerts
    from .bfprices import BetfairPrices
    from .oddspapi import OddsPapi, consistent

    if not cfg.oddspapi_key:
        raise SystemExit("ODDSPAPI_KEY not set in .env")
    op = OddsPapi(cfg.oddspapi_key, cfg.oddspapi_sports, cfg.lookahead_hours, cfg.oddspapi_tiers,
                  book=cfg.oddspapi_book)
    print(op.quota_text())
    refs = op.fetch_refs()
    print(f"{len(refs)} matches with Pinnacle in the next {cfg.lookahead_hours:g}h")
    bfp = BetfairPrices(_bf(cfg), cfg.exchange_book)
    print(f"Betfair priced {bfp.attach(refs)} of {len(refs)}")
    for r in sorted((r for r in refs if r.market == "h2h"), key=lambda r: r.start)[:40]:
        bf = {oc: p for bk, oc, p in r.softs if bk == cfg.exchange_book}
        fair = " / ".join(f"{1 / r.probs[o]:.2f}" for o in r.probs)
        bft = " / ".join(f"{bf[o]:.2f}" if o in bf else "-" for o in r.probs)
        flag = "" if consistent(r) else "  <- MISMATCH, skipped"
        print(f"{r.start:%H:%M} {r.sport.split('_op_')[-1][:14]:14} {r.home} v {r.away} | fair {fair} | Betfair {bft}{flag}")
    by = {}
    for r in refs:
        k = (r.sport.split("_op_")[0], r.market)
        c = by.setdefault(k, [0, 0])
        c[0] += 1
        c[1] += bool(r.bf_sel)
    print("\nMarkets (Pinnacle / on Betfair):", ", ".join(f"{a} {m} {x}/{y}" for (a, m), (x, y) in sorted(by.items())))
    bad = {r.event_id for r in refs if r.market == "h2h" and not consistent(r)}
    off = [r for r in refs if r.event_id not in bad and not consistent(r)]
    for r in off:
        print(f"  skipped (Pinnacle/Betfair disagree): {r.home} v {r.away} {r.market} {r.line}")
    al = exchange_alerts([r for r in refs if r.event_id not in bad and consistent(r)], cfg)
    print(f"\n{len(al)} value alert(s) right now:")
    for a in al:
        print(" ", a.text().replace("\n", " | "))
    print(f"\nRequests used this run: {op.requests}")


def cmd_racescan(cfg: Config) -> None:
    """Races in the next RACE_WINDOW_MIN minutes: win fair, place fair, place price. Places nothing."""
    from .racing import RaceScanner

    rs = RaceScanner(_bf(cfg), cfg)
    races = rs.races()
    print(f"{len(races)} races with win+place markets in the next 25 min ({','.join(cfg.race_countries)})")
    alerts, details = rs.scan(debug=True)
    for r, dbg in details:
        print(f"\n{r.venue} {r.start:%H:%M} · {r.places} places · win matched £{r.win_matched:,.0f}")
        if "skip" in dbg:
            print("  skipped:", dbg["skip"])
            continue
        if "_fit" in dbg:
            print(f"  model fitted to this place market: discount {dbg.pop('_fit'):.2f} (textbook 0.81)")
        for sid, (name, pw, pp, back) in sorted(dbg.items(), key=lambda kv: -kv[1][1]):
            ev = f"{(pp * (back - 1) * (1 - cfg.commission) - (1 - pp)) * 100:+.1f}%" if back else ""
            print(f"  {name[:18]:18} win {1/pw:6.2f} | place fair {1/pp:5.2f} vs {back or '-':>5} {ev}")
    print(f"\n{len(alerts)} place alert(s):")
    for a in alerts:
        print(" ", a.text().replace("\n", " | "))


def cmd_pacecheck(cfg: Config) -> None:
    """Test The Racing API: today's runners and a few running styles from their race comments."""
    from .pace import STYLE_ICON, RacingApi

    if not (cfg.racingapi_user and cfg.racingapi_pass):
        raise SystemExit("RACINGAPI_USER / RACINGAPI_PASS not set in .env")
    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    runners = api.todays_runners()
    print(f"{len(runners)} runners on today's racecards")
    for horse_id, horse, course in runners[:8]:
        cms = api.comments(horse_id)
        from .pace import style_of_runs
        st, n = style_of_runs(cms)
        print(f"\n{horse} ({course}) -> {STYLE_ICON.get(st, 'not enough runs')} [{n} runs read]")
        for c in cms[:3]:
            print("   ·", c[:110])
    print(f"\nRequests used: {api.requests}")


def cmd_histdl(cfg: Config) -> None:
    """Download 12 months of UK/IRE results (Racing API Standard plan) into history.sqlite."""
    from .history import History
    from .pace import RacingApi

    if not (cfg.racingapi_user and cfg.racingapi_pass):
        raise SystemExit("RACINGAPI_USER / RACINGAPI_PASS not set in .env")
    base = Path(cfg.db_path).resolve().parent
    hist = History(str(base / "history.sqlite"))
    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    probe = next((a.split("=")[1] for a in sys.argv if a.startswith("--day=")), None) if "--probe" in sys.argv else None
    if probe:  # does our plan give old results WITH comments in running? (reads only, saves nothing)
        try:
            data = api._get("/v1/results", start_date=probe, end_date=probe, region=["gb", "ire"], limit=50)
        except Exception as e:  # noqa: BLE001
            print(f"{probe}: refused - {str(e)[:200]}")
            return
        rs = data.get("results") or []
        runners = [rn for rc in rs for rn in rc.get("runners") or []]
        withc = [rn for rn in runners if (rn.get("comment") or "").strip()]
        print(f"{probe}: {len(rs)} races, {len(runners)} runners, {len(withc)} with comments in running")
        if withc:
            print("  e.g.", withc[0].get("horse"), "-", withc[0].get("comment"))
        return
    t = time.time()
    n = hist.download(api)
    total = hist.db.execute("SELECT COUNT(*) FROM races").fetchone()[0]
    print(f"downloaded {n} new races ({total} stored) in {time.time() - t:.0f}s, {api.requests} requests")


def cmd_careerdl(cfg: Config) -> None:
    """Full career for every horse in history.sqlite (Racing API Pro). Resumable; run overnight."""
    from . import careers
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    hist = History(str(base / "history.sqlite"))
    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    t = time.time()
    lim = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--limit=")), None)
    got, err = careers.download(hist, api, limit=lim)
    total = hist.db.execute("SELECT COUNT(*), SUM(n) FROM careers").fetchone()
    print(f"fetched {got} careers ({err} errors) in {time.time() - t:.0f}s; stored {total[0]} horses, {total[1]} runs")


def cmd_factorindex(cfg: Config) -> None:
    """Flatten history + careers into slim tables for the factor test."""
    from .factors import build_index
    from .history import History

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    print(build_index(History(str(base / "history.sqlite"))), f"{time.time() - t:.0f}s")


def cmd_cardprobe(cfg: Config) -> None:
    """What a historical Pro racecard contains (fields + one runner's odds). Prints no keys/secrets."""
    from .pace import RacingApi

    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    day = next((a.split("=")[1] for a in sys.argv if a.startswith("--date=")), "2025-11-01")
    data = api._get("/v1/racecards/pro", date=day)
    cards = data.get("racecards") or []
    gb = [c for c in cards if str(c.get("region", "")).upper() in ("GB", "IRE")]
    print(f"{day}: {len(cards)} racecards ({len(gb)} GB/IRE); top-level keys: {sorted(data)}")
    if not gb:
        return
    rc = gb[0]
    print("race keys:", sorted(rc))
    rn = (rc.get("runners") or [{}])[0]
    print("runner keys:", sorted(rn))
    for k in ("odds", "wind_surgery", "wind_surgery_run", "headgear_run", "last_run", "form", "spotlight", "quotes"):
        if k in rn:
            v = rn[k]
            print(f"{k}:", json.dumps(v[:4] if isinstance(v, list) else v, default=str)[:600])


def cmd_cardsdl(cfg: Config) -> None:
    """Every Pro racecard since 2023-01-23 (GB/IRE) into history.sqlite. Resumable."""
    from . import cards
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    if "--coverage" in sys.argv:
        print(cards.coverage(h))
        return
    if "--index" in sys.argv:
        from .cardfx import build

        print(build(h))
        return
    t = time.time()
    n = cards.download(h, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"))
    print(f"stored {n} racecards in {time.time() - t:.0f}s")
    print(cards.coverage(h))


def cmd_nightly(cfg: Config) -> None:
    """Run once a day (cron, ~06:00): fresh results -> new careers -> rebuild index -> the logged
    lists + their tallies. One heavy job at a time, all in sequence."""
    from . import careers
    from .factors import build_index
    from .notify import Notifier
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    from .notify import OLD_ALERTS

    class _Quiet:  # Harry 21 Dec: old racing models log their picks + tallies but send nothing
        def send(self, *_a, **_k):
            return None
    onote = note if OLD_ALERTS else _Quiet()
    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    h = History(str(base / "history.sqlite"))
    t = time.time()
    try:
        h.download(api, days=4)
        careers.download(h, api)
        info = build_index(h)
        from datetime import date as _d, timedelta as _td
        tomorrow = "--tomorrow" in sys.argv
        day = (_d.today() + _td(days=1)).isoformat() if tomorrow else _d.today().isoformat()
        when = f"tomorrow ({day})" if tomorrow else "today"
        print(info, f"{time.time() - t:.0f}s")
        try:  # miner angles on probation: log tomorrow's matches, report the settled ones
            from . import probation
            angles, why = probation.load_angles(base)
            mp = probation.todays(h, api, angles, day)
            probation.log(h, mp, day)
            pmsg = probation.text(mp, when, why) + "\n\n" + probation.report(h)
            print(pmsg)
            onote.send(pmsg[:3900])
        except Exception as e:  # noqa: BLE001
            log.exception("probation")
            onote.send(f"⚠️ miner probation failed: {e}")
        try:  # our own odds vs the bookies: tomorrow's value list + how the logged ones did
            from . import values
            model = values.load(base)
            vp = values.todays(h, api, model, day)
            values.log(h, vp, day)
            try:  # the factors each pick was priced on, for the replay check
                from .replay import log_tokens
                log_tokens(h.db, vp, day)
            except Exception:  # noqa: BLE001
                log.exception("valuetokens")
            from .bspbot import report as bsp_report
            vmsg = (values.text(vp, when, model) + "\n\n" + values.slip(vp) + "\n\n"
                    + values.report(h) + "\n" + bsp_report(h))
            print(vmsg)
            chunk = ""
            for line in vmsg.split("\n"):  # a long list goes out as several messages, never cut off
                if len(chunk) + len(line) > 3800:
                    onote.send(chunk)
                    chunk = ""
                chunk += line + "\n"
            if chunk.strip():
                onote.send(chunk)
        except Exception as e:  # noqa: BLE001
            log.exception("values")
            onote.send(f"⚠️ value list failed: {e}")
        try:  # FLAT value list - its own model, table and tally, sent as its own message
            from . import valuesflat
            fmsg = valuesflat.message(h, api, base, day, when)
            print(fmsg)
            chunk = ""
            for line in fmsg.split("\n"):
                if len(chunk) + len(line) > 3800:
                    onote.send(chunk)
                    chunk = ""
                chunk += line + "\n"
            if chunk.strip():
                onote.send(chunk)
        except Exception as e:  # noqa: BLE001
            log.exception("values flat")
            onote.send(f"⚠️ FLAT value list failed: {e}")
    except Exception as e:  # noqa: BLE001
        log.exception("nightly")
        note.send(f"⚠️ nightly racing job failed: {e}")


def cmd_picks(cfg: Config) -> None:
    """Light version of the nightly job (no downloads, no index rebuild): today's or tomorrow's miner-angle
    matches and value list, printed and logged. Safe to run while a download is going."""
    from datetime import date as _d, timedelta as _td

    from . import probation
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    h = History(str(base / "history.sqlite"))
    tomorrow = "--tomorrow" in sys.argv
    day = (_d.today() + _td(days=1)).isoformat() if tomorrow else _d.today().isoformat()
    when = f"tomorrow ({day})" if tomorrow else "today"
    if "--flat" in sys.argv:  # FLAT list only: print + Telegram, logged to its own table
        from . import valuesflat
        from .notify import Notifier
        fmsg = valuesflat.message(h, api, base, day, when)
        print(fmsg)
        if "--send" in sys.argv:
            Notifier(cfg.telegram_token, cfg.telegram_chat_id).send(fmsg[:3900])
        return
    past = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--day=")]
    if not past and "--day" in sys.argv:
        past = [sys.argv[sys.argv.index("--day") + 1]]
    if past:  # a PAST day re-priced with the current model + rules, with results (nothing logged)
        from . import values
        model = values.load(base)
        for d in past[0].split(","):
            print(values.past_day(h, api, model, d.strip()) + "\n")
        return
    if "--preview" in sys.argv:  # price the day with the CURRENT model + flags, compare with the logged list, log nothing
        from . import values
        from .bspbot import left_out
        model = values.load(base)
        vp = values.todays(h, api, model, day)
        logged = {r[0] for r in h.db.execute("SELECT horse FROM valuepicks WHERE day=? AND COALESCE(watch,0)=0", (day,))}
        now = {p["horse"]: p for p in vp if not p.get("watch")}
        out = [f"🔎 PREVIEW {day} with the current model (fitted {model.get('fitted')}) at the bookies' prices NOW"
               " - nothing logged, the bot still plays last night's list"]
        for nm, p in sorted(now.items(), key=lambda kv: kv[1]["race"]):
            lo = left_out({"cls": p.get("cls"), "edge": p.get("edge", p["ours"] * p["price"] - 1),
                           "flag": "|".join(p.get("flags") or [])})
            fl = " ".join(p.get("flags") or [])
            out.append(f"  {'⏭️' if lo else '✅'} {p['race']} {nm} {p['price']:.2f} {p.get('bookie') or ''}"
                       f" (min {1.10 / p['ours']:.2f}) +{p['ours'] * p['price'] - 1:.0%}"
                       f"{' · ' + p['cls'] if p.get('cls') else ''}{' · ' + fl if fl else ''}{' – ' + lo if lo else ''}")
        gone = sorted(logged - set(now))
        new = sorted(set(now) - logged)
        out.append(f"On last night's list but NOT now ({len(gone)}): " + (", ".join(gone) or "none"))
        out.append(f"New now, not on last night's list ({len(new)}): " + (", ".join(new) or "none"))
        out.append("(Prices have moved since last night, so some changes are the price, not the model.)")
        print("\n".join(out))
        return
    angles, why = probation.load_angles(base)
    mp = probation.todays(h, api, angles, day)
    probation.log(h, mp, day)
    print("\n" + probation.text(mp, when, why))
    horses: dict = {}
    for p in mp:
        horses.setdefault((p["race"], p["horse"]), []).append(p["angle"])
    for (race, horse), angs in sorted(horses.items()):
        print(f"\n{race} · {horse}")
        for a in angs:
            print(f"   - {a}")
    from . import values
    model = values.load(base)
    vp = values.todays(h, api, model, day)
    values.relog(h, vp, day)
    warn = "" if tomorrow else ("\n⚠️ RACE-DAY PRICES: the 10am test found almost no edge once the bookies have "
                                "tightened - WATCH ONLY. The bettable list is the evening one (first-show prices).")
    print(warn + "\n" + values.text(vp, when, model) + "\n\n" + values.slip(vp))


def cmd_ownlive(cfg: Config) -> None:
    """RULE L, live paper test: our own SP for tomorrow's GB jumps handicaps v the main bookies (cron, right after the nightly job).
    --day=YYYY-MM-DD another day · --preview nothing logged or sent · --prices every runner · --score just the tally · --ire Rule L Ireland."""
    from datetime import date as _d, timedelta as _td

    from . import ownlive
    from .history import History
    from .notify import Notifier
    from .pace import RacingApi
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    region = "IRE" if "--ire" in sys.argv else "GB"
    if "--why" in sys.argv:  # Harry 28 Dec: 'why did it pick this' - what pushed our price for a horse shorter and longer. Nothing logged or sent
        from . import why
        arg = lambda k: next((a.split("=", 1)[1] for a in sys.argv if a.startswith(k)), None)  # noqa: E731
        print(why.run(h, str(base / "history.sqlite"), base, lambda: RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), arg("--horse=") or "", arg("--day=")))
        print("FINISHED")
        return
    if "--inputs" in sys.argv:  # Harry 30 Dec: has something going into our price gone missing or changed? Nothing saved or changed
        from . import inputs
        print(inputs.run(h, str(base / "history.sqlite"), base, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")))
        print("FINISHED")
        return
    if "--check" in sys.argv:  # Harry 27 Dec: is the live list doing what the test did? Nothing logged, changed or sent
        from . import livecheck
        print(livecheck.run(h, str(base / "history.sqlite"), base, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")))
        print("FINISHED")
        return
    if "--learntick" in sys.argv:  # Harry 26 Dec: the tick on Rule L's lists - learnt once, then fixed
        from . import tick
        print(tick.learn(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--score" in sys.argv:
        from . import nhlive, tick
        for x in ownlive.settle(h, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")):
            print(" ", x)
        from . import oldmark
        try:  # the 🔥: any logged race that has been run and isn't marked yet
            if oldmark.missing(h.db):
                oldmark.mark(h.db, (rc for _d2, rc in h.races()))
        except Exception as e:  # noqa: BLE001 - only a mark: the score goes on without it
            print(f"  no 🔥 marks: {e}")
        from . import classmark
        try:  # GB classes of logged races that have been run and have none saved
            if classmark.missing(h.db):
                classmark.mark(h.db, (rc for _d3, rc in h.races()))
        except Exception as e:  # noqa: BLE001
            print(f"  no classes: {e}")
        from . import gapmark, laidmark
        try:  # the ⚠️: Betfair's price when each bet was logged, for any that haven't got it
            laidmark.mark(h.db, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"))
        except Exception as e:  # noqa: BLE001
            print(f"  no ⚠️ marks: {e}")
        if "--today" in sys.argv:  # Harry 27 Dec: 'score today's bets' - each one, then both tallies
            print(ownlive.daysheet(h, next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--day=")), _d.today().isoformat())))
            print("\n" + ownlive.score(h, "GB") + "\n" + ownlive.score(h, "IRE") + "\n\n" + ownlive.paid_line(ownlive.paid(h), "AS YOU'D BE PAID SO FAR, GB AND IRELAND") + "\n" + oldmark.score(h) + "\n" + laidmark.score(h) + "\n" + classmark.score(h) + "\n" + gapmark.score(h) + "\nFINISHED")
            return
        print(nhlive.score(h) if "--nhlog" in sys.argv else ownlive.score(h, region) + tick.score(h, region) + ownlive.clock_score(h, region))
        return
    day = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--day=")), (_d.today() + _td(days=1)).isoformat())
    from . import season
    if season.only() and not season.on(day) and "--preview" not in sys.argv and "--nonhcap" not in sys.argv:  # Harry 27 Dec: jumps is end of September to the end of April
        print(f"{day}: outside the jumps season, no list")
        return
    if "--jockeys" in sys.argv:  # Harry 31 Dec: who is down to ride tomorrow, before any overnight change. Nothing sent
        from . import jockbig
        print(f"  {jockbig.save(h.db, ownlive.cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, '/tmp'), day), day)} jockeys saved for {day}\n{jockbig.changes(h.db)}\nFINISHED")
        return
    if "--tonight" in sys.argv:  # Harry 27 Dec: one message, GB and Ireland together, 10 at most (cron runs it after both lists are logged with --nosend)
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        from . import classmark, oldmark
        try:  # the 🔥 goes on once both lists are logged; the message goes out without it if this fails
            cards_ = ownlive.cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, '/tmp'), day)
            try:  # GB Class 4 and 5 only: without a class a race stays in the message
                print(f"  {classmark.mark(h.db, cards_)} GB races given their class", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"  no classes tonight: {e}", flush=True)
            print(f"  🔥 {oldmark.mark(h.db, cards_)} races checked for good old form", flush=True)
            try:  # who is down to ride, to see how many change overnight. Never touches the list
                from . import jockbig
                print(f"  {jockbig.save(h.db, cards_, day)} jockeys saved", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"  jockeys not saved: {e}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"  no 🔥 tonight: {e}", flush=True)
        from . import laidmark
        try:
            print(f"  ⚠️ {laidmark.mark(h.db, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, '/tmp'))} bets checked against Betfair", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"  no ⚠️ tonight: {e}", flush=True)
        try:
            fire = "\n\n" + oldmark.score(h) + "\n" + laidmark.score(h) + "\n" + classmark.score(h)
        except Exception as e:  # noqa: BLE001
            fire = ""
            print(f"  no 🔥 / ⚠️ score: {e}", flush=True)
        try:
            txt = ownlive.tonight(h.db, day)
            print(txt)
            if "--preview" not in sys.argv:
                ownlive.post(txt + "\n\n" + ownlive.score(h, "GB") + "\n" + ownlive.score(h, "IRE") + fire, note.send)
            print("FINISHED")
        except Exception as e:  # noqa: BLE001
            log.exception("ownlive --tonight")
            if "--preview" not in sys.argv:
                note.send(f"⚠️ RULE L's evening message failed: {e}")
        return
    if "--nonhcap" in sys.argv:  # Harry 25 Dec: our prices for the novices, conditions and graded races - a guide on screen, never logged or sent
        from . import nhguide
        print(nhguide.run(str(base / "history.sqlite"), base, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day))
        print("FINISHED")
        return
    if "--nhlog" in sys.argv:  # Harry 25 Dec: GB + Irish non-handicaps, a quiet paper log - never sent anywhere
        from . import nhlive
        try:
            print(nhlive.run(h, str(base / "history.sqlite"), base, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day, preview="--preview" in sys.argv, full="--prices" in sys.argv,
                             course=next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), ""), going=next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--going=")), "")))
            print("FINISHED")
        except Exception:  # noqa: BLE001
            log.exception("nhlive")
            print("FAILED - see above")
        return
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    try:
        print(ownlive.run(h, str(base / "history.sqlite"), base, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day,
                          None if "--nosend" in sys.argv else note.send, preview="--preview" in sys.argv, full="--prices" in sys.argv, region=region))
        print("FINISHED")
    except Exception as e:  # noqa: BLE001
        log.exception("ownlive")
        if "--preview" not in sys.argv:
            note.send(f"⚠️ {ownlive.NAME[region]} (our own SP) list failed: {e}")


def cmd_bfhistdl(cfg: Config) -> None:
    """Betfair BASIC historic data (free, 1-min last traded price) for GB/IE WIN markets. Resumable."""
    from datetime import date as _d, timedelta as _td

    from . import bfhist
    from .history import History

    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    if "--test" in sys.argv:
        print(bfhist.early_test(h))
        return
    start = _d.fromisoformat(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2024-01-01"))
    t = time.time()
    late = "--late" in sys.argv
    n = bfhist.download(h, _bf(cfg), start, _d.today() - _td(days=1), late=late)
    print(f"processed {n} market files in {time.time() - t:.0f}s;",
          h.db.execute(f"SELECT COUNT(*) FROM {'bflate' if late else 'bfhist'}").fetchone()[0], "runners stored")


def cmd_oddsprobe(cfg: Config) -> None:
    """What /v1/odds/{race_id}/{horse_id} returns for one recent NH runner (shape only)."""
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    row = h.db.execute("SELECT r.race_id, r.horse_id, r.horse, ra.date FROM runs r JOIN races2 ra USING(race_id)"
                       " WHERE ra.in_hist=1 AND ra.type LIKE '%Hurdle%' AND r.pos=1 ORDER BY ra.date DESC LIMIT 1"
                       ).fetchone()
    print("runner:", row)
    data = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")._get(f"/v1/odds/{row[0]}/{row[1]}")
    print("keys:", sorted(data) if isinstance(data, dict) else type(data))
    print(json.dumps(data, default=str)[:1500])


def cmd_oddsdl(cfg: Config) -> None:
    """Bookie price history for core-angle horses + a baseline sample (Racing API Pro). Resumable."""
    from . import oddshist
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    if "--tenam" in sys.argv:  # Harry 22 Dec: proper 10am prices for every jumps runner (own file; never locks history)
        from . import tenam
        hp, op = str(base / "history.sqlite"), str(base / "odds10.sqlite")
        if "--verify" in sys.argv:  # the API's Betfair prices beside the ones our own bot took
            import sqlite3 as _sq
            print(tenam.verify(_sq.connect(hp, timeout=60), RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"),
                               ["2026-12-20", "2026-12-21"]))
            return
        if "--check" not in sys.argv:
            print(tenam.download(hp, op, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")), flush=True)
        print(tenam.build(hp, op))
        print("FINISHED")
        return
    h = History(str(base / "history.sqlite"))
    if "--test" in sys.argv:
        print(oddshist.test(h))
        return
    t = time.time()
    if "--heldup" in sys.argv:  # Harry 21 Dec: bookie odds for every held-up jumps runner since March 2025
        n = oddshist.download_heldup(h, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"))
        print(f"fetched odds for {n} held-up runners in {time.time() - t:.0f}s")
        return
    flat = "--flat" in sys.argv
    n = oddshist.download(h, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), flat=flat)
    print(f"fetched odds for {n} runners in {time.time() - t:.0f}s")
    if not flat:
        print(oddshist.test(h))


def cmd_oldprobe(cfg: Config) -> None:
    """How far back our data goes (by year, with BSP / SP), and what a trainer-results call returns for 2021."""
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    print("year · races · runs · with BSP · with SP")
    for row in h.db.execute("SELECT substr(ra.date,1,4) y, COUNT(DISTINCT ra.race_id), COUNT(*), COUNT(r.bsp),"
                            " COUNT(r.sp) FROM runs r JOIN races2 ra USING(race_id) GROUP BY y ORDER BY y"):
        print("  ", row)
    tid = h.db.execute("SELECT trainer_id FROM runs WHERE trainer_id IS NOT NULL GROUP BY trainer_id"
                       " ORDER BY COUNT(*) DESC LIMIT 1").fetchone()[0]
    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    data = api._get(f"/v1/trainers/{tid}/results", start_date="2021-01-01", end_date="2021-12-31", limit=5)
    res = data.get("results") or []
    print("trainer results 2021: total", data.get("total"), "· keys", sorted(data))
    if res:
        r0 = res[0]
        print("race keys:", sorted(r0))
        rn = r0.get("runners") or []
        print("runners in first race:", len(rn), "· first runner bsp/sp:",
              rn[0].get("bsp") if rn else None, rn[0].get("sp_dec") if rn else None)


def cmd_olddl(cfg: Config) -> None:
    """Every UK/IRE race 2016-2023 via trainer results (Racing API Pro). Resumable; run overnight."""
    from . import oldraces
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    t = time.time()
    n = oldraces.download(h, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"))
    print(f"stored {n} new old races in {time.time() - t:.0f}s;",
          h.db.execute("SELECT COUNT(*) FROM oldraces").fetchone()[0], "in total")


def cmd_mine(cfg: Config) -> None:
    """Weekly angle miner: every factor + every pair, 3 periods, vs same-price horses, with a luck check."""
    from . import miner
    from .history import History
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    shuffles = 6  # a run takes ~10 min, so a firmer luck estimate is cheap
    for a in sys.argv:
        if a.startswith("--shuffles="):
            shuffles = int(a.split("=", 1)[1])
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    try:
        c3 = "--class3" in sys.argv
        text = miner.run(History(str(base / "history.sqlite")), base, shuffles=shuffles, c3=c3)
        print(text)
        note.send(text[:3900] + ("\n… (full list: /miner" + ("c3" if c3 else "") + ")" if len(text) > 3900 else ""))
    except Exception as e:  # noqa: BLE001
        log.exception("mine")
        note.send(f"⚠️ angle miner failed: {e}")


def cmd_valuetest(cfg: Config) -> None:
    """Our own odds (form model + bookie blend) vs the bookies, on races the model never saw."""
    from . import valuetest
    from .history import History
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    try:
        when = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--at=")), None)
        codes = "F" if "--flat" in sys.argv else "HCB"
        if "--years" in sys.argv:
            text = valuetest.walk(History(str(base / "history.sqlite")), at=when or "60")
        else:
            text = valuetest.run(History(str(base / "history.sqlite")), when=when or "first", codes=codes,
                                 low="--low" in sys.argv, high="--high" in sys.argv)
        print(text)
        chunk = ""
        for line in text.split("\n"):  # long reports go out as several messages, never cut off
            if len(chunk) + len(line) > 3800:
                note.send(chunk)
                chunk = ""
            chunk += line + "\n"
        if chunk.strip():
            note.send(chunk)
    except Exception as e:  # noqa: BLE001
        log.exception("valuetest")
        note.send(f"⚠️ value test failed: {e}")


def cmd_steamers(cfg: Config) -> None:
    """Market moves test 2016-26: backed horses (price shortening before the off) by running style."""
    from . import steamers
    from .history import History
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    try:
        h = History(str(base / "history.sqlite"))
        text = (steamers.run_late(h, "F" if "--flat" in sys.argv else "HCB") if "--late" in sys.argv else
                steamers.run_bsp10(h) if "--bsp10" in sys.argv else
                steamers.run_proxy(h) if "--proxy" in sys.argv else
                steamers.run_tracks(h) if "--tracks" in sys.argv else
                steamers.run_pace(h, "F" if "--flat" in sys.argv else "HCB") if "--pace" in sys.argv else
                steamers.run_holdup(h, "F" if "--flat" in sys.argv else "HCB") if "--holdup" in sys.argv else
                steamers.run_favdrift(h, "F" if "--flat" in sys.argv else "HCB") if "--favdrift" in sys.argv else
                steamers.run_plot(h, "F" if "--flat" in sys.argv else "HCB") if "--plot" in sys.argv else
                steamers.run_tenmin(h, "F" if "--flat" in sys.argv else "HCB") if "--tenmin" in sys.argv else
                steamers.run_spgap(h, "F" if "--flat" in sys.argv else "HCB") if "--spgap" in sys.argv else
                __import__("bbbot.trackfit", fromlist=["run"]).run(h, "F" if "--flat" in sys.argv else "HCB")
                if "--trackfit" in sys.argv else
                __import__("bbbot.trackbias", fromlist=["run"]).run(h, "F" if "--flat" in sys.argv else "HCB",
                                                                    str(base)) if "--trackbias" in sys.argv else
                __import__("bbbot.weather", fromlist=["run_rain"]).run_rain(h, "F" if "--flat" in sys.argv else "HCB")
                if "--rain" in sys.argv else
                __import__("bbbot.weather", fromlist=["run_nr"]).run_nr(h, "F" if "--flat" in sys.argv else "HCB")
                if "--nr" in sys.argv else
                __import__("bbbot.yardday", fromlist=["run"]).run(h, "F" if "--flat" in sys.argv else "HCB")
                if "--yardday" in sys.argv else
                __import__("bbbot.formlines", fromlist=["run"]).run(h, "F" if "--flat" in sys.argv else "HCB")
                if "--formlines" in sys.argv else
                steamers.run(h))
    except Exception as e:  # noqa: BLE001
        log.exception("steamers")
        note.send(f"⚠️ market moves test failed: {e}")
        return
    print(text)
    chunk = ""
    for line in text.split("\n"):
        if len(chunk) + len(line) > 3800:
            note.send(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        note.send(chunk)


def cmd_moves(cfg: Config) -> None:
    """Value list for today (or --tomorrow): our price vs the price logged vs the best bookie price now."""
    from datetime import date as _d, timedelta as _td

    from . import values
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    day = (_d.today() + _td(days=1)).isoformat() if "--tomorrow" in sys.argv else _d.today().isoformat()
    print(values.moves(History(str(base / "history.sqlite")), RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"),
                       values.load(base), day))


def cmd_results(cfg: Config) -> None:
    """Value list results for today (or --day YYYY-MM-DD): finish, price taken vs SP/BSP, P/L. Fetches fresh results first."""
    from datetime import date as _d

    from . import values
    from .history import History
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    day = _d.today().isoformat()
    if "--day" in sys.argv:
        day = sys.argv[sys.argv.index("--day") + 1]
    h = History(str(base / "history.sqlite"))
    try:
        n = h.fetch_day(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day, mark=day < _d.today().isoformat())
        print(f"(fetched {n} results for {day})")
    except Exception as e:  # noqa: BLE001
        print(f"(couldn't refresh results: {e})")
    if "--flat" in sys.argv:
        from .valuesflat import TABLE
        print(values.results(h, day, TABLE))
    else:
        print(values.results(h, day))


def cmd_replay(cfg: Config) -> None:
    """Live list vs backtest pricing of the same horses (days already raced). Read-mostly, ~1 min."""
    from . import replay, values
    from .history import History

    base = Path(cfg.db_path).resolve().parent
    model = values.load(base)
    if not model:
        print("no value model saved")
        return
    if "--rules" in sys.argv:  # live picks re-judged under today's bot rules
        print(replay.rules_replay(History(str(base / "history.sqlite"))))
        return
    if "--core" in sys.argv:  # live results split by Harry's core angle
        print(replay.core_split(History(str(base / "history.sqlite"))))
        return
    print(replay.run(History(str(base / "history.sqlite")), model))


def cmd_bspbot(cfg: Config) -> None:
    """Paper BSP bot for today's value list (cron 10:55; exits after the last race)."""
    from datetime import date as _d

    from .bspbot import Bot
    from .history import History
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    if "--plan" in sys.argv:  # just today's plan: print it and send it to Telegram (no Betfair, no bets)
        from .bspbot import plan_text
        day = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--day=")), _d.today().isoformat())
        txt = plan_text(History(str(base / "history.sqlite")).db, day)
        print(txt)
        Notifier(cfg.telegram_token, cfg.telegram_chat_id).send(txt)
        return
    if "--bets" in sys.argv:  # Harry 19 Dec: every paper bet since the new rules (or --day=YYYY-MM-DD), one line each
        from .bspbot import NEW_RULES, bets_text
        since = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--day=")), NEW_RULES)
        print(bets_text(History(str(base / "history.sqlite")), since))
        return
    if "--report" in sys.argv:  # Harry 19 Dec: the old value model's results (logged list + paper bets), no Betfair
        from . import values
        from .bspbot import report as bsp_report
        h_ = History(str(base / "history.sqlite"))
        print(values.report(h_) + "\n" + bsp_report(h_))
        return
    if "--prices" in sys.argv:  # how much of the every-runner price log we have
        from . import pricelog
        print(pricelog.status(History(str(base / "history.sqlite")).db))
        return
    hist = History(str(base / "history.sqlite"))
    try:  # every runner's bookie price on the morning of racing (the night one is taken by the 17:30 job)
        from . import pricelog
        from .pace import RacingApi
        pricelog.snapshot(hist.db, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp").racecards(),
                          _d.today().isoformat(), "morning")
    except Exception:  # noqa: BLE001
        log.exception("morning price snapshot")
    bot = Bot(_bf(cfg), hist.db, Notifier(cfg.telegram_token, cfg.telegram_chat_id), _d.today().isoformat())
    try:  # live test rule D needs today's full racecards (sires, trip, going)
        from .livetest import fetch_cards
        from .pace import RacingApi
        bot.cards = fetch_cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), _d.today().isoformat())
    except Exception:  # noqa: BLE001
        log.exception("racecards for live test")
    bot.run()


def cmd_c45(cfg: Config) -> None:
    """Class 4/5 handicap hurdles: Harry's market-error model, walk-forward, at BSP."""
    import json
    import zlib

    from . import c45
    from .bftest import _norm
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    horses = {}
    for _d, rc in h.races():
        for rn in rc.get("runners") or []:
            if rn.get("horse_id") and rn.get("horse"):
                horses[rn["horse_id"]] = _norm(rn["horse"])
    try:
        for (raw,) in h.db.execute("SELECT raw FROM cards"):
            for rn in json.loads(zlib.decompress(raw)).get("runners") or []:
                if rn.get("horse_id") and rn.get("horse"):
                    horses.setdefault(rn["horse_id"], _norm(rn["horse"]))
    except Exception:  # noqa: BLE001
        pass
    print(c45.run(h, horses))


def cmd_steam(cfg: Config) -> None:
    """Follow the steam: back horses already shortening 30-60 min out, every GB/IRE market 2016-26."""
    from . import steam
    from .bftest import _norm
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    horses = {}
    for _d, rc in h.races():
        for rn in rc.get("runners") or []:
            if rn.get("horse_id") and rn.get("horse"):
                horses[rn["horse_id"]] = _norm(rn["horse"])
    print(steam.run(h, horses))


def cmd_livetest(cfg: Config) -> None:
    """Tally of the LIVE paper test of the two locked rules (steamer A, rule 6 B)."""
    from . import livetest
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    if "--watch" in sys.argv:  # Harry 22 Dec: cron, every 10 min - Telegram warning if the bot missed its prices
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz
        from . import livewatch
        from .notify import Notifier
        from .pace import RacingApi
        now = _dt.now(_tz.utc)

        def races_left() -> int:
            cards = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp").racecards()
            return sum(1 for c in cards if str(c.get("region") or "").upper() in ("GB", "IRE") and c.get("off_dt")
                       and _dt.fromisoformat(str(c["off_dt"])) > now + _td(minutes=30))
        txt = livewatch.check(h.db, now.date().isoformat(), now, races_left, Path("/tmp/livewatch.json"))
        if txt:
            Notifier(cfg.telegram_token, cfg.telegram_chat_id).send(txt)
        miss, due, known = livewatch.missed(h.db, now.date().isoformat(), now)
        print(f"{now:%Y-%m-%d %H:%M} races known {known}, due {due}, missed {len(miss)}{' - WARNED' if txt else ''}")
        return
    if "--replaymissed" in sys.argv:  # Harry 22 Dec: how would the rules have done on 17-19 Dec with prices?
        from . import livereplay
        from .pace import RacingApi
        h.db.close()
        print(livereplay.run(str(base / "history.sqlite"), str(base / "replay.sqlite"),
                             RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"),
                             ["2026-12-17", "2026-12-18", "2026-12-19"], "2026-12-20"))
        return
    if "--rulea" in sys.argv:  # Harry 23 Dec: Rule A scored at Betfair SP, bet by bet
        print(livetest.rule_a_sp(h, bets=True))
        return
    if "--health" in sys.argv:  # Harry 22 Dec: are we getting prices for every race? how near Rule A's 20%?
        print(livetest.health(h.db))
        return
    if "--previewk" in sys.argv:  # Harry 21 Dec: tomorrow's (or --day) Rule K candidates from the racecards
        from datetime import date as _d, timedelta as _td
        from .pace import RacingApi
        day = sys.argv[sys.argv.index("--day") + 1] if "--day" in sys.argv else (_d.today() + _td(days=1)).isoformat()
        cards = livetest.fetch_cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day)
        print(livetest.preview_k(h.db, cards, day))
        return
    if "--review" in sys.argv:  # Harry 21 Dec: go through a day's jumps results (pace, form, our bets)
        from datetime import date as _d
        day = sys.argv[sys.argv.index("--day") + 1] if "--day" in sys.argv else _d.today().isoformat()
        print(livetest.review(h, day))
        return
    if "--am" in sys.argv:  # Harry 20 Dec: rule I at 10am (cron 10:00 UK); --dry prints the picks, logs nothing
        from datetime import date as _d
        from .bspbot import Bot
        from .notify import Notifier
        from .pace import RacingApi
        day = _d.today().isoformat()
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        bot = Bot(_bf(cfg), h.db, note, day)
        cards = livetest.fetch_cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day)
        print(livetest.rule_i_morning(h.db, note, day, bot.markets(), cards, bot.prices, dry="--dry" in sys.argv))
        return
    if "--today" in sys.argv:  # Harry: which horse has the best pedigree in today's rule E races
        from datetime import date as _d
        from .pace import RacingApi
        day = _d.today().isoformat()
        cards = livetest.fetch_cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day)
        ped = livetest.pedigree_races(h.db, cards, livetest.sire_table(h.db, day), livetest.sire_flat(h.db, day))
        print(day)
        if "--meetings" in sys.argv:  # Harry 19 Dec: every meeting today, every race, which track group
            from .courses import _clean
            grp = lambda c: ("STIFF" if c in livetest.STIFF else "GALLOPING" if c in livetest.GALLOP  # noqa: E731
                             else "SHARP" if c in livetest.SHARP else "not in a group")
            by = {}
            for c in cards:
                by.setdefault(str(c.get("course") or "?"), []).append(c)
            for crs in sorted(by):
                print(f"{crs} - {grp(_clean(crs))}")
                for c in sorted(by[crs], key=lambda c: str(c.get("off_dt") or "")):
                    print(f"   {c.get('off_time')}  {str(c.get('race_name') or '')[:70]}")
            return
        if "--all" in sys.argv:  # Harry 19 Dec: every runner, not just the picks
            print(livetest.all_runners_text(ped))
            return
        print(livetest.today_text(livetest.rule_e_list(ped), livetest.rule_e_list(ped, stiff=False),
                                  livetest.rule_g_list(ped)))
        return
    print(livetest.report(h))


def cmd_cardnotes(cfg: Config) -> None:
    """Tomorrow's (or --day=today) card at one course with Harry's flags (rule 6, steamer races, track notes)."""
    from . import cardnotes
    from .history import History
    from .pace import RacingApi
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    course = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), "Exeter")
    day = "today" if "--day=today" in sys.argv else "tomorrow"
    print(cardnotes.run(h, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), course, day))


def cmd_course(cfg: Config) -> None:
    """Course report: what wins at one track, by ground (good / soft / heavy)."""
    from . import coursestats
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    from .bftest import _norm
    names, horses = {}, {}
    for _d, rc in h.races():
        for rn in rc.get("runners") or []:
            if rn.get("trainer_id") and rn.get("trainer"):
                names[rn["trainer_id"]] = rn["trainer"]
            if rn.get("horse_id") and rn.get("horse"):
                horses[rn["horse_id"]] = _norm(rn["horse"])
    course = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), "Exeter")
    print(coursestats.run(h, course, names, horses, winners="--winners" in sys.argv))


def _same_off(off: str, tm: str) -> bool:
    """'2:15' must not match '12:15' (Harry 20 Dec). Accepts 12h or 24h: '2:15' == '14:15' == '02:15'."""
    def mins(t):
        try:
            h, m = t.strip().split(":")[:2]
            return (int(h) % 12) * 60 + int(m[:2])
        except ValueError:
            return None
    a, b = mins(off), mins(tm)
    return a is not None and a == b


def cmd_rules(cfg: Config) -> None:
    """Harry's one-rule tests at the 30-min Betfair price (rule 1: hot form with a twist)."""
    from . import rules
    from .bftest import _norm
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    if "--nightbefore" in sys.argv:  # Harry 23 Dec: can we get night-before prices, and are they any good?
        from . import nightbefore
        print(nightbefore.run(str(base / "history.sqlite"), base))
        return
    if "--deepdive" in sys.argv:  # Harry 23 Dec: everything about one track's 2025 winners and the horses they beat
        from . import deepdive
        crs_ = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--course=")), None)
        if (crs_ or "").lower() == "four":
            print(deepdive.run_four(str(base / "history.sqlite"), base, cfg.telegram_token, cfg.telegram_chat_id))
            return
        print(deepdive.run(str(base / "history.sqlite"), base, crs_, cfg.telegram_token, cfg.telegram_chat_id))
        return
    if "--fivewinners" in sys.argv:  # Harry 23 Dec: the winners at Aintree-like tracks, for him to read
        from . import winners
        arg_ = lambda k: next((x.split("=", 1)[1] for x in sys.argv if x.startswith(k + "=")), None)  # noqa: E731
        print(winners.run(str(base / "history.sqlite"), base, arg_("--year") or "2024", arg_("--course")))
        return
    if "--gofront" in sys.argv:  # Harry 23 Dec: usual leaders at Aintree and the four tracks that ride like it
        from . import gofront, steam as _st2
        print(f"*** {'2026 ONLY - the locked year' if _st2.FINAL else 'DEVELOPMENT - 2026 is locked away'} ***")
        print(gofront.report(gofront.load(str(base / "history.sqlite"), base)))
        return
    if "--trackprofile" in sys.argv:  # Harry 23 Dec: one track, one race type - what has mattered there?
        from . import trackprofile
        crs_ = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--course=")), "Aintree")
        print(trackprofile.run(str(base / "history.sqlite"), base, crs_))
        return
    if "--secondrun" in sys.argv:  # Harry 23 Dec: not fancied on its first run back, fitter today - does the money come from 2h?
        from . import secondrun, steam as _st4
        print(f"*** {'2026 ONLY - the locked year' if _st4.FINAL else 'DEVELOPMENT - 2026 is locked away'} ***")
        print(secondrun.run(str(base / "history.sqlite"), base))
        return
    if "--steam2h" in sys.argv:  # Harry 23 Dec: back the ones backed from 2 hours to 30 min, at the 30-min price
        from . import earlysteam
        print(earlysteam.report(*earlysteam.load(str(base / "history.sqlite"), base)))
        return
    if "--harryread" in sys.argv:  # Harry 23 Dec: his way of reading a race, as fixed points, against Betfair SP
        from . import harryread, steam as _st5
        print(f"*** {'2026 ONLY - the locked year' if _st5.FINAL else 'DEVELOPMENT - 2026 is locked away'} ***")
        print(harryread.report(harryread.load(str(base / "history.sqlite"), base)))
        return
    if "--ownsp" in sys.argv:  # Harry 23 Dec: price every horse ourselves BEFORE looking at a bookie, then back anything way bigger
        from . import ownsp, steam as _st7
        print(f"*** {'2026 ONLY - the locked year' if _st7.FINAL else 'DEVELOPMENT - 2026 is locked away'} ***")
        print(ownsp.run(str(base / "history.sqlite"), base))
        return
    if "--nightrules" in sys.argv:  # Harry 28 Dec: 'can we go through all the rules at night before prices' - C to K at the main bookies' 6pm price
        from . import nightrules, steam as _st30
        print(f"*** {'2026 - the locked year' if _st30.FINAL else '2025 (2026 is locked away)'} ***")
        print(nightrules.run(History(str(base / "history.sqlite")), base, next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--only=")), "")))
        print("FINISHED")
        return
    if "--hadday" in sys.argv:  # Harry 29 Dec, The Clonmel Kid: 'that was the race to win and it was nowhere' - fancied last time and flopped
        from . import hadday, steam as _st31
        print(f"*** {'2026 - the locked year' if _st31.FINAL else '2025 (2026 is locked away)'} ***")
        print(hadday.run(str(base / "history.sqlite"), base, "--sample" in sys.argv, "--spread" in sys.argv))
        print("FINISHED")
        return
    if "--laid" in sys.argv:  # Harry 27 Dec: rule L's bets - is it a red flag when Betfair is just as happy to lay it?
        from . import laid, steam as _st29
        print(f"*** {'2026 - the locked year' if _st29.FINAL else '2025 (2026 is locked away)'} ***")
        print(laid.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--freshtype" in sys.argv:  # Harry 30 Dec: 'filter which horses can run fresh or not ... test it without looking at price before'
        from . import freshtype
        print(freshtype.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--ltoexposed" in sys.argv:  # Harry 27 Dec: last-time-out winners - 'the rule is different for unexposed types'
        from . import ltoexposed
        print(ltoexposed.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--snipe" in sys.argv:  # Harry 27 Dec: our price against Betfair exchange the night before - bet anything higher, £5 a horse
        from . import snipe, steam as _st28
        print(f"*** {'2026 - the locked year' if _st28.FINAL else '2025 (2026 is locked away)'} ***")
        print(snipe.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--eachway" in sys.argv:  # Harry 27 Dec: rule L's ten a day, win only against each way
        from . import eachway, steam as _st27
        print(f"*** {'2026 - the locked year' if _st27.FINAL else '2025 (2026 is locked away)'} ***")
        print(eachway.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--placers" in sys.argv:  # Harry 27 Dec: 'a horse will rather win or be nowhere' - who gets placed more or less than its price says?
        from . import placers, steam as _st26
        print(f"*** {'2026 - the locked year' if _st26.FINAL else '2016-25 (2026 is locked away)'} ***")
        print(placers.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--rank10" in sys.argv:  # Harry 27 Dec: 'I wanna make sure these 10 bets are the best they can possibly be'
        from . import rank10, steam as _st25
        print(f"*** {'2026 - the locked year' if _st25.FINAL else '2025 (2026 is locked away)'} ***")
        print(rank10.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--bybreak" in sys.argv:  # Harry 30 Dec: 'we don't want to be backing first time outers from a break' - the list by days off. A look, both years
        from . import bybreak
        print(bybreak.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--noground" in sys.argv:  # Harry 30 Dec: how much of rule L came from knowing the race-day ground? A check, both years
        from . import noground
        print(noground.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--reteach" in sys.argv:  # Harry 30 Dec: 'build it' - is the bot out of date? Taught again on every race up to just before the ones it prices. The live model isn't touched
        from . import reteach
        print(reteach.run(History(str(base / "history.sqlite")), str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--sharper" in sys.argv:  # Harry 30 Dec: are the bookies getting sharper for good, or is it Christmas? A look
        from . import sharper
        print(sharper.run(History(str(base / "history.sqlite")), str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--gradecount" in sys.argv:  # Harry 2 Jan: 'do it' - how many runs have no rating, does it cost us, and how much of a jump a horse keeps (docs/GRADES.md)
        from . import gradecount
        print(gradecount.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--winlearn" in sys.argv:  # Harry 2 Jan: 'let's go learning from winners' - rule L's bot taught who won instead of SP. The live model isn't touched
        from . import winlearn
        print(winlearn.run(str(base / "history.sqlite"), base, os.environ.get("BB_FINAL") == "1"))
        print("FINISHED")
        return
    if "--nochance" in sys.argv:  # Harry 2 Jan: 'one rule to just flush out no chancers'
        from . import deepdive, nochance
        print(nochance.run(str(base / "history.sqlite"), base, lambda f, c: deepdive.send(cfg.telegram_token, cfg.telegram_chat_id, Path(f), c, "text/csv")))
        print("FINISHED")
        return
    if "--eyerules" in sys.argv:  # Harry 1 Jan: his reasons for crossing horses off, as rules, on every rule L bet
        from . import deepdive, eyerules
        print(eyerules.run(str(base / "history.sqlite"), base, lambda f, c: deepdive.send(cfg.telegram_token, cfg.telegram_chat_id, Path(f), c, "text/csv")))
        print("FINISHED")
        return
    if "--clouds" in sys.argv:  # Harry 1 Jan: 'find every horse it's picked like From The Clouds and I'll see' - no results until he's crossed some off
        from . import clouds, deepdive
        print(clouds.run(str(base / "history.sqlite"), base, next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--cross=")), None), "--answers" in sys.argv,
                         lambda f, c: deepdive.send(cfg.telegram_token, cfg.telegram_chat_id, Path(f), c, "text/csv"),
                         int(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--upto=")), 0)) or None,
                         next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--keep=")), None),
                         next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--stays=")), None)))
        print("FINISHED")
        return
    if "--smallfield" in sys.argv:  # Harry 1 Jan: 'some horses it's picking I just think no chance' - is it small fields, where our prices are squashed together?
        from . import smallfield
        print(smallfield.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--hotspot" in sys.argv:  # Harry 1 Jan: hot form with its track type and ground back tomorrow - is it the hot race, and is it new?
        from . import hotspot
        from . import steam as _st36
        print(f"*** {'2026 - the locked year' if _st36.FINAL else '2025 (2026 is locked away)'} ***")
        print(hotspot.run(str(base / "history.sqlite"), base, _st36.FINAL))
        print("FINISHED")
        return
    if "--samespot" in sys.argv:  # Harry 1 Jan: a hot run a few runs back, wrong track or ground since, its conditions back tomorrow
        from . import samespot
        from . import steam as _st35
        print(f"*** {'2026 - the locked year' if _st35.FINAL else '2025 (2026 is locked away)'} ***")
        print(samespot.run(str(base / "history.sqlite"), base, _st35.FINAL))
        print("FINISHED")
        return
    if "--crossbar" in sys.argv:  # Harry 1 Jan: no win this season, just beaten last time by a better horse (hot race before, highly tried, or run well since)
        from . import crossbar
        from . import steam as _st34
        print(f"*** {'2026 - the locked year' if _st34.FINAL else '2025 (2026 is locked away)'} ***")
        print(crossbar.run(str(base / "history.sqlite"), base, _st34.FINAL))
        print("FINISHED")
        return
    if "--windyears" in sys.argv:  # Harry 1 Jan: 'do the older years' - does wind form repeat, and where does wind start to matter
        from . import windyears
        print(windyears.run(History(str(base / "history.sqlite"))))
        print("FINISHED")
        return
    if "--windlog" in sys.argv:  # Harry 1 Jan: a year of windy days, every runner, who ran well. --day= or --horse= looks one up
        from . import deepdive, windlog
        arg_ = lambda k: next((a.split("=", 1)[1] for a in sys.argv if a.startswith(k + "=")), None)  # noqa: E731
        if "--today" in sys.argv:  # Harry 1 Jan, at Exeter: 'what horses have ran okay that are running today in high winds'
            from datetime import date as _dw
            from . import ownlive
            from .pace import RacingApi
            d_ = arg_("--day") or _dw.today().isoformat()
            print(windlog.today(History(str(base / "history.sqlite")).db, ownlive.cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), d_), d_))
            return
        print(windlog.run(History(str(base / "history.sqlite")), base, first=arg_("--from"), day=arg_("--day"), horse=arg_("--horse"),
                          send=lambda f, c: deepdive.send(cfg.telegram_token, cfg.telegram_chat_id, Path(f), c, "text/csv")))
        print("FINISHED")
        return
    if "--jockbig" in sys.argv:  # Harry 31 Dec: 'all tests need to be night before' - a switch to a top 20 jockey, on the jockey the card named
        from . import jockbig
        from . import steam as _st33
        print(f"*** {'2026 - the locked year' if _st33.FINAL else '2025 (2026 is locked away)'} ***")
        print(jockbig.run(History(str(base / "history.sqlite")), str(base / "history.sqlite"), base, _st33.FINAL))
        print("FINISHED")
        return
    if "--farride" in sys.argv:  # Harry 31 Dec: any jockey going five hours or more for one ride
        from . import farride
        print(farride.run(History(str(base / "history.sqlite")), str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--jockup" in sys.argv:  # Harry 31 Dec: a jockey upgrade that isn't obvious - not a big name, and he hardly rides for the yard
        from . import jockup
        print(jockup.run(History(str(base / "history.sqlite")), str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--nightintent" in sys.argv:  # Harry 31 Dec: the trainer and jockey signals at the night-before price, 2025 only
        from . import nightintent
        print(nightintent.run(History(str(base / "history.sqlite")), str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--jockone" in sys.argv:  # Harry 31 Dec: mid-range jockeys going somewhere for one ride, or two and the first comes nowhere
        from . import jockone
        print(jockone.run(History(str(base / "history.sqlite")), base))
        print("FINISHED")
        return
    if "--allyards" in sys.argv:  # Harry 30 Dec: 'I think do all trainers but class 3/4/5 only'
        from . import smalltrips
        print(smalltrips.run(History(str(base / "history.sqlite")), base, every=True))
        print("FINISHED")
        return
    if "--smalltrips" in sys.argv:  # Harry 30 Dec: 'it's the small trainers really, and do class 3/4/5 only'
        from . import smalltrips
        print(smalltrips.run(History(str(base / "history.sqlite")), base))
        print("FINISHED")
        return
    if "--fartrips" in sys.argv:  # Harry 30 Dec: the top 15 UK yards, every runner on a 3-hour-plus trip, 2016-24
        from . import fartrips
        print(fartrips.run(History(str(base / "history.sqlite")), base))
        print("FINISHED")
        return
    if "--lastone" in sys.argv:  # Harry 30 Dec: a yard sends 2 or 3 a long way, the earlier ones flop - back the last
        from . import lastone
        print(lastone.run(History(str(base / "history.sqlite")), base))
        print("FINISHED")
        return
    if "--bygap" in sys.argv:  # Harry 30 Dec: 'did we test the bigger gap, like only backing 50%'. A look, both years
        from . import bygap
        print(bygap.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--roi" in sys.argv:  # Harry 30 Dec: 'what's the actual roi of the model on class 4/5 instead of beating bsp'. A look, both years
        from . import roi
        print(roi.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--rule4" in sys.argv:  # Harry 30 Dec: 'can't it work out the rule 2/3/4?' - the list in the races that lost a runner, paid with the cut. A look, both years
        from . import rulefour
        print(rulefour.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--byprice" in sys.argv:  # Harry 29 Dec: 'did we say over 15/1 performed poorly' - the list as it now runs, by the price taken. A look, both years
        from . import byprice
        print(byprice.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--nowlist" in sys.argv:  # Harry 29 Dec: 'what about class 4/5 linked with !' - the list as it now runs, in the test. A look, both years
        from . import nowlist
        print(nowlist.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--lowclass" in sys.argv:  # Harry 29 Dec: 'only class 4 handicaps and 5 ... class 3 and they've got no hope' - rule L's bets by class
        from . import lowclass, steam as _st32
        print(f"*** {'2026 - the locked year' if _st32.FINAL else '2025 (2026 is locked away)'} ***")
        print(lowclass.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--bymonth" in sys.argv:  # Harry 29 Dec: is rule L's edge fading? Its test bets month by month, both years - a look, nothing judged
        from . import bymonth
        print(bymonth.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--seasoncheck" in sys.argv:  # Harry 27 Dec: rule L in the jumps season v the summer, and ten a day at most - years already seen, to look at only
        from . import seasoncheck
        print(seasoncheck.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--bigprices" in sys.argv:  # Harry 27 Dec: 'taking night before prices i think its okay to take up to 30/1' - rule L's 20/1 to 30/1 shots on their own
        from . import bigprices, steam as _st24
        print(f"*** {'2026 - the locked year' if _st24.FINAL else '2025 (2026 is locked away)'} ***")
        print(bigprices.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--classmodels" in sys.argv:  # Harry 27 Dec: 'we need different models for different grade of race' - each against rule L in its own grade
        from . import classmodels, steam as _st23
        print(f"*** {'2026 - the locked year' if _st23.FINAL else '2025 (2026 is locked away)'} ***")
        print(classmodels.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--oldform" in sys.argv:  # Harry 27 Dec: teach rule L the good old form - is the price better, and are the bets?
        from . import oldform, steam as _st22
        print(f"*** {'2026 - the locked year' if _st22.FINAL else '2025 (2026 is locked away)'} ***")
        print(oldform.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--forgottenwhy" in sys.argv:  # Harry 27 Dec: is it the good old form, or just being out of form?
        from . import forgotten
        print("*** 2025 only (2026 stays locked) ***")
        print(forgotten.run_why(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--forgotten" in sys.argv:  # Harry 27 Dec: ran close to a horse that's become a good one, beaten since, now fit - does the bookies' price forget it?
        from . import steam as _st21, forgotten
        print(f"*** {'2026 - the locked year' if _st21.FINAL else '2025 (2026 is locked away)'} ***")
        print(forgotten.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--todayweight" in sys.argv:  # Harry 27 Dec: times after TODAY'S weight, at the night-before price
        from . import steam as _st20, weightnow
        print(f"*** {'2026 - the locked year' if _st20.FINAL else '2025 (2026 is locked away)'} ***")
        print(weightnow.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--patterns" in sys.argv:  # Harry 25 Dec: every handicapper that got backed - what's the pattern?
        from . import patterns, steam as _st19
        print(f"*** learnt on GB handicaps 2025-26 · exam: IRELAND {'2026 - the locked year' if _st19.FINAL else '2025 (2026 is locked away)'} ***")
        print(patterns.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--atoff" in sys.argv:  # Harry 25 Dec: back at SP whatever is above our own price, massive drifts left alone
        from . import atoff, steam as _st18
        print(f"*** {'2026 - the locked year' if _st18.FINAL else '2025 (2026 is locked away)'} ***")
        print(atoff.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--getsbacked" in sys.argv:  # Harry 25 Dec: compare the night-before price with SP - what gets backed, and why?
        from . import backed, steam as _st17
        print(f"*** learnt on GB 2025-26 · exam: IRELAND {'2026 - the locked year' if _st17.FINAL else '2025 (2026 is locked away)'} ***")
        print(backed.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--nhtypes" in sys.argv:  # Harry 25 Dec: which types of non-handicap can we price? (picks one to try in Ireland)
        from . import nhtypes
        print(nhtypes.run(str(base / "history.sqlite"), base))
        print("FINISHED")
        return
    if "--novsp" in sys.argv:  # Harry 23 Dec: the same idea in jumps races that aren't handicaps
        from . import novsp, steam as _st9
        print(f"*** {'2026 ONLY - the locked year' if _st9.FINAL else 'DEVELOPMENT on 2025 - 2026 is locked away'} ***")
        print(novsp.run(str(base / "history.sqlite"), base, "--hasrun" in sys.argv))
        return
    if "--irishsp" in sys.argv:  # Harry 24 Dec: rule L in Ireland, its own model
        from . import irish, steam as _st13
        print(f"*** {'2026 ONLY - the locked year' if _st13.FINAL else 'DEVELOPMENT on 2025 - 2026 is locked away'} ***")
        print(irish.run(str(base / "history.sqlite"), base))
        return
    if "--sirescore" in sys.argv:  # Harry 24 Dec: does the sire's produce run well at this age, at the moment, at this track and distance?
        from . import sirescore, steam as _st12
        print(f"*** {'2026 ONLY - the locked year' if _st12.FINAL else 'DEVELOPMENT on 2025 - 2026 is locked away'} ***")
        print(sirescore.run(str(base / "history.sqlite"), base))
        return
    if "--breeding" in sys.argv:  # Harry 23 Dec: speedy / flat-bred horses want a sharp 2m, stamina-bred ones want further
        from . import bredfor, steam as _st10
        print(f"*** {'2026 ONLY - the locked year' if _st10.FINAL else 'DEVELOPMENT on 2025 - 2026 is locked away'} ***")
        print(bredfor.run(str(base / "history.sqlite"), base))
        return
    if "--pricereal" in sys.argv:  # Harry 23 Dec: were the night-before prices in the history really there? (live saves v history)
        from . import pricereal
        from .pace import RacingApi
        print(pricereal.run(str(base / "history.sqlite"), base, RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")))
        return
    if "--corecheck" in sys.argv:  # Harry 23 Dec: the scrapped core angle in 2026, out of interest
        from . import corecheck
        print(corecheck.run(str(base / "history.sqlite"), base))
        return
    if "--pacesp" in sys.argv:  # Harry 23 Dec: rule L on its own v rule L with the pace set-up
        from . import pacesp, steam as _st8
        print(f"*** {'2026 ONLY - the locked year' if _st8.FINAL else 'DEVELOPMENT on 2025'} ***")
        print(pacesp.run(str(base / "history.sqlite"), base))
        return
    if "--bspguess" in sys.argv:  # Harry 23 Dec: guess Betfair SP the night before, back bookie prices well above it
        from . import bspguess, steam as _st6
        print(f"*** {'2026 ONLY - the locked year' if _st6.FINAL else 'DEVELOPMENT - 2026 is locked away'} ***")
        print(bspguess.report(*bspguess.load(str(base / "history.sqlite"), base)))
        return
    if "--market2h" in sys.argv:  # Harry 23 Dec: does the market alone say what shortens from 2 hours? (GB handicap hurdles)
        from . import market2h, steam as _st3
        print(f"*** {'2026 ONLY - the locked year' if _st3.FINAL else 'DEVELOPMENT - 2026 is locked away'} ***")
        got_ = market2h.load(str(base / "history.sqlite"), base)
        print((market2h.by_class if "--byclass" in sys.argv else market2h.report)(*got_))
        return
    if "--askprice" in sys.argv:  # Harry 22 Dec: ask for a bigger price on Betfair instead of taking the early one
        from . import askprice
        print(askprice.report(askprice.load(str(base / "history.sqlite"), base)))
        return
    if "--rightcond" in sys.argv:  # Harry 22 Dec: back at the right trip / on the right ground - does the money come?
        from . import conditions, steam as _st1
        print(f"*** {'2026 ONLY - the locked year' if _st1.FINAL else 'DEVELOPMENT - 2026 is locked away'} ***")
        print(conditions.report(conditions.load(str(base / "history.sqlite"), base)))
        return
    if "--everything" in sys.argv:  # Harry 22 Dec: every 2025 result, every pattern - what gets backed from 1 hour out?
        from . import everything
        on = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--on=")), "galloping")
        if on not in everything.GROUPS:
            raise SystemExit("--on= must be one of: " + ", ".join(everything.GROUPS))
        print(everything.run(str(base / "history.sqlite"), base, on))
        return
    if "--quickback" in sys.argv:  # Harry 22 Dec: 2nd/3rd last time + back within 14 days, Class 4-5 handicaps
        from . import shorten
        print(shorten.quick_back(base, "2025-03-17", "2025-12-31", both=True) if "--whole" in sys.argv
              else shorten.quick_back(base))
        return
    if "--raceday" in sys.argv:  # Harry 22 Dec: one 2025 day, every Class 4-5 handicap, who was backed from 10am
        from . import shorten
        day_ = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--day=")), None)
        print(shorten.race_day(str(base / "history.sqlite"), base, day_, late="--from2h" in sys.argv))
        return
    if "--backed" in sys.argv:  # Harry 22 Dec: the actual horses backed from 10am to the off (safe during racing)
        from . import shorten
        print(shorten.backed_list(str(base / "history.sqlite"), base))
        return
    if "--hunt2h" in sys.argv or "--hunt1h" in sys.argv:  # Harry 22 Dec: worth backing 2h / 1h out? (safe during racing)
        from . import shorten
        print(shorten.hunt(str(base / "history.sqlite"), base, 60 if "--hunt1h" in sys.argv else 120))
        return
    if "--besttime" in sys.argv:  # Harry 22 Dec: the earliest time Betfair is worth betting (safe during racing)
        from . import shorten
        print(shorten.best_time(str(base / "history.sqlite"), base))
        return
    if "--shorten" in sys.argv:  # Harry 22 Dec: which horses shorten from the proper 10am price? (safe during racing)
        import sqlite3 as _sq
        from . import shorten, tenam
        print(tenam.build(str(base / "history.sqlite"), str(base / "odds10.sqlite")), flush=True)
        print(shorten.test(_sq.connect(str(base / "history.sqlite"), timeout=60), base))
        return
    h = History(str(base / "history.sqlite"))
    horses = {}
    for _d, rc in h.races():
        for rn in rc.get("runners") or []:
            if rn.get("horse_id") and rn.get("horse"):
                horses[rn["horse_id"]] = _norm(rn["horse"])
    since = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--from=")), None)
    if os.environ.get("BB_PRICE") == "10am":
        print("*** PRICES: 10am ON THE DAY (the earliest on file) - NOT 30 min. Read '30-min' below as 10am. ***")
    from . import steam as _st
    if _st.LOCK_YEAR and not _st.FINAL:
        print(f"*** DEVELOPMENT - {_st.LOCK_YEAR} IS LOCKED AWAY (not in any line below). ***")
    elif _st.LOCK_YEAR and _st.FINAL:  # Harry 21 Dec: the locked year opens ONCE per idea
        key = " ".join(x for x in sys.argv[1:] if x.startswith("--")) + f" price={os.environ.get('BB_PRICE') or '30min'}"
        h.db.execute("CREATE TABLE IF NOT EXISTS lock_opens (ts TEXT, test TEXT)")
        seen = h.db.execute("SELECT ts FROM lock_opens WHERE test=? ORDER BY ts LIMIT 1", (key,)).fetchone()
        if seen:
            print(f"*** FINAL CHECK ON {_st.LOCK_YEAR} - ALREADY OPENED on {seen[0][:16]} for this test. "
                  "This re-run DOES NOT COUNT. ***")
        else:
            print(f"*** FINAL CHECK - {_st.LOCK_YEAR} ONLY, opened for the first time. Whatever it says stands. ***")
        h.db.execute("INSERT INTO lock_opens VALUES (datetime('now'), ?)", (key,))
        h.db.commit()
    if "--youngped" in sys.argv:
        print(rules.best_pedigree_young(h, horses))
        return
    if "--timeflags" in sys.argv:  # Harry 18 Dec: fast / average / slow race flags at the stiff tracks
        crs_ = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), None)
        print(rules.time_flags_report(h, crs_))
        return
    if "--racedive" in sys.argv:  # Harry 18 Dec: a horse's recent races - every runner, weights, ORs, what they did next
        hn = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--horse=")), "")
        nb = int(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--n=")), "2"))
        mine = h.db.execute("SELECT ra.race_id, ra.date, ra.course, ra.dist, ra.going, ra.cls, ra.type, ra.hcap"
                            " FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse LIKE ? ORDER BY ra.date DESC"
                            " LIMIT ?", (hn + "%", nb)).fetchall()
        if not mine:
            print(f"no races found for {hn}")
            return

        def st(w):
            return f"{int(w // 14)}st{int(w % 14)}" if w else "?"
        for rid, d, crs, dist, going, cls, typ, hcap in mine:
            print(f"{d[:10]} {crs} {typ} {dist}f {going} {cls}{' handicap' if hcap else ''}")
            for hid, horse, pos, nf, btn, wt, claim, rating in h.db.execute(
                    "SELECT horse_id, horse, pos, nf, btn, wt, claim, rating FROM runs WHERE race_id=?"
                    " ORDER BY nf, pos", (rid,)):
                nxt = h.db.execute("SELECT ra.date, ra.course, ra.cls, ru.pos, ru.nf, ru.btn FROM runs ru JOIN races2 ra"
                                   " USING(race_id) WHERE ru.horse_id=? AND ra.date > ? ORDER BY ra.date LIMIT 3",
                                   (hid, d)).fetchall()
                nx = " | ".join(f"{x[0][5:10]} {x[1][:9]} {x[2] or ''} " + ("WON" if x[3] == 1 and not x[4] else
                                                                           ("PU/F" if x[4] else f"{x[3]}th {x[5] or 0}L"))
                                for x in nxt) or "not run since"
                me = " <<" if horse.lower().startswith(hn.lower()) else ""
                ps = "PU/F/UR" if nf else f"{pos}"
                print(f"   {ps:>7} {horse[:22]:<22} {btn or 0:>5}L  {st(wt)}"
                      f"{' (-' + str(int(claim)) + ')' if claim else ''}  OR {rating or '-'}{me}   next: {nx}")
        return
    if "--racetimes" in sys.argv:  # Harry 18 Dec: one race on today's card, every runner's recent times dissected
        from datetime import date as _d
        from . import livetest
        from .pace import RacingApi
        crs_ = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), "Ascot").lower()
        tm = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--time=")), "")
        from datetime import timedelta as _td
        day_ = (_d.today() + _td(days=1 if "--tomorrow" in sys.argv else 0)).isoformat()  # Harry 19 Dec: tomorrow's card
        cards = livetest.fetch_cards(RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), day_)
        hits = [c for c in cards if crs_ in str(c.get("course") or "").lower()
                and (not tm or _same_off(str(c.get("off_time") or ""), tm))]
        if not hits:
            print(f"no race found for {crs_} {tm} on {day_} - times on the card: " + ", ".join(
                sorted({str(c.get('off_time')) for c in cards if crs_ in str(c.get('course') or '').lower()})))
            return
        for c in hits:
            print(rules.race_times_card(h, c, last=5, similar="--similar" in sys.argv))
        return
    if "--raceguide" in sys.argv:  # Harry 26 Dec: one page a race - our own times at the track and similar ones, every runner's speed, the pace
        from datetime import date as _d
        from . import raceguide
        from .pace import RacingApi
        a_ = lambda k, d="": next((x.split("=", 1)[1] for x in sys.argv if x.startswith(k + "=")), d)  # noqa: E731
        print(raceguide.run(str(base / "history.sqlite"), RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"), a_("--day", _d.today().isoformat()),
                            a_("--course", "Kempton"), a_("--time"), a_("--going"), "--short" in sys.argv, "--everytrack" in sys.argv, "--last7" in sys.argv))
        print("FINISHED")
        return
    if "--timeweight" in sys.argv:  # Harry 18 Dec: good time carrying weight -> up in class, less weight, pace
        print(rules.time_weight_rule(h, horses))
        return
    if "--stiffcompare" in sys.argv:  # Harry 18 Dec: every stiff track around 2m5f, average winning times by going
        import json as _json
        from .courses import _clean
        from .factors import code as _code

        def secs(t):
            try:
                m_, s_ = str(t).split(":") if ":" in str(t) else ("0", str(t))
                return int(m_) * 60 + float(s_)
            except ValueError:
                return None
        agg = {}
        for day, raw in h.db.execute("SELECT day, raw FROM races"):
            rc_ = _json.loads(raw)
            crs = _clean(str(rc_.get("course") or ""))
            c = _code(str(rc_.get("type") or ""))
            if crs not in rules.EXETER_GROUP or c not in ("H", "C"):
                continue
            try:
                df = float(str(rc_.get("dist_f") or "").rstrip("f"))
            except ValueError:
                continue
            bands_ = ((15.5, 17.5, "about 2m"), (17.5, 20.5, "2m2f-2m4f"), (20.5, 22.5, "about 2m5f"),
                      (22.5, 25.5, "2m7f-3m"), (25.5, 40, "3m1f+"))
            bnd = next((lab for lo, hi, lab in bands_ if lo <= df < hi), None)
            if "--exact" in sys.argv:  # Harry 18 Dec: every exact trip (to the half furlong), not bands
                bnd = round(df * 2) / 2
            elif bnd is None or ("--alltrips" not in sys.argv and bnd != "about 2m5f"):
                continue
            w = next((r_ for r_ in rc_.get("runners", []) if str(r_.get("position")) == "1"), None)
            t = secs(w.get("time")) if w else None
            if not t:
                continue
            g = rules.going_group(rc_.get("going"))
            agg.setdefault((crs, c, g, bnd), []).append((t, df))
        print("STIFF TRACKS - average WINNING time by going (results on file: last ~12 months)"
              + (" · every exact trip, (Nx) = races" if "--exact" in sys.argv else
                 ". sec/f = seconds per furlong, so different exact trips compare fairly (lower = quicker)"))
        if "--exact" in sys.argv:
            def mf(f):
                m_, r_ = divmod(f, 8)
                whole, half = int(r_), (r_ % 1) >= 0.5
                if not whole and not half:
                    return f"{int(m_)}m"
                return f"{int(m_)}m" + (str(whole) if whole else "") + ("½" if half else "") + "f"
            for crs in sorted(rules.EXETER_GROUP):
                lines_ = []
                for c, lab in (("H", "hurdle"), ("C", "chase")):
                    for d in sorted({k[3] for k in agg if k[0] == crs and k[1] == c}):
                        parts = []
                        for g in ("good", "soft", "heavy"):
                            v = agg.get((crs, c, g, d))
                            if v:
                                at = sum(t for t, _ in v) / len(v)
                                parts.append(f"{g} {int(at // 60)}:{at % 60:05.2f} ({len(v)}x)")
                        lines_.append(f"    {lab:<6} {mf(d):<7} " + " | ".join(parts))
                print(f"  {crs.upper()}" + ("" if lines_ else "  - no races on file"))
                if lines_:
                    print("\n".join(lines_))
            return
        bl = ["about 2m", "2m2f-2m4f", "about 2m5f", "2m7f-3m", "3m1f+"] if "--alltrips" in sys.argv else ["about 2m5f"]
        for c, lab in (("H", "HURDLES"), ("C", "CHASES")):
            for bnd in bl:
                rows_ = []
                for crs in sorted(rules.EXETER_GROUP):
                    parts = []
                    for g in ("good", "soft", "heavy"):
                        v = agg.get((crs, c, g, bnd))
                        if v:
                            at = sum(t for t, _ in v) / len(v)
                            spf = sum(t / d for t, d in v) / len(v)
                            ad = sum(d for _, d in v) / len(v)
                            parts.append(f"{g} {len(v)}x {int(at // 60)}:{at % 60:05.2f} ({ad:.1f}f) {spf:.2f}")
                    if parts:
                        rows_.append(f"    {crs:<11} " + " | ".join(parts))
                if rows_:
                    print(f"  {lab} {bnd} (s/f at the end of each - lower = quicker)")
                    print("\n".join(rows_))
        return
    if "--avgtime" in sys.argv:  # Harry 18 Dec: average winning time at a course, code, trip (+/- 0.5f), by going
        import json as _json
        from .factors import code as _code

        def _arg(k):
            return next((a.split("=", 1)[1] for a in sys.argv if a.startswith(k + "=")), None)
        crs = (_arg("--course") or "Ascot").lower()
        want = (_arg("--code") or "H").upper()
        dist = float(_arg("--dist") or 21.66)

        def secs(t):
            try:
                m_, s_ = str(t).split(":") if ":" in str(t) else ("0", str(t))
                return int(m_) * 60 + float(s_)
            except ValueError:
                return None

        rows = []
        for day, raw in h.db.execute("SELECT day, raw FROM races"):
            rc_ = _json.loads(raw)
            if crs not in str(rc_.get("course") or "").lower() or _code(str(rc_.get("type") or "")) != want:
                continue
            try:
                df = float(str(rc_.get("dist_f") or "").rstrip("f"))
            except ValueError:
                continue
            if abs(df - dist) > 0.5:
                continue
            w = next((r_ for r_ in rc_.get("runners", []) if str(r_.get("position")) == "1"), None)
            t = secs(w.get("time")) if w else None
            if t:
                cm = re.search(r"(\d)", str(rc_.get("race_class") or rc_.get("class") or ""))
                rows.append((day, str(rc_.get("going") or ""), df, t, w.get("horse"), rc_.get("race_name"),
                             int(cm.group(1)) if cm else 0))
        print(f"{crs.title()} {want} races within 0.5f of {dist}f - winning times (results on file: last ~12 months)")
        for r_ in sorted(rows):
            print(f"  {r_[0]}  {r_[1]:<16} {r_[2]:>5.1f}f  C{r_[6] or '?'}  {int(r_[3] // 60)}:{r_[3] % 60:05.2f}"
                  f"  {r_[4]} · {r_[5]}")
        by = {}
        byc = {}
        for r_ in rows:
            g = r_[1].split(",")[0].strip().lower()
            by.setdefault(g, []).append(r_[3])
            byc.setdefault((g, r_[6]), []).append(r_[3])
        for g, ts in sorted(by.items()):
            a = sum(ts) / len(ts)
            print(f"  AVERAGE {g:<16} {len(ts)} races  {int(a // 60)}:{a % 60:05.2f}")
        for (g, c), ts in sorted(byc.items()):
            a = sum(ts) / len(ts)
            print(f"    by class: {g:<14} Class {c or '?'}  {len(ts)} races  {int(a // 60)}:{a % 60:05.2f}")
        return
    if "--ownodds" in sys.argv:  # Harry 21 Dec: new model step 2 - our own odds, one model per track shape
        from . import racemodel
        sh_ = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--shape=")), None)
        print(racemodel.run(str(base / "features.sqlite"), only=sh_))
        return
    if "--features" in sys.argv:  # Harry 21 Dec: new model step 1 - the factor table (features.sqlite)
        from . import featuretable
        fp = str(base / "features.sqlite")
        if "--summary" not in sys.argv:
            res = featuretable.build(h.db, fp, horses)
            print(f"built {res['rows']} rows from {res['races']} jumps races in {res['secs']:.0f}s -> {res['path']}")
        print(featuretable.summary(fp))
        return
    if "--ruleclose" in sys.argv:  # Harry 22 Dec: Rule A + close to the bookies' price
        from . import oddshist
        print(oddshist.rule_close_test(h, horses))
        return
    if "--oneclose" in sys.argv:  # Harry 22 Dec: the one outsider close to the bookies' price
        from . import oddshist
        print(oddshist.oneclose_test(h, horses, five="--near5" in sys.argv))
        return
    if "--avggap" in sys.argv:  # Harry 22 Dec: average bookie price v exchange, big differences
        from . import oddshist
        print(oddshist.avggap_test(h, horses))
        return
    if "--exbook" in sys.argv:  # Harry 21 Dec: held-up horses the exchange isn't offering high
        from . import oddshist
        print(oddshist.exbook_test(h, horses))
        return
    if "--life" in sys.argv:  # Harry 21 Dec: first sign of life (Just Forty)
        print(rules.sign_of_life_test(h, horses, fitness="--fitness" in sys.argv, anysp="--anysp" in sys.argv))
        return
    if "--intent" in sys.argv:  # Harry 21 Dec: trainer intent 1 - the plot
        print(rules.plot_test(h, horses))
        return
    if "--loneride" in sys.argv:  # Harry 21 Dec: no form + jockey's only ride of the day
        print(rules.lone_ride_test(h, horses))
        return
    if "--midfield" in sys.argv:  # Harry 21 Dec: midfield runners at one track shape (default sharp-undulating)
        dt_ = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--shape=")), "sharp-undulating")
        print(rules.midfield_test(h, horses, dt_))
        return
    if "--firsthcap" in sys.argv:  # Harry 22 Dec: first handicap after three quiet runs
        api_ = None
        if "--now" in sys.argv:  # price just this rule's horses at the proper 10am price, without the full download
            from .pace import RacingApi
            api_ = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
        print(rules.first_handicap_test(h, horses, api=api_))
        return
    if "--quietmoney" in sys.argv:  # Harry 22 Dec: Rule A steamers with hardly any obvious points
        from . import obvious
        print(obvious.steamer_test(h, horses))
        return
    if "--obvious" in sys.argv:  # Harry 22 Dec: do horses with lots of obvious signs go off too short?
        from . import obvious
        print(obvious.test(h, horses))
        return
    if "--raider" in sys.argv:  # Harry 22 Dec: the trainer's one runner, at a track it hardly uses
        print(rules.raider_test(h, horses))
        return
    if "--untried" in sys.argv:  # Harry 22 Dec: bred for ground / a trip it has never tried, 10am price
        print(rules.bred_untried_test(h, horses))
        return
    if "--latesire" in sys.argv:  # Harry 21 Dec: poor handicap runs, 5-7yo, late-developing sire
        print(rules.late_sire_test(h, horses))
        return
    if "--badquick" in sys.argv:  # Harry 21 Dec: bad last 3, but 2 of the 3 good on the clock
        print(rules.bad_but_quick_test(h, horses, hcap="--hcaponly" in sys.argv))
        return
    if "--provenbad" in sys.argv:  # Harry 21 Dec: two bad runs but proven in the last year + conditions check
        print(rules.proven_bad_test(h, horses))
        return
    if "--twobad" in sys.argv:  # Harry 21 Dec: two bad runs at bigger prices, hidden excuses, CLV
        print(rules.two_bad_test(h, horses, pace="--bypace" in sys.argv))
        return
    if "--georges" in sys.argv:  # Harry 20 Dec: top 3 in the betting, bad last run, not smashed
        print(rules.georges_test(h, horses))
        return
    if "--blinddnf" in sys.argv:  # Harry 20 Dec: blind 2024 check, DNF in last 2 + pace suits
        print(rules.blind_dnf_test(h, horses))
        return
    if "--hiddenform" in sys.argv:  # Harry 20 Dec: looks out of form, but the pace was against it
        print(rules.hidden_form_test(h, horses, examples="--examples" in sys.argv, split="--split" in sys.argv,
                                       profile="--profile" in sys.argv))
        return
    if "--pacebase" in sys.argv:  # Harry 20 Dec: pace of every race first, then test ideas inside it
        tr = next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--where=")), "")
        sp = next((int(x.split("=", 1)[1]) for x in sys.argv if x.startswith("--scen=")), 1)
        print(rules.pace_base(h, horses, [t.strip() for t in tr.split(",") if t.strip()], sp))
        return
    if "--classrise" in sys.argv:  # Harry 20 Dec: up in class, last (lower-class) time already good for today's class
        print(rules.class_rise_test(h, horses, final="--final" in sys.argv, pace="--bypace" in sys.argv))
        return
    if "--checklist" in sys.argv:  # Harry 20 Dec: the Fakenham race-reading, automated (--final opens 2026)
        print(rules.checklist_test(h, horses, final="--final" in sys.argv))
        return
    if "--lto" in sys.argv:  # Harry 20 Dec: are last-time-out winners overbet?
        print(rules.lto_test(h, horses))
        return
    if "--avgtimes" in sys.argv:  # Harry 20 Dec: average winning time by type / trip / going at one course
        crs_ = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), "fakenham")
        print(rules.course_times(h.db, crs_, similar="--similar" in sys.argv))
        return
    if "--careertimes" in sys.argv:  # Harry 19 Dec: do the stored horse careers (2014+) carry finishing times?
        from . import careers
        print(careers.time_coverage(h.db))
        return
    if "--timecheck" in sys.argv:  # Harry 18 Dec: are raw race times in our stored results? coverage + a sample
        import collections
        import json as _json
        c = collections.defaultdict(lambda: [0, 0, 0])
        sample = None
        for day, raw in h.db.execute("SELECT day, raw FROM races WHERE day >= '2024-01-01'"):
            rc_ = _json.loads(raw)
            k = c[day[:4]]
            k[0] += 1
            rs = rc_.get("runners", [])
            k[1] += any(str(r_.get("time") or "").strip() not in ("", "-") for r_ in rs)
            k[2] += bool(str(rc_.get("winning_time_detail") or rc_.get("time") or "").strip())
            if sample is None and rs and str(rs[0].get("time") or "").strip():
                sample = (rc_.get("course"), day, rc_.get("dist_f") or rc_.get("dist"), rc_.get("going"),
                          [(r_.get("horse"), r_.get("position"), r_.get("time"), r_.get("btn")) for r_ in rs[:4]],
                          sorted(k_ for k_ in rc_ if "time" in k_))
        for y in sorted(c):
            n_, t_, w_ = c[y]
            print(f"{y}  {n_:6d} races  runner times {t_ / n_:4.0%}  race-level time {w_ / n_:4.0%}")
        print("sample:", sample)
        return
    if "--tsrcheck" in sys.argv:  # Harry 17 Dec: is Topspeed (tsr) in our stored results? share filled per month
        import collections
        import json as _json
        c = collections.defaultdict(lambda: [0, 0, 0])
        for day, raw in h.db.execute("SELECT day, raw FROM races WHERE day >= '2024-01-01'"):
            for r_ in _json.loads(raw).get("runners", []):
                k = c[day[:7]]
                k[0] += 1
                k[1] += str(r_.get("tsr") or "").strip() not in ("", "-")
                k[2] += str(r_.get("rpr") or "").strip() not in ("", "-")
        for m in sorted(c):
            n_, t_, p_ = c[m]
            print(f"{m}  {n_:6d} runners  tsr {t_ / n_:4.0%}  rpr {p_ / n_:4.0%}")
        return
    if "--hotg3" in sys.argv:  # Harry 17 Dec: hot form, Grade 3 hurdles at stiff tracks
        print(rules.hot_g3(h, horses))
        return
    if "--chsuits" in sys.argv:  # Harry 17 Dec: chase debut + suits chasing at the trip, 7 stiff test tracks
        print(rules.chase_debut_suits(h, horses, by_hurdles="--byhurdles" in sys.argv))
        return
    if "--chdebut" in sys.argv:  # Harry 17 Dec: first time over fences, non-stiff tracks
        print(rules.chase_debut(h, horses, holdout="--holdout" in sys.argv))
        return
    if "--nchase" in sys.argv:  # Harry 17 Dec: novice chases at stiff tracks, quick switch + pedigree
        tr = rules.NCH_HOLDOUT if "--holdout" in sys.argv else rules.NCH_TEST
        print(rules.novice_chase_switch(h, horses, tracks=tuple(sorted(tr)), all_years="--allyears" in sys.argv))
        return
    if "--flattimes" in sys.argv:  # Harry 19 Dec: the rule I idea on the Flat
        print(rules.flat_time_test(h, horses))
        return
    if "--missed" in sys.argv:  # Harry 25 Dec: do the bookies miss pace set-ups or strong-pace times the night before?
        from . import missed, steam as _st16
        print(f"*** {'2026 ONLY - the locked year' if _st16.FINAL else 'DEVELOPMENT on 2025 - 2026 is locked away'} ***")
        print(missed.run(h, base, "--nonhcap" in sys.argv))
        return
    if "--timebest" in sys.argv:  # Harry 19 Dec: does the best time figure in the race beat the market?
        print(rules.time_best_test(h, horses, combo="--combo" in sys.argv, pace="--bypace" in sys.argv,
                                    quality="--quality" in sys.argv,
                                    longrun="--longrun" in sys.argv, filters="--filters" in sys.argv,
                                    final="--final" in sys.argv, heldup="--heldup" in sys.argv,
                                    strongrun="--strongrun" in sys.argv,
                                    midshape=(next((x.split("=", 1)[1] for x in sys.argv if x.startswith("--shape=")),
                                                   "sharp-undulating") if "--midtime" in sys.argv else "")))
        return
    if "--pacetest" in sys.argv:  # Harry 19 Dec: does the predicted pace of a race change who wins (vs the market)?
        print(rules.pace_test(h, horses, loose="--loose" in sys.argv, refine="--refine" in sys.argv,
                               similar="--simrun" in sys.argv, shorter="--wonshorter" in sys.argv,
                               strong="--strong" in sys.argv, baseline="--baseline" in sys.argv,
                               longrun="--longrun" in sys.argv))
        return
    if "--flatbred" in sys.argv:  # Harry 17 Dec: flat-bred horses in novice hurdles (sharp tracks by default)
        tr = (rules.SHARP_HOLDOUT if "--holdout" in sys.argv else
              rules.EXETER_GROUP if "--stiff10" in sys.argv else rules.SHARP_TEST)
        print(rules.flat_bred(h, horses, tracks=tuple(sorted(tr))))
        return
    if "--bestped" in sys.argv:
        if "--sharp" in sys.argv:
            tracks = tuple(sorted(rules.SHARP_HOLDOUT if "--holdout" in sys.argv else rules.SHARP_TEST))
        elif "--gallop" in sys.argv:
            tracks = tuple(sorted(rules.GALLOP_HOLDOUT if "--holdout" in sys.argv else rules.GALLOP_TEST))
        else:
            tracks = tuple(sorted(rules.HOLDOUT)) if "--holdout" in sys.argv else (tuple(sorted(rules.SWING_TEST)) if "--blind5" in sys.argv else ("Exeter", "Chepstow"))
        if "--stiff10" in sys.argv:  # Harry: split of the stiff-track result (all 10 - already used, not blind)
            tracks = tuple(sorted(rules.EXETER_GROUP))
        print(rules.best_pedigree_race(h, horses, tracks=tracks, swing="--swing" in sys.argv,
                                       novices="--novonly" in sys.argv, hurdles_only="--hurdles" in sys.argv))
        return
    if "--blind" in sys.argv:
        print(rules.blind_test(h, horses, irish="--irish" in sys.argv))
        return
    if "--proven" in sys.argv:
        print(rules.track_proven_novices(h, horses))
        return
    if "--novices" in sys.argv:
        print(rules.novice_profiles(h, horses))
        return
    if "--pedigree" in sys.argv:
        tr = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), "")
        print(rules.run8(h, horses, clean="--clean" in sys.argv,
                         tracks={t.strip() for t in tr.split(",") if t.strip()} or None))
        return
    print(rules.run_locked(h, horses, int(since.replace("-", "")) if since else None) if "--locked" in sys.argv else
          rules.run7(h, horses) if "--seven" in sys.argv else
          rules.run6(h, horses) if "--six" in sys.argv else
          rules.run5(h, horses) if "--five" in sys.argv else
          rules.run4(h, horses) if "--four" in sys.argv else
          rules.run3(h, horses) if "--three" in sys.argv else
          rules.run2(h, horses) if "--two" in sys.argv else rules.run(h, horses))


def cmd_flr(cfg: Config) -> None:
    """Harry's form-line rating (the chain through rivals), tested on Class 4/5 handicap hurdles at BSP."""
    import json
    import zlib

    from . import flr
    from .bftest import _norm
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    horses = {}
    for _d, rc in h.races():
        for rn in rc.get("runners") or []:
            if rn.get("horse_id") and rn.get("horse"):
                horses[rn["horse_id"]] = _norm(rn["horse"])
    try:
        for (raw,) in h.db.execute("SELECT raw FROM cards"):
            for rn in json.loads(zlib.decompress(raw)).get("runners") or []:
                if rn.get("horse_id") and rn.get("horse"):
                    horses.setdefault(rn["horse_id"], _norm(rn["horse"]))
    except Exception:  # noqa: BLE001
        pass
    at = int(next((a.split("=")[1] for a in sys.argv if a.startswith("--at=")), "30"))  # Harry: 20-30 min out
    scope = "hh" if "--all" in sys.argv else "c45"  # --all: every GB/IRE handicap hurdle (+ the independent check)
    print(flr.run(h, horses, at=at or None, scope=scope))


def cmd_bftest(cfg: Config) -> None:
    """The clean Betfair backtest: each method separately, every handicap runner 2024-26, Betfair prices."""
    import json
    import zlib

    from . import bftest
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    horses = {}
    for _d, rc in h.races():
        for rn in rc.get("runners") or []:
            if rn.get("horse_id") and rn.get("horse"):
                horses[rn["horse_id"]] = bftest._norm(rn["horse"])
    try:
        for (raw,) in h.db.execute("SELECT raw FROM cards"):
            for rn in json.loads(zlib.decompress(raw)).get("runners") or []:
                if rn.get("horse_id") and rn.get("horse"):
                    horses.setdefault(rn["horse_id"], bftest._norm(rn["horse"]))
    except Exception:  # noqa: BLE001
        pass
    try:
        text = bftest.run(h, horses)
    except Exception:  # noqa: BLE001
        log.exception("bftest")
        raise
    print(text)


def cmd_novicechase(cfg: Config) -> None:
    """Harry's novice chase checklist as plain rules, every novice chase since 2016, at SP and BSP."""
    from . import novicechase
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    import json
    import zlib
    names, horses = {}, {}
    for _d, rc in h.races():
        for rn in rc.get("runners") or []:
            if rn.get("trainer_id") and rn.get("trainer"):
                names[rn["trainer_id"]] = rn["trainer"]
            if rn.get("horse_id") and rn.get("horse"):
                horses[rn["horse_id"]] = novicechase._norm(rn["horse"])
    try:  # stored Pro racecards: names for every carded horse (our career runs carry only the horse id)
        for (raw,) in h.db.execute("SELECT raw FROM cards"):
            for rn in json.loads(zlib.decompress(raw)).get("runners") or []:
                if rn.get("horse_id") and rn.get("horse"):
                    horses.setdefault(rn["horse_id"], novicechase._norm(rn["horse"]))
                if rn.get("trainer_id") and rn.get("trainer"):
                    names.setdefault(rn["trainer_id"], rn["trainer"])
    except Exception:  # noqa: BLE001 - no cards table
        pass
    if "--debug" in sys.argv:  # why the Betfair files don't match: compare names on a few novice chase days
        bf = novicechase.betfair_map(h.db)
        days = sorted({d for d, _n in bf})
        print(f"bfsp: {len(bf)} runners, {len(days)} days {days[:1]}..{days[-1:]} · horse names known: {len(horses)}")
        rows = h.db.execute("SELECT ra.date, r.horse_id, r.horse FROM runs r JOIN races2 ra USING(race_id)"
                            " WHERE ra.type LIKE '%chase%' AND ra.date >= '2025-01-01' LIMIT 8").fetchall()
        for d, hid, hn in rows:
            nm = horses.get(hid, "")
            on_day = [n for (dd, n) in bf if dd == d][:4]
            print(f"  {d!r} id={hid} runs.horse={hn!r} name={nm!r} matched={(d, nm) in bf} · bfsp that day: {on_day}")
        return
    print(novicechase.report(h.db, names, horses))


def cmd_bfsp(cfg: Config) -> None:
    """Betfair's free daily price files (BSP, morning price, in-play min/max) + the front-runner trade test.
    --probe = fetch one day and show the columns · --download [--from=YYYY-MM-DD] (resumable) · default: the report."""
    from datetime import date as _d, timedelta as _td

    from . import bfsp
    from .history import History
    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    if "--probe" in sys.argv:
        import requests
        d = _d.today() - _td(days=2)
        r = requests.get(bfsp.URL.format(region="uk", d=d.strftime("%d%m%Y")), timeout=30)
        print(r.status_code, r.headers.get("content-type"), len(r.text), "bytes")
        print("\n".join(r.text.splitlines()[:4]))
        rows = bfsp.parse(r.text, "uk", d.isoformat())
        print(f"parsed {len(rows)} runners · with IPMIN: {sum(1 for x in rows if x[15])}")
        return
    if "--download" in sys.argv:
        start = _d.fromisoformat(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--from=")), "2023-01-01"))
        n = bfsp.download(h.db, start, _d.today() - _td(days=1))
        print(f"done: {n} runners")
        return
    print(bfsp.report(h.db))


def cmd_weatherdl(cfg: Config) -> None:
    """Rain at every GB/IRE course from Open-Meteo (free): actual 2016 -> and the day-before forecast 2024 ->."""
    from datetime import date as _d, timedelta as _td

    from . import weather
    from .history import History

    base = Path(cfg.db_path).resolve().parent
    start = _d.fromisoformat(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2016-01-01"))
    t = time.time()
    n = weather.download(History(str(base / "history.sqlite")), start, _d.today() - _td(days=1))
    print(f"weather: {n} course-days stored in {time.time() - t:.0f}s")


def cmd_valuefit(cfg: Config) -> None:
    """Fit + save the model behind the daily value list (weekly cron; ~8 min)."""
    from . import valuetest
    from .history import History
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    if "--flat" in sys.argv:
        from .valuesflat import MODEL_FILE as FLAT_FILE
        msg = valuetest.fit_live(History(str(base / "history.sqlite")), str(base / FLAT_FILE), codes="F")
    else:
        msg = valuetest.fit_live(History(str(base / "history.sqlite")), str(base / valuetest.MODEL_FILE))
    print(msg)
    Notifier(cfg.telegram_token, cfg.telegram_chat_id).send("💷 " + msg)


def cmd_unders(cfg: Config) -> None:
    """Do unders beat the market? Free football-data.co.uk history, ~20 leagues, 2015/16 on."""
    from . import unders

    t = time.time()
    rows = unders.load()
    print(unders.report(rows))
    print(f"({time.time() - t:.0f}s)")


def cmd_card(cfg: Config) -> None:
    """Today's NH races priced: our odds vs Betfair."""
    from .history import History
    from .pace import RacingApi
    from .tissue import price_card

    base = Path(cfg.db_path).resolve().parent
    n = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--next=")), None)
    print(price_card(History(str(base / "history.sqlite")), RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp"),
                     _bf(cfg), str(base / "tissue.json"), cfg.race_countries, only_next=n))


def cmd_histreport(cfg: Config) -> None:
    """Backtest running-style angles against BSP on the downloaded history."""
    from .history import History, report

    base = Path(cfg.db_path).resolve().parent
    from .history import edge_finder

    h = History(str(base / "history.sqlite"))
    if "--bumpers" in sys.argv:
        from .history import pedigree_report

        text = pedigree_report(h)
    elif "--bias" in sys.argv:
        from .history import intraday_bias_test

        text = intraday_bias_test(h)
    elif "--factors" in sys.argv:
        from .factors import factor_test

        cls = next((f"Class {a.split('=')[1]}" for a in sys.argv if a.startswith("--class=")), None)
        era = ("2016-01-01", "2023-12-31") if "--old" in sys.argv else None
        text = factor_test(h, older="2023-07-01" if "--older" in sys.argv else None,
                           codes="F" if "--flat" in sys.argv else "HCB", only_class=cls,
                           min_n=60 if cls else 150, era=era)
    elif "--tissue" in sys.argv:
        from .tissue import fit

        text = fit(h, str(base / "tissue.json"))
    elif "--model" in sys.argv:
        from .factors import model_test

        text = model_test(h)
    elif "--diag" in sys.argv:
        from .factors import diag

        text = diag(h)
    elif "--fences" in sys.argv:
        from .fences import fence_report

        text = fence_report(h, kind="hurdle" if "--hurdles" in sys.argv else "chase")
    elif "--pedmodel" in sys.argv:
        from .history import pedigree_model_test, picks_report

        text = pedigree_model_test(h) + "\n\n" + picks_report(h)
    else:
        text = edge_finder(h) if "--edges" in sys.argv else report(h)
    (base / "backtest.txt").write_text(text)
    print(text)


def cmd_bumpers(cfg: Config) -> None:
    """Today's UK/IRE bumpers rated on pedigree (logged for the forward test)."""
    from .history import History, bumpers_text, log_picks, todays_bumpers
    from .pace import RacingApi

    base = Path(cfg.db_path).resolve().parent
    h = History(str(base / "history.sqlite"))
    api = RacingApi(cfg.racingapi_user, cfg.racingapi_pass, "/tmp")
    b = todays_bumpers(h, api)
    print(f"{len(b)} bumpers today, logged {log_picks(h, b)} runners")
    print(bumpers_text(b, min_score=0))


def cmd_fbdl(cfg: Config) -> None:
    """football-data.co.uk history (2012/13 on, ~22 leagues) into football.sqlite. Re-run any time:
    finished seasons are skipped, the last two refresh. --refresh = re-download everything."""
    from . import football

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    print(football.download(str(base / "football.sqlite"), refresh="--refresh" in sys.argv))
    print(f"({time.time() - t:.0f}s)")


def cmd_fbedge(cfg: Config) -> None:
    """Test football angles by CLV vs Pinnacle close. --only=luck,rest,... to run some sections."""
    from . import football

    base = Path(cfg.db_path).resolve().parent
    only = next((set(a.split("=")[1].split(",")) for a in sys.argv if a.startswith("--only=")), None)
    t = time.time()
    print(football.analyse(str(base / "football.sqlite"), only))
    print(f"({time.time() - t:.0f}s)")


def cmd_dcmodel(cfg: Config) -> None:
    """Dixon-Coles goals model on football.sqlite (run fbdl first): walk-forward backtest vs Pinnacle,
    by league / market / season. Full report to stdout, summary to Telegram. --quiet = no Telegram."""
    from . import dixoncoles
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    out = dixoncoles.backtest(str(base / "football.sqlite"))
    print(out["full"])
    took = f"({time.time() - t:.0f}s)"
    print(took)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(out["summary"] + "\n" + took):
            note.send(part)


def cmd_ownmodel(cfg: Config) -> None:
    """Own football model: goals + shots-on-target + shots ratings blended (and + Pinnacle opener), walk-forward
    on football.sqlite. Full report to stdout, summary to Telegram (--quiet = no Telegram)."""
    from . import dixoncoles, ownmodel
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    out = ownmodel.run(str(base / "football.sqlite"))
    print(out["full"])
    took = f"({time.time() - t:.0f}s)"
    print(took)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(out["summary"] + "\n" + took):
            note.send(part)


def cmd_cornerprobe(cfg: Config) -> None:
    """Read-only: which corner markets Betfair has (live, next 3 days) and in the free historic Soccer files.
    --date=YYYY-MM-01 picks the historic month (default last month). Also sent to Telegram."""
    from datetime import date as _d

    from . import cornerprobe, dixoncoles
    from .notify import Notifier

    bf = _bf(cfg)
    parts = []
    for name, fn in (("live", lambda: cornerprobe.live_probe(bf)),
                     ("historic", lambda: cornerprobe.hist_probe(
                         bf, _d.fromisoformat(a.split("=")[1]) if (a := next((x for x in sys.argv
                                                                             if x.startswith("--date=")), None)) else None))):
        try:
            parts.append(fn())
        except Exception as e:  # noqa: BLE001
            parts.append(f"{name} probe failed: {str(e)[:200]}")
    text = "\n".join(parts)
    print(text)
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    for chunk in dixoncoles.chunks(text):
        note.send(chunk)


def cmd_gapmodel(cfg: Config) -> None:
    """Wheatcroft (2020) GAP ratings replication on football.sqlite: O/U 2.5 value bets vs best / average / Bet365 /
    Pinnacle prices, shuffle test, CLV. Full report to stdout, summary to Telegram (--quiet = no Telegram)."""
    from . import dixoncoles, gapmodel
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    out = gapmodel.run(str(base / "football.sqlite"), top5="--top5" in sys.argv)
    print(out["full"])
    took = f"({time.time() - t:.0f}s)"
    print(took)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(out["summary"] + "\n" + took):
            note.send(part)


def cmd_motivation(cfg: Config) -> None:
    """End-of-season motivation scan on football.sqlite (dead v fighting teams etc.) vs Pinnacle CLV / ROI.
    Printed and sent to Telegram (--quiet = no Telegram). Light - fine alongside downloads."""
    from . import dixoncoles, motivation
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    text = motivation.run(str(base / "football.sqlite")) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_atrprobe(cfg: Config) -> None:
    """Harry 19 Dec: where do At The Races keep the sectional times? (--day=YYYY-MM-DD, or --url=race result page)"""
    from datetime import date as _d, timedelta as _td
    from . import atrsect
    day = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--day=")), (_d.today() - _td(days=4)).isoformat())
    url = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--url=")), None)
    crs = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--course=")), "Uttoxeter")
    if "--rtvapi" in sys.argv:  # call Racing TV's own data paths: results list, one race, its fields
        print(atrsect.probe_rtv_api(day, crs))
        return
    if "--rtvjs" in sys.argv:  # Racing TV is an app shell: which API paths does its JavaScript call?
        print(atrsect.probe_rtv_js(day))
        return
    if "--rtv" in sys.argv:  # Harry 19 Dec: ATR blocks servers - try Racing TV
        print(atrsect.probe_rtv(day, crs))
        return
    print(atrsect.probe(day, url, crs))


def cmd_usshotsdl(cfg: Config) -> None:
    """Harry 19 Dec: Understat shots + player-by-match (shots, shots on target, minutes) into football.sqlite.
    --league=EPL (default) --from=2014. Resumable. --check = coverage only, no download."""
    from . import usshots
    from .football import connect

    base = Path(cfg.db_path).resolve().parent
    lg = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--league=")), "EPL")
    if "--check" in sys.argv:
        print(usshots.coverage(connect(str(base / "football.sqlite")), lg))
        return
    if "--probe" in sys.argv:
        print(usshots.probe())
        return
    first = int(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--from=")), "2014"))
    t = time.time()
    print(usshots.download(str(base / "football.sqlite"), lg, first))
    print(f"({time.time() - t:.0f}s)")


def cmd_styleclash(cfg: Config) -> None:
    """Harry 19 Dec - bet builder Test 1: does the style clash predict team shots / SOT / fouls (blind seasons)?
    --div=E0 (default) · --match="Liverpool,Tottenham" = predicted numbers for one upcoming match."""
    from . import styleclash
    from .football import connect

    base = Path(cfg.db_path).resolve().parent
    db = connect(str(base / "football.sqlite"))
    div = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--div=")), "E0")
    mt = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--match=")), "")
    if mt:
        h_, a_ = [x.strip() for x in mt.split(",", 1)]
        if "--similar" in sys.argv:  # Harry 19 Dec: past matches that looked like this one - what happened
            od = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--hda=")), "")
            print(styleclash.similar_report(db, h_, a_, div, odds=od))
            return
        print(styleclash.preview(db, h_, a_, div))
        return
    if "--links" in sys.argv:  # Harry 19 Dec - Test A: are bet builder legs linked (fav wins + shots / SOT / fouls)?
        print(styleclash.links_report(db, div))
        return
    print(styleclash.report(db, div))


def cmd_xgdl(cfg: Config) -> None:
    """Understat xG + pressing (top 5 leagues, 2014/15 on) into football.sqlite, linked to fbdl matches."""
    from . import xg

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    print(xg.download(str(base / "football.sqlite")))
    print(f"({time.time() - t:.0f}s)")


def cmd_statsprobe(cfg: Config) -> None:
    """TheStatsAPI: ~10 requests to show quota, which leagues have xG and how far back (STATSAPI_KEY in .env)."""
    from . import statsapi

    c = statsapi.Client()
    print(statsapi.odds_probe(c) if "--odds" in sys.argv else statsapi.probe(c))


def cmd_formscan(cfg: Config) -> None:
    """Bad results but played fine? Losing streaks / points below market expectation / tough fixture runs vs
    shots on target, backed next game. Excess CLV vs same-price bets. Printed + Telegram (--quiet = no Telegram)."""
    from . import dixoncoles, formscan
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    comm = next((float(a.split("=")[1]) for a in sys.argv if a.startswith("--comm=")), None)
    if comm is not None:
        formscan.COMM = comm
    fn = (formscan.grid if "--grid" in sys.argv else formscan.fadegrid if "--fadegrid" in sys.argv
          else formscan.run)
    text = fn(str(base / "football.sqlite")) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_bffbdl(cfg: Config) -> None:
    """Betfair BASIC historic football MATCH_ODDS (free) for our 22 leagues' countries -> football.sqlite, then link
    to football-data matches. Resumable. --from=YYYY-MM-DD (default 2016-01-01). --link = only re-run the linking."""
    from datetime import date as _d, timedelta as _td

    from . import bffb
    from .football import connect

    base = Path(cfg.db_path).resolve().parent
    db = connect(str(base / "football.sqlite"))
    t = time.time()
    if "--link" not in sys.argv:
        start = _d.fromisoformat(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2016-01-01"))
        from collections import Counter as _C
        errors = _C()
        n = bffb.download(db, _bf(cfg), start, _d.today() - _td(days=1), errors)
        print(f"processed {n} market files in {time.time() - t:.0f}s;",
              db.execute("SELECT COUNT(*) FROM bf_mo").fetchone()[0], "markets stored")
        if errors:
            print("ERRORS (count · message):")
            for msg, c in errors.most_common(8):
                print(f"  {c} · {msg}")
        months = db.execute("SELECT substr(day,1,7), COUNT(*) FROM bf_mo GROUP BY 1 ORDER BY 1").fetchall()
        print("markets per month: " + " ".join(f"{m[2:]}:{c}" for m, c in months))
    print(bffb.link(db))


def cmd_anglelab(cfg: Config) -> None:
    """Every football lead (motivation, fade lucky winners, points-short + combos) through one ROI-first test at
    day-before prices with random-bet p-values. Printed + Telegram (--quiet = no Telegram)."""
    from . import anglelab, dixoncoles
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    text = anglelab.run(str(base / "football.sqlite")) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_venuesdl(cfg: Config) -> None:
    """Club locations from Wikidata (free) for every football-data team -> team_geo, for travel-distance angles."""
    from . import venues
    from .football import connect

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    print(venues.download(connect(str(base / "football.sqlite"))))
    print(f"({time.time() - t:.0f}s)")


def cmd_inplayscan(cfg: Config) -> None:
    """In-play: does the Betfair market overreact when the underdog scores first? Uses bf_ip (bffbdl).
    Printed + Telegram (--quiet = no Telegram). --comm=0.02 default."""
    from . import dixoncoles, inplay
    from .football import connect
    from .notify import Notifier

    comm = next((float(a.split("=")[1]) for a in sys.argv if a.startswith("--comm=")), None)
    if comm is not None:
        inplay.COMM = comm
    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    db = connect(str(base / "football.sqlite"))
    for a in sys.argv:  # --det=up,down,eq,window  (from --tune)
        if a.startswith("--det="):
            u, d_, e, w = a.split("=")[1].split(",")
            inplay.DET.update(up=float(u), down=float(d_), eq_down=float(e), win=int(w))
    fn = inplay.tune if "--tune" in sys.argv else inplay.run
    text = fn(db) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def _tennis_snapshot(base: Path) -> str:
    """Copy tennis.sqlite -> tennis_copy.sqlite (safe while bftennisdl writes) and link the Betfair markets so far."""
    import sqlite3 as _sq

    from . import bftennis, tennis
    cp = str(base / "tennis_copy.sqlite")
    src, dst = _sq.connect(str(base / "tennis.sqlite"), timeout=300), _sq.connect(cp)
    src.backup(dst)
    src.close()
    dst.close()
    print(bftennis.link(tennis.connect(cp)))
    return cp


def cmd_tennisdl(cfg: Config) -> None:
    """Tennis: ATP/WTA match stats (Sackmann archive mirror) + tennis-data.co.uk odds -> tennis.sqlite.
    --copy = snapshot first (+ link Betfair so far) and download into tennis_copy.sqlite (while bftennisdl runs)."""
    from . import tennis

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    path = _tennis_snapshot(base) if "--copy" in sys.argv else str(base / "tennis.sqlite")
    print(tennis.download(path))
    print(f"({time.time() - t:.0f}s)")


def cmd_tennisscan(cfg: Config) -> None:
    """Tennis unlucky losers / lucky winners / wrong-surface slumps, ROI-first. Printed + Telegram (--quiet).
    --copy = run on a snapshot (safe while bftennisdl downloads); --copy --link also links the Betfair markets so far.
    --grid = robustness of 'won more games but lost' + fading players who lost 2+ tiebreaks (by year too)."""
    from . import dixoncoles, tennis
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    path = str(base / "tennis.sqlite")
    if "--copy" in sys.argv:  # snapshot first, so a running bftennisdl isn't blocked by the scan's reads
        import sqlite3 as _sq
        cp = str(base / "tennis_copy.sqlite")
        src, dst = _sq.connect(path, timeout=300), _sq.connect(cp)
        src.backup(dst)
        src.close()
        dst.close()
        path = cp
        if "--link" in sys.argv:  # Betfair markets downloaded so far -> link them in the copy
            from . import bftennis
            print(bftennis.link(tennis.connect(cp)))
    text = tennis.run(path, grid="--grid" in sys.argv) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_bftennisdl(cfg: Config) -> None:
    """Betfair BASIC historic tennis MATCH_ODDS (free) -> tennis.sqlite, then link to the tennis-data matches.
    Resumable. --from=YYYY-MM-DD (default 2016-01-01). --link = only re-run the linking. --inplay = also keep the
    per-minute in-play price path (tbf_ip). --type=COMBINED_TOTAL,HANDICAP = other market types kept whole (tbf_mkt);
    --show=TYPE prints a few stored ones."""
    from collections import Counter as _C
    from datetime import date as _d, timedelta as _td

    from . import bftennis, tennis

    base = Path(cfg.db_path).resolve().parent
    db = tennis.connect(str(base / "tennis.sqlite"))
    t = time.time()
    if "--probe" in sys.argv:  # why recent months have so few files: country filter, one day, three ways
        bf = _bf(cfg)
        for d in (_d(2026, 11, 12), _d(2019, 6, 12)):
            print(bftennis.probe_countries(bf, d))
        return
    if "--markets" in sys.argv:  # which tennis market types the free files hold (last full month + a 2019 month)
        bf = _bf(cfg)
        today = _d.today()
        last = _d(today.year, today.month, 1) - _td(days=1)
        for a, b in ((_d(last.year, last.month, 1), last), (_d(2019, 6, 1), _d(2019, 6, 30))):
            print(bftennis.market_types(bf, a, b))
        return
    show = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--show=")), None)
    if show:  # how a stored market type is laid out (lines / runners / prices)
        print(bftennis.show(db, show))
        return
    types = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--type=")), None)
    if types:  # other market types, kept whole: --type=COMBINED_TOTAL,HANDICAP
        bf = _bf(cfg)
        start = _d.fromisoformat(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2016-01-01"))
        for mt in types.split(","):
            errors = _C()
            n = bftennis.download(db, bf, start, _d.today() - _td(days=1), errors, mtype=mt.strip())
            got = db.execute("SELECT COUNT(*) FROM tbf_mkt WHERE mtype=?", (mt.strip(),)).fetchone()[0]
            print(f"{mt}: processed {n} files in {time.time() - t:.0f}s; {got} markets stored")
            for msg, c in errors.most_common(8):
                print(f"  {c} · {msg}")
            months = db.execute("SELECT substr(day,1,7), COUNT(*) FROM tbf_mkt WHERE mtype=? GROUP BY 1 ORDER BY 1",
                                (mt.strip(),)).fetchall()
            print(f"{mt} per month: " + " ".join(f"{m[2:]}:{c}" for m, c in months))
            print(bftennis.show(db, mt.strip()))
        return
    if "--link" not in sys.argv:
        bf = _bf(cfg)
        warn = bftennis.purchased(bf)
        if warn:
            print(warn)
        start = _d.fromisoformat(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2016-01-01"))
        errors = _C()
        inplay = "--inplay" in sys.argv  # keep the per-minute in-play path too (re-fetches every file once)
        n = bftennis.download(db, bf, start, _d.today() - _td(days=1), errors, inplay=inplay)
        if inplay:
            print("in-play paths stored:", db.execute("SELECT COUNT(*) FROM tbf_ip").fetchone()[0])
        print(f"processed {n} market files in {time.time() - t:.0f}s;",
              db.execute("SELECT COUNT(*) FROM tbf").fetchone()[0], "singles markets stored")
        if errors:
            print("ERRORS (count · message):")
            for msg, c in errors.most_common(8):
                print(f"  {c} · {msg}")
        months = db.execute("SELECT substr(day,1,7), COUNT(*) FROM tbf GROUP BY 1 ORDER BY 1").fetchall()
        print("markets per month: " + " ".join(f"{m[2:]}:{c}" for m, c in months))
    print(bftennis.link(db))


def cmd_cricketdl(cfg: Config) -> None:
    """Cricsheet (free) ball-by-ball zip -> cricket.sqlite (limited-overs matches + player rows). --refresh = re-download
    even if the zip on disk is under 20h old."""
    from . import cricsheet

    base = Path(cfg.db_path).resolve().parent
    db = cricsheet.connect(str(base / "cricket.sqlite"))
    zp = str(base / "cricsheet_all.zip")
    t = time.time()
    got = cricsheet.download(zp, max_age_h=0 if "--refresh" in sys.argv else 20)
    print("downloaded new zip" if got else "using zip already on disk", f"({Path(zp).stat().st_size / 1e6:.0f} MB)")
    new, skipped = cricsheet.build(db, zp)
    print(f"{new} new limited-overs matches stored, {skipped} other files skipped ({time.time() - t:.0f}s)")
    print(f"over-by-over scores added for {cricsheet.build_overs(db, zp)} matches")
    print(cricsheet.summary(db))


def cmd_bfcricketdl(cfg: Config) -> None:
    """Betfair BASIC historic cricket MATCH_ODDS (free) -> cricket.sqlite, then link to Cricsheet. Resumable.
    --from=YYYY-MM-DD (default 2016-01-01). --link = only re-link. --markets = list cricket market types and stop."""
    from collections import Counter as _C
    from datetime import date as _d, timedelta as _td

    from . import bfcricket, cricsheet

    base = Path(cfg.db_path).resolve().parent
    db = cricsheet.connect(str(base / "cricket.sqlite"))
    bfcricket.ensure(db)
    t = time.time()
    if "--markets" in sys.argv:
        print(bfcricket.market_types(_bf(cfg), _d.today() - _td(days=365), _d.today() - _td(days=6)))
        return
    if "--lines" in sys.argv:   # overs-runs LINE markets (separate table, resumable)
        start = _d.fromisoformat(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2020-01-01"))
        errors = _C()
        n = bfcricket.download(db, _bf(cfg), start, _d.today() - _td(days=1), errors, mtypes=bfcricket.LINE_TYPES,
                               parser=bfcricket.parse_line, table="cbl")
        print(f"processed {n} line market files in {time.time() - t:.0f}s")
        for msg, c in errors.most_common(8):
            print(f"  ERROR {c} · {msg}")
        for mt, c in db.execute("SELECT mtype, COUNT(*) FROM cbl GROUP BY 1 ORDER BY 2 DESC").fetchall():
            print(f"  {mt}: {c}")
        return
    if "--link" not in sys.argv:
        bf = _bf(cfg)
        warn = bfcricket.purchased(bf)
        if warn:
            print(warn)
        start = _d.fromisoformat(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2016-01-01"))
        errors = _C()
        n = bfcricket.download(db, bf, start, _d.today() - _td(days=1), errors)
        print(f"processed {n} market files in {time.time() - t:.0f}s;",
              db.execute("SELECT COUNT(*) FROM cbf").fetchone()[0], "match odds markets stored")
        if errors:
            print("ERRORS (count · message):")
            for msg, c in errors.most_common(8):
                print(f"  {c} · {msg}")
        months = db.execute("SELECT substr(day,1,4), COUNT(*) FROM cbf GROUP BY 1 ORDER BY 1").fetchall()
        print("markets per year: " + " ".join(f"{m}:{c}" for m, c in months))
    print(bfcricket.link(db))


def cmd_cricket(cfg: Config) -> None:
    """Cricket T20 own odds vs Betfair (24h / 3h / last pre-off prices); --innings = chase price at the innings
    break. --from=YYYY-MM-DD = exam start
    (default 2023-01-01). Printed + Telegram (--quiet = no Telegram). Needs cricketdl + bfcricketdl first."""
    from . import cricketmodel, dixoncoles
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    db = cricketmodel.connect(str(base / "cricket.sqlite"))
    t = time.time()
    exam = next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2023-01-01")
    text = (cricketmodel.run_lines(db) if "--lines" in sys.argv else cricketmodel.run_sides(db)
            if "--sides" in sys.argv else cricketmodel.run_break(db, exam)
            if "--innings" in sys.argv else cricketmodel.run(db, exam)) \
        + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_hotunders(cfg: Config) -> None:
    """Football: back UNDER 2.5 when the market expects a hot match (short over 2.5), by over-price band, at opening
    and closing prices. Printed + Telegram (--quiet = no Telegram)."""
    from . import dixoncoles, hotunders
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    text = hotunders.run(str(base / "football.sqlite")) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_tennisstyle(cfg: Config) -> None:
    """Tennis style matchups: which playing style beats which on what court, then (walk-forward) back the dog when the
    favourite is countered; extra games for overs. --copy = use tennis_copy.sqlite as it is (made by tennisdl --copy).
    Printed + Telegram (--quiet = no Telegram)."""
    from . import dixoncoles, tennisstyle
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    path = str(base / ("tennis_copy.sqlite" if "--copy" in sys.argv else "tennis.sqlite"))
    text = tennisstyle.run(path) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_tennismodel(cfg: Config) -> None:
    """Our own tennis price (Elo, serve/return point model, unlucky last result, style x court, fatigue, h2h), fitted
    walk-forward per tour alone and blended with the market; back 5%+ value. --copy = tennis_copy.sqlite.
    Printed + Telegram (--quiet = no Telegram)."""
    from . import dixoncoles, tennismodel
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    if "--opening" in sys.argv:  # Harry 25 Dec: our price v Pinnacle's early Challenger prices - first up, 9pm before, 8am on the day
        from . import steam as _st15, tennisopen
        print(f"*** {'SEPTEMBER-DECEMBER 2026 - the locked part' if _st15.FINAL else 'JANUARY-AUGUST 2026 - September to December is locked away'} ***")
        print(tennisopen.run(base))
        return
    if "--challenger" in sys.argv:  # Harry 24 Dec: 'do challenger only' - the same test where fewer people are looking
        from . import steam as _st14, tennischall
        print(f"*** {'2026 ONLY - the locked year' if _st14.FINAL else 'DEVELOPMENT on 2023-25 - 2026 is locked away'} ***")
        print(tennischall.run(base))
        return
    if "--sp" in sys.argv:  # Harry 24 Dec: rule L's idea in tennis - our price from form v Betfair 2 hours before
        from . import steam as _st11, tennissp
        print(f"*** {'2026 ONLY - the locked year' if _st11.FINAL else 'DEVELOPMENT on 2023-25 - 2026 is locked away'} ***")
        print(tennissp.run(base))
        return
    t = time.time()
    path = str(base / ("tennis_copy.sqlite" if "--copy" in sys.argv else "tennis.sqlite"))
    text = tennismodel.run(path) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_dartsprobe(cfg: Config) -> None:
    """Darts step 0 (read-only, light): what Betfair historic BASIC holds for darts, and what the results/stats
    websites return from this server. --web = websites only (no Betfair login), --bf = Betfair only.
    --files = sample 3 days of 'Other Sports' MATCH_ODDS files: how many are darts. --pages = result-page probe."""
    from . import darts

    if "--files" in sys.argv:  # which 'Other Sports' MATCH_ODDS files are darts (downloads ~450 small files)
        print(darts.sample_files(_bf(cfg)))
        return
    if "--mc" in sys.argv:  # Mastercaller robots.txt + raw layout of one matchcenter day page
        arg = lambda k, dflt: next((a.split("=", 1)[1] for a in sys.argv if a.startswith(k + "=")), dflt)  # noqa: E731
        print(darts.mc_probe(url=arg("--url", None), name=arg("--find", "Aspinall")))
        return
    if "--pages" in sys.argv:  # one Orakel result page + Mastercaller tournament/matchcenter, scripts included
        print(darts.page_probe())
        return
    parts = []
    if "--web" not in sys.argv:
        try:
            parts.append(darts.bf_probe(_bf(cfg)))
        except Exception as e:  # noqa: BLE001
            parts.append(f"Betfair probe ERROR {str(e)[:200]}")
    if "--bf" not in sys.argv:
        parts.append(darts.web_probe())
    print("\n\n".join(parts))


def cmd_dartsbfdl(cfg: Config) -> None:
    """Betfair BASIC historic darts (inside 'Other Sports') -> darts.sqlite. Resumable, day by day.
    --from=YYYY-MM-DD (default 2016-01-01) --to=YYYY-MM-DD (default yesterday). --extra = handicap / totals /
    180s / player-average markets for darts events already found. --summary = just report what's stored."""
    from collections import Counter as _C
    from datetime import date as _d, timedelta as _td

    from . import darts, dartsbf

    db = darts.connect(darts.db_file(cfg))
    if "--summary" not in sys.argv:
        arg = lambda k, dflt: next((a.split("=", 1)[1] for a in sys.argv if a.startswith(k + "=")), dflt)  # noqa: E731
        start = _d.fromisoformat(arg("--from", "2016-01-01"))
        end = _d.fromisoformat(arg("--to", (_d.today() - _td(days=1)).isoformat()))
        bf, errors, t = _bf(cfg), _C(), time.time()
        n = dartsbf.download(db, bf, start, end, extra="--extra" in sys.argv, errors=errors,
                             all_types="--alltypes" in sys.argv)
        print(f"read {n} files {start} to {end} in {(time.time() - t) / 60:.0f} min")
        if errors:
            print("ERRORS (count · message):")
            for msg, c in errors.most_common(8):
                print(f"  {c} · {msg}")
    print(dartsbf.summary(db))


def cmd_dartsmkt(cfg: Config) -> None:
    """Darts market check on Betfair prices alone (calibration by price band, opening vs last price, by year).
    Read-only on darts.sqlite; safe to run while dartsbfdl is downloading."""
    from . import darts, dartsmkt

    db = darts.connect(darts.db_file(cfg))
    if "--years" in sys.argv:  # is the opening price getting sharper, year by year?
        print(dartsmkt.sharpness(db))
        return
    print(dartsmkt.run(db))


def cmd_dartself(cfg: Config) -> None:
    """Darts Elo from Betfair results only, walk-forward vs Betfair opening / last prices (train < 2024, test after).
    Read-only on darts.sqlite."""
    from . import darts, dartself

    t = time.time()
    db = darts.connect(darts.db_file(cfg))
    if "--sweep" in sys.argv:  # robustness: same rule under many settings
        print(dartself.sweep(dartself.matches(db)) + f"\n({time.time() - t:.0f}s)")
        return
    print(dartself.run(db) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsluck(cfg: Config) -> None:
    """Darts 'unlucky losers': next-match results after near-miss defeats / lucky wins (judged by the in-play
    price path), at the opening and last pre-play price, by year. Read-only on darts.sqlite."""
    from . import darts, dartsluck

    t = time.time()
    db = darts.connect(darts.db_file(cfg))
    if "--links" in sys.argv:  # why Betfair matches don't link to Mastercaller
        print(dartsluck.links_report(db) + f"\n({time.time() - t:.0f}s)")
        return
    if "--stats" in sys.argv:  # unlucky = lost with the higher 3-dart average (Mastercaller)
        print(dartsluck.run_stats(db) + f"\n({time.time() - t:.0f}s)")
        return
    print(dartsluck.run(db) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsmcdl(cfg: Config) -> None:
    """Mastercaller results with 3-dart averages -> darts.sqlite (mc_match). One page per day, 3s apart, resumable.
    --day=YYYY-MM-DD: just print what one day parses to (nothing saved). --from= (default 2019-01-01) --to=
    (default today). --summary: report what is stored."""
    from datetime import date as _d

    from . import darts, dartsmc

    arg = lambda k, dflt: next((a.split("=", 1)[1] for a in sys.argv if a.startswith(k + "=")), dflt)  # noqa: E731
    day = arg("--day", None)
    if day:
        for r in dartsmc.fetch_day(_d.fromisoformat(day)):
            print(f"{r['tournament'][:28]:28} {r['round'] or '':14} {r['time'] or '':5} "
                  f"{r['p1_name']} {r['p1_avg']} {r['p1_score']}-{r['p2_score']} {r['p2_name']} {r['p2_avg']}"
                  f"  winner {r['winner']}")
        return
    db = darts.connect(darts.db_file(cfg))
    if "--events" in sys.argv:  # pass 2: every tournament's full results page
        t = time.time()
        pages, n, errors = dartsmc.download_events(db)
        print(f"fetched {pages} results pages, {n} matches, in {(time.time() - t) / 60:.0f} min")
        if errors:
            print(f"ERRORS ({len(errors)}):")
            for e in errors[:10]:
                print("  " + e)
        print(dartsmc.summary(db))
        return
    if "--summary" not in sys.argv:
        start = _d.fromisoformat(arg("--from", "2019-01-01"))
        end = _d.fromisoformat(arg("--to", _d.today().isoformat()))
        t = time.time()
        days, n, errors = dartsmc.download(db, start, end)
        print(f"fetched {days} days, {n} matches, {start} to {end}, in {(time.time() - t) / 60:.0f} min")
        if errors:
            print(f"ERRORS ({len(errors)}):")
            for e in errors[:10]:
                print("  " + e)
    print(dartsmc.summary(db))


def cmd_dartsavg(cfg: Config) -> None:
    """Darts model from Mastercaller 3-dart averages, alone and blended with the opening price (+ Elo), fitted on
    train (< 2024), bets vs the OPENING price on 2024+. Read-only on darts.sqlite."""
    from . import darts, dartsavg

    t = time.time()
    db = darts.connect(darts.db_file(cfg))
    if "--sweep" in sys.argv:  # robustness of 'last price + finishing'
        print(dartsavg.run_sweep(db) + f"\n({time.time() - t:.0f}s)")
        return
    if "--combo" in sys.argv:  # last price + finishing + form trend  (--lag=N: leak check)
        lag = int(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--lag=")), "0"))
        print(dartsavg.run_combo(db, lag) + f"\n({time.time() - t:.0f}s)")
        return
    print(dartsavg.run(db) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsform(cfg: Config) -> None:
    """Darts: match length (format from Mastercaller scores) and form trend (recent vs long-run average) against
    Betfair opening / last prices, by year. Read-only on darts.sqlite."""
    from . import darts, dartsform

    t = time.time()
    print(dartsform.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartslive(cfg: Config) -> None:
    """Darts LIVE PAPER TEST (test mode - never bets): watches Betfair darts match odds until the evening, logs
    alerts to darts.sqlite, Telegram at 8%+ edge. Cron ~09:30 UTC. --report: paper results summary (+ Telegram)."""
    from . import darts, dartslive
    from .notify import Notifier

    db = darts.connect(darts.db_file(cfg))
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    if "--report" in sys.argv:
        from . import dartshcaplive, dartsside
        txt = dartslive.report(db) + "\n\n" + dartshcaplive.report(db) + "\n\n" + dartsside.report(db)
        print(txt)
        note.send(txt)
        return
    if "--stats" in sys.argv:  # stats card: avg, 180s per leg, checkout % + Betfair 180s markets
        print(dartslive.send_stats_card(_bf(cfg), db, note, None if "--all" in sys.argv else "world championship"))
        return
    if "--sides" in sys.argv:  # side markets of every upcoming match: our fair price v best back, now
        from . import dartsside
        txt = dartsside.snapshot(_bf(cfg), db, dartslive.Model.build(db, refit=False))
        print(txt)
        dartsside.send_blocks(txt, note)
        return
    if "--sheet" in sys.argv:  # cheat sheet (cron 12:10 / 18:40): the match breakdown for the next 36 hours
        from . import dartsside
        if "--old" in sys.argv:  # the previous Worlds cheat sheet (form, stage, shrinks)
            from . import dartssheet
            print(dartssheet.send_sheet(_bf(cfg), db, note))
            return
        txt = dartsside.snapshot(_bf(cfg), db, dartslive.Model.build(db, refit=False), hours=36)
        print(txt)
        dartsside.send_blocks(txt, note)
        return
    if "--card" in sys.argv:  # every upcoming match with our price and EV (default: World Championship only)
        print(dartslive.send_card(_bf(cfg), db, note, None if "--all" in sys.argv else "world championship"))
        return
    t = time.time()
    model = dartslive.Model.build(db)
    print(f"model ready in {time.time() - t:.0f}s · weights a={model.weights[0]:.2f} g={model.weights[1]:.2f} "
          f"h={model.weights[2]:.3f}", flush=True)
    from .dartshcaplive import HcapWatch
    from .dartsmoney import Watch
    from .dartsside import SideWatch
    bf = _bf(cfg)
    dartslive.Live(bf, db, note, model, hcap=HcapWatch(bf, db, note), side=SideWatch(bf, db, note), money=Watch(bf, db)).run()


def cmd_dartsover(cfg: Config) -> None:
    """Darts: does the market over-react to one-off things (big game, title win, head-to-head, stage names,
    in-play drift)? Read-only on darts.sqlite."""
    from . import darts, dartsover

    t = time.time()
    dartsover.LAG = int(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--lag=")), "0"))
    print(dartsover.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsstat(cfg: Config) -> None:
    """Statorium darts API probe (needs STATORIUM_KEY in .env): leagues, seasons, one sample season's matches and
    what a match record holds (stats, legs, visits). Read-only; the key is never printed.
    --download [--first=YYYY --last=YYYY]: download seasons in that year range (default 2019 onwards)."""
    from . import darts, dartsstat

    if "--download" in sys.argv:  # full download -> darts.sqlite (resumable, ~1 request a second)
        db = darts.connect(darts.db_file(cfg))
        t = time.time()
        arg = lambda k: next((int(a.split("=", 1)[1]) for a in sys.argv if a.startswith(k + "=")), None)  # noqa: E731
        st = dartsstat.download(db, first_year=arg("--first") or dartsstat.FIRST_YEAR, last_year=arg("--last"))
        print(f"seasons read {st['seasons']} · matches saved {st['matches']} · already had {st['skipped_known']} · "
              f"{(time.time() - t) / 60:.0f} min")
        if st["errors"]:
            print(f"ERRORS ({len(st['errors'])}):")
            for e in st["errors"][:10]:
                print("  " + e)
        print(dartsstat.summary(db))
        return
    if "--summary" in sys.argv:
        print(dartsstat.summary(darts.connect(darts.db_file(cfg))))
        return
    print(dartsstat.probe())


def cmd_dartsco(cfg: Config) -> None:
    """Darts: real checkout % (Statorium) against our finishing guess, fitted on train, bets vs the last price.
    Read-only on darts.sqlite."""
    from . import darts, dartsco

    t = time.time()
    print(dartsco.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsspread(cfg: Config) -> None:
    """Darts 180s: steady v boom-or-bust hitters - do off days make Unders / lays pay? Read-only on darts.sqlite."""
    from . import darts, dartsspread

    t = time.time()
    print(dartsspread.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsw180(cfg: Config) -> None:
    """Darts 180s at the Worlds: do we over-predict? Edition table, Worlds scale W (learnt 2019-23, tested 2024 on)."""
    from . import darts, dartsw180

    t = time.time()
    print(dartsw180.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_darts180(cfg: Config) -> None:
    """Darts 180s markets backtest (most 180s / total 180s): plain market checks + our Poisson price from
    Statorium 180s per leg, bets vs the last pre-play price by year. Read-only on darts.sqlite."""
    from . import darts, darts180

    t = time.time()
    print(darts180.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartshco(cfg: Config) -> None:
    """Darts HIGHEST CHECKOUT markets backtest: lower average + higher checkout % rule, plain checks, model learnt
    before 2024 and tested after. Read-only on darts.sqlite."""
    from . import darts, dartshco

    t = time.time()
    print(dartshco.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartshcap(cfg: Config) -> None:
    """Darts leg HANDICAP + CORRECT SCORE markets backtest: score spread v model, plain checks, maths and learnt
    models (learnt before 2024, bets 2024+). Read-only on darts.sqlite."""
    from . import darts, dartshcap

    t = time.time()
    print(dartshcap.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartspress(cfg: Config) -> None:
    """Darts pressure + stage tests: deciding legs (clutch), stage v floor averages, opponent-adjusted averages,
    Worlds debutants - rule tables and a model learnt before 2024. Read-only on darts.sqlite."""
    from . import darts, dartspress

    t = time.time()
    print(dartspress.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsmom(cfg: Config) -> None:
    """Darts in-play momentum: is leg momentum real (Statorium legs, v the player's own hold rate in the match), and
    does the in-play market over- or under-react to swings (Betfair minute prices). Read-only on darts.sqlite."""
    from . import darts, dartsmom

    t = time.time()
    print(dartsmom.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsodd(cfg: Config) -> None:
    """Darts outside-the-box tests: 'win + most 180s + highest checkout' combo markets (do the three go together?),
    and venues that run hot/cold for 180s (persistence + Betfair Total 180s). Read-only on darts.sqlite."""
    from . import darts, dartsodd

    t = time.time()
    print(dartsodd.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsleg(cfg: Config) -> None:
    """Darts leg model -> every market: hold chance from averages + checkout %, exact format simulator, backtest
    v Betfair match odds and side markets by tier/format (leak-free periods), fatigue on floor days."""
    from . import darts, dartsleg

    t = time.time()
    print(dartsleg.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_tennisclash(cfg: Config) -> None:
    """Harry 2 Jan: every Challenger player's style, and who counters who. 2026 is never read. --player=NAME looks one up."""
    from . import tennisclash
    if "--dogs" in sys.argv:  # Harry 2 Jan: underdogs whose style counters the favourite, and what over/under lines we hold
        from . import tennisdog
        print(tennisdog.run(Path(cfg.db_path).resolve().parent))
        print("FINISHED")
        return
    who = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--player=")), None)
    print(tennisclash.run(Path(cfg.db_path).resolve().parent, player=who))
    print("FINISHED")


def cmd_tennisitf(cfg: Config) -> None:
    """Look only (Harry 29 Dec): ITF results fetched, matched to Betfair, counted by grade and year. Judges nothing."""
    from . import tennisitf
    print(tennisitf.run(Path(cfg.db_path).resolve().parent))


def cmd_tennisop(cfg: Config) -> None:
    """Look only: can OddsPapi give timed Challenger tennis prices, and from which bookies on our plan?"""
    from . import tennisop
    if "--old" in sys.argv:  # Harry 2 Jan: 'I need to go further back then January' (SportsAPI365 trial, its own key)
        if "--itf" in sys.argv:  # Harry 2 Jan: 'can we download ITF 2024 - 2026, leaving 2026'
            from . import tennisolddl
            n = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--calls=")), "")
            print(tennisolddl.run(Path(cfg.db_path).resolve().parent, int(n.replace(",", "")) if n else tennisolddl.CALLS))
            return
        from . import tennisold
        print(tennisold.run(Path(cfg.db_path).resolve().parent))
        return
    if not cfg.oddspapi_key:
        print("no OddsPapi key in .env")
        return
    if "--closing" in sys.argv:  # Harry 2 Jan: 'I need all Pinnacle closing lines'
        from . import tennispin
        print(tennispin.run(cfg.oddspapi_key, Path(cfg.db_path).resolve().parent, download="--count" not in sys.argv))
        return
    if "--download" in sys.argv:
        from . import tennisopdl
        print(tennisopdl.run(cfg.oddspapi_key, Path(cfg.db_path).resolve().parent, every="--lines" in sys.argv))
        return
    if "--lines" in sys.argv:  # Harry 2 Jan: 'I want to test over unders though'
        print(tennisop.lines(cfg.oddspapi_key, Path(cfg.db_path).resolve().parent))
        return
    print(tennisop.probe(cfg.oddspapi_key))


def cmd_dartsop(cfg: Config) -> None:
    """OddsPapi darts probe (read-only): which darts tournaments and bookmakers OddsPapi has (Players Championships?),
    and one finished match's bookmaker price history. ~3 quota requests; historical odds are free."""
    from . import dartsop

    if not cfg.oddspapi_key:
        raise SystemExit("ODDSPAPI_KEY not set in .env")
    print(dartsop.probe(cfg.oddspapi_key))


def cmd_dartsmodus(cfg: Config) -> None:
    """MODUS Super Series: what we hold on it, a first look (Harry 2 Jan). Read-only on darts.sqlite."""
    from . import darts, dartsmodus

    if "--now" in sys.argv or "--money" in sys.argv:  # Harry 2 Jan: 'so it's worth checking Betfair prices? can we do that now?'
        from . import dartsmoney
        print((dartsmoney.now_(_bf(cfg)) if "--now" in sys.argv else dartsmoney.report(darts.connect(darts.db_file(cfg)))) + "\nFINISHED")
        return
    if "--model" in sys.argv:  # Harry 2 Jan: who wins without looking at a price, look backs of 5, 15 and 40 matches
        from . import modusform
        print(modusform.run(darts.connect(darts.db_file(cfg)), os.environ.get("BB_FINAL") == "1") + "\nFINISHED")
        return
    print(dartsmodus.report(darts.connect(darts.db_file(cfg))) + "\nFINISHED")


def cmd_dartsall(cfg: Config) -> None:
    """Everything Statorium has, raw first and then clean tables (Harry 2 Jan). --fetch downloads (resumes), without it only tidies and reports."""
    from . import darts, dartsall

    db = darts.connect(darts.db_file(cfg))
    print((dartsall.look(db) if "--look" in sys.argv else dartsall.run(db, "--fetch" in sys.argv)) + "\nFINISHED")


def cmd_dartsworlds(cfg: Config) -> None:
    """Darts World Championship only: Worlds specialists, Ally Pally averages, already-played v first match,
    Christmas break, price bands, Total Sets / Total 180s - all from earlier data only. Read-only."""
    from . import darts, dartsworlds

    t = time.time()
    print(dartsworlds.run(darts.connect(darts.db_file(cfg))) + f"\n({time.time() - t:.0f}s)")


def cmd_dartsmine(cfg: Config) -> None:
    """Darts angle miner: thousands of 1- and 2-condition rules on match odds (last pre-play), learn 2019-23,
    check 2024-25, 2026 locked, with a luck check on shuffled results. --shuffles=N (default 20). Writes
    darts_mine_report.txt next to darts.sqlite and sends the summary to Telegram. Read-only on darts.sqlite."""
    from . import darts, dartsmine
    from .notify import Notifier

    shuffles = int(next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--shuffles=")), "20"))
    path = darts.db_file(cfg)
    note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
    try:
        worlds = "--worlds" in sys.argv
        text = dartsmine.run(darts.connect(path), shuffles=shuffles, worlds=worlds,
                             out_path=Path(path).parent / ("darts_mine_worlds.txt" if worlds else
                                                           "darts_mine_report.txt"))
        print(text)
        note.send(text[:3900] + ("\n… (full list in darts_mine_report.txt)" if len(text) > 3900 else ""))
    except Exception as e:  # noqa: BLE001
        log.exception("dartsmine")
        note.send(f"⚠️ darts miner failed: {e}")


def cmd_bbtest(cfg: Config) -> None:
    """Premier League bet builders: can 'similar earlier matches' predict 2-3 leg team builders (result, goals, BTTS,
    corners, cards) better than multiplying the legs? Tested on PL seasons the model never saw. --quiet = no Telegram."""
    from . import bbuilder, dixoncoles
    from .notify import Notifier

    base = Path(cfg.db_path).resolve().parent
    t = time.time()
    text = bbuilder.run(str(base / "football.sqlite")) + f"\n({time.time() - t:.0f}s)"
    print(text)
    if "--quiet" not in sys.argv:
        note = Notifier(cfg.telegram_token, cfg.telegram_chat_id)
        for part in dixoncoles.chunks(text):
            note.send(part)


def cmd_bbcheck(cfg: Config) -> None:
    """Premier League bet builder checker. No options: today's/tomorrow's PL matches with fair odds for every common
    leg. --match=ars --legs="home win, over 2.5 goals, over 9.5 corners": that builder's true chance + fair odds."""
    from . import bbuilder
    from .football import connect

    base = Path(cfg.db_path).resolve().parent
    match = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--match=")), None)
    legs = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--legs=")), None)
    fx = bbuilder.betfair_fixtures(_bf(cfg))
    print(bbuilder.check(connect(str(base / "football.sqlite")), fx, legs, match))


def cmd_apifprobe(cfg: Config) -> None:
    """API-Football free-plan check (~12 requests): plan, which PL seasons have player stats, one real match per
    season with players' shots / shots on target. APIFOOTBALL_KEY in /opt/bbbot/.env."""
    from .apifootball import ApiFootball, probe

    probe(ApiFootball(), live=True)


def cmd_apifdl(cfg: Config) -> None:
    """API-Football player match stats (minutes, shots, on target, fouls, cards, goals) for every Premier League
    match from 2014/15 -> football.sqlite (af_fix, af_pl). Resumable; stops before the day's request limit.
    --from=YEAR (default 2014). Needs a paid plan for seasons outside 2022-2024."""
    import functools

    from .apifootball import ApiFootball, download
    from .football import connect

    base = Path(cfg.db_path).resolve().parent
    first = int(next((a.split("=")[1] for a in sys.argv if a.startswith("--from=")), "2014")[:4])
    say = functools.partial(print, flush=True)
    if "--stats" in sys.argv:  # team match stats + line-ups (manager, formation, grid) for downloaded matches
        from .apifootball import download_extras
        print(download_extras(connect(str(base / "football.sqlite")), ApiFootball(), say=say))
        return
    print(download(connect(str(base / "football.sqlite")), ApiFootball(), first=first, say=say))


def cmd_apifplayers(cfg: Config) -> None:
    """Quick player shots table for one match: --match="Arsenal,Manchester United" (names as API-Football has them,
    part of the name is fine). Needs apifdl for this season first. Not yet backtested."""
    from .apifootball import player_table
    from .football import connect

    base = Path(cfg.db_path).resolve().parent
    m = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--match=")), None)
    if not m or "," not in m:
        print('use --match="Arsenal,Manchester United"')
        return
    h, a = [x.strip() for x in m.split(",", 1)]
    if "--fouls" in sys.argv:
        from .apifootball import fouls_table
        print(fouls_table(connect(str(base / "football.sqlite")), h, a))
        return
    print(player_table(connect(str(base / "football.sqlite")), h, a))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bbbot")
    ap.add_argument("--edges", action="store_true", help="histreport: discover/confirm split test")
    ap.add_argument("--bumpers", action="store_true", help="histreport: sires/damsires in ~2m bumpers")
    ap.add_argument("--pedmodel", action="store_true", help="histreport: pedigree model walk-forward test")
    ap.add_argument("--factors", action="store_true", help="histreport: Harry's rules vs BSP (run factorindex first)")
    ap.add_argument("--class", dest="class_", default=None, help="with --factors: only this class of handicap, e.g. 3")
    ap.add_argument("--flat", action="store_true", help="with --factors: Flat/AW instead of jumps")
    ap.add_argument("--old", action="store_true", help="with --factors: 2016-2023 vs fair SP; tennisop: does SportsAPI365 have Pinnacle's old closing prices? (look only)")
    ap.add_argument("--older", action="store_true", help="with --factors: test on seasons before the last 12 months")
    ap.add_argument("--tissue", action="store_true", help="histreport: fit + check own-odds weights (tissue.json)")
    ap.add_argument("--model", action="store_true", help="histreport: market + factors own prices, walk-forward")
    ap.add_argument("--diag", action="store_true", help="histreport: data checks for the factor index")
    ap.add_argument("--fences", action="store_true", help="histreport: which courses' fences are hardest")
    ap.add_argument("--hurdles", action="store_true", help="with --fences: hurdles instead of chases; with rules --bestped --novonly: novice hurdles only")
    ap.add_argument("--index", action="store_true", help="cardsdl: build racecard facts (cardx) + travel distances")
    ap.add_argument("--tomorrow", action="store_true", help="nightly: pick tomorrow's horses (evening run)")
    ap.add_argument("--test", action="store_true", help="bfhistdl: run the early-price vs BSP test")
    ap.add_argument("--from", dest="from_", default=None, help="bfhistdl: start date YYYY-MM-DD")
    ap.add_argument("--coverage", action="store_true", help="cardsdl: just report what the stored cards contain")
    ap.add_argument("--date", default=None, help="cardprobe: YYYY-MM-DD")
    ap.add_argument("--next", default=None, help="card: only the next N races")
    ap.add_argument("--limit", default=None, help="careerdl: only the first N horses (test run)")
    ap.add_argument("--bias", action="store_true", help="histreport: how the track rides today -> later races")
    ap.add_argument("--refresh", action="store_true", help="fbdl: re-download finished seasons too")
    ap.add_argument("--fadegrid", action="store_true", help="formscan: robustness of fade-the-lucky + bounce")
    ap.add_argument("--tune", action="store_true", help="inplayscan: tune the goal detector on real scores")
    ap.add_argument("--det", default=None, help="inplayscan: detector up,down,eq,window e.g. 0.06,0.03,0.10,3")
    ap.add_argument("--grid", action="store_true", help="formscan: robustness grid for the points-short angle; tennisscan: won-more-games + fade-tiebreak-losers grid")
    ap.add_argument("--legs", default=None, help='bbcheck: e.g. "home win, over 2.5 goals, over 9.5 corners"')
    ap.add_argument("--inplay", action="store_true", help="bftennisdl: keep in-play price paths")
    ap.add_argument("--fouls", action="store_true", help="apifplayers: fouls committed table")
    ap.add_argument("--type", default=None, help="bftennisdl: other market types, e.g. COMBINED_TOTAL,HANDICAP")
    ap.add_argument("--show", default=None, help="bftennisdl: print a few stored markets of a type")
    ap.add_argument("--probe", action="store_true", help="bftennisdl: compare file counts with/without the country filter")
    ap.add_argument("--opening", action="store_true", help="tennismodel: our price from form v Pinnacle's early Challenger prices")
    ap.add_argument("--challenger", action="store_true", help="tennismodel: men's Challengers only, our price from form v Betfair 2 hours before")
    ap.add_argument("--sp", action="store_true", help="tennismodel: our price from form alone v Betfair 2 hours before the start")
    ap.add_argument("--copy", action="store_true", help="tennisscan: run on a snapshot of tennis.sqlite")
    ap.add_argument("--link", action="store_true", help="bffbdl / bftennisdl / bfcricketdl: only re-link; tennisscan --copy: link Betfair so far")
    ap.add_argument("--lines", action="store_true", help="bfcricketdl: overs-runs line markets; cricket: unders test")
    ap.add_argument("--sides", action="store_true", help="cricket: back the team batting 2nd (pre-off price)")
    ap.add_argument("--innings", action="store_true", help="cricket: innings-break chase price test (in-play)")
    ap.add_argument("--markets", action="store_true", help="bfcricketdl / bftennisdl: list market types and stop")
    ap.add_argument("--files", action="store_true", help="dartsprobe: sample Other Sports files for darts")
    ap.add_argument("--pages", action="store_true", help="dartsprobe: result-page probe (Orakel, Mastercaller)")
    ap.add_argument("--web", action="store_true", help="dartsprobe: websites only")
    ap.add_argument("--mc", action="store_true", help="dartsprobe: Mastercaller robots + page layout")
    ap.add_argument("--stats", action="store_true", help="dartsluck: unlucky losers by 3-dart average")
    ap.add_argument("--links", action="store_true", help="dartsluck: Betfair <-> Mastercaller name linking report")
    ap.add_argument("--combo", action="store_true", help="dartsavg: last price + finishing + form trend")
    ap.add_argument("--report", action="store_true", help="dartslive: paper test summary")
    ap.add_argument("--alltypes", action="store_true", help="dartsbfdl --extra: every market type of known darts events")
    ap.add_argument("--sheet", action="store_true", help="dartslive: Worlds cheat sheet to Telegram")
    ap.add_argument("--worlds", action="store_true", help="dartsmine: World Championship matches only")
    ap.add_argument("--card", action="store_true", help="dartslive: match card with our prices and EV to Telegram")
    ap.add_argument("--winners", action="store_true", help="course: list the winners behind the main finding")
    ap.add_argument("--course", default="Exeter", help="course: which track (default Exeter)")
    ap.add_argument("--blind5", action="store_true", help="rules --bestped: run on the 5 blind stiff tracks")
    ap.add_argument("--novonly", action="store_true", help="rules --bestped: novice-type races only (both rules)")
    ap.add_argument("--meetings", action="store_true", help="livetest --today: every meeting and race today")
    ap.add_argument("--today", action="store_true", help="livetest: today's rule E best-pedigree list")
    ap.add_argument("--stiff10", action="store_true", help="rules --bestped: all 10 stiff tracks")
    ap.add_argument("--exact", action="store_true", help="rules --stiffcompare: every exact trip per track")
    ap.add_argument("--similar", action="store_true", help="rules --racetimes: stiff-track runs only")
    ap.add_argument("--racedive", action="store_true", help="rules: a horse's recent races (--horse= --n=)")
    ap.add_argument("--dogs", action="store_true", help="tennisclash: back underdogs whose style counters the favourite")
    ap.add_argument("--player", help="tennisclash: a player's styles by year")
    ap.add_argument("--horse", help="rules --racedive: horse name")
    ap.add_argument("--n", help="rules --racedive: how many recent races")
    ap.add_argument("--match", help="styleclash: upcoming match 'Home,Away' - predicted shots / SOT / fouls")
    ap.add_argument("--bets", action="store_true", help="bspbot: every paper bet since the new rules, one line each")
    ap.add_argument("--hda", help="styleclash --similar: match odds home,draw,away e.g. 1.65,4.2,4.8")
    ap.add_argument("--div", help="styleclash: football-data division (default E0)")
    ap.add_argument("--league", help="usshotsdl: Understat league (default EPL)")
    ap.add_argument("--rtv", action="store_true", help="atrprobe: probe racingtv.com instead")
    ap.add_argument("--rtvjs", action="store_true", help="atrprobe: API paths in Racing TV's JavaScript")
    ap.add_argument("--rtvapi", action="store_true", help="atrprobe: Racing TV results data fields")
    ap.add_argument("--careertimes", action="store_true", help="rules: finishing times in stored careers?")
    ap.add_argument("--am", action="store_true", help="livetest: rule I at 10am (paper)")
    ap.add_argument("--dry", action="store_true", help="livetest --am: print picks, log nothing")
    ap.add_argument("--filters", action="store_true", help="rules --timebest --longrun: rule I side filters")
    ap.add_argument("--final", action="store_true", help="... --filters: open the locked 2025-26 check")
    ap.add_argument("--classrise", action="store_true", help="rules: class-rise raw-time test")
    ap.add_argument("--pacebase", action="store_true", help="rules: pace baseline for every jumps race")
    ap.add_argument("--hiddenform", action="store_true", help="rules: out of form, but pace excuses")
    ap.add_argument("--review", action="store_true", help="livetest: go through a day's jumps results")
    ap.add_argument("--watch", action="store_true", help="livetest: warn on Telegram if 30-min prices were missed (cron)")
    ap.add_argument("--replaymissed", action="store_true", help="livetest: re-run the live rules over 17-19 Dec 2026")
    ap.add_argument("--health", action="store_true", help="livetest: races priced per day + Rule A near misses")
    ap.add_argument("--previewk", action="store_true", help="livetest: tomorrow's Rule K candidates")
    ap.add_argument("--blinddnf", action="store_true", help="rules: blind 2024 DNF + pace suits")
    ap.add_argument("--georges", action="store_true", help="rules: top 3 in the betting, bad last run, steady price")
    ap.add_argument("--twobad", action="store_true", help="rules: two bad runs at bigger prices + hidden excuses")
    ap.add_argument("--provenbad", action="store_true", help="rules: two bad runs but proven in the last year")
    ap.add_argument("--badquick", action="store_true", help="rules: bad last 3 but good on the clock")
    ap.add_argument("--now", action="store_true", help="rules: fetch the proper 10am prices for just this rule's horses · dartsmodus: every darts match on Betfair now, with the pounds there")
    ap.add_argument("--on", default="galloping", help="rules --everything: galloping / sharp / stiff")
    ap.add_argument("--nightbefore", action="store_true", help="rules: how early Betfair prices go back, and what they were worth")
    ap.add_argument("--deepdive", action="store_true", help="rules: one track's 2025 handicap hurdles in full, sent to Telegram (--course= a track, or four)")
    ap.add_argument("--fivewinners", action="store_true", help="rules: handicap hurdle winners at the Aintree-like tracks (--year= --course=)")
    ap.add_argument("--year", default=None, help="rules --fivewinners: 2023 or 2024")
    ap.add_argument("--gofront", action="store_true", help="rules: usual leaders at Aintree-like tracks, handicap hurdles")
    ap.add_argument("--trackprofile", action="store_true", help="rules: handicap hurdles at one track (--course=), 2016-22")
    ap.add_argument("--secondrun", action="store_true", help="rules: unfancied first run back, now second run back, from 2 hours out")
    ap.add_argument("--steam2h", action="store_true", help="rules: backed 20%%+ from 2 hours to 30 min, bet at the 30-min price")
    ap.add_argument("--rulea", action="store_true", help="livetest: Rule A scored at Betfair SP, bet by bet")
    ap.add_argument("--harryread", action="store_true", help="rules: Harry's way of reading a race as points (GB handicap hurdles, Class 2-4)")
    ap.add_argument("--ownsp", action="store_true", help="rules: our own Betfair SP from form alone, against night-before bookie prices")
    ap.add_argument("--hasrun", action="store_true", help="rules --novsp: only horses that have already run over jumps")
    ap.add_argument("--nightrules", action="store_true", help="rules: the live rules C to K at the main bookies' 6pm price the night before")
    ap.add_argument("--why", action="store_true", help="ownlive: why our price for a horse is what it is (--horse=, commas for several, --day=)")
    ap.add_argument("--sample", action="store_true", help="rules --hadday: 25 of the red-flag bets, picked at random, to check by eye")
    ap.add_argument("--spread", action="store_true", help="rules --hadday: how rule L's bets are spread - is the average a few big movers?")
    ap.add_argument("--hadday", action="store_true", help="rules: rule L's bets that were fancied last time and flopped, against the rest")
    ap.add_argument("--laid", action="store_true", help="rules: rule L's bets that Betfair also has 25%%+ too big at 6pm, against the ones it doesn't")
    ap.add_argument("--freshtype", action="store_true", help="rules: horses that go well fresh v horses that need a run, typed from how they ran (handicaps 2016-24)")
    ap.add_argument("--ltoexposed", action="store_true", help="rules: last-time-out winners, exposed v unexposed (handicap hurdles 2016-24)")
    ap.add_argument("--snipe", action="store_true", help="rules: our own price against Betfair exchange the night before")
    ap.add_argument("--eachway", action="store_true", help="rules: rule L's ten a day, win only against each way")
    ap.add_argument("--placers", action="store_true", help="rules: who gets placed more or less than its price says - good old form, win-or-nowhere, steady?")
    ap.add_argument("--rank10", action="store_true", help="rules: a better way to choose the ten Rule L bets a day than the biggest gap?")
    ap.add_argument("--bybreak", action="store_true", help="rules: the evening list as it now runs, split by how long the horse has been off (a look)")
    ap.add_argument("--noground", action="store_true", help="rules: the evening list priced with today's ground hidden, against knowing it (a check)")
    ap.add_argument("--inputs", action="store_true", help="ownlive: has anything going into our price gone missing or changed (nothing saved)")
    ap.add_argument("--reteach", action="store_true", help="rules: rule L's price taught again with newer races, against the one we have")
    ap.add_argument("--sharper", action="store_true", help="rules: are the bookies' night-before prices getting nearer to SP, month by month (a look)")
    ap.add_argument("--gradecount", action="store_true", help="rules: who has no Racing Post rating, does it cost our price, and how much of a jump in rating a horse keeps (a count, no bets)")
    ap.add_argument("--winlearn", action="store_true", help="rules: rule L's bot taught who won instead of Betfair SP, against the one we have (2025; BB_FINAL=1 = 2026, once)")
    ap.add_argument("--nochance", action="store_true", help="rules: one rule to flush out the no-chancers on rule L's list: two shockers in its last three, no excuse (2025 and 2026)")
    ap.add_argument("--eyerules", action="store_true", help="rules: Harry's reasons for crossing a horse off, as rules, on every rule L bet in 2025 and 2026")
    ap.add_argument("--clouds", action="store_true", help="rules: every rule L bet like From The Clouds, results hidden (--cross=3,17,40-42 scores the ones Harry would cross off; --answers shows the lot)")
    ap.add_argument("--stays", help="rules --clouds: will these numbers stay, going by their breeding (no results)")
    ap.add_argument("--keep", help="rules --clouds: the numbers he would leave in, so only the ones he gave a call on are scored")
    ap.add_argument("--upto", help="rules --clouds: how far down the list he got")
    ap.add_argument("--cross", help="rules --clouds: the numbers to cross off")
    ap.add_argument("--answers", action="store_true", help="rules --clouds: every result")
    ap.add_argument("--smallfield", action="store_true", help="rules: rule L's bets by size of field, and the ones that are outsiders even to us, 2025 and 2026")
    ap.add_argument("--hotspot", action="store_true", help="rules: hot form with its track type and ground back tomorrow: is it the hot race, and is it more than the fire mark? (2025; BB_FINAL=1 = 2026, once)")
    ap.add_argument("--samespot", action="store_true", help="rules: a hot run a few runs back, the wrong track or ground since, and its conditions back tomorrow, night-before prices (2025; BB_FINAL=1 = 2026, once)")
    ap.add_argument("--crossbar", action="store_true", help="rules: no win this season, just beaten last time by a better horse, night-before prices (2025; BB_FINAL=1 = 2026, once)")
    ap.add_argument("--windyears", action="store_true", help="rules: wind back to 2016, jumps season: does wind form repeat, and from what gust does it matter (carries on if stopped)")
    ap.add_argument("--windlog", action="store_true", help="rules: the past year's races in 40mph+ gusts, every runner logged, who ran well (--day=YYYY-MM-DD or --horse=NAME looks one up)")
    ap.add_argument("--jockbig", action="store_true", help="rules: a switch to a top 20 jockey at the night-before price, on the jockey the card named (2025; BB_FINAL=1 = 2026, once)")
    ap.add_argument("--jockeys", action="store_true", help="ownlive: save the jockeys on tomorrow's cards, to see how many change overnight")
    ap.add_argument("--farride", action="store_true", help="rules: any jockey going 5+ hours for one ride, at SP (2017-24) and the night before (2025)")
    ap.add_argument("--jockup", action="store_true", help="rules: a quiet jockey upgrade (not a top 20 name, hardly rides for the yard) at the night-before price (2025)")
    ap.add_argument("--nightintent", action="store_true", help="rules: trainer and jockey intent at the night-before bookie price against SP (2025)")
    ap.add_argument("--jockone", action="store_true", help="rules: mid-range jockeys with one ride, or two and the first came nowhere (Class 3-5, to 2024)")
    ap.add_argument("--allyards", action="store_true", help="rules: every yard, every Class 3-5 runner sent 3+ hours away (to 2024)")
    ap.add_argument("--smalltrips", action="store_true", help="rules: small UK yards, every Class 3-5 runner sent 3+ hours away (to 2024)")
    ap.add_argument("--fartrips", action="store_true", help="rules: the top 15 UK yards, every runner sent 3+ hours away, yard by yard (2016-24)")
    ap.add_argument("--lastone", action="store_true", help="rules: a yard sends 2-3 horses 3+ hours away, the earlier ones flop, back the last (2016-24)")
    ap.add_argument("--bygap", action="store_true", help="rules: the evening list split by how far the price is above ours (a look)")
    ap.add_argument("--roi", action="store_true", help="rules: the evening list's actual profit and loss in the test, as paid (a look)")
    ap.add_argument("--rule4", action="store_true", help="rules: the evening list in the races that lost a runner, paid with Rule 4 taken off (a look)")
    ap.add_argument("--byprice", action="store_true", help="rules: the evening list as it now runs, split by the price taken (a look)")
    ap.add_argument("--nowlist", action="store_true", help="rules: Class 4-5 and no Betfair red flag together - the evening list as it now runs, in the test (a look)")
    ap.add_argument("--lowclass", action="store_true", help="rules: rule L's bets in Class 4-5 against Class 1-3")
    ap.add_argument("--bymonth", action="store_true", help="rules: rule L's test bets month by month, 2025 and 2026 (a look)")
    ap.add_argument("--seasoncheck", action="store_true", help="rules: rule L in the jumps season v the summer, and with ten bets a day at most")
    ap.add_argument("--nosend", action="store_true", help="ownlive: log the list, no Telegram message")
    ap.add_argument("--tonight", action="store_true", help="ownlive: one message for GB and Ireland together, ten bets at most")
    ap.add_argument("--bigprices", action="store_true", help="rules: rule L's bets over 20/1 and up to 30/1, on their own")
    ap.add_argument("--classmodels", action="store_true", help="rules: separate models for Class 4-5, Class 2-3 and Class 1 v rule L in the same races")
    ap.add_argument("--oldform", action="store_true", help="rules: rule L taught the good old form (forgotten.py) v rule L as it is")
    ap.add_argument("--forgottenwhy", action="store_true", help="rules --forgotten: horses beaten since, with the good old form against without")
    ap.add_argument("--forgotten", action="store_true", help="rules: good form from further back that has worked out since, at the night-before price")
    ap.add_argument("--todayweight", action="store_true", help="rules: times after today's weight, at the night-before price")
    ap.add_argument("--patterns", action="store_true", help="rules: jumps handicaps - what do the horses that get backed have in common? pairs too; tried in Ireland")
    ap.add_argument("--atoff", action="store_true", help="rules: back at Betfair SP when it is 10-50%% above our own price")
    ap.add_argument("--getsbacked", action="store_true", help="rules: jumps non-handicaps - what gets backed between the night before and SP? learnt in GB, tried in Ireland")
    ap.add_argument("--nhtypes", action="store_true", help="rules: which types of GB non-handicap can we price? (novice chases, maidens ...)")
    ap.add_argument("--novsp", action="store_true", help="rules: our own SP for GB jumps NON-handicaps, against night-before bookie prices")
    ap.add_argument("--irishsp", action="store_true", help="rules: rule L (our own SP) in Irish jumps handicaps")
    ap.add_argument("--sirescore", action="store_true", help="rules: --novsp with and without a sire score (age, lately, track, distance)")
    ap.add_argument("--breeding", action="store_true", help="rules: --novsp with and without breeding (does it suit the trip and track?)")
    ap.add_argument("--pricereal", action="store_true", help="rules: night-before prices saved live v the price history")
    ap.add_argument("--corecheck", action="store_true", help="rules: the scrapped core angle at 2026 night-before prices")
    ap.add_argument("--score", action="store_true", help="ownlive: just the tally")
    ap.add_argument("--ire", action="store_true", help="ownlive: Rule L Ireland")
    ap.add_argument("--going", default="", help="ownlive --nhlog: price it as if the ground was this (preview only)")
    ap.add_argument("--learntick", action="store_true", help="ownlive: learn the mixed price behind the tick (once)")
    ap.add_argument("--nhlog", action="store_true", help="ownlive: quiet paper log of the non-handicaps, GB and Ireland")
    ap.add_argument("--pacesp", action="store_true", help="rules: rule L on its own v rule L with the pace set-up")
    ap.add_argument("--bspguess", action="store_true", help="rules: guess Betfair SP the night before, back bookie prices 10%%+ above it")
    ap.add_argument("--market2h", action="store_true", help="rules: market signals only, 2 hours out, GB handicap hurdles")
    ap.add_argument("--byclass", action="store_true", help="rules --market2h: scored class by class")
    ap.add_argument("--askprice", action="store_true", help="rules: ask for a bigger Betfair price early, SP if unmatched")
    ap.add_argument("--rightcond", action="store_true", help="rules: back at the right trip / ground, 1 hour out")
    ap.add_argument("--everything", action="store_true", help="rules: every 2025 result, every pattern, 1 hour out")
    ap.add_argument("--quickback", action="store_true", help="rules: 2nd/3rd last time + back within 14 days (Nov 2025; --whole)")
    ap.add_argument("--whole", action="store_true", help="rules --quickback: March-December 2025, both halves")
    ap.add_argument("--from2h", action="store_true", help="rules --raceday: backed from 2 hours / 1 hour out, not 10am")
    ap.add_argument("--raceday", action="store_true", help="rules: one 2025 day of Class 4-5 handicaps, backed v not (--day=)")
    ap.add_argument("--backed", action="store_true", help="rules: list the horses backed most from 10am, Dec 2025")
    ap.add_argument("--hunt1h", action="store_true", help="rules: --hunt2h at 1 hour before the off")
    ap.add_argument("--hunt2h", action="store_true", help="rules: which horses are worth backing 2 hours before the off")
    ap.add_argument("--besttime", action="store_true", help="rules: the earliest time Betfair prices are fair")
    ap.add_argument("--shorten", action="store_true", help="rules: which horses shorten from the proper 10am price?")
    ap.add_argument("--firsthcap", action="store_true", help="rules: first handicap after three quiet runs, 10am")
    ap.add_argument("--quietmoney", action="store_true", help="rules: Rule A steamers split by obvious points")
    ap.add_argument("--verify", action="store_true", help="oddsdl --tenam: API Betfair prices v our own bot's")
    ap.add_argument("--tenam", action="store_true", help="oddsdl: proper 10am prices for every jumps runner since Mar 2025")
    ap.add_argument("--obvious", action="store_true", help="rules: points for obvious signs - are those horses too short?")
    ap.add_argument("--raider", action="store_true", help="rules: one runner at a track the trainer hardly uses, 10am")
    ap.add_argument("--untried", action="store_true", help="rules: bred for ground/trip it has not tried, 10am price")
    ap.add_argument("--latesire", action="store_true", help="rules: poor handicap runs + late-developing sire")
    ap.add_argument("--midfield", action="store_true", help="rules: midfield runners at one track shape")
    ap.add_argument("--midtime", action="store_true", help="rules --timebest --longrun: midfield + good time")
    ap.add_argument("--loneride", action="store_true", help="rules: no form + jockey's only ride of the day")
    ap.add_argument("--intent", action="store_true", help="rules: trainer intent 1 - the plot")
    ap.add_argument("--life", action="store_true", help="rules: first sign of life after bad runs")
    ap.add_argument("--anysp", action="store_true", help="rules --life --fitness: no last-SP condition")
    ap.add_argument("--fitness", action="store_true", help="rules --life: fitness pattern, same track")
    ap.add_argument("--near5", action="store_true", help="rules --oneclose: split the picks at 5%% of SP")
    ap.add_argument("--ruleclose", action="store_true", help="rules: Rule A + within 10%% of the bookies at the off")
    ap.add_argument("--oneclose", action="store_true", help="rules: the one outsider priced close to the bookies")
    ap.add_argument("--avggap", action="store_true", help="rules: bookies (SP) v exchange (BSP) at the off, big gaps, 2025")
    ap.add_argument("--exbook", action="store_true", help="rules: exchange v bookie price, held-up horses")
    ap.add_argument("--features", action="store_true", help="rules: build the factor table (model step 1)")
    ap.add_argument("--ownodds", action="store_true", help="rules: our own odds per track shape (model step 2)")
    ap.add_argument("--shape", default="sharp-undulating", help="rules --midfield: track shape")
    ap.add_argument("--hcaponly", action="store_true", help="rules --badquick: handicaps only")
    ap.add_argument("--examples", action="store_true", help="rules --hiddenform: list the winners")
    ap.add_argument("--split", action="store_true", help="rules --hiddenform: tightened + split by set-up v Rule H")
    ap.add_argument("--profile", action="store_true", help="rules --hiddenform: what changed for winners v losers")
    ap.add_argument("--heldup", action="store_true", help="rules --timebest --longrun: held-up + good similar-track time")
    ap.add_argument("--strongrun", action="store_true", help="rules --timebest --longrun: good times in strong-pace races")
    ap.add_argument("--scen", type=int, default=1, help="pacebase: 1 strong, 2 one leader, 3 no leader")
    ap.add_argument("--where", default="", help="pacebase: comma-separated tracks")
    ap.add_argument("--checklist", action="store_true", help="rules: the race-reading checklist, automated")
    ap.add_argument("--lto", action="store_true", help="rules: last-time-out winners v the rest")
    ap.add_argument("--avgtimes", action="store_true", help="rules: average winning times at --course=")
    ap.add_argument("--longrun", action="store_true", help="rules --timebest: rule I over the years (careers)")
    ap.add_argument("--check", action="store_true", help="usshotsdl: coverage only")
    ap.add_argument("--short", action="store_true", help="rules --raceguide: one line a horse")
    ap.add_argument("--last7", action="store_true", help="rules --raceguide: every horse's last 7 times, and which it won in slow races")
    ap.add_argument("--everytrack", action="store_true", help="rules --raceguide --short: runs at any track, not just similar ones")
    ap.add_argument("--raceguide", action="store_true", help="rules: one page a race from our own times (--course= --time= --going= --day=)")
    ap.add_argument("--racetimes", action="store_true", help="rules: one race today, runners' recent times (--course= --time=)")
    ap.add_argument("--time", help="rules --racetimes: off time, e.g. 12:45")
    ap.add_argument("--timeweight", action="store_true", help="rules: good time carrying weight -> up in class")
    ap.add_argument("--alltrips", action="store_true", help="rules --stiffcompare: every trip band")
    ap.add_argument("--stiffcompare", action="store_true", help="rules: stiff tracks ~2m5f average winning times")
    ap.add_argument("--timeflags", action="store_true", help="rules: fast/average/slow race flags, stiff tracks")
    ap.add_argument("--dist", help="rules --avgtime: trip in furlongs, e.g. 21.7")
    ap.add_argument("--code", help="rules --avgtime: H hurdle, C chase, B bumper")
    ap.add_argument("--avgtime", action="store_true", help="rules: average winning time (--course --code --dist)")
    ap.add_argument("--timecheck", action="store_true", help="rules: are race times in the stored results")
    ap.add_argument("--tsrcheck", action="store_true", help="rules: how many stored results have Topspeed / RPR")
    ap.add_argument("--hotg3", action="store_true", help="rules: hot form, Grade 3 hurdles at stiff tracks")
    ap.add_argument("--byhurdles", action="store_true", help="rules --chsuits: chase debutants by hurdle runs")
    ap.add_argument("--chsuits", action="store_true", help="rules: chase debut + suits chasing (7 stiff tracks)")
    ap.add_argument("--chdebut", action="store_true", help="rules: first time over fences (galloping + sharp tracks)")
    ap.add_argument("--allyears", action="store_true", help="rules --nchase: every year 2016+, not just 2023+ racecards")
    ap.add_argument("--nchase", action="store_true", help="rules: novice chase quick switch + pedigree (stiff, 5/5)")
    ap.add_argument("--flattimes", action="store_true", help="rules: rule I time test on the Flat")
    ap.add_argument("--quality", action="store_true", help="rules --timebest: rule I split by the quality of the fast run")
    ap.add_argument("--bypace", action="store_true", help="rules --timebest: split time picks by today's predicted pace")
    ap.add_argument("--nonhcap", action="store_true", help="rules --missed: GB + Irish jumps non-handicaps, high grade shown on its own")
    ap.add_argument("--missed", action="store_true", help="rules: do the bookies miss pace or times the night before? (GB jumps handicaps)")
    ap.add_argument("--timebest", action="store_true", help="rules: best time figure in the race v the market")
    ap.add_argument("--baseline", action="store_true", help="rules --pacetest: sharp-track 8/1-20/1 baseline for rule H")
    ap.add_argument("--strong", action="store_true", help="rules --pacetest --refine: strong pace, held-up horses")
    ap.add_argument("--wonshorter", action="store_true", help="rules --pacetest: prominent + won over 2f+ shorter trip")
    ap.add_argument("--simrun", action="store_true", help="rules --pacetest: prominent + ran well in similar conditions")
    ap.add_argument("--refine", action="store_true", help="rules --pacetest: jumps no-leader prominent by track type + price")
    ap.add_argument("--loose", action="store_true", help="rules --pacetest: leader = led in 2+ of its last 6 runs")
    ap.add_argument("--pacetest", action="store_true", help="rules: does predicted race pace matter (by running style)")
    ap.add_argument("--flatbred", action="store_true", help="rules: flat-bred horses in novice hurdles (sharp tracks)")
    ap.add_argument("--sharp", action="store_true", help="rules --bestped: sharp/tight jumps tracks (14 test / 3 kept back)")
    ap.add_argument("--gallop", action="store_true", help="rules --bestped: galloping flat jumps tracks (9 test / 3 kept back)")
    ap.add_argument("--holdout", action="store_true", help="rules --bestped: final check on the 3 held-back tracks")
    ap.add_argument("--swing", action="store_true", help="rules --bestped: pedigree rank vs market rank")
    ap.add_argument("--youngped", action="store_true", help="rules: sire's stock good at stiff tracks early on")
    ap.add_argument("--bestped", action="store_true", help="rules: best pedigree in the race (Exeter + Chepstow)")
    ap.add_argument("--irish", action="store_true", help="rules --blind: the Irish tracks")
    ap.add_argument("--blind", action="store_true", help="rules: blind test at Kelso + Uttoxeter on soft")
    ap.add_argument("--proven", action="store_true", help="rules: novices proven on this type of track")
    ap.add_argument("--novices", action="store_true", help="rules: novice/maiden/bumper profiles at Exeter-type tracks")
    ap.add_argument("--clean", action="store_true", help="rules --pedigree: only races with stored racecards (2023+)")
    ap.add_argument("--pedigree", action="store_true", help="rules: pedigree tests (what the sire has produced)")
    ap.add_argument("--locked", action="store_true", help="rules: the two locked rules, races from 17 Dec 2026 only")
    ap.add_argument("--seven", action="store_true", help="rules: rule 7 (won two runs ago, beaten last time)")
    ap.add_argument("--six", action="store_true", help="rules: rule 6 (won from the front, held up and beaten, backed)")
    ap.add_argument("--five", action="store_true", help="rules: rule 5 (ridden out of its usual style last time)")
    ap.add_argument("--four", action="store_true", help="rules: rule 4 (well beaten last time - stiff track or not)")
    ap.add_argument("--three", action="store_true", help="rules: rule 3 (back to its track type)")
    ap.add_argument("--two", action="store_true", help="rules: rule 2 (hot form v2 at Exeter-type tracks)")
    ap.add_argument("--all", action="store_true", help="dartslive --card: every darts competition, not just the Worlds")
    ap.add_argument("--lag", default=None, help="dartsavg --combo / dartsover: leak check, days")
    ap.add_argument("--download", action="store_true", help="dartsstat: full Statorium download into darts.sqlite")
    ap.add_argument("--url", default=None, help="dartsprobe --mc: page to probe")
    ap.add_argument("--events", action="store_true", help="dartsmcdl: pass 2, every tournament's results page")
    ap.add_argument("--find", default=None, help="dartsprobe --mc: text to show the HTML around")
    ap.add_argument("--bf", action="store_true", help="dartsprobe: Betfair only")
    ap.add_argument("--to", default=None, help="dartsbfdl: end date YYYY-MM-DD")
    ap.add_argument("--look", action="store_true", help="dartsall: a few calls to see what the live API has in a match that we haven't kept (saves nothing)")
    ap.add_argument("--money", action="store_true", help="dartsmodus: how much money was there before the off, from what the paper bot has written down")
    ap.add_argument("--closing", action="store_true", help="tennisop: every Pinnacle closing line for 2026 singles (waits for the Challenger download)")
    ap.add_argument("--itf", action="store_true", help="tennisop --old: download Pinnacle's ITF prices for 2024 and 2025 (carries on where it stopped)")
    ap.add_argument("--calls", default=None, help="tennisop --old --itf: the most calls to use this time")
    ap.add_argument("--count", action="store_true", help="tennisop --closing: no downloading, just how many closing lines there are")
    ap.add_argument("--fetch", action="store_true", help="dartsall: download everything Statorium has that we haven't (resumes)")
    ap.add_argument("--first", default=None, help="dartsstat --download: first season year")
    ap.add_argument("--last", default=None, help="dartsstat --download: last season year")
    ap.add_argument("--extra", action="store_true", help="dartsbfdl: handicap/totals/180s markets for known darts events")
    ap.add_argument("--summary", action="store_true", help="dartsbfdl: report what is stored")
    ap.add_argument("--sweep", action="store_true", help="dartself: robustness sweep of the blend-vs-opening rule")
    ap.add_argument("--comm", default=None, help="formscan: Betfair commission, e.g. 0.02")
    ap.add_argument("--odds", action="store_true", help="statsprobe: check historical corner / card odds instead")
    ap.add_argument("--top5", action="store_true", help="gapmodel: only the 5 leagues with Understat xG")
    ap.add_argument("--quiet", action="store_true", help="dcmodel/ownmodel: don't send to Telegram")
    ap.add_argument("--only", default=None, help="fbedge: sections, e.g. market,luck,promoted,rest,ref")
    ap.add_argument("--at", default=None, help="valuetest: first (default), 10am or 60")
    ap.add_argument("--class3", action="store_true", help="mine: Class 3 handicaps only")
    ap.add_argument("--years", action="store_true", help="valuetest: year-by-year walk-forward on Betfair prices")
    ap.add_argument("--late", action="store_true", help="bfhistdl: last-10-minutes prices; steamers: late moves test")
    ap.add_argument("--bsp10", action="store_true", help="steamers: 10 minutes before vs BSP")
    ap.add_argument("--proxy", action="store_true", help="steamers: backed 10 min -> BSP, bet at BSP (upper bound)")
    ap.add_argument("--tracks", action="store_true", help="steamers: running style x track type + lay front-runners")
    ap.add_argument("--pace", action="store_true", help="steamers: pace of the race x running style")
    ap.add_argument("--holdup", action="store_true", help="steamers: held-up horses backed 10 min -> BSP, by track and pace")
    ap.add_argument("--shuffles", default=None, help="mine: number of luck-check runs")
    ap.add_argument("--send", action="store_true", help="picks --flat: also send to Telegram")
    ap.add_argument("--formlines", action="store_true", help="steamers: collateral form in Class 1-3/graded races")
    ap.add_argument("--high", action="store_true", help="valuetest: top-grade model (GB Class 1-3 only)")
    ap.add_argument("--low", action="store_true", help="valuetest: lower-grade model (GB Class 4-7 only)")
    ap.add_argument("--spgap", action="store_true", help="steamers: bookie SP vs BSP gap")
    ap.add_argument("--trackfit", action="store_true", help="steamers: what it takes to win at each course (score 0-6)")
    ap.add_argument("--trackbias", action="store_true", help="steamers: track cheat sheets + track-fit backtest")
    ap.add_argument("--rain", action="store_true", help="steamers: rain after the going was declared")
    ap.add_argument("--nr", action="store_true", help="steamers: non-runners changing the pace")
    ap.add_argument("--yardday", action="store_true", help="steamers: top trainers/jockeys through the day")
    ap.add_argument("--tenmin", action="store_true", help="steamers: momentum / take-price-or-BSP / rank moves at 10 min")
    ap.add_argument("--plot", action="store_true", help="steamers: plot jobs (hcap debut after poor runs + money)")
    ap.add_argument("--favdrift", action="store_true", help="steamers: 10am favourites that drift")
    ap.add_argument("--debug", action="store_true", help="novicechase: why Betfair names don't match")
    ap.add_argument("--prices", action="store_true", help="bspbot: status of the every-runner price log")
    ap.add_argument("--rules", action="store_true", help="replay: live picks re-judged under today's rules")
    ap.add_argument("--core", action="store_true", help="replay: live results split by Harry's core angle")
    ap.add_argument("--preview", action="store_true", help="picks: price the day with the current model, log nothing")
    ap.add_argument("--plan", action="store_true", help="bspbot: print + send today's plan only (no Betfair, no bets)")
    ap.add_argument("--day", default=None, help="results/picks: YYYY-MM-DD (picks: a past day, or several comma-separated)")
    ap.add_argument("command", choices=["sports", "scan", "dump", "inspect", "run", "settle", "report", "opscan", "racescan", "pacecheck", "histdl", "histreport", "bumpers", "careerdl", "factorindex", "card", "cardprobe", "cardsdl", "nightly", "bfhistdl", "oddsprobe", "oddsdl", "oldprobe", "olddl", "unders", "fbdl", "fbedge", "dcmodel", "ownmodel", "cornerprobe", "gapmodel", "motivation", "xgdl", "usshotsdl", "styleclash", "statsprobe", "formscan", "bffbdl", "anglelab", "venuesdl", "inplayscan", "tennisdl", "tennisscan", "bftennisdl", "hotunders", "tennisstyle", "tennismodel", "bbtest", "bbcheck", "apifprobe", "apifdl", "apifplayers", "mine", "picks", "valuetest", "valuefit", "moves", "steamers", "results", "replay", "bspbot", "weatherdl", "cricketdl", "bfcricketdl", "cricket", "dartsprobe", "dartsbfdl", "dartsmkt", "dartself", "dartsluck", "dartsmcdl", "dartsavg", "dartsform", "dartslive", "dartsover", "dartsstat", "dartsco", "darts180", "dartsw180", "dartsspread", "dartshco", "dartshcap", "dartspress", "dartsmom", "dartsodd", "dartsleg", "dartsop", "tennisop", "tennisitf", "tennisclash", "dartsworlds", "dartsall", "dartsmodus", "dartsmine", "bfsp", "novicechase", "bftest", "c45", "flr", "steam", "rules", "course", "cardnotes", "livetest", "atrprobe", "ownlive"])
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler("bbbot.log")],
    )
    cfg = Config()
    {"sports": cmd_sports, "scan": cmd_scan, "dump": cmd_dump, "inspect": cmd_inspect, "run": cmd_run, "settle": cmd_settle, "report": cmd_report, "opscan": cmd_opscan, "racescan": cmd_racescan, "pacecheck": cmd_pacecheck, "histdl": cmd_histdl, "histreport": cmd_histreport, "bumpers": cmd_bumpers, "careerdl": cmd_careerdl, "factorindex": cmd_factorindex, "card": cmd_card, "cardprobe": cmd_cardprobe, "cardsdl": cmd_cardsdl, "nightly": cmd_nightly, "bfhistdl": cmd_bfhistdl, "oddsprobe": cmd_oddsprobe, "oddsdl": cmd_oddsdl, "oldprobe": cmd_oldprobe, "olddl": cmd_olddl, "unders": cmd_unders, "fbdl": cmd_fbdl, "fbedge": cmd_fbedge, "dcmodel": cmd_dcmodel, "ownmodel": cmd_ownmodel, "cornerprobe": cmd_cornerprobe, "gapmodel": cmd_gapmodel, "motivation": cmd_motivation, "xgdl": cmd_xgdl, "usshotsdl": cmd_usshotsdl, "styleclash": cmd_styleclash, "statsprobe": cmd_statsprobe, "formscan": cmd_formscan, "bffbdl": cmd_bffbdl, "anglelab": cmd_anglelab, "venuesdl": cmd_venuesdl, "inplayscan": cmd_inplayscan, "tennisdl": cmd_tennisdl, "tennisscan": cmd_tennisscan, "bftennisdl": cmd_bftennisdl, "hotunders": cmd_hotunders, "tennisstyle": cmd_tennisstyle, "tennismodel": cmd_tennismodel, "bbtest": cmd_bbtest, "bbcheck": cmd_bbcheck, "apifprobe": cmd_apifprobe, "apifdl": cmd_apifdl, "apifplayers": cmd_apifplayers, "mine": cmd_mine, "picks": cmd_picks, "valuetest": cmd_valuetest, "valuefit": cmd_valuefit, "moves": cmd_moves, "steamers": cmd_steamers, "results": cmd_results, "replay": cmd_replay, "bspbot": cmd_bspbot, "weatherdl": cmd_weatherdl, "cricketdl": cmd_cricketdl, "bfcricketdl": cmd_bfcricketdl, "cricket": cmd_cricket, "dartsprobe": cmd_dartsprobe, "dartsbfdl": cmd_dartsbfdl, "dartsmkt": cmd_dartsmkt, "dartself": cmd_dartself, "dartsluck": cmd_dartsluck, "dartsmcdl": cmd_dartsmcdl, "dartsavg": cmd_dartsavg, "dartsform": cmd_dartsform, "dartslive": cmd_dartslive, "dartsover": cmd_dartsover, "dartsstat": cmd_dartsstat, "dartsco": cmd_dartsco, "darts180": cmd_darts180, "dartsw180": cmd_dartsw180, "dartsspread": cmd_dartsspread, "dartshco": cmd_dartshco, "dartshcap": cmd_dartshcap, "dartspress": cmd_dartspress, "dartsmom": cmd_dartsmom, "dartsodd": cmd_dartsodd, "dartsleg": cmd_dartsleg, "dartsop": cmd_dartsop, "tennisop": cmd_tennisop, "tennisitf": cmd_tennisitf, "tennisclash": cmd_tennisclash, "dartsworlds": cmd_dartsworlds, "dartsall": cmd_dartsall, "dartsmodus": cmd_dartsmodus, "dartsmine": cmd_dartsmine, "bfsp": cmd_bfsp, "novicechase": cmd_novicechase, "bftest": cmd_bftest, "c45": cmd_c45, "flr": cmd_flr, "steam": cmd_steam, "rules": cmd_rules, "course": cmd_course, "cardnotes": cmd_cardnotes, "livetest": cmd_livetest, "atrprobe": cmd_atrprobe, "ownlive": cmd_ownlive}[
        args.command
    ](cfg)


if __name__ == "__main__":
    main()
