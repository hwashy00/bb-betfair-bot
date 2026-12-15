"""Darts SIDE-MARKET PRICER - live paper test (test mode: nothing is ever bet).

Rides the dartslive loop. For every watched match (not yet in play) it looks up the event's side markets once,
then every pass prices them with OUR numbers and logs any back price that beats our fair price:

  match chance   our test model (finishing + form) if both players are rated, else the market's own chance
  scores         exact format simulator (dartssim): hold chances that give that match chance, first to N legs or
                 sets (N from the Correct Score market) -> chance of every final score
  CORRECT SCORE  chance of that score                                        (weak in backtests - logged high)
  TOTAL SETS     chance of over/under the line                               (backtest: no edge, lean only)
  MOST 180s      player 180s per leg (last 20 Statorium matches) x expected legs, Poisson (the raw model that
                 tested A/E 1.26 at 20%+ edge, 2024+)
  TOTAL 180s     same rates x K180 (the model ran ~14% low) with extra spread (R180); Overs logged but never
                 alerted - Overs lost in every test
Logs edges >= LOG_AT (ds_pick in darts.sqlite), Telegram at ALERT[kind], keeps the last back price before the off
(closing line value) and settles from the closed market. Weekly report by market type."""
from __future__ import annotations

import logging
import re
from datetime import datetime

from .dartself import name_map, norm
from .darts180 import most_d, p_over_d
from .dartssim import hold_for_match, match_dist, p_over, p_win

log = logging.getLogger(__name__)

LOG_AT = 1.05
ALERT = {"m180": 1.20, "t180_under": 1.10, "tsets": 1.15, "cs": 1.30}
K180, R180 = 1.137, 3
LEGS_PER_SET = 4.1
LO, HI, CS_HI = 1.3, 10.0, 30.0
_CS = re.compile(r"^(.*\S)\s+(\d+)\s*-\s*(\d+)$")
_NUM = re.compile(r"(\d+(?:\.\d+)?)")
LABEL = {"cs": "correct score", "tsets": "total sets", "m180": "most 180s", "t180": "total 180s"}
DISAGREE = 0.30   # our expected match 180s this far from the market's main line -> distrust our 180s numbers


def market_total(book, runners) -> float | None:
    """The Total 180s line the market prices nearest evens (its central expectation), or None."""
    import math
    names = dict(runners)
    lines = {}
    for key, r in book["runners"].items():
        if not isinstance(key, tuple) or not r.get("back"):
            continue
        side, line = _side_line(names.get(key[0], ""), key[1])
        if side and line is not None:
            lines.setdefault(line, {})[side] = r["back"]
    best = None
    for line, d in lines.items():
        if "over" in d and "under" in d and 1.3 <= d["over"] <= 3.5 and 1.3 <= d["under"] <= 3.5:
            gap = abs(math.log(d["over"]) - math.log(d["under"]))
            if best is None or gap < best[0]:
                best = (gap, line)
    return best[1] if best else None


def disagree(ctx, t180_book, t180_runners) -> float | None:
    """How far our expected total 180s is from the market's main line (+0.4 = we expect 40% more), or None."""
    ra, rb = ctx["rates"]
    if not ra or not rb or not t180_book:
        return None
    mline = market_total(t180_book, t180_runners)
    if not mline:
        return None
    ours = K180 * (ra + rb) * ctx["legs"]
    return ours / mline - 1


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS ds_pick (market_id TEXT, sel INTEGER, hc REAL, kind TEXT, day TEXT,
                  event TEXT, runner TEXT, our_p REAL, fair REAL, back REAL, back_size REAL, edge REAL,
                  telegram INTEGER, alert_at TEXT, pre_back REAL, pre_at TEXT, result INTEGER, settled_at TEXT,
                  PRIMARY KEY (market_id, sel, hc))""")
    db.commit()


def kind_of(name: str) -> str | None:
    ml = (name or "").strip().lower()
    if "checkout" in ml or "win" in ml or "&" in ml:
        return None
    if ml == "correct score":
        return "cs"
    if ml == "total sets":
        return "tsets"
    if ml.startswith("most 180"):
        return "m180"
    if ml.startswith("total 180"):
        return "t180"
    return None


def fetch_side(bf, event_ids):
    """event id -> {"markets": {market_id: (kind, [(sel, runner name)])}, "n": first-to, "sets": bool}."""
    out = {}
    f = bf.filters
    for i in range(0, len(event_ids), 40):
        cats = bf.client.betting.list_market_catalogue(
            filter=f.market_filter(event_ids=event_ids[i:i + 40]),
            market_projection=["EVENT", "RUNNER_DESCRIPTION"], max_results=1000)
        for c in cats:
            ev = c.event.id if c.event else None
            if not ev:
                continue
            d = out.setdefault(ev, {"markets": {}, "n": None, "sets": False})
            ml = (c.market_name or "").lower()
            if "set" in ml:
                d["sets"] = True
            k = kind_of(c.market_name)
            if not k:
                continue
            d["markets"][c.market_id] = (k, [(r.selection_id, r.runner_name) for r in c.runners])
            if k == "cs":
                ns = [int(m.group(2)) for r in c.runners if (m := _CS.match(r.runner_name or ""))]
                d["n"] = max(ns) if ns else None
    return out


def _side_line(name: str, hc: float):
    nm = (name or "").lower()
    side = "over" if ("over" in nm or "more" in nm) else "under" if ("under" in nm or "fewer" in nm) else None
    line = abs(hc) if hc else None
    if line is None:
        mt = _NUM.search(nm)
        line = float(mt.group(1)) if mt else None
    return side, line


class SideWatch:
    def __init__(self, bf, db, note, side_fn=None, books_fn=None, stats=None):
        from .dartslive import fetch_books, player_stats
        self.db, self.note = db, note
        self.side_fn = side_fn or (lambda ids: fetch_side(bf, ids))
        self.books_fn = books_fn or (lambda ids: fetch_books(bf, ids))
        self.stats = stats if stats is not None else player_stats(db)
        self.side: dict[str, dict] = {}
        self.done: set[str] = set()
        ensure(db)

    # ------------------------------------------------------------------ one pass
    def step(self, now: datetime, watch: dict, mo_books: dict, model=None) -> int:
        live = [m for mid, m in watch.items() if not m.get("done") and m.get("event_id") and mo_books.get(mid)
                and mo_books[mid]["status"] == "OPEN" and not mo_books[mid]["inplay"]]
        new_ev = sorted({m["event_id"] for m in live} - set(self.side))
        if new_ev:
            try:
                got = self.side_fn(new_ev)
            except Exception as e:  # noqa: BLE001
                log.warning("darts side markets lookup failed: %s", e)
                got = {}
            for ev in new_ev:
                self.side[ev] = got.get(ev, {"markets": {}, "n": None, "sets": False})
        todo = [(m, self.side[m["event_id"]]) for m in live if self.side.get(m["event_id"], {}).get("markets")]
        ids = [mid for _, s in todo for mid in s["markets"] if mid not in self.done]
        books = self.books_fn(ids) if ids else {}
        new = 0
        picks = []
        for m, s in todo:
            ctx = self._context(m, mo_books[m["market_id"]], s, model)
            if ctx:
                t = next(((mid, rn) for mid, (k, rn) in s["markets"].items() if k == "t180"), None)
                dg = disagree(ctx, books.get(t[0]), t[1]) if t else None
                if dg is not None and abs(dg) > DISAGREE:
                    ctx["rates"] = [None, None]  # our 180s numbers are miles from the market's - don't trust them
            for mid, (kind, runners) in s["markets"].items():
                b = books.get(mid)
                if not b or mid in self.done:
                    continue
                if b["status"] == "CLOSED" or b["inplay"]:
                    self.db.execute("UPDATE ds_pick SET pre_at = COALESCE(pre_at, ?) WHERE market_id = ?",
                                    (now.isoformat(timespec="seconds"), mid))
                    self.done.add(mid)
                    continue
                if b["status"] == "OPEN" and ctx:
                    got = self._price(now, m, mid, kind, runners, b, ctx)
                    new += len(got)
                    picks += got
        self.db.commit()
        if picks:
            self.note.send("🧮 DARTS side-market paper picks (test - no bet placed)\n" + "\n".join(picks))
        self._settle()
        return new

    def _context(self, m, mob, s, model):
        """Our numbers for this match: score distribution, expected legs, both players' 180s rates."""
        (s0, n0), (s1, n1) = m["runners"]
        r0, r1 = mob["runners"].get(s0) or {}, mob["runners"].get(s1) or {}
        l0, l1 = r0.get("ltp") or r0.get("back"), r1.get("ltp") or r1.get("back")
        if not l0 or not l1 or not s.get("n"):
            return None
        p = (1 / l0) / (1 / l0 + 1 / l1)
        src = "market"
        if model is not None:
            p0, p1 = model.player(n0), model.player(n1)
            if p0 and p1:
                p, src = model.chance(l0, l1, p0, p1), "model"
        n, sets = s["n"], s["sets"]
        if (sets and not 2 <= n <= 7) or (not sets and not 3 <= n <= 20):
            return None
        hA, hB = hold_for_match(min(max(p, 0.02), 0.98), n, sets)
        dist = match_dist(hA, hB, n, sets)
        e_units = sum((a + b) * q for (a, b), q in dist.items())
        legs = e_units * LEGS_PER_SET if sets else e_units
        nm = name_map({norm(n0), norm(n1)}, set(self.stats))
        rates = [(self.stats.get(nm.get(norm(x), "")) or {}).get("s180_leg") for x in (n0, n1)]
        if suspect(self.stats, {"names": (norm(n0), norm(n1))}):
            rates = [None, None]  # bad Statorium numbers for a player -> no 180s pricing for this match
        return {"p": p, "src": src, "dist": dist, "legs": legs, "rates": rates, "names": (norm(n0), norm(n1)),
                "sets": sets, "n": n, "p_check": p_win(dist)}

    @staticmethod
    def our_p(kind, name, hc, ctx):
        """-> (our chance or None, kind label for alerts, runner label)."""
        ra, rb = ctx["rates"]
        ours, akind, label = None, kind, name
        if kind == "cs":
            mt = _CS.match(name or "")
            if mt:
                who, a, bb = norm(mt.group(1)), int(mt.group(2)), int(mt.group(3))
                if who == ctx["names"][0]:
                    ours = ctx["dist"].get((a, bb), 0.0)
                elif who == ctx["names"][1]:
                    ours = ctx["dist"].get((bb, a), 0.0)
        elif kind == "tsets":
            side, line = _side_line(name, hc)
            if side and line is not None and line % 1:
                po = p_over(ctx["dist"], line)
                ours = po if side == "over" else 1 - po
                label = f"{side.title()} {line:g} sets"
        elif kind in ("m180", "t180") and ra and rb:
            la, lb = ra * ctx["legs"], rb * ctx["legs"]
            if kind == "m180":
                pa, pt, pb = most_d(la, lb, None)
                nn = norm(name)
                ours = (pt if nn in ("tie", "draw", "the draw") else pa if nn == ctx["names"][0] else
                        pb if nn == ctx["names"][1] else None)
            else:
                side, line = _side_line(name, hc)
                if side and line is not None and line % 1:
                    po = p_over_d(K180 * (la + lb), line, R180)
                    ours = po if side == "over" else 1 - po
                    akind = f"t180_{side}"
                    label = f"{side.title()} {line:g} 180s"
        return ours, akind, label

    def _price(self, now, m, mid, kind, runners, b, ctx) -> list[str]:
        names = dict(runners)
        out = []
        for key, r in b["runners"].items():
            sel, hc = key if isinstance(key, tuple) else (key, 0.0)
            if not isinstance(key, tuple) and any(isinstance(k, tuple) and k[0] == key for k in b["runners"]):
                continue  # line markets: use the (sel, handicap) entries
            if r.get("status") not in (None, "ACTIVE"):
                continue
            name = names.get(sel, "")
            back = r.get("back")
            self.db.execute("UPDATE ds_pick SET pre_back = ?, pre_at = ? WHERE market_id = ? AND sel = ? AND hc = ?",
                            (back, now.isoformat(timespec="seconds"), mid, sel, hc))
            ours, akind, label = self.our_p(kind, name, hc, ctx)
            hi = CS_HI if kind == "cs" else HI
            if not ours or not back or not (LO <= back <= hi):
                continue
            edge = back * ours
            if edge < LOG_AT:
                continue
            if self.db.execute("SELECT 1 FROM ds_pick WHERE market_id = ? AND sel = ? AND hc = ?",
                               (mid, sel, hc)).fetchone():
                continue
            tele = int(edge >= ALERT.get(akind, 99))
            self.db.execute("""INSERT INTO ds_pick (market_id, sel, hc, kind, day, event, runner, our_p, fair, back,
                               back_size, edge, telegram, alert_at, pre_back, pre_at) VALUES
                               (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (mid, sel, hc, akind, now.date().isoformat(), m["event"], label, ours, 1 / ours, back,
                             r.get("size"), edge, tele, now.isoformat(timespec="seconds"), back,
                             now.isoformat(timespec="seconds")))
            if tele:
                out.append(f"• {m['event']} · {LABEL.get(kind, kind)}: back {label} @ {back:.2f} "
                           f"(£{r.get('size') or 0:.0f}) · ours {1 / ours:.2f} · edge +{(edge - 1) * 100:.0f}%"
                           f"{' · match price from the market' if ctx['src'] == 'market' else ''}")
        return out

    def _settle(self) -> None:
        todo = [r[0] for r in self.db.execute("SELECT DISTINCT market_id FROM ds_pick WHERE result IS NULL")]
        if not todo:
            return
        try:
            books = self.books_fn(todo)
        except Exception as e:  # noqa: BLE001
            log.warning("darts side settle failed: %s", e)
            return
        for mid, b in books.items():
            if b["status"] != "CLOSED":
                continue
            for key, r in b["runners"].items():
                sel, hc = key if isinstance(key, tuple) else (key, 0.0)
                res = 1 if r["status"] == "WINNER" else 0 if r["status"] == "LOSER" else -1
                self.db.execute("UPDATE ds_pick SET result = ?, settled_at = datetime('now') WHERE market_id = ? "
                                "AND sel = ? AND hc = ? AND result IS NULL", (res, mid, sel, hc))
        self.db.commit()


def report(db, since: str | None = None) -> str:
    from .dartsmkt import COMM
    ensure(db)
    where = "WHERE result IN (0, 1)" + (" AND day >= ?" if since else "")
    rows = db.execute(f"SELECT kind, back, pre_back, result, telegram FROM ds_pick {where}",
                      (since,) if since else ()).fetchall()
    pending = db.execute("SELECT COUNT(*) FROM ds_pick WHERE result IS NULL").fetchone()[0]
    out = [f"🧮 DARTS SIDE-MARKET PAPER PICKS{' since ' + since if since else ''} - settled {len(rows)}, "
           f"waiting {pending}"]
    for kind in sorted({r[0] for r in rows}):
        for lab, sel in (("all logged", [r for r in rows if r[0] == kind]),
                         ("Telegram picks", [r for r in rows if r[0] == kind and r[4]])):
            if not sel:
                continue
            n = len(sel)
            wins = sum(r[3] for r in sel)
            pnl = sum((r[1] - 1) * (1 - COMM) if r[3] else -1 for r in sel)
            exp = sum(1 / r[1] for r in sel)
            clv = [r[1] / r[2] - 1 for r in sel if r[1] and r[2]]
            out.append(f"  {kind:11} {lab:15} {n:>4} bets · {wins} won · ROI {pnl / n:+.0%} · A/E {wins / exp:.2f}"
                       + (f" · beat the close {sum(c > 0 for c in clv) / len(clv):.0%}" if clv else ""))
    if not rows:
        out.append("  nothing settled yet")
    return "\n".join(out)


def snapshot(bf, db, model=None, hours: float = 12, show_from: float = 0.95) -> str:
    """On demand, any time before the start: every side market of every upcoming match, our fair price v the best
    back price now. Shows runners with EV >= show_from - 1 (default -5%), value ones marked. Logs nothing."""
    from datetime import timedelta, timezone
    from .dartslive import _comp_match, fetch_books, fetch_markets
    now = datetime.now(timezone.utc)
    mk = [m for m in fetch_markets(bf, now, ahead=timedelta(hours=hours))
          if len(m["runners"]) == 2 and "- test" not in m["event"].lower()]
    if not mk:
        return "No upcoming darts matches."
    books = fetch_books(bf, [m["market_id"] for m in mk])
    sw = SideWatch(bf, db, _Quiet())
    side = fetch_side(bf, sorted({m["event_id"] for m in mk if m.get("event_id")}))
    out = [f"🧮 SIDE MARKETS NOW · {now:%a %H:%M} UTC · our fair price v best back · ✅ = value by our numbers "
           f"(tested: Most 180s at 20%+, Total 180s Unders) · ⚪ = other markets, lean only"]
    for m in sorted(mk, key=lambda x: x["start"] or now):
        b = books.get(m["market_id"])
        s = side.get(m.get("event_id", ""))
        if not b or b["inplay"] or not s or not s.get("markets"):
            continue
        ctx = sw._context(m, b, s, model)
        if not ctx:
            continue
        sb = fetch_books(bf, list(s["markets"]))
        t = next(((mid, rn) for mid, (k, rn) in s["markets"].items() if k == "t180"), None)
        dg = disagree(ctx, sb.get(t[0]), t[1]) if t else None
        off = dg is not None and abs(dg) > DISAGREE
        if off:
            ctx["rates"] = [None, None]
        lines = []
        for mid, (kind, runners) in s["markets"].items():
            bk = sb.get(mid)
            if not bk or bk["status"] != "OPEN":
                continue
            names = dict(runners)
            for key, r in bk["runners"].items():
                if not isinstance(key, tuple):
                    continue
                sel, hc = key
                back = r.get("back")
                ours, akind, label = SideWatch.our_p(kind, names.get(sel, ""), hc, ctx)
                if not ours or not back or not (1.01 < back <= 50):
                    continue
                if akind == "t180_over":
                    continue  # Overs lost in every test, and the model's wide spread flatters far-out Over lines
                e = back * ours
                if e < show_from:
                    continue
                tested = akind in ("m180", "t180_under")
                mark = ("✅" if e >= ALERT.get(akind, 1.10) and tested else "⚪" if e >= 1.05 else "  ")
                lines.append((e, f"  {mark} {LABEL.get(kind, kind)}: {label} back {back:.2f} (£{r.get('size') or 0:.0f})"
                                 f" · fair {1 / ours:.2f} · EV {(e - 1) * 100:+.0f}%"))
        start = m["start"].strftime("%a %H:%M") if m["start"] else ""
        warn = suspect(sw.stats, ctx)
        src = "our model" if ctx["src"] == "model" else "market price"
        out.append(f"\n{m['event']} · {start} · first to {ctx['n']} {'sets' if ctx['sets'] else 'legs'} · "
                   f"match chance from {src}, ~{ctx['legs']:.0f} legs expected")
        if warn:
            out.append(f"  ⚠️ data looks wrong for {warn} - ignore its 180s picks")
        if off:
            out.append(f"  ⚠️ our expected 180s are {dg:+.0%} v the market's main line - 180s not priced (check data)")
        out += [ln for _, ln in sorted(lines, reverse=True)[:10]] or ["  nothing near fair or better"]
    return "\n".join(out)


def suspect(stats, ctx) -> str | None:
    """A player whose Statorium numbers can't be real: checkout under 15%, or 180s per leg far above what his
    average allows (an 87 average doesn't hit 0.24 a leg)."""
    from .dartself import name_map
    nm = name_map(set(ctx["names"]), set(stats))
    bad = []
    for n in ctx["names"]:
        st = stats.get(nm.get(n, "")) or {}
        co, r, av = st.get("co"), st.get("s180_leg"), st.get("avg")
        if (co is not None and co < 15) or (r is not None and av and r > 0.10 + max(0.0, av - 80) * 0.02):
            bad.append(n.title())
    return ", ".join(bad) or None


class _Quiet:
    def send(self, t):
        pass
