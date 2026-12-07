"""SQLite record of every signal, decision and bet."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    bb_id TEXT PRIMARY KEY, received_at TEXT, label TEXT, raw TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, bb_id TEXT, at TEXT, action TEXT, reason TEXT,
    market_id TEXT, selection_id INTEGER, price REAL, ev REAL, stake REAL
);
CREATE TABLE IF NOT EXISTS bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, bb_id TEXT, placed_at TEXT, mode TEXT,
    market_id TEXT, selection_id INTEGER, runner TEXT, event TEXT,
    price REAL, stake REAL, p REAL, ev REAL, bet_id TEXT,
    result TEXT, profit REAL, settled_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS bets_sel ON bets(market_id, selection_id, mode);
CREATE TABLE IF NOT EXISTS league_stats (
    day TEXT, sport TEXT, scans INTEGER, credits INTEGER, games INTEGER, markets INTEGER,
    bf_markets INTEGER, alerts INTEGER, PRIMARY KEY (day, sport)
);
CREATE TABLE IF NOT EXISTS tracked (
    event_id TEXT PRIMARY KEY, sport TEXT, start TEXT
);
CREATE TABLE IF NOT EXISTS closing (
    event_id TEXT, outcome TEXT, p REAL, at TEXT, PRIMARY KEY (event_id, outcome)
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today_start() -> datetime:
    n = datetime.now(timezone.utc)
    return n.replace(hour=0, minute=0, second=0, microsecond=0)


class Ledger:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(bets)")}
        if "phase" not in cols:  # migrate existing databases
            self.db.execute("ALTER TABLE bets ADD COLUMN phase TEXT")
            self.db.commit()
        ccols = {r[1] for r in self.db.execute("PRAGMA table_info(closing)")}
        if "start" not in ccols:  # kick-off time, so a price last seen hours before KO isn't called a close
            self.db.execute("ALTER TABLE closing ADD COLUMN start TEXT")
            # one-off clean-up: OddsPapi handicap closes from before the main-line fix were stale prices
            self.db.execute("DELETE FROM closing WHERE event_id LIKE 'op-%|spreads|%'")
            self.db.commit()
        if "bf_ref" not in cols:  # 'market_id/selection_id' on Betfair, to settle without the Odds API
            self.db.execute("ALTER TABLE bets ADD COLUMN bf_ref TEXT")
            self.db.commit()

    def seen(self, bb_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM signals WHERE bb_id=?", (bb_id,)).fetchone() is not None

    def add_signal(self, bb_id: str, label: str, raw: dict) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO signals VALUES (?,?,?,?)", (bb_id, now_iso(), label, json.dumps(raw, default=str))
        )
        self.db.commit()

    def decide(self, bb_id, action, reason="", market_id=None, selection_id=None, price=None, ev=None, stake=None):
        self.db.execute(
            "INSERT INTO decisions (bb_id, at, action, reason, market_id, selection_id, price, ev, stake)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (bb_id, now_iso(), action, reason, market_id, selection_id, price, ev, stake),
        )
        self.db.commit()

    def already_bet(self, market_id: str, selection_id: int, mode: str) -> bool:
        return (
            self.db.execute(
                "SELECT 1 FROM bets WHERE market_id=? AND selection_id=? AND mode=?", (market_id, selection_id, mode)
            ).fetchone()
            is not None
        )

    def already_bf(self, bf_ref: str | None, mode: str) -> bool:
        """Same Betfair market+selection already alerted (catches one game listed twice by two feeds)."""
        return bool(bf_ref) and self.db.execute(
            "SELECT 1 FROM bets WHERE bf_ref=? AND mode=?", (bf_ref, mode)).fetchone() is not None

    def add_bet(self, **kw) -> None:
        kw.setdefault("placed_at", now_iso())
        cols = ",".join(kw)
        self.db.execute(f"INSERT INTO bets ({cols}) VALUES ({','.join('?' * len(kw))})", tuple(kw.values()))
        self.db.commit()

    def today_totals(self, mode: str) -> tuple[float, int, float]:
        """(staked today, bets today, settled profit today) for this mode."""
        since = today_start().isoformat()
        r = self.db.execute(
            "SELECT COALESCE(SUM(stake),0) s, COUNT(*) n FROM bets WHERE mode=? AND placed_at>=?", (mode, since)
        ).fetchone()
        p = self.db.execute(
            "SELECT COALESCE(SUM(profit),0) FROM bets WHERE mode=? AND settled_at>=?", (mode, since)
        ).fetchone()[0]
        return float(r["s"]), int(r["n"]), float(p)

    def unsettled(self):
        return self.db.execute("SELECT * FROM bets WHERE result IS NULL").fetchall()

    def settle(self, row_id: int, result: str, profit: float) -> None:
        self.db.execute(
            "UPDATE bets SET result=?, profit=?, settled_at=? WHERE id=?", (result, profit, now_iso(), row_id)
        )
        self.db.commit()

    def report(self, mode: str | None = None):
        q = (
            "SELECT mode, COUNT(*) n, SUM(stake) staked, SUM(COALESCE(profit,0)) pnl,"
            " SUM(CASE WHEN result IS NOT NULL THEN 1 ELSE 0 END) settled,"
            " SUM(CASE WHEN result IS NOT NULL THEN stake ELSE 0 END) settled_staked,"
            " AVG(ev) avg_ev FROM bets"
        )
        args: tuple = ()
        if mode:
            q += " WHERE mode=?"
            args = (mode,)
        q += " GROUP BY mode"
        return self.db.execute(q, args).fetchall()

    # ---- closing line (last Pinnacle fair price seen before kick-off) ----
    def record_closing(self, event_id: str, probs: dict[str, float], start: datetime | None = None) -> None:
        st = start.isoformat() if start else None
        for oc, p in probs.items():
            self.db.execute(
                "INSERT INTO closing (event_id, outcome, p, at, start) VALUES (?,?,?,?,?)"
                " ON CONFLICT(event_id, outcome) DO UPDATE SET p=excluded.p, at=excluded.at,"
                " start=COALESCE(excluded.start, closing.start)",
                (event_id, oc, p, now_iso(), st),
            )
        self.db.commit()

    STALE_CLOSE_MIN = 90

    def _close_p(self, event_id: str, outcome: str) -> float | None:
        """Closing prob, or None if the game has started but our last price was taken long before KO
        (the market stopped being tracked - not a real close)."""
        c = self.db.execute("SELECT p, at, start FROM closing WHERE event_id=? AND outcome=?",
                            (event_id, outcome)).fetchone()
        if not c:
            return None
        if c["start"]:
            start = datetime.fromisoformat(c["start"])
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            at = datetime.fromisoformat(c["at"])
            if datetime.now(timezone.utc) > start and at < start - timedelta(minutes=self.STALE_CLOSE_MIN):
                return None
        return c["p"]

    def clv(self, mode: str | None = None) -> tuple[int, float]:
        """(bets with a closing price, average CLV). CLV = your price x closing fair prob - 1."""
        rows = self.db.execute("SELECT bb_id, price, mode FROM bets").fetchall()
        vals = []
        for r in rows:
            if mode and r["mode"] != mode:
                continue
            parts = (r["bb_id"] or "").split(":")
            if len(parts) < 2:
                continue
            cp = self._close_p(parts[0], parts[1])
            if cp:
                vals.append(r["price"] * cp - 1)
        return len(vals), (sum(vals) / len(vals) if vals else 0.0)

    # ---- games with alerts: keep their closing price up to date even while the bot sleeps ----
    def track_event(self, event_id: str, sport: str, start: datetime) -> None:
        self.db.execute("INSERT OR IGNORE INTO tracked VALUES (?,?,?)", (event_id, sport, start.isoformat()))
        self.db.commit()

    def tracked_due(self, window_min: float) -> dict[str, set[str]]:
        """{sport: {event_ids}} for alerted games starting within window_min. Prunes started games."""
        now = datetime.now(timezone.utc)
        self.db.execute("DELETE FROM tracked WHERE start < ?", ((now - timedelta(hours=1)).isoformat(),))
        self.db.commit()
        out: dict[str, set[str]] = {}
        for r in self.db.execute("SELECT * FROM tracked").fetchall():
            start = datetime.fromisoformat(r["start"])
            if now < start <= now + timedelta(minutes=window_min):
                out.setdefault(r["sport"], set()).add(r["event_id"])
        return out

    # ---- per-league scoreboard ----
    def add_league_stats(self, sport: str, credits: int, games: int, markets: int, bf_markets: int,
                         alerts: int) -> None:
        day = datetime.now(timezone.utc).date().isoformat()
        self.db.execute(
            "INSERT INTO league_stats VALUES (?,?,1,?,?,?,?,?) ON CONFLICT(day, sport) DO UPDATE SET"
            " scans=scans+1, credits=credits+excluded.credits, games=max(games, excluded.games),"
            " markets=markets+excluded.markets, bf_markets=bf_markets+excluded.bf_markets,"
            " alerts=alerts+excluded.alerts",
            (day, sport, credits, games, markets, bf_markets, alerts),
        )
        self.db.commit()

    def league_board(self, days: int = 7) -> list[dict]:
        since = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
        rows = self.db.execute(
            "SELECT sport, SUM(scans) scans, SUM(credits) credits, SUM(markets) markets,"
            " SUM(bf_markets) bf, SUM(alerts) alerts FROM league_stats WHERE day>=? GROUP BY sport",
            (since,),
        ).fetchall()
        board = {r["sport"]: {"sport": r["sport"], "scans": r["scans"], "credits": r["credits"] or 0,
                              "bf_pct": (r["bf"] / r["markets"] * 100) if r["markets"] else 0.0,
                              "alerts": r["alerts"] or 0, "clv_n": 0, "clv": 0.0, "pnl": 0.0}
                 for r in rows}
        # CLV + P&L per league from logged alerts
        bets = self.db.execute(
            "SELECT bb_id, price, event, profit FROM bets WHERE mode='alert' AND placed_at>=?", (since,)
        ).fetchall()
        sums: dict[str, list[float]] = {}
        for b in bets:
            sport = (b["event"] or "").split("|", 1)[0]
            if sport not in board:
                continue
            board[sport]["pnl"] += b["profit"] or 0.0
            parts = (b["bb_id"] or "").split(":")
            if len(parts) < 2:
                continue
            cp = self._close_p(parts[0], parts[1])
            if cp:
                sums.setdefault(sport, []).append(b["price"] * cp - 1)
        for sport, vals in sums.items():
            board[sport]["clv_n"] = len(vals)
            board[sport]["clv"] = sum(vals) / len(vals)
        return sorted(board.values(), key=lambda x: (-x["alerts"], -x["credits"]))

    def clv_by_phase(self, mode: str = "alert") -> dict[str, tuple[int, float]]:
        """{phase: (n, avg CLV)} - did alerts before or after team news beat the close?"""
        out: dict[str, list[float]] = {}
        for r in self.db.execute("SELECT bb_id, price, phase FROM bets WHERE mode=?", (mode,)).fetchall():
            parts = (r["bb_id"] or "").split(":")
            if len(parts) < 2:
                continue
            cp = self._close_p(parts[0], parts[1])
            if cp:
                out.setdefault(r["phase"] or "untagged", []).append(r["price"] * cp - 1)
        return {k: (len(v), sum(v) / len(v)) for k, v in out.items()}

    def placed_vs_expected(self, mode: str) -> tuple[int, int, float]:
        """(settled, actually placed/won, expected by the model's own probabilities)."""
        r = self.db.execute(
            "SELECT COUNT(*) n, SUM(CASE WHEN result='WINNER' THEN 1 ELSE 0 END) w, SUM(p) e FROM bets"
            " WHERE mode=? AND result IN ('WINNER','LOSER')", (mode,)).fetchone()
        return int(r["n"] or 0), int(r["w"] or 0), float(r["e"] or 0.0)

    def recent_alerts(self, limit: int = 15, mode: str = "alert") -> list[dict]:
        """Latest alerts with their closing-line value (None until a closing price exists)."""
        q = ("SELECT b.bb_id, b.placed_at, b.event, b.runner, b.price, b.result, b.profit, b.phase FROM bets b"
             " WHERE b.mode = ? ORDER BY b.placed_at DESC LIMIT ?")
        out = []
        for r in self.db.execute(q, (mode, limit)).fetchall():
            parts = (r["bb_id"] or "").split(":")
            close_p = self._close_p(parts[0], parts[1]) if len(parts) >= 2 else None
            out.append({
                "when": r["placed_at"][5:16].replace("T", " "),
                "game": (r["event"] or "").split("|", 1)[-1],
                "bet": r["runner"],
                "price": r["price"],
                "close_fair": (1 / close_p) if close_p else None,
                "clv": (r["price"] * close_p - 1) if close_p else None,
                "result": r["result"] or "pending",
                "profit": r["profit"],
                "phase": r["phase"],
            })
        return out

    def dead_leagues(self, min_credits: int, days: int = 7) -> set[str]:
        return {r["sport"] for r in self.league_board(days) if r["alerts"] == 0 and r["credits"] >= min_credits}

    def reject_reasons(self):
        return self.db.execute(
            "SELECT reason, COUNT(*) n FROM decisions WHERE action='skip' GROUP BY reason ORDER BY n DESC"
        ).fetchall()
