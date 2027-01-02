"""Harry 2 Jan 2027, after his five reasons as rules (eyerules.py) came to nothing: 'let's just test one rule then, one rule to just flush out no chancers'. Agreed the same morning, before any result:

  A NO-CHANCER had a shocker in at least TWO of its last THREE runs over jumps.
  A SHOCKER = pulled up (or refused), beaten 30 lengths or more, or last of all and beaten more than 5.
  Falls, unseats, brought down, slipped up and carried out are skipped and the run before is used. A non-finish we can't read is skipped too. Fewer than three runs left: never a no-chancer.
  NO EXCUSE ('have to have no excuse though, tracks similar and ground'): a shocker only counts if the track and the ground were like today's. Track = galloping, sharp or stiff (samespot.py);
  ground = good, or soft/heavy.

Every night-before bet on rule L's list in 2025 and 2026 (GB Class 4-5 plus Ireland, main bookies at 6pm, as paid with Rule 4 off), using only runs before race day.

HOW STRICT THE EXCUSE IS. Two of three on a like track AND like ground may be too few to judge, so there are two steps. The one used is the first with 100+ no-chancers in each year, picked on
the COUNT alone before any result is worked out:
  1  a shocker counts only on a like track and like ground
  2  a shocker counts unless the track or the ground was different AND it had never run well (won or beaten 5 lengths or less) on that sort before: the excuse agreed for eyerules.py

WRITTEN DOWN BEFORE RUNNING. NO-CHANCERS ARE WORSE BETS if they're worth less than the rest at the same price, in both years, and over both by more than the give or take.
Both years were already open for rule L and this is the seventh go at crossing horses off the same bets, so passing earns a mark on the nightly list, judged live, and nothing comes off it."""
from __future__ import annotations

import csv
import json
import sqlite3
import zlib
from collections import defaultdict

import numpy as np

from .bspguess import CAP
from .careers import unpack
from .crossbar import like
from .eyerules import CHANCE, CROSSED, bets, well
from .factors import code
from .market2h import give_take
from .rulefour import YEARS
from .rules import going_group
from .samespot import sort_of_track

LEAST, MILES, CLOSE, LOOK, BAD = 100, 30.0, 5.0, 3, 2
SKIP = {"F", "UR", "BD", "SU", "CO", "NR", "DSQ", "VOI", "?"}
STEPS = ("a shocker counts only on a like track AND like ground", "a shocker counts unless the track or ground was different and it had never run well on that sort")


def soft(g) -> str:
    return "soft" if going_group(g) in ("soft", "heavy") else going_group(g)


def shocker(x: dict) -> bool:
    if x["pos"] is None:
        return True
    return x["ovr"] is not None and x["ovr"] >= MILES or bool(x["field"]) and 1 < x["field"] <= x["pos"] and (x["ovr"] is None or x["ovr"] > CLOSE)


def counts(x: dict, before: list, track: str, ground: str, step: int) -> bool:
    """Is it a shocker with no excuse, for a race at this sort of track on this ground?"""
    if not shocker(x) or "?" in (track, ground, x["track"], x["ground"]):
        return False
    if step == 1:
        return x["track"] == track and x["ground"] == ground
    return all(x[k] == now or any(well(b) and b[k] == x[k] for b in before) for k, now in (("track", track), ("ground", ground)))


def no_chance(runs: list[dict], day: str, track: str, ground: str, step: int) -> bool:
    past = [x for x in runs if x["day"] < day and x["jumps"] and x["how"] not in SKIP]
    return len(past) >= LOOK and sum(counts(past[i], past[:i], track, ground, step) for i in range(len(past) - LOOK, len(past))) >= BAD


def how_it_ended(db, want: list[tuple]) -> dict:
    """{(race, horse): 'PU', 'F', 'UR'...} for the runs that didn't finish, '?' if the result doesn't say. A race at a time: the server has 1GB.
    Three places: `races` (the last 12 months and since), `oldraces` (2016-23), and each horse's own `careers` record, the only one with 2024-25."""
    by, out = defaultdict(list), {}
    for r, h in want:
        by[r].append(h)
    tabs = [t for t in ("races", "oldraces") if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()]
    for r, hs in by.items():
        pos = {}
        for t in tabs:
            got = db.execute(f"SELECT raw FROM {t} WHERE race_id = ?", (r,)).fetchone()
            if got:
                try:
                    rc = json.loads(zlib.decompress(got[0]) if isinstance(got[0], bytes) else got[0])
                except (ValueError, zlib.error):
                    continue
                pos = {x.get("horse_id"): str(x.get("position") or "").strip().upper() for x in rc.get("runners") or []}
                break
        for h in hs:
            out[(r, h)] = pos.get(h) or "?"
    left = defaultdict(set)
    for (r, h), v in out.items():
        if v == "?":
            left[h].add(r)
    if left and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='careers'").fetchone():
        for h, rs in left.items():
            got = db.execute("SELECT raw FROM careers WHERE horse_id = ?", (h,)).fetchone()
            try:
                mine = unpack(got[0]) if got else []
            except (ValueError, zlib.error):
                continue
            for rc in mine:
                if rc.get("race_id") in rs:
                    me = next((x for x in rc.get("runners") or [] if x.get("horse_id") == h), {})
                    out[(rc["race_id"], h)] = str(me.get("position") or "").strip().upper() or "?"
    return out


def mark(rows: list[dict], hist_path: str) -> tuple[list[dict], dict]:
    """The bets with no-chancer or not at each step, top weight, and the last few runs in words. And how the non-finishes split."""
    db = sqlite3.connect(hist_path, timeout=120)
    db.execute("PRAGMA temp_store = FILE")
    db.execute("CREATE TEMP TABLE want (k TEXT PRIMARY KEY)")
    db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(r["race"],) for r in rows])
    race = {r: (c, g, mx, mn) for r, c, g, mx, mn in db.execute("SELECT ra.race_id, ra.course, ra.going, ra.wmax, ra.wmin FROM want JOIN races2 ra ON ra.race_id = want.k")}
    db.execute("DELETE FROM want")
    db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(r["horse"],) for r in rows])
    runs, me = defaultdict(list), {}
    for h, n, wt, r, d, t, c, g, field, pos, nf, ovr in db.execute("SELECT ru.horse_id, ru.horse, ru.wt, ru.race_id, substr(ra.date, 1, 10), ra.type, ra.course, ra.going, ra.field, ru.pos, ru.nf, ru.ovr FROM want JOIN runs ru"
                                                                   " ON ru.horse_id = want.k JOIN races2 ra USING(race_id)"):
        me[(r, h)] = (n, wt, None if nf else pos)
        runs[h].append(dict(race=r, day=d, jumps=code(str(t or "")) in ("H", "C"), course=c, track=sort_of_track(c), ground=soft(g), field=field, pos=None if nf else pos, ovr=0.0 if pos == 1 else ovr, how=""))
    off = [(x["race"], h) for h, v in runs.items() for x in v if x["jumps"] and x["pos"] is None]
    print(f"  reading how {len(off)} non-finishes ended", flush=True)
    how, split = how_it_ended(db, off), defaultdict(int)
    db.close()
    for h, v in runs.items():
        v.sort(key=lambda x: x["day"])
        for x in v:
            if (x["race"], h) in how:
                x["how"] = how[(x["race"], h)]
                split[x["how"]] += 1
    out = []
    for r in rows:
        c, g, mx, mn = race.get(r["race"], ("?", "", None, None))
        name, wt, pos = me.get((r["race"], r["horse"]), ("?", None, None))
        past = [x for x in runs[r["horse"]] if x["day"] < r["day"] and x["jumps"] and x["how"] not in SKIP][-LOOK:]
        words = " | ".join(f"{x['day']} {x['course']} {x['ground']} " + (x["how"] if x["pos"] is None else f"{x['pos']} of {x['field']}" + (f" btn {x['ovr']:g}" if x["ovr"] else "")) for x in past[::-1])
        out.append(r | dict(name=name, course=c, going=g, pos=pos, last3=words, top=bool(wt and mx and wt >= mx and mx - (mn or mx) >= 7))
                   | {f"s{k}": no_chance(runs[r["horse"]], r["day"], sort_of_track(c), soft(g), k) for k in (1, 2)})
    return out, split


def report(rows: list[dict]) -> tuple[str, int]:
    """The write-up, and the step it used (0 = none had enough)."""
    x = {k: np.array([r[k] for r in rows], float) for k in ("took", "paid", "bsp", "cut")} | {k: np.array([r[k] for r in rows], bool) for k in ("won", "lost", "top", "s1", "s2")}
    x |= dict(race=np.array([r["race"] for r in rows], object), ire=np.array([r["region"] == "IRE" for r in rows], bool))
    year, every = np.array([r["day"][:4] for r in rows]), np.ones(len(rows), bool)
    each = {k: [int((x[f"s{k}"] & (year == str(y))).sum()) for y in YEARS] for k in (1, 2)}
    step = next((k for k in (1, 2) if min(each[k]) >= LEAST), 0)
    out = ["NO-CHANCERS, ON RULE L'S LIST · GB Class 4-5 plus Ireland, main bookies at 6pm THE NIGHT BEFORE, as paid with Rule 4 off",
           "  a shocker in 2+ of its last 3 jumps runs (pulled up, beaten 30+ lengths, or last and beaten more than 5), falls skipped", "\nHOW MANY, before looking at any result"]
    out += [f"  {k}. {STEPS[k - 1]}: " + " · ".join(f"{y} {n}" for y, n in zip(YEARS, each[k])) + ("  <- USED" if k == step else "") for k in (1, 2)]
    if not step:
        return "\n".join([*out, f"\nVERDICT: TOO FEW TO JUDGE, {LEAST} needed each year"]), 0
    v, got, A = np.minimum(x["paid"] / x["bsp"], CAP) - 1, np.where(x["won"], x["paid"] - 1, -1.0), x[f"s{step}"]

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · beat SP {(v[m] > 0).mean():.0%} · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%}")
    for lab, m in [*((str(y), year == str(y)) for y in YEARS), ("BOTH YEARS", every)]:
        out += [f"\n{lab}", row("NO-CHANCERS", m & A), row("the rest", m & ~A)]
    b, c = like(v, [A], x, every)
    g, by = 2 * float(c[0, 0] ** 0.5), [float(like(v, [A], x, year == str(y))[0][0]) for y in YEARS]
    out += ["\nJUST TO LOOK AT", row("no-chancers with top weight", A & x["top"]), row("top weight, not a no-chancer", ~A & x["top"])]
    works = b[0] < -g and max(by) < 0
    return "\n".join([*out, "\nVERDICT (written down before running): " + ("NO-CHANCERS ARE WORSE BETS - a mark on the list, judged live" if works else "NOT SHOWN - no mark")
                      + f" · {b[0]:+.1%} against the rest at the same price (give or take {g:.1%}) · " + " · ".join(f"{y} {d:+.1%}" for y, d in zip(YEARS, by))]), step


def agree(rows: list[dict], base, step: int) -> str:
    """Does the rule see what Harry saw? His 15 calls of 1 Jan against it, no results."""
    p = base / "clouds.json"
    if not p.exists() or not step:
        return ""
    xs, at = json.loads(p.read_text()), {(r["race"], str(r["name"]).strip().lower()): r for r in rows}
    hit = {k: [at.get((xs[i - 1]["race"], str(xs[i - 1]["horse"]).strip().lower())) for i in ids if i <= len(xs)] for k, ids in (("out", CROSSED), ("in", CHANCE))}
    say = lambda k: (sum(r[f"s{step}"] for r in hit[k] if r), sum(r is not None for r in hit[k]))  # noqa: E731
    return "\nAGAINST HIS 15 CALLS: it throws out {} of the {} he crossed off, and {} of the {} he gave a chance".format(*say("out"), *say("in"))


def sheet(rows: list[dict], path, step: int) -> int:
    lot = [r for r in rows if r[f"s{step}"]]
    with open(path, "w", newline="") as f:
        o = csv.writer(f)
        o.writerow(["Horse", "Date", "Course", "Going", "Last three runs (latest first, falls skipped)", "Top weight?", "We said", "Price taken", "Paid after Rule 4", "SP", "Beat SP?", "Finished", "Won or lost on 5 pounds"])
        for r in sorted(lot, key=lambda r: (r["day"], r["course"] or "", r["name"] or "")):
            o.writerow([r["name"], r["day"], r["course"], r["going"], r["last3"], "yes" if r["top"] else "", round(r["ours"], 1), r["took"], round(r["paid"], 2), round(r["bsp"], 2), "yes" if r["paid"] > r["bsp"] else "no",
                        "WON" if r["won"] else r["pos"] or "didn't finish", round(5 * (r["paid"] - 1) if r["won"] else -5, 2)])
    return len(lot)


def run(hist_path: str, base, send=None) -> str:
    rows = bets(hist_path, base)
    if not rows:
        return "No night-before prices found."
    rows, split = mark(rows, hist_path)
    txt, step = report(rows)
    txt += agree(rows, base, step) + "\n  non-finishes over their careers: " + " · ".join(f"{k.replace('?', 'cannot tell')} {n}" for k, n in sorted(split.items(), key=lambda s: -s[1]))
    if step and send:
        path = base / "no_chancers.csv"
        n = sheet(rows, path, step)
        txt += f"\n  all {n} no-chancers, with their last three runs and how they did, " + ("have gone to your Telegram" if send(str(path), f"The {n} no-chancers: last three runs and how each one did") else "didn't send")
    return txt
