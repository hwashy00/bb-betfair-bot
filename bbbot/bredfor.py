"""Harry 23 Dec, on jumps non-handicaps: 'most of them need pedigree research ... speed / flat horse = sharp 2m, if your pedigree wants
further etc'. So: does the BREEDING suit today's trip and track?

The same model as novsp.py, made twice on the same races: once as it was, once with breeding added. Breeding = how far the sire's, the
dam's sire's and the dam's other runners win over, on the flat and over jumps; how much of the sire's stock are flat horses; how they
do at today's trip and kind of track; how far the horse itself ran on the flat; and Harry's rule itself (speed at a sharp 2m, stamina
over further). All of it from races run BEFORE today's.

JUDGED, written down before running, GB non-handicap hurdles and chases (no hunter chases), 17 March - December 2025 for the bets:
  1. does breeding help: our price closer to SP on BOTH halves of the tracks, and overall by more than the give or take;
  2. does it beat SP: the same bar as before - 25%+ bigger than ours, 20/1 or shorter, 100+ bets on each half, over 0 by more than the
     give or take on both.
It needs both. This is the second go at these races on 2025, so a pass only earns ONE look at 2026 (BB_FINAL=1)."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import zlib

import numpy as np

from . import bspguess, novsp, ownsp, steam
from .bspguess import MAXP, MIN_N, value
from .factors import code
from .market2h import give_take
from .ownsp import BASE, EDGE, whole
from .pacesp import sharp

TWO, FAR = 17.5, 19.5     # up to 2m1f / 2m3f and beyond, in furlongs
SEEDS = (7, 8, 9)         # each price is the average of three fits, so a lucky fit can't decide it
PED = ["sire's flat winning trip", "dam's sire's flat winning trip", "family's flat winning trip", "sire's jumps winning trip",
       "dam's sire's jumps winning trip", "family's jumps winning trip", "sire's share of flat runners", "dam's sire's share of flat runners",
       "sire's record at this trip", "dam's sire's record at this trip", "sire's record at this kind of track", "own flat trip",
       "stamina in the breeding", "breeding suits the trip", "speed at a sharp 2m"]
STAM = PED.index("stamina in the breeding")


def _nm(x) -> str:
    return str(x or "").strip().lower()


def pedigrees(hist_path: str, base) -> dict:
    """{horse: (sire, dam, dam's sire)} from the full results kept since 2016. Read once, then kept in its own file."""
    out = sqlite3.connect(str(base / "breeding.sqlite"), timeout=60)
    out.execute("CREATE TABLE IF NOT EXISTS bred (horse_id TEXT PRIMARY KEY, sire TEXT, dam TEXT, damsire TEXT)")
    out.execute("CREATE TABLE IF NOT EXISTS done (tab TEXT, last INTEGER)")
    db = sqlite3.connect(f"file:{hist_path}?mode=ro", uri=True, timeout=120)
    for tab in ("oldraces", "races"):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tab,)).fetchone():
            continue
        at = out.execute("SELECT MAX(last) FROM done WHERE tab=?", (tab,)).fetchone()[0] or 0
        n = 0
        while True:   # short reads: the live bot writes to this database
            rows = db.execute(f"SELECT rowid, raw FROM {tab} WHERE rowid > ? ORDER BY rowid LIMIT 500", (at,)).fetchall()
            if not rows:
                break
            got = []
            for at, raw in rows:
                try:
                    rc = json.loads(zlib.decompress(raw) if isinstance(raw, bytes) else raw)
                except (ValueError, zlib.error):
                    continue
                got += [(r["horse_id"], _nm(r.get("sire")), _nm(r.get("dam")), _nm(r.get("damsire"))) for r in rc.get("runners") or []
                        if r.get("horse_id") and (r.get("sire") or r.get("dam"))]
            out.executemany("INSERT OR IGNORE INTO bred VALUES (?,?,?,?)", got)
            out.execute("INSERT INTO done VALUES (?,?)", (tab, at))
            out.commit()
            n += len(rows)
            if n % 20000 == 0:
                print(f"  breeding: {n} races read", flush=True)
    db.close()
    ped = {h: (s, f"{d}|{g}" if d else "", g) for h, s, d, g in out.execute("SELECT horse_id, sire, dam, damsire FROM bred")}
    out.close()
    return ped


class _Kin:
    """The runners of one sire (or dam's sire, or dam) so far."""
    __slots__ = ("runs", "win", "trip", "track", "n", "pl")

    def __init__(self):
        self.runs = [0, 0]                    # flat, jumps
        self.win = [[0, 0.0], [0, 0.0]]       # wins and furlongs won over: flat, jumps
        self.trip = [[0, 0] for _ in range(3)]  # jumps runs, placed: 2m / middle / further
        self.track = [[0, 0], [0, 0]]         # jumps runs, placed: other tracks, sharp ones
        self.n = self.pl = 0

    def add(self, k, f, won, placed, tb, shp):
        self.runs[k] += 1
        if won and f:
            self.win[k][0] += 1
            self.win[k][1] += f
        if k:
            self.n, self.pl = self.n + 1, self.pl + placed
            for c in (self.trip[tb], self.track[shp]):
                c[0] += 1
                c[1] += placed


def _band(f: float) -> int:
    return 0 if f <= TWO else 1 if f < FAR else 2


def _far(kin, k: int, mean: float, less=(0, 0.0), pull: float = 10.0) -> float:
    """How much further (furlongs) than average they win over, pulled towards 0 when there are few winners. less = the horse's own wins."""
    if kin is None:
        return math.nan
    n, s = kin.win[k][0] - less[0], kin.win[k][1] - less[1]
    return (s - n * mean) / (n + pull) if n > 0 else math.nan


def _suits(kin, c) -> float:
    """Placed rate in these conditions against their own usual rate."""
    if kin is None or not kin.n:
        return math.nan
    usual = kin.pl / kin.n
    return (c[1] + 30 * usual) / (c[0] + 30) - usual


def figures(hist_path: str, d: dict, ped: dict, last: str) -> np.ndarray:
    """The PED figures for every runner in d. Each race is read before it is learnt from."""
    db = sqlite3.connect(hist_path, timeout=60)
    at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
    out = np.full((len(at), len(PED)), np.nan, np.float32)
    kin: tuple = ({}, {}, {})      # by sire, by dam's sire, by dam
    own: dict = {}                 # horse -> [flat runs, furlongs, flat wins, furlongs, jumps wins, furlongs]
    tot = [[50, 50 * 9.0], [50, 50 * 19.5]]
    zero = [0, 0.0, 0, 0.0, 0, 0.0]

    def flush(rs):
        if not rs:
            return
        c, f, crs = code(str(rs[0][2] or "")), float(rs[0][3] or 0), rs[0][4]
        if c == "B":
            return
        k, tb = int(c != "F"), _band(f)
        shp = int(k and sharp(crs, c == "H"))
        m0, m1 = tot[0][1] / tot[0][0], tot[1][1] / tot[1][0]
        for x in rs if k else ():
            i = at.get((x[0], x[1]))
            if i is None:
                continue
            s, dam, g = ped.get(x[1], ("", "", ""))
            S, G, D = kin[0].get(s) if s else None, kin[1].get(g) if g else None, kin[2].get(dam) if dam else None
            o = own.get(x[1], zero)
            far = [_far(S, 0, m0), _far(G, 0, m0), _far(D, 0, m0, (o[2], o[3]), 2.0), _far(S, 1, m1), _far(G, 1, m1), _far(D, 1, m1, (o[4], o[5]), 2.0)]
            flat = [z.runs[0] / sum(z.runs) if z and sum(z.runs) >= 20 else math.nan for z in (S, G)]
            z = lambda v: 0.0 if v != v else v  # noqa: E731
            known = any(v == v for v in far + flat)
            st = (z(far[0]) + z(far[3]) + 0.5 * (z(far[1]) + z(far[4]) + z(far[2]) + z(far[5])) - (2 * (flat[0] - 0.5) if flat[0] == flat[0] else 0.0)) if known else math.nan
            out[i] = far + flat + [_suits(S, S.trip[tb]) if S else math.nan, _suits(G, G.trip[tb]) if G else math.nan, _suits(S, S.track[shp]) if S else math.nan,
                                   o[1] / o[0] if o[0] else math.nan, st, st * (f - 19.5) / 4 if f else math.nan, -st if shp and tb == 0 else 0.0 if known else math.nan]
        for x in rs:
            won, placed = x[5] == 1 and not x[6], x[5] is not None and not x[6] and x[5] <= 3
            for who, book in zip((ped.get(x[1]) or ("", "", ""))[::2] + ((ped.get(x[1]) or ("", "", ""))[1],), kin):
                if who:
                    book.setdefault(who, _Kin()).add(k, f, won, placed, tb, shp)
            if f:
                o = own.setdefault(x[1], list(zero))
                if not k:
                    o[0] += 1
                    o[1] += f
                if won:
                    o[2 + 2 * k] += 1
                    o[3 + 2 * k] += f
                    tot[k][0] += 1
                    tot[k][1] += f
    cur, batch = None, []
    for x in db.execute("SELECT ra.race_id, ru.horse_id, ra.type, ra.dist, ra.course, ru.pos, ru.nf FROM runs ru JOIN races2 ra USING(race_id)"
                        " WHERE ra.date < ? AND ru.horse_id IS NOT NULL ORDER BY ra.date, ra.off, ra.race_id", (last,)):
        if x[0] != cur:
            flush(batch)
            cur, batch = x[0], []
        batch.append(x)
    flush(batch)
    db.close()
    return out


def prices(d: dict, names: list, cols: list, rounds: int = 500) -> tuple[np.ndarray, list]:
    p, top = 0.0, []
    for s in SEEDS:
        m = novsp.fit(d, rounds, names, cols, s)
        p, top = p + 1 / novsp.apply(m, d) / len(SEEDS), m["top"]
    return 1 / p, top


def report(d: dict, old: np.ndarray, new: np.ndarray, b: dict, why: dict, top: list, what: str = "breeding", table=None) -> str:
    """d: the year's runners (bsp, ids, runs, stam, dist, shp, ...); old / new: our price without / with breeding; b: night-before prices."""
    half = lambda c: int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0  # noqa: E731
    held, ok, bsp, race = np.array([half(c) for c in d["course"]], bool), whole(d), np.clip(d["bsp"], 1.01, 1000), d["race"]
    err = lambda p: np.abs(np.log(p / bsp))  # noqa: E731
    out = ["NON-HANDICAP HURDLES AND CHASES, OUR PRICE WITHOUT " + what.upper() + " v WITH IT - the same GB races and the same 6pm night-before bookie prices",
           f"  {what} known for {np.mean(~np.isnan(d['stam'])):.0%} of runners · bets left out: " + (", ".join(f"{k} {v} races" for k, v in why.items()) or "none"),
           f"\nDOES THE MARKET THINK LIKE HARRY? Horses with 0-3 runs over jumps: SP compared with our price WITHOUT {what} (shorter = the market likes it more than we did)"]
    few = ok & (d["runs"] <= 3) & (old <= 21) & ~np.isnan(d["stam"])
    if table:
        out += table(d, old, bsp, few)
    elif few.any():
        lo, hi = np.quantile(d["stam"][few], [1 / 3, 2 / 3])
        for lab, m in (("sharp track, 2m", (d["dist"] <= TWO) & d["shp"]), ("other track, 2m", (d["dist"] <= TWO) & ~d["shp"]),
                       ("2m1f to 2m3f", (d["dist"] > TWO) & (d["dist"] < FAR)), ("2m3f and further", d["dist"] >= FAR)):
            bits = []
            for w, q in (("speedy", d["stam"] <= lo), ("in between", (d["stam"] > lo) & (d["stam"] < hi)), ("stamina", d["stam"] >= hi)):
                k = few & m & q
                if k.sum() >= 30:
                    x = np.minimum(old[k] / bsp[k], 3).mean() - np.minimum(old[few] / bsp[few], 3).mean()
                    bits.append(f"{w} {abs(x):.0%} {'shorter' if x > 0 else 'bigger'} (give or take {give_take(old[k] / bsp[k], race[k]):.0%}, n{int(k.sum())})")
            out.append(f"  {lab}: " + (" · ".join(bits) or "too few"))
    base, gain = ok & (np.minimum(old, new) <= 21), err(old) - err(new)
    out.append("\n1. HOW FAR FROM THE REAL SP? (20/1 or shorter)")
    close = []
    for lab, m in (("test", ~held), ("held-back", held), ("first run over jumps, all tracks", d["runs"] == 0), ("1-3 runs", (d["runs"] >= 1) & (d["runs"] <= 3)), ("4+ runs", d["runs"] >= 4)):
        m = base & m
        if m.sum() < 30:
            out.append(f"  {lab}: too few")
            close.append(-1.0)
            continue
        close.append(gain[m].mean())
        out.append(f"  {lab}: without {np.exp(np.median(err(old)[m])) - 1:.1%} out · with {np.exp(np.median(err(new)[m])) - 1:.1%} out · average miss "
                   f"{'smaller' if close[-1] > 0 else 'BIGGER'} by {abs(close[-1]) / err(old)[m].mean():.1%} (n{int(m.sum())})")
    sure = base.any() and gain[base].mean() > give_take(gain[base], race[base])
    at = {k: i for i, k in enumerate(zip(race, d["horse"]))}
    ix = np.array([at.get(k, -1) for k in zip(b["race"], b["horse"])])
    keep = ix >= 0
    ix, best, sp, rc, won = ix[keep], b["best"][keep], b["bsp"][keep], b["race"][keep], b["won"][keep]
    hb, v, cap, runs = held[ix], value(best, sp), best <= MAXP, d["runs"][ix]
    A, B = cap & (best >= EDGE * old[ix]), cap & (best >= EDGE * new[ix])

    def row(lab, m):
        def h(q):
            return f"{v[q].mean():+.1%} (give or take {give_take(v[q], rc[q]):.1%}, n{int(q.sum())})" if q.sum() >= 30 else f"too few (n{int(q.sum())})"
        return f"  {lab}\n     worth: test {h(m & ~hb)} · held-back {h(m & hb)}" + (
            f"\n     went off shorter than taken {(sp[m] < best[m]).mean():.0%} · middle price {np.median(best[m]):.1f} -> SP {np.median(sp[m]):.1f} · "
            f"{int(won[m].sum())} won v {(1 / sp[m]).sum():.1f} expected" if m.any() else "")
    out += ["\n2. THE BETS - best bookie price 25%+ above our price, 20/1 or shorter", row(f"WITHOUT {what}", A), row(f"WITH {what} (judged)", B),
            row(f"  with {what}, first run over jumps", B & (runs == 0)), row(f"  with {what}, has run over jumps", B & (runs > 0)), f"WHAT {what.upper()} CHANGED",
            row("bets it ADDED", B & ~A), row("bets it TOOK OUT", A & ~B), f"\nWHAT OUR PRICE WITH {what.upper()} LEANS ON MOST: " + " · ".join(top)]
    yn = lambda x: "yes" if x else "NO"  # noqa: E731
    helps = close[0] > 0 and close[1] > 0 and bool(sure)
    qs = [B & ~hb, B & hb]
    many = min(q.sum() for q in qs) >= MIN_N
    beats = [bool(many and v[q].mean() > give_take(v[q], rc[q])) for q in qs]
    out += ["\nJUDGED:", f"  1. {what} gets us closer to SP: test {yn(close[0] > 0)} · held-back {yn(close[1] > 0)} · by more than the give or take {yn(sure)}",
            f"  2. bets worth over 0 by more than the give or take: test {yn(beats[0])} · held-back {yn(beats[1])}" + ("" if many else " (too few bets)"),
            "  " + ("PASSED" if helps and all(beats) else "FAILED" + (f" - {what} helps, but not enough to beat SP" if helps else f" - {what} doesn't help" if not all(beats) else
                                                                     f" - the bets are good but {what} isn't why"))]
    return "\n".join(out)


def run(hist_path: str, base, figs=None, names=None, what: str = "breeding", table=None, key: str = "--breeding", keep: int = STAM, tail=None) -> str:
    """figs(hist_path, runners, pedigrees, last) -> the extra figures called names; keep = the one the first table is about."""
    figs, names = figs or figures, names or PED
    year = 2026 if steam.FINAL else 2025
    last = f"{year + 1}-01-01"
    print("  reading every horse's breeding (slow the first time)", flush=True)
    ped = pedigrees(hist_path, base)
    d = ownsp.table(hist_path, base, last=last, hcap=0)
    d["X"] = np.hstack([d["X"], novsp.extras(hist_path, d, last)])
    print(f"  working out the {what}", flush=True)
    P = figs(hist_path, d, ped, last)
    del ped
    print(f"  learning without {what}", flush=True)
    old, _t = prices(d, novsp.NAMES, novsp.COLS)
    print(f"  learning with {what}", flush=True)
    n = d["X"].shape[1]
    e = {**d, "X": np.hstack([d["X"], P])}
    new, top = prices(e, novsp.NAMES + names, novsp.COLS + list(range(n, n + len(names))))
    see = d["year"] == year
    X = d["X"][see]
    y = dict(race=d["race"][see], horse=d["horse"][see], course=d["course"][see], bsp=d["bsp"][see], ids=np.unique(d["ids"][see], return_inverse=True)[1],
             runs=np.nan_to_num(X[:, BASE.index("n_jumps")]), dist=X[:, BASE.index("dist")], stam=P[see][:, keep], P=P[see])
    y["shp"] = np.array([sharp(c, h == 1) for c, h in zip(y["course"], X[:, len(BASE)])], bool)
    del d, e
    print("  now the bookies' prices", flush=True)
    b, why = bspguess.load(hist_path, base, hcap=0)
    txt = report(y, old[see], new[see], b, why, top, what, table)
    return (ownsp.opened(hist_path, key) + "\n" if steam.FINAL else "") + txt + (tail() if tail else "")
