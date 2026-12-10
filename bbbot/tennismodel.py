"""Our own tennis price (Harry, 10 Dec): price every ATP/WTA main-tour match ourselves, then back anything with 5%+ value.

Inputs, all known before the match (player 1 = alphabetically first, so nothing leaks from who won):
  elo        - Elo overall and on this surface (K = 250 / (matches + 5) ** 0.4), as win-chance logits
  points     - serve/return point model: each player's share of service and return points won over the last 365 days
               (≥ 10 matches with stats), adjusted for the opponent and the surface average, turned into a match chance
               with the standard game -> tiebreak -> set -> match maths (best of 3 or 5)
  unlucky    - last match: lost with ≥52% points / lost but won more games with ≥50% points / won with <48% points,
               and the last match's points share (player 1 minus player 2)
  style      - (aces per serve point) and (return points won) differences x court speed (tournament ace rate of earlier
               editions vs the tour), and left-hander v right-hander
  fatigue    - minutes on court in the previous 3 days, matches in the previous 14 days, days since the last match
  h2h        - earlier meetings, (wins1 - wins2) / (meetings + 2)

Two prices, fitted per tour by logistic regression on EARLIER years only, then used for the next year (walk-forward):
  own    - our inputs alone
  blend  - our inputs + the market's view (de-margined Pinnacle, else average) - Benter. If our inputs add nothing the
           blend just copies the market.
A bet = our chance x price - 1 ≥ EDGE (Betfair: winnings after 2% commission). Favourites and underdogs apart.
ROI at Pinnacle / best / Betfair pre-off / Pinnacle on the same matches, [2016-18 | 2019+], blend year by year.
Fit quality: log loss of market vs own vs blend (lower = better; the market is the bar to beat)."""
from __future__ import annotations

import math
from collections import defaultdict, deque
from datetime import date, timedelta
from functools import lru_cache

import numpy as np

from .devig import power
from .tennis import COMM, Roi, connect, matched, td_key

EDGE = 0.05
MIN_MATCHES = 10
FIRST_BET_YEAR = 2016
SPLIT = "2019-01-01"
FEATS = ("elo", "elo_surface", "points_model", "unlucky_52", "wmg_50", "lucky_48", "last_share", "serve_x_speed",
         "return_x_speed", "lefty", "mins_3d", "matches_14d", "days_rest", "h2h")


# ------------------------------------------------------------------ point -> match maths

def game(p: float) -> float:
    """Chance the server wins a game, winning each service point with chance p."""
    q = 1 - p
    return p ** 4 * (15 - 4 * p - (10 * p * p) / (1 - 2 * p * q))


def tiebreak(pa: float, pb: float) -> float:
    """Chance A wins a tiebreak, A serving first (1 point, then 2 each)."""
    @lru_cache(maxsize=None)
    def f(i, j):
        if i >= 7 and i - j >= 2:
            return 1.0
        if j >= 7 and j - i >= 2:
            return 0.0
        if i == j and i >= 6:
            a, b = pa * (1 - pb), (1 - pa) * pb
            return a / (a + b) if a + b else 0.5
        n = i + j
        a_serves = n % 4 in (0, 3)
        p = pa if a_serves else 1 - pb
        return p * f(i + 1, j) + (1 - p) * f(i, j + 1)
    return f(0, 0)


def set_win(pa: float, pb: float, a_first: bool) -> float:
    ga, gb = game(pa), game(pb)
    tb = tiebreak(pa, pb) if a_first else 1 - tiebreak(pb, pa)

    @lru_cache(maxsize=None)
    def f(i, j):
        if i == 6 and j <= 4 or i == 7:
            return 1.0
        if j == 6 and i <= 4 or j == 7:
            return 0.0
        if i == 6 and j == 6:
            return tb
        a_serves = ((i + j) % 2 == 0) == a_first
        p = ga if a_serves else 1 - gb
        return p * f(i + 1, j) + (1 - p) * f(i, j + 1)
    return f(0, 0)


@lru_cache(maxsize=200000)
def match_win(pa: float, pb: float, best_of: int) -> float:
    s = (set_win(pa, pb, True) + set_win(pa, pb, False)) / 2
    if best_of == 5:
        return s ** 3 * (1 + 3 * (1 - s) + 6 * (1 - s) ** 2)
    return s * s * (3 - 2 * s)


def _logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


# ------------------------------------------------------------------ rolling player state

class Rec:
    """Last 365 days of one player's serve / return points and aces."""
    __slots__ = ("q", "sv", "svw", "rt", "rtw", "ace")

    def __init__(self):
        self.q = deque()
        self.sv = self.svw = self.rt = self.rtw = self.ace = 0.0

    def add(self, d, sv, svw, rt, rtw, ace):
        self.q.append((d, sv, svw, rt, rtw, ace))
        self.sv += sv
        self.svw += svw
        self.rt += rt
        self.rtw += rtw
        self.ace += ace

    def get(self, d):
        cut = d - timedelta(days=365)
        while self.q and self.q[0][0] < cut:
            _, a, b, c, e, f = self.q.popleft()
            self.sv -= a
            self.svw -= b
            self.rt -= c
            self.rtw -= e
            self.ace -= f
        if len(self.q) < MIN_MATCHES or self.sv <= 0 or self.rt <= 0:
            return None
        return self.svw / self.sv, self.rtw / self.rt, self.ace / self.sv


def _k(n):
    return 250 / (n + 5) ** 0.4


def _fair(m):
    for c in ("ps", "avg", "max"):
        w, lo = m.get(f"{c}w"), m.get(f"{c}l")
        if w and lo and w > 1 and lo > 1:
            return power([w, lo])
    return None


def features(db):
    """One row per match (in date order): (tour, date, year, x[FEATS], market logit p1, y p1 won, prices) ."""
    elo = defaultdict(lambda: 1500.0)
    elo_s = defaultdict(lambda: 1500.0)
    n_el = defaultdict(int)
    n_es = defaultdict(int)
    rec = defaultdict(Rec)
    avg = defaultdict(lambda: [0.0, 0.0])               # (tour, surface) and (tour, '*') -> [serve won, serve pts]
    ace_t = defaultdict(lambda: [0.0, 0.0])             # (tour, tourney) -> earlier editions [aces, serve pts]
    ace_tour = defaultdict(lambda: [0.0, 0.0])
    edition = {}
    pend = defaultdict(lambda: [0.0, 0.0])
    last = {}                                           # player -> (date, won, share, gf>ga)
    hand = {}
    mins = defaultdict(list)                            # player -> [(date, minutes)]
    h2h = defaultdict(int)                              # (winner key, loser key) -> wins
    rows = []
    from .tennis import SET_RE, _points_share
    for m in matched(db):
        st = m["stats"]
        kw, kl = td_key(m["winner"]), td_key(m["loser"])
        if kw == kl:
            continue
        d = date.fromisoformat(m["mdate"])
        tour, surface = m["tour"], (m["surface"] or "").strip()
        p1, p2 = sorted((kw, kl))
        y = 1 if p1 == kw else 0
        best_of = (st[6] if st else None) or 3
        tname = (st[2] if st else m["tournament"]) or ""
        fair = _fair(m)
        # ---------------- features before the match
        x = None
        r1, r2 = rec[p1].get(d), rec[p2].get(d)
        sa, ss = avg[(tour, surface)], avg[(tour, "*")]
        if r1 and r2 and ss[1] > 1000 and sa[1] > 1000 and fair:
            f_all, f_s = ss[0] / ss[1], sa[0] / sa[1]
            g_all = 1 - f_all
            pa = min(max(f_s + (r1[0] - f_all) - (r2[1] - g_all), 0.35), 0.92)
            pb = min(max(f_s + (r2[0] - f_all) - (r1[1] - g_all), 0.35), 0.92)
            pm = match_win(round(pa, 3), round(pb, 3), 5 if best_of == 5 else 3)
            e1, e2 = elo[p1], elo[p2]
            s1, s2 = elo_s[(p1, surface)], elo_s[(p2, surface)]
            at, att = ace_t[(tour, tname)], ace_tour[tour]
            spd = ((at[0] / at[1]) / (att[0] / att[1]) - 1) if at[1] > 2000 and att[1] else 0.0

            def lastf(p):
                lv = last.get(p)
                if not lv or (d - lv[0]).days > 30:
                    return 0, 0, 0, 0.0
                _, won, sh, more = lv
                sh0 = (sh - 0.5) if sh is not None else 0.0
                return (int(not won and sh is not None and sh >= 0.52),
                        int(not won and more and sh is not None and sh >= 0.50),
                        int(won and sh is not None and sh < 0.48), sh0)
            l1, l2 = lastf(p1), lastf(p2)

            def fat(p):
                ms = [(dd, mn) for dd, mn in mins[p] if 0 < (d - dd).days <= 14]
                m3 = sum(mn or 0 for dd, mn in ms if (d - dd).days <= 3) / 60
                prev = [dd for dd, _ in mins[p] if dd < d]
                rest = min((d - max(prev)).days, 30) if prev else 30
                return m3, len(ms), rest
            f1, f2 = fat(p1), fat(p2)
            n12 = h2h[(p1, p2)] + h2h[(p2, p1)]
            lefty = (hand.get(p1) == "L") - (hand.get(p2) == "L")
            x = [_logit(1 / (1 + 10 ** ((e2 - e1) / 400))), _logit(1 / (1 + 10 ** ((s2 - s1) / 400))), _logit(pm),
                 l1[0] - l2[0], l1[1] - l2[1], l1[2] - l2[2], l1[3] - l2[3],
                 (r1[2] - r2[2]) * spd * 10, (r1[1] - r2[1]) * spd * 10, float(lefty),
                 f1[0] - f2[0], f1[1] - f2[1], (f1[2] - f2[2]) / 10, (h2h[(p1, p2)] - h2h[(p2, p1)]) / (n12 + 2)]
        if x is not None:
            pr = {"Pinnacle": (m["psw"], m["psl"]), "best": (m["maxw"], m["maxl"]), "average": (m["avgw"], m["avgl"])}
            if m.get("bf_ok"):
                pr["BF pre-off"] = (m["prew"], m["prel"])
                pr["Pin same"] = (m["psw"], m["psl"])
            # prices for p1 / p2
            pr = {k: ((w, lo) if y else (lo, w)) for k, (w, lo) in pr.items()}
            mk = fair[0] if y else fair[1]  # fair chance of p1
            rows.append((tour, m["mdate"], int(m["mdate"][:4]), x, _logit(mk), y, pr))
        # ---------------- update with the result
        for p, won in ((kw, True), (kl, False)):
            n_el[p] += 1
            n_es[(p, surface)] += 1
        ew = 1 / (1 + 10 ** ((elo[kl] - elo[kw]) / 400))
        elo[kw] += _k(n_el[kw]) * (1 - ew)
        elo[kl] -= _k(n_el[kl]) * (1 - ew)
        sw = 1 / (1 + 10 ** ((elo_s[(kl, surface)] - elo_s[(kw, surface)]) / 400))
        elo_s[(kw, surface)] += _k(n_es[(kw, surface)]) * (1 - sw)
        elo_s[(kl, surface)] -= _k(n_es[(kl, surface)]) * (1 - sw)
        h2h[(kw, kl)] += 1
        if st:
            w_sv, w1, w2, l_sv, l1_, l2_ = st[10], st[11], st[12], st[13], st[14], st[15]
            w_ace = st[20] if len(st) > 20 else None
            l_ace = st[24] if len(st) > 24 else None
            if None not in (w_sv, w1, w2, l_sv, l1_, l2_) and w_sv and l_sv:
                rec[kw].add(d, w_sv, w1 + w2, l_sv, l_sv - l1_ - l2_, w_ace or 0)
                rec[kl].add(d, l_sv, l1_ + l2_, w_sv, w_sv - w1 - w2, l_ace or 0)
                for key in ((tour, surface), (tour, "*")):
                    avg[key][0] += w1 + w2 + l1_ + l2_
                    avg[key][1] += w_sv + l_sv
                if w_ace is not None and l_ace is not None:
                    ace_tour[tour][0] += w_ace + l_ace
                    ace_tour[tour][1] += w_sv + l_sv
                    ed = (tour, tname)
                    if edition.get(ed) not in (None, st[1]):  # new edition: the old one now counts
                        old = pend.pop(ed, [0.0, 0.0])
                        ace_t[ed][0] += old[0]
                        ace_t[ed][1] += old[1]
                    edition[ed] = st[1]
                    pend[ed][0] += w_ace + l_ace
                    pend[ed][1] += w_sv + l_sv
            share = _points_share(st, True)
            sets = SET_RE.findall((st[9] or "").upper())
            gw = sum(int(a) for a, _ in sets)
            gl = sum(int(b) for _, b in sets)
            retired = any(z in (st[9] or "").upper() for z in ("RET", "W/O", "DEF"))
            last[kw] = (d, True, share if not retired else None, gw < gl)
            last[kl] = (d, False, (1 - share) if share is not None and not retired else None, gl > gw)
            mn = st[34] if len(st) > 34 else None
            mins[kw].append((d, mn))
            mins[kl].append((d, mn))
            for k_, i_ in ((kw, 30), (kl, 31)):
                if len(st) > i_ and st[i_]:
                    hand[k_] = st[i_]
        else:
            last[kw] = (d, True, None, False)
            last[kl] = (d, False, None, False)
            mins[kw].append((d, None))
            mins[kl].append((d, None))
        for p in (kw, kl):
            if len(mins[p]) > 30:
                del mins[p][:-30]
    return rows


# ------------------------------------------------------------------ fitting

def fit_logistic(X, y, l2=1.0, iters=30):
    """Logistic regression (Newton) with a small ridge; returns (coef incl. intercept first, standard errors)."""
    X1 = np.hstack([np.ones((len(X), 1)), X])
    b = np.zeros(X1.shape[1])
    lam = np.full(X1.shape[1], l2)
    lam[0] = 0
    for _ in range(iters):
        z = np.clip(X1 @ b, -30, 30)
        p = 1 / (1 + np.exp(-z))
        g = X1.T @ (p - y) + lam * b
        H = (X1 * (p * (1 - p))[:, None]).T @ X1 + np.diag(lam)
        step = np.linalg.solve(H, g)
        b -= step
        if np.max(np.abs(step)) < 1e-8:
            break
    se = np.sqrt(np.maximum(np.diag(np.linalg.inv(H)), 0))
    return b, se


def _pred(b, X):
    X1 = np.hstack([np.ones((len(X), 1)), X])
    return 1 / (1 + np.exp(-np.clip(X1 @ b, -30, 30)))


def run(path: str) -> str:
    db = connect(path)
    rows = features(db)
    if not rows:
        return "🎾 OWN TENNIS PRICE: no matches with enough history (need stats + prices)"
    out = [f"🎾 OWN TENNIS PRICE · {len(rows)} matches with full inputs · walk-forward from {FIRST_BET_YEAR}, "
           f"value = our chance x price ≥ {1 + EDGE:.2f}",
           "ROI ± SE [2016-18|2019+] · fav/dog by the market · BF = after 2% commission", ""]
    for tour in ("ATP", "WTA"):
        R = [r for r in rows if r[0] == tour]
        if len(R) < 500:
            continue
        X = np.array([r[3] for r in R], dtype=float)
        mk = np.array([r[4] for r in R], dtype=float)
        y = np.array([r[5] for r in R], dtype=float)
        yrs = np.array([r[2] for r in R])
        mu, sd = X.mean(0), X.std(0) + 1e-9  # scaling only (no outcome info)
        Xs = (X - mu) / sd
        Xb = np.hstack([Xs, mk[:, None]])
        p_own = np.full(len(R), np.nan)
        p_bl = np.full(len(R), np.nan)
        coefs = None
        for Y in sorted(set(yrs)):
            if Y < FIRST_BET_YEAR:
                continue
            tr, te = yrs < Y, yrs == Y
            if tr.sum() < 2000 or not te.any():
                continue
            b1, _ = fit_logistic(Xs[tr], y[tr])
            b2, se2 = fit_logistic(Xb[tr], y[tr])
            p_own[te] = _pred(b1, Xs[te])
            p_bl[te] = _pred(b2, Xb[te])
            coefs = (Y, b2, se2)
        ok = ~np.isnan(p_bl)
        if not ok.any():
            continue
        pm = 1 / (1 + np.exp(-mk))

        def ll(p):
            p = np.clip(p[ok], 1e-6, 1 - 1e-6)
            return float(-np.mean(y[ok] * np.log(p) + (1 - y[ok]) * np.log(1 - p)))
        acc = lambda p: float(np.mean((p[ok] > 0.5) == (y[ok] == 1)))  # noqa: E731
        out.append(f"=== {tour} · {int(ok.sum())} matches priced walk-forward ===")
        out.append(f" log loss (lower = better): market {ll(pm):.4f} · own {ll(p_own):.4f} · blend {ll(p_bl):.4f}")
        out.append(f" picks the winner: market {acc(pm):.1%} · own {acc(p_own):.1%} · blend {acc(p_bl):.1%}")
        if coefs:
            Y, b, se = coefs
            parts = [f"{n} {b[i + 1] / max(se[i + 1], 1e-9):+.1f}" for i, n in enumerate(FEATS + ("market",))]
            out.append(f" blend weights as z-scores (fit to {Y - 1}; |z|>2 = the input matters next to the market):")
            for k in range(0, len(parts), 5):
                out.append("   " + " · ".join(parts[k:k + 5]))
        for label, P in (("OWN PRICE", p_own), ("BLEND", p_bl)):
            roi = defaultdict(Roi)
            years = defaultdict(lambda: [0, 0.0, 0, 0.0])
            for i in np.where(ok)[0]:
                tour_, ds, yr, _, _, yy, prices = R[i]
                late = ds >= SPLIT
                for side in (0, 1):  # 0 = player 1, 1 = player 2
                    pc = P[i] if side == 0 else 1 - P[i]
                    fav = (pm[i] >= 0.5) == (side == 0)
                    won = (yy == 1) == (side == 0)
                    for bk, (a, b_) in prices.items():
                        pr = a if side == 0 else b_
                        if not pr or pr <= 1:
                            continue
                        net = 1 + (pr - 1) * ((1 - COMM) if bk == "BF pre-off" else 1)
                        if pc * net - 1 < EDGE:
                            continue
                        v = net - 1 if won else -1.0
                        roi[(bk, "fav" if fav else "dog")].add(v, late)
                        if label == "BLEND" and bk in ("Pinnacle", "BF pre-off"):
                            yy_ = years[yr]
                            j = 0 if bk == "Pinnacle" else 2
                            yy_[j] += 1
                            yy_[j + 1] += v
            out.append(f" {label} - back at {EDGE:.0%}+ value")
            for side in ("fav", "dog"):
                for bk in ("Pinnacle", "best", "BF pre-off", "Pin same"):
                    r = roi.get((bk, side))
                    if r and r.n:
                        out.append(f"   {side} {bk:10} n{r.n:<5} {r.text()}")
            if label == "BLEND" and years:
                out.append("   year  Pinnacle (both sides)  BF pre-off")
                for yr in sorted(years):
                    a = years[yr]
                    c1 = f"n{a[0]:<4} {a[1] / a[0]:+6.1%}" if a[0] else "-"
                    c2 = f"n{a[2]:<4} {a[3] / a[2]:+6.1%}" if a[2] else "-"
                    out.append(f"   {yr}  {c1:20} {c2}")
        out.append("")
    return "\n".join(out).rstrip()
