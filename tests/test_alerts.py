from datetime import datetime, timedelta, timezone

import pytest

from bbbot.alerts import exchange_alerts, min_odds_for_edge, record_alert, result_from_score, settle_alerts
from bbbot.config import Config
from bbbot.ledger import Ledger
from bbbot.pricing import ev_after_commission
from bbbot.scanner import build_ref

NOW = datetime.now(timezone.utc)


def _ev(bf=(2.40, 3.55, 3.85), bf_age=30, pin_age=20, start_in_h=3):
    def ts(age):
        return (NOW - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")

    def mk(prices, age):
        return [{"key": "h2h", "last_update": ts(age), "outcomes": [
            {"name": "Hull City", "price": prices[0]}, {"name": "Draw", "price": prices[1]},
            {"name": "Stoke City", "price": prices[2]}]}]
    return {"id": "ev9", "sport_key": "soccer_efl_champ", "home_team": "Hull City", "away_team": "Stoke City",
            "commence_time": (NOW + timedelta(hours=start_in_h)).isoformat().replace("+00:00", "Z"),
            "bookmakers": [
                {"key": "pinnacle", "title": "Pinnacle", "markets": mk((2.10, 3.50, 3.80), pin_age)},
                {"key": "betfair_ex_uk", "title": "Betfair", "markets": mk(bf, bf_age)},
            ]}


def _cfg(tmp_path):
    c = Config()
    c.mode = "alert"
    c.db_path = str(tmp_path / "a.sqlite")
    c.paper_bankroll = 1000
    return c


def test_min_odds_is_exact_threshold():
    p, c = 0.465, 0.02
    o = min_odds_for_edge(p, 0.03, c)
    assert ev_after_commission(p, o, c) == pytest.approx(0.03)


def test_alert_found_with_text(tmp_path):
    cfg = _cfg(tmp_path)
    alerts = exchange_alerts([build_ref(_ev(), "pinnacle")], cfg)
    assert [a.outcome for a in alerts] == ["home"]
    a = alerts[0]
    assert a.min_odds < a.price and a.stake > 0
    t = a.text()
    assert "BACK Hull City @ 2.40" in t and "or better" in t


def test_stale_exchange_or_pinnacle_skipped(tmp_path):
    cfg = _cfg(tmp_path)
    assert exchange_alerts([build_ref(_ev(bf_age=600), "pinnacle")], cfg) == []
    assert exchange_alerts([build_ref(_ev(pin_age=600), "pinnacle")], cfg) == []


def test_record_settle_and_clv(tmp_path):
    cfg = _cfg(tmp_path)
    led = Ledger(cfg.db_path)
    ref = build_ref(_ev(), "pinnacle")
    a = exchange_alerts([ref], cfg)[0]
    assert record_alert(led, a) is True
    assert record_alert(led, a) is False  # no duplicate
    led.record_closing(ref.event_id, ref.probs)

    class Api:
        def scores(self, sport, days_from=3):
            return [{"id": "ev9", "completed": True, "home_team": "Hull City", "away_team": "Stoke City",
                     "scores": [{"name": "Hull City", "score": "2"}, {"name": "Stoke City", "score": "1"}]}]

    assert settle_alerts(led, Api(), 0.02) == 1
    row = led.report("alert")[0]
    assert row["pnl"] > 0
    n, clv = led.clv("alert")
    assert n == 1 and clv > 0


def test_result_from_score():
    g = {"completed": True, "home_team": "A", "away_team": "B",
         "scores": [{"name": "A", "score": "1"}, {"name": "B", "score": "1"}]}
    assert result_from_score(g) == "draw"
    assert result_from_score({**g, "completed": False}) is None


def _nba(home_price=2.30, bf_home=2.60):
    ts = (NOW - timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
    def mk(h, a):
        return [{"key": "h2h", "last_update": ts, "outcomes": [
            {"name": "Lakers", "price": h}, {"name": "Celtics", "price": a}]}]
    return {"id": "nba1", "sport_key": "basketball_nba", "home_team": "Lakers", "away_team": "Celtics",
            "commence_time": (NOW + timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
            "bookmakers": [{"key": "pinnacle", "markets": mk(home_price, 1.66)},
                           {"key": "betfair_ex_uk", "markets": mk(bf_home, 1.60)}]}


def test_two_way_sport(tmp_path):
    cfg = _cfg(tmp_path)
    r = build_ref(_nba(), "pinnacle")
    assert set(r.probs) == {"home", "away"} and sum(r.probs.values()) == pytest.approx(1)
    alerts = exchange_alerts([r], cfg)
    assert [a.outcome for a in alerts] == ["home"]
    assert "Basketball › Moneyline" in alerts[0].text()
    led = Ledger(cfg.db_path)
    assert record_alert(led, alerts[0])


def test_smart_polling_and_all_sports(tmp_path, monkeypatch):
    from bbbot.scanner import Scanner

    cfg = _cfg(tmp_path)
    cfg.sport_keys = ["all"]
    cfg.exclude_sports = ["cricket"]

    class Api:
        def sports(self):
            return [{"key": "basketball_nba", "active": True, "has_outrights": False},
                    {"key": "soccer_efl_champ", "active": True, "has_outrights": False},
                    {"key": "golf_masters_winner", "active": True, "has_outrights": True},
                    {"key": "cricket_test_match", "active": True, "has_outrights": False}]

        def events(self, sp):
            hours = {"basketball_nba": 1, "soccer_efl_champ": 10}[sp]
            return [{"commence_time": (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()}]

    monkeypatch.setattr("bbbot.scanner.time.sleep", lambda s: None)
    sc = Scanner(cfg, None, Api())
    assert sc.sport_list() == ["basketball_nba", "soccer_efl_champ"]
    assert set(sc.due_sports()) == {"basketball_nba", "soccer_efl_champ"}
    import time as _t
    sc._last_fetch = {"basketball_nba": _t.time() - 130, "soccer_efl_champ": _t.time() - 130}
    # NBA tips off within 90 min -> fast (120s) -> due; Championship 10h away -> slow (900s) -> not due
    assert sc.due_sports() == ["basketball_nba"]


def test_active_hours():
    c = Config()
    c.active_hours = "08-23"
    assert c.in_active_hours(datetime(2026, 1, 1, 12)) and not c.in_active_hours(datetime(2026, 1, 1, 23))
    c.active_hours = "22-02"
    assert c.in_active_hours(datetime(2026, 1, 1, 1)) and not c.in_active_hours(datetime(2026, 1, 1, 12))
    c.active_hours = ""
    assert c.in_active_hours()


def test_telegram_commands_only_from_owner(monkeypatch):
    from bbbot import notify

    class R:
        def json(self):
            return {"result": [
                {"update_id": 1, "message": {"chat": {"id": 42}, "text": "/off"}},
                {"update_id": 2, "message": {"chat": {"id": 999}, "text": "/on"}},
                {"update_id": 3, "message": {"chat": {"id": 42}, "text": "hello"}},
            ]}
    monkeypatch.setattr(notify.requests, "get", lambda *a, **k: R())
    n = notify.Notifier("tok", "42")
    n.pending = ["/status"]
    assert n.commands() == ["/status", "/off"]
    assert n._offset == 4


def _multi():
    ts = (NOW - timedelta(seconds=10)).isoformat().replace("+00:00", "Z")
    def mk(totals, spreads, alt_line=False):
        line = 2.75 if alt_line else 2.5
        return [
            {"key": "h2h", "last_update": ts, "outcomes": [
                {"name": "Hull City", "price": 2.1}, {"name": "Draw", "price": 3.5}, {"name": "Stoke City", "price": 3.8}]},
            {"key": "totals", "last_update": ts, "outcomes": [
                {"name": "Over", "price": totals[0], "point": line}, {"name": "Under", "price": totals[1], "point": line}]},
            {"key": "spreads", "last_update": ts, "outcomes": [
                {"name": "Hull City", "price": spreads[0], "point": -0.5},
                {"name": "Stoke City", "price": spreads[1], "point": 0.5}]},
        ]
    return {"id": "evM", "sport_key": "soccer_efl_champ", "home_team": "Hull City", "away_team": "Stoke City",
            "commence_time": (NOW + timedelta(hours=3)).isoformat().replace("+00:00", "Z"),
            "bookmakers": [
                {"key": "pinnacle", "markets": mk((1.95, 1.95), (2.10, 1.80))},
                {"key": "betfair_ex_uk", "markets": mk((2.20, 1.75), (2.12, 1.80))},
                {"key": "williamhill", "markets": mk((2.30, 1.60), (2.0, 1.8), alt_line=True)},
            ]}


def test_totals_and_spreads(tmp_path):
    from bbbot.scanner import build_refs

    cfg = _cfg(tmp_path)
    refs = {r.market: r for r in build_refs(_multi(), "pinnacle")}
    assert set(refs) == {"h2h", "totals", "spreads"}
    t = refs["totals"]
    assert t.line == 2.5 and t.key == "evM|totals|2.5"
    assert {b for b, _, _ in t.softs} == {"betfair_ex_uk"}  # WH has 2.75 line -> not compared
    s = refs["spreads"]
    assert s.line == -0.5 and s.selection("home") == "Hull City -0.5" and s.selection("away") == "Stoke City +0.5"

    alerts = exchange_alerts(list(refs.values()), cfg)
    over = [a for a in alerts if a.ref.market == "totals"]
    assert [a.outcome for a in over] == ["over"]
    assert "BACK Over 2.5 @ 2.20" in over[0].text() and "Over/Under 2.5 Goals" in over[0].text()

    led = Ledger(cfg.db_path)
    assert record_alert(led, over[0])
    led.record_closing(t.key, t.probs)

    class Api:
        def scores(self, sport, days_from=3):
            return [{"id": "evM", "completed": True, "home_team": "Hull City", "away_team": "Stoke City",
                     "scores": [{"name": "Hull City", "score": "2"}, {"name": "Stoke City", "score": "1"}]}]

    assert settle_alerts(led, Api(), 0.02) == 1  # 3 goals > 2.5 -> over wins
    assert led.report("alert")[0]["pnl"] > 0
    assert led.clv("alert")[0] == 1


def test_quarter_lines_skipped():
    from bbbot.scanner import _is_half
    assert _is_half(2.5) and _is_half(-0.5) and _is_half(-1.5)
    assert not _is_half(2.25) and not _is_half(2.0) and not _is_half(-0.75)


def test_weekend_hours():
    c = Config()
    c.active_hours, c.active_hours_weekend = "17-22", "10-22"
    mon_noon, sat_noon = datetime(2026, 12, 7, 12), datetime(2026, 12, 12, 12)
    assert not c.in_active_hours(mon_noon) and c.in_active_hours(sat_noon)
    assert c.in_active_hours(datetime(2026, 12, 7, 18)) and not c.in_active_hours(datetime(2026, 12, 12, 22))
    assert not c.in_active_hours(datetime(2026, 12, 13, 9))


def test_news_phase_tagging_and_filter(tmp_path):
    from bbbot.alerts import news_phase
    import time as _t

    now = _t.time()
    soon = datetime.fromtimestamp(now + 30 * 60, tz=timezone.utc)
    later = datetime.fromtimestamp(now + 3 * 3600, tz=timezone.utc)
    assert news_phase("soccer_epl", soon, now) == "after"
    assert news_phase("soccer_epl", later, now) == "before"
    assert news_phase("tennis_atp_x", later, now) == "n/a"

    cfg = _cfg(tmp_path)
    ref = build_ref(_ev(), "pinnacle")  # kicks off in 3h -> before line-ups
    a = exchange_alerts([ref], cfg)[0]
    assert a.phase == "before" and "Before line-ups" in a.text()
    led = Ledger(cfg.db_path)
    record_alert(led, a)
    led.record_closing(ref.key, ref.probs)
    assert set(led.clv_by_phase()) == {"before"}
    cfg.after_news_only = True
    assert exchange_alerts([ref], cfg) == []
