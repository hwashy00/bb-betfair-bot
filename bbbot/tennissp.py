"""Harry 24 Dec: 'with knowing our model, could we reverse tennis Betfair exchange prices?' - rule L's idea in tennis.

Price every ATP/WTA main-tour match ourselves from form, with NO price for today's match going in, learning where Betfair finishes (the
last price before the match starts). Then look at Betfair 2 hours before the scheduled start: when it is well above our price, does it
shorten by the start?

What goes in (player 1 minus player 2, all from earlier days): Elo overall and on the surface; what the market made of each player in
EARLIER matches, overall and on the surface; results against the odds lately; share of points won over the last year; matches and rest
lately; head to head. Learnt per tour on matches up to 2022, tried on 2023-25, 2026 locked (BB_FINAL=1 opens it once).

Fair prices: the last trade on each player, with the pair made to add up to 100%, so one odd trade on one side doesn't look like value.
'worth' = that 2-hour price against the one at the start, after 2% commission: just backing anything comes out a little under 0.

JUDGED, written down before running: 10%+ bigger than ours at 2 hours, 20/1 or shorter. 100+ bets on each half of the tournaments, and
worth over 0 by more than the give or take on both."""
from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from collections import defaultdict, deque
from datetime import date
from itertools import groupby

import numpy as np

from . import steam
from .market2h import give_take
from .shorten import ridge
from .tennis import COMM, _points_share, connect, matched, td_key
from .tennismodel import _fair, _k, _logit

EDGE, MAXP, MIN_N, LEARN_TO, FROM = 1.10, 21.0, 100, 2022, 2015
FEATS = ("Elo", "Elo on the surface", "how the market has rated them", "how the market has rated them on the surface", "same, best of 5",
         "results against the odds lately", "points won, last year", "matches in the last 14 days", "days since last match", "head to head")


def best_file(base) -> str:
    """tennis.sqlite or its snapshot, whichever has more matches with Betfair prices."""
    got = []
    for f in ("tennis.sqlite", "tennis_copy.sqlite"):
        p = base / f
        if p.exists():
            db = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=60)
            try:
                got.append((db.execute("SELECT COUNT(*) FROM tbf_link WHERE bf_ok=1 AND ew > 1").fetchone()[0], str(p)))
            except sqlite3.OperationalError:
                pass
            db.close()
    if not got:
        raise SystemExit("no tennis database here - run tennisdl and bftennisdl first")
    return max(got)[1]


def _pair(a, b) -> float | None:
    """Fair chance of the first player from the last trade on each, or None if the two don't belong together."""
    if not a or not b or a <= 1 or b <= 1 or not 0.94 <= 1 / a + 1 / b <= 1.08:
        return None
    return (1 / a) / (1 / a + 1 / b)


def build(db) -> dict:
    """Every match with form for both players and Betfair at both times. A day's matches are all read before any is learnt from."""
    elo, mkt, n, nm = defaultdict(float), defaultdict(float), defaultdict(int), defaultdict(int)  # keyed (player, surface or '')
    form, pts, days, h2h = defaultdict(lambda: deque(maxlen=8)), defaultdict(deque), defaultdict(lambda: deque(maxlen=30)), defaultdict(int)
    out: dict = {k: [] for k in ("X", "early", "pre", "won", "year", "tour", "event", "ticks", "id")}
    for day, ms in groupby(matched(db), key=lambda m: m["mdate"]):
        d, learn = date.fromisoformat(day), []
        for m in ms:
            kw, kl, s = td_key(m["winner"]), td_key(m["loser"]), (m["surface"] or "").strip()
            if kw == kl:
                continue
            t = m["tour"]
            a, b = sorted(((t, kw), (t, kl)))
            y = a[1] == kw
            fair = _fair(m)
            early, pre = _pair(m["ew"], m["el"]), _pair(m["prew"], m["prel"])
            close = pre if pre is not None else fair[0] if fair else None
            learn.append((m, (t, kw), (t, kl), s, close))
            if min(n[(a, "")], n[(b, "")]) < 10 or early is None or pre is None or not m["bf_ok"]:
                continue

            def gap(book, key):
                return book[(a, key)] - book[(b, key)]

            def own(f):
                return f(a) - f(b)
            bo5 = (m["stats"][6] if m["stats"] else None) == 5 or (t == "ATP" and "grand slam" in str(m["series"] or "").lower())
            rated = gap(mkt, "")

            def share(p):
                while pts[p] and (d - pts[p][0][0]).days > 365:
                    pts[p].popleft()
                return sum(x[1] - 0.5 for x in pts[p]) / (len(pts[p]) + 5)
            x = [gap(elo, "") / 174, gap(elo, s) / 174, rated, gap(mkt, s), rated * bo5, own(lambda p: sum(form[p]) / (len(form[p]) + 3)), own(share) * 10,
                 own(lambda p: sum(0 < (d - z).days <= 14 for z in days[p])), own(lambda p: min((d - days[p][-1]).days, 60) if days[p] else 60) / 10,
                 (h2h[(a, b)] - h2h[(b, a)]) / (h2h[(a, b)] + h2h[(b, a)] + 2)]
            for k, v in zip(out, (x, early if y else 1 - early, pre if y else 1 - pre, y, int(day[:4]), t,
                                  f"{t} {re.sub(r'[^a-z]', '', str(m['tournament']).lower())}", m["ticks"] or 0, f"{day}|{a[1]}|{b[1]}")):
                out[k].append(v)
        for m, w, lo, s, close in learn:
            for key in ("", s):
                e = 1 / (1 + 10 ** ((elo[(lo, key)] - elo[(w, key)]) / 400))
                for p, sg in ((w, 1), (lo, -1)):
                    n[(p, key)] += 1
                    elo[(p, key)] += sg * _k(n[(p, key)]) * (1 - e)
                if close is not None:      # move both ratings towards what the market made of this match
                    miss = _logit(close) - (mkt[(w, key)] - mkt[(lo, key)])
                    for p, sg in ((w, 1), (lo, -1)):
                        nm[(p, key)] += 1
                        mkt[(p, key)] += sg * miss * max(0.12, 1 / (nm[(p, key)] + 1)) / 1.5
            if close is not None:
                form[w].append(1 - close)
                form[lo].append(close - 1)
            sh = _points_share(m["stats"], True) if m["stats"] else None
            for p, v in ((w, sh), (lo, None if sh is None else 1 - sh)):
                days[p].append(d)
                if v is not None:
                    pts[p].append((d, v))
            h2h[(w, lo)] += 1
    r = {k: np.array(v, object if k in ("tour", "event", "id") else float) for k, v in out.items()}
    r["X"] = r["X"].reshape(-1, len(FEATS))
    return r


def price(d: dict, feats: tuple = FEATS) -> tuple[np.ndarray, dict]:
    """Our chance for player 1, learnt per tour on FROM..LEARN_TO only. Each match goes in both ways round, so nobody gains by the alphabet."""
    p, top = np.full(len(d["pre"]), np.nan), {}
    lg = np.log(d["pre"] / (1 - d["pre"])) if len(d["pre"]) else d["pre"]
    for t in sorted(set(d["tour"])):
        m = d["tour"] == t
        fit = m & (d["year"] >= FROM) & (d["year"] <= LEARN_TO)
        if fit.sum() < 1000:
            continue
        X, y = d["X"][fit], lg[fit]
        c, y0, mu, sd = ridge(np.vstack([X, -X]), np.concatenate([y, -y]))
        p[m] = 1 / (1 + np.exp(-(y0 + ((d["X"][m] - mu) / sd) @ c)))
        top[t] = [feats[k] for k in np.argsort(-np.abs(c))[:4]]
    return p, top


def report(d: dict, p: np.ndarray, top: dict, years: tuple, what: str = "ATP and WTA singles", more: tuple = (), busy_too: bool = False) -> str:
    """more: names of extra true/false columns to split the bets by. busy_too: the busier half of the markets must also come out over 0."""
    see = ~np.isnan(p) & np.isin(d["year"], years)
    yrs = " · ".join(f"{int(y)} {int((d['year'] == y).sum())}" for y in sorted(set(d["year"])))
    if see.sum() < 300:
        return f"Only {int(see.sum())} matches to try it on - not enough. Matches with form and Betfair prices: {yrs or 'none'}"
    two = lambda a: np.concatenate([a[see], 1 - a[see]])  # noqa: E731   both players of every match
    dup = lambda a: np.concatenate([a[see], a[see]])  # noqa: E731
    e, c, q = two(d["early"]), two(d["pre"]), two(p)
    won, ids, ticks, year, tour = two(d["won"]) > 0.5, dup(d["id"]), dup(d["ticks"]), dup(d["year"]), dup(d["tour"])
    held = np.array([int(hashlib.md5(x.encode()).hexdigest(), 16) % 2 == 0 for x in dup(d["event"])], bool)
    took, sp, ours = 1 / e, 1 / c, 1 / q
    v = (1 + (took - 1) * (1 - COMM)) / sp - 1
    ok, gap = took <= MAXP, took / ours

    def half(m):
        return f"{v[m].mean():+.1%} (give or take {give_take(v[m], ids[m]):.1%}, n{int(m.sum())})" if m.sum() >= 30 else f"too few (n{int(m.sum())})"

    def row(lab, m):
        m = m & ok
        s = f"  {lab}\n     worth: test {half(m & ~held)} · held-back {half(m & held)}"
        if m.any():
            pl = np.where(won[m], (took[m] - 1) * (1 - COMM), -1)
            s += (f"\n     started shorter than you took {(sp[m] < took[m]).mean():.0%} · middle: took {np.median(took[m]):.2f}, ours {np.median(ours[m]):.2f}, start "
                  f"{np.median(sp[m]):.2f} · {int(won[m].sum())} won v {c[m].sum():.1f} expected · actual profit {pl.mean():+.1%}")
        return s
    off = lambda z, m: f"{np.exp(np.median(np.abs(np.log(z[m] / sp[m])))) - 1:.1%}"  # noqa: E731
    x, w = np.log(ours / took), np.log(sp / took)

    def pull(m):
        return float((x[m] * w[m]).sum() / max((x[m] ** 2).sum(), 1e-9))
    J = gap >= EDGE
    out = [f"TENNIS: OUR OWN PRICE FROM FORM v BETFAIR 2 HOURS BEFORE - {what} · learnt on where Betfair finished up to {LEARN_TO}, tried on "
           f"{years[0]}{'-' + str(years[-1]) if len(years) > 1 else ''} · 'worth' = the 2-hour price against the price at the start, after 2% commission (over 0 = a good bet)",
           f"  {int(see.sum())} matches · with form and Betfair prices, by year: {yrs}",
           "\n1. HOW CLOSE TO THE PRICE AT THE START? (both players, 20/1 or shorter)",
           f"  OUR PRICE, from form alone: typically {off(ours, ok)} out", f"  Betfair 2 hours before: typically {off(took, ok)} out",
           "  is ours level? when we say ... it started at:"]
    for lo, hi in ((1, 1.3), (1.3, 1.6), (1.6, 2), (2, 2.6), (2.6, 4), (4, 8), (8, 21)):
        m = (ours >= lo) & (ours < hi)
        if m.sum() >= 30:
            out.append(f"     {lo:.1f} to {hi:.1f}: we say {1 / q[m].mean():.2f}, it was {1 / c[m].mean():.2f} (n{int(m.sum())})")
    out.append("  WHEN WE DISAGREE WITH BETFAIR, how far does the price move towards ours? (0% = ignore us, 100% = we were right) "
               f"test {pull(ok & ~held):.0%} · held-back {pull(ok & held):.0%}")
    out += ["\n2. BACKING ON BETFAIR 2 HOURS BEFORE, 20/1 or shorter", row("EVERY PLAYER", np.ones(len(e), bool))]
    for lab, m in (("Betfair SHORTER than our price", gap < 1), ("0-5% bigger", (gap >= 1) & (gap < 1.05)), ("5-10% bigger", (gap >= 1.05) & (gap < 1.10)),
                   ("10-25% bigger", (gap >= 1.10) & (gap < 1.25)), ("25%+ bigger", gap >= 1.25)):
        out.append(row(lab, m))
    out.append(row("JUDGED: 10%+ bigger than our price", J))
    out.append("\n3. WHERE THE BETS COME FROM (not judged)")
    busy = ticks >= np.median(ticks)
    for lab, m in [(t, tour == t) for t in sorted(set(tour))] + [(str(int(y)), year == y) for y in years] + [
            ("favourites", e >= 0.5), ("outsiders", e < 0.5), ("busier markets", busy), ("quieter markets", ~busy)] + [
            (k, dup(d[k]) > 0.5) for k in more]:
        out.append(f"  {lab}: test {half(J & ok & m & ~held)} · held-back {half(J & ok & m & held)}")
    out += ["\nWHAT OUR PRICE LEANS ON MOST: " + " | ".join(f"{t}: " + ", ".join(z) for t, z in top.items()), "\nJUDGED:"]
    qs = [J & ok & ~held, J & ok & held]
    if min(m.sum() for m in qs) < MIN_N:
        out.append(f"  TOO FEW TO JUDGE ({int(qs[0].sum())} test, {int(qs[1].sum())} held-back; needs {MIN_N} on each)")
    else:
        good = [v[m].mean() > give_take(v[m], ids[m]) for m in qs]
        live = [m & busy for m in qs]
        real = [bool(m.sum() >= 30 and v[m].mean() > 0) for m in live] if busy_too else []
        out.append("  " + ("PASSED" if all(good + real) else "FAILED") + " · worth over 0 by more than the give or take: " + " · ".join(
            f"{s} {'yes' if g else 'NO'}" for s, g in zip(("test", "held-back"), good)) + (
            " · busier markets over 0 too: " + " · ".join(f"{s} {'yes' if g else 'NO'}" for s, g in zip(("test", "held-back"), real)) if busy_too else ""))
    return "\n".join(out)


def run(base) -> str:
    path = best_file(base)
    print(f"  using {path.rsplit('/', 1)[-1]}; reading every match in order", flush=True)
    db = connect(path)
    d = build(db)
    print("  learning", flush=True)
    p, top = price(d)
    if steam.FINAL:
        txt = report(d, p, top, (2026,))
        if txt.startswith("Only"):      # nothing was seen, so the locked year stays locked
            return txt
        from .ownsp import opened
        return opened(path, "--tennissp") + "\n" + txt
    return report({k: v[d["year"] < 2026] for k, v in d.items()}, p[d["year"] < 2026], top, (2023, 2024, 2025))
