"""Track cheat sheets from the data + does fitting the track's bias win more than the price says?

1. Learn every course's pace bias on 2016-2021 only: how front-runners/prominent (usual style F/P) did
   against their BSP compared with mid-division/held-up (M/H), split by going side (good / soft / AW).
2. Check the bias is STABLE: does the same course-going lean the same way in 2022-26?
3. Give each 2022-26 runner a track-fit: +1 its usual style suits the course's bias on that going,
   -1 it's against it, 0 no clear bias. Plus 'form at similar tracks' (same shape + profile, earlier runs).
4. Write a readable cheat sheet per course to track_sheets.md.
"""
from __future__ import annotations

import math
from pathlib import Path

from . import courses
from .steamers import _band, _num

TRAIN_END = "2021-12-31"
K = 25  # shrink small samples towards 'no bias'


def _side(going) -> str:
    g = str(going or "").lower()
    if "standard" in g or "slow" in g or "fast" in g:
        return "aw"
    return "soft" if ("soft" in g or "heavy" in g or "yield" in g) else "good"


def collect(hist, codes: str = "HCB") -> list[dict]:
    from .factors import _bfnorm, _clean_course, code
    from .pace import SCORE

    db = hist.db
    bf = {}
    for day, venue, name, p10am, a10am, bsp, won in db.execute(
            "SELECT day, venue, name, p10am, a10am, bsp, won FROM bfhist"):
        bsp = _num(bsp)
        if bsp and 1 < bsp <= 50:
            am = _num(p10am) if _num(p10am) and _num(a10am) is not None and a10am <= 60 else None
            bf[(day, _bfnorm(venue), _bfnorm(name))] = (am, bsp, int(won or 0))
    out, cur, styles, past = [], None, [], []
    for hid, horse, day, course, typ, going, pos, nf, ovr, style in db.execute(
            "SELECT r.horse_id, r.horse, ra.date, ra.course, ra.type, ra.going, r.pos, r.nf, r.ovr, r.style"
            " FROM runs r JOIN races2 ra USING(race_id) WHERE ra.region IN ('GB', 'IRE')"
            " ORDER BY r.horse_id, ra.date"):
        if hid != cur:
            cur, styles, past = hid, [], []
        c = code(str(typ or ""))
        det = courses.detail(course or "", str(typ or ""))
        if c in codes and day >= "2016-01-01":
            hit = bf.get((day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or "")))
            st = [s for s in styles[-6:] if s in SCORE]
            if hit and len(st) >= 2:
                avg = sum(SCORE[s] for s in st) / len(st)
                sim = [g for d, g in past if d == det]
                out.append({"day": day[:10], "course": courses._clean(course or ""), "side": _side(going),
                            "det": det, "front": avg < 2.5, "am": hit[0], "bsp": hit[1], "won": hit[2],
                            "sim": (sum(sim) / len(sim)) if len(sim) >= 2 else None})
        if style:
            styles.append(style)
        past.append((det, (not nf) and ((pos is not None and pos <= 3) or (ovr is not None and ovr <= 5))))
    return out


def profiles(rows: list[dict]) -> dict:
    """(course, side) -> bias = how front/prominent horses did vs price ÷ how mid/held-up did (>1 = front)."""
    agg: dict = {}
    for r in rows:
        a = agg.setdefault((r["course"], r["side"]), [0, 0.0, 0, 0.0, 0])
        if r["front"]:
            a[0] += r["won"]
            a[1] += 1 / r["bsp"]
        else:
            a[2] += r["won"]
            a[3] += 1 / r["bsp"]
        a[4] += 1
    out = {}
    for k, (wf, ef, wb, eb, n) in agg.items():
        if ef > 5 and eb > 5:
            out[k] = (((wf + K) / (ef + K)) / ((wb + K) / (eb + K)), n)
    return out


def _label(b: float) -> str:
    return ("strongly favours front-runners" if b >= 1.2 else "favours front/prominent" if b >= 1.08
            else "strongly favours hold-up" if b <= 0.83 else "favours hold-up" if b <= 0.93 else "fair")


def run(hist, codes: str = "HCB", sheet_dir: str | None = None) -> str:
    rows = collect(hist, codes)
    if not rows:
        return "No data matched - needs the factor index, race comments (styles) and Betfair history."
    days = sorted(r["day"] for r in rows)
    cut = days[len(days) // 2]  # running styles only exist from 2024: learn on the first half, test on the second
    train = [r for r in rows if r["day"] <= cut]
    test = [r for r in rows if r["day"] > cut]
    prof_tr = profiles(train)
    prof_te = profiles(test)
    # stability: same lean in both periods?
    both = [(prof_tr[k][0], prof_te[k][0], min(prof_tr[k][1], prof_te[k][1])) for k in prof_tr if k in prof_te]
    strong = [(a, b) for a, b, n in both if n >= 150 and (a >= 1.08 or a <= 0.93)]
    same = sum((a > 1) == (b > 1) for a, b in strong)
    agg: dict = {}
    for r in test:
        k = _band(r["bsp"])
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r["won"]
        a[1] += 1 / r["bsp"]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 100:
            return f"n{n} (too few)"
        w = sum(r["won"] for r in g)
        adj = sum(rate.get(_band(r["bsp"]), 1.0) / r["bsp"] for r in g)
        z = (w - adj) / math.sqrt(max(sum(rate.get(_band(r["bsp"]), 1.0) / r["bsp"] * (1 - 1 / r["bsp"]) for r in g),
                                      1e-9))
        gam = [r for r in g if r["am"]]
        ram = (sum(((r["am"] - 1) * 0.98) if r["won"] else -1 for r in gam) / len(gam)) if gam else 0.0
        rb = sum(((r["bsp"] - 1) * 0.98) if r["won"] else -1 for r in g) / n
        return f"n{n:<7} vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at 10am {ram:+.1%} · at BSP {rb:+.1%}"

    def fit(r):
        b = prof_tr.get((r["course"], r["side"]), (1.0, 0))[0]
        if b >= 1.08:
            return 1 if r["front"] else -1
        if b <= 0.93:
            return -1 if r["front"] else 1
        return 0
    lab = "FLAT/AW" if codes == "F" else "JUMPS"
    out = [f"TRACK BIAS CHEAT SHEETS · {lab} · bias learned on {days[0]} to {cut}, tested on {cut} to {days[-1]} "
           "(races it never saw)",
           "bias = how front-runners/prominent did vs their price ÷ how mid-division/held-up did (>1 = front)",
           f"STABLE? {same} of {len(strong)} course-goings with a clear lean in the first half leaned the SAME way in the second"
           f" ({same / max(len(strong), 1):.0%}; 50% = pure chance)", "",
           "TRACK FIT on the test half (+1 = its usual style suits the course's bias on that going):"]
    for v, name in ((1, "+1 suits the bias"), (0, " 0 no clear bias"), (-1, "-1 against the bias")):
        out.append(f"  {name:22} " + block([r for r in test if fit(r) == v]))
    out.append("  suits it, by style:")
    out.append("    front/prominent on a front track " + block([r for r in test if fit(r) == 1 and r["front"]]))
    out.append("    mid/held-up on a hold-up track   " + block([r for r in test if fit(r) == 1 and not r["front"]]))
    out += ["", "FORM AT SIMILAR TRACKS (same shape + profile, earlier runs, placed or within 5L):"]
    for lo, hi, name in ((0.6, 1.01, "60%+"), (0.3, 0.6, "30-60%"), (0.0, 0.3, "under 30%")):
        out.append(f"  {name:10} " + block([r for r in test if r["sim"] is not None and lo <= r["sim"] < hi]))
    out.append("  never/once there " + block([r for r in test if r["sim"] is None]))
    out.append("  suits the bias AND 60%+ at similar tracks " + block([r for r in test if fit(r) == 1 and (r["sim"] or 0) >= 0.6]))
    # cheat sheets (all years, so they're as accurate as possible for using today)
    allp = profiles(rows)
    names = sorted({c for c, _s in allp})
    sheet = [f"# Track cheat sheets ({lab}) - built from {len(rows):,} runs 2016-26", "",
             "Bias >1 = front-runners/prominent do better than their price says; <1 = held-up horses do.", ""]
    for c in names:
        sides = {s: allp[(c, s)] for s in ("good", "soft", "aw") if (c, s) in allp and allp[(c, s)][1] >= 150}
        if not sides:
            continue
        det = courses.detail(c)
        sim = sorted({x for x in names if x != c and courses.detail(x) == det})[:6]
        sheet.append(f"## {c} - {det}")
        for s, (b, n) in sides.items():
            sheet.append(f"- {s} ground: {_label(b)} (bias {b:.2f}, {n:,} runs)")
        if sim:
            sheet.append(f"- similar tracks: {', '.join(sim)}")
        sheet.append("")
    if sheet_dir:
        p = Path(sheet_dir) / f"track_sheets{'_flat' if codes == 'F' else ''}.md"
        p.write_text("\n".join(sheet))
        out += ["", f"Cheat sheets written to {p}"]
    biggest = sorted(((b, c, s, n) for (c, s), (b, n) in allp.items() if n >= 500), reverse=True)
    out += ["", "STRONGEST FRONT-RUNNER TRACKS (all years):"]
    out += [f"  {c} ({s}) bias {b:.2f} · {n:,} runs" for b, c, s, n in biggest[:8]]
    out += ["STRONGEST HOLD-UP TRACKS (all years):"]
    out += [f"  {c} ({s}) bias {b:.2f} · {n:,} runs" for b, c, s, n in biggest[-8:][::-1]]
    return "\n".join(out)
