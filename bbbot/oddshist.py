"""Racing API runner odds with full bookmaker price history (Pro, history from 2025-03-17).
Fetched for every core-angle horse plus a 1-in-15 sample of other NH runners as a baseline.
Test: ROI taking the BEST bookie price at first show / 10am / 60 / 30 / 10 min before the off,
with and without Best Odds Guaranteed (BOG = max(price taken, SP)), vs BSP."""
from __future__ import annotations

import json
import logging
import time
import zlib
import zlib as _z
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .history import is_exchange

log = logging.getLogger(__name__)
UK = ZoneInfo("Europe/London")
START = "2025-03-17"
CORE = "CORE: on win mark, poor lately, conditions ok"


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS odds_raw (race_id TEXT, horse_id TEXT, grp TEXT, raw BLOB,"
               " PRIMARY KEY (race_id, horse_id))")
    db.commit()


def _group(f: dict, race_id: str, horse_id: str) -> str | None:
    if f.get(CORE) == "yes":
        return "core*" if f.get("CORE yes × class") in ("Class 4", "Ireland") else "core"
    return "sample" if _z.crc32(f"{race_id}{horse_id}".encode()) % 15 == 0 else None


def _flat_group(race_id: str, horse_id: str, every: int) -> str | None:
    """Flat/AW: a random 1-in-`every` sample of all runners (random = fair for testing)."""
    return "flat" if _z.crc32(f"{race_id}{horse_id}".encode()) % every == 0 else None


def download(hist, api, flat: bool = False, every: int = 3) -> int:
    """NH: core-angle horses + 1-in-15 sample. flat=True: a random 1-in-`every` sample of Flat/AW runners."""
    from .factors import target_rows
    db = hist.db
    _ensure(db)
    have = {(r, h) for r, h in db.execute("SELECT race_id, horse_id FROM odds_raw")}
    todo = []
    rows = target_rows(hist, since=START, with_row=True, codes="F" if flat else "HCB")
    for f, _bsp, _won, _day, _c, rid, r in rows:
        if r["date"] < START or (rid, r["horse_id"]) in have:
            continue
        g = _flat_group(rid, r["horse_id"], every) if flat else _group(f, rid, r["horse_id"])
        if g:
            todo.append((rid, r["horse_id"], g))
    log.info("odds: %d stored, %d to fetch", len(have), len(todo))
    t0 = time.time()
    got = 0
    for i, (rid, hid, g) in enumerate(todo, 1):
        try:
            data = api._get(f"/v1/odds/{rid}/{hid}")
        except RuntimeError as e:
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                raise SystemExit(f"Racing API refused ({str(e)[:60]})")
            continue
        blob = zlib.compress(json.dumps(data.get("odds") or [], separators=(",", ":")).encode())
        _retry(db.execute, "INSERT OR REPLACE INTO odds_raw VALUES (?,?,?,?)", (rid, hid, g, blob))
        got += 1
        if i % 200 == 0:
            _retry(db.commit)
            rate = i / (time.time() - t0)
            log.info("odds: %d/%d (~%.0f min left)", i, len(todo), (len(todo) - i) / rate / 60)
    _retry(db.commit)
    return got


def _retry(fn, *a):
    from .oldraces import _retry as r
    return r(fn, *a)


def _dec(x):
    try:
        v = float(x)
        return v if v > 1 else None
    except (TypeError, ValueError):
        return None


def price_at(odds: list, when: datetime) -> float | None:
    """Best bookie price available at `when` (each bookie's latest change at or before it)."""
    best = None
    for o in odds:
        if is_exchange(o.get("bookmaker")):
            continue
        cands = []
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p and t <= when:
                cands.append((t, p))
        if cands:
            p = max(cands)[1]
            best = p if best is None or p > best else best
    return best


def first_show_median(odds: list) -> float | None:
    """The MEDIAN of each bookie's first price - the market's consensus, not one generous outlier."""
    firsts = []
    for o in odds:
        if is_exchange(o.get("bookmaker")):
            continue
        hs = []
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p:
                hs.append((t, p))
        if hs:
            firsts.append(min(hs)[1])
    if not firsts:
        return None
    firsts.sort()
    k = len(firsts)
    return firsts[k // 2] if k % 2 else (firsts[k // 2 - 1] + firsts[k // 2]) / 2


def first_show(odds: list) -> tuple[float | None, datetime | None]:
    best, at = None, None
    for o in odds:
        if is_exchange(o.get("bookmaker")):
            continue
        hs = []
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            if p:
                hs.append((t, p))
        if hs:
            t, p = min(hs)
            if best is None or p > best:
                best, at = p, t
    return best, at


def test(hist, commission: float = 0.02) -> str:
    from .history import stats
    db = hist.db
    _ensure(db)
    meta = {}
    from .factors import _class_band
    for rid, hid, off, bsp, pos, sp, cls, region in db.execute(
            "SELECT r.race_id, r.horse_id, ra.off, r.bsp, r.pos, r.sp, ra.cls, ra.region FROM runs r"
            " JOIN races2 ra USING(race_id) WHERE ra.date >= ?", (START,)):
        band = _class_band(cls)
        if band == "?" and region == "IRE":
            band = "Ireland"
        meta[(rid, hid)] = (off, bsp, pos == 1, sp, band)
    groups: dict[str, dict[str, list]] = {}
    for rid, hid, grp, raw in db.execute("SELECT race_id, horse_id, grp, raw FROM odds_raw"):
        m = meta.get((rid, hid))
        if not m or not m[1]:
            continue
        off_s, bsp, won, sp, band = m
        try:
            off = datetime.fromisoformat(off_s)
        except (TypeError, ValueError):
            continue
        odds = json.loads(zlib.decompress(raw))
        local = off.astimezone(UK)
        snaps = {"first show": first_show(odds)[0],
                 "10am": price_at(odds, datetime(local.year, local.month, local.day, 10, tzinfo=UK)),
                 "60 min before": price_at(odds, off - timedelta(minutes=60)),
                 "30 min before": price_at(odds, off - timedelta(minutes=30)),
                 "10 min before": price_at(odds, off - timedelta(minutes=10))}
        labels = {"core": ["CORE angle"], "core*": ["CORE angle", "CORE ⭐ Class 4 / Ireland"],
                  "sample": ["baseline sample (other runners)"]}.get(grp)
        if not labels:  # held-up / Flat downloads are not part of this test
            continue
        if grp != "sample":
            labels.append(f"CORE × {band}")
        for lab in labels:
            g = groups.setdefault(lab, {})
            g.setdefault("BSP", []).append({"bsp": bsp, "won": won})
            for k, p in snaps.items():
                if p:
                    g.setdefault(k, []).append({"p": p, "won": won, "sp": sp, "bsp": bsp})
    if not groups:
        return "No odds history yet - run oddsdl first."
    out = ["EARLY BOOKIE PRICE vs BSP (best price across bookies; BOG = paid the bigger of that price and SP)",
           "ROI per £1, prices over 50 ignored. 'drifted' = SP ended bigger than the price taken.", ""]
    order = ["CORE ⭐ Class 4 / Ireland", "CORE angle"] + [f"CORE × {b}" for b in
                                                          ("Class 1-2", "Class 3", "Class 4", "Class 5-7", "Ireland")]
    for lab in order + ["baseline sample (other runners)"]:
        g = groups.get(lab)
        if not g:
            continue
        s = stats(g["BSP"])
        out.append(f"{lab}\n  at BSP (2% comm)   n{s['n']:<5} ROI {s['roi']:+.1%}")
        for k in ("first show", "10am", "60 min before", "30 min before", "10 min before"):
            rs = [r for r in g.get(k, []) if r["p"] <= 50]
            if not rs:
                continue
            roi = sum((r["p"] - 1) if r["won"] else -1 for r in rs) / len(rs)
            bog = [r for r in rs if r["sp"]]
            roi_bog = sum((max(r["p"], r["sp"]) - 1) if r["won"] else -1 for r in bog) / max(len(bog), 1)
            drift = sum(1 for r in bog if r["sp"] > r["p"]) / max(len(bog), 1)
            out.append(f"  {k:17}  n{len(rs):<5} ROI {roi:+.1%} · with BOG {roi_bog:+.1%} · drifted {drift:.0%}")
        out.append("")
    return "\n".join(out)


def download_heldup(hist, api) -> int:
    """Harry 21 Dec: bookie price history for every HELD-UP jumps runner since START (style from the saved pace
    baseline, pace_runners sty 4). Resumable; skips runners already stored."""
    db = hist.db
    _ensure(db)
    have = {(r, h) for r, h in db.execute("SELECT race_id, horse_id FROM odds_raw")}
    todo = [(r, h) for r, h in db.execute(
        "SELECT pn.race_id, pn.horse_id FROM pace_runners pn JOIN pace_races pr USING(race_id)"
        " WHERE pn.sty = 4 AND pr.date >= ?", (START,)) if (r, h) not in have]
    log.info("odds (held up): %d stored, %d to fetch", len(have), len(todo))
    print(f"held-up runners to fetch: {len(todo)}", flush=True)
    t0 = time.time()
    got = 0
    for i, (rid, hid) in enumerate(todo, 1):
        try:
            data = api._get(f"/v1/odds/{rid}/{hid}")
        except RuntimeError as e:
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                raise SystemExit(f"Racing API refused ({str(e)[:60]})")
            continue
        blob = zlib.compress(json.dumps(data.get("odds") or [], separators=(",", ":")).encode())
        _retry(db.execute, "INSERT OR REPLACE INTO odds_raw VALUES (?,?,?,?)", (rid, hid, "heldup", blob))
        got += 1
        if i % 200 == 0:
            _retry(db.commit)
            rate = i / (time.time() - t0)
            print(f"  {i}/{len(todo)} (~{(len(todo) - i) / rate / 60:.0f} min left)", flush=True)
    _retry(db.commit)
    return got


def exbook_test(hist, horse_names: dict) -> str:
    """Harry 21 Dec: HELD-UP horses the EXCHANGE isn't offering high. Exchange prices are usually well above the
    bookies'; a held-up horse whose Betfair price 30 min before the off is NOT much bigger than the best bookie
    price then suggests informed money on the exchange. Bands of exchange / best bookie price, 30 min before the off.
    Decided at 30 min (exchange 20/1 or shorter), SETTLED AT BETFAIR SP. Reference: the same bands for the random
    1-in-15 sample of all runners. 2026 locked by the reporter, HALF the tracks held back."""
    import hashlib

    import numpy as np

    from . import steam
    from .bftest import _norm
    db = hist.db
    _ensure(db)
    o = steam.load(db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    meta = {}
    for rid, hid, horse, off, d_, crs in db.execute(
            "SELECT r.race_id, r.horse_id, r.horse, ra.off, ra.date, ra.course FROM runs r JOIN races2 ra"
            " USING(race_id) WHERE ra.date >= ?", (START,)):
        meta[(rid, hid)] = (horse, off, str(d_)[:10], str(crs or ""))
    ratio = np.full(n, np.nan)
    grp = np.zeros(n, "U8")
    held = np.zeros(n, bool)
    nb = 0
    for rid, hid, g, raw in db.execute("SELECT race_id, horse_id, grp, raw FROM odds_raw"):
        m = meta.get((rid, hid))
        if not m or g not in ("heldup", "sample"):
            continue
        horse, off_s, d10, crs = m
        i = idx.get((int(d10.replace("-", "")), horse_names.get(hid) or _norm(horse or "")))
        if i is None or not o["p30"][i] > 1:
            continue
        try:
            off = datetime.fromisoformat(off_s)
        except (TypeError, ValueError):
            continue
        bk = price_at(json.loads(zlib.decompress(raw)), off - timedelta(minutes=30))
        if not bk:
            continue
        ratio[i] = o["p30"][i] / bk
        grp[i] = g
        held[i] = int(hashlib.md5(crs.encode()).hexdigest(), 16) % 2 == 0
        nb += 1
    # a sampled runner that is ALSO held up counts as held up
    hu = np.zeros(n, bool)
    for d_, hid, horse in db.execute(
            "SELECT pr.date, pn.horse_id, ru.horse FROM pace_runners pn JOIN pace_races pr USING(race_id)"
            " JOIN runs ru ON ru.race_id = pn.race_id AND ru.horse_id = pn.horse_id WHERE pn.sty = 4 AND pr.date >= ?",
            (START,)):
        i = idx.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid) or _norm(horse or "")))
        if i is not None:
            hu[i] = True
    if not nb:
        return "No runners with both prices yet - run: bbbot oddsdl --heldup"
    ln = steam.reporter(o)
    p30, bsp = o["p30"], o["bsp"]
    b = ~np.isnan(ratio) & (p30 > 1) & (p30 <= 21) & (bsp > 1)
    bands = ((0, 0.95, "exchange SHORTER than the bookies (under 0.95)"), (0.95, 1.05, "about the same (0.95-1.05)"),
             (1.05, 1.15, "exchange 5-15% bigger"), (1.15, 1.30, "exchange 15-30% bigger"),
             (1.30, 99, "exchange 30%+ bigger"))
    out = ["EXCHANGE v BOOKIES - held-up horses · ratio = Betfair price 30 min before the off / best bookie price then "
           "· decided at 30 min, 20/1 or shorter · SETTLED AT BETFAIR SP · HALF the tracks held back",
           f"  runners with both prices: {nb} · held up: {(b & hu).sum()} · median ratio held up "
           f"{np.nanmedian(ratio[b & hu]) if (b & hu).any() else float('nan'):.2f}, all sampled "
           f"{np.nanmedian(ratio[b & (grp == 'sample')]) if (b & (grp == 'sample')).any() else float('nan'):.2f}"]
    for lo, hi, lab in bands:
        m = b & (ratio >= lo) & (ratio < hi)
        out.append(f"\n{lab}:")
        out.append(ln(m & hu & ~held, "  HELD UP - test", price=bsp, minn=30))
        out.append(ln(m & hu & held, "  HELD UP - HELD-BACK", price=bsp, minn=30))
        out.append(ln(m & (grp == "sample") & ~hu, "  reference: other runners (sample)", price=bsp, minn=30))
    return "\n".join(x for x in out if x)


def avg_price_at(odds: list, when: datetime, minbk: int = 5) -> float | None:
    """AVERAGE bookie price at `when` (each bookie's latest price at or before it, exchanges left out).
    None unless at least `minbk` bookies are priced, so one odd bookie can't be 'the average'."""
    ps: dict[str, tuple] = {}
    for o in odds:
        if is_exchange(o.get("bookmaker")):
            continue
        for h in o.get("history") or []:
            p = _dec(h.get("decimal"))
            try:
                t = datetime.fromisoformat(h.get("changed_at"))
            except (TypeError, ValueError):
                continue
            k = str(o.get("bookmaker"))
            if p and t <= when and (k not in ps or (t, p) > ps[k]):
                ps[k] = (t, p)
    return sum(p for _, p in ps.values()) / len(ps) if len(ps) >= minbk else None


GAP_BANDS = ((0, 1.0, "exchange SHORTER than the bookies"), (1.0, 1.1, "exchange 0-10% bigger"),
             (1.1, 1.2, "exchange 10-20% bigger"), (1.2, 1.3, "exchange 20-30% bigger"),
             (1.3, 1.5, "exchange 30-50% bigger"), (1.5, 99, "exchange 50%+ bigger"))


def avggap_test(hist, horse_names: dict, year: int = 2025) -> str:
    """Harry 22 Dec: AVERAGE bookie price v Betfair price RIGHT AT THE OFF, do BIG differences pay? One year (2025).
    Bookies at the off = the returned SP (drawn from the main bookies' prices at the off; on file for every runner).
    Betfair at the off = BSP. JUDGED line fixed before running: BSP 30%+ bigger than SP, BSP 20/1 or shorter.
    Cross-check: the true average of 5+ bookies' last prices by the scheduled off, where that history is stored."""
    import hashlib

    import numpy as np

    from . import steam
    from .bftest import _norm
    db = hist.db
    _ensure(db)
    if steam.FINAL:
        year = steam.LOCK_YEAR
    o = steam.load(db, horse_names)
    n = len(o["won"])
    p, bsp = o["sp"], o["bsp"]
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"])) if d // 10000 == year}
    meta = {}
    jumps, held = np.zeros(n, bool), np.zeros(n, bool)
    for rid, hid, horse, off, d_, crs, typ in db.execute(
            "SELECT r.race_id, r.horse_id, r.horse, ra.off, ra.date, ra.course, ra.type FROM runs r JOIN races2 ra"
            " USING(race_id) WHERE ra.date >= ? AND ra.date < ?", (f"{year}-01-01", f"{year + 1}-01-01")):
        i = idx.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid) or _norm(horse or "")))
        if i is None or steam.code(str(typ or "")) == "F":
            continue
        meta[(rid, hid)] = (i, off)
        jumps[i] = True
        held[i] = int(hashlib.md5(str(crs or "").encode()).hexdigest(), 16) % 2 == 0
    b = jumps & (p > 1) & (bsp > 1) & (bsp <= 21)
    if not b.any():
        return f"No {year} jumps runners with both an SP and a Betfair SP."
    avg = np.full(n, np.nan)
    for rid, hid, raw in db.execute("SELECT race_id, horse_id, raw FROM odds_raw WHERE grp != 'flat'"):
        m = meta.get((rid, hid))
        if not m or not b[m[0]]:
            continue
        try:
            when = datetime.fromisoformat(m[1])
        except (TypeError, ValueError):
            continue
        avg[m[0]] = avg_price_at(json.loads(zlib.decompress(raw)), when) or np.nan
    ratio = np.where(b, bsp / np.where(p > 1, p, 1), np.nan)
    r2 = bsp / avg
    both = b & ~np.isnan(r2)
    ln = steam.reporter(o)
    out = [f"AVERAGE BOOKIE v EXCHANGE AT THE OFF - every jumps runner in {year} · bookies = SP · exchange = Betfair SP "
           "· Betfair SP 20/1 or shorter · bet at Betfair SP · HALF the tracks held back",
           f"  runners: {b.sum()} · typical gap: exchange {np.median(ratio[b]) - 1:+.0%} v SP"
           + (f" · true bookie average also on file for {both.sum()} (typical gap {np.median(r2[both]) - 1:+.0%}; "
              f"average v SP {np.median(avg[both] / p[both]) - 1:+.0%})" if both.any() else "")]

    def block(m, lab):
        if m.any():
            out.append(f"\n{lab} · middle Betfair SP {np.median(bsp[m]):.1f}:")
            out.append(ln(m & ~held, "  test", price=bsp, minn=30))
            out.append(ln(m & held, "  HELD-BACK", price=bsp, minn=30))

    block(b, "reference: every runner, any gap")
    block(b & (ratio >= 1.3), "JUDGED: exchange 30%+ BIGGER than the bookies")
    block(both & (r2 >= 1.3), "cross-check: 30%+ bigger than the TRUE average of 5+ bookies (part of the runners, mostly "
                              "held-up horses)")
    out.append("\n--- every gap size, for the pattern only ---")
    for lo, hi, lab in GAP_BANDS:
        block(b & (ratio >= lo) & (ratio < hi), lab)
    return "\n".join(out)


def oneclose_mask(mkt, bsp, sp, ok, near: float = 1.10, wide: float = 1.20, lo: float = 7.0, hi: float = 21.0):
    """(pick, peers). pick = the ONE outsider in the race (BSP lo-hi) whose BSP is within `near` of the bookies' SP
    while the other outsiders (3+ of them, BSP lo or bigger) are typically `wide`+ bigger. peers = the other runners
    in the same races and the same price range. mkt must be grouped by race; every runner needs both prices."""
    import numpy as np
    n = len(mkt)
    pick, peers = np.zeros(n, bool), np.zeros(n, bool)
    st = np.flatnonzero(np.r_[True, mkt[1:] != mkt[:-1]])
    for a, z in zip(st, np.append(st[1:], n)):
        if not ok[a:z].all():
            continue
        r, x = bsp[a:z] / sp[a:z], bsp[a:z]
        out = x >= lo
        close = np.flatnonzero(out & (r <= near))
        if len(close) != 1 or x[close[0]] > hi:
            continue
        rest = out.copy()
        rest[close[0]] = False
        if rest.sum() < 3 or np.median(r[rest]) < wide:
            continue
        pick[a + close[0]] = True
        peers[a:z] = rest & (x <= hi)
    return pick, peers


def oneclose_test(hist, horse_names: dict, five: bool = False) -> str:
    """Harry (Nov, tested 22 Dec): most outsiders are way bigger on Betfair than with the bookies, but often ONE in the
    race, around 10/1, is close to the bookies' price - does it run better than its price? At the off: SP v Betfair SP.
    JUDGED line fixed before running (see oneclose_mask defaults).
    five=True (22 Dec, second look at the same data): the SAME picks split by how close - within 5% of SP or shorter
    (JUDGED) v 5-10%. A real signal should be clearly stronger in the closer half."""
    import hashlib

    import numpy as np

    from . import steam
    from .bftest import _norm
    o = steam.load(hist.db, horse_names)
    n = len(o["won"])
    idx = {(int(d), nm): i for i, (d, nm) in enumerate(zip(o["day"], o["name"]))}
    jumps, held = np.zeros(n, bool), np.zeros(n, bool)
    side: dict[str, bool] = {}
    for hid, horse, d_, crs, typ in hist.db.execute(
            "SELECT r.horse_id, r.horse, ra.date, ra.course, ra.type FROM runs r JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= '2016-01-01'"):
        i = idx.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid) or _norm(horse or "")))
        if i is None or steam.code(str(typ or "")) == "F":
            continue
        c = str(crs or "")
        if c not in side:
            side[c] = int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0
        jumps[i], held[i] = True, side[c]
    del idx
    sp, bsp = o["sp"], o["bsp"]
    ok = jumps & (sp > 1) & (bsp > 1)
    yr = o["day"] // 10000
    vis = (yr == steam.LOCK_YEAR) if steam.FINAL else (yr < (steam.LOCK_YEAR or 9999))
    ln = steam.reporter(o)
    pick, peers = oneclose_mask(o["mkt"], bsp, sp, ok)
    loose, _ = oneclose_mask(o["mkt"], bsp, sp, ok, near=1.15)
    out = ["THE ONE CLOSE OUTSIDER - jumps races at the off · Betfair SP 6/1 to 20/1 and within 10% of the bookies' SP · "
           "the ONLY outsider in the race that close · 3+ other outsiders, typically 20%+ bigger on Betfair · bet at "
           "Betfair SP · HALF the tracks held back"]

    def block(m, lab):
        v = m & vis
        if not v.any():
            out.append(f"\n{lab}: none")
            return
        exp = (1 / bsp[v]).sum()
        out.append(f"\n{lab} · middle Betfair SP {np.median(bsp[v]):.1f} · {int(o['won'][v].sum())} winners, "
                   f"{exp:.0f} expected from the prices:")
        out.append(ln(m & ~held, "  test", price=bsp, minn=30, years=True))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, minn=30, years=True))

    if five:
        near5 = np.zeros(n, bool)
        near5[ok] = bsp[ok] / sp[ok] <= 1.05
        out[0] = out[0].replace("THE ONE CLOSE OUTSIDER", "THE ONE CLOSE OUTSIDER, SPLIT BY HOW CLOSE")
        block(pick & near5, "JUDGED: within 5% of the bookies' SP, or shorter")
        block(pick & ~near5, "compare: 5-10% bigger than SP (the rest of the same picks)")
        block(pick, "both together (the last test)")
        return "\n".join(out)
    block(pick, "JUDGED: the one close outsider")
    block(peers, "reference: the other 6/1-20/1 horses in the SAME races")
    block(loose, "wider net, for the pattern only: within 15%")
    return "\n".join(out)


def rule_close_test(hist, horse_names: dict) -> str:
    """Harry 22 Dec: put 'close to the bookies' ON TOP of a live rule, biggest one first: Rule A (handicap hurdle,
    shortened 20%+ from 60 to 30 min, 3/1-20/1 at 30 min). Filter: Betfair SP within 10% of the bookies' SP. The
    filter is only known at the off, so EVERY line is bet at Betfair SP (the 30-min price would be a leak)."""
    import hashlib

    import numpy as np

    from . import steam
    from .bftest import _norm
    o = steam.load(hist.db, horse_names)
    n = len(o["won"])
    p30, p60, sp, bsp = o["p30"], o["p60"], o["sp"], o["bsp"]
    hh = np.char.startswith(o["kind"].astype(str), "Hurdle handicap")
    both = hh & (sp > 1) & (bsp > 1)
    s60 = np.where((p60 > 1) & (p30 > 1), p60 / np.where(p30 > 1, p30, 1), 0.0)
    band = both & (p30 >= 4) & (p30 <= 21) & (s60 > 0)
    a = band & (s60 >= 1.20)
    near = np.zeros(n, bool)
    near[both] = bsp[both] / sp[both] <= 1.10
    idx = {(int(o["day"][i]), o["name"][i]): i for i in np.flatnonzero(band)}
    known, held = np.zeros(n, bool), np.zeros(n, bool)
    for hid, horse, d_, crs in hist.db.execute(
            "SELECT r.horse_id, r.horse, ra.date, ra.course FROM runs r JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= '2016-01-01'"):
        i = idx.get((int(str(d_)[:10].replace("-", "")), horse_names.get(hid) or _norm(horse or "")))
        if i is not None:
            known[i] = True
            held[i] = int(hashlib.md5(str(crs or "").encode()).hexdigest(), 16) % 2 == 0
    yr = o["day"] // 10000
    vis = (yr == steam.LOCK_YEAR) if steam.FINAL else (yr < (steam.LOCK_YEAR or 9999))
    ln = steam.reporter(o)
    out = ["RULE A + CLOSE TO THE BOOKIES - handicap hurdle, shortened 20%+ from 60 to 30 min, 3/1-20/1 at 30 min · "
           "filter: Betfair SP within 10% of the bookies' SP (or shorter) · every line bet at Betfair SP · HALF the "
           "tracks held back"]

    def block(m, lab, years=True):
        m = m & known
        v = m & vis
        if not v.any():
            out.append(f"\n{lab}: none")
            return
        out.append(f"\n{lab} · middle Betfair SP {np.median(bsp[v]):.1f} · {int(o['won'][v].sum())} winners, "
                   f"{(1 / bsp[v]).sum():.0f} expected from the prices:")
        out.append(ln(m & ~held, "  test", price=bsp, minn=30, years=years))
        out.append(ln(m & held, "  HELD-BACK", price=bsp, minn=30, years=years))

    block(a, "Rule A as it is, bet at SP")
    block(a & near, "JUDGED: Rule A + within 10% of the bookies")
    block(a & ~near, "compare: Rule A, more than 10% bigger than the bookies")
    block(band & ~(s60 >= 1.20) & near, "reference: NOT steamers, within 10% (does Rule A add anything?)", years=False)
    return "\n".join(out)
