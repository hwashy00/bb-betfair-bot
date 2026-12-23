"""Harry 23 Dec: tracks that ride like Aintree over hurdles - Bangor, Taunton, Newton Abbot, Stratford. Aintree's own
results said being up with the pace was the thing, but only seen afterwards. So: horses that USUALLY lead, known before the
race. Do they beat their price in handicap hurdles at these five?

Style = where it raced in up to its last 6 jumps runs that have a comment on file (needs 2+). Usually leads = led in 2 or
more of them (the same rule as our pace tables). Written down before running. Comments are thin before mid-2024, so this
is mostly mid-2024 to 2025. 2026 locked."""
from __future__ import annotations

import sqlite3
from collections import defaultdict

import numpy as np

from . import steam
from .courses import _clean
from .factors import code
from .shorten import COMM

TRACKS = ("Aintree", "Bangor", "Taunton", "Newton Abbot", "Stratford")
SCORE = {"F": 1, "P": 2, "M": 3, "H": 4}
GROUPS = ("usually leads", "usually prominent", "usually midfield", "usually held up")


def habit(styles: list) -> str | None:
    """styles = recent runs, newest first, None where nothing's on file."""
    s = [x for x in styles[:6] if x in SCORE]
    if len(s) < 2:
        return None
    if s.count("F") >= 2:
        return GROUPS[0]
    a = sum(SCORE[x] for x in s) / len(s)
    return GROUPS[1] if a <= 2.3 else GROUPS[2] if a < 3.3 else GROUPS[3]


def load(hist_path: str, base, first: str = "2023-01-01") -> list[dict]:
    end = ("2026-01-01", "2027-01-01") if steam.FINAL else (first, "2026-01-01")
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    want = {_clean(t).lower() for t in TRACKS}
    names = [r[0] for r in con.execute("SELECT DISTINCT course FROM features") if r[0] and _clean(r[0]).lower() in want]
    rows = [dict(r) for r in con.execute(
        f"SELECT race_id, horse_id, horse, date, course, field, bsp, won, pos FROM features WHERE course IN ({','.join('?' * len(names))})"
        " AND code='H' AND hcap=1 AND date >= ? AND date < ?", (*names, *end)).fetchall()]
    con.close()
    px = {}
    o = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    for r in rows:
        px[(r["race_id"], r["horse_id"])] = o.execute("SELECT ex10, ex60 FROM p10 WHERE race_id=? AND horse_id=?",
                                                      (r["race_id"], r["horse_id"])).fetchone() or (None, None)
    o.close()
    db = sqlite3.connect(hist_path, timeout=60)
    for r in rows:
        day = str(r["date"])[:10]
        runs = db.execute("SELECT ra.date, ra.type, ru.style, ru.race_id FROM runs ru JOIN races2 ra USING(race_id)"
                          " WHERE ru.horse_id=?", (r["horse_id"],)).fetchall()
        prev = sorted((x for x in runs if str(x[0])[:10] < day and code(str(x[1] or "")) in ("H", "C")), key=lambda x: str(x[0]), reverse=True)
        r["habit"] = habit([x[2] for x in prev])
        r["did"] = next((x[2] for x in runs if x[3] == r["race_id"]), None)
        r["ex10"], r["ex60"] = px[(r["race_id"], r["horse_id"])]
    db.close()
    lead = defaultdict(int)
    for r in rows:
        lead[r["race_id"]] += r["habit"] == GROUPS[0]
    for r in rows:
        r["leaders"] = lead[r["race_id"]]
    return rows


def stat(rs: list[dict], key: str = "bsp") -> str:
    if not rs:
        return "none"
    w, e = sum(r["won"] == 1 for r in rs), sum(1 / r["bsp"] for r in rs)
    pl = np.mean([(r[key] - 1) * (1 - COMM) if r["won"] == 1 else -1.0 for r in rs])
    return f"{len(rs)} ran · {w} won v {e:.1f} expected ({w / e - 1:+.0%}) · profit {pl:+.0%}"


def report(rows: list[dict]) -> str:
    b = [r for r in rows if r["bsp"] and 1 < r["bsp"] <= 21]
    k = [r for r in b if r["habit"]]
    yrs = sorted({str(r["date"])[:4] for r in b})
    out = ["HORSES THAT USUALLY LEAD, at Aintree, Bangor, Taunton, Newton Abbot and Stratford · handicap hurdles · 20/1 or shorter · "
           "led in 2+ of their last 6 runs, known before the race · winners against Betfair SP, profit at SP after commission",
           "  running style known: " + " | ".join(
               f"{y} {np.mean([bool(r['habit']) for r in b if str(r['date'])[:4] == y]):.0%} of "
               f"{sum(str(r['date'])[:4] == y for r in b)}" for y in yrs),
           f"\nEVERY HORSE with a known style: {stat(k)}", "\nBY USUAL STYLE:"]
    out += [f"  {g}{' (JUDGED)' if g == GROUPS[0] else ''}: {stat([r for r in k if r['habit'] == g])}" for g in GROUPS]
    L = [r for r in k if r["habit"] == GROUPS[0]]
    out += ["\nTHE USUAL LEADERS, split:", f"  only one in the race: {stat([r for r in L if r['leaders'] == 1])}",
            f"  two or more in the race: {stat([r for r in L if r['leaders'] >= 2])}"]
    out += [f"  {t}: {stat([r for r in L if _clean(r['course']).lower() == _clean(t).lower()])}" for t in TRACKS]
    out += [f"  {y}: {stat([r for r in L if str(r['date'])[:4] == y])}" for y in yrs]
    did = [r for r in L if r["did"] in SCORE]
    if did:
        out.append(f"  they really did lead {np.mean([r['did'] == 'F' for r in did]):.0%} of the time, prominent "
                   f"{np.mean([r['did'] == 'P' for r in did]):.0%}")
    for key, lab in (("ex10", "10am"), ("ex60", "1 hour before")):
        x = [r for r in L if r[key] and 1 < r[key] <= 21]
        a = [r for r in k if r[key] and 1 < r[key] <= 21]
        if len(x) >= 20:
            out.append(f"  taking the {lab} price (from March 2025): {stat(x, key)} · price v SP {np.mean([r[key] / r['bsp'] for r in x]) - 1:+.0%} "
                       f"(every horse {np.mean([r[key] / r['bsp'] for r in a]) - 1:+.0%})")
    return "\n".join(out)
