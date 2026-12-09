"""Replication + extension of Wheatcroft (2020) 'A profitable model for predicting the over/under market in
football' (GAP ratings) on football.sqlite.

Per league, every team has 4 ratings (home attack, home defence, away attack, away defence) updated after each
match from an 'attacking performance' input S: goals, shots, shots on target, corners, shots+corners or
SOT+corners. Update rule exactly as the paper (learning rate lam, home->away spill phi1, away->home phi2).
Promoted teams start with the average ratings of the teams that left the league.

P(over 2.5) = logistic(a + b1 * (Ha_home + Ad_away + Aa_away + Hd_home) + b2 * r), r = market's (de-margined
average opening) over probability. Walk-forward: each season, (lam, phi1, phi2) chosen from a grid by log loss
on all earlier seasons, logistic refitted on all earlier seasons (the paper refits every round - close enough).

Bets (paper's rule): level stakes on over or under whenever model prob > 1 / price. No bets in a team's first 6
or last 6 league games of the season. Tested at every price we have: best / average / Bet365 / Pinnacle, open
(~1 day before) and close. Plus Kelly stakes (scaled to average 1), a random-bet shuffle test (same number of
bets per season, picked at random - p = share of random runs that did as well), and CLV vs Pinnacle's close."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

from .devig import power
from .football import LEAGUES, connect

INPUTS = {"goals": (("fthg",), ("ftag",)), "shots": (("hs",), ("as_",)), "SOT": (("hst",), ("ast",)),
          "corners": (("hc",), ("ac",)), "shots+corners": (("hs", "hc"), ("as_", "ac")),
          "SOT+corners": (("hst", "hc"), ("ast", "ac")),
          # Understat xG (xgdl) - top 5 leagues from 2014/15 only; run with --top5 for a like-for-like comparison
          "xG": (("xgh",), ("xga",)), "npxG": (("npxgh",), ("npxga",)), "xG+corners": (("xgh", "hc"), ("xga", "ac"))}
GRID = [(lam, 0.5, p2) for lam in (0.2, 0.35, 0.5) for p2 in (0.55, 0.7, 0.85)]
SOURCES = [("best open", "mxo", "mxu"), ("avg open", "avo", "avu"), ("B365 open", "b365o", "b365u"),
           ("Pinnacle open", "po", "pu"), ("best close", "mxco", "mxcu"), ("B365 close", "b365co", "b365cu"),
           ("Pinnacle close", "pco", "pcu")]
SKIP = 6
MIN_FIT = 2000  # earlier matches needed before a season is predicted
SHUFFLES = 300
XG_COLS = ["xgh", "xga", "npxgh", "npxga"]
COLS = ["season", "date", "home", "away", "fthg", "ftag", "hs", "as_", "hst", "ast", "hc", "ac",
        "mxo", "mxu", "avo", "avu", "b365o", "b365u", "po", "pu", "mxco", "mxcu", "b365co", "b365cu", "pco", "pcu"]


def _ratings(rows, inp, lam, phi1, phi2, season_teams=None):
    """GAP feature per match (nan where the input is missing), walk-forward, for one league."""
    hk, ak = INPUTS[inp]
    R: dict[str, list] = {}  # team -> [Ha, Hd, Aa, Ad]
    out = np.full(len(rows), np.nan)
    season, prev_teams = None, set()
    for i, r in enumerate(rows):
        if r["season"] != season:
            teams = (season_teams or {}).get(r["season"]) or {x["home"] for x in rows if x["season"] == r["season"]}
            left = [R[t] for t in prev_teams - teams if t in R]
            vals = [v for v in (sum(r2[k] for k in hk) for r2 in rows[i:i + 200] if all(r2[k] is not None for k in hk))]
            base = float(np.mean(vals)) if vals else 1.0
            new = [list(map(float, np.mean(left, axis=0)))] if left else None
            for t in teams - set(R):
                R[t] = list(new[0]) if new else [base, base, base, base]
            for t in teams - prev_teams:
                if t in R and new and season is not None:
                    R[t] = list(new[0])
            season, prev_teams = r["season"], teams
        h, a = r["home"], r["away"]
        if any(r[k] is None for k in hk + ak):
            continue
        Sh, Sa = sum(r[k] for k in hk), sum(r[k] for k in ak)
        Hi, Aj = R[h], R[a]
        out[i] = Hi[0] + Aj[3] + Aj[2] + Hi[1]
        eh, ea = (Hi[0] + Aj[3]) / 2, (Aj[2] + Hi[1]) / 2
        dh, da = Sh - eh, Sa - ea
        Hi[0] = max(Hi[0] + lam * phi1 * dh, 0)
        Hi[2] = max(Hi[2] + lam * (1 - phi1) * dh, 0)
        Hi[1] = max(Hi[1] + lam * phi1 * da, 0)
        Hi[3] = max(Hi[3] + lam * (1 - phi1) * da, 0)
        Aj[2] = max(Aj[2] + lam * phi2 * da, 0)
        Aj[0] = max(Aj[0] + lam * (1 - phi2) * da, 0)
        Aj[3] = max(Aj[3] + lam * phi2 * dh, 0)
        Aj[1] = max(Aj[1] + lam * (1 - phi2) * dh, 0)
    return out


def logit_fit(X, y, iters=30):
    """Logistic regression by Newton/IRLS. X includes the constant column."""
    b = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(X @ b, -30, 30)))
        W = p * (1 - p)
        step = np.linalg.solve((X.T * W) @ X + 1e-8 * np.eye(X.shape[1]), X.T @ (y - p))
        b += step
        if np.max(np.abs(step)) < 1e-9:
            break
    return b


def _ll(X, y, b):
    p = np.clip(1 / (1 + np.exp(-np.clip(X @ b, -30, 30))), 1e-9, 1 - 1e-9)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def load(db, divs=None):
    from .xg import _ensure as _xg_tables
    _xg_tables(db)
    meta, feats = [], {inp: {g: [] for g in GRID} for inp in INPUTS}
    sel = ", ".join([f'f."{c}"' for c in COLS] + [f'x."{c}"' for c in XG_COLS])
    for div in LEAGUES:
        if divs and div not in divs:
            continue
        rows = [dict(zip(COLS + XG_COLS, r)) for r in db.execute(
            f"SELECT {sel} FROM fb f LEFT JOIN xg x ON x.div=f.div AND x.date=f.date AND x.home=f.home "
            "AND x.away=f.away WHERE f.div=? ORDER BY f.date, f.home", (div,))]
        if len(rows) < 300:
            continue
        # games played / season length per team -> first & last SKIP games are not bettable
        played, total = defaultdict(int), defaultdict(int)
        for r in rows:
            total[(r["season"], r["home"])] += 1
            total[(r["season"], r["away"])] += 1
        for r in rows:
            gh, ga = played[(r["season"], r["home"])], played[(r["season"], r["away"])]
            ok = (gh >= SKIP and ga >= SKIP and total[(r["season"], r["home"])] - gh > SKIP
                  and total[(r["season"], r["away"])] - ga > SKIP)
            played[(r["season"], r["home"])] += 1
            played[(r["season"], r["away"])] += 1
            m = {k: r[k] for k in COLS[12:]}  # prices only
            m.update(div=div, season=r["season"], over=int(r["fthg"] + r["ftag"] >= 3), ok=ok)
            ro, ru = r["avo"], r["avu"]
            m["r"] = power([ro, ru])[0] if ro and ru else None
            meta.append(m)
        st = defaultdict(set)
        for r in rows:
            st[r["season"]].add(r["home"])
        for inp in INPUTS:
            for g in GRID:
                feats[inp][g].append(_ratings(rows, inp, *g, season_teams=st))
    for inp in INPUTS:
        for g in GRID:
            feats[inp][g] = np.concatenate(feats[inp][g]) if feats[inp][g] else np.array([])
    return meta, feats


def predict(meta, feats):
    """Walk-forward P(over) per input. Returns {input: (probs array, chosen params by season)}."""
    seasons = np.array([m["season"] for m in meta])
    y = np.array([m["over"] for m in meta], dtype=float)
    r = np.array([m["r"] if m["r"] is not None else np.nan for m in meta])
    out = {}
    for inp in INPUTS:
        p = np.full(len(meta), np.nan)
        chosen = {}
        for s in sorted(set(seasons)):
            tr_base = (seasons < s) & ~np.isnan(r)
            te_base = (seasons == s) & ~np.isnan(r)
            best = None
            for g in GRID:
                x = feats[inp][g]
                tr = tr_base & ~np.isnan(x)
                if tr.sum() < MIN_FIT:
                    continue
                X = np.column_stack([np.ones(tr.sum()), x[tr], r[tr]])
                b = logit_fit(X, y[tr])
                ll = _ll(X, y[tr], b)
                if best is None or ll < best[0]:
                    best = (ll, g, b)
            if best is None:
                continue
            _, g, b = best
            chosen[s] = g
            x = feats[inp][g]
            te = te_base & ~np.isnan(x)
            p[te] = 1 / (1 + np.exp(-np.clip(np.column_stack([np.ones(te.sum()), x[te], r[te]]) @ b, -30, 30)))
        out[inp] = (p, chosen)
    return out


class Book:
    """Level-stakes + Kelly results for one input x price source, with per-season profit for the shuffle test."""

    def __init__(self):
        self.pl, self.k_pl, self.k_st, self.clv = [], [], [], []
        self.late = []
        self.by_season = defaultdict(lambda: [0, 0.0])

    def add(self, season, pl, kelly, clv):
        self.pl.append(pl)
        self.k_pl.append(kelly * pl)
        self.k_st.append(kelly)
        self.clv.append(clv)
        self.late.append(season >= "1920")
        b = self.by_season[season]
        b[0] += 1
        b[1] += pl

    def text(self, p_shuffle=None):
        n = len(self.pl)
        if not n:
            return "-"
        pl = np.array(self.pl)
        roi, se = pl.mean(), pl.std() / math.sqrt(n)
        late = np.array(self.late)
        p1 = f"{pl[~late].mean():+.1%}" if (~late).sum() >= 50 else "-"
        p2 = f"{pl[late].mean():+.1%}" if late.sum() >= 50 else "-"
        kelly = sum(self.k_pl) / sum(self.k_st) if sum(self.k_st) else 0
        c = [x for x in self.clv if x is not None]
        cl = f" CLV {np.mean(c):+.1%}" if len(c) >= 50 else ""
        ps = f" p={p_shuffle:.3f}" if p_shuffle is not None else ""
        star = " ★" if n >= 200 and roi > 2.5 * se else ""
        return f"n{n} ROI {roi:+.2%}±{se:.1%} [{p1}|{p2}] Kelly {kelly:+.1%}{cl}{ps}{star}"


def run(path: str, seed: int = 7, top5: bool = False) -> dict[str, str]:
    from .xg import US
    db = connect(path)
    meta, feats = load(db, set(US.values()) if top5 else None)
    if not meta:
        return {"summary": "gapmodel: no data - run fbdl first.", "full": "No data."}
    preds = predict(meta, feats)
    del feats
    rng = np.random.default_rng(seed)
    books = {(inp, src): Book() for inp in INPUTS for src, _, _ in SOURCES}
    league_books = defaultdict(Book)
    pools = defaultdict(lambda: defaultdict(list))  # src -> season -> profit of every eligible (match, side)
    pooled = False
    for inp in INPUTS:
        p = preds[inp][0]
        for i, m in enumerate(meta):
            if not m["ok"] or np.isnan(p[i]):
                continue
            fair = power([m["pco"], m["pcu"]]) if m["pco"] and m["pcu"] else None
            for src, ko, ku in SOURCES:
                for side, key, prob, won, fi in (("over", ko, p[i], m["over"] == 1, 0),
                                                 ("under", ku, 1 - p[i], m["over"] == 0, 1)):
                    price = m[key]
                    if not price or price <= 1:
                        continue
                    pl = price - 1 if won else -1.0
                    if not pooled:
                        pools[src][m["season"]].append(pl)
                    if prob * price > 1:
                        kelly = (prob * price - 1) / (price - 1)
                        clv = price * fair[fi] - 1 if fair else None
                        books[(inp, src)].add(m["season"], pl, kelly, clv)
                        if src in ("best open", "B365 open", "Pinnacle open"):
                            league_books[(inp, src, m["div"])].add(m["season"], pl, kelly, clv)
        pooled = True
    pvals = {}
    for key, b in books.items():
        if not b.pl:
            continue
        actual = sum(b.pl)
        sims = np.zeros(SHUFFLES)
        for s, (n, _) in b.by_season.items():
            pool = np.asarray(pools[key[1]][s], dtype=np.float32)
            if len(pool) and n:
                idx = rng.integers(0, len(pool), size=(SHUFFLES, min(n, len(pool))))
                sims += pool[idx].sum(axis=1)
        pvals[key] = float(np.mean(sims >= actual))
    rep = _report(meta, preds, books, league_books, pvals)
    if top5:
        rep = {k: "TOP 5 LEAGUES ONLY (where xG exists)\n" + v for k, v in rep.items()}
    return rep


def _report(meta, preds, books, league_books, pvals) -> dict[str, str]:
    seasons = sorted({m["season"] for m in meta})
    nl = len({m["div"] for m in meta})
    s = [f"📄 GAP RATINGS (Wheatcroft 2020) on our data · {len(meta)} matches, {nl} leagues, "
         f"tested 20{seasons[1][:2]}/{seasons[1][2:]}+ walk-forward",
         "Paper's rule: bet O/U 2.5 whenever model prob > 1/price, level stakes, skip each team's first & last 6.",
         "[12-19|19+] = ROI by period · p = share of 300 random-bet runs doing as well (low = not luck) · "
         "CLV vs Pinnacle close (2019+) · ★ ROI > 2.5 SE", ""]
    for inp in INPUTS:
        s.append(f"{inp.upper()}")
        for src, _, _ in SOURCES:
            b = books[(inp, src)]
            s.append(f" {src:14} {b.text(pvals.get((inp, src)))}")
    best = max(INPUTS, key=lambda i: np.mean(books[(i, 'Pinnacle open')].pl) if books[(i, 'Pinnacle open')].pl else -9)
    s += ["", f"BY LEAGUE · {best} (best input at Pinnacle open) · Pinnacle open / B365 open / best open:"]
    for div, name in LEAGUES.items():
        parts = []
        for src in ("Pinnacle open", "B365 open", "best open"):
            b = league_books.get((best, src, div))
            parts.append(f"{np.mean(b.pl):+.1%} n{len(b.pl)}" if b and len(b.pl) >= 30 else "-")
        if any(x != "-" for x in parts):
            s.append(f" {name:15} " + " / ".join(parts))
    summary = "\n".join(s)
    f = list(s) + ["", "BY SEASON (ROI · n) per input at best open / Pinnacle open:"]
    for inp in INPUTS:
        f.append(inp)
        for sea in seasons:
            parts = []
            for src in ("best open", "Pinnacle open"):
                v = books[(inp, src)].by_season.get(sea)
                parts.append(f"{v[1] / v[0]:+.1%} n{v[0]}" if v and v[0] else "-")
            f.append(f"  20{sea[:2]}/{sea[2:]} " + " / ".join(parts))
    f += ["", "CHOSEN (lam, phi1, phi2) by season:"]
    for inp in INPUTS:
        f.append(f" {inp:13} " + " ".join(f"{k}:{v[0]}/{v[2]}" for k, v in sorted(preds[inp][1].items())))
    return {"summary": summary + "\n\nBy season + chosen parameters in /tmp/gapmodel.log", "full": "\n".join(f)}
