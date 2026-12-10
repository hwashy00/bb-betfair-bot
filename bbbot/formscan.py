"""Form vs underlying performance: is a team that's had a bad run of RESULTS (losing streak, points below what the
market expected, a tough set of fixtures) but played fine (shots on target) underpriced next time out?

Per team, within a season, from league games BEFORE the match:
  points, market-expected points (from de-margined Pinnacle closing prices of those games), shots-on-target
  difference, and how strong the market rated them in those games (implied win chance).

Angles (back the team to win next game, 1X2 at Pinnacle's OPEN):
  lost 3                 - lost the last 3
  lost 3, SOT ok         - ... but SOT difference over those 3 >= 0
  short 3+ pts (5)       - points over the last 5 at least 3 below the market's expected points
  short 3+ pts, SOT ok   - ... and SOT difference over the 5 >= 0
  tough run, now easier  - last 3: average implied win chance < 30% and lost 2+; today's win chance 15+ points higher
  fade: won 3, outshot   - won the last 3 but SOT difference < 0 -> back the OPPONENT

Measured like the racing miner, against same-price bets: excess CLV = CLV minus the average CLV of every team at the
same OPENING-price band (home/away separately). Everything used to pick a bet is known at the open: today's
rating comes from the opening price (an earlier version used the close for 'now easier' - look-ahead, fixed). Plus raw CLV, ROI at Pinnacle close (± SE), ROI at the best closing
price, and the [2012-19 | 2019+] split of excess CLV."""
from __future__ import annotations

import math
from collections import defaultdict, deque

import numpy as np

from .devig import power
from .football import LEAGUES, _bet1x2, connect

COLS = ["season", "date", "home", "away", "fthg", "ftag", "hst", "ast", "ph", "pd", "pa", "pch", "pcd", "pca",
        "mxch", "mxca", "b365h", "b365d", "b365a", "avh", "avd", "ava", "mxh", "mxd", "mxa"]
# prices you could have bet the day before (football-data 'pre-match' columns), for ROI
BOOKS = (("B365 open", ("b365h", "b365d", "b365a")), ("avg open", ("avh", "avd", "ava")),
         ("best open", ("mxh", "mxd", "mxa")),
         # Betfair Exchange (bffbdl, 2016 on), after commission on winnings
         ("BF 9am", ("bf_hm", "bf_dm", "bf_am")), ("BF -5min", ("bf_h5", "bf_d5", "bf_a5")))
BF_COLS = ["hm", "dm", "am", "h5", "d5", "a5"]
COMM = 0.02  # Harry pays 2% on Betfair; override with --comm=
SHUFFLES = 500
BANDS = (1.5, 2.0, 3.0, 5.0, 10.0)
ANGLES = ["lost 3", "lost 3, SOT ok", "short 3+ pts (5)", "short 3+ pts, SOT ok", "tough run, now easier",
          "tough run, now easier, SOT ok", "fade: won 3, outshot"]


def _band(price):
    for i, b in enumerate(BANDS):
        if price < b:
            return i
    return len(BANDS)


class Roi:
    """Level-stakes ROI at one price, with ± SE and the period split."""
    __slots__ = ("n", "pl", "pl2", "n1", "p1", "n2", "p2")

    def __init__(self):
        self.n = self.n1 = self.n2 = 0
        self.pl = self.pl2 = self.p1 = self.p2 = 0.0

    def add(self, pl, late):
        self.n += 1
        self.pl += pl
        self.pl2 += pl * pl
        if late:
            self.n2 += 1
            self.p2 += pl
        else:
            self.n1 += 1
            self.p1 += pl

    def text(self, p=None):
        if not self.n:
            return "-"
        r = self.pl / self.n
        se = math.sqrt(max(self.pl2 / self.n - r * r, 0) / self.n)
        a = f"{self.p1 / self.n1:+.1%}" if self.n1 >= 30 else "-"
        b = f"{self.p2 / self.n2:+.1%}" if self.n2 >= 30 else "-"
        pv = f" p={p:.3f}" if p is not None else ""
        star = " ★" if self.n >= 200 and r > 2.5 * se else ""
        return f"{r:+.1%}±{se:.1%} [{a}|{b}]{pv}{star}"


class Acc:
    __slots__ = ("n", "ex", "ex2", "clv", "pl", "pl2", "best_n", "best", "n1", "ex1", "n2", "exb")

    def __init__(self):
        for k in self.__slots__:
            setattr(self, k, 0 if k in ("n", "best_n", "n1", "n2") else 0.0)

    def add(self, ex, clv, pl, best_pl, late):
        self.n += 1
        self.ex += ex
        self.ex2 += ex * ex
        self.clv += clv
        self.pl += pl
        self.pl2 += pl * pl
        if best_pl is not None:
            self.best_n += 1
            self.best += best_pl
        if late:
            self.n2 += 1
            self.exb += ex
        else:
            self.n1 += 1
            self.ex1 += ex

    def line(self, label, w=24):
        if not self.n:
            return f"{label:{w}} -"
        n = self.n
        m = self.ex / n
        se = math.sqrt(max(self.ex2 / n - m * m, 0) / n)
        r = self.pl / n
        rse = math.sqrt(max(self.pl2 / n - r * r, 0) / n)
        p1 = f"{self.ex1 / self.n1:+.1%}" if self.n1 >= 30 else "-"
        p2 = f"{self.exb / self.n2:+.1%}" if self.n2 >= 30 else "-"
        best = f" best {self.best / self.best_n:+.1%}" if self.best_n else ""
        star = " ★" if n >= 100 and m > 2.5 * se else ""
        return (f"{label:{w}} n{n:<5} xsCLV {m:+.2%}±{se:.2%} [{p1}|{p2}] CLV {self.clv / n:+.1%} "
                f"ROI cl {r:+.1%}±{rse:.1%}{best}{star}")


def run(path: str) -> str:
    db = connect(path)
    base = defaultdict(lambda: [0, 0.0])  # (side, band) -> [n, sum clv] over every team-match
    bets = []  # (angle, tier, side, band, clv, pl_close, best_pl, late, {book: pl})
    pools = defaultdict(list)  # (book, side, band, period) -> P/L of every team-match at that price
    for div in LEAGUES:
        rows = _rows(db, div)
        tier = "top5" if div in ("E0", "D1", "I1", "SP1", "F1") else "other"
        hist = defaultdict(lambda: deque(maxlen=6))  # team -> (pts, xpts, sotd, pwin, lost, won)
        season = None
        for r in rows:
            if r["season"] != season:
                season = r["season"]
                hist.clear()
            h, a = r["home"], r["away"]
            pc = (r["pch"], r["pcd"], r["pca"])
            po = (r["ph"], r["pd"], r["pa"])
            fair = power(list(pc)) if all(pc) else None             # close: only used for PAST games' expectations
            fair_open = power(list(po)) if all(po) else None        # open: what we know when betting today
            late = r["season"] >= "1920"
            if fair and fair_open:
                for side, team, i in (("home", h, 0), ("away", a, 2)):
                    b = _bet1x2(r, i)
                    if not b:
                        continue
                    clv, plc, _ = b
                    band = _band(po[i])
                    base[(side, band)][0] += 1
                    base[(side, band)][1] += clv
                    best_price = r["mxch"] if i == 0 else r["mxca"]
                    won = plc > -1
                    best_pl = (best_price - 1 if won else -1.0) if best_price else None
                    bpl = _book_pl(r, i, won)
                    for bk, v in bpl.items():
                        pools[(bk, side, band, late)].append(v)
                    for ang in _angles(hist[team], fair_open[i]):
                        bets.append((ang, tier, side, band, clv, plc, best_pl, late, bpl))
                    # fade: back the opponent of a lucky winner
                    if _lucky(hist[team]):
                        j = 2 - i
                        bo = _bet1x2(r, j)
                        if bo:
                            oside = "away" if side == "home" else "home"
                            bp = r["mxca"] if j == 2 else r["mxch"]
                            bpl = (bp - 1 if bo[1] > -1 else -1.0) if bp else None
                            bets.append(("fade: won 3, outshot", tier, oside, _band(po[j]), bo[0], bo[1], bpl, late,
                                         _book_pl(r, j, bo[1] > -1)))
            # update form after the match
            if fair and r["hst"] is not None and r["ast"] is not None:
                hg, ag = r["fthg"], r["ftag"]
                for team, gf, ga, i, sf, sa in ((h, hg, ag, 0, r["hst"], r["ast"]), (a, ag, hg, 2, r["ast"], r["hst"])):
                    pts = 3 if gf > ga else 1 if gf == ga else 0
                    xpts = 3 * fair[i] + fair[1]
                    hist[team].append((pts, xpts, sf - sa, fair[i], gf < ga, gf > ga))
    mean = {k: v[1] / v[0] for k, v in base.items() if v[0]}
    acc = defaultdict(Acc)
    roi = defaultdict(Roi)
    picks = defaultdict(lambda: defaultdict(list))  # (angle, book) -> (side, band, period) -> P/L of the bets
    for ang, tier, side, band, clv, plc, best_pl, late, bpl in bets:
        ex = clv - mean.get((side, band), 0.0)
        for k in ("all", tier, side):
            acc[(ang, k)].add(ex, clv, plc, best_pl, late)
            for bk, v in bpl.items():
                roi[(ang, k, bk)].add(v, late)
        for bk, v in bpl.items():
            picks[(ang, bk)][(side, band, late)].append(v)
    pvals = {}
    rng = np.random.default_rng(11)
    for (ang, bk), cells in picks.items():
        actual = sum(sum(v) for v in cells.values())
        sims = np.zeros(SHUFFLES)
        for (side, band, late), v in cells.items():
            pool = np.asarray(pools.get((bk, side, band, late), []), dtype=np.float32)
            if len(pool):
                sims += pool[rng.integers(0, len(pool), size=(SHUFFLES, len(v)))].sum(axis=1)
        pvals[(ang, bk)] = float(np.mean(sims >= actual))
    out = ["📉 BAD RESULTS, PLAYED FINE? · ROI FIRST · 22 leagues, 2012/13 on",
           f"Betfair rows: exchange price 9am / 5 min before KO, after {COMM:.0%} commission (2016 on, if bffbdl run).",
           "Back the team next game at prices you could get the day before. ROI ± SE [2012-19|2019+].",
           "p = share of 500 random bet sets (same number, same odds bands, same periods) doing as well - low = not luck.",
           "★ = ROI > 2.5 SE. xsCLV (side check) = CLV vs Pinnacle close minus same-price baseline.", ""]
    for ang in ANGLES:
        a_ = acc.get((ang, "all"))
        if not a_ or not a_.n:
            continue
        out.append(f"{ang.upper()}  (n{a_.n}, xsCLV {a_.ex / a_.n:+.2%})")
        for bk, _ in BOOKS:
            out.append(f"  {bk:10} {roi[(ang, 'all', bk)].text(pvals.get((ang, bk)))}")
        for k in ("home", "away", "top5", "other"):
            r_ = roi.get((ang, k, "B365 open"))
            if r_ and r_.n:
                out.append(f"    {k:5} n{r_.n:<5} B365 {r_.text()}")
    return "\n".join(out)


def _rows(db, div):
    from .bffb import _ensure
    _ensure(db)
    sel = ", ".join([f'f."{c}"' for c in COLS] + [f"m.{c}" for c in BF_COLS])
    q = (f"SELECT {sel} FROM fb f LEFT JOIN bf_link l ON l.div=f.div AND l.date=f.date AND l.home=f.home "
         "AND l.away=f.away LEFT JOIN bf_mo m ON m.market_id=l.market_id WHERE f.div=? ORDER BY f.date, f.home")
    return [dict(zip(COLS + ["bf_" + c for c in BF_COLS], r)) for r in db.execute(q, (div,))]


def _book_pl(r, i, won):
    """Level-stakes P/L at each price that exists for outcome i (Betfair after commission on winnings)."""
    out = {}
    for bk, cols in BOOKS:
        price = r.get(cols[i])
        if price and price > 1:
            out[bk] = ((price - 1) * (1 - COMM) if bk.startswith("BF") else price - 1) if won else -1.0
    return out


def _angles(h, pwin_now):
    """Angles that fire for a team given its last (up to) 5 games and today's implied win chance."""
    out = []
    g = list(h)
    if len(g) >= 3:
        l3 = g[-3:]
        if all(x[4] for x in l3):
            out.append("lost 3")
            if sum(x[2] for x in l3) >= 0:
                out.append("lost 3, SOT ok")
        avg_p = sum(x[3] for x in l3) / 3
        if avg_p < 0.30 and sum(x[4] for x in l3) >= 2 and pwin_now >= avg_p + 0.15:
            out.append("tough run, now easier")
            if sum(x[2] for x in l3) >= 0:
                out.append("tough run, now easier, SOT ok")
    if len(g) >= 5:
        g5 = g[-5:]
        short = sum(x[1] for x in g5) - sum(x[0] for x in g5)
        if short >= 3:
            out.append("short 3+ pts (5)")
            if sum(x[2] for x in g5) >= 0:
                out.append("short 3+ pts, SOT ok")
    return out


def _lucky(h):
    g = list(h)
    return len(g) >= 3 and all(x[5] for x in g[-3:]) and sum(x[2] for x in g[-3:]) < 0


GRID_SHORT = (2, 3, 4)
GRID_WIN = (4, 5, 6)
GRID_SOT = (0.0, 0.5, 1.0)  # average SOT difference per game over the window, at least


def grid(path: str) -> str:
    """Robustness of 'points below market expectation + played fine': every mix of shortfall / window / SOT bar."""
    db = connect(path)
    recs = []  # (feats {w: (short, sot_avg)}, side, band, late, bpl)
    pools = defaultdict(list)
    for div in LEAGUES:
        hist = defaultdict(lambda: deque(maxlen=6))
        season = None
        for r in _rows(db, div):
            if r["season"] != season:
                season = r["season"]
                hist.clear()
            pc = (r["pch"], r["pcd"], r["pca"])
            po = (r["ph"], r["pd"], r["pa"])
            fair = power(list(pc)) if all(pc) else None
            if fair and all(po):
                late = r["season"] >= "1920"
                for side, team, i in (("home", r["home"], 0), ("away", r["away"], 2)):
                    won = (r["fthg"] > r["ftag"]) if i == 0 else (r["ftag"] > r["fthg"])
                    bpl = _book_pl(r, i, won)
                    band = _band(po[i])
                    for bk, v in bpl.items():
                        pools[(bk, side, band, late)].append(v)
                    g = list(hist[team])
                    feats = {w: (sum(x[1] for x in g[-w:]) - sum(x[0] for x in g[-w:]), sum(x[2] for x in g[-w:]) / w)
                             for w in GRID_WIN if len(g) >= w}
                    if feats:
                        recs.append((feats, side, band, late, bpl))
            if fair and r["hst"] is not None and r["ast"] is not None:
                hg, ag = r["fthg"], r["ftag"]
                for team, gf, ga, i, sf, sa in ((r["home"], hg, ag, 0, r["hst"], r["ast"]),
                                                (r["away"], ag, hg, 2, r["ast"], r["hst"])):
                    pts = 3 if gf > ga else 1 if gf == ga else 0
                    hist[team].append((pts, 3 * fair[i] + fair[1], sf - sa, fair[i], gf < ga, gf > ga))
    rng = np.random.default_rng(3)
    out = ["🔬 ROBUSTNESS · points below market expectation + SOT ok, backed next game",
           "short = points below Pinnacle-expected over the last w games · sot = avg SOT difference per game",
           f"ROI ± SE [2012-19|2019+] at B365 open · p vs 300 random same-odds sets · best open · BF -5min ({COMM:.0%} comm)",
           ""]
    for w in GRID_WIN:
        for sh in GRID_SHORT:
            for so in GRID_SOT:
                sel = [(side, band, late, bpl) for f, side, band, late, bpl in recs
                       if w in f and f[w][0] >= sh and f[w][1] >= so]
                b365, best, bf5 = Roi(), Roi(), Roi()
                cells = defaultdict(list)
                for side, band, late, bpl in sel:
                    if "B365 open" in bpl:
                        b365.add(bpl["B365 open"], late)
                        cells[(side, band, late)].append(bpl["B365 open"])
                    if "best open" in bpl:
                        best.add(bpl["best open"], late)
                    if "BF -5min" in bpl:
                        bf5.add(bpl["BF -5min"], late)
                actual = sum(sum(v) for v in cells.values())
                sims = np.zeros(300)
                for (side, band, late), v in cells.items():
                    pool = np.asarray(pools.get(("B365 open", side, band, late), []), dtype=np.float32)
                    if len(pool):
                        sims += pool[rng.integers(0, len(pool), size=(300, len(v)))].sum(axis=1)
                p = float(np.mean(sims >= actual)) if cells else None
                bfr = f"{bf5.pl / bf5.n:+.1%} n{bf5.n}" if bf5.n >= 50 else "-"
                out.append(f"w{w} short≥{sh} sot≥{so:.1f}: n{b365.n:<5} B365 {b365.text(p)} · best "
                           f"{best.pl / best.n:+.1%}" + f" · BF {bfr}" if best.n else
                           f"w{w} short≥{sh} sot≥{so:.1f}: n{b365.n} -")
        out.append("")
    return "\n".join(out)


def _line(label, sel, pools, rng):
    """One result line for a selection [(side, band, late, bpl)]: B365 ROI (+p vs random), best open, BF -5min."""
    b365, best, bf5 = Roi(), Roi(), Roi()
    cells = defaultdict(list)
    for side, band, late, bpl in sel:
        if "B365 open" in bpl:
            b365.add(bpl["B365 open"], late)
            cells[(side, band, late)].append(bpl["B365 open"])
        if "best open" in bpl:
            best.add(bpl["best open"], late)
        if "BF -5min" in bpl:
            bf5.add(bpl["BF -5min"], late)
    if b365.n < 30:
        return f"{label}: n{b365.n} -"
    actual = sum(sum(v) for v in cells.values())
    sims = np.zeros(300)
    for (side, band, late), v in cells.items():
        pool = np.asarray(pools.get(("B365 open", side, band, late), []), dtype=np.float32)
        if len(pool):
            sims += pool[rng.integers(0, len(pool), size=(300, len(v)))].sum(axis=1)
    p = float(np.mean(sims >= actual))
    bfr = f"{bf5.pl / bf5.n:+.1%} n{bf5.n}" if bf5.n >= 30 else "-"
    bst = f"{best.pl / best.n:+.1%}" if best.n else "-"
    return f"{label}: n{b365.n:<5} B365 {b365.text(p)} · best {bst} · BF {bfr}"


def fadegrid(path: str) -> str:
    """Robustness of 'fade the lucky winner' + the mirror of Harry's angle + bounce after a heavy defeat."""
    db = connect(path)
    recs = []   # (feats of the team, its venue, opponent's (side, band, late, bpl), the team's own (side, band, late, bpl))
    pools = defaultdict(list)
    for div in LEAGUES:
        hist = defaultdict(lambda: deque(maxlen=5))  # (pts, xpts, sotd, won, gd)
        season = None
        for r in _rows(db, div):
            if r["season"] != season:
                season = r["season"]
                hist.clear()
            pc = (r["pch"], r["pcd"], r["pca"])
            po = (r["ph"], r["pd"], r["pa"])
            fair = power(list(pc)) if all(pc) else None
            if fair and all(po):
                late = r["season"] >= "1920"
                hg, ag = r["fthg"], r["ftag"]
                bets = {}
                for side, i in (("home", 0), ("away", 2)):
                    won = (hg > ag) if i == 0 else (ag > hg)
                    bpl = _book_pl(r, i, won)
                    for bk, v in bpl.items():
                        pools[(bk, side, _band(po[i]), late)].append(v)
                    bets[i] = (side, _band(po[i]), late, bpl)
                for team, i in ((r["home"], 0), (r["away"], 2)):
                    g = list(hist[team])
                    if len(g) < 1:
                        continue
                    f = {"last_gd": g[-1][4], "last_sot": g[-1][2]}
                    for w in (3, 4, 5):
                        if len(g) >= w:
                            gw = g[-w:]
                            f[w] = (sum(x[0] for x in gw) - sum(x[1] for x in gw), sum(x[2] for x in gw) / w,
                                    sum(x[3] for x in gw))
                    recs.append((f, "home" if i == 0 else "away", bets[2 - i], bets[i]))
            if fair and r["hst"] is not None and r["ast"] is not None:
                hg, ag = r["fthg"], r["ftag"]
                for team, gf, ga, i, sf, sa in ((r["home"], hg, ag, 0, r["hst"], r["ast"]),
                                                (r["away"], ag, hg, 2, r["ast"], r["hst"])):
                    pts = 3 if gf > ga else 1 if gf == ga else 0
                    hist[team].append((pts, 3 * fair[i] + fair[1], sf - sa, int(gf > ga), gf - ga))
    rng = np.random.default_rng(4)
    out = ["🎲 FADE-THE-LUCKY ROBUSTNESS · back the OPPONENT of a team whose results beat its shots",
           f"B365 open ROI ± SE [2012-19|2019+] p vs 300 random same-odds sets · best open · BF -5min ({COMM:.0%} comm)",
           "", "A) WON k OF LAST n, OUTSHOT (avg SOT diff per game below the bar)"]
    for k, n in ((2, 3), (3, 3), (3, 4), (4, 5)):
        for bar in (0.0, -0.5, -1.0):
            for venue in ("any", "home"):
                sel = [opp for f, v, opp, _ in recs
                       if n in f and f[n][2] >= k and f[n][1] < bar and (venue == "any" or v == "home")]
                tag = "lucky team at home" if venue == "home" else "any venue"
                out.append(_line(f" won {k}/{n} sot<{bar:+.1f} {tag}", sel, pools, rng))
    out += ["", "B) POINTS ABOVE MARKET EXPECTATION, OUTSHOT (mirror of Harry's angle)"]
    for w in (3, 5):
        for over in (2, 3, 4):
            for bar in (-0.5, -1.0):
                for venue in ("any", "home"):
                    sel = [opp for f, v, opp, _ in recs
                           if w in f and f[w][0] >= over and f[w][1] <= bar and (venue == "any" or v == "home")]
                    tag = "at home" if venue == "home" else "any"
                    out.append(_line(f" +{over} pts/{w} sot≤{bar:+.1f} {tag}", sel, pools, rng))
    out += ["", "C) BOUNCE AFTER A HEAVY DEFEAT - back the team that just lost heavily but wasn't outshot"]
    for gd, sot in ((-3, 0), (-2, 2), (-3, 2)):
        sel = [own for f, v, _, own in recs if f["last_gd"] <= gd and f["last_sot"] >= sot]
        out.append(_line(f" lost by {-gd}+ with SOT diff ≥{sot:+d}", sel, pools, rng))
    return "\n".join(out)
