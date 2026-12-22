"""Harry 22 Dec: 'every test is at 10am. We need to find the ones that shorten.' Work backwards from the price moves.

Betfair SP is close to the truth (winners match it almost exactly), so a horse's 10am price against its SP says what
the 10am bet was worth, win or lose - far less luck than profit on a few hundred bets. For every simple fact known at
10am: how often do such horses shorten, and what was backing them at 10am worth after 2% commission? Facts are RANKED ON
THE TEST TRACKS ONLY; the held-back tracks are the check. March-December 2025; 2026 locked."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime

import numpy as np

from . import obvious, steam
from .bftest import _norm

COMM = 0.02
CAP = 3.0       # a 10am price more than 3x SP counts as 3x: one freak can't make a fact look good
MIN_N = 250     # per half


def load(hist_db, feat_path: str, p10_path: str, year: int) -> dict:
    con = sqlite3.connect(f"file:{feat_path}?mode=ro", uri=True, timeout=60)
    con.execute("ATTACH DATABASE ? AS o", (f"file:{p10_path}?mode=ro",))
    cols = ["race_id", "horse_id", "date", "off", "course", "shape", "going5", "code", "hcap", "field", "horse", "pos1",
            "pos2", "pos3", "dnf3", "last_ranwell", "last_topweight", "last_excused", "days_off", "n_jumps", "n_hcap",
            "n_code", "shp_runs", "shp_w", "go_runs", "go_w", "trip_runs", "trip_w", "trip_chg", "go_chg", "cls_chg",
            "age", "rating_chg2", "bsp", "won"]
    rows = con.execute("SELECT " + ", ".join(f"f.{c}" for c in cols) + ", x.ex10, x.best10 FROM features f JOIN o.p10 x"
                       " ON x.race_id = f.race_id AND x.horse_id = f.horse_id WHERE f.date >= ? AND f.date < ?"
                       " AND f.bsp > 1 AND x.ex10 > 1 AND x.ex10 <= 21", (f"{year}-01-01", f"{year + 1}-01-01")).fetchall()
    con.close()
    text = {"race_id", "horse_id", "date", "off", "course", "shape", "code", "horse"}
    return {c: np.array([r[k] for r in rows], dtype=object) if c in text else
            np.array([np.nan if r[k] is None else r[k] for r in rows], dtype=float)
            for k, c in enumerate(cols + ["ex10", "best10"])}


def facts(d: dict, S: np.ndarray) -> dict:
    """label -> mask. Only things known at 10am on the day. NaN (unknown) is never True."""
    g = d["ex10"] / d["best10"]
    hrs = np.array([_hours(o) for o in d["off"]])
    p = d["ex10"]
    f = {
        "Betfair 10%+ BIGGER than the best bookie at 10am": g >= 1.10,
        "Betfair 0-10% bigger than the best bookie": (g >= 1.0) & (g < 1.10),
        "Betfair 0-10% shorter than the best bookie": (g >= 0.90) & (g < 1.0),
        "Betfair 10%+ SHORTER than the best bookie": g < 0.90,
        "10am price up to 3/1": p <= 4, "10am price 3/1-6/1": (p > 4) & (p <= 7),
        "10am price 6/1-12/1": (p > 7) & (p <= 13), "10am price 12/1-20/1": p > 13,
        "race before 1pm": hrs < 13, "race 1pm-3pm": (hrs >= 13) & (hrs < 15), "race after 3pm": hrs >= 15,
        "handicap": d["hcap"] == 1, "not a handicap": d["hcap"] == 0,
        "hurdle": d["code"] == "H", "chase": d["code"] == "C",
        "field of 7 or fewer": d["field"] <= 7, "field of 12+": d["field"] >= 12,
        "2nd or 3rd last time": (d["pos1"] >= 2) & (d["pos1"] <= 3), "4th or worse last time": (d["pos1"] >= 4) & (d["pos1"] < 99),
        "didn't finish last time": d["pos1"] == 99, "last 2 both unplaced": (d["pos1"] >= 4) & (d["pos2"] >= 4),
        "last 3 all unplaced": (d["pos1"] >= 4) & (d["pos2"] >= 4) & (d["pos3"] >= 4),
        "ran well last time": d["last_ranwell"] == 1, "carried top weight last time": d["last_topweight"] == 1,
        "bad run last time at a track type it's never liked": (d["last_excused"] == 1) & (d["pos1"] >= 4),
        "back within 14 days": d["days_off"] <= 14, "off 15-59 days": (d["days_off"] >= 15) & (d["days_off"] < 60),
        "off 60-179 days": (d["days_off"] >= 60) & (d["days_off"] < 180), "off 180+ days": d["days_off"] >= 180,
        "first run over jumps": d["n_jumps"] == 0, "1-3 jumps runs": (d["n_jumps"] >= 1) & (d["n_jumps"] <= 3),
        "20+ jumps runs": d["n_jumps"] >= 20,
        "first run over fences": (d["code"] == "C") & (d["n_code"] == 0),
        "first handicap": (d["hcap"] == 1) & (d["n_hcap"] == 0),
        "won at a similar track (2 years)": d["shp_w"] >= 1, "never run at a similar track (2 years)": (d["shp_runs"] == 0) & (d["n_jumps"] >= 3),
        "won on this ground": d["go_w"] >= 1, "never run on this ground": (d["go_runs"] == 0) & (d["n_jumps"] >= 3),
        "won at this trip": d["trip_w"] >= 1, "up 3f+ in trip": d["trip_chg"] >= 3, "down 3f+ in trip": d["trip_chg"] <= -3,
        "much softer ground than last time": d["go_chg"] >= 2, "much quicker ground than last time": d["go_chg"] <= -2,
        "up in class": d["cls_chg"] < 0, "down in class": d["cls_chg"] > 0,
        "mark up 5lb+ over last 2 runs": d["rating_chg2"] >= 5, "mark down 5lb+ over last 2 runs": d["rating_chg2"] <= -5,
        "aged 4-5": d["age"] <= 5, "aged 10+": d["age"] >= 10,
    }
    for k, s in enumerate(obvious.SIGNS):
        f[s] = S[:, k]
    f["no obvious points at all"] = (S.sum(axis=1) == 0) & (d["n_jumps"] >= 1)
    for s in sorted({x for x in d["shape"] if x}):
        f[f"track: {s}"] = d["shape"] == s
    for k, s in enumerate(("good to firm", "good", "good to soft", "soft", "heavy")):
        f[f"ground: {s}"] = d["going5"] == k
    return f


def _hours(off) -> float:
    from .tenam import UK
    try:
        t = datetime.fromisoformat(str(off))
        t = t.astimezone(UK) if t.tzinfo else t
        return t.hour + t.minute / 60
    except ValueError:
        return np.nan


def worth(ex10: np.ndarray, bsp: np.ndarray) -> np.ndarray:
    """Profit per £1 a 10am bet is worth, if SP is the horse's true price."""
    e = np.minimum(ex10, CAP * bsp)
    return (1 + (e - 1) * (1 - COMM)) / bsp - 1


def report(d: dict, S: np.ndarray) -> str:
    held = np.array([int(hashlib.md5(str(c).encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    w = worth(d["ex10"], d["bsp"])
    short = d["bsp"] < d["ex10"]
    pl = np.where(d["won"] == 1, (d["ex10"] - 1) * (1 - COMM), -1.0)

    def row(lab, m):
        a, b = m & ~held, m & held
        return (f"  {lab}\n     n{int(m.sum())} · shortened {short[m].mean():.0%} · worth: test {w[a].mean():+.1%}, held-back "
                f"{w[b].mean():+.1%} · actual profit at 10am {pl[m].mean():+.1%}")
    al = np.ones(len(w), bool)
    tab = []
    for lab, m in facts(d, S).items():
        a, b = m & ~held, m & held
        if a.sum() >= MIN_N and b.sum() >= MIN_N:
            tab.append((w[a].mean(), w[b].mean(), lab, m))
    tab.sort(key=lambda x: -x[0])
    out = ["WHICH HORSES SHORTEN FROM 10am? · jumps, 20/1 or shorter at 10am · bet at the proper 10am Betfair price · "
           "'worth' = what that price was worth against Betfair SP after commission (over 0 = a good bet) · ranked on the "
           f"test tracks only · {len(tab)} facts tried", "", row("EVERY HORSE", al), "", "BEST 15 on the test tracks:"]
    out += [row(lab, m) for _a, _b, lab, m in tab[:15]]
    out += ["", "WORST 6 (these drift):"] + [row(lab, m) for _a, _b, lab, m in tab[-6:]]
    ok = [lab for a, b, lab, _m in tab if a > 0 and b > 0]
    out += ["", "WORTH MORE THAN IT COST ON BOTH HALVES: " + (" · ".join(ok) if ok else "none on its own")]
    return "\n".join(out)


def test(db, base) -> str:
    year = steam.LOCK_YEAR if steam.FINAL else 2025
    d = load(None, str(base / "features.sqlite"), str(base / "odds10.sqlite"), year)
    n = len(d["bsp"])
    if not n:
        return "No runners with a proper 10am price yet (oddsdl --tenam)."
    idx = {(int(str(d["date"][i])[:10].replace("-", "")), _norm(d["horse"][i] or "")): i
           for i in range(n)}
    S, _known, _held = obvious.points(db, idx, n, {})
    return report(d, S)


TIMES = (("10am", None), ("4 hours", 240), ("3 hours", 180), ("2 hours", 120), ("90 min", 90), ("1 hour", 60),
         ("30 min", 30), ("10 min", 10))


def exchange_line(odds: list) -> list:
    """Betfair Exchange's price changes in time order: [(datetime, price)]."""
    from .oddshist import _dec
    out = []
    for o in odds or []:
        nm = str(o.get("bookmaker") or "").lower()
        if "betfair" in nm and "exchange" in nm:
            for h in o.get("history") or []:
                p = _dec(h.get("decimal"))
                try:
                    t = datetime.fromisoformat(h.get("changed_at"))
                except (TypeError, ValueError):
                    continue
                if p:
                    out.append((t, p))
    out.sort()
    return out


def prices_at(line: list, off: datetime) -> list:
    """The price on offer at each of TIMES (0 = none yet)."""
    from bisect import bisect_right
    from datetime import timedelta

    from .tenam import UK
    loc = off.astimezone(UK)
    ts = [t for t, _p in line]
    out = []
    for _lab, m in TIMES:
        w = datetime(loc.year, loc.month, loc.day, 10, tzinfo=UK) if m is None else off - timedelta(minutes=m)
        k = bisect_right(ts, w)
        out.append(line[k - 1][1] if k else 0.0)
    return out


def time_report(P: np.ndarray, bsp: np.ndarray, won: np.ndarray, race: np.ndarray, field: np.ndarray) -> str:
    out = ["WHEN IS BETFAIR WORTH BETTING? - every jumps runner, 17 March to December 2025 · back EVERY horse at that time, "
           "20/1 or shorter · 'worth' = against Betfair SP, after commission · fair races add up to just over 100%"]
    _u, ri = np.unique(race, return_inverse=True)
    cnt = np.bincount(ri)
    fld = np.zeros(len(cnt))
    fld[ri] = field
    for k, (lab, _m) in enumerate(TIMES):
        p = P[:, k]
        m = (p > 1) & (p <= 21)
        if not m.any():
            out.append(f"  {lab}: no prices")
            continue
        w = worth(p[m], bsp[m])
        pl = np.where(won[m] == 1, (p[m] - 1) * (1 - COMM), -1.0)
        s, b = p[m] <= 7, p[m] > 7
        have = np.bincount(ri, weights=p > 1)
        book = np.bincount(ri, weights=np.where(p > 1, 1 / np.maximum(p, 1.0), 0))[(have == cnt) & (cnt == fld)]
        out.append(f"\n  {lab} before the off" if _m else f"\n  {lab}")
        out.append(f"     n{int(m.sum())} · worth {w.mean():+.1%} (up to 6/1 {w[s].mean() if s.any() else 0:+.1%}, 6/1-20/1 "
                   f"{w[b].mean() if b.any() else 0:+.1%}) · actual profit {pl.mean():+.1%} · shortened "
                   f"{(bsp[m] < p[m]).mean():.0%}" + (f" · races add up to {np.median(book):.1%}" if len(book) else ""))
    return "\n".join(out)


def best_time(hist_path: str, base) -> str:
    """Harry 22 Dec: the earliest time before the off when backing every horse only costs 2-3%. Prices + results of 2025
    only. Safe during racing: one tiny read at a time from the main database."""
    import json
    import zlib

    from .tenam import START
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = con.execute("SELECT race_id, horse_id, off, bsp, won, field FROM features WHERE date >= ? AND date < '2026-01-01'"
                       " AND bsp > 1", (START,)).fetchall()
    con.close()
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    hist = sqlite3.connect(hist_path, timeout=60)
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    P, keep = [], []
    for i, (rid, hid, off, _b, _w, _f) in enumerate(rows, 1):
        if i % 5000 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
        r = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
        if not r and old:
            r = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
        try:
            t = datetime.fromisoformat(str(off))
        except ValueError:
            continue
        if r and t.tzinfo:
            P.append(prices_at(exchange_line(json.loads(zlib.decompress(r[0]))), t))
            keep.append(i - 1)
    raw.close()
    hist.close()
    if not keep:
        return "No price histories yet (oddsdl --tenam)."
    rows = [rows[i] for i in keep]
    return time_report(np.array(P), np.array([r[3] for r in rows], float), np.array([r[4] for r in rows], float),
                       np.array([r[0] for r in rows]), np.array([r[5] for r in rows], float))


# ------------------------------------------------------------------ the 2-hour hunt
def bookies_at(odds: list, whens: list) -> list:
    """[(best, average)] of the bookies' latest prices at each moment; (0, 0) unless 3+ are priced."""
    from .oddshist import _dec, is_exchange
    got: list = [{} for _ in whens]
    for o in odds or []:
        if is_exchange(o.get("bookmaker")):
            continue
        b = str(o.get("bookmaker"))
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if not p:
                continue
            for k, w in enumerate(whens):
                if t <= w and (b not in got[k] or t > got[k][b][0]):
                    got[k][b] = (t, p)
    return [(max(v[1] for v in g.values()), sum(v[1] for v in g.values()) / len(g)) if len(g) >= 3 else (0.0, 0.0)
            for g in got]


def load_at(hist_path: str, base, year: int, mins: int = 120) -> dict:
    """The jumps runners of `year` with Betfair + bookie prices `mins` before the off (now_*) and at 10am (am_*, only if
    10am had already passed by then)."""
    import json
    import zlib
    from datetime import timedelta

    from .tenam import START, UK
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    cols = ["race_id", "horse_id", "date", "off", "course", "shape", "going5", "code", "hcap", "field", "horse", "pos1",
            "pos2", "pos3", "dnf3", "last_ranwell", "last_topweight", "last_excused", "days_off", "n_jumps", "n_hcap",
            "n_code", "shp_runs", "shp_w", "go_runs", "go_w", "trip_runs", "trip_w", "trip_chg", "go_chg", "cls_chg",
            "age", "rating_chg2", "bsp", "won"]
    rows = con.execute(f"SELECT {', '.join(cols)} FROM features WHERE date >= ? AND date < ? AND bsp > 1",
                       (max(START, f"{year}-01-01"), f"{year + 1}-01-01")).fetchall()
    con.close()
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    hist = sqlite3.connect(hist_path, timeout=60)
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    keep, px = [], []
    for i, row in enumerate(rows, 1):
        if i % 5000 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
        r = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", row[:2]).fetchone()
        if not r and old:
            r = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", row[:2]).fetchone()
        try:
            t = datetime.fromisoformat(str(row[3]))
        except ValueError:
            continue
        if not r or not t.tzinfo:
            continue
        loc = t.astimezone(UK)
        now, ten = t - timedelta(minutes=mins), datetime(loc.year, loc.month, loc.day, 10, tzinfo=UK)
        odds = json.loads(zlib.decompress(r[0]))
        line = exchange_line(odds)
        e = [next((p for q, p in reversed(line) if q <= w), 0.0) for w in (now, ten)]
        (b1, a1), (b0, a0) = bookies_at(odds, [now, ten])
        if not 1 < e[0] <= 21:
            continue
        am = ten < now
        keep.append(row)
        px.append((e[0], b1, a1, e[1] if am else 0.0, b0 if am else 0.0, a0 if am else 0.0))
    raw.close()
    hist.close()
    text = {"race_id", "horse_id", "date", "off", "course", "shape", "code", "horse"}
    d = {c: np.array([r[k] for r in keep], dtype=object) if c in text else
         np.array([np.nan if r[k] is None else r[k] for r in keep], dtype=float) for k, c in enumerate(cols)}
    P = np.array(px, float).reshape(-1, 6)
    P[P <= 1] = np.nan
    for k, c in enumerate(("ex10", "best10", "avg_now", "am_ex", "am_best", "am_avg")):
        d[c] = P[:, k]  # ex10 / best10 keep their names so facts() can be used as it is: here they are the prices NOW
    return d


def money_facts(d: dict) -> dict:
    bf, bk = d["am_ex"] / d["ex10"], d["am_avg"] / d["avg_now"]
    return {"Betfair already 10%+ shorter than at 10am": bf >= 1.10, "Betfair 10%+ bigger than at 10am": bf <= 0.90,
            "bookies already 10%+ shorter than at 10am": bk >= 1.10, "bookies 10%+ bigger than at 10am": bk <= 0.90,
            "bookies have cut it, Betfair hasn't": (bk >= 1.05) & (bf < 1.05),
            "Betfair 10%+ bigger than the AVERAGE bookie": d["ex10"] / d["avg_now"] >= 1.10}


def design(d: dict, F: dict) -> tuple:
    """Every fact (0/1) plus the money signals as numbers."""
    def lg(a, b):
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.nan_to_num(np.clip(np.log(a / b), -0.6, 0.6))
    lp = np.log(d["ex10"])
    num = {"size of the gap to the best bookie": lg(d["ex10"], d["best10"]), "size of the gap to the average bookie":
           lg(d["ex10"], d["avg_now"]), "how far Betfair has moved since 10am": lg(d["am_ex"], d["ex10"]),
           "how far the bookies have moved since 10am": lg(d["am_avg"], d["avg_now"]), "the price": lp,
           "gap to the average bookie x price": lg(d["ex10"], d["avg_now"]) * lp}
    names = list(F) + list(num)
    X = np.column_stack([np.asarray(m, float) for m in F.values()] + list(num.values()))
    return names, X


def ridge(X: np.ndarray, y: np.ndarray, lam: float = 200.0) -> tuple:
    mu, sd = X.mean(axis=0), X.std(axis=0)
    sd[sd == 0] = 1.0
    Z = (X - mu) / sd
    return np.linalg.solve(Z.T @ Z + lam * np.eye(Z.shape[1]), Z.T @ (y - y.mean())), y.mean(), mu, sd


def hunt_report(d: dict, S: np.ndarray, mins: int = 120) -> str:
    held = np.array([int(hashlib.md5(str(c).encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    w = worth(d["ex10"], d["bsp"])
    pl = np.where(d["won"] == 1, (d["ex10"] - 1) * (1 - COMM), -1.0)
    short = d["bsp"] < d["ex10"]
    F = {k.replace(" at 10am", "").replace("10am price", "price"): v for k, v in facts(d, S).items()}
    F.update(money_facts(d))
    F = {k: np.asarray(v, bool) for k, v in F.items()}

    def two(x, m):
        a, b = m & ~held, m & held
        f = lambda q: f"{x[q].mean():+.1%}" if q.sum() >= 30 else "few"  # noqa: E731
        return f"test {f(a)}, held-back {f(b)}"
    tab = sorted(((w[m & ~held].mean(), w[m & held].mean(), k, m) for k, m in F.items()
                  if (m & ~held).sum() >= MIN_N and (m & held).sum() >= MIN_N), key=lambda x: -x[0])
    al = np.ones(len(w), bool)
    out = [f"THE {mins // 60}-HOUR HUNT - which horses are worth backing {mins // 60} hour{'s' if mins > 60 else ''} before the off? · jumps, 20/1 or "
           "shorter · proper Betfair price then · 'worth' = against Betfair SP after commission (over 0 = a good bet)",
           f"\nEVERY HORSE: n{len(w)} · shortened {short.mean():.0%} · worth: {two(w, al)} · actual profit: {two(pl, al)}",
           f"\nBEST 10 single facts (of {len(tab)}, ranked on the test tracks):"]
    out += [f"  {k}\n     n{int(m.sum())} · shortened {short[m].mean():.0%} · worth: {two(w, m)}" for _a, _b, k, m in tab[:10]]
    names, X = design(d, F)
    pred, coef = np.zeros(len(w)), []
    for fit, use in ((~held, held), (held, ~held)):  # each half is scored ONLY by what was learnt on the other half
        c, y0, mu, sd = ridge(X[fit], w[fit])
        pred[use] = y0 + ((X[use] - mu) / sd) @ c
        coef.append(c)
    out.append("\nALL OF IT PUT TOGETHER - each half of the tracks is scored only by what was learnt on the other half:")
    for lo, hi, lab in ((-9, -0.2, "rated a bad bet (-20% or worse)"), (-0.2, -0.1, "rated -20% to -10%"),
                        (-0.1, 0, "rated -10% to 0"), (0, 0.05, "rated 0 to +5%"), (0.05, 9, "rated +5% or better")):
        m = (pred >= lo) & (pred < hi)
        if m.any():
            out.append(f"  {lab}: n{int(m.sum())} · shortened {short[m].mean():.0%} · worth: {two(w, m)} · actual profit: "
                       f"{two(pl, m)}")
    m = pred >= 0
    out.append("\nJUDGED: everything rated 0 or better (needs worth AND actual profit over 0 on both halves):")
    out.append(f"  n{int(m.sum())} · shortened {short[m].mean():.0%} · middle price {np.median(d['ex10'][m]):.1f} · worth: "
               f"{two(w, m)} · actual profit: {two(pl, m)}" if m.any() else "  nothing was rated 0 or better")
    same = np.sign(coef[0]) == np.sign(coef[1])
    order = np.argsort(-np.minimum(np.abs(coef[0]), np.abs(coef[1])) * same)[:8]
    out.append("\nWHAT IT LEANS ON MOST (agreed by both halves): " + " · ".join(
        f"{names[k]} ({'good' if coef[0][k] > 0 else 'bad'})" for k in order if same[k]))
    return "\n".join(out)


def hunt(hist_path: str, base, mins: int = 120) -> str:
    year = steam.LOCK_YEAR if steam.FINAL else 2025
    d = load_at(hist_path, base, year, mins)
    n = len(d["bsp"])
    if n < 100:
        return "Not enough price histories yet (oddsdl --tenam)."
    idx = {(int(str(d["date"][i])[:10].replace("-", "")), _norm(d["horse"][i] or "")): i for i in range(n)}
    S, _k, _h = obvious.points(sqlite3.connect(hist_path, timeout=60), idx, n, {})
    return hunt_report(d, S, mins)


# ------------------------------------------------------------------ the list, for Harry to read
def backed_list(hist_path: str, base, start: str = "2025-12-01", end: str = "2025-12-31", top: int = 40) -> str:
    """Harry 22 Dec: 'see what has been backed from 10am till the off and see if we can spot a pattern'. The biggest
    shorteners, one by one, with what was known at 10am. Last December, so 2026 stays unseen; test tracks only, so any
    pattern he spots can be checked on tracks nobody has looked at."""
    import json
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("ATTACH DATABASE ? AS o", (f"file:{base / 'odds10.sqlite'}?mode=ro",))
    rows = [r for r in con.execute(
        "SELECT f.*, x.ex10 FROM features f JOIN o.p10 x ON x.race_id = f.race_id AND x.horse_id = f.horse_id"
        " WHERE f.date >= ? AND f.date <= ? AND f.bsp > 1 AND x.ex10 > 1 AND x.ex10 <= 21", (start, end)).fetchall()
        if int(hashlib.md5(str(r["course"]).encode()).hexdigest(), 16) % 2 == 1]
    con.close()
    if not rows:
        return "No runners with a proper 10am price in those dates yet (oddsdl --tenam)."
    short = sorted((r for r in rows if r["bsp"] < r["ex10"]), key=lambda r: r["bsp"] / r["ex10"])
    db = sqlite3.connect(hist_path, timeout=60)
    out = [f"BACKED FROM 10am TO THE OFF - {start} to {end}, test tracks only · {len(rows)} jumps runners at 20/1 or shorter, "
           f"{len(short)} shortened · the {min(top, len(short))} biggest moves (form: latest run last, X = didn't finish)"]
    for r in short[:top]:
        got = db.execute("SELECT raw FROM races WHERE race_id=?", (r["race_id"],)).fetchone()
        rc = json.loads(got[0]) if got else {}
        rn = _names(db, r["race_id"]).get(r["horse_id"], {})
        out.append("\n" + _line(r, rc, rn))
    db.close()
    pl = [(r["ex10"] - 1) * (1 - COMM) if r["won"] == 1 else -1.0 for r in short[:top]]
    out.append(f"\n{sum(r['won'] == 1 for r in short[:top])} of these {len(pl)} won. (They're picked because they shortened, "
               "so a profit here proves nothing: what counts is a pattern you could have seen at 10am.)")
    return "\n".join(out)


def _line(r, rc: dict, rn: dict) -> str:
    try:
        off = datetime.fromisoformat(str(r["off"]))
        from .tenam import UK
        when = f"{off.astimezone(UK) if off.tzinfo else off:%a %d %b %H:%M}"
    except ValueError:
        when = str(r["date"])
    fig = "".join("X" if p == 99 else "0" if p > 9 else str(int(p)) for p in (r["pos3"], r["pos2"], r["pos1"]) if p is not None)
    kind = ("handicap " if r["hcap"] else "") + ("hurdle" if r["code"] == "H" else "chase")
    res = "WON" if r["won"] == 1 else f"finished {r['pos']}" if r["pos"] else "didn't finish"
    days = f"{r['days_off']} days off" if r["days_off"] is not None else "no last run"
    return (f"{r['horse']} · {r['ex10']:.1f} -> {r['bsp']:.1f} · {res}\n"
            f"  {when} {r['course']} · {kind}, {rc.get('going') or '?'}, {r['field']} ran\n"
            f"  form {fig or '-'} · {days} · {rn.get('trainer') or '?'} / {rn.get('jockey') or '?'}\n"
            f"  {' · '.join(_tags(r, rn)) or 'nothing stands out'}")


def _tags(r, rn: dict) -> list:
    tags = []
    if not r["n_jumps"]:
        tags.append("first run over jumps")
    elif r["code"] == "C" and not r["n_code"]:
        tags.append("first run over fences")
    if r["hcap"] and not r["n_hcap"] and r["n_jumps"]:
        tags.append("first handicap")
    for col, txt in (("shp_w", "won at a similar track"), ("go_w", "won on this ground"), ("trip_w", "won at this trip"),
                     ("hot_w", "last race has worked out")):
        if r[col]:
            tags.append(txt)
    if r["trip_chg"] is not None and abs(r["trip_chg"]) >= 3:
        tags.append(f"{'up' if r['trip_chg'] > 0 else 'down'} {abs(r['trip_chg']):.0f}f")
    if r["go_chg"] is not None and abs(r["go_chg"]) >= 2:
        tags.append("much softer ground" if r["go_chg"] > 0 else "much quicker ground")
    if r["cls_chg"]:
        tags.append("down in class" if r["cls_chg"] > 0 else "up in class")
    if r["rating_chg2"] is not None and abs(r["rating_chg2"]) >= 3:
        tags.append(f"mark {r['rating_chg2']:+.0f}lb over 2 runs")
    if rn.get("headgear"):
        tags.append(f"headgear {rn['headgear']}")
    return tags


def _names(db, rid: str) -> dict:
    """horse_id -> its racecard entry (trainer, jockey, headgear), from the stored racecard, else the result."""
    import json
    import zlib
    for sql in ("SELECT raw FROM cards WHERE race_id=?", "SELECT raw FROM races WHERE race_id=?"):
        try:
            got = db.execute(sql, (rid,)).fetchone()
        except sqlite3.OperationalError:
            continue
        if got:
            rc = json.loads(zlib.decompress(got[0]) if isinstance(got[0], bytes) else got[0])
            out = {x.get("horse_id"): x for x in rc.get("runners") or []}
            if any(x.get("trainer") for x in out.values()):
                return out
    return {}


def _late_prices(hist_path: str, base, rows) -> dict:
    """(race_id, horse_id) -> (Betfair price 2 hours out, 1 hour out), from the stored histories."""
    import json
    import zlib
    raw = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    hist = sqlite3.connect(hist_path, timeout=60)
    old = hist.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    k2, k1 = ([lab for lab, _m in TIMES].index(x) for x in ("2 hours", "1 hour"))
    out = {}
    for r in rows:
        k = (r["race_id"], r["horse_id"])
        got = raw.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", k).fetchone()
        if not got and old:
            got = hist.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", k).fetchone()
        t = datetime.fromisoformat(str(r["off"]))
        if got and t.tzinfo:
            p = prices_at(exchange_line(json.loads(zlib.decompress(got[0]))), t)
            if p[k2] > 1 and p[k1] > 1:
                out[k] = (p[k2], p[k1])
    raw.close()
    hist.close()
    return out


def race_day(hist_path: str, base, day: str | None = None, late: bool = False) -> str:
    """Harry 22 Dec: one 2025 race day, every Class 4 and 5 jumps handicap, EVERY runner: who was backed from 10am and who
    wasn't, side by side. Test tracks only (the held-back ones stay unseen). No day given = the day with the most of them.
    late=True: backed from 2 hours / 1 hour out instead of 10am, and a day other than 20 March (already read)."""
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("ATTACH DATABASE ? AS o", (f"file:{base / 'odds10.sqlite'}?mode=ro",))
    if day and not "2025-03-17" <= day <= "2025-12-31":
        return "Pick a day from 2025-03-17 to 2025-12-31 (no 10am prices before that, and 2026 is locked)."
    rows = [r for r in con.execute(
        "SELECT f.*, x.ex10 FROM features f LEFT JOIN o.p10 x ON x.race_id = f.race_id AND x.horse_id = f.horse_id"
        " WHERE f.date >= ? AND f.date <= ? AND f.hcap = 1 AND f.cls IN (8, 9)",
        (day or "2025-03-17", day or "2025-12-31")).fetchall()
        if int(hashlib.md5(str(r["course"]).encode()).hexdigest(), 16) % 2 == 1]
    con.close()
    races: dict = {}
    for r in rows:
        races.setdefault(r["race_id"], []).append(r)
    races = {k: v for k, v in races.items() if sum(bool(r["ex10"] and r["bsp"]) for r in v) >= max(3, 0.8 * len(v))}
    if not races:
        return "No Class 4-5 handicaps with 10am prices on the test tracks that day - try another."
    if not day:
        n: dict = {}
        for v in races.values():
            if not (late and v[0]["date"] == "2025-03-20"):
                n[v[0]["date"]] = n.get(v[0]["date"], 0) + 1
        day = max(n, key=lambda d: (n[d], d))
        races = {k: v for k, v in races.items() if v[0]["date"] == day}
    lp = _late_prices(hist_path, base, [r for v in races.values() for r in v]) if late else {}

    def start(r):  # the price a move is measured from
        return lp.get((r["race_id"], r["horse_id"]), (None,))[0] if late else r["ex10"]
    db = sqlite3.connect(hist_path, timeout=60)
    from .tenam import UK
    out = [f"{datetime.fromisoformat(day):%A %d %B %Y} - every Class 4 and 5 jumps handicap (test tracks) · "
           + ("2 hours out -> 1 hour out -> " if late else "10am price -> ") + "Betfair SP · most backed first · form: latest run last, X = didn't finish"]
    go = ("good to firm", "good", "good to soft", "soft", "heavy")
    for rid, v in sorted(races.items(), key=lambda kv: str(kv[1][0]["off"])):
        r0 = v[0]
        off = datetime.fromisoformat(str(r0["off"]))
        off = off.astimezone(UK) if off.tzinfo else off
        g = go[int(r0["going5"])] if r0["going5"] is not None and r0["going5"] >= 0 else "?"
        out.append(f"\n=== {off:%H:%M} {r0['course']} · Class {int(r0['cls']) - 4} handicap "
                   f"{'hurdle' if r0['code'] == 'H' else 'chase'} · {r0['dist'] / 8:.1f} miles · {g} · {len(v)} ran")
        nm = _names(db, rid)
        ok = [r for r in v if start(r) and r["bsp"]]
        for r in sorted(ok, key=lambda r: r["bsp"] / start(r)):
            q = r["bsp"] / start(r)
            mark = "BACKED " if q <= 0.9 else "drifted" if q >= 1.1 else "steady "
            fig = "".join("X" if p == 99 else "0" if p > 9 else str(int(p)) for p in (r["pos3"], r["pos2"], r["pos1"])
                          if p is not None)
            rn = nm.get(r["horse_id"], {})
            res = "WON" if r["won"] == 1 else str(r["pos"]) if r["pos"] else "DNF"
            mid = f" -> {lp[(rid, r['horse_id'])][1]:.1f}" if late else ""
            out.append(f"{mark} {start(r):.1f}{mid} -> {r['bsp']:.1f} · {r['horse']} ({res}) · form {fig or '-'} · "
                       f"{r['days_off'] if r['days_off'] is not None else '?'} days · {rn.get('trainer') or '?'} / "
                       f"{rn.get('jockey') or '?'}" + "".join(f" · {t}" for t in _tags(r, rn)))
    db.close()
    al = [r for v in races.values() for r in v if start(r) and r["bsp"]]
    bk = [r for r in al if r["bsp"] / start(r) <= 0.9]
    out.append(f"\n{len(races)} races · {len(al)} horses · {len(bk)} backed (10%+ shorter), {sum(r['won'] == 1 for r in bk)} of "
               "those won")
    if late:
        lh = [r for r in al if r["bsp"] / lp[(r["race_id"], r["horse_id"])][1] <= 0.9]
        out.append(f"{len(lh)} were backed 10%+ in the last hour alone")
    return "\n".join(out)


def quick_back(base, start: str = "2025-11-01", end: str = "2025-11-30", both: bool = False) -> str:
    """Harry 22 Dec, from reading 20 March 2025: 2nd or 3rd last time AND back within 14 days, Class 4-5 jumps handicaps -
    do they get backed from 10am? One month first, test tracks only; both=True shows the held-back tracks as well.
    20 March itself is always left out: it's where the idea came from."""
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("ATTACH DATABASE ? AS o", (f"file:{base / 'odds10.sqlite'}?mode=ro",))
    end = end if steam.FINAL else min(end, "2025-12-31")
    rows = con.execute(
        "SELECT f.*, x.ex10 FROM features f JOIN o.p10 x ON x.race_id = f.race_id AND x.horse_id = f.horse_id"
        " WHERE f.date >= ? AND f.date <= ? AND f.date != '2025-03-20' AND f.hcap = 1 AND f.cls IN (8, 9) AND f.bsp > 1"
        " AND x.ex10 > 1 AND x.ex10 <= 21 ORDER BY f.date, f.off", (start, end)).fetchall()
    con.close()
    test_side = [int(hashlib.md5(str(r["course"]).encode()).hexdigest(), 16) % 2 == 1 for r in rows]
    out = [f"2nd OR 3rd LAST TIME, BACK WITHIN 14 DAYS - Class 4-5 jumps handicaps, {start} to {end} · 20/1 or shorter at 10am "
           "· bet at the proper 10am Betfair price · backed = 10%+ shorter by Betfair SP"]

    def near(r):
        return r["days_off"] is not None and r["days_off"] <= 14

    def plc(r):
        return r["pos1"] in (2, 3)

    def row(lab, m):
        if not m:
            return f"  {lab}: none"
        q = np.array([r["bsp"] / r["ex10"] for r in m])
        w = worth(np.array([r["ex10"] for r in m]), np.array([r["bsp"] for r in m]))
        pl = np.array([(r["ex10"] - 1) * (1 - COMM) if r["won"] == 1 else -1.0 for r in m])
        return (f"  {lab}: {len(m)} horses · backed {np.mean(q <= 0.9):.0%}, drifted 10%+ {np.mean(q >= 1.1):.0%} · worth at 10am "
                f"{w.mean():+.1%} · {sum(r['won'] == 1 for r in m)} won, {pl.sum():+.1f} pts ({pl.mean():+.0%})")
    for side, lab in ((True, "TEST TRACKS"), (False, "HELD-BACK TRACKS")):
        if not side and not both:
            continue
        rs = [r for r, t in zip(rows, test_side) if t == side]
        out.append(f"\n{lab}")
        out.append(row("THE RULE: 2nd/3rd, within 14 days", [r for r in rs if near(r) and plc(r)]))
        out.append(row("2nd/3rd, longer ago", [r for r in rs if not near(r) and plc(r)]))
        out.append(row("within 14 days, won last time", [r for r in rs if near(r) and r["pos1"] == 1]))
        out.append(row("within 14 days, 4th or worse", [r for r in rs if near(r) and not plc(r) and r["pos1"] != 1]))
        out.append(row("every horse in these races", rs))
    if not both:
        out.append("\nTHE HORSES:")
        for r, t in zip(rows, test_side):
            if t and near(r) and plc(r):
                res = "WON" if r["won"] == 1 else str(r["pos"]) if r["pos"] else "DNF"
                q = r["bsp"] / r["ex10"]
                out.append(f"  {'BACKED ' if q <= 0.9 else 'drifted' if q >= 1.1 else 'steady '} {r['ex10']:.1f} -> {r['bsp']:.1f} · "
                           f"{r['horse']} ({res}) · {r['date'][8:10]} {r['course']} · {int(r['pos1'])}{'nd' if r['pos1'] == 2 else 'rd'} "
                           f"{r['days_off']} days ago")
    return "\n".join(out)
