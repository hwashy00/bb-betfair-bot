"""Darts ANGLE MINER - thousands of rules, tested honestly. Read-only on darts.sqlite; writes a report file.

Rows: both players of every Statorium match that has a Betfair match-odds price (last pre-play - roughly what
backing late / at the off gets). Every feature uses Statorium matches on EARLIER days only; a match whose pair also
played in the previous TWIN_DAYS days is skipped (possible duplicate record - the leak we found before).

Rules: one or two conditions (each feature's top/bottom 10% / 20% on the LEARN years), inside a segment (all,
favourite, underdog, event type, format, price band). Back every player the rule picks.

Three periods:
  LEARN    2019-2023 - a rule must pass here first: n >= 100, A/E >= 1.05, z >= 3
  CHECK    2024-2025 - and again on years it never saw: n >= 40, A/E >= 1.03, z >= 1.5
  LOCKED   2026      - shown only for survivors, never used to choose
LUCK CHECK: the same search on shuffled results (shuffled within year x price band, so prices stay real) -
how many rules 'pass' by pure luck. Real survivors well above the shuffled count = something real."""
from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

import numpy as np

from .dartself import norm
from .dartsmkt import COMM
from .dartspress import _bf, _price, is_floor, is_sets, is_worlds

TWIN_DAYS = 2
CAP = 15.0
LEARN_END, CHECK_END = "2024-01-01", "2026-01-01"
LEARN = {"n": 100, "ae": 1.05, "z": 3.0}
CHECK = {"n": 40, "ae": 1.03, "z": 1.5}
QS = (0.10, 0.20)
LEG_SLOPE = 0.067          # leg-win chance per point of average gap (leg model: 0.335 per 5 points)
HOLD0 = 0.507              # leg model: an average player throwing first holds 62.4%
MAX_N = 150                # 'best v best' luck test: rules need this many bets over 2019-2025


def _st(db):
    from .dartsstat import ensure
    ensure(db)
    return db.execute("""SELECT day, league, home, away, score_h, score_a, legs, avg_h, avg_a, coacc_h, coacc_a,
                                s180_h, s180_a FROM st_match WHERE day != '' ORDER BY day, match_id""").fetchall()


class P:
    """One player's running numbers (all from earlier days)."""
    __slots__ = ("n", "al", "alw", "as_", "asw", "co", "cow", "s", "sl", "st", "stw", "fl", "flw", "dn", "dw",
                 "last", "recent", "fin", "finw", "wed", "oth", "othw")

    def __init__(self):
        self.n = 0
        self.al = self.alw = self.as_ = self.asw = self.co = self.cow = self.s = self.sl = 0.0
        self.st = self.stw = self.fl = self.flw = self.dn = self.dw = 0.0
        self.fin = self.finw = 0.0
        self.wed = {}            # Worlds edition -> [average sum, matches]
        self.oth = self.othw = 0.0
        self.last = None
        self.recent = deque()


def _feat(p: P, day: str):
    d0 = date.fromisoformat(day)
    while p.recent and (d0 - p.recent[0]).days > 14:
        p.recent.popleft()
    long_ = p.al / p.alw if p.alw else None
    return {"avg": long_, "form": (p.as_ / p.asw - long_) if p.asw and long_ else None,
            "co": p.co / p.cow if p.cow >= 5 else None, "s180": p.s / p.sl if p.sl >= 30 else None,
            "stage": (p.st / p.stw - p.fl / p.flw) if p.stw >= 5 and p.flw >= 5 else None,
            "clutch": (p.dw + 4) / (p.dn + 8), "rest": min(60, (d0 - p.last).days) if p.last else None,
            "busy": len(p.recent), "n": p.n, "fin": (p.fin / (p.finw + 5)) if p.finw else 0.0,
            "worlds": _worlds_gap(p, day)}


def _worlds_gap(p: P, day: str):
    """His average at EARLIER Worlds (finished editions) minus his recent average elsewhere; None under 4 matches."""
    from .dartsworlds import edition
    ed = edition(day)
    s_, n_ = 0.0, 0
    for e, (a, k) in p.wed.items():
        if e < ed:
            s_, n_ = s_ + a, n_ + k
    if n_ < 4 or not p.othw:
        return None
    return s_ / n_ - p.oth / p.othw


def _upd(p: P, r, home: bool):
    day, league, *_ = r
    sh, sa, legs = r[4], r[5], r[6]
    avg = r[7] if home else r[8]
    co = r[9] if home else r[10]
    s = r[11] if home else r[12]
    p.n += 1
    dl, ds, d20, d30 = 0.5 ** (1 / 40), 0.5 ** (1 / 3), 0.5 ** (1 / 20), 0.5 ** (1 / 30)
    if avg:
        if is_worlds(league):
            from .dartsworlds import edition
            w = p.wed.setdefault(edition(day), [0.0, 0])
            w[0] += avg
            w[1] += 1
        else:
            p.oth, p.othw = p.oth * dl + avg, p.othw * dl + 1
        p.al, p.alw = p.al * dl + avg, p.alw * dl + 1
        p.as_, p.asw = p.as_ * ds + avg, p.asw * ds + 1
        if is_floor(league):
            p.fl, p.flw = p.fl * d30 + avg, p.flw * d30 + 1
        else:
            p.st, p.stw = p.st * d30 + avg, p.stw * d30 + 1
    if co:
        p.co, p.cow = p.co * d20 + co, p.cow * d20 + 1
    nl = legs or ((sh or 0) + (sa or 0))
    if s is not None and nl and not is_sets(league):
        p.s, p.sl = p.s * d20 + s, p.sl * d20 + nl
    if sh is not None and sa is not None and not is_sets(league) and abs(sh - sa) == 1 and max(sh, sa) >= 4:
        p.dn += 1
        p.dw += 1 if (sh > sa) == home else 0
    # finishing: legs won beyond what the two averages say (legs formats) - the clinical-finisher factor
    op_avg = r[8] if home else r[7]
    if avg and op_avg and sh is not None and sa is not None and not is_sets(league) and (sh + sa) > 0:
        share = (sh if home else sa) / (sh + sa)
        exp_share = 1 / (1 + math.exp(-LEG_SLOPE * (avg - op_avg)))
        p.fin, p.finw = p.fin * d20 + (share - exp_share), p.finw * d20 + 1
    d0 = date.fromisoformat(day)
    p.last = d0
    p.recent.append(d0)


FEATURES = ["avg_gap", "form_gap", "my_form", "co_gap", "s180_gap", "stage_gap", "clutch_gap", "rest_gap", "my_rest",
            "busy_gap", "h2h", "exp_gap", "fin_gap", "model_edge", "steam", "my_worlds", "worlds_gap"]


def _bf_open(db, st_names):
    """(frozenset(statorium pair), day) -> {name: (last pre-play price, won, opening price)}."""
    from .dartself import name_map
    rows = defaultdict(list)
    for mid, day, name, pre, won, opn in db.execute(
            """SELECT m.market_id, m.day, r.name, r.pre, r.won, r.open FROM dbf m JOIN dbf_run r USING (market_id)
               WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%' AND r.won IN (0, 1)"""):
        rows[mid].append((day, norm(name), pre, won, opn))
    nm = name_map({x[1] for rs in rows.values() for x in rs}, st_names)
    idx = {}
    for rs in rows.values():
        if len(rs) != 2 or not rs[0][2] or not rs[1][2] or rs[0][3] + rs[1][3] != 1:
            continue
        a, b = nm.get(rs[0][1], rs[0][1]), nm.get(rs[1][1], rs[1][1])
        idx[(frozenset((a, b)), rs[0][0])] = {a: (rs[0][2], rs[0][3], rs[0][4]), b: (rs[1][2], rs[1][3], rs[1][4])}
    return idx


def _ours(fm, fo, n, sets):
    """Leg model (averages only - the structural part) + exact format simulator -> our match chance."""
    from .dartssim import match_dist, p_win
    hm = 1 / (1 + math.exp(-(HOLD0 + 5 * LEG_SLOPE * (fm["avg"] - fo["avg"]) / 5)))
    ho = 1 / (1 + math.exp(-(HOLD0 + 5 * LEG_SLOPE * (fo["avg"] - fm["avg"]) / 5)))
    return p_win(match_dist(hm, ho, n, sets))


def _lg(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def collect(db):
    st = _st(db)
    idx = _bf_open(db, {norm(r[2]) for r in st} | {norm(r[3]) for r in st})
    ps = defaultdict(P)
    h2h = defaultdict(lambda: [0, 0])  # frozenset -> [meetings, wins of the alphabetically-first player]
    last_pair = {}
    out = []
    i = 0
    while i < len(st):
        j = i
        while j < len(st) and st[j][0] == st[i][0]:
            j += 1
        for r in st[i:j]:
            day, league, h, a, sh, sa = r[:6]
            H, A = norm(h), norm(a)
            if sh is None or sa is None or sh == sa:
                continue
            key = frozenset((H, A))
            lp = last_pair.get(key)
            if lp and (date.fromisoformat(day) - date.fromisoformat(lp)).days <= TWIN_DAYS:
                continue
            pr = _price(idx, H, A, day)
            if not pr:
                continue
            fh, fa = _feat(ps[H], day), _feat(ps[A], day)
            if fh["n"] < 15 or fa["n"] < 15 or not fh["avg"] or not fa["avg"]:
                continue
            n = max(sh, sa)
            sets = is_sets(league)
            tier = "floor" if is_floor(league) else "worlds" if is_worlds(league) else (
                "tv" if (league or "").lower().startswith("pdc") else "euro")
            fmt = "sets" if sets else "short" if n <= 6 else "long"
            hh = h2h[key]
            first = min(H, A)
            ok_fmt = (sets and 2 <= n <= 7) or (not sets and 3 <= n <= 20)
            p_h = _ours(fh, fa, n, sets) if ok_fmt else None
            ih, ia = 1 / pr[H][0], 1 / pr[A][0]
            mk_h = ih / (ih + ia)
            for me, op, fm, fo in ((H, A, fh, fa), (A, H, fa, fh)):
                price, won, opn = pr[me]
                if not price or not (1.01 <= price <= CAP):
                    continue
                ours = (p_h if me == H else 1 - p_h) if p_h is not None else None
                mk = mk_h if me == H else 1 - mk_h
                edge = _lg(ours) - _lg(mk) if ours is not None else math.nan
                steam = math.log(opn / price) if opn and opn > 1 else math.nan  # + = shortened open -> off
                g = lambda k, fm=fm, fo=fo: (fm[k] - fo[k]) if fm[k] is not None and fo[k] is not None else math.nan
                mine_w = hh[1] if me == first else hh[0] - hh[1]
                out.append((day, tier, fmt, price, won, pr[op][0], [
                    fm["avg"] - fo["avg"], g("form"), fm["form"] if fm["form"] is not None else math.nan,
                    g("co"), g("s180"), g("stage") if tier != "floor" else math.nan, g("clutch"), g("rest"),
                    fm["rest"] if fm["rest"] is not None else math.nan, fm["busy"] - fo["busy"],
                    (mine_w / hh[0] - 0.5) if hh[0] >= 3 else math.nan, math.log(fm["n"] / fo["n"]),
                    fm["fin"] - fo["fin"], edge, steam,
                    fm["worlds"] if fm["worlds"] is not None else math.nan, g("worlds")]))
        for r in st[i:j]:
            day, league, h, a, sh, sa = r[:6]
            H, A = norm(h), norm(a)
            _upd(ps[H], r, True)
            _upd(ps[A], r, False)
            last_pair[frozenset((H, A))] = day
            if sh is not None and sa is not None and sh != sa:
                hh = h2h[frozenset((H, A))]
                hh[0] += 1
                hh[1] += int((sh > sa) == (H == min(H, A)))
        i = j
    return out


# ---------------------------------------------------------------- mining

def _arrays(rows, worlds: bool = False):
    day = np.array([r[0] for r in rows])
    price = np.array([r[3] for r in rows], dtype=float)
    won = np.array([r[4] for r in rows], dtype=float)
    opp = np.array([r[5] for r in rows], dtype=float)
    X = np.array([r[6] for r in rows], dtype=float)
    seg = {"all": np.ones(len(rows), bool), "fav": price < opp, "dog": price > opp}
    for t in ("floor", "euro", "tv", "worlds"):
        seg[t] = np.array([r[1] == t for r in rows])
    for f in ("short", "long", "sets"):
        seg[f] = np.array([r[2] == f for r in rows])
    seg["odds-on"] = price < 1.5
    seg["1.5-2.5"] = (price >= 1.5) & (price < 2.5)
    seg["2.5-5"] = (price >= 2.5) & (price < 5)
    seg["5+"] = price >= 5
    if worlds:  # periods by edition (a Worlds runs Dec-Jan): learn <= 2023, check 2024-25, locked 2026 on
        from .dartsworlds import edition
        eds = np.array([edition(d) for d in day])
        period = np.where(eds <= 2023, 0, np.where(eds <= 2025, 1, 2))
        years = eds
        seg["early (to 26 Dec)"] = np.array([d[5:7] == "12" and int(d[8:10]) <= 26 for d in day])
        seg["late (27 Dec on)"] = ~seg["early (to 26 Dec)"]
    else:
        period = np.where(day < LEARN_END, 0, np.where(day < CHECK_END, 1, 2))
        years = np.array([int(d[:4]) for d in day])
    return day, price, won, X, seg, period, years


def conditions(X, period, min_rows: int = 300):
    out = []
    learn = period == 0
    for k, name in enumerate(FEATURES):
        col = X[:, k]
        ok = ~np.isnan(col) & learn
        if ok.sum() < min_rows:
            continue
        for q in QS:
            hi, lo = np.quantile(col[ok], 1 - q), np.quantile(col[ok], q)
            if hi > lo:
                with np.errstate(invalid="ignore"):
                    out.append((f"{name} top {q:.0%}", k, col >= hi))
                    out.append((f"{name} bottom {q:.0%}", k, col <= lo))
    return out


def rules(conds, seg, pair_segs=("all", "fav", "dog", "floor", "euro", "tv")):
    single_segs = list(seg)
    pair_segs = [x for x in pair_segs if x in seg]
    out = []
    for name, _, m in conds:
        for s in single_segs:
            out.append((f"{name} | {s}", m & seg[s]))
    for i in range(len(conds)):
        for j in range(i + 1, len(conds)):
            if conds[i][1] == conds[j][1]:
                continue
            m = conds[i][2] & conds[j][2]
            for s in pair_segs:
                out.append((f"{conds[i][0]} AND {conds[j][0]} | {s}", m & seg[s]))
    return out


def _stats(m, won, inv, var, pnl):
    n = int(m.sum())
    if not n:
        return n, 0.0, 0.0, 0.0
    w, e, v = float(won[m].sum()), float(inv[m].sum()), float(var[m].sum())
    return n, w / e if e else 0.0, (w - e) / math.sqrt(v) if v else 0.0, float(pnl[m].sum()) / n


def search(R, won, price, period, keep_top: int = 0, learn=None, check=None, max_n=None):
    """-> (rules passing LEARN, rules passing LEARN + CHECK, best z over 2019-2025 [, top rules by that z])."""
    learn, check, max_n = learn or LEARN, check or CHECK, max_n or MAX_N
    inv = 1 / price
    var = inv * (1 - inv)
    pnl = np.where(won > 0, (price - 1) * (1 - COMM), -1.0)
    p0, p1, p01 = period == 0, period == 1, period <= 1
    learn_pass, both, top = [], [], []
    best = -9.0
    for name, m in R:
        n, ae, z, _ = _stats(m & p0, won, inv, var, pnl)
        if n >= learn["n"] and ae >= learn["ae"] and z >= learn["z"]:
            learn_pass.append(name)
            n1, ae1, z1, _ = _stats(m & p1, won, inv, var, pnl)
            if n1 >= check["n"] and ae1 >= check["ae"] and z1 >= check["z"]:
                both.append(name)
        nn, _, zz, _ = _stats(m & p01, won, inv, var, pnl)
        if nn >= max_n:
            best = max(best, zz)
            if keep_top:
                top.append((zz, name))
    if keep_top:
        top.sort(reverse=True)
        return learn_pass, both, best, top[:keep_top]
    return learn_pass, both, best


def shuffled(won, price, years, rng):
    """Results shuffled within year x price band - prices stay real, any link to the features is broken."""
    out = won.copy()
    band = np.digitize(price, [1.3, 1.6, 2.0, 2.5, 3.5, 5.0, 8.0])
    for y in np.unique(years):
        for b in np.unique(band):
            ix = np.where((years == y) & (band == b))[0]
            if len(ix) > 1:
                out[ix] = out[rng.permutation(ix)]
    return out


WORLDS_LEARN = {"n": 40, "ae": 1.10, "z": 2.5}
WORLDS_CHECK = {"n": 15, "ae": 1.05, "z": 1.0}
WORLDS_MAX_N = 60


def run(db, shuffles: int = 20, out_path: Path | None = None, worlds: bool = False) -> str:
    t0 = time.time()
    rows = collect(db)
    if worlds:
        rows = [r for r in rows if r[1] == "worlds"]
    if len(rows) < (400 if worlds else 2000):
        return f"DARTS MINER: only {len(rows)} priced player-matches - not enough"
    day, price, won, X, seg, period, years = _arrays(rows, worlds)
    if worlds:
        for k in ("floor", "euro", "tv", "worlds", "short", "long", "sets"):
            seg.pop(k, None)
    lim = dict(learn=WORLDS_LEARN, check=WORLDS_CHECK, max_n=WORLDS_MAX_N) if worlds else {}
    conds = conditions(X, period, min_rows=80 if worlds else 300)
    R = rules(conds, seg, ("all", "fav", "dog", "early (to 26 Dec)", "late (27 Dec on)") if worlds else
              ("all", "fav", "dog", "floor", "euro", "tv"))
    t1 = time.time()
    learn_pass, both, best, top = search(R, won, price, period, keep_top=15, **lim)
    rng = np.random.default_rng(7)
    luck = [search(R, shuffled(won, price, years, rng), price, period, **lim) for _ in range(shuffles)]
    lp_avg = sum(len(a) for a, _, _ in luck) / max(1, shuffles)
    b_avg = sum(len(b) for _, b, _ in luck) / max(1, shuffles)
    b_max = max((len(b) for _, b, _ in luck), default=0)
    lbest = sorted(x for _, _, x in luck)
    beat = sum(1 for x in lbest if best > x) / max(1, len(lbest))
    p95 = lbest[int(0.95 * (len(lbest) - 1))] if lbest else 0.0
    inv = 1 / price
    var = inv * (1 - inv)
    pnl = np.where(won > 0, (price - 1) * (1 - COMM), -1.0)
    lp = lim.get("learn", LEARN)
    out = ["⛏ DARTS ANGLE MINER (match odds, last pre-play prices)" + (
               " - WORLD CHAMPIONSHIP ONLY (learn = Worlds up to 2023, check = 2024-25, locked = 2026 on)"
               if worlds else ""),
           f"player-matches: {len(rows)} (learn {int((period == 0).sum())} · check {int((period == 1).sum())} · "
           f"locked 2026 {int((period == 2).sum())}) · {len(conds)} conditions · {len(R)} rules tested",
           f"LEARN pass (n>={lp['n']}, A/E>={lp['ae']}, z>={lp['z']:g}): {len(learn_pass)} rules · "
           f"by luck on shuffled results: {lp_avg:.1f} on average",
           f"pass LEARN + CHECK: {len(both)} rules · by luck: {b_avg:.1f} on average (worst shuffle {b_max})",
           ("  -> survivors are mostly LUCK (no more than shuffled results give)" if len(both) <= max(b_avg * 2, b_max)
            else "  -> MORE survivors than luck gives - worth a look, but check the LOCKED 2026 column"),
           f"BEST v BEST: best real rule over 2019-2025 z {best:+.1f} · best rule on shuffled results: 95% of runs "
           f"under {p95:+.1f} · real best beats {beat:.0%} of shuffled bests",
           ("  -> the best real rules are BETTER than luck produces - see TOP RULES and their LOCKED 2026 results"
            if beat >= 0.95 else "  -> the best real rules are no better than the best luck produces"), ""]
    names = dict(R)
    ranked = []
    for nm in both:
        m = names[nm]
        s1 = _stats(m & (period == 1), won, inv, var, pnl)
        s2 = _stats(m & (period == 2), won, inv, var, pnl)
        s0 = _stats(m & (period == 0), won, inv, var, pnl)
        yrs = " ".join(f"{y % 100}:{_stats(m & (years == y), won, inv, var, pnl)[1]:.2f}" for y in range(2019, 2028)
                       if (m & (years == y)).sum() >= 10)
        ranked.append((s1[2], nm, s0, s1, s2, yrs))
    ranked.sort(reverse=True)
    if ranked:
        out.append("SURVIVORS (best on the CHECK years first) - learn / check / LOCKED 2026: n, A/E, ROI")
    for _, nm, s0, s1, s2, yrs in ranked[:40]:
        lock = f"{s2[0]} A/E {s2[1]:.2f} ROI {s2[3]:+.0%}" if s2[0] else "no 2026 bets"
        out.append(f"• {nm}\n    learn {s0[0]} A/E {s0[1]:.2f} ROI {s0[3]:+.0%} · check {s1[0]} A/E {s1[1]:.2f} "
                   f"ROI {s1[3]:+.0%} · LOCKED {lock}\n    by year {yrs}")
    if not ranked:
        out.append("No rule passed both periods.")
    out.append("")
    out.append("TOP RULES by z over 2019-2025 (chosen WITHOUT 2026) - then their LOCKED 2026 result:")
    locked_ok = 0
    for zz, nm in top:
        m = names[nm]
        s01 = _stats(m & (period <= 1), won, inv, var, pnl)
        s2 = _stats(m & (period == 2), won, inv, var, pnl)
        if s2[0] and s2[1] > 1.0:
            locked_ok += 1
        lock = f"{s2[0]} A/E {s2[1]:.2f} ROI {s2[3]:+.0%}" if s2[0] else "no 2026 bets"
        out.append(f"• z {zz:+.1f} · {nm}\n    2019-25 {s01[0]} A/E {s01[1]:.2f} ROI {s01[3]:+.0%} · LOCKED 2026 {lock}")
    if top:
        out += ["", f"VERDICT: {locked_ok} of the top {len(top)} rules were still above their price in the locked 2026 "
                    "year (by luck you'd expect about half). " +
                ("Worth paper-testing the ones that held up." if beat >= 0.95 and locked_ok >= 0.7 * len(top) else
                 "Not strong enough to bet - treat as leads at most.")]
    out.append(f"\n(collect {t1 - t0:.0f}s · search + {shuffles} luck runs {time.time() - t1:.0f}s)")
    text = "\n".join(out)
    if out_path:
        out_path.write_text(text)
    return text
