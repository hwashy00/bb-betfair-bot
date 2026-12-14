"""Cricket T20 own odds vs Betfair match odds (cricket.sqlite: Cricsheet cm/cp + Betfair cbf/cbf_link).

One pass through every T20 / T20I match in date order. Before each match we describe both teams using ONLY earlier
matches, then update:
  players  - batting strike rate + average, bowling economy + balls per wicket; decayed per appearance and pulled
             towards the league average (so a newcomer starts average). Team = top 7 batters / top 5 bowlers of the XI.
  team Elo - per gender; picks up whatever the player numbers miss.
  venue    - home side (the team that plays there most) and how often chasing sides win there.
Two versions of each match:
  EARLY - each team's PREVIOUS XI, no toss (what's known hours before; compared with the 24h / 3h prices)
  PRE   - the actual XI + who bats first (known at the toss; compared with the last price before the off)
A logistic model is fitted on matches before the exam start, then a blend (model + Betfair price) is fitted on the
priced training matches. Value bets on the exam: back when Betfair's price is X% bigger than our price,
2% commission, prices above 21 ignored."""
from __future__ import annotations

import math
import sqlite3
from collections import defaultdict

import numpy as np

DEC = 0.96          # weight kept per appearance
K_SR, K_AVG, K_EC, K_BSR = 60.0, 3.0, 60.0, 3.0
COMM = 0.02
MAXP = 21.0
BANDS = np.array([1.5, 2.0, 3.0, 5.0, 10.0])
FEATS = ["elo", "bat_sr", "bat_avg", "econ", "bowl_sr", "exp", "unknown", "home"]
TOSS_FEATS = ["bats_first", "bf_x_venue"]


class State:
    def __init__(self):
        self.p = defaultdict(lambda: np.zeros(6))  # R, B, O, BB, BR, BW (decayed)
        self.lg = defaultdict(lambda: np.zeros(6) + 1e-9)  # per gender totals
        self.elo = defaultdict(lambda: 1500.0)
        self.last_xi: dict = {}
        self.venue_team = defaultdict(int)
        self.venue_chase = defaultdict(lambda: [0, 0])  # chasing wins, games
        self.par_v = defaultdict(lambda: [0.0, 0])  # (venue, comp, gender) -> first-innings runs, games
        self.par_c = defaultdict(lambda: [0.0, 0])  # (comp, gender)

    def par(self, venue, comp, g):
        cs, cn = self.par_c[(comp, g)]
        cm = cs / cn if cn >= 10 else 160.0
        vs, vn = self.par_v[(venue, comp, g)]
        return (vs + 8 * cm) / (vn + 8)

    def add_par(self, venue, comp, g, r1):
        for k, d in (((venue, comp, g), self.par_v), ((comp, g), self.par_c)):
            d[k][0] += r1
            d[k][1] += 1

    def chase_feats(self, g, venue, comp, chaser, defender, xc, xd, target, w1):
        """Innings break, chaser's view: target vs par, chasing batters vs defending bowlers, Elo, ground."""
        tc, td = self.team(g, xc), self.team(g, xd)
        par = self.par(venue, comp, g)
        return [(target - 1 - par) / 20, w1, (tc[0] - 1.3) * 10 + (td[2] - 1.3) * 10,
                (tc[1] - 25) / 10 - (td[3] - 20) / 10, (self.elo[(g, chaser)] - self.elo[(g, defender)]) / 400,
                self.chase_adv(venue) * 10, self.home(venue, chaser, defender), tc[4] - td[4]]

    def means(self, g):
        R, B, O, BB, BR, BW = self.lg[g]
        return R / B, R / max(O, 1e-9), BR / BB, BB / max(BW, 1e-9)

    def team(self, g, xi):
        mu_sr, mu_avg, mu_ec, mu_bsr = self.means(g)
        rows = [self.p[pid] for pid in xi] or [np.zeros(6)]
        bat = sorted(rows, key=lambda r: -r[1])[:7]
        bowl = sorted(rows, key=lambda r: -r[3])[:5]
        sr = np.mean([(r[0] + K_SR * mu_sr) / (r[1] + K_SR) for r in bat])
        avg = np.mean([(r[0] + K_AVG * mu_avg) / (r[2] + K_AVG) for r in bat])
        ec = np.mean([(r[4] + K_EC * mu_ec) / (r[3] + K_EC) for r in bowl])
        bsr = np.mean([(r[3] + K_BSR * mu_bsr) / (r[5] + K_BSR) for r in bowl])
        exp = math.log1p(sum(r[1] for r in bat)) + math.log1p(sum(r[3] for r in bowl))
        unk = np.mean([r[1] + r[3] < 30 for r in rows])
        return sr, avg, ec, bsr, exp, unk

    def home(self, venue, a, b):
        ca, cb = self.venue_team[(venue, a)], self.venue_team[(venue, b)]
        return (ca >= 3 and ca > 2 * cb) - (cb >= 3 and cb > 2 * ca)

    def feats(self, g, venue, a, b, xa, xb):
        ta, tb = self.team(g, xa), self.team(g, xb)
        return [(self.elo[(g, a)] - self.elo[(g, b)]) / 400, (ta[0] - tb[0]) * 10, (ta[1] - tb[1]) / 10,
                (tb[2] - ta[2]) * 10, (tb[3] - ta[3]) / 10, ta[4] - tb[4], ta[5] - tb[5], self.home(venue, a, b)]

    def chase_adv(self, venue):
        w, n = self.venue_chase[venue]
        return (w + 10 * 0.5) / (n + 10) - 0.5

    def update(self, g, venue, a, b, winner, chaser, players):
        for pid, st in players:
            self.p[pid] = self.p[pid] * DEC + st
            self.lg[g] = self.lg[g] * 0.9995 + st
        if winner in (a, b):
            ea = 1 / (1 + 10 ** ((self.elo[(g, b)] - self.elo[(g, a)]) / 400))
            s = 1.0 if winner == a else 0.0
            self.elo[(g, a)] += 24 * (s - ea)
            self.elo[(g, b)] -= 24 * (s - ea)
            if chaser:
                self.venue_chase[venue][0] += winner == chaser
                self.venue_chase[venue][1] += 1
        self.venue_team[(venue, a)] += 1
        self.venue_team[(venue, b)] += 1


def build(db) -> list[dict]:
    """Feature rows for every T20 / T20I match with a winner (team1's view; y = team1 won)."""
    pl = defaultdict(list)
    for mid, team, pid, br, bb, bo, wb, wr, ww in db.execute(
            "SELECT cp.match_id, team, pid, bat_r, bat_b, bat_out, bowl_b, bowl_r, bowl_w FROM cp "
            "JOIN cm ON cm.match_id=cp.match_id WHERE cm.mtype IN ('T20','IT20')"):
        pl[mid].append((team, pid, np.array([br, bb, bo, wb, wr, ww], float)))
    st = State()
    out = []
    for (mid, day, comp, g, mt, a, b, venue, tw, td, win, res, bat1, r1, w1, target, method) in db.execute(
            "SELECT match_id, day, comp, gender, mtype, team1, team2, venue, toss_win, toss_dec, winner, result, bat1,"
            " r1, w1, target, method FROM cm WHERE mtype IN ('T20','IT20') ORDER BY day, match_id").fetchall():
        rows = pl.get(mid, [])
        xa = [pid for t, pid, _ in rows if t == a]
        xb = [pid for t, pid, _ in rows if t == b]
        if bat1 is None and tw in (a, b) and td in ("bat", "field"):
            bat1 = tw if td == "bat" else (b if tw == a else a)
        chaser = (b if bat1 == a else a) if bat1 in (a, b) else None
        if len(xa) >= 11 and len(xb) >= 11 and win in (a, b) and res != "tie":
            r = {"mid": mid, "day": day, "comp": comp if mt == "T20" else "T20I", "g": g, "y": int(win == a)}
            r["pre"] = st.feats(g, venue, a, b, xa, xb)
            bf = 0 if bat1 not in (a, b) else (1 if bat1 == a else -1)
            r["toss"] = [bf, bf * st.chase_adv(venue) * -10]  # + = team1 batting first at a defending ground
            la, lb = st.last_xi.get((g, a)), st.last_xi.get((g, b))
            r["early"] = st.feats(g, venue, a, b, la, lb) if la and lb else None
            clean = chaser and not method and r1 is not None and target == r1 + 1
            if clean:
                xc, xd = (xa, xb) if chaser == a else (xb, xa)
                r["chaser"] = 0 if chaser == a else 1
                r["chase"] = st.chase_feats(g, venue, comp, chaser, b if chaser == a else a, xc, xd, target, w1)
                r["b1_target"] = target
            out.append(r)
        if r1 is not None and not method and bat1 in (a, b):
            st.add_par(venue, comp, g, r1)
        st.update(g, venue, a, b, win, chaser, [(pid, s) for _, pid, s in rows])
        if len(xa) >= 11:
            st.last_xi[(g, a)] = xa
        if len(xb) >= 11:
            st.last_xi[(g, b)] = xb
    return out


def fit_logit(X, y, l2=1.0, iters=30):
    X = np.column_stack([np.ones(len(X)), X])
    w = np.zeros(X.shape[1])
    reg = np.eye(len(w)) * l2
    reg[0, 0] = 0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        grad = X.T @ (p - y) + reg @ w
        hess = (X * (p * (1 - p))[:, None]).T @ X + reg
        step = np.linalg.solve(hess, grad)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w


def predict(w, X):
    return 1 / (1 + np.exp(-(np.column_stack([np.ones(len(X)), X]) @ w)))


def _ll(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def prices(db) -> dict:
    """match_id -> {when: (price team1, price team2)} from linked Betfair markets where Betfair's winner agrees."""
    out = {}
    for mid, flip, d1, d2, e1, e2, p1, p2 in db.execute(
            "SELECT l.match_id, l.flip, d1, d2, e1, e2, pre1, pre2 FROM cbf_link l JOIN cbf ON cbf.market_id=l.market_id"
            " WHERE l.ok=1 AND cbf.nrun=2"):
        pr = {"24h": (d1, d2), "3h": (e1, e2), "pre": (p1, p2)}
        out[mid] = {k: (v[::-1] if flip else v) for k, v in pr.items()}
    return out


def run(db, exam_from: str = "2023-01-01") -> str:
    rows = build(db)
    px = prices(db)
    out = [f"CRICKET T20 own odds vs Betfair · train before {exam_from}, exam from {exam_from}",
           f"matches with features: {len(rows)} · with a linked Betfair price: {sum(r['mid'] in px for r in rows)}"]
    for when, kind in (("24h", "early"), ("3h", "early"), ("pre", "pre")):
        use = [r for r in rows if r[kind] is not None]
        X = np.array([r[kind] + (r["toss"] if kind == "pre" else []) for r in use], float)
        y = np.array([r["y"] for r in use], float)
        tr = np.array([r["day"] < exam_from for r in use])
        mu, sd = X[tr].mean(0), X[tr].std(0) + 1e-9
        Z = (X - mu) / sd
        w = fit_logit(Z[tr], y[tr])
        pm = predict(w, Z)
        names = FEATS + (TOSS_FEATS if kind == "pre" else [])
        # Betfair price for team1 / team2 at this time, de-vigged
        p1 = np.array([(px.get(r["mid"], {}).get(when) or (None, None))[0] or np.nan for r in use], float)
        p2 = np.array([(px.get(r["mid"], {}).get(when) or (None, None))[1] or np.nan for r in use], float)
        has = np.isfinite(p1) & np.isfinite(p2) & (p1 > 1) & (p2 > 1)
        q = np.where(has, (1 / p1) / (1 / p1 + 1 / p2), np.nan)
        btr, bex = has & tr, has & ~tr
        out += ["", f"=== {when.upper()} price · {'previous XI, no toss' if kind == 'early' else 'actual XI + toss'}"
                f" · train {int(tr.sum())} matches ({int(btr.sum())} priced) · exam priced {int(bex.sum())}",
                "weights (per 1 sd, + = helps team): " + " ".join(f"{n} {v:+.2f}" for n, v in zip(names, w[1:]))]
        if btr.sum() < 100 or bex.sum() < 50:
            out.append("  too few priced matches for this test")
            continue
        wb = fit_logit(np.column_stack([_logit(q[btr]), _logit(pm[btr])]), y[btr], l2=0.1)
        pb = np.full(len(use), np.nan)
        pb[has] = predict(wb, np.column_stack([_logit(q[has]), _logit(pm[has])]))
        out.append(f"log loss on exam (lower = better): Betfair {_ll(q[bex], y[bex]):.4f} · our model "
                   f"{_ll(pm[bex], y[bex]):.4f} · blend {_ll(pb[bex], y[bex]):.4f} · blend weight on our model "
                   f"{wb[2]:.2f} (0 = adds nothing)")
        # both sides of every priced match as separate selections
        S = [(i, 0) for i in np.where(has)[0]] + [(i, 1) for i in np.where(has)[0]]
        sel = {
            "price": np.array([p1[i] if s == 0 else p2[i] for i, s in S]),
            "won": np.array([y[i] if s == 0 else 1 - y[i] for i, s in S]),
            "q": np.array([q[i] if s == 0 else 1 - q[i] for i, s in S]),
            "model": np.array([pm[i] if s == 0 else 1 - pm[i] for i, s in S]),
            "blend": np.array([pb[i] if s == 0 else 1 - pb[i] for i, s in S]),
            "exam": np.array([not tr[i] for i, _ in S]),
            "year": np.array([use[i]["day"][:4] for i, _ in S]),
            "comp": np.array([f"{use[i]['comp']}{' (W)' if use[i]['g'] == 'female' else ''}" for i, _ in S]),
        }
        out += report(sel)
    return "\n".join(out)


def _line(sel, pick, base):
    pr, won, q = sel["price"], sel["won"], sel["q"]
    n = int(pick.sum())
    if not n:
        return "n0"
    ret = np.where(won[pick] > 0, (pr[pick] - 1) * (1 - COMM), -1.0)
    bands = np.searchsorted(BANDS, pr, side="right")
    adj = 0.0
    for bnd in np.unique(bands[pick]):
        m = base & (bands == bnd)
        rate = won[m].sum() / max((1 / pr[m]).sum(), 1e-9) if m.sum() else 1.0
        adj += (1 / pr[pick & (bands == bnd)]).sum() * rate
    z = (won[pick].sum() - q[pick].sum()) / math.sqrt(max((q[pick] * (1 - q[pick])).sum(), 1e-9))
    return (f"n{n:<5} won {int(won[pick].sum()):<4} ROI {ret.mean():+.1%} · A/E {won[pick].sum() / (1 / pr[pick]).sum():.2f}"
            f" · vs same price {won[pick].sum() / max(adj, 1e-9):.2f} · z {z:+.1f}")


def report(sel) -> list[str]:
    ex = sel["exam"] & (sel["price"] <= MAXP)
    out = ["BASELINE back every side: " + _line(sel, ex, ex)]
    for lab in ("blend", "model"):
        out.append(f"{'OUR ODDS (blend)' if lab == 'blend' else 'model only (no market)'} - back when Betfair is X% bigger:")
        for gap in (0.0, 0.05, 0.10, 0.20):
            pick = ex & (sel[lab] * sel["price"] >= 1 + gap)
            out.append(f"  {gap:>4.0%}+ " + _line(sel, pick, ex))
    pick = ex & (sel["blend"] * sel["price"] >= 1.10)
    out.append("blend 10%+ by year:")
    for yr in sorted(set(sel["year"][ex])):
        out.append(f"  {yr} " + _line(sel, pick & (sel["year"] == yr), ex))
    out.append("blend 10%+ by competition (10+ bets):")
    comps = defaultdict(int)
    for c in sel["comp"][pick]:
        comps[c] += 1
    for c, k in sorted(comps.items(), key=lambda x: -x[1]):
        if k >= 10:
            out.append(f"  {c[:34]:34} " + _line(sel, pick & (sel["comp"] == c), ex))
    return out


def connect(path: str) -> sqlite3.Connection:
    from . import bfcricket, cricsheet
    db = cricsheet.connect(path)
    bfcricket.ensure(db)
    return db


# ---------------------------------------------------------------- innings break (in-play)
MIN_PER_BALL = 4.1 / 6   # rough T20 over rate, minutes per legal ball
CHASE_FEATS = ["target_vs_par", "wkts_1st_inns", "chase_bat_vs_bowl_sr", "chase_bat_vs_bowl_avg", "elo",
               "ground_chase", "home", "exp", "pp_share", "death_share", "wkts_at_10"]


def break_price(ip: list, b1: int, k: int):
    got = break_at(ip, b1, k)
    return got[1] if got else None


def break_at(ip: list, b1: int, k: int):
    """Betfair LTP for runner k during the innings break, or None.
    The break is found as a flat stretch (5+ minutes, prices within 4%) near where the first innings should end
    (balls in the 1st innings x over rate). Minutes with no trade carry the last price forward (max 3 minutes)."""
    if not ip or not b1:
        return None
    est = b1 * MIN_PER_BALL
    lo, hi = int(est - 15), int(est + 30)
    series, last, gap = {}, None, 0
    pts = {m: (v[k] if k < len(v) else None) for m, *v in ip}
    for m in range(0, hi + 1):
        p = pts.get(m)
        if p is not None:
            last, gap = p, 0
        else:
            gap += 1
            if gap > 3:
                last = None
        if m >= lo and last is not None:
            series[m] = last
    best = None
    m = lo
    while m <= hi:
        if m not in series:
            m += 1
            continue
        run = [series[m]]
        e = m + 1
        while e in series and max(run + [series[e]]) <= 1.04 * min(run + [series[e]]):
            run.append(series[e])
            e += 1
        if len(run) >= 5:
            mid = (m + e - 1) / 2
            if best is None or abs(mid - (est + 7)) < abs(best[0] - (est + 7)):
                best = (mid, float(np.median(run)))
            m = e
        else:
            m += 1
    return best


def run_break(db, exam_from: str = "2023-01-01") -> str:
    rows = [r for r in build(db) if r.get("chase") is not None]
    b1 = dict(db.execute("SELECT match_id, b1 FROM cm"))
    ipd = {}
    for mid, flip, ip in db.execute(
            "SELECT l.match_id, l.flip, cbf.ip FROM cbf_link l JOIN cbf ON cbf.market_id=l.market_id"
            " WHERE l.ok=1 AND cbf.nrun=2 AND cbf.ip IS NOT NULL"):
        ipd[mid] = (flip, __import__("json").loads(ip))
    # 1st-innings shape from the over-by-over scores (what the market saw happen): powerplay share of the total,
    # last-5-overs share, wickets down after 10 overs. Missing -> train average.
    sh = defaultdict(dict)
    for mid, ovr, runs, wk in db.execute("SELECT match_id, ovr, runs, wkts FROM co WHERE inn=1 AND ovr IN (6,10,15)"):
        sh[mid][ovr] = (runs, wk)
    tot = dict(db.execute("SELECT match_id, r1 FROM cm"))

    def shape(mid):
        s_, r1 = sh.get(mid, {}), tot.get(mid) or 0
        if r1 <= 0 or 6 not in s_ or 15 not in s_ or 10 not in s_:
            return [np.nan] * 3
        return [s_[6][0] / r1, (r1 - s_[15][0]) / r1, s_[10][1]]
    X = np.array([r["chase"] + shape(r["mid"]) for r in rows], float)
    trm = np.array([r["day"] < exam_from for r in rows])
    for j in range(X.shape[1]):
        bad = ~np.isfinite(X[:, j])
        if bad.any():
            X[bad, j] = np.nanmean(X[trm, j]) if np.isfinite(X[trm, j]).any() else 0.0
    y = np.array([r["y"] if r["chaser"] == 0 else 1 - r["y"] for r in rows], float)  # chaser won
    tr = np.array([r["day"] < exam_from for r in rows])
    pc, pd_, found, tried = [], [], 0, 0
    for r in rows:
        c = d = np.nan
        if r["mid"] in ipd:
            tried += 1
            flip, ip = ipd[r["mid"]]
            kc = r["chaser"] ^ flip   # Betfair runner index of the chasing team
            c, d = break_price(ip, b1.get(r["mid"]), kc), break_price(ip, b1.get(r["mid"]), 1 - kc)
            c, d = (np.nan if c is None else c), (np.nan if d is None else d)
            found += np.isfinite(c) and np.isfinite(d)
        pc.append(c)
        pd_.append(d)
    pc, pd_ = np.array(pc), np.array(pd_)
    has = np.isfinite(pc) & np.isfinite(pd_) & (pc > 1) & (pd_ > 1)
    q = np.where(has, (1 / pc) / (1 / pc + 1 / np.where(has, pd_, 2)), np.nan)
    mu, sd = X[tr].mean(0), X[tr].std(0) + 1e-9
    Z = (X - mu) / sd
    w = fit_logit(Z[tr], y[tr])
    pm = predict(w, Z)
    btr, bex = has & tr, has & ~tr
    out = ["", f"=== INNINGS BREAK (chase price) · train before {exam_from} · clean matches {len(rows)} "
           f"(no D/L, target = 1st innings + 1) · with in-play prices {tried} · break found {found}",
           "weights (per 1 sd, + = helps the chaser): " + " ".join(f"{n} {v:+.2f}" for n, v in zip(CHASE_FEATS, w[1:])),
           f"chasers win {y[tr].mean():.1%} (train) / {y[~tr].mean():.1%} (exam)"]
    if bex.sum() < 50 or btr.sum() < 100:
        out.append(f"  too few matches with a break price (train {int(btr.sum())}, exam {int(bex.sum())})")
        return "\n".join(out)
    # sanity: is the break price really the break? the market should rank chases by target vs par
    corr = np.corrcoef(_logit(q[has]), X[has, 0])[0, 1]
    out.append(f"check: Betfair chase chance vs (target - par) correlation {corr:+.2f} (should be clearly negative)"
               f" · Betfair chase chance avg {np.nanmean(q[bex]):.1%} vs chasers won {y[bex].mean():.1%} (exam)")
    wb = fit_logit(np.column_stack([_logit(q[btr]), _logit(pm[btr])]), y[btr], l2=0.1)
    pb = np.full(len(rows), np.nan)
    pb[has] = predict(wb, np.column_stack([_logit(q[has]), _logit(pm[has])]))
    out.append(f"log loss on exam (n{int(bex.sum())}, lower = better): Betfair {_ll(q[bex], y[bex]):.4f} · our model "
               f"{_ll(pm[bex], y[bex]):.4f} · blend {_ll(pb[bex], y[bex]):.4f} · blend weights market {wb[1]:.2f}"
               f" / ours {wb[2]:.2f} (market 1, ours 0 = we add nothing)")
    idx = np.where(has)[0]
    S = [(i, 0) for i in idx] + [(i, 1) for i in idx]   # 0 = back the chaser, 1 = back the defender
    sel = {
        "price": np.array([pc[i] if s == 0 else pd_[i] for i, s in S]),
        "won": np.array([y[i] if s == 0 else 1 - y[i] for i, s in S]),
        "q": np.array([q[i] if s == 0 else 1 - q[i] for i, s in S]),
        "model": np.array([pm[i] if s == 0 else 1 - pm[i] for i, s in S]),
        "blend": np.array([pb[i] if s == 0 else 1 - pb[i] for i, s in S]),
        "exam": np.array([not tr[i] for i, _ in S]),
        "year": np.array([rows[i]["day"][:4] for i, _ in S]),
        "comp": np.array([f"{rows[i]['comp']}{' (W)' if rows[i]['g'] == 'female' else ''}" for i, _ in S]),
        "side": np.array([s for _, s in S]),
    }
    out += report(sel)
    ex = sel["exam"] & (sel["price"] <= MAXP)
    out.append("side check (blend 10%+): " + " | ".join(
        f"{lab} " + _line(sel, ex & (sel["side"] == s) & (sel["blend"] * sel["price"] >= 1.10), ex)
        for s, lab in ((0, "back chaser"), (1, "back defender"))))
    pick10 = ex & (sel["blend"] * sel["price"] >= 1.10)
    out.append("is it just 'back the outsider'? price band at the break: ALL sides | blend 10%+ bets")
    for lo, hi in ((1.0, 1.5), (1.5, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, MAXP)):
        band = (sel["price"] > lo) & (sel["price"] <= hi)
        out.append(f"  {lo:>4}-{hi:<4} " + _line(sel, ex & band, ex) + " | " + _line(sel, pick10 & band, ex))
    out.append("market alone by side (all exam): " + " | ".join(
        f"{lab} " + _line(sel, ex & (sel["side"] == s), ex) for s, lab in ((0, "chaser"), (1, "defender"))))
    return "\n".join(out)


def run_sides(db) -> str:
    """Mate's angle: always back the team batting 2nd. Uses the last price before the off (the toss is known
    by then, so the price already knows who chases) - every linked T20 / T20I with a normal result."""
    rows = db.execute(
        "SELECT cm.day, cm.comp, cm.mtype, cm.gender, cm.team1, cm.team2, cm.bat1, cm.winner, l.flip, c.pre1, c.pre2"
        " FROM cbf_link l JOIN cbf c ON c.market_id=l.market_id JOIN cm ON cm.match_id=l.match_id"
        " WHERE l.ok=1 AND c.nrun=2 AND cm.mtype IN ('T20','IT20') AND cm.bat1 IS NOT NULL AND cm.result='win'"
        " AND cm.method IS NULL").fetchall()
    S = []
    for day, comp, mt, g, a, b, bat1, win, flip, p1, p2 in rows:
        pa, pb = (p2, p1) if flip else (p1, p2)
        if not pa or not pb or pa <= 1 or pb <= 1:
            continue
        chaser = b if bat1 == a else a
        for team, price, other in ((a, pa, pb), (b, pb, pa)):
            q = (1 / price) / (1 / price + 1 / other)
            name = comp if mt == "T20" else "T20I"
            S.append((team == chaser, price, int(win == team), q, day[:4], name + (" (W)" if g == "female" else "")))
    if not S:
        return "no linked matches with pre-off prices"
    side = np.array([s[0] for s in S])
    sel = {"price": np.array([s[1] for s in S], float), "won": np.array([s[2] for s in S], float),
           "q": np.array([s[3] for s in S]), "year": np.array([s[4] for s in S]), "comp": np.array([s[5] for s in S])}
    ok = sel["price"] <= MAXP
    out = [f"BACK THE TEAM BATTING 2ND at the last price before the off ({int(side.sum())} matches, 2% commission)",
           "  batting 2nd: " + _line(sel, ok & side, ok),
           "  batting 1st: " + _line(sel, ok & ~side, ok),
           f"  chasers actually won {sel['won'][side].mean():.1%} · Betfair gave them {sel['q'][side].mean():.1%}",
           "batting 2nd by year:"]
    out += [f"  {y} " + _line(sel, ok & side & (sel["year"] == y), ok) for y in sorted(set(sel["year"]))]
    out.append("batting 2nd by competition (40+ matches):")
    comps = defaultdict(int)
    for c in sel["comp"][side]:
        comps[c] += 1
    out += [f"  {c[:34]:34} " + _line(sel, ok & side & (sel["comp"] == c), ok)
            for c, k in sorted(comps.items(), key=lambda x: -x[1]) if k >= 40]
    for lo, hi, lab in ((1.0, 1.8, "chaser odds-on"), (1.8, 2.3, "chaser near evens"), (2.3, MAXP, "chaser odds-against")):
        out.append(f"  {lab:20} " + _line(sel, ok & side & (sel["price"] > lo) & (sel["price"] <= hi), ok))
    return "\n".join(out)


def run_lines(db) -> str:
    """Mate's angle: always back UNDER on overs-runs lines. Actual runs from Cricsheet's over-by-over scores.
    1st-innings lines at the last pre-off line; 2nd-innings lines at the innings break (break found from the match
    odds price path, line = last trade on the line market at or before that minute)."""
    import json as _json
    mo = {}
    for day, ev, mid, flip, ip in db.execute(
            "SELECT c.day, c.event, l.match_id, l.flip, c.ip FROM cbf c JOIN cbf_link l ON l.market_id=c.market_id"
            " WHERE l.ok=1"):
        mo[(day, ev)] = (mid, ip)
    cm = {m: (mt, meth, b1, d) for m, mt, meth, b1, d in
          db.execute("SELECT match_id, mtype, method, b1, day FROM cm")}
    comp = {m: c + (" (W)" if g == "female" else "") for m, c, g in db.execute("SELECT match_id, comp, gender FROM cm")}
    co = defaultdict(dict)
    for mid, inn, ovr, runs in db.execute("SELECT match_id, inn, ovr, runs FROM co"):
        co[(mid, inn)][ovr] = runs
    res = []  # (fmt, mtype, year, line, actual, early)
    skipped = defaultdict(int)
    extra = []  # (mid, inn, ovr, ticks, comp) alongside res
    for day, ev, mt, inn, ovr, pre, ip, ticks in db.execute(
            "SELECT day, event, mtype, inn, ovr, line_pre, ip, ticks FROM cbl"):
        got = mo.get((day, ev))
        if not got:
            skipped["no match odds link"] += 1
            continue
        mid, mo_ip = got
        fmt, meth, b1, d = cm.get(mid, (None, None, None, None))
        if fmt is None or meth:
            skipped["no Cricsheet match / D-L"] += 1
            continue
        sc = co.get((mid, inn))
        if not sc:
            skipped["no over-by-over score"] += 1
            continue
        if inn == 1:
            line = pre
        else:
            line = None
            if mo_ip and b1:
                br = break_at(_json.loads(mo_ip), b1, 0)
                path = _json.loads(ip) if ip else []
                if br:
                    vals = [v for m, v in path if br[0] - 20 <= m <= br[0] + 2]
                    line = vals[-1] if vals else None
        if not line or line < 5:
            skipped["no line at that time"] += 1
            continue
        last = max(sc)
        early = ovr > last if ovr else False
        actual = sc[last] if (ovr == 0 or early) else sc.get(ovr)
        if actual is None or actual == line:
            skipped["push / missing"] += 1
            continue
        res.append(("T20" if fmt in ("T20", "IT20") else "50-over", mt, d[:4], line, actual, early))
        extra.append((mid, inn, ovr, ticks or 0, comp.get(mid, "")))
    out = [f"ALWAYS BACK UNDER on overs-runs lines (evens, 2% commission) · {len(res)} markets · skipped: "
           + ", ".join(f"{k} {v}" for k, v in skipped.items()),
           "  market: n · under won % · ROI backing under · z · avg line / avg actual · (n that ended early)"]

    def row(sub):
        n = len(sub)
        u = sum(a < ln for _, _, _, ln, a, _ in sub)
        roi = (u * 0.98 - (n - u)) / n
        z = (u - n / 2) / math.sqrt(n / 4)
        return (f"n{n:<5} under {u / n:.1%} · ROI {roi:+.1%} · z {z:+.1f} · line {np.mean([r[3] for r in sub]):.1f}"
                f" / actual {np.mean([r[4] for r in sub]):.1f} ({sum(r[5] for r in sub)} early)")
    groups = defaultdict(list)
    for r in res:
        groups[(r[0], r[1])].append(r)
    for fmt in ("T20", "50-over"):
        out.append(f"{fmt}:")
        keys = sorted([k for k in groups if k[0] == fmt], key=lambda k: (k[1][0], int(LINE_OVR(k[1]))))
        for k in keys:
            if len(groups[k]) >= 20:
                out.append(f"  {k[1]:22} " + row(groups[k]))
        allf = [r for r in res if r[0] == fmt]
        if allf:
            out.append(f"  {'ALL ' + fmt:22} " + row(allf))
            for y in sorted({r[2] for r in allf}):
                sub = [r for r in allf if r[2] == y]
                if len(sub) >= 20:
                    out.append(f"    {y} " + row(sub))
    # focused: T20 1st innings, pre-off line, innings not ended early, 3+ pre-off trades (a real market)
    foc = [(r, e) for r, e in zip(res, extra) if r[0] == "T20" and e[1] == 1 and not r[5] and e[3] >= 3]
    out += ["", "FOCUS: T20 1st-innings lines, pre-off, 3+ trades, innings not ended early"]
    if foc:
        out.append(f"  {'all markets':22} " + row([r for r, _ in foc]))
        for y in sorted({r[2] for r, _ in foc}):
            sub = [r for r, _ in foc if r[2] == y]
            if len(sub) >= 20:
                out.append(f"    {y} " + row(sub))
        # one bet per match (the shortest line market traded) - markets in the same innings move together
        best = {}
        for r, e in foc:
            k = e[0]
            if k not in best or (e[2] or 99) < (best[k][1][2] or 99):
                best[k] = (r, e)
        one = [r for r, _ in best.values()]
        out.append(f"  {'one per match':22} " + row(one))
        for y in sorted({r[2] for r in one}):
            sub = [r for r in one if r[2] == y]
            if len(sub) >= 20:
                out.append(f"    {y} " + row(sub))
        for lab, lo, hi in (("3-5 trades", 3, 5), ("6-20 trades", 6, 20), ("21+ trades", 21, 10 ** 9)):
            sub = [r for r, e in foc if lo <= e[3] <= hi]
            if len(sub) >= 20:
                out.append(f"  {lab:22} " + row(sub))
        cc = defaultdict(list)
        for r, e in foc:
            cc[e[4]].append(r)
        out.append("  by competition (40+):")
        for c, sub in sorted(cc.items(), key=lambda x: -len(x[1])):
            if len(sub) >= 40:
                out.append(f"    {c[:30]:30} " + row(sub))
    return "\n".join(out)


def LINE_OVR(mt: str) -> str:
    parts = [p for p in mt.split("_") if p.isdigit()]
    return parts[1] if len(parts) > 1 else "99"
