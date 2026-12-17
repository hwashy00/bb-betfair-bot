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
  TOTAL 180s     same rates x K180 (raw rates run ~13% HIGH on legs events) with extra spread (R180); Overs logged but never
                 alerted - Overs lost in every test
Logs edges >= LOG_AT (ds_pick in darts.sqlite), Telegram at ALERT[kind], keeps the last back price before the off
(closing line value) and settles from the closed market. Weekly report by market type."""
from __future__ import annotations

import logging
import re
from datetime import datetime

from .dartself import name_map, norm
from .darts180 import most_d, p_over_d
from .dartssim import hold_for_match, match_dist, p_cover, p_over, p_win

log = logging.getLogger(__name__)

LOG_AT = 1.05
ALERT = {"m180": 1.20, "t180_under": 1.10, "tsets": 1.15, "cs": 1.30}
K180, R180 = 0.87, 3  # k from darts180 calibration on LEGS events (was 1.137 while sets scores were read as legs)
LEGS_PER_SET = 4.1
LO, HI, CS_HI = 1.3, 10.0, 30.0
_CS = re.compile(r"^(.*\S)\s+(\d+)\s*-\s*(\d+)$")
_NUM = re.compile(r"(\d+(?:\.\d+)?)")
LABEL = {"cs": "correct score", "tsets": "total sets", "m180": "most 180s", "t180": "total 180s",
         "hco": "highest checkout", "hcap": "legs handicap", "shcap": "set handicap"}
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


def kind_of(name: str, extra: bool = False) -> str | None:
    """Side-market kind. extra=True (the on-demand breakdown only, not the paper-logging loop) also takes highest
    checkout and the legs / set handicaps."""
    ml = (name or "").strip().lower()
    if extra and "&" not in ml and " and " not in ml and "win" not in ml:
        if ml.startswith("highest checkout"):
            return "hco"
        if ml == "set handicap":
            return "shcap"
        if ml == "handicap":
            return "hcap"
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


def fetch_side(bf, event_ids, extra: bool = False):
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
            k = kind_of(c.market_name, extra)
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
        elif kind in ("hcap", "shcap"):
            nn = norm(name)
            if (kind == "shcap") == bool(ctx["sets"]) and nn in ctx["names"] and hc is not None:
                ours = p_cover(ctx["dist"], hc, nn == ctx["names"][0])
                label = f"{name} {hc:+g}"
        elif kind == "hco":
            h = ctx.get("hco")
            nn = norm(name)
            if h:
                ours = (h[1] if nn in ("tie", "draw", "the draw") else h[0] if nn == ctx["names"][0] else
                        h[2] if nn == ctx["names"][1] else None)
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
    side = fetch_side(bf, sorted({m["event_id"] for m in mk if m.get("event_id")}), extra=True)
    hcm = None
    try:
        from .dartshco import live_hc
        hcm = live_hc(db)[0]
    except Exception:  # noqa: BLE001 - highest checkout is optional
        pass
    out = [f"🧮 MATCH BREAKDOWN · {now:%a %H:%M} UTC",
           "ours = the price our numbers say is fair · mkt = best back on Betfair now",
           "✅ BET = tested edge (Most 180s 20%+, Total 180s Unders 10%+) · ⚪ = untested lean",
           "expected 180s = each player's 180s per leg x expected legs (x0.87 calibration)"]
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
        reasons = why_no_180s(sw.stats, ctx["names"])
        ctx["raw"] = raw_rates(sw.stats, ctx["names"])
        ctx["hco"] = hco_probs(hcm, m, b)
        if off:
            ra, rb = ctx["rates"]
            mline = market_total(sb.get(t[0]), t[1])
            reasons.append(f"we expect {K180 * (ra + rb) * ctx['legs']:.1f} 180s, the market's line is {mline:g} "
                           f"({dg:+.0%}) - "
                           + ", ".join(f"{x.title()} {r:.2f} a leg" for x, r in zip(ctx["names"], (ra, rb))))
            ctx["rates"] = [None, None]
        out += _breakdown(m, b, s, sb, ctx, reasons)
    return "\n".join(out)


def _odds(p) -> str:
    return f"{1 / p:.2f}" if p and p > 0.001 else "-"


def _row(label, ours, back, note="") -> str:
    mk = f"{back:.2f}" if back else "-"
    return f"  {label[:22]:22} {_odds(ours):>6} {mk:>6}  {note}".rstrip()


def _breakdown(m, b, s, sb, ctx, reasons) -> list[str]:
    """One match, every market laid out: our fair odds v the market, and a plain verdict at the end."""
    (s0, n0), (s1, n1) = m["runners"]
    short = lambda x: x.split()[-1].title() if x else "?"
    start = m["start"].strftime("%a %H:%M") if m["start"] else ""
    fmt = f"first to {ctx['n']} {'sets' if ctx['sets'] else 'legs'}"
    out = ["", "━" * 40, f"🎯 {m['event']} · {start}", f"   {fmt} · about {ctx['legs']:.0f} legs"]
    shaky = None in ctx["rates"]
    if shaky and None not in (ctx.get("raw") or [None]):
        ctx = dict(ctx, rates=list(ctx["raw"]))  # show our numbers anyway, flagged - never a BET
    if shaky:
        out.append("   ⚠️ 180s numbers SHAKY - shown, but never a BET:" if None not in ctx["rates"]
                   else "   ⚠️ 180s can't be priced:")
        out += [f"      · {x}" for x in reasons]
    out += ["", f"  {'WHO WINS':22} {'ours':>6} {'mkt':>6}"]
    src = "" if ctx["src"] == "model" else " (ours = market, no model rating)"
    for sel, nm, p in ((s0, n0, ctx["p"]), (s1, n1, 1 - ctx["p"])):
        r = b["runners"].get(sel) or {}
        out.append(_row(nm, p, r.get("back") or r.get("ltp")) + (src if sel == s0 else ""))
    bets, leans = [], []
    ra, rb = ctx["rates"]
    if ra and rb:
        ea, eb = K180 * ra * ctx["legs"], K180 * rb * ctx["legs"]
        out += ["", f"  EXPECTED 180s: {short(ctx['names'][0])} {ea:.1f} · {short(ctx['names'][1])} {eb:.1f} · "
                    f"total {ea + eb:.1f}" + (" (shaky)" if shaky else ""),
                f"     ({ra:.2f} and {rb:.2f} a leg x about {ctx['legs']:.0f} legs)"]
    for kind in ("m180", "t180", "hco", "shcap", "hcap", "tsets", "cs"):
        for mid, (k, runners) in s["markets"].items():
            bk = sb.get(mid)
            if k != kind or not bk or bk["status"] != "OPEN":
                continue
            names = dict(runners)
            rows = []
            for key, r in bk["runners"].items():
                if not isinstance(key, tuple):
                    continue
                sel, hc = key
                ours, akind, label = SideWatch.our_p(kind, names.get(sel, ""), hc, ctx)
                if kind in ("t180", "tsets") and not ours:
                    side, line = _side_line(names.get(sel, ""), hc)
                    if side and line is not None:
                        label = f"{side.title()} {line:g}" + (" 180s" if kind == "t180" else " sets")
                        if kind == "t180":
                            akind = f"t180_{side}"
                back = r.get("back")
                e = back * ours if ours and back else None
                rows.append((key, label, ours, back, akind, e))
            if not rows:
                continue
            if kind == "m180":
                out += ["", "  MOST 180s" + ("" if ra and rb else " (no 180s numbers)")]
                order = {ctx["names"][0]: 0, ctx["names"][1]: 1}
                rows.sort(key=lambda x: order.get(norm(x[1]), 2))
            elif kind == "t180":
                main = market_total(bk, runners)
                if main is None:
                    continue
                out += ["", f"  TOTAL 180s (market's main line {main:g})"]
                rows = [x for x in rows if abs(x[0][1] - main) <= 1.01 or abs(abs(x[0][1]) - main) <= 1.01]
                rows.sort(key=lambda x: (abs(x[0][1]), x[4] != "t180_under"))
            elif kind == "hco":
                out += ["", "  HIGHEST CHECKOUT (ours from match odds - tested, about a coin flip)"]
                order = {ctx["names"][0]: 0, ctx["names"][1]: 1}
                rows.sort(key=lambda x: order.get(norm(x[1]), 2))
            elif kind in ("hcap", "shcap"):
                rows = [x for x in rows if x[2] is not None and x[3] and 1.25 <= x[3] <= 5.0]
                if not rows:
                    continue
                rows.sort(key=lambda x: (abs(x[0][1]), x[1]))
                out += ["", f"  {'SET' if kind == 'shcap' else 'LEGS'} HANDICAP (untested)"]
            elif kind == "tsets":
                out += ["", "  TOTAL SETS (untested)"]
                rows.sort(key=lambda x: (abs(x[0][1]), x[1]))
            else:
                rows = sorted((x for x in rows if x[3] and x[3] <= CS_HI), key=lambda x: -(x[5] or 0))[:4]
                out += ["", "  CORRECT SCORE (untested, best 4)"]
            for key, label, ours, back, akind, e in rows:
                note = ""
                tested = akind in ("m180", "t180_under")
                if shaky and e:
                    note = f"{(e - 1) * 100:+.0f}% ⚠️ shaky"
                elif akind == "t180_over":
                    note = (f"⚪ {(e - 1) * 100:+.0f}% (Overs lost in backtests)" if e and e >= 1.10
                            else f"{(e - 1) * 100:+.0f}%" if e else "")
                    if e and e >= 1.10:
                        leans.append(("total 180s", label, back))
                elif e and e >= ALERT.get(akind, 1.10) and tested:
                    note = f"✅ BET {(e - 1) * 100:+.0f}%"
                    bets.append((label, back, ours, akind))
                elif e and e >= ALERT.get(akind, 1.10):
                    note = f"⚪ {(e - 1) * 100:+.0f}%"
                    leans.append((LABEL.get(kind, kind), label, back))
                elif e:
                    note = f"{(e - 1) * 100:+.0f}%"
                out.append(_row(label, ours, back, note))
    out.append("")
    if bets:
        for label, back, ours, akind in bets:
            mkt = "Most 180s" if akind == "m180" else "Total 180s"
            lowest = ALERT[akind] / ours
            out.append(f"  👉 BET: {mkt} {label} @ {back:.2f} (still a bet down to {lowest:.2f})")
    else:
        out.append("  👉 No tested bet in this match")
    for mkt, label, back in leans[:2]:
        out.append(f"  ⚪ lean only: {mkt} {label} @ {back:.2f}")
    return out


def send_blocks(txt: str, note, limit: int = 3800) -> int:
    """Telegram: one message per match where possible (never cut a match in half unless it alone is too long)."""
    sep = "\n\n" + "━" * 40
    parts = txt.split(sep)
    blocks = [parts[0]] + [sep.lstrip("\n") + p for p in parts[1:]]
    sent, msg = 0, ""
    for bl in blocks:
        if msg and len(msg) + len(bl) + 2 > limit:
            note.send(msg)
            sent, msg = sent + 1, ""
        msg = f"{msg}\n\n{bl}" if msg else bl
        while len(msg) > limit:
            note.send(msg[:limit])
            sent, msg = sent + 1, msg[limit:]
    if msg:
        note.send(msg)
        sent += 1
    return sent


def hco_probs(hcm, m, b):
    """(A higher checkout, tie, B) from the match-odds price - dartshco's tested 'match odds only' fit."""
    from .dartshco import hc_prob
    (s0, _), (s1, _) = m["runners"]
    b0, b1 = ((b["runners"].get(x) or {}).get("back") for x in (s0, s1))
    if not hcm or not b0 or not b1:
        return None
    return hc_prob(hcm, None, None, (1 / b0) / (1 / b0 + 1 / b1))


def raw_rates(stats, names) -> list:
    """Each player's 180s per leg with no minimum or sense check - for showing numbers, never for a BET."""
    from .dartself import name_map
    nm = name_map(set(names), set(stats))
    out = []
    for n in names:
        st = stats.get(nm.get(n, "")) or {}
        out.append(st.get("s180_leg") or st.get("s180_raw"))
    return out


def why_no_180s(stats, names) -> list[str]:
    """Plain reasons a player's 180s can't be priced: which number looks wrong, or too little data."""
    from .dartself import name_map
    from .darts180 import RATE_MIN
    nm = name_map(set(names), set(stats))
    out = []
    for n in names:
        st = stats.get(nm.get(n, ""))
        who = n.title()
        if not st:
            out.append(f"{who}: not in our stats at all")
            continue
        co, r, av = st.get("co"), st.get("s180_leg"), st.get("avg")
        if co is not None and co < 15:
            out.append(f"{who}: checkout {co:.0f}% (can't be real)")
        if r is not None and av and r > 0.10 + max(0.0, av - 80) * 0.02:
            out.append(f"{who}: {r:.2f} 180s a leg on a {av:.1f} average (too high for that average)")
        if r is None:
            n180 = st.get("n180", 0)
            out.append(f"{who}: only {n180} matches with 180s data (need {RATE_MIN})")
    return out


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
