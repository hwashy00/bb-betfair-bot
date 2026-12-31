"""Harry 31 Dec (jockey intent): 'mid range jockeys going somewhere for 1 ride or 2 rides and first comes nowhere.'

MID-RANGE: GB-based, 21st to 80th for jumps winners in the calendar year BEFORE, so nobody is picked with hindsight. Two bets, each judged by itself:
  ONE RIDE              it's his only ride at the meeting: back it
  TWO, FIRST NOWHERE    he has two rides and the first came nowhere (outside the first three and beaten 10+ lengths, or didn't finish): back the second
Every ride at the meeting counts towards how many he had, whatever the race. The bets are in Class 3, 4 and 5 jumps races in GB, every price, at Betfair SP after 2% commission,
against all horses at the same price in the same classes. Jumps season, to the end of 2024 (the first year needs the year before on file). 2025 and 2026 stay shut.
Rides he was booked for that came out aren't on file, so a few 'one rides' were meant to be more.

JUDGED, written down before running: HE MEANS IT if the horses win more than their prices say on both halves of the tracks, and overall by more than the give or take, with
100+ on each half. Everything else is to look at only."""
from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict

import numpy as np

from . import season
from .backed import halves
from .factors import code
from .lastone import flop
from .ltoexposed import expected, short
from .yardday import _hhmm

FIRST, LAST, ENOUGH, TOP, END = "2016-01-01", "2025-01-01", 100, 20, 80
RARE, KNOWN = 0.03, 5


def ranks(db, last: str = LAST) -> dict:
    """{(year, jockey_id): place among GB-based jockeys for jumps winners the year before}, 1 = most."""
    wins, ran = defaultdict(Counter), defaultdict(Counter)
    for y, typ, reg, jid, n, w in db.execute("SELECT substr(ra.date, 1, 4), ra.type, ra.region, ru.jockey_id, COUNT(*), SUM(ru.pos = 1 AND COALESCE(ru.nf, 0) = 0) FROM runs ru JOIN races2 ra USING(race_id)"
                                             " WHERE ra.date >= '2015-01-01' AND ra.date < ? AND ru.jockey_id IS NOT NULL AND ru.jockey_id != '' GROUP BY 1, 2, 3, 4", (last,)):
        if code(str(typ or "")) in ("H", "C", "B"):
            wins[y][jid] += w or 0
            ran[(y, jid)][reg == "GB"] += n
    return {(str(int(y) + 1), j): k + 1 for y, c in wins.items() for k, j in enumerate([j for j, _n in c.most_common() if ran[(y, j)][True] > ran[(y, j)][False]])}


def rides(runs: list) -> list:
    """runs = one jockey's rides at one meeting, (off, race, horse, pos, nf, ovr). For each: (race, horse, how many rides, which one, did every earlier one flop)."""
    runs = sorted(runs, key=lambda r: (r[0], str(r[1])))
    return [(r[1], r[2], len(runs), i + 1, bool(i) and all(flop(*q[3:]) for q in runs[:i])) for i, r in enumerate(runs)]


def load(hist, base) -> dict:
    db = hist.db
    place = ranks(db)
    meet, at, tot, forty = defaultdict(list), Counter(), Counter(), Counter()
    for day, course, off, rid, horse, pos, nf, ovr, jid, tid in db.execute(
            "SELECT ra.date, ra.course, ra.off, ra.race_id, ru.horse_id, ru.pos, ru.nf, ru.ovr, ru.jockey_id, ru.trainer_id FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= '2015-01-01' AND ra.date < ? AND ru.jockey_id IS NOT NULL AND ru.jockey_id != ''", (LAST,)):
        y = str(int(day[:4]) + 1)                                          # what the next year is told about this one
        at[(y, jid, course)] += 1
        tot[(y, jid)] += 1
        forty[(y, jid, tid)] += 1
        if day >= FIRST and (day[:4], jid) in place:
            meet[(str(day)[:10], course, jid)].append((_hhmm(off), rid, horse, pos, nf, ovr, tid))
    got = {}
    for (day, course, jid), rs in meet.items():
        y, yard = day[:4], {(r[1], r[2]): r[6] for r in rs}
        for rid, horse, n, k, flopped in rides([r[:6] for r in rs]):
            got[(rid, horse)] = (place[(y, jid)], n, k, flopped, at[(y, jid, course)] / max(tot[(y, jid)], 1), forty[(y, jid, yard[(rid, horse)])])
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    rows = []
    for r, h, c, d, hc, b, w, k in f.execute("SELECT race_id, horse_id, course, date, hcap, bsp, won, cls FROM features WHERE code IN ('H','C') AND date >= ? AND date < ? AND bsp > 1 AND cls IN (7, 8, 9)", (FIRST, LAST)):
        d = str(d)[:10]
        if not season.only() or season.on(d):
            rows.append((r, str(c), d, hc == 1, b, w == 1, k, *got.get((r, h), (0, 0, 0, False, np.nan, np.nan))))
    f.close()
    names = ("race", "course", "day", "hcap", "bsp", "won", "cls", "rank", "rides", "nth", "flopped", "share", "yard")
    kinds = dict(race=object, course=object, day=object, hcap=bool, won=bool, flopped=bool)
    return {k: np.array(v, kinds.get(k, float)) for k, v in zip(names, zip(*rows))} if rows else {}


def report(x: dict) -> str:
    held = halves(x["course"])
    e = expected(x["bsp"], x["won"], np.ones(len(x["race"]), bool))
    got = np.where(x["won"], (x["bsp"] - 1) * 0.98, -1.0)
    mid, best, low = (x["rank"] > TOP) & (x["rank"] <= END), (x["rank"] >= 1) & (x["rank"] <= TOP), x["rank"] > END
    one, two = x["rides"] == 1, (x["rides"] == 2) & (x["nth"] == 2)
    year = np.array([d[:4] for d in x["day"]])

    def row(lab, m):
        if m.sum() < 50:
            return f"  {lab}: too few (n{int(m.sum())})"
        a, g = short(x, e, m)
        return f"  {lab}: {int(m.sum())} rides · ROI {got[m].mean():+.1%} · {int(x['won'][m].sum())} won v {e[m].sum():.0f} at their prices, {a:+.1%} (give or take {g:.0%})"
    out = [f"JOCKEY INTENT · mid-range = {TOP + 1}st to {END}th for jumps winners the year before, GB-based · Class 3, 4 and 5 jumps races, jumps season to the end of 2024, Betfair SP after commission"]
    say = []
    for name, A, others in (
            ("ONE RIDE", mid & one, [(f"top {TOP} jockeys, one ride", best & one), (f"outside the top {END}, one ride", low & one), ("mid-range, three or more rides", mid & (x["rides"] >= 3))]),
            ("TWO RIDES, FIRST CAME NOWHERE, BACK THE SECOND", mid & two & x["flopped"],
             [("mid-range, two rides, first ran well, the second", mid & two & ~x["flopped"]), ("mid-range, two rides, the first one", mid & (x["rides"] == 2) & (x["nth"] == 1)), (f"top {TOP} jockeys, first came nowhere, the second", best & two & x["flopped"]),
              (f"outside the top {END}, first came nowhere, the second", low & two & x["flopped"])])):
        out += [f"\nJUDGED · {name}", row("MID-RANGE JOCKEYS", A), "   " + row("test tracks", A & ~held), "   " + row("held-back tracks", A & held), "  set against (to look at only)"] + ["   " + row(*o) for o in others]
        out += ["  cut up (to look at only)"] + ["   " + row(lab, A & m) for lab, m in (
            (f"a track he hardly rides ({RARE:.0%} or less of his rides the year before)", x["share"] <= RARE), ("a track he rides more", x["share"] > RARE), (f"a yard he rode for under {KNOWN} times the year before", x["yard"] < KNOWN), ("a yard he rides for", x["yard"] >= KNOWN),
            ("Class 3", x["cls"] == 7), ("Class 4", x["cls"] == 8), ("Class 5", x["cls"] == 9), ("handicaps", x["hcap"]), ("not handicaps", ~x["hcap"]), ("SP under 5/1", x["bsp"] < 6), ("SP 5/1 to 20/1", (x["bsp"] >= 6) & (x["bsp"] <= 21)), ("SP over 20/1", x["bsp"] > 21))]
        out.append("    by year: " + " · ".join(f"{y} {short(x, e, A & (year == y))[0]:+.0%} (n{int((A & (year == y)).sum())})" for y in sorted(set(year)) if (A & (year == y)).sum() >= 50))
        if min(int((A & h).sum()) for h in (held, ~held)) < ENOUGH:
            say.append(f"  {name}: TOO FEW TO JUDGE")
            continue
        a, g = short(x, e, A)
        say.append(f"  {name}: {'HE MEANS IT - next, 2025' if a > g and all(short(x, e, A & h)[0] > 0 for h in (held, ~held)) else 'NOT SHOWN'}")
    return "\n".join(out + ["\nVERDICT (written down before running)"] + say)


def run(hist, base) -> str:
    x = load(hist, base)
    return report(x) if x else "No runners found."
