"""Our own football model: goals + shots on target + shots ratings, blended, optionally with the opener.

Pass 1 (per league, walk-forward, weekly refit on matches BEFORE the date only):
    three sets of team ratings, each a time-decayed attack/defence/home fit (dixoncoles.fit):
    goals (with Dixon-Coles rho), shots on target, total shots -> expected goals / SOT / shots per side.
Pass 2 (all leagues pooled, season by season): a Poisson regression that turns those into expected goals,
    fitted only on EARLIER seasons and used on the next one. Two versions:
      own    - goals + SOT + shots ratings (no prices at all)
      own+op - the same plus Pinnacle's OPENING 1X2 price (what the market thought a day before)
    then Dixon-Coles score grids -> 1X2, O/U 1.5/2.5/3.5, BTTS.

The tests that matter:
  - log loss vs Pinnacle CLOSE and vs Pinnacle OPEN. own+op beating the OPEN line = we add something to the
    market a day out -> that should show as CLV.
  - bets at the open when the model sees value: CLV vs the de-margined close (★clv = CLV > 2.5 SE) and ROI.
  - bets at the close (does anything beat the close outright)."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

import numpy as np

from . import dixoncoles as dc
from .devig import power
from .football import LEAGUES, connect

COLS = ["season", "date", "home", "away", "fthg", "ftag", "hs", "as_", "hst", "ast",
        "ph", "pd", "pa", "pch", "pcd", "pca", "pu", "po", "pcu", "pco"]
# feature rows: [lg_h, lg_a, sot_h, sot_a, sh_h, sh_a, rho, m_open] (m_open = log p_home/p_away at the open)


def features(db, div: str):
    """Walk-forward ratings for one league. Yields (row dict, feature list)."""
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
    nan = float("nan")
    st = {k: np.array([r[c] if r[c] is not None else nan for r in rows], dtype=float)
          for k, c in (("hst", "hst"), ("ast", "ast"), ("hs", "hs"), ("as", "as_"))}
    G = S = SH = None
    fitted_on = -10 ** 9
    for i, r in enumerate(rows):
        if d[i] - fitted_on >= dc.REFIT or G is None:
            lo, hi = np.searchsorted(d, d[i] - dc.WINDOW), np.searchsorted(d, d[i])
            if hi - lo < 200:
                continue
            sl = slice(lo, hi)
            w = np.exp(-dc.XI * (d[i] - d[sl]))
            G = dc.fit(h[sl], a[sl], hg[sl], ag[sl], w, nt, None if G is None else G[:3])
            games = np.bincount(np.r_[h[sl], a[sl]], minlength=nt)
            S = SH = None
            for key, (x, y) in (("S", ("hst", "ast")), ("SH", ("hs", "as"))):
                ok = ~np.isnan(st[x][sl]) & ~np.isnan(st[y][sl])
                if ok.sum() >= 200:
                    f = dc.fit(h[sl][ok], a[sl][ok], st[x][sl][ok], st[y][sl][ok], w[ok], nt, with_rho=False)
                    sgames = np.bincount(np.r_[h[sl][ok], a[sl][ok]], minlength=nt)
                    if key == "S":
                        S = (f, sgames)
                    else:
                        SH = (f, sgames)
            fitted_on = d[i]
        if G is None or games[h[i]] < dc.MIN_GAMES or games[a[i]] < dc.MIN_GAMES:
            continue
        att, dfn, home, rho = G
        f = [home * att[h[i]] * dfn[a[i]], att[a[i]] * dfn[h[i]]]
        for R in (S, SH):
            if R and R[1][h[i]] >= dc.MIN_GAMES and R[1][a[i]] >= dc.MIN_GAMES:
                (sa, sd, shome, _), _g = R
                f += [shome * sa[h[i]] * sd[a[i]], sa[a[i]] * sd[h[i]]]
            else:
                f += [nan, nan]
        f.append(rho)
        f.append(math.log(r["ph"] / r["pa"]) * -1 if r["ph"] and r["pa"] else nan)  # >0 = home favoured
        yield r, f


def _design(F, with_open):
    """Stacked home/away rows for the goals regression. F: n x 8 feature array."""
    n = len(F)
    one = np.ones(n)
    cols_h = [one, np.ones(n), np.log(F[:, 0]), np.log(F[:, 2]), np.log(F[:, 4])]
    cols_a = [one, np.zeros(n), np.log(F[:, 1]), np.log(F[:, 3]), np.log(F[:, 5])]
    if with_open:
        cols_h.append(F[:, 7])
        cols_a.append(-F[:, 7])
    return np.column_stack(cols_h), np.column_stack(cols_a)


def poisson_glm(X, y, iters=25):
    beta = np.zeros(X.shape[1])
    beta[0] = math.log(max(y.mean(), 1e-6))
    for _ in range(iters):
        eta = np.clip(X @ beta, -5, 5)
        mu = np.exp(eta)
        z = eta + (y - mu) / mu
        XtW = X.T * mu
        new = np.linalg.solve(XtW @ X + 1e-6 * np.eye(X.shape[1]), XtW @ z)
        if np.max(np.abs(new - beta)) < 1e-8:
            return new
        beta = new
    return beta


KEEP = ("season", "fthg", "ftag", "ph", "pd", "pa", "pch", "pcd", "pca", "pu", "po", "pcu", "pco")
MIN_TRAIN = 3000  # rows needed before the blend is fitted
NAMES = ["const", "home", "goals rating", "SOT rating", "shots rating", "open price"]


def run(path: str) -> dict[str, str]:
    db = connect(path)
    meta, feats = [], []
    for div in LEAGUES:
        for r, f in features(db, div):
            meta.append((div, {k: r[k] for k in KEEP}))
            feats.append(f)
    if not meta:
        return {"summary": "ownmodel: no data - run fbdl first.", "full": "No data."}
    F = np.array(feats, dtype=float)
    seasons = np.array([r["season"] for _, r in meta])
    hgs = np.array([r["fthg"] for _, r in meta], dtype=float)
    ags = np.array([r["ftag"] for _, r in meta], dtype=float)
    full = ~np.isnan(F[:, :6]).any(axis=1) & (F[:, :6] > 0).all(axis=1)
    has_open = full & ~np.isnan(F[:, 7])

    # pass 2: season-by-season pooled regression, trained on earlier seasons only
    lam = {"own": np.full(len(F), np.nan), "own+op": np.full(len(F), np.nan)}
    mu = {"own": np.full(len(F), np.nan), "own+op": np.full(len(F), np.nan)}
    coefs = {}
    for s in sorted(set(seasons)):
        train_all, test_all = seasons < s, seasons == s
        for ver, ok, wo in (("own", full, False), ("own+op", has_open, True)):
            tr, te = train_all & ok, test_all & ok
            if tr.sum() < MIN_TRAIN or not te.any():
                continue
            Xh, Xa = _design(F[tr], wo)
            beta = poisson_glm(np.vstack([Xh, Xa]), np.r_[hgs[tr], ags[tr]])
            coefs[(ver, s)] = beta
            Xh, Xa = _design(F[te], wo)
            lam[ver][te] = np.exp(Xh @ beta)
            mu[ver][te] = np.exp(Xa @ beta)

    # evaluate all three versions on exactly the same matches (where own+op exists)
    evalm = ~np.isnan(lam["own+op"])
    vers = ("goals-only", "own", "own+op")
    ll = defaultdict(lambda: [0, 0.0, 0.0, 0.0])  # (ver, div, mkt) -> [n, model, pin close, pin open]
    close = {v: defaultdict(dc.Bets) for v in vers}
    opened = {v: defaultdict(dc.Bets) for v in vers}
    cal = defaultdict(lambda: [0, 0.0, 0])
    n_eval = 0
    for k in np.flatnonzero(evalm):
        div, r = meta[k]
        hg, ag = r["fthg"], r["ftag"]
        late = r["season"] >= "1920"
        rho = F[k, 6]
        px = dc._prices(r)
        fair_open = {}
        if r["ph"] and r["pd"] and r["pa"]:
            fo = power([r["ph"], r["pd"], r["pa"]])
            fair_open.update(home=fo[0], draw=fo[1], away=fo[2])
        if r["pu"] and r["po"]:
            fo = power([r["pu"], r["po"]])
            fair_open.update({"under2.5": fo[0], "over2.5": fo[1]})
        n_eval += 1
        for v in vers:
            lm, mm = (F[k, 0], F[k, 1]) if v == "goals-only" else (lam[v][k], mu[v][k])
            p = dc.markets(lm, mm, rho)
            model = {"home": p["home"], "draw": p["draw"], "away": p["away"],
                     "under2.5": 1 - p["over2.5"], "over2.5": p["over2.5"]}
            if v == "own+op":
                for mk, prob, hit in (("over1.5", p["over1.5"], hg + ag >= 2), ("over2.5", p["over2.5"], hg + ag >= 3),
                                      ("over3.5", p["over3.5"], hg + ag >= 4), ("btts", p["btts"], hg > 0 and ag > 0)):
                    c = cal[(mk, min(int(prob * 10), 9))]
                    c[0] += 1
                    c[1] += prob
                    c[2] += hit
            for mkt, res in (("1x2", "home" if hg > ag else "draw" if hg == ag else "away"),
                             ("ou25", "under2.5" if hg + ag <= 2 else "over2.5")):
                if res in px and res in fair_open:
                    x = ll[(v, div, mkt)]
                    x[0] += 1
                    x[1] -= math.log(max(model[res], 1e-9))
                    x[2] -= math.log(px[res][2])
                    x[3] -= math.log(fair_open[res])
            for mk, (po, pc, fair) in px.items():
                won = dc._won(mk, hg, ag)
                for e in dc.EDGES:
                    if pc and model[mk] * pc >= 1 + e:
                        close[v][(div, mk, e)].add(pc - 1 if won else -1.0, 0.0, late)
                    if po and model[mk] * po >= 1 + e:
                        opened[v][(div, mk, e)].add(po - 1 if won else -1.0, po * fair - 1, late)
    return _report(n_eval, sorted(set(seasons[evalm])), ll, close, opened, cal, coefs)


def _ll(ll, ver, mkt, divs=None):
    n = m = c = o = 0.0
    for (v, d, mk), x in ll.items():
        if v == ver and mk == mkt and (divs is None or d in divs):
            n, m, c, o = n + x[0], m + x[1], c + x[2], o + x[3]
    return (m - c) / n if n else float("nan"), (m - o) / n if n else float("nan"), int(n)


def _report(n_eval, seasons, ll, close, opened, cal, coefs) -> dict[str, str]:
    first, last = seasons[0], seasons[-1]
    s = [f"⚽ OWN MODEL · {n_eval} matches, 20{first[:2]}/{first[2:]}-20{last[:2]}/{last[2:]}, all out of sample",
         "goals-only = last night's Dixon-Coles · own = goals+SOT+shots ratings · own+op = own + Pinnacle opener",
         "", "LOG LOSS gap, all leagues (model minus Pinnacle; below 0 = model better):",
         "              1X2 vs close / vs open   ·  OU2.5 vs close / vs open"]
    for v in ("goals-only", "own", "own+op"):
        a, b = _ll(ll, v, "1x2"), _ll(ll, v, "ou25")
        s.append(f" {v:11} {a[0]:+.4f} / {a[1]:+.4f}  ·  {b[0]:+.4f} / {b[1]:+.4f}")
    s += ["", "OU2.5 gap vs the OPEN by league, own+op (below 0 = we beat the opener):"]
    rows = []
    for div in LEAGUES:
        g = _ll(ll, "own+op", "ou25", {div})
        g1 = _ll(ll, "own+op", "1x2", {div})
        if g[2]:
            rows.append((g[1], f" {LEAGUES[div]:15} OU {g[1]:+.4f} · 1X2 {g1[1]:+.4f} (n{g[2]})"))
    s += [t for _, t in sorted(rows)]

    s += ["", "BET AT THE OPEN, own+op, value ≥5% (CLV vs de-margined close, ★clv = CLV > 2.5 SE):"]
    for mk in dc.MARKETS:
        s.append(f" {mk:9} {dc._total(opened['own+op'], mk, 0.05).text(clv=True)}")
    s += ["", "BET AT THE OPEN, own (no prices used), value ≥5%:"]
    for mk in dc.MARKETS:
        s.append(f" {mk:9} {dc._total(opened['own'], mk, 0.05).text(clv=True)}")

    s += ["", "BEST AT THE OPEN by CLV (own+op, league × market, 5%, n≥100):"]
    cells = [(b.clv / b.n, dv, mk, b) for (dv, mk, e), b in opened["own+op"].items() if e == 0.05 and b.n >= 100]
    for c, dv, mk, b in sorted(cells, key=lambda x: -x[0])[:12]:
        s.append(f" {LEAGUES[dv]:15} {mk:8} {b.text(clv=True)}")
    s += ["", "UNDER 2.5 at the open by league (own+op, 5%):"]
    for div in LEAGUES:
        b = opened["own+op"].get((div, "under2.5", 0.05))
        if b and b.n:
            s.append(f" {LEAGUES[div]:15} {b.text(clv=True)}")

    s += ["", "BET AT THE CLOSE, own+op, value ≥5%:"]
    for mk in dc.MARKETS:
        s.append(f" {mk:9} {dc._total(close['own+op'], mk, 0.05).text()}")

    last_own = max((k for k in coefs if k[0] == "own"), default=None, key=lambda k: k[1])
    last_op = max((k for k in coefs if k[0] == "own+op"), default=None, key=lambda k: k[1])
    s += ["", "WHAT THE MODEL LEARNED (latest season's weights on log ratings):"]
    for k in (last_own, last_op):
        if k:
            s.append(f" {k[0]:7} " + " · ".join(f"{n} {b:+.2f}" for n, b in zip(NAMES[1:], coefs[k][1:])))
    summary = "\n".join(s) + "\n\nFull tables + calibration in /tmp/ownmodel.log"

    f = list(s)
    for v in ("own+op", "own", "goals-only"):
        f += ["", f"FULL: {v} bets at the OPEN by league × market (5% | 10%)"]
        for div in LEAGUES:
            if any(k[0] == div for k in opened[v]):
                f.append(LEAGUES[div])
                for mk in dc.MARKETS:
                    f.append(f"  {mk:8} " + " | ".join(opened[v][(div, mk, e)].text(clv=True)
                                                      for e in (0.05, 0.10) if (div, mk, e) in opened[v]))
    f += ["", "FULL: own+op bets at the CLOSE by league × market (5%)"]
    for div in LEAGUES:
        for mk in dc.MARKETS:
            b = close["own+op"].get((div, mk, 0.05))
            if b and b.n:
                f.append(f" {LEAGUES[div]:15} {mk:8} {b.text()}")
    f += ["", "LOG LOSS by league (model minus Pinnacle close / open), 1X2 and OU2.5:"]
    for div in LEAGUES:
        parts = []
        for v in ("goals-only", "own", "own+op"):
            a, b = _ll(ll, v, "1x2", {div}), _ll(ll, v, "ou25", {div})
            parts.append(f"{v} {a[0]:+.3f}/{a[1]:+.3f} {b[0]:+.3f}/{b[1]:+.3f}")
        f.append(f" {LEAGUES[div]:15} " + " | ".join(parts))
    f += ["", "CALIBRATION own+op (predicted → actual; no odds for O/U 1.5, 3.5, BTTS):"]
    for mk in ("over1.5", "over2.5", "over3.5", "btts"):
        parts = [f"{c[1] / c[0]:.0%}→{c[2] / c[0]:.0%}" for b in range(10)
                 if (c := cal.get((mk, b))) and c[0] >= 200]
        f.append(f" {mk:8} " + " ".join(parts))
    f += ["", "WEIGHTS by season:"]
    for (v, sea), b in sorted(coefs.items()):
        f.append(f" {v:7} 20{sea[:2]}/{sea[2:]} " + " ".join(f"{x:+.2f}" for x in b))
    return {"summary": summary, "full": "\n".join(f)}
