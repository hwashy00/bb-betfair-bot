"""Darts HIGHEST CHECKOUT markets backtest (Betfair historic side markets, dartsbfdl --extra --alltypes).

Harry's idea: the player with the LOWER 3-dart average but HIGHER checkout % is value to have the higher checkout.
(Weaker scorers are left on bigger finishes more often - more chances at a 100+ checkout.)

Player form from Statorium matches on EARLIER days only (weighted to recent, half-life HL matches, needs MIN
matches), twin guard: a Statorium record of the same pair within 2 days of a Betfair match is held back.
Checkout % of 0 and highest checkout of 0 count as 'not recorded'.
Prices: last pre-play price. Only markets settled with exactly one winner (void ones dropped)."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date

from .darts180 import _show
from .dartself import norm

HL = 20
MIN = 10
TWIN_DAYS = 2
CAP = 15.0
SPLIT = "2024-01-01"


def is_hco(name: str) -> bool:
    ml = (name or "").lower()
    return ("highest checkout" in ml and "180" not in ml and "win" not in ml and "&" not in ml
            and "score" not in ml)


def markets(db):
    """One dict per Betfair event with a highest-checkout market: players, day, match-odds prices, HC runners."""
    mo = {}
    for ev, day, name, pre in db.execute(
            """SELECT m.event_id, m.day, r.name, r.pre FROM dbf m JOIN dbf_run r USING (market_id)
               WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%'"""):
        mo.setdefault(ev, {"day": day, "runners": []})["runners"].append((name, pre))
    per = defaultdict(list)
    names = {}
    for mid, ev, mname, rname, won, pre in db.execute(
            """SELECT m.market_id, m.event_id, m.market, r.name, r.won, r.pre FROM dbf m JOIN dbf_run r
               USING (market_id) WHERE m.market LIKE '%heckout%' AND r.won IN (0, 1)"""):
        if not is_hco(mname):
            continue
        names[mid] = mname
        per[(ev, mid)].append({"runner": rname, "won": won, "pre": pre})
    out, seen = [], set()
    for (ev, mid), rs in per.items():
        if ev not in mo or ev in seen or sum(r["won"] for r in rs) != 1:
            continue
        if any((r["runner"] or "").lower().startswith(("over", "under")) for r in rs):
            continue  # line markets: not head-to-head
        m = mo[ev]["runners"]
        if len(m) != 2 or not m[0][1] or not m[1][1]:
            continue
        seen.add(ev)
        out.append({"event": ev, "day": mo[ev]["day"], "market": names[mid], "p": [norm(m[0][0]), norm(m[1][0])],
                    "mo": [m[0][1], m[1][1]], "hc": rs})
    return out


def _st(db):
    from .dartsstat import ensure
    ensure(db)
    return db.execute("""SELECT day, home, away, avg_h, avg_a, coacc_h, coacc_a, co100_h, co100_a, hco_h, hco_a,
                                score_h, score_a, legs FROM st_match WHERE day != '' ORDER BY day""").fetchall()


def attach(ms, st):
    """m['f'] = per-player form [{avg, co, c100, hco, big, n}] from earlier days (twin-guarded)."""
    dec = 0.5 ** (1 / HL)
    acc = defaultdict(lambda: defaultdict(float))
    n = defaultdict(int)
    pairs = defaultdict(list)
    for m in ms:
        pairs[frozenset(m["p"])].append(m["day"])

    def key(r):
        days = pairs.get(frozenset((norm(r[1]), norm(r[2]))))
        day = r[0]
        if days:
            d0 = date.fromisoformat(r[0])
            later = [d for d in days if 0 <= (date.fromisoformat(d) - d0).days <= TWIN_DAYS]
            if later:
                day = max(day, max(later))
        return day

    def add(name, field, v, w_field):
        a = acc[name]
        a[field] = a[field] * dec + v
        a[w_field] = a[w_field] * dec + 1

    events = [(m["day"], 0, i) for i, m in enumerate(ms)] + [(key(r), 1, j) for j, r in enumerate(st)]
    events.sort()
    out = [dict(m) for m in ms]
    for _, kind, k in events:
        if kind == 0:
            f = []
            for p in out[k]["p"]:
                a = acc.get(p, {})
                g = lambda s, w: a[s] / a[w] if a and a.get(w) else None
                f.append({"avg": g("avg", "avg_w"), "co": g("co", "co_w"), "c100": g("c100", "c100_w"),
                          "hco": g("hco", "hco_w"), "big": g("big", "hco_w"), "n": n[p]})
            out[k]["f"] = f
            continue
        _, h, aw, ah, aa, ch, ca, ph, pa, hh, ha, gh, ga, lg = st[k]
        legs = lg or ((gh or 0) + (ga or 0))
        for name, avg, co, c100, hco in ((norm(h), ah, ch, ph, hh), (norm(aw), aa, ca, pa, ha)):
            n[name] += 1
            if avg:
                add(name, "avg", avg, "avg_w")
            if co:
                add(name, "co", co, "co_w")
            if c100 is not None and legs:
                add(name, "c100", c100 / legs, "c100_w")
            if hco:
                add(name, "hco", hco, "hco_w")
                acc[name]["big"] = acc[name]["big"] * dec + (1.0 if hco >= 100 else 0.0)
    return out


def _runner(m, r):
    nr = norm(r["runner"])
    if nr in ("tie", "draw", "the draw"):
        return "tie"
    return 0 if nr == m["p"][0] else 1 if nr == m["p"][1] else None


def _ready(m) -> bool:
    return all(x["n"] >= MIN and x["avg"] and x["co"] for x in m["f"])


# ---------------------------------------------------------------- simple logistic (Newton)

def _logit(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _fit(X, y, iters=25, ridge=1e-3):
    k = len(X[0])
    w = [0.0] * k
    for _ in range(iters):
        g = [0.0] * k
        H = [[ridge if i == j else 0.0 for j in range(k)] for i in range(k)]
        for x, t in zip(X, y):
            z = sum(a * b for a, b in zip(w, x))
            p = 1 / (1 + math.exp(-max(-30, min(30, z))))
            for i in range(k):
                g[i] += (t - p) * x[i]
                for j in range(k):
                    H[i][j] += p * (1 - p) * x[i] * x[j]
        # solve H d = g (Gaussian elimination)
        A = [row[:] + [gi] for row, gi in zip(H, g)]
        for c in range(k):
            piv = max(range(c, k), key=lambda r: abs(A[r][c]))
            A[c], A[piv] = A[piv], A[c]
            if abs(A[c][c]) < 1e-12:
                return w
            for r in range(k):
                if r != c:
                    f = A[r][c] / A[c][c]
                    A[r] = [a - f * b for a, b in zip(A[r], A[c])]
        d = [A[i][k] / A[i][i] for i in range(k)]
        w = [a + b for a, b in zip(w, d)]
        if max(abs(x) for x in d) < 1e-7:
            break
    return w


def _features(m, i, imp):
    a, b = m["f"][i], m["f"][1 - i]
    return [1.0, _logit(imp), (a["avg"] - b["avg"]) / 5, (a["co"] - b["co"]) / 5,
            ((a["c100"] or 0) - (b["c100"] or 0)) * 10, ((a["hco"] or 0) - (b["hco"] or 0)) / 20]


FEATURES = ["const", "market", "avg gap/5", "checkout% gap/5", "100+ per leg gap x10", "typical hco gap/20"]


# ---------------------------------------------------------------- report

def report(rows) -> str:
    out = ["DARTS HIGHEST CHECKOUT markets - last pre-play prices", ""]
    names = defaultdict(int)
    for m in rows:
        names[m["market"]] += 1
    out.append(f"events with a settled head-to-head highest checkout market: {len(rows)} · names: "
               + ", ".join(f"{k} ({v})" for k, v in sorted(names.items(), key=lambda x: -x[1])[:6]))
    g = defaultdict(list)
    for m in rows:
        players = [(r, _runner(m, r)) for r in m["hc"]]
        prices = {i: r["pre"] for r, i in players if i in (0, 1) and r["pre"]}
        mo_fav = 0 if m["mo"][0] < m["mo"][1] else 1
        for r, i in players:
            if not r["pre"] or not (1.01 <= r["pre"] <= CAP) or i is None:
                continue
            b = (m["day"], r["pre"], r["won"])
            if i == "tie":
                g["plain: TIE"].append(b)
                continue
            g["plain: every player"].append(b)
            if len(prices) == 2 and prices[i] != prices[1 - i]:
                g["plain: HC market favourite" if prices[i] < prices[1 - i] else "plain: HC market outsider"].append(b)
            g["plain: match-odds favourite" if i == mo_fav else "plain: match-odds underdog"].append(b)
            if not _ready(m):
                continue
            a, o = m["f"][i], m["f"][1 - i]
            da, dc = a["avg"] - o["avg"], a["co"] - o["co"]
            if da < 0 and dc > 0:
                g["RULE lower avg + higher checkout%"].append(b)
                if da <= -2 and dc >= 2:
                    g["RULE  avg 2+ lower, co 2+ pts higher"].append(b)
                if da <= -4 and dc >= 4:
                    g["RULE  avg 4+ lower, co 4+ pts higher"].append(b)
                if i != mo_fav:
                    g["RULE  ... and match-odds underdog"].append(b)
            if da < 0 and dc <= 0:
                g["check lower avg, NOT higher co%"].append(b)
            if dc > 0:
                g["other higher checkout% (any avg)"].append(b)
            if a["c100"] is not None and o["c100"] is not None and a["c100"] > o["c100"]:
                g["other more 100+ checkouts per leg"].append(b)
            if a["hco"] and o["hco"] and a["hco"] > o["hco"]:
                g["other higher typical highest checkout"].append(b)
            if a["big"] is not None and o["big"] is not None and a["big"] - o["big"] >= 0.1:
                g["other 100+ finish 10pts more often"].append(b)
    order = ["plain: every player", "plain: TIE", "plain: HC market favourite", "plain: HC market outsider",
             "plain: match-odds favourite", "plain: match-odds underdog", "RULE lower avg + higher checkout%",
             "RULE  avg 2+ lower, co 2+ pts higher", "RULE  avg 4+ lower, co 4+ pts higher",
             "RULE  ... and match-odds underdog", "check lower avg, NOT higher co%",
             "other higher checkout% (any avg)", "other more 100+ checkouts per leg",
             "other higher typical highest checkout", "other 100+ finish 10pts more often"]
    ready = sum(1 for m in rows if _ready(m))
    out += ["", f"events with both players' form ({MIN}+ earlier Statorium matches, average and checkout %): {ready}",
            "  (A/E = winners v what the price says; over 1 = value. z = how far from luck.)"]
    for k in order:
        if k in ("RULE lower avg + higher checkout%", "check lower avg, NOT higher co%"):
            out.append("")
        out.append(_show(k, g.get(k, [])))
    out += model_report(rows)
    return "\n".join(out)


def model_report(rows) -> list[str]:
    out = ["", f"MODEL - market price + form gaps, learnt before {SPLIT}, bets {SPLIT} onwards only"]
    train_X, train_y, test = [], [], []
    for m in rows:
        if not _ready(m):
            continue
        pr = {}
        for r in m["hc"]:
            i = _runner(m, r)
            if i is not None and r["pre"] and 1.01 <= r["pre"] <= 50:
                pr[i] = r
        if 0 not in pr or 1 not in pr:
            continue
        book = sum(1 / r["pre"] for r in pr.values())
        for i in (0, 1):
            imp = (1 / pr[i]["pre"]) / book
            x = _features(m, i, imp)
            if m["day"] < SPLIT:
                train_X.append(x)
                train_y.append(pr[i]["won"])
            else:
                test.append((m["day"], pr[i], x))
    if len(train_X) < 200 or not test:
        return out + [f"  not enough data (train {len(train_X)} runners, test {len(test)})"]
    w = _fit(train_X, train_y)
    out.append(f"  trained on {len(train_X)} runners: " + " · ".join(f"{n} {v:+.2f}" for n, v in zip(FEATURES, w)))
    out.append("  (market near +1 and the rest near 0 = the market already prices it; a clear +/- = the factor adds)")
    g = defaultdict(list)
    for day, r, x in test:
        p = 1 / (1 + math.exp(-sum(a * b for a, b in zip(w, x))))
        if not (1.01 <= r["pre"] <= CAP):
            continue
        for edge in (1.05, 1.10, 1.20):
            if p * r["pre"] >= edge:
                g[f"model edge {edge:.2f}"].append((day, r["pre"], r["won"]))
    for k in sorted(g):
        out.append(_show(k, g[k]))
    if not g:
        out.append("  no model bets")
    return out


def market_names(db) -> str:
    rows = db.execute("SELECT market, COUNT(*) FROM dbf WHERE market LIKE '%heckout%' GROUP BY 1 ORDER BY 2 DESC "
                      "LIMIT 12").fetchall()
    return "checkout market names seen: " + ", ".join(f"{n} ({c})" for n, c in rows)


def run(db) -> str:
    from .dartself import name_map
    rows = markets(db)
    if not rows:
        return ("No highest checkout markets in darts.sqlite.\n" + hc_report(hc_rows(db)) + "\n\n"
                + market_names(db))
    st = _st(db)
    nm = name_map({p for m in rows for p in m["p"]}, {norm(x) for r in st for x in (r[1], r[2])})
    for m in rows:
        old = m["p"]
        m["p"] = [nm.get(p, p) for p in old]
        for r in m["hc"]:
            nr = norm(r["runner"])
            if nr in old:
                r["runner"] = m["p"][old.index(nr)]
    return report(attach(rows, st)) + "\n" + hc_report(hc_rows(db)) + "\n\n" + market_names(db)


# ================================================================ Statorium-only test (no HC prices needed)
# Every Statorium match with both highest checkouts recorded: who got the higher one? Compared with the match odds
# (Betfair, matched by pair within 2 days) so we know how big an underdog each player was.

def hc_result(r):
    """1 home higher, 0 away higher, 0.5 equal, None if not recorded. A 0 only counts for a player who won no leg."""
    _, h, aw, ah, aa, ch, ca, ph, pa, hh, ha, gh, ga, lg = r
    if not hh and not ha:
        return None
    if not hh and (gh or 0) > 0 or not ha and (ga or 0) > 0:
        return None  # won legs but no checkout recorded -> missing
    hh, ha = hh or 0, ha or 0
    return 1.0 if hh > ha else 0.0 if ha > hh else 0.5


def _bf_index(db, st_names):
    """(frozenset(statorium-normed pair), day) -> {statorium-normed name: de-vigged match-win prob}."""
    from .dartself import name_map
    rows = defaultdict(list)
    for mid, day, name, pre in db.execute(
            """SELECT m.market_id, m.day, r.name, r.pre FROM dbf m JOIN dbf_run r USING (market_id)
               WHERE m.mtype='MATCH_ODDS' AND m.team=0 AND m.event NOT LIKE '%- test%' AND r.won IN (0, 1)"""):
        rows[mid].append((day, norm(name), pre))
    nm = name_map({x[1] for rs in rows.values() for x in rs}, st_names)
    idx = {}
    for rs in rows.values():
        if len(rs) != 2 or not rs[0][2] or not rs[1][2]:
            continue
        a, b = nm.get(rs[0][1], rs[0][1]), nm.get(rs[1][1], rs[1][1])
        ia, ib = 1 / rs[0][2], 1 / rs[1][2]
        idx[(frozenset((a, b)), rs[0][0])] = {a: ia / (ia + ib), b: ib / (ia + ib)}
    return idx


def _match_prob(idx, a, b, day):
    d0 = date.fromisoformat(day)
    for off in (0, -1, 1, -2, 2):
        hit = idx.get((frozenset((a, b)), (d0.fromordinal(d0.toordinal() + off)).isoformat()))
        if hit:
            return hit.get(a)
    return None


class Form:
    """Exponentially weighted player form (half-life HL matches) - same numbers as attach() uses."""

    def __init__(self):
        self.acc = defaultdict(lambda: defaultdict(float))
        self.n = defaultdict(int)

    def get(self, p):
        a = self.acc.get(p)
        g = lambda s, w: a[s] / a[w] if a and a.get(w) else None
        return {"avg": g("avg", "avg_w"), "co": g("co", "co_w"), "c100": g("c100", "c100_w"),
                "hco": g("hco", "hco_w"), "big": g("big", "hco_w"), "n": self.n[p]}

    def add(self, r):
        dec = 0.5 ** (1 / HL)
        _, h, aw, ah, aa, ch, ca, ph, pa, hh, ha, gh, ga, lg = r
        legs = lg or ((gh or 0) + (ga or 0))
        for name, avg, co, c100, hco in ((norm(h), ah, ch, ph, hh), (norm(aw), aa, ca, pa, ha)):
            a = self.acc[name]
            self.n[name] += 1
            for f, v, ok in (("avg", avg, bool(avg)), ("co", co, bool(co)),
                             ("c100", (c100 or 0) / legs if legs else 0, c100 is not None and bool(legs)),
                             ("hco", hco, bool(hco))):
                if ok:
                    a[f] = a[f] * dec + v
                    a[f + "_w"] = a[f + "_w"] * dec + 1
            if hco:
                a["big"] = a["big"] * dec + (1.0 if hco >= 100 else 0.0)


def live_hc(db):
    """(model fitted on every match, current Form) for the stats card."""
    rows, form = hc_rows(db, with_form=True)
    return fit_hc(rows), form


def hc_rows(db, with_form=False):
    """[(day, home, away, form_h, form_a, match prob home or None, result)] - form from EARLIER days only."""
    st = _st(db)
    idx = _bf_index(db, {norm(x) for r in st for x in (r[1], r[2])})
    form, out = Form(), []
    i = 0
    while i < len(st):
        day = st[i][0]
        j = i
        while j < len(st) and st[j][0] == day:
            j += 1
        for r in st[i:j]:
            res = hc_result(r)
            if res is None:
                continue
            h, a = norm(r[1]), norm(r[2])
            out.append((day, h, a, form.get(h), form.get(a), _match_prob(idx, h, a, day), res))
        for r in st[i:j]:
            form.add(r)
        i = j
    return (out, form) if with_form else out


def _ok(f):
    return f["n"] >= MIN and f["avg"] and f["co"]


def hc_x(fa, fb, pm):
    """Features for 'A gets the higher checkout' (no intercept: equal players -> 50/50)."""
    return [_logit(pm), (fa["avg"] - fb["avg"]) / 5, (fa["co"] - fb["co"]) / 5,
            ((fa["c100"] or 0) - (fb["c100"] or 0)) * 10, ((fa["hco"] or 0) - (fb["hco"] or 0)) / 20]


HC_FEATURES = ["match odds", "avg gap/5", "checkout% gap/5", "100+ per leg gap x10", "typical hco gap/20"]


def fit_hc(rows, before=None):
    """Weights + tie rate from rows with both players' form and match odds (ties left out of the fit)."""
    X, y, ties, n = [], [], 0, 0
    for day, h, a, fh, fa, pm, res in rows:
        if before and day >= before or pm is None or not (_ok(fh) and _ok(fa)):
            continue
        n += 1
        if res == 0.5:
            ties += 1
            continue
        X.append(hc_x(fh, fa, pm))
        y.append(res)
    if len(X) < 200:
        return None
    return {"w": _fit(X, y), "w_mo": _fit([[x[0]] for x in X], y), "tie": ties / n, "n": len(X)}


def hc_prob(model, fa, fb, pm, mo_only=True):
    """(P(A higher), P(tie), P(B higher)). mo_only (default): match odds alone - in the 2024+ test the form gaps
    added nothing (log loss 0.6863 with them v 0.6818 without), so the card uses the simpler fit."""
    if mo_only:
        z = model["w_mo"][0] * _logit(pm)
    else:
        z = sum(a * b for a, b in zip(model["w"], hc_x(fa, fb, pm)))
    p = 1 / (1 + math.exp(-max(-30, min(30, z))))
    t = model["tie"]
    return p * (1 - t), t, (1 - p) * (1 - t)


def _band(p):
    price = 1 / p
    return ("fav under 1.5" if price < 1.5 else "fav 1.5-2.0" if price < 2.0 else "dog 2.0-3.0" if price < 3.0
            else "dog 3.0-5.0" if price < 5.0 else "dog 5.0+")


BANDS = ["fav under 1.5", "fav 1.5-2.0", "dog 2.0-3.0", "dog 3.0-5.0", "dog 5.0+"]


def hc_report(rows) -> str:
    out = ["", "=" * 100, "WHO GETS THE HIGHER CHECKOUT - real Statorium highest checkouts (no HC prices needed)"]
    valid = [r for r in rows if r[5] is not None]
    out.append(f"matches with both highest checkouts recorded: {len(rows)} · with Betfair match odds: {len(valid)} · "
               f"equal checkouts: {sum(1 for r in rows if r[6] == 0.5) / max(1, len(rows)):.1%}")
    out.append("  (bookies usually make the match favourite the HC favourite - so the key column is 'got higher HC' "
               "next to 'match win chance')")

    def tbl(title, pick):
        cells = defaultdict(lambda: [0, 0.0, 0.0])  # n, sum match prob, sum hc result
        for day, h, a, fh, fa, pm, res in valid:
            for me, op, p, r in ((fh, fa, pm, res), (fa, fh, 1 - pm, 1 - res)):
                if r == 0.5 or not pick(me, op):
                    continue
                c = cells[_band(p)]
                c[0] += 1
                c[1] += p
                c[2] += r
        out.append("")
        out.append(title)
        out.append(f"  {'match price':16}{'n':>7}{'match win chance':>18}{'got higher HC':>15}{'fair HC price':>15}")
        for b in BANDS:
            n, sp, sr = cells.get(b, (0, 0, 0))
            if n:
                out.append(f"  {b:16}{n:>7}{sp / n:>17.0%}{sr / n:>15.1%}{n / sr if sr else 0:>15.2f}")

    ready = lambda me, op: _ok(me) and _ok(op)
    tbl("EVERY PLAYER (baseline), ties left out:", ready)
    tbl("YOUR RULE - lower average + higher checkout %:",
        lambda me, op: ready(me, op) and me["avg"] < op["avg"] and me["co"] > op["co"])
    tbl("YOUR RULE, bigger gaps - average 2+ lower, checkout 2+ points higher:",
        lambda me, op: ready(me, op) and me["avg"] <= op["avg"] - 2 and me["co"] >= op["co"] + 2)
    tbl("CHECK - lower average but NOT higher checkout %:",
        lambda me, op: ready(me, op) and me["avg"] < op["avg"] and me["co"] <= op["co"])
    tbl("OTHER - finishes 100+ more often (10 points more of his matches):",
        lambda me, op: ready(me, op) and me["big"] is not None and op["big"] is not None
        and me["big"] >= op["big"] + 0.1)

    # model: learnt before SPLIT, judged after
    m = fit_hc(rows, before=SPLIT)
    out += ["", f"MODEL - learnt before {SPLIT}, judged {SPLIT} onwards (ties left out)"]
    if not m:
        return "\n".join(out + ["  not enough training matches"])
    out.append(f"  trained on {m['n']} matches: " + " · ".join(f"{n} {v:+.2f}" for n, v in zip(HC_FEATURES, m["w"])))
    out.append(f"  match-odds-only model: {m['w_mo'][0]:+.2f} x match odds (1.00 would mean HC follows the match "
               f"exactly as the match odds do; under 1 = HC is more random than the match)")
    ll = defaultdict(float)
    cal = defaultdict(lambda: [0, 0.0, 0.0])
    nt = 0
    for day, h, a, fh, fa, pm, res in valid:
        if day < SPLIT or res == 0.5 or not (_ok(fh) and _ok(fa)):
            continue
        nt += 1
        x = hc_x(fh, fa, pm)
        for k, w, xx in (("model", m["w"], x), ("match odds only", m["w_mo"], x[:1])):
            p = 1 / (1 + math.exp(-max(-30, min(30, sum(a * b for a, b in zip(w, xx))))))
            ll[k] -= math.log(max(1e-9, p if res == 1 else 1 - p))
            if k == "model":
                for pp, rr in ((p, res), (1 - p, 1 - res)):
                    c = cal[min(9, int(pp * 10))]
                    c[0] += 1
                    c[1] += pp
                    c[2] += rr
        ll["50/50"] -= math.log(0.5)
    if not nt:
        return "\n".join(out + ["  no test matches"])
    out.append(f"  test matches: {nt} · log loss (lower = better): " +
               " · ".join(f"{k} {v / nt:.4f}" for k, v in ll.items()))
    out.append("  model chance v what happened (test):  " + " · ".join(
        f"{c[1] / c[0]:.0%}->{c[2] / c[0]:.0%} (n{c[0]})" for _, c in sorted(cal.items()) if c[0] >= 30))
    return "\n".join(out)
