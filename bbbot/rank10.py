"""Harry 27 Dec: 'I wanna make sure these 10 bets are the best they can possibly be'.

Rule L picks the bets, exactly as it does now, and at most ten a day are sent: the ten furthest above our price. Is there a better way to choose the ten? Every
bet gets a SCORE from things known the night before:
  the gap to our price and the price itself · good old form (forgotten.py) · the class (4-5, or Ireland) · the share of the main bookies that are too big ·
  how far the best one is above the rest · first run since a wind op · first run since changing yards
The weights are learnt from 2025's jumps season (every horse 10%+ too big, so there's more to learn from); each half of the tracks is scored only by what the OTHER
half taught it. Main bookies' prices only, because that's what the list sends. y = the price against Betfair SP.

JUDGED, written down before running, on days with MORE than ten bets (on the others all of them go out whatever the order), GB and Ireland together:
  1. the score's ten are worth more against SP than the biggest-gap ten on both halves of the tracks
  2. the horses it swaps in beat the ones it swaps out by more than the give or take, with 60+ swapped
Both, or the list stays on the biggest gap. After a pass, BB_FINAL=1 learns on all of 2025 and gets one go at 2026: that year's biggest-gap ten has been seen,
this score never has."""
from __future__ import annotations

import json
import re
import sqlite3
import zlib
from collections import Counter

import numpy as np

from . import bspguess, ownlive, ownsp, season, steam
from .backed import halves
from .bspguess import MAXP, value
from .forgotten import CLEAR, FIT, ability, careers
from .market2h import give_take
from .shorten import ridge

MOST, WIDE, SWAPS = 10, 1.10, 60
NAMES = ("gap to our price", "the price", "good old form", "Class 4-5", "Ireland", "share of bookies too big", "best above the rest", "first run after a wind op", "first run for a new yard")
FLAGS = (2, 3, 4, 7, 8)


def carded(raw, horse: str, last: str) -> tuple[bool, bool]:
    """(first run since a wind op, has changed yards since its last run), from the stored racecard."""
    try:
        x = next(r for r in json.loads(zlib.decompress(raw)).get("runners") or [] if r.get("horse_id") == horse)
    except (StopIteration, TypeError, ValueError, zlib.error):
        return False, False
    moved = [m.group(0) for y in x.get("prev_trainers") or [] if (m := re.search(r"\d{4}-\d{2}-\d{2}", str(y.get("change_date") if isinstance(y, dict) else y)))]
    return str(x.get("wind_surgery_run") or "").strip() == "1", bool(last and moved and max(moved) > last)


def facts(now: dict, ours: float) -> tuple[float, float, float] | None:
    """(best main bookie price up to 20/1, share of the main bookies 25%+ too big, how far the best is above their average). None = no price to take."""
    px = [p for b, p in now.items() if ownlive._KEY.get(b.lower().replace(" ", "")) and p > 1]
    ok = [p for p in px if p <= MAXP]
    if not ok:
        return None
    return max(ok), float(np.mean([p >= ownsp.EDGE * ours for p in px])), float(np.log(max(ok) * np.mean([1 / p for p in px])))


def gather(hist_path: str, base, year: int, runs: dict, field: dict) -> dict:
    """Every handicapper 10%+ too big at a main bookie the night before, jumps season, GB and Ireland."""
    lo, hi = f"{year}-01-01", f"{year + 1}-01-01"
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    at_ = {(r, h): x for r, h, *x in f.execute("SELECT race_id, horse_id, date, rating, days_off, cls, field FROM features WHERE hcap=1 AND code IN ('H','C') AND date >= ? AND date < ?", (lo, hi))}
    f.close()
    db = sqlite3.connect(hist_path, timeout=120)
    has = db.execute("SELECT 1 FROM sqlite_master WHERE name='cards'").fetchone()
    out: dict = {k: [] for k in ("race", "course", "day", "best", "bsp", "won", "over", "X", "card", "horse", "field")}
    for region in ("GB", "IRE"):
        d = ownsp.table(hist_path, base, first=lo, last=hi, region=region)
        ours = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
        del d
        print(f"  the bookies' prices, {region} {year}", flush=True)
        b, _w = bspguess.load(hist_path, base, year, region=region)
        for i, k in enumerate(zip(b["race"], b["horse"])):
            o, got = ours.get(k), at_.get(k)
            fx = facts(b["now"][i], o) if o and got else None
            if not fx or fx[0] < WIDE * o:
                continue
            day, mark, off, cls = str(got[0])[:10], got[1], got[2], got[3]
            a, unwon, low = ability(k[1], day, mark, runs, field)
            old = [r[0] for r in runs.get(k[1], ()) if r[0] < day]
            raw = db.execute("SELECT raw FROM cards WHERE race_id=?", (k[0],)).fetchone() if has else None
            wind, yard = carded(raw[0], k[1], old[-1] if old else "") if raw else (False, False)
            row = (np.log(fx[0] / o), np.log(fx[0]), a == a and a >= CLEAR and unwon and low and off is not None and off <= FIT, region == "GB" and cls is not None and cls >= 8, region == "IRE",
                   fx[1], fx[2], wind, yard)
            for c, v in zip(out, (k[0], str(b["course"][i]), day, fx[0], b["bsp"][i], b["won"][i], fx[0] / o, [float(v) for v in row], bool(raw), k[1], float(got[4] or 0))):
                out[c].append(v)
    db.close()
    kinds = dict(best=float, bsp=float, over=float, X=float, won=bool, card=bool, field=float)
    return {k: np.array(v, kinds.get(k, object)) for k, v in out.items()}


def ten(day: np.ndarray, bet: np.ndarray, by: np.ndarray, most: int = MOST) -> np.ndarray:
    """The best `most` bets of each day by this measure."""
    n, out = Counter(), np.zeros(len(day), bool)
    for i in np.argsort(-by, kind="stable"):
        if bet[i]:
            n[day[i]] += 1
            out[i] = n[day[i]] <= most
    return out


def scores(x: dict, fit: np.ndarray) -> np.ndarray:
    """What the rows in `fit` teach, applied to every row."""
    c, y0, mu, sd = ridge(x["X"][fit], value(x["best"], x["bsp"])[fit])
    return y0 + ((x["X"] - mu) / sd) @ c


def report(x: dict, s: np.ndarray, use: np.ndarray, year: int) -> str:
    """x: gather(); s: the score; use: the rows of the year being judged."""
    v, held, race, bet = value(x["best"], x["bsp"]), halves(x["course"]), x["race"], use & (x["over"] >= ownsp.EDGE)
    n = Counter(x["day"][bet])
    big = bet & np.array([n[d] > MOST for d in x["day"]], bool)
    A, B = ten(x["day"], bet, x["over"]) & big, ten(x["day"], bet, s) & big

    def row(lab, m):
        if m.sum() < 30:
            return f"  {lab}: too few (n{int(m.sum())})"
        h = lambda q: f"{v[q].mean():+.1%}" if q.sum() >= 15 else "too few"  # noqa: E731
        return (f"  {lab}: worth v SP {v[m].mean():+.1%} (give or take {give_take(v[m], race[m]):.1%}, n{int(m.sum())}) · test {h(m & ~held)} · held-back {h(m & held)}"
                f" · went off shorter {(x['bsp'][m] < x['best'][m]).mean():.0%} · middle price {np.median(x['best'][m]):.1f} · {int(x['won'][m].sum())} won v {(1 / x['bsp'][m]).sum():.1f} expected")
    out = [f"JUMPS SEASON {year}, GB and Ireland, main bookies' prices · {int(bet.sum())} bets on {len(n)} days, more than {MOST} on {len(set(x['day'][big]))} · racecards found for {x['card'][bet].mean():.0%}",
           row("every bet", bet), "\nWITH EACH REASON v WITHOUT IT (to look at only)"]
    for k in FLAGS:
        on = x["X"][:, k] == 1
        out += [row(NAMES[k], bet & on), row("  without", bet & ~on)]
    most = x["X"][:, 5] >= 0.5
    out += [row("half the main bookies or more too big", bet & most), row("  fewer than half", bet & ~most)]
    into, gone = B & ~A, A & ~B
    out += [f"\nDAYS WITH MORE THAN {MOST} (judged)", row(f"the {MOST} biggest gaps, as now", A), row(f"the {MOST} best scores", B), row("left out by both", big & ~A & ~B), row("swapped in", into), row("swapped out", gone)]
    half = [bool((A & h).any() and (B & h).any() and v[B & h].mean() > v[A & h].mean()) for h in (~held, held)]
    few = min(into.sum(), gone.sum()) < SWAPS
    gap = v[into].mean() - v[gone].mean() if not few else np.nan
    gt = float(np.hypot(give_take(v[into], race[into]), give_take(v[gone], race[gone]))) if not few else np.nan
    yn = lambda z: "yes" if z else "NO"  # noqa: E731
    out += [f"  better ten: test {yn(half[0])} · held-back {yn(half[1])} · swaps {'too few' if few else f'{gap:+.1%} better (give or take {gt:.1%})'}",
            "\nJUDGED: " + ("NO - stay with the biggest gap" if not all(half) or (not few and gap <= gt) else f"TOO FEW swapped ({int(into.sum())}, needs {SWAPS})" if few else "PASSED - the score picks a better ten")]
    return "\n".join(out)


def run(hist_path: str, base) -> str:
    y = 2026 if steam.FINAL else 2025
    print("  every jumps run and what each horse did next", flush=True)
    db = sqlite3.connect(hist_path, timeout=120)
    runs, field = careers(db, "2024-01-01", f"{y + 1}-01-01")
    db.close()
    parts = [gather(hist_path, base, yr, runs, field) for yr in ((2025, 2026) if steam.FINAL else (2025,))]
    x = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    yr = np.array([d[:4] for d in x["day"]])
    if min((yr == str(k)).sum() for k in ((2025, 2026) if steam.FINAL else (2025,))) < 200:
        return "Not enough night-before prices to go on"
    if steam.FINAL:
        s, held = scores(x, yr == "2025"), None
    else:
        held = halves(x["course"])
        s = np.where(held, scores(x, ~held), scores(x, held))      # each half scored by what the other half taught
    c = ridge(x["X"][yr == "2025"], value(x["best"], x["bsp"])[yr == "2025"])[0]
    leans = " · ".join(f"{NAMES[k]} {c[k]:+.1%}" for k in np.argsort(-np.abs(c)))
    note = "" if season.only() else " (SUMMER INCLUDED)"
    return (ownsp.opened(hist_path, "--rank10") + "\n" if steam.FINAL else "") + report(x, s, yr == str(y), y) + f"{note}\n\nWhat the score leans on, biggest first (+ = better bet): {leans}"
