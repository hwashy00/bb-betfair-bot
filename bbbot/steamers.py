"""Market moves test, 2016-26, jumps only: are horses that get BACKED before the off (price shortening on the
Betfair exchange) still worth backing - and does it depend on running style (front-runners vs the rest)?

Prices: Betfair historic files (10am, 60 and 10 min before the off, BSP). Style: each horse's usual early
position from its previous race comments (F front-runner, P prominent, M midfield, H held up).
You can only act on a steam once it has happened, so bets are settled at the 10-min price and at BSP
(2% commission), never at the earlier price."""
from __future__ import annotations

import math

PERIODS = (("2016-19", "2016-01-01", "2019-12-31"), ("2020-23", "2020-01-01", "2023-12-31"),
           ("2024-26", "2024-01-01", "2099-12-31"))
MOVES = ((-9.0, -0.30, "steamed 30%+"), (-0.30, -0.15, "steamed 15-30%"), (-0.15, -0.05, "shortened 5-15%"),
         (-0.05, 0.05, "about the same"), (0.05, 0.25, "drifted 5-25%"), (0.25, 99.0, "drifted 25%+"))
STYLE = {"F": "front-runner", "P": "prominent", "M": "midfield", "H": "held up", None: "style unknown"}
BANDS = (3.0, 5.0, 10.0, 20.0, 50.0)


def _num(x):
    return x if isinstance(x, (int, float)) and math.isfinite(x) else None


def _band(p: float) -> int:
    return sum(p >= b for b in BANDS)


def collect(hist, codes: str = "HCB") -> list[tuple]:
    """(period, style, move 10am->10min or None, move 60->10min or None, p10, bsp, won, course) per jumps runner."""
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    bf = {}
    for day, venue, name, p10am, a10am, p60, a60, p10, a10, bsp, won in db.execute(
            "SELECT day, venue, name, p10am, a10am, p60, a60, p10, a10, bsp, won FROM bfhist"):
        bsp, p10 = _num(bsp), _num(p10)
        if not bsp or bsp <= 1 or not p10 or p10 <= 1 or not (_num(a10) is not None and a10 <= 10):
            continue
        e = _num(p10am) if _num(a10am) is not None and a10am <= 60 else None
        s = _num(p60) if _num(a60) is not None and a60 <= 30 else None
        bf[(day, _bfnorm(venue), _bfnorm(name))] = (e, s, p10, bsp, int(won or 0))
    out = []
    for day, course, typ, horse, style, rid, hcap, fld, cls in db.execute(
            "SELECT ra.date, ra.course, ra.type, r.horse, ps.style, r.race_id, ra.hcap, ra.field, ra.cls"
            " FROM runs r JOIN races2 ra USING(race_id)"
            " LEFT JOIN pstyle ps ON ps.race_id = r.race_id AND ps.horse_id = r.horse_id"
            " WHERE ra.date >= '2016-01-01' AND ra.region IN ('GB', 'IRE')"):
        if code(str(typ or "")) not in codes:
            continue
        hit = bf.get((day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or "")))
        if not hit:
            continue
        e, s, p10, bsp, won = hit
        per = next((i for i, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
        if per is None:
            continue
        m1 = p10 / e - 1 if e and e > 1 else None
        m2 = p10 / s - 1 if s and s > 1 else None
        out.append((per, style, m1, m2, p10, bsp, won, course or "", rid, day, code(str(typ or "")), int(hcap or 0),
                    int(fld or 0), str(cls or "")))
    return out


def _stats(rows: list[tuple], rate: dict) -> str:
    rows = [r for r in rows if r[5] <= 50]
    n = len(rows)
    if n < 30:
        return f"n{n} (too few)"
    w = sum(r[6] for r in rows)
    e = sum(1 / r[5] for r in rows)
    adj = sum(rate.get((r[0], _band(r[5])), 1.0) / r[5] for r in rows)
    roi_b = sum(((r[5] - 1) * 0.98) if r[6] else -1 for r in rows) / n
    roi_p = sum(((r[4] - 1) * 0.98) if r[6] else -1 for r in rows) / n
    z = (w - adj) / math.sqrt(max(sum(rate.get((r[0], _band(r[5])), 1.0) / r[5] * (1 - 1 / r[5]) for r in rows), 1e-9))
    return (f"n{n:<6} won {w:<5} A/E vs BSP {w / e:.2f} · vs same price {w / adj:.2f} (z{z:+.1f}) · "
            f"ROI at BSP {roi_b:+.1%} · at 10-min price {roi_p:+.1%}")


def run(hist) -> str:
    rows = collect(hist)
    if not rows:
        return "No Betfair history matched to jumps runs - run bfhistdl first."
    # same-price expectation: every runner's win rate per period and BSP band
    agg: dict = {}
    for r in rows:
        if r[5] <= 50:
            k = (r[0], _band(r[5]))
            a = agg.setdefault(k, [0, 0.0])
            a[0] += r[6]
            a[1] += 1 / r[5]
    rate = {k: (w / e if e else 1.0) for k, (w, e) in agg.items()}
    out = [f"MARKET MOVES TEST · jumps 2016-26 · {len(rows):,} runners matched to Betfair history",
           "Bets settled at BSP and at the price 10 min before the off (2% commission, BSP over 50 ignored).",
           "'vs same price' = wins vs horses at the same BSP in the same years: above 1 = still underpriced.", ""]
    for idx, lab in ((2, "10am → 10 min before"), (3, "60 min → 10 min before")):
        out.append(f"PRICE MOVE {lab}")
        for lo, hi, name in MOVES:
            g = [r for r in rows if r[idx] is not None and lo <= r[idx] < hi]
            out.append(f"  {name:16} " + _stats(g, rate))
        out.append("")
    for idx, lab in ((2, "10am → 10 min"), (3, "60 → 10 min")):
        out.append(f"BACKED 15%+ ({lab}) BY RUNNING STYLE")
        for st in ("F", "P", "M", "H", None):
            g = [r for r in rows if r[idx] is not None and r[idx] <= -0.15 and r[1] == st]
            out.append(f"  {STYLE[st]:14} " + _stats(g, rate))
        g = [r for r in rows if r[idx] is not None and r[idx] <= -0.15 and r[1] in ("P", "M", "H")]
        out.append(f"  NOT front-runner (P/M/H) " + _stats(g, rate))
        out.append("")
    out.append("BACKED 15%+ (60 → 10 min), NOT front-runner, by period (an edge should show in all three):")
    for i, (name, _a, _b) in enumerate(PERIODS):
        g = [r for r in rows if r[0] == i and r[3] is not None and r[3] <= -0.15 and r[1] in ("P", "M", "H")]
        out.append(f"  {name} " + _stats(g, rate))
    out.append("  (front-runners, same moves) ")
    for i, (name, _a, _b) in enumerate(PERIODS):
        g = [r for r in rows if r[0] == i and r[3] is not None and r[3] <= -0.15 and r[1] == "F"]
        out.append(f"  {name} " + _stats(g, rate))
    return "\n".join(out)


# ------------------------------------------------------------------ the last 10 minutes (needs bfhistdl --late)
# row: (period, style, p10, p5, p2, p1, plast, bsp, won) - minutes before the ACTUAL off
P10, P5, P2, P1, PL, BSP, WON = 2, 3, 4, 5, 6, 7, 8


def collect_late(hist, codes: str = "HCB") -> list[tuple]:
    """A price only counts if it traded recently (10m: within 5 min, 5m: 3, 2m/1m/last: 2)."""
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    bf = {}
    for day, venue, name, p10, a10, p5, a5, p2, a2, p1, a1, pl, al, bsp, won in db.execute(
            "SELECT day, venue, name, p10, a10, p5, a5, p2, a2, p1, a1, plast, alast, bsp, won FROM bflate"):
        bsp = _num(bsp)
        if not bsp or bsp <= 1:
            continue

        def ok(p, a, lim):
            return _num(p) if _num(p) and p > 1 and _num(a) is not None and a <= lim else None
        bf[(day, _bfnorm(venue), _bfnorm(name))] = (ok(p10, a10, 5), ok(p5, a5, 3), ok(p2, a2, 2), ok(p1, a1, 2),
                                                    ok(pl, al, 2), bsp, int(won or 0))
    out = []
    for day, course, typ, horse, style in db.execute(
            "SELECT ra.date, ra.course, ra.type, r.horse, ps.style FROM runs r JOIN races2 ra USING(race_id)"
            " LEFT JOIN pstyle ps ON ps.race_id = r.race_id AND ps.horse_id = r.horse_id"
            " WHERE ra.date >= '2016-01-01' AND ra.region IN ('GB', 'IRE')"):
        if code(str(typ or "")) not in codes:
            continue
        hit = bf.get((day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or "")))
        per = next((i for i, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
        if hit and per is not None:
            out.append((per, style) + hit + (course or "",))
    return out


def _late_stats(rows, rate, price_idx: int) -> str:
    """ROI backing at the price in column price_idx and at BSP; wins vs horses at the same BSP."""
    rows = [r for r in rows if r[BSP] <= 50 and r[price_idx]]
    n = len(rows)
    if n < 30:
        return f"n{n} (too few)"
    w = sum(r[WON] for r in rows)
    adj = sum(rate.get((r[0], _band(r[BSP])), 1.0) / r[BSP] for r in rows)
    var = sum(rate.get((r[0], _band(r[BSP])), 1.0) / r[BSP] * (1 - 1 / r[BSP]) for r in rows)
    roi_p = sum(((r[price_idx] - 1) * 0.98) if r[WON] else -1 for r in rows) / n
    roi_b = sum(((r[BSP] - 1) * 0.98) if r[WON] else -1 for r in rows) / n
    return (f"n{n:<6} won {w:<5} vs same price {w / adj:.2f} (z{(w - adj) / math.sqrt(max(var, 1e-9)):+.1f}) · "
            f"ROI at that price {roi_p:+.1%} · at BSP {roi_b:+.1%}")


def _moved(r, a, b, lo, hi):
    return r[a] and r[b] and lo <= r[b] / r[a] - 1 < hi


def run_late(hist, codes: str = "HCB") -> str:
    flat = codes == "F"
    rows = collect_late(hist, codes)
    if not rows:
        return "No last-10-minutes data yet - run: bfhistdl --late --from=2016-01-01"
    agg: dict = {}
    for r in rows:
        if r[BSP] <= 50:
            a = agg.setdefault((r[0], _band(r[BSP])), [0, 0.0])
            a[0] += r[WON]
            a[1] += 1 / r[BSP]
    rate = {k: (w / e if e else 1.0) for k, (w, e) in agg.items()}
    out = [f"LATE MONEY TEST · {'FLAT / AW' if flat else 'jumps'} 2016-26 · {len(rows):,} runners · minutes before "
           "the ACTUAL off",
           "Bet placed at the price when the move is seen (2% commission), or at BSP. BSP over 50 ignored.", ""]
    for a_i, b_i, lab in ((P10, P5, "10 → 5 min, back at the 5-min price"),
                          (P10, P2, "10 → 2 min, back at the 2-min price"),
                          (P10, P1, "10 → 1 min, back at the 1-min price  ← the bot rule")):
        out.append(f"MOVE {lab}")
        for lo, hi, name in MOVES:
            out.append(f"  {name:16} " + _late_stats([r for r in rows if _moved(r, a_i, b_i, lo, hi)], rate, b_i))
        out.append("")
    out.append("THE BOT RULE · backed from 10 → 1 min, back at the 1-min price, BY RUNNING STYLE (2024-26):")
    for cut, cl in ((-0.05, "5%+"), (-0.10, "10%+"), (-0.20, "20%+")):
        out.append(f" backed {cl}")
        for st in ("F", "P", "M", "H"):
            g = [r for r in rows if r[1] == st and _moved(r, P10, P1, -9, cut)]
            out.append(f"  {STYLE[st]:14} " + _late_stats(g, rate, P1))
        g = [r for r in rows if r[1] in ("P", "M", "H") and _moved(r, P10, P1, -9, cut)]
        out.append("  NOT front-runner " + _late_stats(g, rate, P1))
    from .courses import group
    trk: dict = {}
    for r in rows:
        if r[-1] not in trk:
            trk[r[-1]] = group(r[-1], "Flat" if flat else "Hurdle")
    out += ["", "THE BOT RULE for HELD-UP horses (backed 10%+ from 10 → 1 min, at the 1-min price) by track type:"]
    for g in ("sharp", "galloping", "stiff"):
        out.append(f"  {g:10} " + _late_stats([r for r in rows if r[1] == "H" and trk[r[-1]] == g
                                               and _moved(r, P10, P1, -9, -0.10)], rate, P1))
    out.append("  NOT stiff  " + _late_stats([r for r in rows if r[1] == "H" and trk[r[-1]] != "stiff"
                                             and _moved(r, P10, P1, -9, -0.10)], rate, P1))
    out += ["", "THE BOT RULE (backed 10%+ from 10 → 1 min, at the 1-min price) by period:"]
    for i, (name, _a, _b) in enumerate(PERIODS):
        g = [r for r in rows if r[0] == i and _moved(r, P10, P1, -9, -0.10)]
        out.append(f"  {name} " + _late_stats(g, rate, P1))
    out += ["", "🐢 HELD-UP horses backed 10%+ from 10 → 1 min, by price cap (1-min price):"]
    held = [r for r in rows if r[1] == "H" and _moved(r, P10, P1, -9, -0.10)]
    for cap, lab in ((999, "all prices"), (31.0, "30/1 or shorter"), (21.0, "20/1 or shorter"),
                     (11.0, "10/1 or shorter")):
        out.append(f"  {lab:16} " + _late_stats([r for r in held if r[P1] and r[P1] <= cap], rate, P1))
    out.append(f"  {'over 30/1 only':16} " + _late_stats([r for r in held if r[P1] and r[P1] > 31.0], rate, P1))
    for i, (name, _a, _b) in enumerate(PERIODS):
        out.append(f"  30/1 or shorter, {name} " + _late_stats([r for r in held if r[0] == i and r[P1] and r[P1] <= 31.0],
                                                             rate, P1))
    return "\n".join(out)


# ------------------------------------------------------------------ 10 minutes before vs BSP
def run_bsp10(hist) -> str:
    """Take the exchange price 10 minutes before the (scheduled) off, or wait for BSP? How often BSP is bigger,
    by how much, and the ROI of backing every runner each way - by price range, period and the horse's move."""
    rows = [r for r in collect(hist) if r[4] and r[5] <= 50]
    if not rows:
        return "No Betfair history matched - run bfhistdl first."

    def block(g):
        n = len(g)
        if n < 50:
            return f"n{n} (too few)"
        better = sum(r[5] > r[4] * 1.02 for r in g) / n
        worse = sum(r[5] < r[4] / 1.02 for r in g) / n
        gm = math.exp(sum(math.log(r[5] / r[4]) for r in g) / n) - 1
        roi10 = sum(((r[4] - 1) * 0.98) if r[6] else -1 for r in g) / n
        roib = sum(((r[5] - 1) * 0.98) if r[6] else -1 for r in g) / n
        return (f"n{n:<7} BSP bigger {better:.0%} · smaller {worse:.0%} · BSP vs 10-min price {gm:+.1%} on average"
                f" · ROI at 10-min {roi10:+.1%} · at BSP {roib:+.1%}")
    out = ["10 MINUTES BEFORE vs BSP · jumps 2016-26 · exchange price 10 min before the scheduled off vs BSP",
           "(2% commission both ways, BSP over 50 ignored; 'bigger' = BSP at least 2% better than the 10-min price)", "",
           "ALL RUNNERS  " + block(rows), "", "BY BSP PRICE:"]
    for lo, hi, lab in ((1, 3, "under 2/1"), (3, 5, "2/1-4/1"), (5, 10, "4/1-9/1"), (10, 21, "9/1-20/1"),
                        (21, 51, "20/1-50/1")):
        out.append(f"  {lab:10} " + block([r for r in rows if lo <= r[5] < hi]))
    out += ["", "BY WHAT THE HORSE DID FROM 60 → 10 MIN (did a steam/drift keep going after 10 min?):"]
    for lo, hi, name in MOVES:
        out.append(f"  {name:16} " + block([r for r in rows if r[3] is not None and lo <= r[3] < hi]))
    out += ["", "BY PERIOD:"]
    for i, (name, _a, _b) in enumerate(PERIODS):
        out.append(f"  {name} " + block([r for r in rows if r[0] == i]))
    out += ["", "BY RUNNING STYLE (2024-26):"]
    for st in ("F", "P", "M", "H"):
        out.append(f"  {STYLE[st]:13} " + block([r for r in rows if r[1] == st]))
    return "\n".join(out)


# ------------------------------------------------------------------ quick proxy: 10 min -> BSP (slight look-ahead)
def run_proxy(hist) -> str:
    """Harry's quick version of the bot rule: treat BSP as 'the price at the off', pick horses whose BSP is
    shorter than their 10-minute price, back them at BSP. It peeks at the final seconds (BSP is only known at the
    off), so treat it as an upper bound; the true 1-minute test (bfhistdl --late) will be a bit lower."""
    rows = [r for r in collect(hist) if r[4] and r[5] <= 50]
    if not rows:
        return "No Betfair history matched - run bfhistdl first."
    agg: dict = {}
    for r in rows:
        a = agg.setdefault((r[0], _band(r[5])), [0, 0.0])
        a[0] += r[6]
        a[1] += 1 / r[5]
    rate = {k: (w / e if e else 1.0) for k, (w, e) in agg.items()}
    mv = [(r, r[5] / r[4] - 1) for r in rows]
    out = ["10 MIN → BSP PROXY · jumps 2016-26 · backed = BSP shorter than the price 10 min before the scheduled off,",
           "bet at BSP (2% commission). ⚠️ Uses BSP to see the move, so it peeks at the last seconds: an upper bound.",
           ""]
    for lo, hi, name in MOVES:
        out.append(f"  {name:16} " + _stats([r for r, m in mv if lo <= m < hi], rate))
    for cut, cl in ((-0.05, "5%+"), (-0.10, "10%+"), (-0.20, "20%+")):
        out += ["", f"BACKED {cl} (10 min → BSP) BY RUNNING STYLE (2024-26):"]
        for st in ("F", "P", "M", "H"):
            out.append(f"  {STYLE[st]:14} " + _stats([r for r, m in mv if r[1] == st and m <= cut], rate))
        out.append("  NOT front-runner " + _stats([r for r, m in mv if r[1] in ("P", "M", "H") and m <= cut], rate))
    out += ["", "BACKED 10%+ (10 min → BSP) by period:"]
    for i, (name, _a, _b) in enumerate(PERIODS):
        out.append(f"  {name} " + _stats([r for r, m in mv if r[0] == i and m <= -0.10], rate))
    return "\n".join(out)


# ------------------------------------------------------------------ track types + laying front-runners
def _lay(rows) -> str:
    """Lay every horse in rows at BSP for £1 stake: +£0.98 if it loses (2% commission), -(BSP-1) if it wins."""
    rows = [r for r in rows if r[5] <= 50]
    n = len(rows)
    if n < 50:
        return f"n{n} (too few)"
    pl = sum(-(r[5] - 1) if r[6] else 0.98 for r in rows)
    liab = sum(r[5] - 1 for r in rows)
    return f"n{n:<6} LAY profit per £1 stake {pl / n:+.1%} · per £1 of liability {pl / liab:+.1%}"


def run_tracks(hist) -> str:
    from .courses import group

    rows = [r for r in collect(hist) if r[5] <= 50]
    if not rows:
        return "No Betfair history matched - run bfhistdl first."
    agg: dict = {}
    for r in rows:
        a = agg.setdefault((r[0], _band(r[5])), [0, 0.0])
        a[0] += r[6]
        a[1] += 1 / r[5]
    rate = {k: (w / e if e else 1.0) for k, (w, e) in agg.items()}
    trk = {}
    for r in rows:
        if r[7] not in trk:
            trk[r[7]] = group(r[7], "Hurdle")
    styled = [r for r in rows if r[1] in STYLE and r[1]]
    out = ["TRACKS × RUNNING STYLE · jumps 2024-26 (styles come from race comments) · at BSP, 2% commission",
           "Track type from the course table: sharp (tight, front-runner friendly) / galloping / stiff (uphill, "
           "stamina - hold-up friendly).", ""]
    for g in ("sharp", "galloping", "stiff"):
        out.append(f"{g.upper()} TRACKS")
        for st in ("F", "P", "M", "H"):
            out.append(f"  {STYLE[st]:13} " + _stats([r for r in styled if trk[r[7]] == g and r[1] == st], rate))
    out += ["", "HELD UP + BACKED 10%+ (10 min → BSP, the upper-bound proxy) by track type:"]
    for g in ("sharp", "galloping", "stiff"):
        out.append(f"  {g:10} " + _stats([r for r in styled if trk[r[7]] == g and r[1] == "H"
                                         and r[5] / r[4] - 1 <= -0.10], rate))
    out += ["", "HELD UP + BACKED 15%+ from 60 → 10 min (no peeking - bettable at 10 min / BSP) by track type:"]
    for g in ("sharp", "galloping", "stiff"):
        out.append(f"  {g:10} " + _stats([r for r in styled if trk[r[7]] == g and r[1] == "H"
                                         and r[3] is not None and r[3] <= -0.15], rate))
    # measured pace bias per course (same data as above, so a description, not a test)
    out += ["", "COURSES BY MEASURED PACE BIAS (front-runner+prominent vs held up, wins vs same price; 150+ each):"]
    bias = []
    by_c: dict = {}
    for r in styled:
        k = "FP" if r[1] in ("F", "P") else "H" if r[1] == "H" else None
        if k:
            a = by_c.setdefault((r[7], k), [0, 0.0, 0])
            a[0] += r[6]
            a[1] += rate.get((r[0], _band(r[5])), 1.0) / r[5]
            a[2] += 1
    for c in {k[0] for k in by_c}:
        fp, h = by_c.get((c, "FP")), by_c.get((c, "H"))
        if fp and h and fp[2] >= 150 and h[2] >= 150:
            bias.append((fp[0] / fp[1] - h[0] / h[1], c, fp[0] / fp[1], h[0] / h[1], fp[2], h[2]))
    bias.sort(reverse=True)
    for lab, part in (("front-runner tracks", bias[:8]), ("hold-up tracks", bias[::-1][:8])):
        out.append(f"  {lab}:")
        for d, c, a_fp, a_h, n1, n2 in part:
            out.append(f"    {c:16} {trk.get(c, '?'):9} up front {a_fp:.2f} (n{n1}) · held up {a_h:.2f} (n{n2})")
    # lay test (Harry's theory: front-runner money is back-to-lay trading money, not win money)
    out += ["", "LAY AT BSP (Harry's theory: money for front-runners is traders backing to lay in-running):"]
    for lab, g in (("every front-runner", [r for r in styled if r[1] == "F"]),
                   ("every prominent", [r for r in styled if r[1] == "P"]),
                   ("front-runner + prominent backed 15%+ 60→10 min",
                    [r for r in styled if r[1] in ("F", "P") and r[3] is not None and r[3] <= -0.15]),
                   ("front-runner on SHARP tracks", [r for r in styled if r[1] == "F" and trk[r[7]] == "sharp"]),
                   ("front-runner on STIFF tracks", [r for r in styled if r[1] == "F" and trk[r[7]] == "stiff"]),
                   ("prominent on STIFF tracks", [r for r in styled if r[1] == "P" and trk[r[7]] == "stiff"])):
        out.append(f"  {lab:48} " + _lay(g))
    return "\n".join(out)


# ------------------------------------------------------------------ pace of the race
def _pace(db) -> dict:
    """race_id -> (front-runners, prominent, runners with a known style), from every runner's usual style."""
    return {rid: (f or 0, p or 0, n) for rid, f, p, n in db.execute(
        "SELECT race_id, SUM(style = 'F'), SUM(style = 'P'), COUNT(*) FROM pstyle GROUP BY race_id")}


def _setup(pc) -> str | None:
    if not pc or pc[2] < 5:
        return None
    f = pc[0]
    return "no front-runner" if f == 0 else "1 front-runner" if f == 1 else "2 front-runners" if f == 2 else \
        "3+ front-runners (strong pace)"


SETUPS = ("no front-runner", "1 front-runner", "2 front-runners", "3+ front-runners (strong pace)")


def run_pace(hist, codes: str = "HCB") -> str:
    """Pace of the race (how many habitual front-runners line up, known before the off) × running style,
    and whether money for hold-up horses means more when a strong pace is likely. codes="F": Flat/AW."""
    from .courses import group

    flat = codes == "F"
    rows = [r for r in collect(hist, codes) if r[5] <= 50]
    if not rows:
        return "No Betfair history matched - run bfhistdl first."
    agg: dict = {}
    for r in rows:
        a = agg.setdefault((r[0], _band(r[5])), [0, 0.0])
        a[0] += r[6]
        a[1] += 1 / r[5]
    rate = {k: (w / e if e else 1.0) for k, (w, e) in agg.items()}
    pace = _pace(hist.db)
    su = {r[8]: _setup(pace.get(r[8])) for r in rows}
    trk: dict = {}
    for r in rows:
        if r[7] not in trk:
            trk[r[7]] = group(r[7], "Flat" if flat else "Hurdle")
    styled = [r for r in rows if r[1] and su.get(r[8])]
    out = [f"PACE OF THE RACE × RUNNING STYLE · {'FLAT / ALL-WEATHER' if flat else 'jumps'} 2024-26 · pace = how many "
           "habitual front-runners line up",
           "  (front-runner + '1 front-runner' = it is the LONE front-runner: the classic Flat angle)",
           "(known before the off from each runner's previous races) · at BSP, 2% commission", ""]
    for st in ("F", "P", "H"):
        out.append(f"{STYLE[st].upper()} by pace setup:")
        for s_ in SETUPS:
            out.append(f"  {s_:31} " + _stats([r for r in styled if r[1] == st and su[r[8]] == s_], rate))
    out += ["", "HELD UP + BACKED 15%+ from 60 → 10 min (bettable) by pace setup:"]
    for s_ in SETUPS:
        out.append(f"  {s_:31} " + _stats([r for r in styled if r[1] == "H" and su[r[8]] == s_
                                          and r[3] is not None and r[3] <= -0.15], rate))
    out += ["", "HELD UP + BACKED 10%+ (10 min → BSP, upper-bound proxy) by pace setup:"]
    for s_ in SETUPS:
        out.append(f"  {s_:31} " + _stats([r for r in styled if r[1] == "H" and su[r[8]] == s_
                                          and r[5] / r[4] - 1 <= -0.10], rate))
    strong = ("2 front-runners", "3+ front-runners (strong pace)")
    out += ["", "COMBINED: held up · 2+ front-runners in the race · not a stiff track:"]
    out.append("  all of them               " + _stats([r for r in styled if r[1] == "H" and su[r[8]] in strong
                                                       and trk[r[7]] != "stiff"], rate))
    out.append("  backed 15%+ 60 → 10 min   " + _stats([r for r in styled if r[1] == "H" and su[r[8]] in strong
                                                       and trk[r[7]] != "stiff" and r[3] is not None
                                                       and r[3] <= -0.15], rate))
    out.append("  backed 10%+ 10 min → BSP  " + _stats([r for r in styled if r[1] == "H" and su[r[8]] in strong
                                                       and trk[r[7]] != "stiff" and r[5] / r[4] - 1 <= -0.10], rate))
    if flat:
        out += ["", "FLAT EXTRAS · the lone front-runner and hot pace by track type:"]
        for g in ("sharp", "galloping", "stiff"):
            out.append(f"  lone front-runner, {g:9} " + _stats([r for r in styled if r[1] == "F" and trk[r[7]] == g
                                                               and su[r[8]] == "1 front-runner"], rate))
        for g in ("sharp", "galloping", "stiff"):
            out.append(f"  held up, hot pace, {g:9} " + _stats([r for r in styled if r[1] == "H" and trk[r[7]] == g
                                                               and su[r[8]] in strong], rate))
        out.append("  lone front-runner BACKED 10%+ (10 min → BSP) " + _stats(
            [r for r in styled if r[1] == "F" and su[r[8]] == "1 front-runner" and r[4] and r[5] / r[4] - 1 <= -0.10],
            rate))
    return "\n".join(out)


# ------------------------------------------------------------------ Harry's one clean test
def _bsp_line(rows, rate) -> str:
    """ROI at BSP only (the bet you can place), wins vs horses at the same BSP, z."""
    rows = [r for r in rows if r[5] <= 50]
    n = len(rows)
    if n < 25:
        return f"n{n} (too few)"
    w = sum(r[6] for r in rows)
    adj = sum(rate.get((r[0], _band(r[5])), 1.0) / r[5] for r in rows)
    var = sum(rate.get((r[0], _band(r[5])), 1.0) / r[5] * (1 - 1 / r[5]) for r in rows)
    roi = sum(((r[5] - 1) * 0.98) if r[6] else -1 for r in rows) / n
    return f"n{n:<5} won {w:<4} ROI at BSP {roi:+6.1%} · vs same price {w / adj:.2f} (z{(w - adj) / math.sqrt(max(var, 1e-9)):+.1f})"


def run_holdup(hist, codes: str = "HCB") -> str:
    """Held-up horses backed from 10 min before the off to BSP, bet at BSP - then by track, then by pace.
    codes="F" runs it on the Flat / all-weather instead of jumps."""
    from .courses import _clean, group

    flat = codes == "F"
    rows = [r for r in collect(hist, codes) if r[5] <= 50 and r[4]]
    rows = [r[:7] + (_clean(r[7]),) + r[8:] for r in rows]  # "Wexford (IRE)" and "Wexford" are one course
    if not rows:
        return "No Betfair history matched - run bfhistdl first."
    agg: dict = {}
    for r in rows:
        a = agg.setdefault((r[0], _band(r[5])), [0, 0.0])
        a[0] += r[6]
        a[1] += 1 / r[5]
    rate = {k: (w / e if e else 1.0) for k, (w, e) in agg.items()}
    pace = _pace(hist.db)
    trk: dict = {}
    for r in rows:
        if r[7] not in trk:
            trk[r[7]] = group(r[7], "Flat" if flat else "Hurdle")
    held = [r for r in rows if r[1] == "H"]

    def backed(r, cut):
        return r[5] / r[4] - 1 <= -cut

    out = [f"HOLD-UP MONEY · {'FLAT / ALL-WEATHER' if flat else 'JUMPS'} · held-up horses BACKED from 10 min before "
           "the off to BSP, bet at BSP (2% commission)",
           "2024-26 (running styles start in 2024). Uses BSP to see the move = slightly optimistic; the 1-minute",
           "version (tomorrow, bfhistdl --late) is the bettable one.", "",
           "1) ALL HELD-UP HORSES"]
    out.append(f"  not backed / any       " + _bsp_line(held, rate))
    for cut in (0.05, 0.10, 0.20, 0.30):
        out.append(f"  backed {cut:.0%}+            " + _bsp_line([r for r in held if backed(r, cut)], rate))
    out.append("  backed 10%+ by year:")
    for y in ("2024", "2025", "2026"):
        out.append(f"    {y}                 " + _bsp_line([r for r in held if backed(r, .10) and r[9][:4] == y], rate))
    out += ["", "2) BACKED 10%+ BY TRACK TYPE"]
    for g in ("sharp", "galloping", "stiff"):
        out.append(f"  {g:22} " + _bsp_line([r for r in held if backed(r, .10) and trk[r[7]] == g], rate))
    out.append(f"  {'NOT stiff':22} " + _bsp_line([r for r in held if backed(r, .10) and trk[r[7]] != "stiff"], rate))
    out.append("  by course (25+ bets), best first:")
    by_c: dict = {}
    for r in held:
        if backed(r, .10):
            by_c.setdefault(r[7], []).append(r)
    lines = []
    for c, g in by_c.items():
        if len(g) >= 25:
            roi = sum(((r[5] - 1) * 0.98) if r[6] else -1 for r in g) / len(g)
            lines.append((roi, f"    {c:16} {trk[c]:9} " + _bsp_line(g, rate)))
    out += [x for _, x in sorted(lines, reverse=True)]
    out += ["", "3) BACKED 10%+ BY PACE (habitual front-runners lining up)"]
    for s_ in SETUPS:
        out.append(f"  {s_:31} " + _bsp_line([r for r in held if backed(r, .10)
                                               and _setup(pace.get(r[8])) == s_], rate))
    out += ["", "5) BACKED 10%+ BY RACE (where does the hold-up money mean most?)"]
    if not flat:
        for c, lab in (("H", "hurdles"), ("C", "chases"), ("B", "bumpers")):
            out.append(f"  {lab:22} " + _bsp_line([r for r in held if backed(r, .10) and r[10] == c], rate))
    out.append(f"  {'handicaps':22} " + _bsp_line([r for r in held if backed(r, .10) and r[11]], rate))
    out.append(f"  {'non-handicaps':22} " + _bsp_line([r for r in held if backed(r, .10) and not r[11]], rate))
    for lo, hi in ((2, 7), (8, 11), (12, 15), (16, 99)):
        out.append(f"  {f'{lo}-{hi} runners' if hi < 99 else '16+ runners':22} "
                   + _bsp_line([r for r in held if backed(r, .10) and lo <= r[12] <= hi], rate))
    for lo, hi, lab in ((1, 3, "BSP under 2/1"), (3, 5, "BSP 2/1-4/1"), (5, 10, "BSP 4/1-9/1"), (10, 21, "BSP 9/1-20/1"),
                        (21, 51, "BSP 20/1-50/1")):
        out.append(f"  {lab:22} " + _bsp_line([r for r in held if backed(r, .10) and lo <= r[5] < hi], rate))
    for lab in ("Class 1", "Class 2", "Class 3", "Class 4", "Class 5"):
        out.append(f"  {lab:22} " + _bsp_line([r for r in held if backed(r, .10) and r[13].startswith(lab)], rate))
    out.append(f"  {'Ireland (no class)':22} " + _bsp_line([r for r in held if backed(r, .10) and not r[13]], rate))
    hot = ("2 front-runners", "3+ front-runners (strong pace)")
    out += ["", "4) PUT TOGETHER (backed 10%+)"]
    for lab, f in (("hot pace (2+ front-runners)", lambda r: _setup(pace.get(r[8])) in hot),
                   ("hot pace + not stiff", lambda r: _setup(pace.get(r[8])) in hot and trk[r[7]] != "stiff"),
                   ("hot pace + galloping", lambda r: _setup(pace.get(r[8])) in hot and trk[r[7]] == "galloping"),
                   ("hot pace + sharp", lambda r: _setup(pace.get(r[8])) in hot and trk[r[7]] == "sharp")):
        out.append(f"  {lab:31} " + _bsp_line([r for r in held if backed(r, .10) and f(r)], rate))
    return "\n".join(out)


# ------------------------------------------------------------------ morning favourites that drift
DRIFTS = ((-9.0, -0.10, "shortened 10%+"), (-0.10, -0.03, "shortened 3-10%"), (-0.03, 0.03, "about the same"),
          (0.03, 0.10, "drifted 3-10%"), (0.10, 0.20, "drifted 10-20%"), (0.20, 0.40, "drifted 20-40%"),
          (0.40, 99.0, "drifted 40%+"))
FAV_BANDS = ((1.0, 1.5, "odds-on 1/2 or shorter"), (1.5, 2.0, "4/6-evens"), (2.0, 2.6, "evens-6/4"),
             (2.6, 3.6, "6/4-5/2"), (3.6, 99.0, "5/2+"))


def collect_favs(hist, codes: str = "HCB") -> list[tuple]:
    """The 10am Betfair favourite of every race (the morning market = our 'opening show'):
    (period, p10am, p10, bsp, won, still fav at 10 min, code, hcap, rate-key band)."""
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    race_of = {}
    have = {r[1] for r in db.execute("PRAGMA table_info(races2)")}  # older indexes lack some columns
    pick = ", ".join(f"ra.{c}" if c in have else f"'' AS {c}" for c in ("cls", "region", "grade"))
    q = db.execute(f"SELECT ra.date, ra.course, ra.type, r.horse, ra.hcap, {pick} FROM runs r JOIN races2 ra"
                   " USING(race_id) WHERE ra.date >= '2016-01-01'")
    for day, course, typ, horse, hcap, cls, region, grade in q:
        if region and region not in ("GB", "IRE"):
            continue
        race_of[(day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or ""))] = (
            code(str(typ or "")), int(hcap or 0), _cls_group(cls, region), grade or "")
    mk: dict = {}
    for mid, day, venue, name, p10am, a10am, p10, a10, bsp, won in db.execute(
            "SELECT market_id, day, venue, name, p10am, a10am, p10, a10, bsp, won FROM bfhist"):
        mk.setdefault(mid, []).append((day, venue, name, _num(p10am), _num(a10am), _num(p10), _num(a10), _num(bsp),
                                       int(won or 0)))
    out = []
    for runners in mk.values():
        am = [r for r in runners if r[3] and r[3] > 1 and r[4] is not None and r[4] <= 60]
        if len(am) < 4 or sum(r[8] for r in runners) != 1:
            continue
        fav = min(am, key=lambda r: r[3])
        if sum(r[3] == fav[3] for r in am) > 1:  # joint favourites: skip
            continue
        day, venue, name, p10am, _a, p10, a10, bsp, won = fav
        if not (p10 and p10 > 1 and a10 is not None and a10 <= 10 and bsp and bsp > 1):
            continue
        info = race_of.get((day, _bfnorm(venue), _bfnorm(name)))
        if not info or info[0] not in codes:
            continue
        per = next((i for i, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
        if per is None:
            continue
        at10 = [r[5] for r in runners if r[5] and r[5] > 1 and r[6] is not None and r[6] <= 10]
        still = p10 <= min(at10) if at10 else True
        out.append((per, p10am, p10, bsp, won, still, info[0], info[1], info[2], info[3]))
    return out


def _cls_group(cls, region) -> str:
    if region == "IRE":
        return "Ireland"
    c = str(cls or "")
    return {"1": "Class 1", "2": "Class 2", "3": "Class 3", "4": "Class 4"}.get(c.replace("Class", "").strip()[:1],
                                                                            "Class 5-7" if c else "class ?")


def run_favdrift(hist, codes: str = "HCB") -> str:
    rows = collect_favs(hist, codes)
    if not rows:
        return "No Betfair history matched - run bfhistdl first."
    # same-price expectation: how often favourites at each BSP band win, per period
    agg: dict = {}
    for r in rows:
        k = (r[0], _band(r[3]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r[4]
        a[1] += 1 / r[3]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 50:
            return f"n{n} (too few)"
        w = sum(r[4] for r in g)
        e = sum(1 / r[3] for r in g)
        adj = sum(rate.get((r[0], _band(r[3])), 1.0) / r[3] for r in g)
        r10 = sum(((r[2] - 1) * 0.98) if r[4] else -1 for r in g) / n
        rb = sum(((r[3] - 1) * 0.98) if r[4] else -1 for r in g) / n
        z = (w - adj) / math.sqrt(max(sum(rate.get((r[0], _band(r[3])), 1.0) / r[3] * (1 - 1 / r[3]) for r in g), 1e-9))
        return (f"n{n:<6} won {w / n:.0%} · A/E vs BSP {w / e:.2f} · vs other favs at same BSP {w / adj:.2f} (z{z:+.1f})"
                f" · ROI at 10-min {r10:+.1%} · at BSP {rb:+.1%}")

    def mv(r):
        return r[2] / r[1] - 1
    lab = "FLAT/AW" if codes == "F" else "JUMPS"
    out = [f"MORNING FAVOURITES THAT DRIFT · {lab} 2016-26 · favourite = shortest Betfair price at 10am",
           "Move = 10am price → 10 min before the off. ROI backing at the 10-min price and at BSP (2% commission).",
           "'vs other favs at same BSP' = beats other favourites at the same final price (>1 = edge)", "",
           "ALL MORNING FAVOURITES  " + block(rows), "", "BY MOVE 10am → 10 min:"]
    for lo, hi, name in DRIFTS:
        out.append(f"  {name:16} " + block([r for r in rows if lo <= mv(r) < hi]))
    out += ["", "BY MORNING PRICE × DRIFTED 10%+ (vs not):"]
    for lo, hi, name in FAV_BANDS:
        g = [r for r in rows if lo <= r[1] < hi]
        out.append(f"  {name}")
        out.append(f"    drifted 10%+   " + block([r for r in g if mv(r) >= 0.10]))
        out.append(f"    not drifted    " + block([r for r in g if mv(r) < 0.10]))
    out += ["", "DRIFTED 10%+: still favourite at 10 min, or lost it?"]
    d = [r for r in rows if mv(r) >= 0.10]
    out.append("  still favourite  " + block([r for r in d if r[5]]))
    out.append("  lost favouritism " + block([r for r in d if not r[5]]))
    out += ["", "DRIFTED 10%+ BY PERIOD (does it hold every era?):"]
    for i, (name, _a, _b) in enumerate(PERIODS):
        out.append(f"  {name}  " + block([r for r in d if r[0] == i]))
    out += ["", "DRIFTED 10%+ BY RACE:"]
    kinds = (("hurdles", "H"), ("chases", "C"), ("bumpers", "B")) if codes != "F" else (("flat/AW", "F"),)
    for name, c in kinds:
        out.append(f"  {name:9} " + block([r for r in d if r[6] == c]))
    out.append("  handicap  " + block([r for r in d if r[7]]))
    out.append("  non-hcap  " + block([r for r in d if not r[7]]))
    out += ["", "BY CLASS - every morning favourite / drifted 10%+ / not drifted:"]
    for c in ("Class 1", "Class 2", "Class 3", "Class 4", "Class 5-7", "Ireland"):
        g = [r for r in rows if r[8] == c]
        if not g:
            continue
        out.append(f"  {c}")
        out.append("    all            " + block(g))
        out.append("    drifted 10%+   " + block([r for r in g if mv(r) >= 0.10]))
        out.append("    not drifted    " + block([r for r in g if mv(r) < 0.10]))
        for hc, lab in ((1, "hcap, drifted"), (0, "non-hcap, drifted")):
            out.append(f"    {lab:14} " + block([r for r in g if mv(r) >= 0.10 and r[7] == hc]))
    out += ["", "BY GRADE (GB + Ireland pattern races) - all / drifted 10%+ / not drifted / drifted 20%+:"]
    if not any(r[9] for r in rows):
        out.append("  no grades in the index yet - it fills in at the next nightly rebuild (or run factorindex)")
    for gr in ("Grade 1", "Grade 2", "Grade 3", "Listed"):
        g = [r for r in rows if r[9] == gr]
        if not g:
            continue
        out.append(f"  {gr}")
        out.append("    all            " + block(g))
        out.append("    drifted 10%+   " + block([r for r in g if mv(r) >= 0.10]))
        out.append("    not drifted    " + block([r for r in g if mv(r) < 0.10]))
        out.append("    drifted 20%+   " + block([r for r in g if mv(r) >= 0.20]))
        for i, (name, _a, _b) in enumerate(PERIODS):
            out.append(f"    drifted 10%+ {name} " + block([r for r in g if mv(r) >= 0.10 and r[0] == i]))
    return "\n".join(out)


# ------------------------------------------------------------------ plot jobs
def collect_plot(hist, codes: str = "HCB") -> list[tuple]:
    """Every GB/IRE handicap runner from 2016 with the classic 'plot' markers, built from the horse's own earlier
    runs only, plus the Betfair move 10am -> 10 min (known 10 min before the off, so a bot could bet it):
    (period, hcap debut, poor of last 3, layoff 90d+, first-time headgear, mark drop lbs over last 3, move,
     p10, bsp, won, code)."""
    from datetime import date as _date

    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    bf = {}
    for day, venue, name, p10am, a10am, p10, a10, bsp, won in db.execute(
            "SELECT day, venue, name, p10am, a10am, p10, a10, bsp, won FROM bfhist"):
        p10, bsp, e = _num(p10), _num(bsp), _num(p10am)
        if not bsp or bsp <= 1 or not p10 or p10 <= 1 or not (_num(a10) is not None and a10 <= 10):
            continue
        e = e if e and e > 1 and _num(a10am) is not None and a10am <= 60 else None
        bf[(day, _bfnorm(venue), _bfnorm(name))] = (e, p10, bsp, int(won or 0))
    have = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
    hg = "r.headgear" if "headgear" in have else "''"
    q = db.execute(f"SELECT r.horse_id, r.horse, ra.date, ra.course, ra.type, ra.hcap, r.pos, r.nf, r.ovr, {hg},"
                   " r.rating, ra.region FROM runs r JOIN races2 ra USING(race_id) ORDER BY r.horse_id, ra.date")
    out, cur, st = [], None, {}
    for hid, horse, day, course, typ, hcap, pos, nf, ovr, gear, rating, region in q:
        if hid != cur:
            cur, st = hid, {"n": 0, "nh": 0, "last": [], "prev": None, "gear": False, "marks": []}
        c = code(str(typ or ""))
        if (hcap and day >= "2016-01-01" and c in codes and region in ("GB", "IRE")):
            hit = bf.get((day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or "")))
            per = next((i for i, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
            if hit and per is not None:
                e, p10, bsp, won = hit
                last3 = st["last"][-3:]
                poor = sum(1 for p_, nf_, o_ in last3 if nf_ or (p_ is None or p_ >= 4) and (o_ is None or o_ >= 15))
                try:
                    gap = (_date.fromisoformat(day[:10]) - _date.fromisoformat(st["prev"][:10])).days if st["prev"] else 0
                except ValueError:
                    gap = 0
                first_gear = bool(str(gear or "").strip()) and not st["gear"]
                marks = [m for m in st["marks"][-3:] if m]
                drop = (max(marks) - rating) if marks and rating else 0
                out.append((per, st["n"] >= 3 and st["nh"] == 0, poor, gap >= 90, first_gear, drop,
                            (p10 / e - 1) if e else None, p10, bsp, won, c))
        st["n"] += 1
        st["nh"] += int(bool(hcap))
        st["last"].append((pos, nf, ovr))
        st["prev"] = day
        st["gear"] = st["gear"] or bool(str(gear or "").strip())
        st["marks"].append(rating)
    return out


def run_plot(hist, codes: str = "HCB") -> str:
    rows = [r for r in collect_plot(hist, codes) if r[8] <= 50]
    if not rows:
        return "No Betfair history matched to handicap runs - run bfhistdl first."
    agg: dict = {}
    for r in rows:
        k = (r[0], _band(r[8]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r[9]
        a[1] += 1 / r[8]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 40:
            return f"n{n} (too few)"
        w = sum(r[9] for r in g)
        adj = sum(rate.get((r[0], _band(r[8])), 1.0) / r[8] for r in g)
        r10 = sum(((r[7] - 1) * 0.98) if r[9] else -1 for r in g) / n
        rb = sum(((r[8] - 1) * 0.98) if r[9] else -1 for r in g) / n
        z = (w - adj) / math.sqrt(max(sum(rate.get((r[0], _band(r[8])), 1.0) / r[8] * (1 - 1 / r[8]) for r in g), 1e-9))
        return (f"n{n:<6} won {w:<4} vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at 10-min {r10:+.1%}"
                f" · at BSP {rb:+.1%}")
    moves = ((-9.0, -0.30, "steamed 30%+"), (-0.30, -0.15, "steamed 15-30%"), (-0.15, -0.05, "backed 5-15%"),
             (-0.05, 0.05, "steady"), (0.05, 99.0, "drifted"))

    def by_move(g, pad="    "):
        res = []
        for lo, hi, lab in moves:
            res.append(f"{pad}{lab:15} " + block([r for r in g if r[6] is not None and lo <= r[6] < hi]))
        return res
    debut = [r for r in rows if r[1]]
    poor = [r for r in debut if r[2] >= 2]
    lab = "FLAT/AW" if codes == "F" else "JUMPS"
    out = [f"PLOT JOBS · {lab} HANDICAPS 2016-26 · markers from the horse's EARLIER runs only · move = Betfair 10am → "
           "10 min before the off", "ROI at the 10-min price (a bot could take it) and at BSP, 2% commission, BSP>50 "
           "ignored. 'vs same price' >1 = wins more than its price says", "",
           "EVERY HANDICAP RUNNER  " + block(rows), "  by market move:"] + by_move(rows) + [
           "", "HANDICAP DEBUT (3+ runs, first handicap)  " + block(debut)]
    for k, lab2 in ((3, "all 3 qualifiers poor (unplaced, 15L+)"), (2, "2 of 3 poor"), (0, "0-1 poor")):
        g = [r for r in debut if (r[2] == 3 if k == 3 else r[2] == 2 if k == 2 else r[2] <= 1)]
        out.append(f"  {lab2:38} " + block(g))
    out += ["  hcap debut, 2+ qualifiers poor, by market move:"] + by_move(poor)
    out += ["", "EXTRA MARKERS on a handicap debut with 2+ poor qualifiers:"]
    for lab2, f in (("first-time headgear", lambda r: r[4]), ("90+ days off", lambda r: r[3]),
                    ("headgear or 90+ days", lambda r: r[3] or r[4])):
        g = [r for r in poor if f(r)]
        out.append(f"  {lab2:22} " + block(g))
        out.append(f"    + steamed 15%+    " + block([r for r in g if r[6] is not None and r[6] < -0.15]))
    out += ["", "NOT A DEBUT - mark dropped 7+ lbs over the last 3 runs:"]
    dropped = [r for r in rows if not r[1] and r[5] >= 7]
    out.append("  all              " + block(dropped))
    out += by_move(dropped, "  ")
    out.append("  + first-time headgear, steamed 15%+ " + block([r for r in dropped if r[4] and r[6] is not None
                                                                   and r[6] < -0.15]))
    out += ["", "THE CLASSIC PLOT (hcap debut, 2+ poor qualifiers, steamed 15%+) BY PERIOD:"]
    plot = [r for r in poor if r[6] is not None and r[6] < -0.15]
    for i, (name, _a, _b) in enumerate(PERIODS):
        out.append(f"  {name}  " + block([r for r in plot if r[0] == i]))
    if codes != "F":
        out.append("  by race: hurdles " + block([r for r in plot if r[10] == "H"]))
        out.append("           chases  " + block([r for r in plot if r[10] == "C"]))
    return "\n".join(out)


# ------------------------------------------------------------------ around the 10-minute mark
def collect_ten(hist, codes: str = "HCB") -> list[tuple]:
    """Every runner in a GB/IRE race with Betfair prices at 60, 30 and 10 min before the off and BSP:
    (period, p60, p30, p10, bsp, won, rank60, rank10, field, hcap)."""
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    race_of = {}
    for day, course, typ, horse, hcap in db.execute(
            "SELECT ra.date, ra.course, ra.type, r.horse, ra.hcap FROM runs r JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= '2016-01-01'"):
        race_of[(day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or ""))] = (code(str(typ or "")), int(hcap or 0))
    mk: dict = {}
    for mid, day, venue, name, p60, a60, p30, a30, p10, a10, bsp, won in db.execute(
            "SELECT market_id, day, venue, name, p60, a60, p30, a30, p10, a10, bsp, won FROM bfhist"):
        mk.setdefault(mid, []).append((day, venue, name, _num(p60), _num(a60), _num(p30), _num(a30), _num(p10),
                                       _num(a10), _num(bsp), int(won or 0)))
    out = []
    for runners in mk.values():
        if sum(r[10] for r in runners) != 1:
            continue
        ok = [r for r in runners if r[3] and r[3] > 1 and r[4] is not None and r[4] <= 30 and r[5] and r[5] > 1
              and r[6] is not None and r[6] <= 15 and r[7] and r[7] > 1 and r[8] is not None and r[8] <= 10
              and r[9] and r[9] > 1]
        if len(ok) < 4:
            continue
        info = race_of.get((ok[0][0], _bfnorm(ok[0][1]), _bfnorm(ok[0][2])))
        if not info or info[0] not in codes:
            continue
        per = next((k for k, (_l, a, b) in enumerate(PERIODS) if a <= ok[0][0] <= b), None)
        if per is None:
            continue
        r60 = {id(r): k for k, r in enumerate(sorted(ok, key=lambda r: r[3]), 1)}
        r10 = {id(r): k for k, r in enumerate(sorted(ok, key=lambda r: r[7]), 1)}
        for r in ok:
            out.append((per, r[3], r[5], r[7], r[9], r[10], r60[id(r)], r10[id(r)], len(ok), info[1]))
    return out


def run_tenmin(hist, codes: str = "HCB") -> str:
    rows = [r for r in collect_ten(hist, codes) if r[4] <= 50]
    if not rows:
        return "No Betfair history matched - run bfhistdl first."
    agg: dict = {}
    for r in rows:
        k = (r[0], _band(r[4]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r[5]
        a[1] += 1 / r[4]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 100:
            return f"n{n} (too few)"
        w = sum(r[5] for r in g)
        adj = sum(rate.get((r[0], _band(r[4])), 1.0) / r[4] for r in g)
        r10 = sum(((r[3] - 1) * 0.98) if r[5] else -1 for r in g) / n
        rb = sum(((r[4] - 1) * 0.98) if r[5] else -1 for r in g) / n
        z = (w - adj) / math.sqrt(max(sum(rate.get((r[0], _band(r[4])), 1.0) / r[4] * (1 - 1 / r[4]) for r in g), 1e-9))
        better = sum(r[4] > r[3] for r in g) / n
        return (f"n{n:<7} vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at 10-min {r10:+.1%} · at BSP {rb:+.1%}"
                f" · BSP bigger than 10-min {better:.0%}")

    def mv(a, b):
        return b / a - 1
    lab = "FLAT/AW" if codes == "F" else "JUMPS"
    out = [f"AROUND THE 10-MINUTE MARK · {lab} 2016-26 · Betfair prices 60, 30, 10 min before the off + BSP",
           "'vs same price' >1 = wins more than its final price says · ROI at the 10-min price and at BSP (2% comm)",
           "", "EVERY RUNNER  " + block(rows), "", "1) MOMENTUM - 60→30 min then 30→10 min (5% = a move):"]
    def step(a, b):
        m = mv(a, b)
        return "B" if m <= -0.05 else "D" if m >= 0.05 else "-"
    pats = (("BB", "backed, backed (steady money)"), ("B-", "backed, then still"), ("BD", "backed, then drifted back"),
            ("-B", "still, then backed late"), ("--", "no move"), ("-D", "still, then drifted"),
            ("DB", "drifted, then backed"), ("D-", "drifted, then still"), ("DD", "drifted, drifted"))
    for code_, name in pats:
        g = [r for r in rows if step(r[1], r[2]) + step(r[2], r[3]) == code_]
        out.append(f"  {name:30} " + block(g))
    out += ["", "2) TAKE THE 10-MIN PRICE OR WAIT FOR BSP? (ROI at each - pick the bigger)"]
    for lo, hi, name in ((1, 3, "under 2/1"), (3, 5, "2/1-4/1"), (5, 10, "4/1-9/1"), (10, 20, "9/1-19/1"),
                         (20, 51, "20/1+")):
        out.append(f"  10-min price {name:9} " + block([r for r in rows if lo <= r[3] < hi]))
    for name, f in (("backed 60→10 min 10%+", lambda r: mv(r[1], r[3]) <= -0.10),
                    ("drifted 60→10 min 10%+", lambda r: mv(r[1], r[3]) >= 0.10),
                    ("favourite at 10 min", lambda r: r[7] == 1), ("2nd-3rd fav at 10 min", lambda r: r[7] in (2, 3)),
                    ("4th fav or bigger", lambda r: r[7] >= 4)):
        out.append(f"  {name:22} " + block([r for r in rows if f(r)]))
    out += ["", "3) MARKET RANK 60 min → 10 min:"]
    for name, f in (("NEW favourite (not fav at 60)", lambda r: r[7] == 1 and r[6] != 1),
                    ("fav at 60 and still fav", lambda r: r[7] == 1 and r[6] == 1),
                    ("LOST favouritism", lambda r: r[6] == 1 and r[7] != 1),
                    ("jumped into top 3", lambda r: r[7] <= 3 and r[6] > 3),
                    ("dropped out of top 3", lambda r: r[6] <= 3 and r[7] > 3),
                    ("climbed 3+ places", lambda r: r[6] - r[7] >= 3),
                    ("fell 3+ places", lambda r: r[7] - r[6] >= 3)):
        out.append(f"  {name:30} " + block([r for r in rows if f(r)]))
    out += ["", "4) THE BEST-LOOKING 3 ABOVE, BY PERIOD AND HANDICAP:"]
    for name, f in (("steady money (BB)", lambda r: step(r[1], r[2]) + step(r[2], r[3]) == "BB"),
                    ("NEW favourite", lambda r: r[7] == 1 and r[6] != 1),
                    ("climbed 3+ places", lambda r: r[6] - r[7] >= 3)):
        out.append(f"  {name}")
        for i, (pname, _a, _b) in enumerate(PERIODS):
            out.append(f"    {pname}  " + block([r for r in rows if f(r) and r[0] == i]))
        out.append("    handicaps " + block([r for r in rows if f(r) and r[9]]))
        out.append("    non-hcap  " + block([r for r in rows if f(r) and not r[9]]))
    return "\n".join(out)


# ------------------------------------------------------------------ bookie SP vs BSP gap
def collect_spgap(hist, codes: str = "HCB") -> list[dict]:
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    bf = {}
    for day, venue, name, bsp, won in db.execute("SELECT day, venue, name, bsp, won FROM bfhist"):
        bsp = _num(bsp)
        if bsp and 1 < bsp <= 100:
            bf[(day, _bfnorm(venue), _bfnorm(name))] = (bsp, int(won or 0))
    out = []
    for day, course, typ, horse, sp, hcap in db.execute(
            "SELECT ra.date, ra.course, ra.type, r.horse, r.sp, ra.hcap FROM runs r JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= '2016-01-01' AND ra.region IN ('GB', 'IRE') AND r.sp > 1"):
        if code(str(typ or "")) not in codes:
            continue
        hit = bf.get((day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or "")))
        per = next((k for k, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
        if hit and per is not None and sp <= 51:
            bsp, won = hit
            net = 1 + (bsp - 1) * 0.98
            out.append({"per": per, "sp": float(sp), "bsp": bsp, "won": won, "gap": net / float(sp) - 1,
                        "hcap": int(hcap or 0)})
    return out


SP_BANDS = ((1, 3, "under 2/1"), (3, 5, "2/1-4/1"), (5, 10, "4/1-9/1"), (10, 20, "9/1-19/1"), (20, 52, "20/1+"))


def run_spgap(hist, codes: str = "HCB") -> str:
    rows = collect_spgap(hist, codes)
    if not rows:
        return "No SP/BSP matched - needs the factor index and Betfair history."
    # what's a normal gap for each SP band (median), so horses can be compared with others at their price
    norm = {}
    for lo, hi, lab in SP_BANDS:
        g = sorted(r["gap"] for r in rows if lo <= r["sp"] < hi)
        if g:
            norm[lab] = g[len(g) // 2]
    for r in rows:
        lab = next(lab for lo, hi, lab in SP_BANDS if lo <= r["sp"] < hi)
        r["band"] = lab
        r["rel"] = r["gap"] - norm.get(lab, 0)
    agg: dict = {}
    for r in rows:
        k = (r["per"], _band(r["bsp"]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r["won"]
        a[1] += 1 / r["bsp"]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 200:
            return f"n{n} (too few)"
        w = sum(r["won"] for r in g)
        adj = sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] for r in g)
        z = (w - adj) / math.sqrt(max(sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] * (1 - 1 / r["bsp"])
                                          for r in g), 1e-9))
        rs = sum((r["sp"] - 1) if r["won"] else -1 for r in g) / n
        rb = sum(((r["bsp"] - 1) * 0.98) if r["won"] else -1 for r in g) / n
        return f"n{n:<7} won {w / n:.0%} · vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at SP {rs:+.1%} · at BSP {rb:+.1%}"
    out = [f"BOOKIE SP vs BETFAIR SP GAP · {'FLAT' if codes == 'F' else 'JUMPS'} 2016-26 · gap = BSP after 2% commission"
           " ÷ bookie SP - 1", "Theory: when the two markets agree (small gap) the horse has a good chance. "
           "'vs same price' >1 = wins more than its BSP says", "",
           "NORMAL GAP BY PRICE: " + " · ".join(f"{lab} {v:+.0%}" for lab, v in norm.items()), "",
           "BY RAW GAP:"]
    for lo, hi, lab in ((-9, 0, "BSP SMALLER than SP"), (0, 0.05, "0-5% bigger"), (0.05, 0.10, "5-10%"),
                        (0.10, 0.20, "10-20%"), (0.20, 0.40, "20-40%"), (0.40, 99, "40%+")):
        out.append(f"  {lab:20} " + block([r for r in rows if lo <= r["gap"] < hi]))
    out += ["", "GAP COMPARED WITH NORMAL FOR ITS PRICE (the fair test):"]
    for lo, hi, lab in ((-9, -0.10, "10%+ CLOSER than normal"), (-0.10, -0.03, "3-10% closer"),
                        (-0.03, 0.03, "about normal"), (0.03, 0.10, "3-10% wider"), (0.10, 99, "10%+ WIDER")):
        out.append(f"  {lab:24} " + block([r for r in rows if lo <= r["rel"] < hi]))
    out += ["", "CLOSER THAN NORMAL (3%+), BY PRICE / PERIOD / RACE:"]
    close = [r for r in rows if r["rel"] <= -0.03]
    for _lo, _hi, lab in SP_BANDS:
        out.append(f"  SP {lab:9} " + block([r for r in close if r["band"] == lab]))
    for i, (pname, _a, _b) in enumerate(PERIODS):
        out.append(f"  {pname}  " + block([r for r in close if r["per"] == i]))
    out.append("  handicaps " + block([r for r in close if r["hcap"]]))
    out.append("  non-hcap  " + block([r for r in close if not r["hcap"]]))
    return "\n".join(out)
