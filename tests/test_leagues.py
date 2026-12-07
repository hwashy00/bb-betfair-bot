import time
from datetime import datetime, timedelta, timezone

from bbbot.config import Config
from bbbot.ledger import Ledger
from bbbot.scanner import Scanner


def test_league_board_and_dead(tmp_path):
    led = Ledger(str(tmp_path / "l.sqlite"))
    for _ in range(10):
        led.add_league_stats("soccer_chile_campeonato", 3, 4, 12, 10, 0)
        led.add_league_stats("basketball_nba", 1, 8, 8, 8, 0)
        led.add_league_stats("soccer_epl", 30, 10, 30, 30, 0)
    led.add_league_stats("soccer_chile_campeonato", 3, 4, 12, 10, 2)
    led.add_bet(bb_id="evC:draw:1", mode="alert", market_id="evC", selection_id=1, runner="The Draw",
                event="soccer_chile_campeonato|A v B", price=4.1, stake=2, p=0.26, ev=0.05, profit=6.0,
                result="WINNER")
    led.record_closing("evC", {"home": 0.4, "draw": 0.27, "away": 0.33})
    board = {b["sport"]: b for b in led.league_board(7)}
    chile = board["soccer_chile_campeonato"]
    assert chile["alerts"] == 2 and chile["credits"] == 33 and chile["clv_n"] == 1
    assert round(chile["clv"], 3) == round(4.1 * 0.27 - 1, 3)
    assert 80 < chile["bf_pct"] < 85 and chile["pnl"] == 6.0
    assert led.dead_leagues(min_credits=100) == {"soccer_epl"}  # NBA only 10 credits so far


def test_dead_league_polled_once_a_day(tmp_path):
    cfg = Config()
    cfg.sport_keys = ["soccer_epl", "soccer_chile_campeonato"]
    cfg.lookahead_hours, cfg.fast_window_min, cfg.fast_poll_seconds = 4, 120, 120

    class Api:
        def events(self, sp):
            return [{"commence_time": (datetime.now(timezone.utc) + timedelta(minutes=60)).isoformat()}]

    sc = Scanner(cfg, None, Api())
    sc.dead = {"soccer_epl"}
    sc._last_fetch = {"soccer_epl": time.time() - 600, "soccer_chile_campeonato": time.time() - 600}
    assert sc.due_sports() == ["soccer_chile_campeonato"]


def test_tracked_due(tmp_path):
    led = Ledger(str(tmp_path / "t.sqlite"))
    now = datetime.now(timezone.utc)
    led.track_event("soon", "basketball_nba", now + timedelta(minutes=30))
    led.track_event("later", "basketball_nba", now + timedelta(hours=3))
    led.track_event("old", "icehockey_nhl", now - timedelta(hours=2))
    led.track_event("soon", "basketball_nba", now + timedelta(minutes=30))  # duplicate ignored
    assert led.tracked_due(45) == {"basketball_nba": {"soon"}}
    assert led.db.execute("SELECT COUNT(*) FROM tracked").fetchone()[0] == 2  # 'old' pruned


def test_recent_alerts_clv(tmp_path):
    led = Ledger(str(tmp_path / "a.sqlite"))
    led.add_bet(bb_id="ev1:draw:1", mode="alert", market_id="ev1", selection_id=1, runner="The Draw",
                event="soccer_chile_campeonato|O'Higgins v Coquimbo", price=4.1, stake=2, p=0.26, ev=0.07)
    led.add_bet(bb_id="ev2|totals|2.5:over:2", mode="alert", market_id="ev2|totals|2.5", selection_id=3,
                runner="Over 2.5", event="soccer_epl|A v B", price=2.2, stake=3, p=0.5, ev=0.07)
    led.record_closing("ev1", {"home": 0.4, "draw": 0.27, "away": 0.33})
    rows = {r["bet"]: r for r in led.recent_alerts()}
    assert round(rows["The Draw"]["clv"], 3) == round(4.1 * 0.27 - 1, 3)
    assert rows["Over 2.5"]["clv"] is None


def test_stale_close_is_not_a_close(tmp_path):
    from datetime import datetime, timedelta, timezone

    from bbbot.ledger import Ledger

    led = Ledger(str(tmp_path / "c.sqlite"))
    start = datetime.now(timezone.utc) - timedelta(minutes=10)  # game kicked off 10 min ago
    led.record_closing("ev1", {"home": 0.5}, start)
    # pretend that price was last updated 3 hours before kick-off
    led.db.execute("UPDATE closing SET at=?", ((start - timedelta(hours=3)).isoformat(),))
    led.db.commit()
    assert led._close_p("ev1", "home") is None
    led.record_closing("ev1", {"home": 0.5}, start)  # fresh update
    assert led._close_p("ev1", "home") == 0.5
