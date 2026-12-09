"""Dixon-Coles goals model on the fbdl data (football.sqlite), walk-forward backtest vs Pinnacle.

Model, per league: home goals ~ Poisson(home_adv * attack_home * defence_away), away goals ~
Poisson(attack_away * defence_home), with the Dixon-Coles low-score correction (rho) and time decay
(older matches count less, half-life ~1 year). Refit every 7 days using ONLY matches before that date,
so every prediction is genuinely out of sample.

Fit: weighted Maher fixed-point iterations for attack/defence/home (fast, numpy only - no scipy on the
server), ratings shrunk a little towards average so promoted teams aren't wild, then rho by 1-D search.

Prices every match: expected goals each side, 1X2, Over/Under 1.5 / 2.5 / 3.5, BTTS. Stored in
football.sqlite table dc_pred.

Backtest (Pinnacle columns exist for 1X2 and O/U 2.5 only - football-data has no O/U 1.5/3.5 or BTTS
odds, so those are checked for calibration instead):
  - log loss: model vs de-margined Pinnacle close. Below Pinnacle = the model knows more than the close.
  - BET AT CLOSE when model prob x Pinnacle close >= 1 + edge  -> ROI at the close ("beats the close").
  - BET AT OPEN  when model prob x Pinnacle open  >= 1 + edge  -> CLV vs the de-margined close + ROI."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

import numpy as np

from .devig import power
from .football import LEAGUES, connect

XI = 0.0019          # time decay per day (half-life ~365 days)
WINDOW = 1100        # days of history used in each fit
PRIOR = 3.0          # pseudo-games pulling each rating towards average
REFIT = 7            # days between refits
MIN_GAMES = 6        # each team needs this many games in the window to be priced
MAXG = 10
EDGES = (0.02, 0.05, 0.10)
MARKETS = ("home", "draw", "away", "under2.5", "over2.5")
_FACT = np.array([math.factorial(k) for k in range(MAXG + 1)], dtype=float)
_K = np.arange(MAXG + 1)


# ------------------------------------------------------------------ model

def fit(h, a, hg, ag, w, nt, init=None, iters=60, with_rho=True):
    """Weighted Dixon-Coles fit. h/a team indices, hg/ag goals, w weights. Returns (att, dfn, home, rho)."""
    att, dfn, home = (np.ones(nt), np.ones(nt), 1.3) if init is None else (init[0].copy(), init[1].copy(), init[2])
    g = (np.sum(w * hg) + np.sum(w * ag)) / (2 * np.sum(w))  # avg goals per team per game
    pk = PRIOR * g
    for _ in range(iters):
        # attack: goals scored / goals expected with attack = 1
        num = np.bincount(h, w * hg, nt) + np.bincount(a, w * ag, nt) + pk
        den = np.bincount(h, w * home * dfn[a], nt) + np.bincount(a, w * dfn[h], nt) + pk
        new_att = num / np.maximum(den, 1e-9)
        new_att /= np.mean(new_att[np.bincount(np.r_[h, a], minlength=nt) > 0]) if len(h) else 1
        num = np.bincount(a, w * hg, nt) + np.bincount(h, w * ag, nt) + pk
        den = np.bincount(a, w * home * new_att[h], nt) + np.bincount(h, w * new_att[a], nt) + pk
        new_dfn = num / np.maximum(den, 1e-9)
        new_home = np.sum(w * hg) / max(np.sum(w * new_att[h] * new_dfn[a]), 1e-9)
        done = np.max(np.abs(new_att - att)) < 1e-6 and np.max(np.abs(new_dfn - dfn)) < 1e-6
        att, dfn, home = new_att, new_dfn, new_home
        if done:
            break
    if not with_rho:  # e.g. ratings on shots - no low-score correction
        return att, dfn, float(home), 0.0
    # rho: maximise the weighted tau log-likelihood on low scores, lambdas fixed
    lam, mu = home * att[h] * dfn[a], att[a] * dfn[h]
    low = (hg <= 1) & (ag <= 1)
    best, rho = -1e18, 0.0
    for r in np.arange(-0.25, 0.101, 0.01):
        t = _tau(hg[low], ag[low], lam[low], mu[low], r)
        if np.any(t <= 0):
            continue
        ll = np.sum(w[low] * np.log(t))
        if ll > best:
            best, rho = ll, float(r)
    return att, dfn, float(home), rho


def _tau(x, y, lam, mu, rho):
    t = np.ones_like(lam, dtype=float)
    t = np.where((x == 0) & (y == 0), 1 - lam * mu * rho, t)
    t = np.where((x == 0) & (y == 1), 1 + lam * rho, t)
    t = np.where((x == 1) & (y == 0), 1 + mu * rho, t)
    t = np.where((x == 1) & (y == 1), 1 - rho, t)
    return t


def score_matrix(lam: float, mu: float, rho: float) -> np.ndarray:
    ph = np.exp(-lam) * lam ** _K / _FACT
    pa = np.exp(-mu) * mu ** _K / _FACT
    m = np.outer(ph, pa)
    m[0, 0] *= max(1 - lam * mu * rho, 1e-9)
    m[0, 1] *= max(1 + lam * rho, 1e-9)
    m[1, 0] *= max(1 + mu * rho, 1e-9)
    m[1, 1] *= max(1 - rho, 1e-9)
    return m / m.sum()


def markets(lam: float, mu: float, rho: float) -> dict:
    m = score_matrix(lam, mu, rho)
    tot = _K[:, None] + _K[None, :]
    return {"home": float(np.tril(m, -1).sum()), "draw": float(np.trace(m)), "away": float(np.triu(m, 1).sum()),
            "over1.5": float(m[tot >= 2].sum()), "over2.5": float(m[tot >= 3].sum()),
            "over3.5": float(m[tot >= 4].sum()), "btts": float(m[1:, 1:].sum())}


# ------------------------------------------------------------------ walk-forward

COLS = ["season", "date", "home", "away", "fthg", "ftag", "ph", "pd", "pa", "pch", "pcd", "pca",
        "pu", "po", "pcu", "pco"]


def predict_league(db, div: str):
    """Yield (match dict, model probs, lam, mu) for every match that could be priced, walk-forward."""
    rows = [dict(zip(COLS, r)) for r in db.execute(
        "SELECT " + ", ".join(f'"{c}"' for c in COLS) + " FROM fb WHERE div=? ORDER BY date, home", (div,))]
    if len(rows) < 300:
        return
    teams = {t: i for i, t in enumerate(sorted({r["home"] for r in rows} | {r["away"] for r in rows}))}
    nt = len(teams)
    d = np.array([date.fromisoformat(r["date"]).toordinal() for r in rows])
    h = np.array([teams[r["home"]] for r in rows])
    a = np.array([teams[r["away"]] for r in rows])
    hg = np.array([r["fthg"] for r in rows], dtype=float)
    ag = np.array([r["ftag"] for r in rows], dtype=float)
    state, fitted_on = None, -10 ** 9
    for i, r in enumerate(rows):
        if d[i] - fitted_on >= REFIT or state is None:
            lo = np.searchsorted(d, d[i] - WINDOW)
            hi = np.searchsorted(d, d[i])  # strictly before today
            if hi - lo < 200:
                continue
            sl = slice(lo, hi)
            w = np.exp(-XI * (d[i] - d[sl]))
            state = fit(h[sl], a[sl], hg[sl], ag[sl], w, nt, None if state is None else state[:3])
            games = np.bincount(np.r_[h[sl], a[sl]], minlength=nt)
            fitted_on = d[i]
        if state is None or games[h[i]] < MIN_GAMES or games[a[i]] < MIN_GAMES:
            continue
        att, dfn, home, rho = state
        lam, mu = home * att[h[i]] * dfn[a[i]], att[a[i]] * dfn[h[i]]
        yield r, markets(lam, mu, rho), lam, mu
    # latest ratings (for the "predicted goals" table)
    if state is not None:
        inv = {i: t for t, i in teams.items()}
        current = {r["home"] for r in rows if r["season"] == rows[-1]["season"]}
        att, dfn, home, rho = state
        idx = [i for i in range(nt) if inv[i] in current]
        ma, md = float(np.mean(att[idx])), float(np.mean(dfn[idx]))
        sh = math.sqrt(home)
        ratings = sorted(((inv[i], sh * att[i] * md, sh * ma * dfn[i]) for i in idx), key=lambda x: x[2] - x[1])
        predict_league.ratings[div] = (home, rho, ratings)


predict_league.ratings = {}


# ------------------------------------------------------------------ backtest bookkeeping

class Bets:
    __slots__ = ("n", "pl", "pl2", "clv", "cv2", "n1", "pl1", "n2", "pl2_")

    def __init__(self):
        self.n = self.n1 = self.n2 = 0
        self.pl = self.pl2 = self.clv = self.cv2 = self.pl1 = self.pl2_ = 0.0

    def add(self, pl, clv, late):
        self.n += 1
        self.pl += pl
        self.pl2 += pl * pl
        self.clv += clv
        self.cv2 += clv * clv
        if late:
            self.n2 += 1
            self.pl2_ += pl
        else:
            self.n1 += 1
            self.pl1 += pl

    def roi(self):
        return self.pl / self.n if self.n else 0.0

    def se(self):
        if not self.n:
            return 0.0
        m = self.pl / self.n
        return math.sqrt(max(self.pl2 / self.n - m * m, 0) / self.n)

    def text(self, clv=False):
        if not self.n:
            return "-"
        p1 = f"{self.pl1 / self.n1:+.0%}" if self.n1 >= 30 else "-"
        p2 = f"{self.pl2_ / self.n2:+.0%}" if self.n2 >= 30 else "-"
        star = " ★" if self.n >= 100 and self.roi() > 2.5 * self.se() else ""
        c = ""
        if clv:
            m = self.clv / self.n
            cse = math.sqrt(max(self.cv2 / self.n - m * m, 0) / self.n)
            c = f" CLV {m:+.1%}±{cse:.1%}"
            if self.n >= 100 and m > 2.5 * cse and "★" not in star:
                star = " ★clv"
        return f"n{self.n} ROI {self.roi():+.1%}±{self.se():.1%} [{p1}|{p2}]{c}{star}"


def _won(mk, hg, ag):
    return {"home": hg > ag, "draw": hg == ag, "away": hg < ag,
            "under2.5": hg + ag <= 2, "over2.5": hg + ag >= 3}[mk]


def _prices(r):
    """(open, close, fair close prob) per market, None where Pinnacle is missing."""
    out = {}
    if all(r[k] for k in ("pch", "pcd", "pca")):
        fair = power([r["pch"], r["pcd"], r["pca"]])
        for i, (mk, o, c) in enumerate((("home", "ph", "pch"), ("draw", "pd", "pcd"), ("away", "pa", "pca"))):
            out[mk] = (r[o], r[c], fair[i])
    if r["pcu"] and r["pco"]:
        fair = power([r["pcu"], r["pco"]])
        out["under2.5"] = (r["pu"], r["pcu"], fair[0])
        out["over2.5"] = (r["po"], r["pco"], fair[1])
    return out


def backtest(path: str, store: bool = True) -> dict[str, str]:
    """Returns {'summary': short text for Telegram, 'full': everything}."""
    db = connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS dc_pred (div TEXT, date TEXT, home TEXT, away TEXT, season TEXT,
                  xg_home REAL, xg_away REAL, p_home REAL, p_draw REAL, p_away REAL, p_over15 REAL,
                  p_over25 REAL, p_over35 REAL, p_btts REAL, PRIMARY KEY (div, date, home, away))""")
    predict_league.ratings = {}
    close = defaultdict(Bets)     # (div, market, edge) -> bets at the close
    opened = defaultdict(Bets)    # (div, market, edge) -> bets at the open
    by_season = defaultdict(Bets)  # (market, season) -> close bets at 5% edge
    ll = defaultdict(lambda: [0, 0.0, 0.0])   # (div, '1x2'|'ou25') -> [n, model ll, pinnacle ll]
    cal = defaultdict(lambda: [0, 0.0, 0])    # (market, prob bucket) -> [n, sum p, hits]
    goals = defaultdict(lambda: [0, 0.0, 0.0])  # div -> [n, predicted goals, actual goals]
    priced = 0
    for div in LEAGUES:
        batch = []
        for r, p, lam, mu in predict_league(db, div):
            priced += 1
            hg, ag = r["fthg"], r["ftag"]
            late = r["season"] >= "1920"
            goals[div][0] += 1
            goals[div][1] += lam + mu
            goals[div][2] += hg + ag
            batch.append((div, r["date"], r["home"], r["away"], r["season"], lam, mu, p["home"], p["draw"],
                          p["away"], p["over1.5"], p["over2.5"], p["over3.5"], p["btts"]))
            # calibration for every market (incl. the ones without odds)
            for mk, prob, hit in (("over1.5", p["over1.5"], hg + ag >= 2), ("over2.5", p["over2.5"], hg + ag >= 3),
                                  ("over3.5", p["over3.5"], hg + ag >= 4), ("btts", p["btts"], hg > 0 and ag > 0),
                                  ("home", p["home"], hg > ag)):
                b = min(int(prob * 10), 9)
                c = cal[(mk, b)]
                c[0] += 1
                c[1] += prob
                c[2] += hit
            px = _prices(r)
            model = {"home": p["home"], "draw": p["draw"], "away": p["away"],
                     "under2.5": 1 - p["over2.5"], "over2.5": p["over2.5"]}
            # log loss vs Pinnacle close
            if all(k in px for k in ("home", "draw", "away")):
                res = "home" if hg > ag else "draw" if hg == ag else "away"
                x = ll[(div, "1x2")]
                x[0] += 1
                x[1] -= math.log(max(model[res], 1e-9))
                x[2] -= math.log(px[res][2])
            if "under2.5" in px:
                res = "under2.5" if hg + ag <= 2 else "over2.5"
                x = ll[(div, "ou25")]
                x[0] += 1
                x[1] -= math.log(max(model[res], 1e-9))
                x[2] -= math.log(px[res][2])
            for mk, (po, pc, fair) in px.items():
                won = _won(mk, hg, ag)
                for e in EDGES:
                    if pc and model[mk] * pc >= 1 + e:
                        close[(div, mk, e)].add(pc - 1 if won else -1.0, 0.0, late)
                        if e == 0.05:
                            by_season[(mk, r["season"])].add(pc - 1 if won else -1.0, 0.0, late)
                    if po and model[mk] * po >= 1 + e:
                        opened[(div, mk, e)].add(po - 1 if won else -1.0, po * fair - 1, late)
        if store and batch:
            db.executemany("INSERT OR REPLACE INTO dc_pred VALUES (" + ",".join("?" * 14) + ")", batch)
            db.commit()
    if not priced:
        return {"summary": "Dixon-Coles: no data - run fbdl first.", "full": "No data."}
    return _report(priced, close, opened, by_season, ll, cal, goals)


def _total(d, mk, e, divs=None):
    t = Bets()
    for (dv, m, ee), b in d.items():
        if m == mk and ee == e and (divs is None or dv in divs):
            t.n += b.n
            t.pl += b.pl
            t.pl2 += b.pl2
            t.clv += b.clv
            t.cv2 += b.cv2
            t.n1 += b.n1
            t.pl1 += b.pl1
            t.n2 += b.n2
            t.pl2_ += b.pl2_
    return t


def _report(priced, close, opened, by_season, ll, cal, goals) -> dict[str, str]:
    head = [f"⚽ DIXON-COLES BACKTEST · {priced} matches priced out of sample (walk-forward, weekly refit)",
            "ROI = level stakes. [12-19|19+] = ROI in each period. ★ = ROI > 2.5 SE above 0.",
            "1X2 tested 2012/13+, O/U 2.5 only 2019/20+ (no older Pinnacle O/U prices)."]
    s = head + ["", "BET AT PINNACLE CLOSE when model value ≥ edge, all leagues:"]
    for mk in MARKETS:
        s.append(f" {mk}")
        for e in EDGES:
            s.append(f"   {e:>4.0%}+ {_total(close, mk, e).text()}")
    s += ["", "BET AT PINNACLE OPEN, model value ≥5% (CLV = vs de-margined close):"]
    for mk in MARKETS:
        s.append(f" {mk:9} {_total(opened, mk, 0.05).text(clv=True)}")

    # model vs market
    s += ["", "LOG LOSS model vs Pinnacle close (lower is better; + = model worse):"]
    for div in LEAGUES:
        a, b = ll.get((div, "1x2")), ll.get((div, "ou25"))
        if not a or not a[0]:
            continue
        txt = f" {LEAGUES[div]:15} 1X2 {(a[1] - a[2]) / a[0]:+.3f}"
        if b and b[0]:
            txt += f" · OU2.5 {(b[1] - b[2]) / b[0]:+.3f}"
        s.append(txt)

    # what beats the close: every league x market cell with positive ROI at the close
    s += ["", "WHAT BEATS THE CLOSE (league × market, 5% edge, n≥100, ROI>0), best first:"]
    cells = [(b.roi(), dv, mk, b) for (dv, mk, e), b in close.items() if e == 0.05 and b.n >= 100 and b.roi() > 0]
    for roi, dv, mk, b in sorted(cells, key=lambda x: -x[0])[:20]:
        s.append(f" {LEAGUES[dv]:15} {mk:8} {b.text()}")
    if not cells:
        s.append(" none")

    s += ["", "UNDER 2.5 at the close, 5% edge, by league:"]
    for div in LEAGUES:
        b = close.get((div, "under2.5", 0.05))
        if b and b.n:
            s.append(f" {LEAGUES[div]:15} {b.text()}")
    s += ["", "UNDER 2.5 at the close, 5% edge, by season:"]
    for (mk, sea), b in sorted(by_season.items()):
        if mk == "under2.5":
            s.append(f" 20{sea[:2]}/{sea[2:]} {b.text()}")
    summary = "\n".join(s)

    f = list(s)
    f += ["", "FULL TABLE: bets at the close by league × market × edge"]
    for div in LEAGUES:
        if not any(k[0] == div for k in close):
            continue
        f.append(LEAGUES[div])
        for mk in MARKETS:
            f.append(f"  {mk:8} " + " | ".join(f"{e:.0%}: {close[(div, mk, e)].text()}" for e in EDGES
                                               if (div, mk, e) in close))
    f += ["", "1X2 at the close, 5% edge, by season:"]
    for mk in ("home", "draw", "away", "over2.5"):
        for (m, sea), b in sorted(by_season.items()):
            if m == mk:
                f.append(f" {mk:8} 20{sea[:2]}/{sea[2:]} {b.text()}")
    f += ["", "CALIBRATION (predicted vs actual; no Pinnacle odds for O/U 1.5, 3.5, BTTS in this data):"]
    for mk in ("over1.5", "over2.5", "over3.5", "btts", "home"):
        parts = []
        for b in range(10):
            c = cal.get((mk, b))
            if c and c[0] >= 200:
                parts.append(f"{c[1] / c[0]:.0%}→{c[2] / c[0]:.0%}")
        f.append(f" {mk:8} " + " ".join(parts))
    f += ["", "GOALS: predicted vs actual per game"]
    for div, (n, p, a) in goals.items():
        f.append(f" {LEAGUES[div]:15} n{n} model {p / n:.2f} actual {a / n:.2f}")
    f += ["", "CURRENT RATINGS (expected goals vs an average team, neutral ground):"]
    for div, (home, rho, rat) in predict_league.ratings.items():
        f.append(f"{LEAGUES[div]} (home ×{home:.2f}, rho {rho:+.2f})")
        for t, sc, cn in rat:
            f.append(f"  {t:18} scores {sc:.2f} concedes {cn:.2f}")
    s += ["", "Calibration for O/U 1.5 / 3.5 / BTTS, per-season 1X2, full league tables and team ratings: "
              "/tmp/dcmodel.log"]
    return {"summary": "\n".join(s), "full": "\n".join(f)}


def chunks(text: str, size: int = 3800) -> list[str]:
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > size:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out
