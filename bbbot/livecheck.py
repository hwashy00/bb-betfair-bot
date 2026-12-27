"""Harry 27 Dec: Rule L's live list looks worse than its test ('yeah build that'). Is the live list doing what the test did?

The same races, once they've been run, put through the test's own machinery and set beside what was logged the night before:
  0. IS THE FORM COMPLETE - ratings, SPs, marks in the results stored lately against 2025 (the comparison below can't see a gap both sides share)
  1. OUR PRICE - logged live v worked out afterwards the way the test does it
  2. THE BOOKIES' PRICES - logged live v the price history the test reads, at the same minute and at 6pm
  3. THE BETS - worth v SP of the live bets, of the ones the test would have had, and with one ingredient swapped at a time
  4. HOW UNUSUAL IS IT - the 2025 season's bets: how often did this many in a row do this badly, and how did last Christmas go?
Only races where every logged horse ran, as in the tally. GB and Ireland together. Nothing is logged, changed or sent.

Written down before running. MATCHES if both hold, otherwise there's a fault to find:
  our price within 5% for 85%+ of horses · the bookies' prices at the same minute within 5% for 85%+, the history not bigger by more than 2% on average"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import zlib
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import bspguess, featuretable, ownlive, ownsp
from .bspguess import CAP, MAXP, MIN_BK, book, night
from .livetest import norm
from .market2h import give_take
from .tenam import PAUSE, _ask, _open, _pack

EDGE, SAME, MOSTLY, BIGGER = ownsp.EDGE, 0.05, 0.85, 0.02


def main_only(px: dict) -> dict:
    return {ownlive._KEY[b.lower().replace(" ", "")]: p for b, p in px.items() if b.lower().replace(" ", "") in ownlive._KEY}


def pick(px: dict, ours: float) -> float:
    """The price a bet is taken at (0 = no bet): the best main bookie that's 25%+ too big and 20/1 or shorter, as the live list does it."""
    return max((p for p in px.values() if ours * EDGE <= p <= MAXP), default=0.0)


def logged(hist) -> tuple[list[dict], dict]:
    """(every runner logged in a race that has been run with nobody missing, {race_id: its result})."""
    db = hist.db
    rows: dict = defaultdict(list)
    for region in ("GB", "IRE"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (ownlive.TAB[region],)).fetchone():
            for day, rid, hid, horse, crs, ours, px, bet, best, ts in db.execute(f"SELECT day, race_id, horse_id, horse, course, ours, prices, bet, best, ts FROM {ownlive.TAB[region]}"):
                rows[rid].append(dict(day=day, race=rid, hid=hid, horse=horse, course=crs, region=region, ours=ours, px=json.loads(px), took=best if bet else 0.0,
                                      ts=datetime.strptime(ts, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)))
    sp = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='bspall'").fetchone():
        sp = {(str(d)[:10], norm(h)): b for d, h, b in db.execute("SELECT day, horse, bsp FROM bspall WHERE bsp > 1")}
    out, results = [], {}
    for _d, rc in hist.races():
        rs = rows.get(rc.get("race_id"))
        if not rs:
            continue
        ran = [r for r in rc.get("runners") or [] if str(r.get("position") or "").strip().upper() != "NR"]
        if {r.get("horse_id") for r in ran} != {r["hid"] for r in rs}:
            continue
        results[rc["race_id"]] = dict(rc, runners=ran, date=_d)
        for r in rs:
            r["sp"], r["off"] = sp.get((r["day"], norm(r["horse"])), 0.0), datetime.fromisoformat(str(rc["off_dt"]))
            out.append(r)
    return out, results


def priced(hist_path: str, base, rows: list[dict], results: dict) -> None:
    """r['test'] = our price made the way the test makes it: the race has been run and is read out of the results, nothing after it counts."""
    first = min(r["day"] for r in rows)
    last = (date.fromisoformat(max(r["day"] for r in rows)) + timedelta(days=1)).isoformat()
    db = sqlite3.connect(hist_path, timeout=120)
    have = {r for r, in db.execute("SELECT race_id FROM races2 WHERE date >= ?", (first,))}
    new = [rc for rid, rc in results.items() if rid not in have]      # today's: the evening job hasn't put them in the index yet
    got = {}
    with tempfile.TemporaryDirectory() as tmp:
        fp, a, b = str(Path(tmp) / "f.sqlite"), [], []
        for day in sorted({str(rc["date"])[:10] for rc in new}):
            x, y = ownlive.to_rows([rc for rc in new if str(rc["date"])[:10] == day], day)
            a, b = a + x, b + y
        featuretable.build(db, fp, {}, write_from=first, progress=None, extra=a, prices=False)
        db.close()
        for region in ("GB", "IRE"):
            if not any(r["region"] == region for r in rows):
                continue
            d = ownsp.table(hist_path, base, first=first, last=last, feats=fp, extra=b,
                            extra_gb={rc["race_id"] for rc in new if str(rc.get("region") or "").upper() == region}, region=region)
            if len(d["race"]):
                got.update(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d)))
    for r in rows:
        r["test"] = float(got.get((r["race"], r["hid"]), np.nan))


def histories(rows: list[dict], out_path: str, api, pause: float = PAUSE) -> None:
    """r['at'] / r['six'] = the main bookies' prices in the price history at the minute we logged / at 6pm. Kept in a file of its own."""
    con = _open(out_path)
    for i, r in enumerate(rows, 1):
        k = (r["race"], r["hid"])
        got = con.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", k).fetchone()
        if got:
            odds = json.loads(zlib.decompress(got[0]))
        else:
            began = time.time()
            odds = _ask(api, *k, pause)
            if odds == "refused":
                raise SystemExit("Racing API refused the request")
            if odds:
                con.execute("INSERT OR REPLACE INTO raw10 VALUES (?,?,?)", (*k, _pack(odds)))
                con.commit()
            time.sleep(max(0.0, pause - (time.time() - began)))
        six = book(odds or [], night(r["off"]))[0]
        r["at"], r["six"], r["nbk"] = main_only(book(odds or [], r["ts"])[0]), main_only(six), len(six)
        if i % 100 == 0:
            print(f"  {i}/{len(rows)}", flush=True)
    con.close()


def complete(db) -> list[str]:
    """How full the stored results of jumps handicaps are: lately, week by week, against 2025's season."""
    out = []
    today = date.today()
    spans = [("2025 season", "2025-10-01", "2026-01-01")] + [((f"{k * 7} to {k * 7 + 7} days ago" if k else "last 7 days"),
             (today - timedelta(days=7 * k + 7)).isoformat(), (today - timedelta(days=7 * k)).isoformat()) for k in (4, 3, 2, 1, 0)]
    for lab, a, b in spans:
        n, *got = db.execute("SELECT COUNT(*), SUM(ru.rpr > 0), SUM(ru.sp > 1), SUM(ru.rating > 0), SUM(ru.wt > 0), SUM(ru.jockey_id IS NOT NULL), SUM(ru.nf = 1 OR ru.ovr IS NOT NULL OR ru.pos = 1)"
                             " FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.hcap=1 AND (ra.type LIKE '%urdle%' OR ra.type LIKE '%hase%') AND ra.date >= ? AND ra.date < ?", (a, b)).fetchone()
        if n:
            out.append(f"  {lab} ({n} runs): " + " · ".join(f"{w} {(g or 0) / n:.0%}" for w, g in zip(("RPR", "SP", "mark", "weight", "jockey", "beaten distance"), got)))
    return out


def season_bets(hist_path: str, base, year: int = 2025) -> dict:
    """The test's own season at the main bookies' 6pm prices: every horse, its price, ours, SP and whether it's a bet."""
    out: dict = {k: [] for k in ("day", "race", "ours", "best", "took", "sp")}
    for region in ("GB", "IRE"):
        d = ownsp.table(hist_path, base, first=f"{year}-01-01", last=f"{year + 1}-01-01", region=region)
        ours = dict(zip(zip(d["race"], d["horse"]), ownsp.apply(ownlive.model(hist_path, base, region), d))) if len(d["race"]) else {}
        del d
        b, _w = bspguess.load(hist_path, base, year, region=region)
        db = sqlite3.connect(hist_path, timeout=60)
        days = dict(db.execute("SELECT race_id, date FROM races2 WHERE date >= ? AND date < ?", (f"{year}-01-01", f"{year + 1}-01-01")))
        db.close()
        for i, k in enumerate(zip(b["race"], b["horse"])):
            px = main_only(b["now"][i])
            if k in ours and px:
                for c, v in zip(out, (str(days.get(k[0], ""))[:10], k[0], ours[k], max(px.values()), pick(px, ours[k]), b["bsp"][i])):
                    out[c].append(v)
    return {k: np.array(v, object if k in ("day", "race") else float) for k, v in out.items()}


def worth(p, sp) -> np.ndarray:
    return np.minimum(np.asarray(p, float) / np.asarray(sp, float), CAP) - 1


def _line(lab: str, p, sp, race) -> str:
    p, sp, race = np.asarray(p, float), np.asarray(sp, float), np.asarray(race, object)
    m = (p > 1) & (sp > 1)
    if m.sum() < 5:
        return f"  {lab}: too few (n{int(m.sum())})"
    v = worth(p[m], sp[m])
    return f"  {lab}: {int(m.sum())} · worth {v.mean():+.1%} (give or take {give_take(v, race[m]):.1%}) · beat SP with {(v > 0).mean():.0%}"


def _alike(a, b) -> tuple[float, float, str]:
    """b against a: (share within 5%, how much bigger on average, words)."""
    q = np.asarray(b, float) / np.asarray(a, float)
    w = float(np.mean(np.abs(q - 1) <= SAME))
    return w, float(q.mean() - 1), f"within 5% for {w:.0%} of {len(q)} · {q.mean() - 1:+.1%} on average · more than 25% apart {np.mean(np.abs(q - 1) > 0.25):.0%}"


def report(rows: list[dict], form: list[str], s: dict | None) -> str:
    days = sorted({r["day"] for r in rows})
    race, sp = [r["race"] for r in rows], [r["sp"] for r in rows]
    out = [f"IS THE LIVE LIST DOING WHAT THE TEST DID? · {days[0]} to {days[-1]} · {len(set(race))} races where every horse ran, {len(rows)} horses", "\n0. IS THE FORM COMPLETE? (jumps handicaps)", *form]
    ok = [r for r in rows if r["test"] == r["test"]]
    if len(ok) < 50:
        return "\n".join(out + [f"\nOnly {len(ok)} horses could be priced the test's way - not enough to compare."])
    w1, _b, txt = _alike([r["ours"] for r in ok], [r["test"] for r in ok])
    far = sorted(ok, key=lambda r: -abs(np.log(r["test"] / r["ours"])))[:6]
    out += ["\n1. OUR PRICE: the test's way against what was logged live", f"  {txt}" + (f" · {len(rows) - len(ok)} the test couldn't price" if len(ok) < len(rows) else ""),
            "  furthest apart (live -> test): " + " · ".join(f"{r['horse']} {r['ours']:.1f} -> {r['test']:.1f}" for r in far)]
    lags = sorted(r["ts"] for r in rows)
    out.append(f"\n2. THE BOOKIES' PRICES: the history the test reads against what was logged live (middle list saved {lags[len(lags) // 2]:%H:%M} UTC)")
    keep = {}
    for lab, k in (("at the same minute", "at"), ("at 6pm", "six")):
        pr = [(r["px"][b], r[k][b]) for r in rows for b in r["px"] if b in r[k]]
        if len(pr) < 50:
            out.append(f"  {lab}: too few prices to compare ({len(pr)})")
            keep[k] = None
            continue
        keep[k] = _alike(*zip(*pr))
        bs = [(max(r["px"].values()), max(r[k].values())) for r in rows if r["px"] and r[k]]
        out.append(f"  {lab}: {keep[k][2]}\n     the best of them: {_alike(*zip(*bs))[2]}")
    out.append(f"  main bookies a horse: live {np.mean([len(r['px']) for r in rows]):.1f}, history at 6pm {np.mean([len(r['six']) for r in rows]):.1f}")
    thin = {r["race"] for r in rows if r["nbk"] < MIN_BK or r["test"] != r["test"]}
    t = [r for r in rows if r["race"] not in thin]
    T = [pick(r["six"], r["test"]) for r in t]
    tr, ts = [r["race"] for r in t], [r["sp"] for r in t]
    live = np.array([r["took"] for r in rows])
    both = sum(1 for r, p in zip(t, T) if p and r["took"])
    out += ["\n3. THE BETS", _line("LIVE, as logged", live, sp, race), _line("THE TEST'S WAY (its price, 6pm history)", T, ts, tr),
            f"     {both} horses are on both lists",
            _line("only our price swapped (test's price, live bookies)", [pick(r["px"], r["test"]) for r in t], ts, tr),
            _line("only the bookies swapped (live price, 6pm history)", [pick(r["six"], r["ours"]) for r in t], ts, tr),
            _line("every horse at the best main bookie, 20/1 or shorter", [p if (p := max(r["px"].values(), default=0.0)) <= MAXP else 0.0 for r in rows], sp, race)]

    def miss(a, b):
        a, b = np.asarray(a, float), np.asarray(b, float)
        m = (a > 1) & (a <= MAXP) & (b > 1)
        return f"{np.exp(np.median(np.abs(np.log(a[m] / b[m])))) - 1:.0%}" if m.sum() >= 30 else "too few"
    out.append(f"  how far from SP, typically: our price {miss([r['ours'] for r in rows], sp)} · the best main bookie {miss([max(r['px'].values(), default=0.0) for r in rows], sp)}")
    m = (live > 1) & (np.array(sp) > 1)
    if s is not None and m.sum() >= 5:
        n, now = int(m.sum()), float(worth(live[m], np.array(sp)[m]).mean())
        ix = np.array(sorted(np.flatnonzero(s["took"] > 1), key=lambda i: (s["day"][i], s["race"][i])), int)
        v = worth(s["took"][ix], s["sp"][ix])
        out += ["\n4. HOW UNUSUAL IS IT? The 2025 season, main bookies at 6pm",
                _line("its bets", s["took"], s["sp"], s["race"]), _line("every horse at the best main bookie, 20/1 or shorter", np.where(s["best"] <= MAXP, s["best"], 0), s["sp"], s["race"]),
                f"  how far from SP, typically: our price {miss(s['ours'], s['sp'])} · the best main bookie {miss(s['best'], s['sp'])}"]
        if len(v) >= 2 * n:
            runs = np.convolve(v, np.ones(n) / n, "valid")
            out.append(f"  {n} bets in a row, wherever you start: worth {now:+.1%} or less in {np.mean(runs <= now):.0%} of them · worst {runs.min():+.1%}, middle {np.median(runs):+.1%}, best {runs.max():+.1%}")
        xmas = np.array([str(d)[5:] >= "12-26" and str(d)[5:] <= "12-29" for d in s["day"]], bool)
        cnt = defaultdict(int)
        for i in ix:
            cnt[s["day"][i]] += 1
        busy = np.array([cnt[d] > 15 for d in s["day"]], bool)
        out += [_line("26 to 29 December 2025", np.where(xmas, s["took"], 0), s["sp"], s["race"]), _line("days with more than 15 bets", np.where(busy, s["took"], 0), s["sp"], s["race"])]
    a, b = w1 >= MOSTLY, keep["at"] is not None and keep["at"][0] >= MOSTLY and keep["at"][1] <= BIGGER
    out += ["\nVERDICT (written down before running)", f"  our price: {'MATCHES' if a else 'DOES NOT MATCH'} · the bookies' prices: " + ("too few to say" if keep["at"] is None else "MATCH" if b else "DO NOT MATCH")]
    return "\n".join(out)


def run(hist, hist_path: str, base, api, season: bool = True) -> str:
    rows, results = logged(hist)
    if not rows:
        return "No logged races with every horse run yet."
    print(f"  {len(rows)} horses in {len(results)} races: pricing them the test's way", flush=True)
    priced(hist_path, base, rows, results)
    print(f"  getting their price histories (about {len(rows) * PAUSE / 60:.0f} min the first time)", flush=True)
    histories(rows, str(Path(base) / "livecheck.sqlite"), api)
    s = None
    if season:
        print("  the 2025 season, to see what's normal", flush=True)
        s = season_bets(hist_path, base)
    return report(rows, complete(hist.db), s)
