"""Top trainers / jockeys through the day: after their earlier runner(s) at a meeting got beaten, how does the
next one do? Top = the 20 trainers / jockeys with most GB/IRE wins in the PREVIOUS calendar year (no hindsight).
Prices: Betfair 10 min before the off and BSP (2% commission). Big meeting = the card has a Class 1 race."""
from __future__ import annotations

import math
import re
from collections import Counter

from .steamers import PERIODS, _band, _num


def _hhmm(off: str) -> str:
    off = str(off or "")
    if "T" in off:
        return off.split("T")[1][:5]
    m = re.match(r"(\d{1,2}):(\d{2})", off)
    if not m:
        return "99:99"
    h = int(m.group(1))
    return f"{h + 12 if 1 <= h <= 9 else h:02d}:{m.group(2)}"


def collect(hist, codes: str = "HCB") -> list[dict]:
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    bf = {}
    for day, venue, name, p10, a10, bsp, won in db.execute("SELECT day, venue, name, p10, a10, bsp, won FROM bfhist"):
        bsp = _num(bsp)
        if bsp and bsp > 1:
            ok = _num(p10) if _num(p10) and _num(a10) is not None and a10 <= 10 else None
            bf[(day, _bfnorm(venue), _bfnorm(name))] = (ok, bsp, int(won or 0))
    runs = []
    for day, course, typ, off, cls, region, horse, pos, nf, ovr, tid, jid, hcap in db.execute(
            "SELECT ra.date, ra.course, ra.type, ra.off, ra.cls, ra.region, r.horse, r.pos, r.nf, r.ovr,"
            " r.trainer_id, r.jockey_id, ra.hcap FROM runs r JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= '2015-01-01' AND ra.region IN ('GB', 'IRE')"):
        c = code(str(typ or ""))
        if c not in codes:
            continue
        runs.append({"day": day[:10], "course": course or "", "t": _hhmm(off), "cls": str(cls or ""), "horse": horse,
                     "pos": pos, "nf": nf, "ovr": ovr, "tid": tid, "jid": jid, "hcap": int(hcap or 0)})
    wins_t, wins_j = Counter(), Counter()
    for r in runs:
        if r["pos"] == 1 and not r["nf"]:
            wins_t[(r["day"][:4], r["tid"])] += 1
            wins_j[(r["day"][:4], r["jid"])] += 1
    top_t, top_j = {}, {}
    for yr in {r["day"][:4] for r in runs}:
        prev = str(int(yr) - 1)
        top_t[yr] = {k[1] for k, _ in sorted(((k, v) for k, v in wins_t.items() if k[0] == prev and k[1]),
                                              key=lambda kv: -kv[1])[:20]}
        top_j[yr] = {k[1] for k, _ in sorted(((k, v) for k, v in wins_j.items() if k[0] == prev and k[1]),
                                              key=lambda kv: -kv[1])[:20]}
    meet: dict = {}
    for r in runs:
        meet.setdefault((r["day"], r["course"]), []).append(r)
    out = []
    for (day, course), rs in meet.items():
        if day < "2016-01-01":
            continue
        per = next((k for k, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
        if per is None:
            continue
        big = any(re.search(r"\b1\b", x["cls"]) or "Class 1" in x["cls"] for x in rs)
        rs.sort(key=lambda x: x["t"])
        for who, key, tops in (("trainer", "tid", top_t), ("jockey", "jid", top_j)):
            by: dict = {}
            for x in rs:
                if x[key] and x[key] in tops.get(day[:4], ()):
                    by.setdefault(x[key], []).append(x)
            for _pid, lst in by.items():
                for i, x in enumerate(lst):
                    hit = bf.get((day, _bfnorm(_clean_course(course)), _bfnorm(x["horse"] or "")))
                    if not hit:
                        continue
                    before = lst[:i]

                    def res(y):
                        if y["pos"] == 1 and not y["nf"]:
                            return "won"
                        if y["nf"] or (y["ovr"] is not None and y["ovr"] >= 15):
                            return "far"
                        if y["pos"] and y["pos"] <= 3:
                            return "placed"
                        return "close"
                    prev = [res(y) for y in before]
                    out.append({"who": who, "per": per, "n": len(lst), "i": i, "prev": prev, "big": big, "hcap": x["hcap"],
                                "p10": hit[0], "bsp": hit[1], "won": hit[2]})
    return out


def run(hist, codes: str = "HCB") -> str:
    rows = [r for r in collect(hist, codes) if r["bsp"] <= 50]
    if not rows:
        return "No data matched - needs the factor index and Betfair history."
    agg: dict = {}
    for r in rows:
        k = (r["per"], _band(r["bsp"]))
        a = agg.setdefault(k, [0, 0.0])
        a[0] += r["won"]
        a[1] += 1 / r["bsp"]
    rate = {k: w / e for k, (w, e) in agg.items() if e}

    def block(g):
        n = len(g)
        if n < 60:
            return f"n{n} (too few)"
        w = sum(r["won"] for r in g)
        adj = sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] for r in g)
        g10 = [r for r in g if r["p10"]]
        r10 = (sum(((r["p10"] - 1) * 0.98) if r["won"] else -1 for r in g10) / len(g10)) if g10 else 0.0
        rb = sum(((r["bsp"] - 1) * 0.98) if r["won"] else -1 for r in g) / n
        z = (w - adj) / math.sqrt(max(sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] * (1 - 1 / r["bsp"])
                                          for r in g), 1e-9))
        return (f"n{n:<6} won {w / n:.0%} · vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at 10-min {r10:+.1%}"
                f" · at BSP {rb:+.1%}")
    lab = "FLAT/AW" if codes == "F" else "JUMPS"
    out = [f"TOP YARDS & JOCKEYS THROUGH THE DAY · {lab} 2016-26 · top 20 by last year's wins",
           "'vs same price' >1 = wins more than its price says", ""]
    for who in ("trainer", "jockey"):
        g = [r for r in rows if r["who"] == who]
        out.append(f"{who.upper()}S - all their runners  " + block(g))
        out.append(f"  only runner at the meeting          " + block([r for r in g if r["n"] == 1]))
        out.append(f"  2 runners at the meeting            " + block([r for r in g if r["n"] == 2]))
        out.append(f"  3+ runners at the meeting           " + block([r for r in g if r["n"] >= 3]))
        later = [r for r in g if r["i"] >= 1]
        out.append(f"  LATER runner, the earlier one(s)...")
        for lab2, f in (("all beaten a long way / PU (15L+)", lambda p: p and all(x == "far" for x in p)),
                        ("all beaten, not far", lambda p: p and all(x in ("close", "placed") for x in p)
                         and "won" not in p),
                        ("at least one placed, none won", lambda p: "placed" in p and "won" not in p),
                        ("one already WON", lambda p: "won" in p),
                        ("none won (any way)", lambda p: "won" not in p)):
            out.append(f"    {lab2:34} " + block([r for r in later if f(r["prev"])]))
        out.append(f"  2 runners, FIRST beaten far → the SECOND:")
        sec = [r for r in g if r["n"] == 2 and r["i"] == 1 and r["prev"] == ["far"]]
        out.append(f"    all                                " + block(sec))
        out.append(f"    big meeting (card has a Class 1)   " + block([r for r in sec if r["big"]]))
        out.append(f"    ordinary meeting                   " + block([r for r in sec if not r["big"]]))
        for i, (pname, _a, _b) in enumerate(PERIODS):
            out.append(f"    {pname}                            " + block([r for r in sec if r["per"] == i]))
        out.append(f"  last runner of the day, none won yet " + block([r for r in later if r["i"] == r["n"] - 1
                                                                       and "won" not in r["prev"]]))
        out.append("")
    out += lay_section(rows)
    return "\n".join(out)


def lay_section(rows: list[dict]) -> list[str]:
    """LAY at BSP the top trainers' later runners when nothing has won for them yet that day.
    Per £1 lay stake: +0.98 if it loses (2% commission), -(BSP-1) if it wins. ROI on the money risked."""
    def lay(g):
        n = len(g)
        if n < 80:
            return f"n{n} (too few)"
        pl = sum(0.98 if not r["won"] else -(r["bsp"] - 1) for r in g)
        liab = sum(r["bsp"] - 1 for r in g)
        return f"n{n:<6} lost {1 - sum(r['won'] for r in g) / n:.0%} · P/L per £1 stake {pl / n:+.3f} · ROI on liability {pl / liab:+.1%}"
    tr = [r for r in rows if r["who"] == "trainer"]
    last = [r for r in tr if r["i"] >= 1 and r["i"] == r["n"] - 1 and "won" not in r["prev"]]
    later = [r for r in tr if r["i"] >= 1 and "won" not in r["prev"]]
    out = ["LAY AT BSP - top trainers' runners when NOTHING has won for them yet that day",
           "  last runner of the day   " + lay(last), "  any later runner         " + lay(later),
           "  LAST RUNNER, by period:"]
    for i, (pname, _a, _b) in enumerate(PERIODS):
        out.append(f"    {pname}  " + lay([r for r in last if r["per"] == i]))
    out.append("  LAST RUNNER, by BSP (short = small liability):")
    for lo, hi, lab in ((1, 3, "under 2/1"), (3, 5, "2/1-4/1"), (5, 10, "4/1-9/1"), (10, 51, "9/1+")):
        g = [r for r in last if lo <= r["bsp"] < hi]
        out.append(f"    {lab:9} " + lay(g))
        for i, (pname, _a, _b) in enumerate(PERIODS):
            out.append(f"      {pname}  " + lay([r for r in g if r["per"] == i]))
    out.append("  LAST RUNNER, by type:")
    out.append("    handicap        " + lay([r for r in last if r["hcap"]]))
    out.append("    non-handicap    " + lay([r for r in last if not r["hcap"]]))
    out.append("    2 runners       " + lay([r for r in last if r["n"] == 2]))
    out.append("    3+ runners      " + lay([r for r in last if r["n"] >= 3]))
    out.append("    earlier ones all beaten far " + lay([r for r in last if all(x == "far" for x in r["prev"])]))
    out.append("    one placed, none won       " + lay([r for r in last if "placed" in r["prev"]]))
    return out
