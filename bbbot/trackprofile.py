"""Harry 23 Dec: 'we're testing too broad' -> one track, one type of race, learnt properly. First: Aintree handicap hurdles.

What has mattered there: winners against what Betfair SP expected, and profit at SP. STUDY YEARS 2016-2022 only; 2023-25
stay unseen to check any idea on, and 2026 stays locked. The one exception is running style, which is only on file for
recent years, so that part shows 2023-25 and an idea built on it can only be checked on 2026."""
from __future__ import annotations

import json
import sqlite3
import zlib
from collections import Counter, defaultdict

import numpy as np

from .courses import _clean

COMM = 0.02
STUDY = ("2016", "2022")
GO = ("good to firm", "good", "good to soft", "soft", "heavy")


def load(feat_path: str, course: str, code: str = "H") -> list[dict]:
    """Every handicap runner there (2016-2025) with its last run's track and result added."""
    con = sqlite3.connect(f"file:{feat_path}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    # one pass over the table: looking horses up one at a time took a full scan each
    by: dict = defaultdict(list)
    for r in con.execute("SELECT * FROM features WHERE date < '2026-01-01' AND horse_id IN (SELECT horse_id FROM features"
                         " WHERE course=? AND code=? AND hcap=1) ORDER BY horse_id, date, off", (course, code)):
        by[r["horse_id"]].append(r)
    out = []
    for rs in by.values():
        won_here = ran_here = 0
        for k, r in enumerate(rs):
            if r["course"] == course and r["code"] == code and r["hcap"]:
                d = dict(r)
                p = rs[k - 1] if k else None
                d.update(year=str(r["date"])[:4], last_course=p["course"] if p else None, last_code=p["code"] if p else None,
                         won_here=won_here, ran_here=ran_here)
                out.append(d)
            if r["course"] == course:
                ran_here += 1
                won_here += r["won"] == 1
    con.close()
    return out


def add_people(hist_path: str, rows: list[dict]) -> None:
    db = sqlite3.connect(hist_path, timeout=60)
    names: dict = {}
    cards = db.execute("SELECT 1 FROM sqlite_master WHERE name='cards'").fetchone()
    for rid in {r["race_id"] for r in rows}:
        got = {h: (t, j, s) for h, t, j, s in db.execute("SELECT horse_id, trainer_id, jockey_id, style FROM runs WHERE race_id=?", (rid,)).fetchall()}
        raw = db.execute("SELECT raw FROM cards WHERE race_id=?", (rid,)).fetchone() if cards else None
        if raw:
            for x in json.loads(zlib.decompress(raw[0])).get("runners") or []:
                names[x.get("trainer_id")] = x.get("trainer")
        for r in rows:
            if r["race_id"] == rid:
                r["trainer_id"], _j, r["style"] = got.get(r["horse_id"], (None, None, None))
    db.close()
    for r in rows:
        r["trainer"] = names.get(r.get("trainer_id"))


def stat(rs: list[dict]) -> str:
    rs = [r for r in rs if r["bsp"] and r["bsp"] > 1]
    if not rs:
        return "none"
    w, e = sum(r["won"] == 1 for r in rs), sum(1 / r["bsp"] for r in rs)
    pl = np.mean([(r["bsp"] - 1) * (1 - COMM) if r["won"] == 1 else -1.0 for r in rs])
    return f"{len(rs)} ran · {w} won v {e:.1f} expected · profit {pl:+.0%}"


def report(rows: list[dict], course: str) -> str:
    st = [r for r in rows if STUDY[0] <= r["year"] <= STUDY[1]]
    races = defaultdict(list)
    for r in st:
        races[r["race_id"]].append(r)
    if not races:
        return f"No handicap hurdles found at {course}."
    b = [r for r in st if r["bsp"] and 1 < r["bsp"] <= 21]
    out = [f"{course.upper()} HANDICAP HURDLES, {STUDY[0]}-{STUDY[1]} (2023-25 left unseen, 2026 locked) · 20/1 or shorter · winners "
           "against what Betfair SP expected · profit at SP after commission",
           f"  {len(races)} races, {np.mean([len(v) for v in races.values()]):.0f} runners on average · by class: "
           + ", ".join(f"Class {c - 4 if c and c >= 5 else '1-3 graded' if c else '?'}: {n}" for c, n in sorted(
               Counter((v[0]["cls"] or 0) for v in races.values()).items()))
           + " · by month: " + ", ".join(f"{m}:{n}" for m, n in sorted(Counter(str(v[0]["date"])[5:7] for v in races.values()).items())),
           f"  every horse: {stat(b)}"]
    fav = [min((r for r in v if r["bsp"]), key=lambda r: r["bsp"]) for v in races.values() if any(r["bsp"] for r in v)]
    out.append(f"  favourites: {stat(fav)}")

    def block(title, items, least=20):
        out.append(f"\n{title}")
        for lab, f in items:
            rs = [r for r in b if f(r)]
            if len(rs) >= least:
                out.append(f"  {lab}: {stat(rs)}")
    def num(r, k):
        return r[k] if r[k] is not None else -999
    wt = {id(r): sorted((x["wt"] or 0 for x in races[r["race_id"]]), reverse=True).index(r["wt"] or 0) / max(1, len(races[r["race_id"]])) for r in b}
    block("GROUND", [(g, lambda r, k=k: r["going5"] == k) for k, g in enumerate(GO)])
    block("TRIP", [("2m-2m2f", lambda r: 0 < num(r, "dist") <= 18.5), ("2m3f-2m6f", lambda r: 18.5 < num(r, "dist") <= 22.5),
                   ("2m7f+", lambda r: num(r, "dist") > 22.5)])
    block("RUNNERS", [("up to 10", lambda r: r["field"] <= 10), ("11-15", lambda r: 11 <= r["field"] <= 15), ("16+", lambda r: r["field"] >= 16)])
    block("PRICE", [("up to 5/1", lambda r: r["bsp"] <= 6), ("5/1-10/1", lambda r: 6 < r["bsp"] <= 11), ("10/1-20/1", lambda r: r["bsp"] > 11)])
    block("WEIGHT", [("top third", lambda r: wt[id(r)] < 1 / 3), ("middle", lambda r: 1 / 3 <= wt[id(r)] < 2 / 3), ("bottom third", lambda r: wt[id(r)] >= 2 / 3)])
    block("AGE", [("4-5", lambda r: 0 < num(r, "age") <= 5), ("6-7", lambda r: num(r, "age") in (6, 7)), ("8+", lambda r: num(r, "age") >= 8)])
    block("DAYS OFF", [("up to 21", lambda r: 0 <= num(r, "days_off") <= 21), ("22-45", lambda r: 21 < num(r, "days_off") <= 45),
                       ("46-120", lambda r: 45 < num(r, "days_off") <= 120), ("121+", lambda r: num(r, "days_off") > 120)])
    block("LAST TIME OUT", [("won", lambda r: r["pos1"] == 1), ("2nd-3rd", lambda r: r["pos1"] in (2, 3)), ("4th or worse", lambda r: 4 <= num(r, "pos1") < 99),
                            ("didn't finish", lambda r: r["pos1"] == 99)])
    block("COURSE FORM", [("won here before", lambda r: r["won_here"] > 0), ("ran here, never won", lambda r: r["ran_here"] and not r["won_here"]),
                          ("first time here", lambda r: not r["ran_here"])])
    block("EXPERIENCE", [("up to 5 jumps runs", lambda r: num(r, "n_jumps") <= 5), ("6-12", lambda r: 6 <= num(r, "n_jumps") <= 12),
                         ("13+", lambda r: num(r, "n_jumps") >= 13), ("dropping in class", lambda r: num(r, "cls_chg") > 0),
                         ("same class", lambda r: r["cls_chg"] == 0), ("up in class", lambda r: -999 < num(r, "cls_chg") < 0)])
    for title, key, least in (("WHERE THEY LAST RAN (20+ runners)", "last_course", 20), ("TRAINERS (15+ runners)", "trainer", 15)):
        c = Counter(r.get(key) for r in b if r.get(key))
        block(title, [(k, lambda r, k=k: r.get(key) == k) for k, n in c.most_common(14) if n >= least], least)
    late = [r for r in rows if r["year"] >= "2023" and r.get("style") and r["bsp"] and r["bsp"] > 1]
    out.append(f"\nHOW THEY WERE RIDDEN, 2023-25, any price ({len({r['race_id'] for r in late})} races with it on file)")
    for s, lab in (("F", "led"), ("P", "prominent"), ("M", "midfield"), ("H", "held up")):
        rs = [r for r in late if r["style"] == s]
        if rs:
            out.append(f"  {lab}: {stat(rs)}")
    return "\n".join(out)


def run(hist_path: str, base, course: str = "Aintree") -> str:
    con = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    known = {r[0] for r in con.execute("SELECT DISTINCT course FROM features")}
    con.close()
    c = next((k for k in known if k and _clean(k).lower() == _clean(course).lower()), course)
    rows = load(str(base / "features.sqlite"), c)
    add_people(hist_path, rows)
    return report(rows, c)
