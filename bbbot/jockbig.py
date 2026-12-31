"""Harry 31 Dec: 'all tests need to be night before.' `--jockup` found, to look at only, that a SWITCH TO A TOP 20 JOCKEY beat Betfair SP at the 6pm price the night before
(+6.6% on 554 in 2025). It went by who RODE. A top jockey who came in for the ride that morning would shorten the horse, and nobody could have known at 6pm.

So here today's jockey is the one on the RACECARD. Our cards were fetched after the day, so first: do they ever name somebody who didn't ride? If hardly ever (under 0.5% of rides),
they were written over once the jockeys changed and prove nothing about the night before. From 31 Dec 2026 the evening job saves tomorrow's jockeys at list time, which settles it.

The switch, as --jockup had it: a different jockey from the horse's last jumps run, his win rate over the last 12 months 3+ points higher (30+ rides each), and he's in the top 20 for
jumps winners the calendar year before. GB Class 3, 4 and 5 jumps handicaps, best main bookie at 6pm the night before, 20/1 or shorter, as paid with Rule 4 off, against Betfair SP.

JUDGED, written down before running, 100+ on each half of the tracks:
  REAL    worth more against SP than others at the same price, on both halves and overall by more than the give or take
  A BET   and backing them all the night before beats SP outright by more than the give or take
2025 again first, on the card's jockey. 2026 opens ONCE (BB_FINAL=1), and only if 2025 passes on cards that can be trusted."""
from __future__ import annotations

import json
import zlib
from datetime import datetime, timezone

import numpy as np

from .backed import halves
from .bspguess import CAP
from .factors import code
from .jockone import TOP
from .jockup import flags, signs
from .market2h import give_take
from .nightintent import columns, like, priced

LEAST, TRUST, WORST = 100, 0.005, 0.05
TABLE = "CREATE TABLE IF NOT EXISTS nightjock (day TEXT, race_id TEXT, horse_id TEXT, jockey_id TEXT, ts TEXT, PRIMARY KEY (race_id, horse_id))"


def save(db, races: list[dict], day: str) -> int:
    """Tomorrow's jockeys as they stand tonight, GB and Irish jumps. The first time stands. Returns how many are new."""
    db.execute(TABLE)
    ts, was = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"), db.total_changes
    db.executemany("INSERT OR IGNORE INTO nightjock VALUES (?,?,?,?,?)", [
        (day, rc["race_id"], r["horse_id"], r["jockey_id"], ts) for rc in races if str(rc.get("region") or "").upper() in ("GB", "IRE") and code(str(rc.get("type") or "")) in ("H", "C", "B")
        for r in rc.get("runners") or [] if r.get("horse_id") and r.get("jockey_id")])
    db.commit()
    return db.total_changes - was


def changes(db) -> str:
    """How many of the saved jockeys didn't ride, of the horses that ran."""
    if db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('nightjock', 'runs')").fetchone()[0] < 2:
        return "  JOCKEYS SAVED THE NIGHT BEFORE: none yet"
    n, off, days = db.execute("SELECT COUNT(*), COALESCE(SUM(n.jockey_id != ru.jockey_id), 0), COUNT(DISTINCT n.day) FROM nightjock n JOIN runs ru USING(race_id, horse_id) WHERE ru.jockey_id IS NOT NULL AND ru.jockey_id != ''").fetchone()
    return f"  JOCKEYS SAVED THE NIGHT BEFORE: {off} of {n} changed by the off ({off / n:.1%}) over {days} days" if n else "  JOCKEYS SAVED THE NIGHT BEFORE: none of those races is in yet"


def named(db, year: int) -> dict:
    """{(race, horse): the jockey its racecard names}."""
    out = {}
    for rid, raw in db.execute("SELECT race_id, raw FROM cards WHERE date >= ? AND date < ?", (f"{year}-01-01", f"{year + 1}-01-01")):
        for r in json.loads(zlib.decompress(raw)).get("runners") or []:
            if r.get("horse_id") and r.get("jockey_id"):
                out[(rid, r["horse_id"])] = r["jockey_id"]
    return out


def differ(db, card: dict, year: int) -> tuple[int, int]:
    """(GB jumps rides with a jockey on the card, how many of those somebody else rode)."""
    n = off = 0
    for typ, r, h, j in db.execute("SELECT ra.type, ra.race_id, ru.horse_id, ru.jockey_id FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.region = 'GB' AND ra.date >= ? AND ra.date < ?"
                                   " AND ru.jockey_id IS NOT NULL AND ru.jockey_id != ''", (f"{year}-01-01", f"{year + 1}-01-01")):
        if (r, h) in card and code(str(typ or "")) in ("H", "C", "B"):
            n += 1
            off += card[(r, h)] != j
    return n, off


def report(x: dict, rode: dict, n: int, off: int, year: int, live: str = "") -> str:
    """x = by the card's jockey, rode = by who rode (each from columns(), with bigname, down and same)."""
    good = n > 0 and off / n >= TRUST
    out = [f"A SWITCH TO A TOP {TOP} JOCKEY · GB Class 3, 4 and 5 jumps handicaps, {year}, best main bookie at 6pm THE NIGHT BEFORE, 20/1 or shorter, as paid with Rule 4 off" + ("" if year == 2026 else " · 2026 still shut"),
           "\nCAN THE CARDS BE TRUSTED?", f"  the card named somebody who didn't ride: {off} of {n} ({off / max(n, 1):.1%}) · {'yes, they show the jockey from before the change' if good else 'NO, they look written over, so they prove nothing'}", live]

    def row(lab, z, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        v = np.minimum(z["paid"] / z["bsp"], CAP) - 1
        d, g = like(v, m, z, np.ones(len(v), bool)) if m.sum() < len(v) else (0.0, 0.0)
        return (f"  {lab}: {int(m.sum())} horses · worth {v[m].mean():+.1%} against SP (give or take {give_take(v[m], z['race'][m]):.0%}) · went off shorter {(v[m] > 0).mean():.0%}"
                f" · {int(z['won'][m].sum())} won v {(1 / z['bsp'][m]).sum():.0f} · ROI {np.where(z['won'][m], z['paid'][m] - 1, -1.0).mean():+.0%}" + (f" · against others at the same price {d:+.1%} (give or take {g:.1%})" if g else ""))
    A, held, v = x["bigname"], halves(x["course"]), np.minimum(x["paid"] / x["bsp"], CAP) - 1
    out += ["\nJUDGED, on the jockey the card named", row("the switch", x, A)]
    k = [int((A & h).sum()) for h in (~held, held)]
    if min(k) < LEAST:
        say = f"TOO FEW TO JUDGE ({k[0]} and {k[1]}, {LEAST} needed on each half)"
    else:
        every = np.ones(len(v), bool)
        (d, g), t, u = like(v, A, x, every), like(v, A, x, ~held), like(v, A, x, held)
        out.append(f"     test tracks {t[0]:+.1%} · held-back tracks {u[0]:+.1%}, against others at the same price")
        real, bet = d > g and t[0] > 0 and u[0] > 0, v[A].mean() > give_take(v[A], x["race"][A])
        say = "NOT SHOWN" if not real else "REAL, AND A BET" if bet else "REAL, but not a bet by itself"
        if real and not good:
            say = f"CAN'T TELL - it passes ({say}), but these cards can't show who was down to ride the night before. 2026 stays shut until the saved jockeys can"
        elif real and year != 2026:
            say += " - next, 2026, once"
    out += ["\nTO LOOK AT ONLY", row("by who rode, as --jockup had it", rode, rode["bigname"])]
    if A.sum() >= LEAST:
        m = A.copy()
        m[np.flatnonzero(A)[np.argsort(-v[A])[:int(np.ceil(WORST * A.sum()))]]] = False
        out.append(row(f"the switch WITHOUT the 1 in {round(1 / WORST)} that shortened most (as if those were all morning changes)", x, m))
    out += [row("a downgrade", x, x["down"]), row("same jockey as last time", x, x["same"])]
    return "\n".join([o for o in out if o] + [f"\nVERDICT (written down before running): {say}"])


def run(hist, hist_path: str, base, final: bool = False) -> str:
    db, year = hist.db, 2026 if final else 2025
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='cards'").fetchone():
        return "The racecards aren't on file here."
    head = ""
    if final:
        db.execute("CREATE TABLE IF NOT EXISTS lock_opens (ts TEXT, test TEXT)")
        seen = db.execute("SELECT ts FROM lock_opens WHERE test='jockbig' ORDER BY ts LIMIT 1").fetchone()
        db.execute("INSERT INTO lock_opens VALUES (datetime('now'), 'jockbig')")
        db.commit()
        head = f"*** ALREADY OPENED on {seen[0][:16]}. This re-run DOES NOT COUNT. ***\n" if seen else "*** 2026 opened for the first time. Whatever it says stands. ***\n"
    card = named(db, year)
    n, off = differ(db, card, year)
    prices = priced(hist_path, base, year)
    x, rode = (columns([r | flags(s[(r["race"], r["horse"])]) for r in prices if (r["race"], r["horse"]) in s]) for s in (signs(hist, year, card), signs(hist, year)))
    return head + report(x, rode, n, off, year, changes(db)) if x and rode else head + "No night-before prices found."
