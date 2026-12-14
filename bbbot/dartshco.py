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
    return "checkout" in ml and "180" not in ml and "win" not in ml and "&" not in ml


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
        return "No highest checkout markets in darts.sqlite.\n" + market_names(db)
    st = _st(db)
    nm = name_map({p for m in rows for p in m["p"]}, {norm(x) for r in st for x in (r[1], r[2])})
    for m in rows:
        old = m["p"]
        m["p"] = [nm.get(p, p) for p in old]
        for r in m["hc"]:
            nr = norm(r["runner"])
            if nr in old:
                r["runner"] = m["p"][old.index(nr)]
    return report(attach(rows, st)) + "\n\n" + market_names(db)
