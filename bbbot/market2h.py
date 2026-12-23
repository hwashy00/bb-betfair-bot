"""Harry 23 Dec: does the MARKET ALONE say which horses shorten from 2 hours out? GB handicap hurdles only, no form at all.

The 2-hour hunt (shorten.hunt) mixed every jumps race with ~60 form facts and got to about -2%. It never saw four things
about the market itself, which are what this adds:
  - how tight the race is: what all the Betfair prices add up to
  - Betfair v the bookies as fair CHANCES (margin taken out race by race), not raw prices
  - the last hour's moves (it only had moves since 10am)
  - how old the Betfair price is, and how often it has been changing
Races where a horse came out late are binned (they make everything left look backed).

Each half of the tracks is scored only by what was learnt on the other half. JUDGED line, written down before running:
everything rated 0 or better must be worth over 0 against SP after commission on BOTH halves. If it passes, 2026 is opened
once. If it doesn't, this is the bar a form angle has to beat. March-December 2025; 2026 locked."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from datetime import datetime, timedelta

import numpy as np

from . import steam
from .shorten import COMM, bookies_at, exchange_line, ridge, worth
from .tenam import START, UK

MINS = 120
MIN_BOOK = 0.98  # those who ran add up to less than this at 2 hours = a horse has come out since
NAMES = ("the price", "how tight the race is", "Betfair bigger than the bookies' fair price", "that gap x the price",
         "Betfair's move in the last hour", "the bookies' move in the last hour", "Betfair's move since 10am",
         "the bookies' move since 10am", "how old the Betfair price is", "how often Betfair is changing", "field size")


def snap(odds: list, off: datetime) -> dict | None:
    """What the market showed about one horse 2 hours out. Nothing after that moment is used."""
    now = off - timedelta(minutes=MINS)
    loc = off.astimezone(UK)
    ten = datetime(loc.year, loc.month, loc.day, 10, tzinfo=UK)
    line = [(t, p) for t, p in exchange_line(odds) if t <= now]
    if not line:
        return None

    def at(w):
        return next((p for t, p in reversed(line) if t <= w), np.nan)
    hr = now - timedelta(minutes=60)
    (_b, a), (_b1, a1), (_b2, a2) = bookies_at(odds, [now, hr, ten])
    am = ten < now
    return dict(ex=line[-1][1], ex_hr=at(hr), ex_am=at(ten) if am else np.nan, bk=a or np.nan, bk_hr=a1 or np.nan,
                bk_am=(a2 or np.nan) if am else np.nan, age=(now - line[-1][0]).total_seconds() / 60,
                ticks=sum(t > hr for t, _p in line))


def build(races: dict, cap: float = 21) -> tuple[dict, dict]:
    """{race: [runner dict: course, bsp, won, field + snap]} -> (arrays, how many races were left out and why)."""
    out: dict = {k: [] for k in ("race", "course", "cls", "horse_id", "date", "n_hcap", "ex", "bsp", "won", "X")}
    why = {"not every horse priced": 0, "late non-runner": 0}

    def lg(a, b):
        v = np.log(a / b) if a and b else np.nan
        return float(np.clip(v, -0.6, 0.6)) if np.isfinite(v) else 0.0
    for rid, rs in races.items():
        if len(rs) < 2 or len(rs) != rs[0]["field"] or any(not r.get("ex") or not r["bk"] > 1 for r in rs):
            why["not every horse priced"] += 1
            continue
        book, bkb = sum(1 / r["ex"] for r in rs), sum(1 / r["bk"] for r in rs)
        if book < MIN_BOOK:
            why["late non-runner"] += 1
            continue
        for r in rs:
            if not 1 < r["ex"] <= cap or not r["bsp"] or r["bsp"] <= 1:
                continue
            gap, lp = lg(r["ex"], r["bk"] * bkb), np.log(r["ex"])  # price on offer v the bookies' price with no margin
            out["X"].append([lp, np.log(book), gap, gap * lp, lg(r["ex_hr"], r["ex"]), lg(r["bk_hr"], r["bk"]),
                             lg(r["ex_am"], r["ex"]), lg(r["bk_am"], r["bk"]), np.log1p(r["age"]), np.log1p(r["ticks"]),
                             np.log(r["field"])])
            for k, v in (("race", rid), ("course", r["course"]), ("cls", r.get("cls") or 0),
                         ("horse_id", r.get("horse_id")), ("date", r.get("date")), ("n_hcap", r.get("n_hcap") or 0), ("ex", r["ex"]), ("bsp", r["bsp"]), ("won", r["won"] == 1)):
                out[k].append(v)
    d = {k: np.array(v, object if k in ("race", "course", "horse_id", "date") else bool if k == "won" else float) for k, v in out.items()}
    d["X"] = d["X"].reshape(-1, len(NAMES))
    return d, why


def load(hist_path: str, base, cap: float = 21) -> tuple[dict, dict]:
    year = steam.LOCK_YEAR if steam.FINAL else 2025
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = con.execute("SELECT race_id, horse_id, off, course, field, bsp, won, cls, date, n_hcap FROM features WHERE code='H' AND hcap=1"
                       " AND date >= ? AND date < ?", (max(START, f"{year}-01-01"), f"{year + 1}-01-01")).fetchall()
    con.close()
    hist = sqlite3.connect(hist_path, timeout=60)
    gb = {r for r, in hist.execute("SELECT race_id FROM races2 WHERE region='GB' AND date >= ?", (START,))}
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    rows = [r for r in rows if r[0] in gb]
    races: dict = {}
    for i, (rid, hid, off, course, field, bsp, won, cls, date, n_hcap) in enumerate(rows, 1):
        if i % 2000 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
        got = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
        if not got and old:
            got = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
        try:
            t = datetime.fromisoformat(str(off))
        except ValueError:
            t = None
        s = snap(json.loads(zlib.decompress(got[0])), t) if got and t and t.tzinfo else None
        races.setdefault(rid, []).append(dict(course=str(course), field=field, bsp=bsp, won=won, cls=cls, horse_id=hid,
                                               date=str(date)[:10], n_hcap=n_hcap, **(s or {})))
    raw.close()
    hist.close()
    return build(races, cap)


def give_take(x: np.ndarray, race: np.ndarray) -> float:
    """Two standard errors, treating each race (not each horse) as one piece of evidence."""
    _u, i = np.unique(race.astype(str), return_inverse=True)
    s = np.bincount(i, weights=x - x.mean())
    return 2 * float(np.sqrt((s ** 2).sum())) / len(x)


def rate(X: np.ndarray, w: np.ndarray, held: np.ndarray) -> tuple:
    """Each half's rating, learnt only on the other half."""
    pred, coef = np.zeros(len(w)), []
    for fit, use in ((~held, held), (held, ~held)):
        c, y0, mu, sd = ridge(X[fit], w[fit])
        pred[use] = y0 + ((X[use] - mu) / sd) @ c
        coef.append(c)
    return pred, coef


def fifths(pred: np.ndarray, held: np.ndarray) -> np.ndarray:
    q = np.zeros(len(pred), int)
    for h in (held, ~held):
        q[h] = np.searchsorted(np.quantile(pred[h], [0.2, 0.4, 0.6, 0.8]), pred[h], side="right")
    return q


def report(d: dict, why: dict) -> str:
    n = len(d["bsp"])
    if n < 200:
        return f"Only {n} horses with full prices - not enough (oddsdl --tenam)."
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    if min(held.sum(), (~held).sum()) < 100:
        return "Not enough horses on one half of the tracks."
    w = worth(d["ex"], d["bsp"])
    pl = np.where(d["won"], (d["ex"] - 1) * (1 - COMM), -1.0)
    pred, coef = rate(d["X"], w, held)

    def row(lab, m):
        def half(q):
            return f"{w[q].mean():+.1%} (give or take {give_take(w[q], d['race'][q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"
        return (f"  {lab}\n     worth: test {half(m & ~held)} · held-back {half(m & held)}\n     shortened "
                f"{(d['bsp'][m] < d['ex'][m]).mean():.0%} · actual profit {pl[m].mean():+.1%}")
    out = ["CAN THE MARKET ALONE TELL US WHAT SHORTENS FROM 2 HOURS OUT? - GB handicap hurdles, 20/1 or shorter, no form used · "
           "'worth' = the 2-hour Betfair price against SP, after commission (over 0 = a good bet)",
           f"  {n} horses in {len(set(d['race']))} races · left out: " + ", ".join(f"{v} races {k}" for k, v in why.items()),
           "", row("EVERY HORSE", np.ones(n, bool)), "",
           "RATED BY THE MARKET SIGNALS (each half scored only by what the other half taught it), worst fifth to best:"]
    q = fifths(pred, held)
    out += [row(lab, q == k) for k, lab in enumerate(("worst fifth", "2nd", "middle", "4th", "best fifth"))]
    m = pred >= 0
    out.append("\nJUDGED - everything rated 0 or better:")
    a, b = m & ~held, m & held
    if not m.any():
        out.append("  nothing was rated 0 or better: FAILED")
    else:
        out.append(row("rated 0 or better", m))
        enough = min(a.sum(), b.sum()) >= 100
        ok = enough and w[a].mean() > 0 and w[b].mean() > 0
        out.append("  " + ("PASSED on both halves" if ok else "FAILED" if enough else "TOO FEW BETS TO JUDGE (needs 100 on each half)"))
    same = np.sign(coef[0]) == np.sign(coef[1])
    size = np.minimum(np.abs(coef[0]), np.abs(coef[1])) * same
    out.append("\nWHAT IT LEANS ON (both halves agree): " + (" · ".join(
        f"{NAMES[k]} ({'good' if coef[0][k] > 0 else 'bad'})" for k in np.argsort(-size)[:6] if same[k]) or "nothing"))
    return "\n".join(out)


# ------------------------------------------------------------------ by class
# features.cls is a level: 7 = Class 3, 8 = Class 4, 9 = Class 5 (bigger = lower grade)
GRADES = (("CLASS 1-3", 1, 7), ("CLASS 4", 8, 8), ("CLASS 5 AND BELOW", 9, 99))


def by_class(d: dict, why: dict) -> str:
    """Harry 23 Dec: 'more fiddling goes on in lower grades, so test the grades separately'. Same races, signals and rating
    as report() (one model taught by every class), scored class by class. Written down before running: he's backed up if
    Class 5's best fifth beats the best fifth of every other class on BOTH halves by more than the give or take.

    The best fifth is picked INSIDE each class, so every class is asked the same question."""
    n = len(d["bsp"])
    held = np.array([int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    if n < 200 or min(held.sum(), (~held).sum()) < 100:
        return f"Only {n} horses with full prices - not enough."
    w = worth(d["ex"], d["bsp"])
    move = np.abs(np.log(d["bsp"] / d["ex"]))
    pred, _c = rate(d["X"], w, held)
    out = ["DO THE LOWER GRADES BEAT THE MARKET MORE? - GB handicap hurdles, 20/1 or shorter, 2 hours before the off · one set of "
           "market signals, scored class by class · 'worth' = the 2-hour Betfair price against SP, after commission (just "
           f"taking SP is worth {worth(d['bsp'], d['bsp']).mean():+.1%})",
           f"  {n} horses in {len(set(d['race']))} races · left out: " + ", ".join(f"{v} races {k}" for k, v in why.items())]
    best: dict = {}

    def half(x, q):
        return f"{x[q].mean():+.1%} (give or take {give_take(x[q], d['race'][q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"
    for lab, lo, hi in GRADES:
        g = (d["cls"] >= lo) & (d["cls"] <= hi)
        out.append(f"\n{lab} - {int(g.sum())} horses, {len(set(d['race'][g]))} races")
        if min((g & held).sum(), (g & ~held).sum()) < 150:
            out.append("  too few horses to split")
            continue
        top = np.zeros(n, bool)
        low = np.zeros(n, bool)
        for h in (held, ~held):
            k = g & h
            top[k] = pred[k] >= np.quantile(pred[k], 0.8)
            low[k] = pred[k] <= np.quantile(pred[k], 0.2)
        out.append(f"  how much prices move from 2 hours to SP: typically {np.exp(np.median(move[g])) - 1:.0%} · moved 25%+ either way "
                   f"{(move[g] >= np.log(1.25)).mean():.0%} · prices add up to {np.exp(np.median(d['X'][g, 1])):.1%} at 2 hours")
        for nm, m in (("every horse", g), ("worst fifth", low), ("BEST FIFTH (judged)", top)):
            out.append(f"  {nm}\n     worth: test {half(w, m & ~held)} · held-back {half(w, m & held)}")
        best[lab] = [(w[top & h].mean(), give_take(w[top & h], d["race"][top & h])) for h in (~held, held)]
    known = (d["cls"] >= 1).sum()
    if known < n:
        out.append(f"\n  ({n - known} horses with no class on file)")
    last = GRADES[-1][0]
    out.append("\nJUDGED - does Class 5's best fifth beat the other classes on both halves by more than the give or take?")
    if last not in best or len(best) < 2:
        out.append("  can't be judged: too few horses")
        return "\n".join(out)
    ok = True
    for lab, b in best.items():
        if lab == last:
            continue
        txt = []
        for side, (x, y) in zip(("test", "held-back"), zip(best[last], b)):
            diff, gt = x[0] - y[0], float(np.hypot(x[1], y[1]))
            ok &= diff > gt
            txt.append(f"{side} {diff:+.1%} (give or take {gt:.1%})")
        out.append(f"  Class 5 against {lab.capitalize()}: " + " · ".join(txt))
    out.append("  " + ("YES - Class 5 is easier to beat" if ok else "NO - not proven, keep the classes together"))
    return "\n".join(out)
