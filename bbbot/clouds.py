"""Harry 1 Jan 2027: 'can you find every horse it's picked like From The Clouds and I'll see.' Every night-before bet on rule L's list in 2025 and 2026 in a race of 7 or fewer that was an
outsider even to us (smallfield.py: 454 of them, +31% against SP).

Shown WITHOUT prices at the off or results, numbered, with what you'd have seen the evening before. He crosses off the ones he'd never back (--cross=3,17,40), and only then are they scored:
are the crossed-off ones worth less against SP than the ones he'd leave in? That's his eye, tested on the lot at once. --answers shows every result, and after that his calls don't count.

WRITTEN DOWN BEFORE HE LOOKED: HIS EYE WORKS = the crossed-off ones are worth less than the rest at the same price by more than the give or take, with 50+ crossed off and 50+ left in.
The first lot of crossings is kept and is the one that counts."""
from __future__ import annotations

import csv
import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime

import numpy as np

from .bspguess import CAP
from .crossbar import like
from .factors import code
from .market2h import give_take
from .rulefour import collect
from .smallfield import SMALL

LEAST = 50
KEEP = "CREATE TABLE IF NOT EXISTS eye (ts TEXT, crossed TEXT, seen INTEGER)"


def picks(hist_path: str, base) -> list[dict]:
    """The bets, kept in a file the first time so the numbers never change and the next look is instant."""
    p = base / "clouds.json"
    if p.exists():
        return json.loads(p.read_text())
    rows = [r for r in collect(hist_path, base)[0] if r["n"] <= SMALL and r["ours"] > r["n"]]
    if not rows:
        return []
    db = sqlite3.connect(hist_path, timeout=120)
    db.execute("CREATE TEMP TABLE want (k TEXT PRIMARY KEY)")
    db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(r["race"],) for r in rows])
    race = {r: q for r, *q in db.execute("SELECT ra.race_id, ra.off, ra.course, ra.type, ra.dist, ra.going, ra.cls FROM want JOIN races2 ra ON ra.race_id = want.k")}
    db.execute("DELETE FROM want")
    db.executemany("INSERT OR IGNORE INTO want VALUES (?)", [(r["horse"],) for r in rows])
    past = defaultdict(list)
    for h, name, age, mark, pos, nf, ovr, r, d, typ in db.execute("SELECT ru.horse_id, ru.horse, ru.age, ru.rating, ru.pos, ru.nf, ru.ovr, ru.race_id, substr(ra.date, 1, 10), ra.type FROM want JOIN runs ru ON ru.horse_id = want.k JOIN races2 ra USING(race_id)"):
        past[h].append((d, r, name, age, mark, None if nf else pos, 0.0 if pos == 1 else ovr, code(str(typ or ""))))
    db.close()
    out = []
    for r in rows:
        off, course, typ, dist, going, cls = race.get(r["race"], ["", "?", "", None, "", ""])
        seq = sorted(past[r["horse"]])
        me, old = next((x for x in seq if x[1] == r["race"]), None), [x for x in seq if x[0] < r["day"]]
        jumps = [x for x in old if x[7] in ("H", "C")]
        last = old[-1] if old else None
        won = [x for x in jumps if x[5] == 1]
        out.append(dict(day=r["day"], off=str(off or ""), course=course, type="Chase" if code(str(typ or "")) == "C" else "Hurdle", f=dist, going=going, cls=str(cls or "").replace("Class ", "Cl"), horse=me[2] if me else "?", age=me[3] if me else None,
                        mark=me[4] if me else None, n=int(r["n"]), form="".join("x" if x[5] is None else str(x[5]) if x[5] < 10 else "0" for x in old[-6:]), days=(date.fromisoformat(r["day"]) - date.fromisoformat(last[0])).days if last else None,
                        beaten=None if not last or last[5] is None or last[6] is None else float(last[6]), runs=len(jumps), wins=len(won), mark_won=won[-1][4] if won else None, ours=float(r["ours"]), took=float(r["took"]), paid=float(r["paid"]),
                        bsp=float(r["bsp"]), won=bool(r["won"]), pos=me[5] if me else None, race=r["race"], ire=r["region"] == "IRE", lost=bool(r["lost"]), cut=float(r["cut"])))
    out.sort(key=lambda x: (x["day"], x["off"], x["race"], x["horse"]))
    p.write_text(json.dumps(out))
    return out


def line(i: int, x: dict, tell: bool = False) -> str:
    t = (f"{i}. {x['horse']} · {x['day'][8:]}/{x['day'][5:7]}/{x['day'][2:4]} {x['course']}, {x['n']} ran, {x['cls'] or 'Ire'} {x['type'].lower()} {x['f'] or 0:g}f {x['going'] or ''}\n"
         f"   age {x['age'] or '?'} · form {x['form'] or 'none'}" + (f" · {x['days']} days off" if x["days"] is not None else "") + (f", beaten {x['beaten']:g}L last time" if x["beaten"] else "") + f" · {x['wins']} wins from {x['runs']}"
         + (f" · mark {x['mark']:g}" if x["mark"] else "") + (f", last won off {x['mark_won']:g}" if x["mark_won"] else "") + f" · we said {x['ours']:.1f}, took {x['took']:g}")
    return t + (f"\n   -> SP {x['bsp']:.1f}, {'WON' if x['won'] else 'finished ' + str(x['pos']) if x['pos'] else 'did not finish'}" if tell else "")


def sheet(xs: list[dict], path, tell: bool) -> None:
    with open(path, "w", newline="") as f:
        o = csv.writer(f)
        o.writerow(["No", "Cross off?", "Horse", "Date", "Course", "Runners", "Class", "Type", "Furlongs", "Going", "Age", "Form (last on the right, x = didn't finish)", "Days off", "Beaten last time", "Jumps runs", "Jumps wins", "Mark", "Last won off", "We said", "Price taken"]
                   + (["SP", "Finished"] if tell else []))
        for i, x in enumerate(xs, 1):
            o.writerow([i, "", x["horse"], x["day"], x["course"], x["n"], x["cls"], x["type"], x["f"], x["going"], x["age"], "'" + x["form"], x["days"], x["beaten"], x["runs"], x["wins"], x["mark"], x["mark_won"], round(x["ours"], 1), x["took"]]
                       + ([round(x["bsp"], 2), "WON" if x["won"] else x["pos"] or "DNF"] if tell else []))


def numbers(text: str, most: int) -> list[int]:
    """'3,17, 40-42' -> [3, 17, 40, 41, 42]."""
    out = set()
    for p in text.replace(" ", ",").split(","):
        if p:
            a, _d, b = p.partition("-")
            out |= set(range(int(a), int(b or a) + 1))
    return sorted(i for i in out if 1 <= i <= most)


def score(xs: list[dict], off: list[int], counts: bool, keep: list[int] | None = None) -> str:
    """keep = the ones he said he'd leave in: then only the horses he gave a call on are scored."""
    if keep:
        on = sorted(set(off) | set(keep))
        xs, off = [xs[i - 1] for i in on], [on.index(i) + 1 for i in off]
    c = {k: np.array([x[k] for x in xs], float) for k in ("took", "paid", "bsp", "cut")} | {k: np.array([x[k] for x in xs], bool) for k in ("won", "ire", "lost")} | dict(race=np.array([x["race"] for x in xs], object))
    v, A = np.minimum(c["paid"] / c["bsp"], CAP) - 1, np.isin(np.arange(1, len(xs) + 1), off)

    def row(lab, m):
        if not m.any():
            return f"  {lab}: none"
        return (f"  {lab}: {int(m.sum())} bets · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], c['race'][m]):.0%}) · beat SP {(v[m] > 0).mean():.0%} · {int(c['won'][m].sum())} won v {(1 / c['bsp'][m]).sum():.1f} expected"
                f" · £5 on each: £{5 * np.where(c['won'][m], c['paid'][m] - 1, -1.0).sum():+.0f}")
    out = ["YOUR EYE · " + ("your first go, so this one counts" if counts else "NOT the first go, or the answers had been seen: to look at only"), row("crossed off", A), row("left in", ~A)]
    if min(A.sum(), (~A).sum()) < LEAST:
        return "\n".join(out + [f"  TOO FEW TO JUDGE ({int(A.sum())} crossed off, {LEAST} needed)"])
    b, k = like(v, [A], c, np.ones(len(xs), bool))
    g = 2 * float(k[0, 0] ** 0.5)
    return "\n".join(out + [f"  crossed off against left in, at the same price: {b[0]:+.1%} (give or take {g:.1%})", f"  VERDICT: {'YOUR EYE WORKS' if b[0] < -g else 'NOT SHOWN'}"])


def _trip(f) -> str:
    """Furlongs as miles and furlongs: 20.5 -> 2m4½f."""
    m, r = divmod(round(float(f or 0) * 2) / 2, 8)
    half = "½" if r % 1 else ""
    return f"{int(m)}m" + (f"{int(r) or ''}{half}f" if r else "")


def breeding(xs: list[dict], want: list[int], hist_path: str, base) -> str:
    """Will it stay? Harry: 'I'd back if pedigree suggested step up in trip will suit.' How far the sire's, the dam's sire's and the dam's other horses had won over hurdles and fences BEFORE that
    day, against the average winner. Says nothing about how the horse ran."""
    from .bredfor import pedigrees
    ped, db, out = pedigrees(hist_path, base), sqlite3.connect(hist_path, timeout=120), []
    db.execute("CREATE TEMP TABLE kin (k TEXT PRIMARY KEY)")
    for i in want:
        x = xs[i - 1]
        h = next((h for h, n in db.execute("SELECT horse_id, horse FROM runs WHERE race_id=?", (x["race"],)) if n == x["horse"]), None)
        gone = [(d, f) for d, f, t in db.execute("SELECT substr(ra.date, 1, 10), ra.dist, ra.type FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse_id=? AND ra.date < ? ORDER BY ra.date", (h, x["day"])) if f and code(str(t or "")) in ("H", "C")]
        usual = db.execute("SELECT AVG(dist) FROM races2 WHERE date < ? AND date >= ? AND (type LIKE '%hurdle%' OR type LIKE '%chase%') AND dist > 0", (x["day"], f"{int(x['day'][:4]) - 3}{x['day'][4:]}")).fetchone()[0] or 20.0
        out.append(f"{i}. {x['horse']} · {_trip(x['f'])} at {x['course']}" + (f" · last time {_trip(gone[-1][1])}, furthest {_trip(max(f for _d, f in gone))}" if gone else " · never run over jumps"))
        sire, dam, damsire = ped.get(h, ("", "", ""))
        if not sire and not damsire:
            out.append("   breeding not on file")
            continue
        lean, got = 0.0, 0
        for lab, k, who in (("sire", 0, sire), ("dam's sire", 2, damsire), ("the dam's other foals", 1, dam)):
            if not who:
                continue
            db.execute("DELETE FROM kin")
            db.executemany("INSERT OR IGNORE INTO kin VALUES (?)", [(o,) for o, p in ped.items() if p[k] == who and o != h])
            won = [f for f, t in db.execute("SELECT ra.dist, ra.type FROM kin JOIN runs ru ON ru.horse_id = kin.k JOIN races2 ra USING(race_id) WHERE ru.pos = 1 AND ru.nf = 0 AND ra.date < ?", (x["day"],)) if f and code(str(t or "")) in ("H", "C")]
            name = who.split("|")[0].title()
            if not won:
                out.append(f"   {lab} {name}: no jumps winners on file")
                continue
            far = sum(f >= x["f"] - 0.5 for f in won)
            out.append(f"   {lab} {name}: {len(won)} jumps wins, average {_trip(np.mean(won))} · {far} of them ({far / len(won):.0%}) at this trip or further")
            lean, got = lean + (float(np.mean(won)) - usual) * len(won) / (len(won) + 10), got + 1
        mean = lean / got if got else 0.0
        out.append(f"   the average jumps race is {_trip(usual)} · BREEDING SAYS: " + ("can't tell" if not got else "should stay" if mean >= 0.7 else "more speed than stamina" if mean <= -0.7 else "nothing either way"))
    db.close()
    return "\n".join(out)


def run(hist_path: str, base, cross: str | None = None, answers: bool = False, send=None, upto: int | None = None, keep: str | None = None, bred: str | None = None) -> str:
    xs = picks(hist_path, base)
    if not xs:
        return "No night-before prices found."
    if bred:
        return breeding(xs, numbers(bred, len(xs)), hist_path, base)
    db = sqlite3.connect(hist_path, timeout=120)
    db.execute(KEEP)
    used = db.execute("SELECT COUNT(*) FROM eye").fetchone()[0] > 0
    if cross is None and not answers:
        db.close()
        out = [f"EVERY BET LIKE FROM THE CLOUDS · {len(xs)} of them · 7 runners or fewer, and an outsider even to us · NO RESULTS SHOWN", "form: last run on the right, x = didn't finish, 0 = 10th or worse"]
        out += [line(i, x) for i, x in enumerate(xs, 1)]
        path = base / "like_from_the_clouds.csv"
        sheet(xs, path, False)
        ok = bool(send and send(str(path), f"{len(xs)} bets like From The Clouds, no results. Send back the numbers you'd cross off"))
        return "\n".join(out + [f"\n{'The same list has gone to your Telegram' if ok else 'The spreadsheet did not send; the list is above'}"])
    full, xs = xs, xs if answers else xs[:upto or len(xs)]                     # he may only have gone through the first so many
    off = numbers(cross, len(xs)) if cross else []
    db.execute("INSERT INTO eye VALUES (?,?,?)", (datetime.now().isoformat(timespec="minutes"), ",".join(map(str, off)), int(answers)))
    db.commit()
    db.close()
    if answers:
        path = base / "like_from_the_clouds_results.csv"
        sheet(xs, path, True)
        if send:
            send(str(path), "The same list with SP and results")
        return "\n".join([line(i, x, True) for i, x in enumerate(xs, 1)])
    kept = [i for i in numbers(keep, len(xs)) if i not in off] if keep else []
    return "\n".join([f"Going by the {len(off) + len(kept)} he gave a call on" if kept else f"Going by the first {len(xs)} of {len(full)}", score(xs, off, not used, kept), "\nTHE ONES YOU CROSSED OFF"] + [line(i, xs[i - 1], True) for i in off] + (["\nTHE ONES YOU GAVE A CHANCE"] + [line(i, xs[i - 1], True) for i in kept] if kept else []))
