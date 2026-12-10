"""Tennis style matchups (Harry, 10 Dec): work out which playing style beats which (and on what court), then when the
favourite is "countered" back the underdog and/or go overs on games.

Everything a bet uses is known before the match:
  style    - per player, from their own matches in the 365 days BEFORE this one (≥ MIN_MATCHES with stats):
             serve axis  = aces per service point (big serve / power)
             return axis = share of return points won
             split at the tour's current medians (players active in the last year, recomputed monthly) ->
             BIG = big serve, weaker return · RET = returner/baseliner · ALL = both above · LOW = both below
  court    - tournament ace rate from its EARLIER editions (≥ 20 matches), else the surface's; FAST / MID / SLOW by the
             running tertiles of those speeds (per tour)
  market   - fair chance from de-margined Pinnacle (average if no Pinnacle), the favourite = shorter price
  games    - total games from the score (retirements left out of games); "expected" = average games of earlier
             matches with the same tour, best-of and favourite-chance band (walk-forward)

Two parts:
  1. Map (all years, descriptive): per (fav style, dog style, court) the underdog's wins vs the market's fair
     chance, extra games vs expected, ROI backing the dog. In-sample - shows the shape, not a bet.
  2. Walk-forward (the honest test): each year bet the dog only in cells that beat the market in EARLIER years
     (n ≥ CELL_N and dog residual > 1.5 SE). ROI at Pinnacle / best / average / Betfair pre-off (2% comm) /
     Pinnacle on the same matches, year by year; plus the extra games those matches went to (overs - no games
     prices yet), and the same walk-forward picking cells on games instead."""
from __future__ import annotations

import math
from bisect import bisect_left, insort
from collections import defaultdict, deque
from datetime import date, timedelta

from .devig import power
from .tennis import COMM, Roi, connect, matched, td_key

MIN_MATCHES = 10
CELL_N = 80
STYLES = ("BIG", "RET", "ALL", "LOW")
SPEEDS = ("FAST", "MID", "SLOW")
SPLIT = "2019-01-01"


class Prof:
    """Rolling 365-day serve/return record of one player."""
    __slots__ = ("q", "sv", "ace", "rt", "rw")

    def __init__(self):
        self.q = deque()
        self.sv = self.ace = self.rt = self.rw = 0.0

    def add(self, d, sv, ace, rt, rw):
        self.q.append((d, sv, ace, rt, rw))
        self.sv += sv
        self.ace += ace
        self.rt += rt
        self.rw += rw

    def trim(self, d):
        cut = d - timedelta(days=365)
        while self.q and self.q[0][0] < cut:
            _, sv, ace, rt, rw = self.q.popleft()
            self.sv -= sv
            self.ace -= ace
            self.rt -= rt
            self.rw -= rw

    def get(self, d):
        self.trim(d)
        if len(self.q) < MIN_MATCHES or self.sv <= 0 or self.rt <= 0:
            return None
        return self.ace / self.sv, self.rw / self.rt


def _sides(st, is_w):
    """(service points, aces, return points played, return points won) for one player from a stats row."""
    w_sv, w1, w2, l_sv, l1, l2 = st[10], st[11], st[12], st[13], st[14], st[15]
    w_ace, l_ace = st[20], st[24]
    if None in (w_sv, w1, w2, l_sv, l1, l2, w_ace, l_ace) or not w_sv or not l_sv:
        return None
    if is_w:
        return w_sv, w_ace, l_sv, l_sv - l1 - l2
    return l_sv, l_ace, w_sv, w_sv - w1 - w2


def games_of(score: str):
    s = (score or "").upper()
    if not s or any(x in s for x in ("RET", "W/O", "DEF", "ABD", "UNK")):
        return None
    from .tennis import SET_RE
    sets = SET_RE.findall(s)
    return sum(int(a) + int(b) for a, b in sets) if sets else None


def _fair(m):
    for c in ("ps", "avg", "max"):
        w, lo = m.get(f"{c}w"), m.get(f"{c}l")
        if w and lo and w > 1 and lo > 1:
            return power([w, lo])
    return None


class Cell:
    __slots__ = ("n", "res", "res2", "gn", "g", "g2", "pl", "pln")

    def __init__(self):
        self.n = self.gn = self.pln = 0
        self.res = self.res2 = self.g = self.g2 = self.pl = 0.0

    def add(self, res, gres, pl):
        self.n += 1
        self.res += res
        self.res2 += res * res
        if gres is not None:
            self.gn += 1
            self.g += gres
            self.g2 += gres * gres
        if pl is not None:
            self.pln += 1
            self.pl += pl

    def mean_se(self):
        m = self.res / self.n
        return m, math.sqrt(max(self.res2 / self.n - m * m, 1e-12) / self.n)

    def g_mean_se(self):
        if self.gn < 2:
            return 0.0, 1.0
        m = self.g / self.gn
        return m, math.sqrt(max(self.g2 / self.gn - m * m, 1e-12) / self.gn)


def run(path: str) -> str:
    db = connect(path)
    have = db.execute("SELECT COUNT(*) FROM ts WHERE w_ace IS NOT NULL").fetchone()[0]
    if not have:
        return "🎾 STYLE MATCHUPS: no aces in the stats table yet - re-run tennisdl (it now keeps aces, height, hand)"
    prof = defaultdict(Prof)                       # player key -> rolling record
    latest = defaultdict(dict)                     # tour -> player -> (date, ace rate, return won)
    med = {}                                       # tour -> (month, ace median, return median)
    tourney = defaultdict(lambda: [0.0, 0.0, 0])   # (tour, name) -> [aces, service pts, matches] (earlier editions)
    surf_speed = defaultdict(lambda: [0.0, 0.0])
    speeds = defaultdict(list)                     # tour -> sorted known tournament speeds
    gexp = defaultdict(lambda: [0.0, 0])           # (tour, best_of, fav band) -> [games, n]
    cells = defaultdict(Cell)                      # (tour, fav style, dog style, speed) -> all-years map
    yearly = defaultdict(lambda: defaultdict(Cell))  # year -> cell key -> Cell (for walk-forward)
    wf = defaultdict(Roi)                          # (tour, book) -> walk-forward dog bets
    wf_year = defaultdict(lambda: [0, 0.0, 0, 0.0])  # (tour, year) -> [n Pin, pl Pin, n BF, pl BF]
    wf_games = defaultdict(lambda: [0, 0.0, 0])    # (tour, which) -> [n, extra games, over expected]
    n_used = 0
    pending_edition = {}                           # (tour, name, tdate) -> stats gathered this edition
    cur_tdate = {}

    def style(tour, p, d):
        mo = d.strftime("%Y-%m")
        if med.get(tour, (None,))[0] != mo:
            cut = d - timedelta(days=365)
            act = [(a, r) for (dd, a, r) in latest[tour].values() if dd >= cut]
            if len(act) < 30:
                med[tour] = (mo, None, None)
            else:
                aa = sorted(a for a, _ in act)
                rr = sorted(r for _, r in act)
                med[tour] = (mo, aa[len(aa) // 2], rr[len(rr) // 2])
        _, ma, mr = med[tour]
        if ma is None or p is None:
            return None
        a, r = p
        return ("ALL" if r >= mr else "BIG") if a >= ma else ("RET" if r >= mr else "LOW")

    def speed_of(tour, name, surface):
        a, sv, n = tourney[(tour, name)]
        if n >= 20 and sv:
            v = a / sv
        else:
            sa, ssv = surf_speed[(tour, surface)]
            if not ssv:
                return None
            v = sa / ssv
        lst = speeds[tour]
        if len(lst) < 9:
            return None
        i = bisect_left(lst, v) / len(lst)
        return "SLOW" if i < 1 / 3 else "MID" if i < 2 / 3 else "FAST"

    for m in matched(db):
        st = m["stats"]
        kw, kl = td_key(m["winner"]), td_key(m["loser"])
        if kw == kl:
            continue
        d = date.fromisoformat(m["mdate"])
        tour = m["tour"]
        year = m["mdate"][:4]
        fair = _fair(m)
        name = (st[2] if st else m["tournament"]) or ""
        surface = (m["surface"] or "").strip()
        # ---- bet / measure BEFORE updating anything with this match
        pw, plo = prof[kw].get(d), prof[kl].get(d)
        sw, sl = style(tour, pw, d), style(tour, plo, d)
        sp = speed_of(tour, name, surface)
        g = games_of(st[9]) if st else None
        best_of = (st[6] if st else None) or (5 if (m.get("series") or "").lower().startswith("grand") and tour == "ATP"
                                               else 3)
        if fair and sw and sl and sp and abs(fair[0] - fair[1]) > 1e-9:
            n_used += 1
            fav_is_w = fair[0] > fair[1]
            fav_s, dog_s = (sw, sl) if fav_is_w else (sl, sw)
            p_fav = max(fair)
            dog_won = not fav_is_w
            res = (1.0 if dog_won else 0.0) - min(fair)
            band = (tour, best_of, min(int(p_fav * 20), 19))
            ge = gexp[band]
            gres = (g - ge[0] / ge[1]) if (g is not None and ge[1] >= 30) else None
            dog_price = {"Pinnacle": m["psl"] if fav_is_w else m["psw"], "best": m["maxl"] if fav_is_w else m["maxw"],
                         "average": m["avgl"] if fav_is_w else m["avgw"]}
            if m.get("bf_ok"):
                dog_price["BF pre-off"] = m["prel"] if fav_is_w else m["prew"]
                dog_price["Pin same"] = dog_price["Pinnacle"]
            ref = dog_price["best"] or dog_price["average"]
            pl_ref = ((ref - 1) if dog_won else -1.0) if ref and ref > 1 else None
            key = (tour, fav_s, dog_s, sp)
            cells[key].add(res, gres, pl_ref)
            # walk-forward: was this cell good in EARLIER years?
            prior = Cell()
            for y, cs in yearly.items():
                if y < year and key in cs:
                    c = cs[key]
                    prior.n += c.n
                    prior.res += c.res
                    prior.res2 += c.res2
                    prior.gn += c.gn
                    prior.g += c.g
                    prior.g2 += c.g2
            if prior.n >= CELL_N:
                mres, se = prior.mean_se()
                if mres > 1.5 * se:
                    late = m["mdate"] >= SPLIT
                    for bk, pr in dog_price.items():
                        if pr and pr > 1:
                            v = (pr - 1) * ((1 - COMM) if bk == "BF pre-off" else 1) if dog_won else -1.0
                            wf[(tour, bk)].add(v, late)
                            yy = wf_year[(tour, year)]
                            if bk == "Pinnacle":
                                yy[0] += 1
                                yy[1] += v
                            elif bk == "BF pre-off":
                                yy[2] += 1
                                yy[3] += v
                    if gres is not None:
                        w = wf_games[(tour, "dog cells")]
                        w[0] += 1
                        w[1] += gres
                        w[2] += gres > 0
                if prior.gn >= CELL_N and gres is not None:
                    gm, gse = prior.g_mean_se()
                    if gm > 1.5 * gse:
                        w = wf_games[(tour, "games cells")]
                        w[0] += 1
                        w[1] += gres
                        w[2] += gres > 0
            yearly[year][key].add(res, gres, None)
            if g is not None:
                ge[0] += g
                ge[1] += 1
        elif fair and g is not None:
            band = (tour, best_of, min(int(max(fair) * 20), 19))
            gexp[band][0] += g
            gexp[band][1] += 1
        # ---- update history with this match
        if st:
            for key, is_w in ((kw, True), (kl, False)):
                sd = _sides(st, is_w)
                if sd:
                    prof[key].add(d, *sd)
                    p = prof[key].get(d)
                    if p:
                        latest[tour][key] = (d, p[0], p[1])
            if st[20] is not None and st[24] is not None and st[10] and st[13]:
                a, sv = st[20] + st[24], st[10] + st[13]
                ed = (tour, name, st[1])
                # tournament speed only counts once the edition is over (next edition / later dates)
                pe = pending_edition.setdefault(ed, [0.0, 0.0, 0])
                pe[0] += a
                pe[1] += sv
                pe[2] += 1
                prev = cur_tdate.get((tour, name))
                if prev and prev != st[1]:
                    old = pending_edition.pop((tour, name, prev), None)
                    if old:
                        t = tourney[(tour, name)]
                        t[0] += old[0]
                        t[1] += old[1]
                        t[2] += old[2]
                        if old[1]:
                            insort(speeds[tour], old[0] / old[1])
                cur_tdate[(tour, name)] = st[1]
                ss = surf_speed[(tour, surface)]
                ss[0] += a
                ss[1] += sv
    return _text(cells, wf, wf_year, wf_games, n_used)


def _text(cells, wf, wf_year, wf_games, n_used) -> str:
    out = [f"🎾 STYLE MATCHUPS · {n_used} matches with both players' styles, court speed and prices",
           "Styles from the last 365 days: BIG = big serve (aces) + weaker return · RET = returner/baseliner · "
           "ALL = both strong · LOW = both weaker. Court = tournament ace rate (earlier editions).",
           "dog = underdog's wins minus the market's fair chance (points) · games = extra games vs normal at that price",
           ""]
    for tour in ("ATP", "WTA"):
        rows = []
        for (t, fs, ds, sp), c in cells.items():
            if t != tour or c.n < 60:
                continue
            mres, se = c.mean_se()
            gm, _ = c.g_mean_se()
            roi = c.pl / c.pln if c.pln else None
            rows.append((mres / se, f"   fav {fs} v dog {ds} · {sp:4} n{c.n:<5} dog {mres * 100:+.1f}±{se * 100:.1f} "
                                    f"games {gm:+.1f}" + (f" ROI best {roi:+.1%}" if roi is not None else "")))
        rows.sort(key=lambda r: -r[0])
        out.append(f"=== {tour}: MAP, all years (in-sample - shape only) ===")
        out.append(" Dogs doing best vs the market:")
        out += [r for _, r in rows[:8]]
        out.append(" Dogs doing worst:")
        out += [r for _, r in rows[-4:]]
        out.append(f"=== {tour}: WALK-FORWARD - back the dog only in cells that beat the market in EARLIER years ===")
        for bk in ("Pinnacle", "best", "average", "BF pre-off", "Pin same"):
            r = wf.get((tour, bk))
            if r and r.n:
                out.append(f"   {bk:10} n{r.n:<5} {r.text()}")
        yrs = sorted(y for (t, y) in wf_year if t == tour)
        if yrs:
            out.append("   year  Pinnacle       BF pre-off")
            for y in yrs:
                a = wf_year[(tour, y)]
                c1 = f"n{a[0]:<4} {a[1] / a[0]:+6.1%}" if a[0] else "-"
                c2 = f"n{a[2]:<4} {a[3] / a[2]:+6.1%}" if a[2] else "-"
                out.append(f"   {y}  {c1:14} {c2}")
        for which, lab in (("dog cells", "games in those bets"),
                           ("games cells", "OVERS walk-forward (cells that ran long before)")):
            w = wf_games.get((tour, which))
            if w and w[0]:
                out.append(f"   {lab}: n{w[0]} · {w[1] / w[0]:+.2f} games vs normal · over normal {w[2] / w[0]:.0%}")
        out.append("")
    out.append("No games-line prices yet: games = how many more games than normal, not ROI.")
    return "\n".join(out)
