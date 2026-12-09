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
MIN_TRAIN = 3000
MIN_BLEND = 2000  # matches needed before the Benter blend is fitted  # rows needed before the blend is fitted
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

    # model probabilities for every version, on the matches where own+op exists
    evalm = np.flatnonzero(~np.isnan(lam["own+op"]))
    n = len(evalm)
    vers = ("goals-only", "own", "own+op")
    PM = {v: np.zeros((n, 5)) for v in vers}         # home, draw, away, under2.5, over2.5
    FO = np.full((n, 5), np.nan)                      # de-margined Pinnacle OPEN, same order
    Y1 = np.zeros(n, dtype=int)                       # 0 home 1 draw 2 away
    Y2 = np.zeros(n, dtype=int)                       # 0 under 1 over
    cal = defaultdict(lambda: [0, 0.0, 0])
    for i, k in enumerate(evalm):
        div, r = meta[k]
        hg, ag = r["fthg"], r["ftag"]
        Y1[i] = 0 if hg > ag else 1 if hg == ag else 2
        Y2[i] = int(hg + ag >= 3)
        if r["ph"] and r["pd"] and r["pa"]:
            FO[i, :3] = power([r["ph"], r["pd"], r["pa"]])
        if r["pu"] and r["po"]:
            FO[i, 3:] = power([r["pu"], r["po"]])
        for v in vers:
            lm, mm = (F[k, 0], F[k, 1]) if v == "goals-only" else (lam[v][k], mu[v][k])
            p = dc.markets(lm, mm, F[k, 6])
            PM[v][i] = (p["home"], p["draw"], p["away"], 1 - p["over2.5"], p["over2.5"])
            if v == "own":
                for mk, prob, hit in (("over1.5", p["over1.5"], hg + ag >= 2), ("over2.5", p["over2.5"], hg + ag >= 3),
                                      ("over3.5", p["over3.5"], hg + ag >= 4), ("btts", p["btts"], hg > 0 and ag > 0)):
                    c = cal[(mk, min(int(prob * 10), 9))]
                    c[0] += 1
                    c[1] += prob
                    c[2] += hit

    # Benter blend: p ∝ p_open^a · p_own^b, fitted on earlier seasons only. b > 0 = our model adds to the opener.
    PB = np.full((n, 5), np.nan)
    blendw = {}
    sea = seasons[evalm]
    for cols, Y, tag in ((slice(0, 3), Y1, "1x2"), (slice(3, 5), Y2, "ou25")):
        ok = ~np.isnan(FO[:, cols]).any(axis=1)
        X = np.stack([np.log(np.clip(FO[:, cols], 1e-9, 1)), np.log(np.clip(PM["own"][:, cols], 1e-9, 1))], axis=2)
        for sn in sorted(set(sea)):
            tr, te = ok & (sea < sn), ok & (sea == sn)
            if tr.sum() < MIN_BLEND or not te.any():
                continue
            theta, se = clogit(X[tr], Y[tr])
            blendw[(tag, sn)] = (theta, se, int(tr.sum()))
            sc = X[te] @ theta
            sc -= sc.max(axis=1, keepdims=True)
            e = np.exp(sc)
            PB[te, cols] = e / e.sum(axis=1, keepdims=True)
    PM["blend"] = PB
    vers = vers + ("blend",)

    # evaluate
    ll = defaultdict(lambda: [0, 0.0, 0.0, 0.0])  # (ver, div, mkt) -> [n, model, pin close, pin open]
    close = {v: defaultdict(dc.Bets) for v in vers}
    opened = {v: defaultdict(dc.Bets) for v in vers}
    MK = ("home", "draw", "away", "under2.5", "over2.5")
    for i, k in enumerate(evalm):
        div, r = meta[k]
        hg, ag = r["fthg"], r["ftag"]
        late = r["season"] >= "1920"
        px = dc._prices(r)
        for v in vers:
            pm = PM[v][i]
            model = {mk: pm[j] for j, mk in enumerate(MK) if not np.isnan(pm[j])}
            for mkt, j in (("1x2", Y1[i]), ("ou25", 3 + Y2[i])):
                res = MK[j]
                if res in px and res in model and not np.isnan(FO[i, j]):
                    x = ll[(v, div, mkt)]
                    x[0] += 1
                    x[1] -= math.log(max(model[res], 1e-9))
                    x[2] -= math.log(px[res][2])
                    x[3] -= math.log(FO[i, j])
            for mk, (po, pc, fair) in px.items():
                if mk not in model:
                    continue
                won = dc._won(mk, hg, ag)
                for e in dc.EDGES:
                    if pc and model[mk] * pc >= 1 + e:
                        close[v][(div, mk, e)].add(pc - 1 if won else -1.0, 0.0, late)
                    if po and model[mk] * po >= 1 + e:
                        opened[v][(div, mk, e)].add(po - 1 if won else -1.0, po * fair - 1, late)
    return _report(n, sorted(set(sea)), ll, close, opened, cal, coefs, blendw)


def clogit(X, y, iters=30):
    """Conditional logit (Benter): X n x J x K, y chosen index. Returns (theta, standard errors)."""
    K = X.shape[2]
    theta = np.zeros(K)
    theta[0] = 1.0
    idx = np.arange(len(y))
    H = -np.eye(K)
    for _ in range(iters):
        sc = X @ theta
        sc -= sc.max(axis=1, keepdims=True)
        p = np.exp(sc)
        p /= p.sum(axis=1, keepdims=True)
        xbar = np.einsum("nj,njk->nk", p, X)
        grad = (X[idx, y] - xbar).sum(axis=0)
        H = -(np.einsum("nj,njk,njl->kl", p, X, X) - xbar.T @ xbar)
        step = np.linalg.solve(H - 1e-9 * np.eye(K), grad)
        theta = theta - step
        if np.max(np.abs(step)) < 1e-9:
            break
    se = np.sqrt(np.clip(np.diag(np.linalg.inv(-H + 1e-12 * np.eye(K))), 0, None))
    return theta, se


def _ll(ll, ver, mkt, divs=None):
    n = m = c = o = 0.0
    for (v, d, mk), x in ll.items():
        if v == ver and mk == mkt and (divs is None or d in divs):
            n, m, c, o = n + x[0], m + x[1], c + x[2], o + x[3]
    return (m - c) / n if n else float("nan"), (m - o) / n if n else float("nan"), int(n)


def _report(n_eval, seasons, ll, close, opened, cal, coefs, blendw) -> dict[str, str]:
    first, last = seasons[0], seasons[-1]
    s = [f"⚽ OWN MODEL · {n_eval} matches, 20{first[:2]}/{first[2:]}-20{last[:2]}/{last[2:]}, all out of sample",
         "goals-only = Dixon-Coles · own = goals+SOT+shots · own+op = own + opener as 1 input · "
         "blend = Pinnacle opener tilted towards own (Benter)",
         "", "BLEND WEIGHTS  p ∝ p_open^a × p_own^b  (fitted on earlier seasons; b>0 = our model adds to the opener)",
         *_weights(blendw),
         "", "LOG LOSS gap, all leagues (model minus Pinnacle; below 0 = model better):",
         "              1X2 vs close / vs open   ·  OU2.5 vs close / vs open"]
    for v in ("goals-only", "own", "own+op", "blend"):
        a, b = _ll(ll, v, "1x2"), _ll(ll, v, "ou25")
        s.append(f" {v:11} {a[0]:+.4f} / {a[1]:+.4f}  ·  {b[0]:+.4f} / {b[1]:+.4f}")
    s += ["", "Gap vs the OPEN by league, blend (below 0 = we beat the opener):"]
    rows = []
    for div in LEAGUES:
        g = _ll(ll, "blend", "ou25", {div})
        g1 = _ll(ll, "blend", "1x2", {div})
        if g[2]:
            rows.append((g[1], f" {LEAGUES[div]:15} OU {g[1]:+.4f} · 1X2 {g1[1]:+.4f} (n{g[2]})"))
    s += [t for _, t in sorted(rows)]

    s += ["", "BET AT THE OPEN, blend (CLV vs de-margined close, ★clv = CLV > 2.5 SE):"]
    for mk in dc.MARKETS:
        for e in (0.02, 0.05):
            s.append(f" {mk:9}{e:>3.0%}+ {dc._total(opened['blend'], mk, e).text(clv=True)}")
    s += ["", "BET AT THE OPEN, own (no prices used), value ≥5%:"]
    for mk in dc.MARKETS:
        s.append(f" {mk:9} {dc._total(opened['own'], mk, 0.05).text(clv=True)}")

    s += ["", "BEST AT THE OPEN by CLV (blend, league × market, 2%+, n≥100):"]
    cells = [(b.clv / b.n, dv, mk, b) for (dv, mk, e), b in opened["blend"].items() if e == 0.02 and b.n >= 100]
    for c, dv, mk, b in sorted(cells, key=lambda x: -x[0])[:12]:
        s.append(f" {LEAGUES[dv]:15} {mk:8} {b.text(clv=True)}")
    s += ["", "UNDER 2.5 at the open by league (blend, 2%+):"]
    for div in LEAGUES:
        b = opened["blend"].get((div, "under2.5", 0.02))
        if b and b.n:
            s.append(f" {LEAGUES[div]:15} {b.text(clv=True)}")

    s += ["", "BET AT THE CLOSE, blend, value ≥2%:"]
    for mk in dc.MARKETS:
        s.append(f" {mk:9} {dc._total(close['blend'], mk, 0.02).text()}")

    last_own = max((k for k in coefs if k[0] == "own"), default=None, key=lambda k: k[1])
    last_op = max((k for k in coefs if k[0] == "own+op"), default=None, key=lambda k: k[1])
    s += ["", "WHAT THE MODEL LEARNED (latest season's weights on log ratings):"]
    for k in (last_own, last_op):
        if k:
            s.append(f" {k[0]:7} " + " · ".join(f"{n} {b:+.2f}" for n, b in zip(NAMES[1:], coefs[k][1:])))
    summary = "\n".join(s) + "\n\nFull tables + calibration in /tmp/ownmodel.log"

    f = list(s)
    for v in ("blend", "own+op", "own", "goals-only"):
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
        for v in ("goals-only", "own", "own+op", "blend"):
            a, b = _ll(ll, v, "1x2", {div}), _ll(ll, v, "ou25", {div})
            parts.append(f"{v} {a[0]:+.3f}/{a[1]:+.3f} {b[0]:+.3f}/{b[1]:+.3f}")
        f.append(f" {LEAGUES[div]:15} " + " | ".join(parts))
    f += ["", "CALIBRATION own (predicted → actual; no odds for O/U 1.5, 3.5, BTTS):"]
    for mk in ("over1.5", "over2.5", "over3.5", "btts"):
        parts = [f"{c[1] / c[0]:.0%}→{c[2] / c[0]:.0%}" for b in range(10)
                 if (c := cal.get((mk, b))) and c[0] >= 200]
        f.append(f" {mk:8} " + " ".join(parts))
    f += ["", "BLEND WEIGHTS by season (a = opener, b = own model, ± SE, n = training matches):"]
    for (tag, sn), (th, se, nt) in sorted(blendw.items()):
        f.append(f" {tag:4} 20{sn[:2]}/{sn[2:]} a {th[0]:.2f}±{se[0]:.2f} b {th[1]:+.3f}±{se[1]:.3f} n{nt}")
    f += ["", "WEIGHTS by season:"]
    for (v, sea), b in sorted(coefs.items()):
        f.append(f" {v:7} 20{sea[:2]}/{sea[2:]} " + " ".join(f"{x:+.2f}" for x in b))
    return {"summary": summary, "full": "\n".join(f)}


def _weights(blendw) -> list[str]:
    out = []
    for tag, name in (("1x2", "1X2"), ("ou25", "OU2.5")):
        ks = sorted(k for k in blendw if k[0] == tag)
        if not ks:
            out.append(f" {name}: not enough matches")
            continue
        th, se, nt = blendw[ks[-1]]
        bs = [blendw[k][0][1] for k in ks]
        pos = sum(b > 0 for b in bs)
        verdict = ("ADDS INFO" if th[1] > 2.5 * se[1] else "no real info" if th[1] < 1.5 * se[1] else "weak sign")
        out.append(f" {name:5} latest a {th[0]:.2f} b {th[1]:+.3f}±{se[1]:.3f} (n{nt}) → {verdict}; "
                   f"b>0 in {pos}/{len(bs)} seasons")
    return out
