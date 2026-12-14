"""Darts PRESSURE + STAGE tests (Statorium results, Betfair match odds). Read-only on darts.sqlite.

1. UNDER THE COSH - deciding legs. At 5-5 in a first-to-6 both players have won the same number of legs, so on
   skill it's about a coin flip; a player who keeps winning deciders beyond 50% handles pressure. Rating = decider
   win rate shrunk toward 50% (prior PRIOR_DEC deciders). Legs formats only (sets matches skipped).
2. STAGE v FLOOR - each player's stage average minus his floor (Players Championship) average.
3. PADDED AVERAGES - does facing a weak opponent lift your average? (k fitted before SPLIT) -> opponent-adjusted
   average.
4. WORLDS DEBUTANTS - first World Championship in our data (so the first Worlds season in the data is skipped).

Every number for a match uses Statorium matches on EARLIER days only; a target whose pair also played in the
previous TWIN_DAYS days is skipped (possible duplicate record). Bets at Betfair's last pre-play match price.
Rule tables by year + one model (market + all factors) learnt before SPLIT, judged after."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from .darts180 import _show
from .dartself import name_map, norm
from .dartshco import _fit, _logit

SPLIT = "2024-01-01"
TWIN_DAYS = 2
HL_AVG = 40          # matches, long-run average
HL_SPLIT = 30        # matches, stage / floor averages
PRIOR_DEC = 8        # deciders of 50% prior for the clutch rate
MIN_MATCHES = 15
MIN_SIDE = 8         # stage and floor matches each, for a stage gap
CAP = 10.0


def is_floor(league: str) -> bool:
    lg = (league or "").lower()
    return "players championship" in lg and "final" not in lg


def is_worlds(league: str) -> bool:
    """Statorium: 'PDC World Darts Championship'."""
    lg = (league or "").lower()
    return (("world darts championship" in lg or "world championship" in lg)
            and not any(w in lg for w in ("women", "youth", "junior", "cup")))


def is_sets(league: str) -> bool:
    """Sets formats: the Worlds, the World Grand Prix and the World Masters (sets since 2025). NOT the Euro Tour's
    'German Darts Grand Prix' / 'European Darts Grand Prix' (legs)."""
    lg = (league or "").lower()
    return is_worlds(league) or "world grand prix" in lg or "world masters" in lg


# ---------------------------------------------------------------- data

def _st(db):
    from .dartsstat import ensure
    ensure(db)
    return db.execute("""SELECT day, league, season, home, away, avg_h, avg_a, score_h, score_a FROM st_match
                         WHERE day != '' AND score_h IS NOT NULL AND score_a IS NOT NULL ORDER BY day""").fetchall()


def _bf(db, st_names):
    """(frozenset(statorium pair), day) -> {statorium name: (last pre-play price, won)}."""
    rows = defaultdict(list)
    for mid, day, name, pre, won in db.execute(
            """SELECT m.market_id, m.day, r.name, r.pre, r.won FROM dbf m JOIN dbf_run r USING (market_id)
               WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%' AND r.won IN (0, 1)"""):
        rows[mid].append((day, norm(name), pre, won))
    nm = name_map({x[1] for rs in rows.values() for x in rs}, st_names)
    idx = {}
    for rs in rows.values():
        if len(rs) != 2 or not rs[0][2] or not rs[1][2] or rs[0][3] + rs[1][3] != 1:
            continue
        a, b = nm.get(rs[0][1], rs[0][1]), nm.get(rs[1][1], rs[1][1])
        idx[(frozenset((a, b)), rs[0][0])] = {a: (rs[0][2], rs[0][3]), b: (rs[1][2], rs[1][3])}
    return idx


def _price(idx, a, b, day):
    d0 = date.fromisoformat(day)
    for off in (0, -1, 1, -2, 2):
        hit = idx.get((frozenset((a, b)), date.fromordinal(d0.toordinal() + off).isoformat()))
        if hit and a in hit and b in hit:
            return hit
    return None


class State:
    def __init__(self, k_opp=0.0, mean=90.0):
        self.k, self.mean = k_opp, mean
        self.f = defaultdict(lambda: defaultdict(float))
        self.n = defaultdict(int)
        self.worlds_seasons = defaultdict(set)
        self.last_pair = {}

    def get(self, p):
        f = self.f.get(p, {})
        g = lambda s, w: f[s] / f[w] if f and f.get(w) else None
        dec_n, dec_w = f.get("dec_n", 0.0), f.get("dec_w", 0.0)
        stage, floor = g("st", "st_w"), g("fl", "fl_w")
        return {"n": self.n[p], "avg": g("avg", "avg_w"), "adj": g("adj", "adj_w"),
                "clutch": (dec_w + 0.5 * PRIOR_DEC) / (dec_n + PRIOR_DEC), "dec_n": dec_n,
                "stage_gap": (stage - floor) if stage is not None and floor is not None
                and f.get("st_c", 0) >= MIN_SIDE and f.get("fl_c", 0) >= MIN_SIDE else None,
                "worlds_before": self.worlds_seasons.get(p, set())}

    def add(self, r):
        day, league, season, h, a, ah, aa, sh, sa = r
        H, A = norm(h), norm(a)
        da, ds = 0.5 ** (1 / HL_AVG), 0.5 ** (1 / HL_SPLIT)
        opp_avg = {H: self.get(A)["avg"], A: self.get(H)["avg"]}
        decider = not is_sets(league) and abs(sh - sa) == 1 and max(sh, sa) >= 4
        for me, avg, won in ((H, ah, sh > sa), (A, aa, sa > sh)):
            f = self.f[me]
            self.n[me] += 1
            if avg:
                f["avg"] = f["avg"] * da + avg
                f["avg_w"] = f["avg_w"] * da + 1
                oa = opp_avg[me]
                adj = avg - self.k * ((oa if oa else self.mean) - self.mean)
                f["adj"] = f["adj"] * da + adj
                f["adj_w"] = f["adj_w"] * da + 1
                key = "fl" if is_floor(league) else "st"
                f[key] = f[key] * ds + avg
                f[key + "_w"] = f[key + "_w"] * ds + 1
                f[key + "_c"] += 1
            if decider:
                f["dec_n"] += 1
                f["dec_w"] += 1 if won else 0
            if is_worlds(league):
                self.worlds_seasons[me].add(season)
        self.last_pair[frozenset((H, A))] = day


def _by_day(st):
    i = 0
    while i < len(st):
        j = i
        while j < len(st) and st[j][0] == st[i][0]:
            j += 1
        yield st[i:j]
        i = j


def fit_k(st):
    """Does a weaker opponent lift your average? regression of (match avg - own long-run avg) on (opponent long-run
    avg - mean), matches before SPLIT. Negative k = weaker opponents lift averages."""
    s = State()
    xs, ys = [], []
    for day_rows in _by_day(st):
        if day_rows[0][0] >= SPLIT:
            break
        for r in day_rows:
            _, league, _, h, a, ah, aa, _, _ = r
            H, A = norm(h), norm(a)
            fh, fa = s.get(H), s.get(A)
            if fh["n"] >= MIN_MATCHES and fa["n"] >= MIN_MATCHES and fh["avg"] and fa["avg"] and ah and aa:
                xs += [fa["avg"], fh["avg"]]
                ys += [ah - fh["avg"], aa - fa["avg"]]
        for r in day_rows:
            s.add(r)
    if len(xs) < 200:
        return 0.0, 90.0, len(xs)
    mean = sum(xs) / len(xs)
    sxx = sum((x - mean) ** 2 for x in xs)
    k = sum((x - mean) * y for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    return k, mean, len(xs)


def rows(db):
    st = _st(db)
    idx = _bf(db, {norm(x) for r in st for x in (r[3], r[4])})
    k, mean, nk = fit_k(st)
    s = State(k, mean)
    out = []
    for day_rows in _by_day(st):
        for r in day_rows:
            day, league, season, h, a = r[:5]
            H, A = norm(h), norm(a)
            last = s.last_pair.get(frozenset((H, A)))
            twin = last and (date.fromisoformat(day) - date.fromisoformat(last)).days <= TWIN_DAYS
            pr = _price(idx, H, A, day)
            if pr and not twin:
                out.append({"day": day, "league": league, "season": season, "p": (H, A),
                            "f": (s.get(H), s.get(A)), "price": (pr[H][0], pr[A][0]), "won": (pr[H][1], pr[A][1]),
                            "dec": not is_sets(league) and abs(r[7] - r[8]) == 1 and max(r[7], r[8]) >= 4,
                            "dec_win": (r[7] > r[8], r[8] > r[7])})
        for r in day_rows:
            s.add(r)
    return out, (k, mean, nk)


# ---------------------------------------------------------------- report

def _ok(f):
    return f["n"] >= MIN_MATCHES and f["avg"]


def report(rs, kinfo) -> str:
    k, mean, nk = kinfo
    out = ["DARTS PRESSURE + STAGE TESTS (Statorium results, Betfair last pre-play match prices)",
           f"matches with a Betfair price: {len(rs)} · both players {MIN_MATCHES}+ earlier matches: "
           f"{sum(1 for m in rs if _ok(m['f'][0]) and _ok(m['f'][1]))}", ""]

    # 1. clutch persistence: earlier rating -> this match's decider
    cells = defaultdict(lambda: [0, 0])
    for m in rs:
        if not m["dec"]:
            continue
        for i in (0, 1):
            f = m["f"][i]
            if f["dec_n"] < 15:
                continue
            c = f["clutch"]
            b = ("poor closer (under 45%)" if c < 0.45 else "average (45-55%)" if c <= 0.55 else
                 "good closer (over 55%)")
            cells[b][0] += 1
            cells[b][1] += m["dec_win"][i]
    out.append("1. UNDER THE COSH - do good closers keep winning deciding legs? (players with 15+ earlier deciders; "
               "rating shrunk toward 50%)")
    for b in ("poor closer (under 45%)", "average (45-55%)", "good closer (over 55%)"):
        n, w = cells.get(b, (0, 0))
        if n:
            out.append(f"  {b:26} next deciders: {n:>5} · won {w / n:.1%}")
    out.append("  (all three near 50% = deciders are a coin flip, no 'bottle'; a clear spread = pressure is a skill)")

    g = defaultdict(list)
    first_worlds = min((x["season"] for x in rs if is_worlds(x["league"])), default=None)
    for m in rs:
        f0, f1 = m["f"]
        if not (_ok(f0) and _ok(f1)):
            continue
        for i in (0, 1):
            me, op, price, won = m["f"][i], m["f"][1 - i], m["price"][i], m["won"][i]
            if not (1.01 <= price <= CAP):
                continue
            b = (m["day"], price, won)
            close = 1.6 <= min(m["price"]) and max(m["price"]) <= 2.6
            fav = price < m["price"][1 - i]
            if me["dec_n"] >= 15 and op["dec_n"] >= 15:
                gap = me["clutch"] - op["clutch"]
                if gap >= 0.05:
                    g["clutch: better closer (any price)"].append(b)
                    if close:
                        g["clutch: better closer, close match"].append(b)
                    if gap >= 0.10:
                        g["clutch: closer 10pts+ better"].append(b)
                    g["clutch: better closer as underdog" if not fav else "clutch: better closer as favourite"].append(b)
            stage_match = not is_floor(m["league"])
            if stage_match and me["stage_gap"] is not None and op["stage_gap"] is not None:
                sg = me["stage_gap"] - op["stage_gap"]
                if sg >= 2:
                    g["stage: better on stage by 2+ pts"].append(b)
                    if not fav:
                        g["stage: ... and underdog"].append(b)
                if sg >= 4:
                    g["stage: better on stage by 4+ pts"].append(b)
            if me["adj"] and op["adj"] and me["avg"] and op["avg"]:
                raw, adj = me["avg"] - op["avg"], me["adj"] - op["adj"]
                if adj >= 1 and raw <= 0:
                    g["padded: better adjusted avg, worse raw avg"].append(b)
                if adj - raw >= 1:
                    g["padded: adjusted gap 1+ pts better than raw"].append(b)
            if is_worlds(m["league"]) and first_worlds and m["season"] != first_worlds:
                if True:
                    me_deb, op_deb = _debut(me, m), _debut(op, m)
                    if op_deb and not me_deb:
                        g["worlds: experienced v debutant"].append(b)
                        g["worlds: experienced v debutant, " + ("fav" if fav else "dog")].append(b)
                    if me_deb and not op_deb:
                        g["worlds: debutant v experienced"].append(b)
    out.append("")
    out.append("RULES - back the player at his last pre-play price:")
    order = ["clutch: better closer (any price)", "clutch: better closer, close match", "clutch: closer 10pts+ better",
             "clutch: better closer as favourite", "clutch: better closer as underdog", "",
             "stage: better on stage by 2+ pts", "stage: better on stage by 4+ pts", "stage: ... and underdog", "",
             "padded: better adjusted avg, worse raw avg", "padded: adjusted gap 1+ pts better than raw", "",
             "worlds: experienced v debutant", "worlds: experienced v debutant, fav",
             "worlds: experienced v debutant, dog", "worlds: debutant v experienced"]
    for key in order:
        out.append(_show(key, g.get(key, [])) if key else "")
    out.insert(out.index("RULES - back the player at his last pre-play price:"),
               f"3. PADDED AVERAGES: k = {k:+.3f} (each point the opponent's average is below {mean:.1f} changes "
               f"your average by {-k:+.3f}; from {nk} player-matches before {SPLIT}). Near 0 = no padding.\n")
    out += model_report(rs)
    return "\n".join(out)


def _debut(f, m) -> bool:
    """No World Championship in an EARLIER season (earlier rounds of this one don't count)."""
    return not (f["worlds_before"] - {m["season"]})


def _x(me, op, m, i):
    sg = (me["stage_gap"] - op["stage_gap"]) / 5 if (me["stage_gap"] is not None and op["stage_gap"] is not None
                                                    and not is_floor(m["league"])) else 0.0
    deb = float(_debut(op, m)) - float(_debut(me, m)) if is_worlds(m["league"]) else 0.0
    p = (1 / m["price"][i]) / (1 / m["price"][0] + 1 / m["price"][1])
    return [_logit(p), (me["clutch"] - op["clutch"]) * 5, sg, ((me["adj"] - op["adj"]) - (me["avg"] - op["avg"])) / 5,
            deb]


FEATS = ["market", "clutch gap x5", "stage gap/5 (stage matches)", "adjusted-minus-raw avg gap/5",
         "worlds debut (opp debutant +1)"]


def model_report(rs) -> list[str]:
    out = ["", f"MODEL - market + all four factors, learnt before {SPLIT}, judged {SPLIT} onwards"]
    X, y, test = [], [], []
    for m in rs:
        f0, f1 = m["f"]
        if not (_ok(f0) and _ok(f1) and f0["adj"] and f1["adj"]):
            continue
        x = _x(f0, f1, m, 0)
        if m["day"] < SPLIT:
            X.append([1.0] + x)
            y.append(m["won"][0])
        else:
            test.append(m)
    if len(X) < 300 or not test:
        return out + [f"  not enough data (train {len(X)}, test {len(test)})"]
    # a factor that barely varies (e.g. no padding found -> adjusted = raw) gets a silly weight: leave it out
    keep = [True]
    for j in range(1, len(X[0])):
        col = [r[j] for r in X]
        mu = sum(col) / len(col)
        keep.append((sum((c - mu) ** 2 for c in col) / len(col)) ** 0.5 > 0.01)
    X = [[v if k else 0.0 for v, k in zip(r, keep)] for r in X]
    w = _fit(X, y, ridge=1.0)
    w = [v if k else 0.0 for v, k in zip(w, keep)]
    out.append(f"  trained on {len(X)}: const {w[0]:+.2f} · " + " · ".join(
        f"{n} {v:+.2f}" if k else f"{n} (left out - hardly varies)" for n, v, k in zip(FEATS, w[1:], keep[1:])))
    out.append("  (market about +1 and the rest near 0 = the market already prices it)")
    ll = defaultdict(float)
    g = defaultdict(list)
    n = 0
    for m in test:
        f0, f1 = m["f"]
        x = _x(f0, f1, m, 0)
        z = sum(a * b for a, b in zip(w, [1.0] + x))
        p0 = 1 / (1 + math.exp(-max(-30, min(30, z))))
        pm = 1 / (1 + math.exp(-x[0]))
        r = m["won"][0]
        ll["model"] -= math.log(max(1e-9, p0 if r else 1 - p0))
        ll["market"] -= math.log(max(1e-9, pm if r else 1 - pm))
        n += 1
        for i, p in ((0, p0), (1, 1 - p0)):
            price = m["price"][i]
            if 1.01 <= price <= CAP:
                for edge in (1.03, 1.05, 1.10):
                    if p * price >= edge:
                        g[f"model edge {edge:.2f}"].append((m["day"], price, m["won"][i]))
    out.append(f"  test matches {n} · log loss: model {ll['model'] / n:.4f} v market {ll['market'] / n:.4f} "
               f"(lower = better)")
    for key in sorted(g):
        out.append(_show(key, g[key]))
    return out


def run(db) -> str:
    rs, kinfo = rows(db)
    if not rs:
        return "No Statorium matches with Betfair prices yet."
    return report(rs, kinfo)
