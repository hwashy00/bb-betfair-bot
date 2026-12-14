"""Darts LEG HANDICAP live paper test - test mode only: nothing is ever bet.

Backtest (dartshcap, 2024+): when the handicap price on Betfair was 10%+ better than the handicap price worked out
from the match odds, the favourite's line won far more than its price said (A/E 1.29 at 10%, 1.66 at 20%) - but
that used LAST TRADED prices, which can be stale. This checks it on real back prices, live.

Runs inside `dartslive` (same loop, every POLL): for each watched match-odds market it looks up the event's
HANDICAP / SET HANDICAP and CORRECT SCORE markets once (correct score gives the format, first to N legs - or N sets
in a sets match like the Worlds, each set first to 3 legs), then each pass:
  favourite's chance from the match odds (last traded, both sides) -> chance of every score (independent legs,
  which matched real scores closely in the backtest) -> fair price of every handicap line
  -> record (dh_alert) any half-line with a BACK price 1.5-3.0 at >= EDGE_LOG x fair; Telegram at >= EDGE_ALERT.
Keeps the last pre-play back price of recorded lines until in-play; settles from the closed handicap market.
Everything in darts.sqlite, never history.sqlite."""
from __future__ import annotations

import logging
import re
from datetime import datetime

from .dartself import norm
from .dartshcap import cover, score_probs, set_probs

log = logging.getLogger(__name__)

EDGE_LOG = 1.05
EDGE_ALERT = 1.10
# sets: backtest (510 matches) showed no edge at 5-10% (A/E 1.00 / 0.98), only 20%+ looked any good (40 bets,
# A/E 1.29), and the maths has middle favourites' matches too close -> log from 10%, Telegram only at 20%+
SETS_LOG, SETS_ALERT = 1.10, 1.20
LO, HI = 1.5, 3.0   # main lines only, as backtested
_CS = re.compile(r"(\d+)\s*-\s*(\d+)\s*$")


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS dh_alert (market_id TEXT, sel INTEGER, hc REAL, day TEXT, event TEXT,
                  name TEXT, fav INTEGER, first_to INTEGER, p_fav REAL, our_p REAL, fair REAL, back REAL,
                  back_size REAL, edge REAL, telegram INTEGER, alert_at TEXT, pre_back REAL, pre_at TEXT,
                  inplay_at TEXT, result INTEGER, settled_at TEXT, PRIMARY KEY (market_id, sel, hc))""")
    cols = {r[1] for r in db.execute("PRAGMA table_info(dh_alert)")}
    if "unit" not in cols:
        db.execute("ALTER TABLE dh_alert ADD COLUMN unit TEXT")  # 'legs' or 'sets'
    db.commit()


def fetch_side_markets(bf, event_ids: list[str]) -> dict[str, dict]:
    """event id -> {"hc": legs handicap (market_id, [(sel, name)]), "shc": SET handicap, "n": first-to (legs, or
    sets in a sets match) from the correct score, "sets": True if any set market is up}."""
    out: dict[str, dict] = {}
    if not event_ids:
        return out
    f = bf.filters
    for i in range(0, len(event_ids), 40):
        cats = bf.client.betting.list_market_catalogue(
            filter=f.market_filter(event_ids=event_ids[i:i + 40]),
            market_projection=["EVENT", "RUNNER_DESCRIPTION"], max_results=1000)
        for c in cats:
            ev = c.event.id if c.event else None
            if not ev:
                continue
            d = out.setdefault(ev, {"hc": None, "shc": None, "n": None, "sets": False})
            name = (c.market_name or "").strip().lower()
            if name == "set handicap":
                d["shc"] = (c.market_id, [(r.selection_id, r.runner_name) for r in c.runners])
            if "set" in name:
                d["sets"] = True
            elif name == "handicap":
                d["hc"] = (c.market_id, [(r.selection_id, r.runner_name) for r in c.runners])
            elif name == "correct score":
                ns = [int(m.group(1)) for r in c.runners if (m := _CS.search(r.runner_name or ""))]
                d["n"] = max(ns) if ns else None
    return out


class HcapWatch:
    def __init__(self, bf, db, note, side_fn=None, books_fn=None):
        from .dartslive import fetch_books
        self.db, self.note = db, note
        self.side_fn = side_fn or (lambda ids: fetch_side_markets(bf, ids))
        self.books_fn = books_fn or (lambda ids: fetch_books(bf, ids))
        self.side: dict[str, dict] = {}   # event id -> side markets (looked up once)
        self.done: set[str] = set()       # handicap markets gone in-play / closed
        ensure(db)

    def step(self, now: datetime, watch: dict, mo_books: dict) -> int:
        """watch = dartslive's match-odds watch list, mo_books = this pass's match-odds books."""
        live = [m for mid, m in watch.items() if not m.get("done") and mo_books.get(mid)
                and mo_books[mid]["status"] == "OPEN" and not mo_books[mid]["inplay"] and m.get("event_id")]
        new_ev = sorted({m["event_id"] for m in live} - set(self.side))
        if new_ev:
            try:
                got = self.side_fn(new_ev)
            except Exception as e:  # noqa: BLE001
                log.warning("darts handicap lookup failed: %s", e)
                got = {}
            for ev in new_ev:
                self.side[ev] = got.get(ev, {"hc": None, "shc": None, "n": None, "sets": False})
        todo = []
        for m in live:
            s = self.side.get(m["event_id"])
            if not s or not s.get("n"):
                continue
            if s["sets"]:
                if s.get("shc") and s["n"] <= 7:
                    todo.append((m, s["shc"], s["n"], "sets"))
            elif s.get("hc") and s["n"] > 4:
                todo.append((m, s["hc"], s["n"], "legs"))
        todo = [t for t in todo if t[1][0] not in self.done]
        hc_ids = [t[1][0] for t in todo]
        books = self.books_fn(hc_ids) if hc_ids else {}
        new = 0
        for m, hc, n, unit in todo:
            hb = books.get(hc[0])
            if not hb:
                continue
            if hb["status"] == "CLOSED" or hb["inplay"]:
                self._inplay(hc[0], now)
                self.done.add(hc[0])
                continue
            if hb["status"] == "OPEN":
                new += self._price(now, m, mo_books[m["market_id"]], hc, n, unit, hb)
        self._settle()
        return new

    def _price(self, now, m, mob, hc, n, unit, hb) -> int:
        (s0, n0), (s1, n1) = m["runners"]
        r0, r1 = mob["runners"].get(s0), mob["runners"].get(s1)
        if not r0 or not r1 or not r0.get("ltp") or not r1.get("ltp"):
            return 0
        i0, i1 = 1 / r0["ltp"], 1 / r1["ltp"]
        p0 = i0 / (i0 + i1)
        fav_name = norm(n0 if p0 >= 0.5 else n1)
        p_fav = max(p0, 1 - p0)
        dist = set_probs(p_fav, n) if unit == "sets" else score_probs(p_fav, n)
        names = dict(hc[1])
        mid = hc[0]
        new = 0
        for key, r in hb["runners"].items():
            if not isinstance(key, tuple):
                continue
            sel, line = key
            if r.get("status") not in (None, "ACTIVE") or line % 1 == 0:
                continue
            name = names.get(sel, "")
            is_fav = norm(name) == fav_name
            back = r.get("back")
            self.db.execute("UPDATE dh_alert SET pre_back = ?, pre_at = ? WHERE market_id = ? AND sel = ? AND hc = ?",
                            (back, now.isoformat(timespec="seconds"), mid, sel, line))
            if not back or not (LO <= back <= HI):
                continue
            ours = cover(dist, line, is_fav)
            edge = back * ours
            log_at, alert_at = (SETS_LOG, SETS_ALERT) if unit == "sets" else (EDGE_LOG, EDGE_ALERT)
            if ours <= 0 or edge < log_at:
                continue
            if self.db.execute("SELECT 1 FROM dh_alert WHERE market_id = ? AND sel = ? AND hc = ?",
                               (mid, sel, line)).fetchone():
                continue
            tele = int(edge >= alert_at)
            self.db.execute("""INSERT INTO dh_alert (market_id, sel, hc, day, event, name, fav, first_to, p_fav,
                               our_p, fair, back, back_size, edge, telegram, alert_at, pre_back, pre_at, unit)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (mid, sel, line, now.date().isoformat(), m["event"], name, int(is_fav), n, p_fav, ours,
                             1 / ours, back, r.get("size"), edge, tele, now.isoformat(timespec="seconds"), back,
                             now.isoformat(timespec="seconds"), unit))
            new += 1
            if tele:
                mo_price = r0["ltp"] if norm(n0) == norm(name) else r1["ltp"]
                self.note.send(
                    f"📐 DARTS {'SET ' if unit == 'sets' else ''}handicap paper (test - no bet placed)\n"
                    f"Back {name} {line:+.1f} {unit} @ {back:.2f} "
                    f"(£{r.get('size') or 0:.0f} there)\n{m['event']} · first to {n} {unit} · our price {1 / ours:.2f} · "
                    f"edge +{(edge - 1) * 100:.0f}%\nmatch odds {name} {mo_price:.2f} "
                    f"({'favourite' if is_fav else 'underdog'})")
        self.db.commit()
        return new

    def _inplay(self, mid, now) -> None:
        self.db.execute("UPDATE dh_alert SET inplay_at = COALESCE(inplay_at, ?) WHERE market_id = ?",
                        (now.isoformat(timespec="seconds"), mid))
        self.db.commit()

    def _settle(self) -> None:
        todo = [r[0] for r in self.db.execute("SELECT DISTINCT market_id FROM dh_alert WHERE result IS NULL")]
        if not todo:
            return
        try:
            books = self.books_fn(todo)
        except Exception as e:  # noqa: BLE001
            log.warning("darts handicap settle failed: %s", e)
            return
        for mid, b in books.items():
            if b["status"] != "CLOSED":
                continue
            for key, r in b["runners"].items():
                if not isinstance(key, tuple):
                    continue
                res = 1 if r["status"] == "WINNER" else 0 if r["status"] == "LOSER" else -1
                self.db.execute("UPDATE dh_alert SET result = ?, settled_at = datetime('now') WHERE market_id = ? "
                                "AND sel = ? AND hc = ? AND result IS NULL", (res, mid, key[0], key[1]))
        self.db.commit()


def report(db, since: str | None = None) -> str:
    from .dartsmkt import COMM
    ensure(db)
    where = "WHERE result IN (0, 1)" + (" AND day >= ?" if since else "")
    rows = db.execute(f"SELECT back, pre_back, result, telegram, fav, COALESCE(unit, 'legs') FROM dh_alert {where}",
                      (since,) if since else ()).fetchall()
    pending = db.execute("SELECT COUNT(*) FROM dh_alert WHERE result IS NULL").fetchone()[0]
    out = [f"📐 DARTS HANDICAP PAPER TEST{' since ' + since if since else ''} - settled {len(rows)}, waiting {pending}"]

    def line(label, sel, idx):
        bets = [(r[idx], r[2]) for r in sel if r[idx]]
        if not bets:
            return f"  {label}: no bets"
        n = len(bets)
        wins = sum(w for _, w in bets)
        pnl = sum((p - 1) * (1 - COMM) if w else -1 for p, w in bets)
        return (f"  {label}: {n} bets · {wins} won · {pnl:+.1f}pt (ROI {pnl / n:+.0%}) · "
                f"A/E {wins / sum(1 / p for p, _ in bets):.2f}")

    for lab, sel in (("Telegram alerts (10%+)", [r for r in rows if r[3]]),
                     ("logged only (5-10%)", [r for r in rows if not r[3]]),
                     ("favourite lines (all)", [r for r in rows if r[4]]),
                     ("underdog lines (all)", [r for r in rows if not r[4]]),
                     ("SET handicaps (all)", [r for r in rows if r[5] == "sets"])):
        out.append(lab)
        out.append(line("at the alert back price", sel, 0))
        out.append(line("at the last pre-play back", sel, 1))
        clv = [(r[0] / r[1] - 1) for r in sel if r[0] and r[1]]
        if clv:
            out.append(f"  closing line value: beat the last back price before the off in "
                       f"{sum(c > 0 for c in clv) / len(clv):.0%} · average {sum(clv) / len(clv):+.1%}")
    return "\n".join(out)
