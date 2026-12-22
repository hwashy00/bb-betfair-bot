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
