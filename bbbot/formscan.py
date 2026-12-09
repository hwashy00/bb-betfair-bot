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

from .devig import power
from .football import LEAGUES, _bet1x2, connect

COLS = ["season", "date", "home", "away", "fthg", "ftag", "hst", "ast", "ph", "pd", "pa", "pch", "pcd", "pca",
        "mxch", "mxca"]
BANDS = (1.5, 2.0, 3.0, 5.0, 10.0)
ANGLES = ["lost 3", "lost 3, SOT ok", "short 3+ pts (5)", "short 3+ pts, SOT ok", "tough run, now easier",
          "tough run, now easier, SOT ok", "fade: won 3, outshot"]


def _band(price):
    for i, b in enumerate(BANDS):
        if price < b:
            return i
    return len(BANDS)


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
    bets = []  # (angle, tier, side, band, clv, pl_close, best_pl, late)
    for div in LEAGUES:
        rows = [dict(zip(COLS, r)) for r in db.execute(
            "SELECT " + ", ".join(f'"{c}"' for c in COLS) + " FROM fb WHERE div=? ORDER BY date, home", (div,))]
        tier = "top5" if div in ("E0", "D1", "I1", "SP1", "F1") else "other"
        hist = defaultdict(lambda: deque(maxlen=5))  # team -> (pts, xpts, sotd, pwin, lost, won)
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
                    best_pl = (best_price - 1 if plc > -1 else -1.0) if best_price else None
                    for ang in _angles(hist[team], fair_open[i]):
                        bets.append((ang, tier, side, band, clv, plc, best_pl, late))
                    # fade: back the opponent of a lucky winner
                    if _lucky(hist[team]):
                        j = 2 - i
                        bo = _bet1x2(r, j)
                        if bo:
                            oside = "away" if side == "home" else "home"
                            bp = r["mxca"] if j == 2 else r["mxch"]
                            bpl = (bp - 1 if bo[1] > -1 else -1.0) if bp else None
                            bets.append(("fade: won 3, outshot", tier, oside, _band(po[j]), bo[0], bo[1], bpl, late))
            # update form after the match
            if fair and r["hst"] is not None and r["ast"] is not None:
                hg, ag = r["fthg"], r["ftag"]
                for team, gf, ga, i, sf, sa in ((h, hg, ag, 0, r["hst"], r["ast"]), (a, ag, hg, 2, r["ast"], r["hst"])):
                    pts = 3 if gf > ga else 1 if gf == ga else 0
                    xpts = 3 * fair[i] + fair[1]
                    hist[team].append((pts, xpts, sf - sa, fair[i], gf < ga, gf > ga))
    mean = {k: v[1] / v[0] for k, v in base.items() if v[0]}
    acc = defaultdict(Acc)
    for ang, tier, side, band, clv, plc, best_pl, late in bets:
        ex = clv - mean.get((side, band), 0.0)
        acc[(ang, "all")].add(ex, clv, plc, best_pl, late)
        acc[(ang, tier)].add(ex, clv, plc, best_pl, late)
        acc[(ang, side)].add(ex, clv, plc, best_pl, late)
    out = ["📉 BAD RESULTS, PLAYED FINE? · 22 leagues, 2012/13 on, Pinnacle 1X2",
           "Back the team next game at Pinnacle OPEN. xsCLV = CLV minus same-OPEN-price baseline (0 = market already",
           "knows) · [12-19|19+] · ROI cl at Pinnacle close · best = best closing price · ★ xsCLV > 2.5 SE", ""]
    for ang in ANGLES:
        out.append(ang.upper())
        for k in ("all", "home", "away", "top5", "other"):
            if (ang, k) in acc:
                out.append("  " + acc[(ang, k)].line(k, 6))
    return "\n".join(out)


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
    if len(g) == 5:
        short = sum(x[1] for x in g) - sum(x[0] for x in g)
        if short >= 3:
            out.append("short 3+ pts (5)")
            if sum(x[2] for x in g) >= 0:
                out.append("short 3+ pts, SOT ok")
    return out


def _lucky(h):
    g = list(h)
    return len(g) >= 3 and all(x[5] for x in g[-3:]) and sum(x[2] for x in g[-3:]) < 0
