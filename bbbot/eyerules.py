"""Harry 1 Jan 2027, after calling 15 of the blind list (docs/EYE.md) and giving his reasons: 'can we do anything with this as it's taking me ages.' His reasons turned into rules, and run
over every night-before bet on rule L's list in 2025 and 2026 (GB Class 4-5 plus Ireland, main bookies at 6pm, as paid with Rule 4 off). He gave them without seeing a result.

CROSS IT OFF if any ONE of these, from what was known the night before, runs over hurdles and fences unless it says so. Poor = beaten 15 lengths or more, or didn't finish. Well = won or
beaten 5 lengths or less. Track = galloping, sharp or stiff; ground = good, soft or heavy, as in samespot.py.
  FORM    out of form, no excuse: its last two runs were both poor, and neither had an excuse (a type of track or a ground that isn't tomorrow's and that it had never run well on before)
  GROUND  hates the ground: three or more runs on tomorrow's ground and never ran well
  OLD     too old and out of form: 10 or older, and poor last time
  BREAK   not off the break: 60+ days off (any sort of race), and it has never run well over jumps after 60+ days off or first time out
  TRIP    won't get the trip: two furlongs or more further than it has ever run well over, and the breeding doesn't say it should stay (clouds.py)
A fall still counts as didn't finish here; that's the next test.

WRITTEN DOWN BEFORE RUNNING, 100+ on each side in each year. Both years were already open for rule L:
  HIS EYE WORKS  the crossed-off ones are worth less than the rest at the same price, in both years, and over both by more than the give or take -> a cross on the nightly list, judged live
  LEAVE THEM OUT that, and they don't beat SP in either year
Each reason is judged by the same bar by itself. That's five more goes, so one passing alone is only worth a mark."""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections import defaultdict
from datetime import date

import numpy as np

from .bspguess import CAP
from .crossbar import like
from .factors import code
from .market2h import give_take
from .rulefour import YEARS, collect
from .rules import going_group
from .samespot import sort_of_track

LEAST, POOR, WELL, OFF, OLD, FURTHER = 100, 15.0, 5.0, 60, 10, 2.0
REASONS = (("form", "FORM: last two runs poor, no excuse"), ("ground", "GROUND: 3+ runs on it, never ran well"), ("old", "OLD: 10 or older and poor last time"), ("brk", "BREAK: 60+ days off, never run well fresh"),
           ("trip", "TRIP: 2f+ further than it's run well over, breeding doesn't say stay"))
CHANCE, CROSSED = (2, 4, 8, 445, 448, 449, 450), (3, 5, 6, 10, 446, 451, 452, 453)      # his calls on 1 Jan 2027, by number on the blind list


def bets(hist_path: str, base) -> list[dict]:
    """Every bet on the list in both years. Kept in a file, because working it out takes 20 minutes; delete lbets.json to start again."""
    p = base / "lbets.json"
    if p.exists():
        return json.loads(p.read_text())
    keep = ("race", "horse", "day", "region", "n", "lost", "cut", "ours", "took", "paid", "bsp", "won")
    rows = [{k: r[k].item() if hasattr(r[k], "item") else r[k] for k in keep} for r in collect(hist_path, base)[0]]
    if rows:
        p.write_text(json.dumps(rows))
    return rows


def poor(x: dict) -> bool:
    return x["pos"] is None or (x["ovr"] is not None and x["ovr"] >= POOR)


def well(x: dict) -> bool:
    return x["pos"] is not None and x["ovr"] is not None and x["ovr"] <= WELL


def excused(x: dict, before: list, track: str, ground: str) -> bool:
    return any("?" not in (x[k], now) and x[k] != now and not any(well(b) and b[k] == x[k] for b in before) for k, now in (("track", track), ("ground", ground)))


def judge(runs: list[dict], day: str, track: str, ground: str, dist: float | None, age: int | None) -> dict:
    """Which of his reasons fit, bar the breeding: trip is True when it only needs the breeding to settle it. runs = the horse's whole career, oldest first."""
    ago = lambda a, b: (date.fromisoformat(b) - date.fromisoformat(a)).days  # noqa: E731
    every = [x for x in runs if x["day"] < day]
    past = [x for x in every if x["jumps"]]
    out = dict(form=False, ground=False, old=False, brk=False, trip=False)
    if not past:
        return out
    if len(past) > 1:
        out["form"] = all(poor(past[i]) and not excused(past[i], past[:i], track, ground) for i in (len(past) - 1, len(past) - 2))
    on = [x for x in past if x["ground"] == ground != "?"]
    out["ground"] = len(on) >= 3 and not any(map(well, on))
    out["old"] = bool(age and age >= OLD and poor(past[-1]))
    if ago(every[-1]["day"], day) >= OFF:
        out["brk"] = not any(x["jumps"] and well(x) and (i == 0 or ago(every[i - 1]["day"], x["day"]) >= OFF) for i, x in enumerate(every))
    far = max((x["dist"] for x in past if well(x) and x["dist"]), default=None)
    out["trip"] = bool(far and dist and dist - far >= FURTHER)
    return out


class Stays:
    """What the breeding says about staying, for the few that need asking. The same sums as clouds.breeding."""

    def __init__(self, db, ped: dict, horses: set):
        self.db, self.ped = db, {h: ped.get(h, ("", "", "")) for h in horses}
        need = {(k, self.ped[h][k]) for h in horses for k in range(3) if self.ped[h][k]}
        kids = defaultdict(list)
        for h, p in ped.items():
            for k in range(3):
                if (k, p[k]) in need:
                    kids[(k, p[k])].append(h)
        self.wins = {}
        db.execute("DROP TABLE IF EXISTS temp.kin")
        db.execute("CREATE TEMP TABLE kin (k TEXT PRIMARY KEY)")
        for who, hs in kids.items():
            db.execute("DELETE FROM kin")
            db.executemany("INSERT OR IGNORE INTO kin VALUES (?)", [(h,) for h in hs])
            self.wins[who] = [(str(d)[:10], f, h) for h, d, f, t in db.execute("SELECT ru.horse_id, ra.date, ra.dist, ra.type FROM kin JOIN runs ru ON ru.horse_id = kin.k JOIN races2 ra USING(race_id) WHERE ru.pos = 1 AND ru.nf = 0")
                              if f and code(str(t or "")) in ("H", "C")]
        self.usual = db.execute("SELECT AVG(dist) FROM races2 WHERE (type LIKE '%hurdle%' OR type LIKE '%chase%') AND dist > 0").fetchone()[0] or 20.0

    def yes(self, horse: str, day: str) -> bool:
        lean = []
        for k in range(3):
            won = [f for d, f, h in self.wins.get((k, self.ped[horse][k]), ()) if d < day and h != horse]
            if won:
                lean.append((float(np.mean(won)) - self.usual) * len(won) / (len(won) + 10))
        return bool(lean) and float(np.mean(lean)) >= 0.7


def mark(rows: list[dict], hist_path: str, base) -> list[dict]:
    """The bets with his reasons and the horse's name on them."""
    from .bredfor import pedigrees
    db = sqlite3.connect(hist_path, timeout=120)
    db.execute("PRAGMA temp_store = FILE")
    db.execute("CREATE TEMP TABLE want (k TEXT PRIMARY KEY)")
    db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(r["race"],) for r in rows])
    where = {r: (c, g, f) for r, c, g, f in db.execute("SELECT ra.race_id, ra.course, ra.going, ra.dist FROM want JOIN races2 ra ON ra.race_id = want.k")}
    race = {r: (sort_of_track(c), going_group(g), f) for r, (c, g, f) in where.items()}
    db.execute("DELETE FROM want")
    db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(r["horse"],) for r in rows])
    runs, name, age, pos_ = defaultdict(list), {}, {}, {}
    for h, n, a, r, d, t, c, g, f, pos, nf, ovr in db.execute("SELECT ru.horse_id, ru.horse, ru.age, ru.race_id, ra.date, ra.type, ra.course, ra.going, ra.dist, ru.pos, ru.nf, ru.ovr FROM want JOIN runs ru ON ru.horse_id = want.k"
                                                              " JOIN races2 ra USING(race_id)"):
        name[(r, h)], age[(r, h)], pos_[(r, h)] = n, a, None if nf else pos
        runs[h].append(dict(day=str(d)[:10], jumps=code(str(t or "")) in ("H", "C"), track=sort_of_track(c), ground=going_group(g), dist=f, pos=None if nf else pos, ovr=0.0 if pos == 1 else ovr))
    for v in runs.values():
        v.sort(key=lambda x: x["day"])
    out = [r | dict(name=name.get((r["race"], r["horse"]), "?"), course=where.get(r["race"], ("?",))[0], going=where.get(r["race"], ("", ""))[1], age=age.get((r["race"], r["horse"])), pos=pos_.get((r["race"], r["horse"]))) | judge(runs[r["horse"]], r["day"], *race.get(r["race"], ("?", "?", None)), age.get((r["race"], r["horse"]))) for r in rows]
    ask = {r["horse"] for r in out if r["trip"]}
    if ask:
        print(f"  asking the breeding about {len(ask)} horses", flush=True)
        s = Stays(db, pedigrees(hist_path, base), ask)
        for r in out:
            r["trip"] = r["trip"] and not s.yes(r["horse"], r["day"])
    db.close()
    return out


def report(rows: list[dict]) -> str:
    x = {k: np.array([r[k] for r in rows], float) for k in ("took", "paid", "bsp", "cut", "n", "ours")} | {k: np.array([r[k] for r in rows], bool) for k in ("won", "lost", *(k for k, _l in REASONS))}
    x |= dict(race=np.array([r["race"] for r in rows], object), ire=np.array([r["region"] == "IRE" for r in rows], bool))
    year, v = np.array([r["day"][:4] for r in rows]), np.minimum(x["paid"] / x["bsp"], CAP) - 1
    got, every = np.where(x["won"], x["paid"] - 1, -1.0), np.ones(len(rows), bool)
    count = sum(x[k].astype(int) for k, _l in REASONS)
    A = count > 0

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], x['race'][m]):.0%}) · beat SP {(v[m] > 0).mean():.0%} · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.0f} · ROI {got[m].mean():+.0%}")

    def bar(f):
        """(verdict, numbers)."""
        k = [min(int((f & (year == str(y))).sum()), int((~f & (year == str(y))).sum())) for y in YEARS]
        if min(k) < LEAST:
            return "TOO FEW", f"{k[0]} and {k[1]}, {LEAST} needed each year"
        b, c = like(v, [f], x, every)
        g, by = 2 * float(c[0, 0] ** 0.5), [float(like(v, [f], x, year == str(y))[0][0]) for y in YEARS]
        works = b[0] < -g and max(by) < 0
        return ("YES" if works else "NO"), f"{b[0]:+.1%} against the rest at the same price (give or take {g:.1%}) · " + " · ".join(f"{y} {d:+.1%}" for y, d in zip(YEARS, by))
    out = ["HARRY'S EYE AS RULES, ON RULE L'S LIST · GB Class 4-5 plus Ireland, main bookies at 6pm THE NIGHT BEFORE, as paid with Rule 4 off · both years were already open for rule L"]
    for lab, m in [*((str(y), year == str(y)) for y in YEARS), ("BOTH YEARS", every)]:
        out += [f"\n{lab}", row("every bet", m), row("CROSSED OFF (any one of his reasons)", m & A), row("LEFT IN", m & ~A)]
    out += ["\nEACH REASON, both years"]
    for k, lab in REASONS:
        says, why = bar(x[k])
        out += [row(lab, x[k]), f"     does worse by itself? {says}: {why}"]
    out += [row("two or more reasons", count >= 2), row("crossed off, small field and an outsider to us (the blind list)", A & (x["n"] <= 7) & (x["ours"] > x["n"])), row("left in, small field and an outsider to us", ~A & (x["n"] <= 7) & (x["ours"] > x["n"]))]
    says, why = bar(A)
    bad = all(v[A & (year == str(y))].mean() <= 0 for y in YEARS) if says == "YES" else False
    return "\n".join(out + [f"\nVERDICT (written down before running): " + {"YES": "HIS EYE WORKS" + (" - LEAVE THEM OUT" if bad else " - a cross on the list, judged live"), "NO": "NOT SHOWN - the bot does as well on the ones he'd cross off"}.get(says, "TOO FEW TO JUDGE")
                            + f" · {why}"])


def agree(rows: list[dict], base) -> str:
    """Do the rules see what he saw? His 15 calls against the rules. No results."""
    p = base / "clouds.json"
    if not p.exists():
        return "\nDO THE RULES MATCH HIS 15 CALLS? Can't say: the blind list isn't on file (clouds.json)"
    bare = lambda n: re.sub(r"\s*\([A-Z]+\)$", "", str(n or "")).strip().lower()  # noqa: E731
    xs, at = json.loads(p.read_text()), {(r["race"], bare(r["name"])): r for r in rows}
    out, same, n = ["\nDO THE RULES MATCH HIS 15 CALLS? (results left out)"], 0, 0
    for lab, ids in (("got a chance", CHANCE), ("crossed off", CROSSED)):
        for i in ids:
            r = at.get((xs[i - 1]["race"], bare(xs[i - 1]["horse"]))) if i <= len(xs) else None
            if not r:
                continue
            why = [k for k, _l in REASONS if r[k]]
            n, same = n + 1, same + (bool(why) == (lab == "crossed off"))
            out.append(f"  {i}. {r['name']}: he said {lab}, the rules say {'cross off (' + ', '.join({'brk': 'break'}.get(w, w) for w in why) + ')' if why else 'leave in'}")
    return "\n".join(out + [f"  they agree on {same} of {n}"]) if n else f"\nDO THE RULES MATCH HIS 15 CALLS? Can't say: none of them matched ({len(xs)} on the blind list, {len(rows)} bets; number 2 is {xs[1]['horse']} in {xs[1]['race']})"


def sheet(rows: list[dict], path) -> None:
    """Every bet, crossed off or not, with why and how it did, so Harry can check any of them."""
    with open(path, "w", newline="") as f:
        o = csv.writer(f)
        o.writerow(["Crossed off?", "Why", "Horse", "Date", "Course", "Going", "Runners", "Age", "We said", "Price taken", "Paid after Rule 4", "SP", "Beat SP?", "Finished", "Won or lost on 5 pounds"])
        for r in sorted(rows, key=lambda r: (r["day"], r["course"] or "", r["name"] or "")):
            why = [lab.split(":")[0].lower() for k, lab in REASONS if r[k]]
            o.writerow(["yes" if why else "no", ", ".join(why), r["name"], r["day"], r["course"], r["going"], int(r["n"]), r["age"], round(r["ours"], 1), r["took"], round(r["paid"], 2), round(r["bsp"], 2), "yes" if r["paid"] > r["bsp"] else "no",
                        "WON" if r["won"] else r["pos"] or "didn't finish", round(5 * (r["paid"] - 1) if r["won"] else -5, 2)])


def run(hist_path: str, base, send=None) -> str:
    rows = bets(hist_path, base)
    if not rows:
        return "No night-before prices found."
    rows = mark(rows, hist_path, base)
    path = base / "crossed_off_by_the_rules.csv"
    sheet(rows, path)
    ok = bool(send and send(str(path), f"All {len(rows)} bets: crossed off or not, why, and how each one did"))
    return report(rows) + "\n" + agree(rows, base) + ("\n\nEvery bet, with why and how it did, has gone to your Telegram" if ok else "\n\nThe spreadsheet didn't send")
