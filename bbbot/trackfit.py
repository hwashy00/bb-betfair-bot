"""Harry's 'what it takes to win here' read, applied to every course and tested against the price.

Each runner is scored 0-6 from its EARLIER runs only, with the trip component depending on the track type:
  1 course form       won or placed at this course before
  2 trip              stiff/uphill track: proven over 2f+ further (stays) · sharp: won/placed at this trip or
                      shorter (speed) · galloping: placed within 2f of today's trip
  3 similar tracks    placed at a track of the same type (stiff / sharp / galloping)
  4 direction         placed on a track going the same way (left / right-handed)
  5 clean jumper      no jumping errors / falls in the last 4 runs (jumps only; always ticked on the Flat)
  6 going             placed on today's going side (good / soft)
Prices: Betfair 10am and BSP (2016 ->). 'vs same price' >1 = wins more than its price says.
"""
from __future__ import annotations

import math
import re

from . import courses
from .steamers import PERIODS, _band, _num

# left-handed courses (approximate; everything else counts as right-handed)
LEFT = {"aintree", "ayr", "bangor", "cartmel", "catterick", "cheltenham", "chepstow", "doncaster", "fakenham",
        "ffoslas", "haydock", "hexham", "kelso", "lingfield", "newbury", "newcastle", "newtonabbot", "plumpton",
        "sedgefield", "southwell", "stratford", "uttoxeter", "warwick", "wetherby", "worcester", "fontwell",
        "leopardstown", "navan", "naas", "tipperary", "listowel", "killarney", "bellewstown", "dundalk",
        "chelmsford", "wolverhampton", "redcar", "thirsk", "york", "chester", "epsom", "goodwood", "brighton",
        "pontefract", "beverley", "hamilton", "musselburghflat", "nottingham", "yarmouth", "great yarmouth"}


def _key(course: str) -> str:
    return re.sub(r"[^a-z]", "", courses._clean(course or "").lower())


def hand(course: str) -> str:
    return "L" if _key(course) in LEFT else "R"


def _side(going) -> str:
    g = str(going or "").lower()
    if "standard" in g or "slow" in g or "fast" in g:
        return "aw"
    return "soft" if ("soft" in g or "heavy" in g or "yield" in g) else "good"


def collect(hist, codes: str = "HCB") -> list[dict]:
    from .factors import _bfnorm, _clean_course, code

    db = hist.db
    bf = {}
    for day, venue, name, p10am, a10am, bsp, won in db.execute(
            "SELECT day, venue, name, p10am, a10am, bsp, won FROM bfhist"):
        bsp = _num(bsp)
        if bsp and 1 < bsp <= 50:
            am = _num(p10am) if _num(p10am) and _num(a10am) is not None and a10am <= 60 else None
            bf[(day, _bfnorm(venue), _bfnorm(name))] = (am, bsp, int(won or 0))
    out, cur, past = [], None, []
    for hid, horse, day, course, typ, going, dist, pos, nf, err, hcap, cls in db.execute(
            "SELECT r.horse_id, r.horse, ra.date, ra.course, ra.type, ra.going, ra.dist, r.pos, r.nf, r.err, ra.hcap,"
            " ra.cls FROM runs r JOIN races2 ra USING(race_id) WHERE ra.region IN ('GB', 'IRE')"
            " ORDER BY r.horse_id, ra.date"):
        if hid != cur:
            cur, past = hid, []
        c = code(str(typ or ""))
        grp = courses.group(course or "", str(typ or ""))
        ck, hd, sd = _key(course), hand(course), _side(going)
        dist = _num(dist)
        placed = bool((not nf) and pos is not None and pos <= 3)
        if c in codes and day >= "2016-01-01" and past:
            hit = bf.get((day, _bfnorm(_clean_course(course or "")), _bfnorm(horse or "")))
            if hit and grp != "?" and dist:
                pl = [p for p in past if p["placed"]]
                box = {}
                box["course form"] = any(p["ck"] == ck for p in pl)
                if grp == "stiff":
                    box["trip"] = any(p["dist"] and p["dist"] >= dist + 2 for p in pl)
                elif grp == "sharp":
                    box["trip"] = any(p["dist"] and p["dist"] <= dist and p["pos"] == 1 for p in past) or \
                        any(p["dist"] and p["dist"] <= dist for p in pl)
                else:
                    box["trip"] = any(p["dist"] and abs(p["dist"] - dist) <= 2 for p in pl)
                box["similar tracks"] = any(p["grp"] == grp for p in pl)
                box["direction"] = any(p["hd"] == hd for p in pl)
                box["clean jumper"] = (c == "F") or not any(p["err"] or p["nf"] for p in past[-4:])
                box["going"] = any(p["sd"] == sd for p in pl)
                per = next((k for k, (_l, a, b) in enumerate(PERIODS) if a <= day <= b), None)
                if per is not None:
                    out.append({"per": per, "grp": grp, "ck": ck, "box": box, "score": sum(box.values()),
                                "hcap": int(hcap or 0), "am": hit[0], "bsp": hit[1], "won": hit[2],
                                "cls": str(cls or "")})
        past.append({"ck": ck, "grp": grp, "hd": hd, "sd": sd, "dist": dist, "pos": pos, "nf": nf, "err": err,
                     "placed": placed})
    return out


def run(hist, codes: str = "HCB") -> str:
    rows = collect(hist, codes)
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
        if n < 100:
            return f"n{n} (too few)"
        w = sum(r["won"] for r in g)
        adj = sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] for r in g)
        z = (w - adj) / math.sqrt(max(sum(rate.get((r["per"], _band(r["bsp"])), 1.0) / r["bsp"] * (1 - 1 / r["bsp"])
                                          for r in g), 1e-9))
        gam = [r for r in g if r["am"]]
        ram = (sum(((r["am"] - 1) * 0.98) if r["won"] else -1 for r in gam) / len(gam)) if gam else 0.0
        rb = sum(((r["bsp"] - 1) * 0.98) if r["won"] else -1 for r in g) / n
        return f"n{n:<7} won {w / n:.0%} · vs same price {w / adj:.2f} (z{z:+.1f}) · ROI at 10am {ram:+.1%} · at BSP {rb:+.1%}"
    lab = "FLAT/AW" if codes == "F" else "JUMPS"
    out = [f"WHAT IT TAKES TO WIN HERE - every course, 2016-26 · {lab} · score 0-6 from each horse's EARLIER runs",
           "boxes: course form · trip (stiff = stays further, sharp = speed, galloping = at the trip) · similar "
           "tracks · direction · clean jumper · going", "'vs same price' >1 = wins more than its price says", "",
           "BY SCORE:"]
    for s in range(7):
        out.append(f"  {s} of 6  " + block([r for r in rows if r["score"] == s]))
    out.append("  5-6     " + block([r for r in rows if r["score"] >= 5]))
    out += ["", "EACH BOX ON ITS OWN (ticked vs not):"]
    for b in ("course form", "trip", "similar tracks", "direction", "clean jumper", "going"):
        out.append(f"  {b:15} yes " + block([r for r in rows if r["box"][b]]))
        out.append(f"  {'':15} no  " + block([r for r in rows if not r["box"][b]]))
    out += ["", "THE TRIP BOX BY TRACK TYPE (does stamina matter more at stiff tracks, speed at sharp?):"]
    for g in ("stiff", "sharp", "galloping"):
        out.append(f"  {g:10} ticked " + block([r for r in rows if r["grp"] == g and r["box"]["trip"]]))
        out.append(f"  {'':10} not    " + block([r for r in rows if r["grp"] == g and not r["box"]["trip"]]))
    out += ["", "SCORE 5-6 BY PERIOD / RACE / TRACK TYPE:"]
    top = [r for r in rows if r["score"] >= 5]
    for i, (pname, _a, _b) in enumerate(PERIODS):
        out.append(f"  {pname}  " + block([r for r in top if r["per"] == i]))
    out.append("  handicaps " + block([r for r in top if r["hcap"]]))
    out.append("  non-hcap  " + block([r for r in top if not r["hcap"]]))
    for g in ("stiff", "sharp", "galloping"):
        out.append(f"  {g:9} " + block([r for r in top if r["grp"] == g]))
    out += ["", "BY CLASS - score 0-2 / 3-4 / 5-6 (does reading the track matter more in the better races?):"]

    def cls_of(r):
        c = r["cls"]
        m = re.search(r"(\d)", c)
        if r["ck"] in ("fairyhouse", "leopardstown", "punchestown", "navan", "naas", "gowranpark", "limerick", "cork",
                       "thurles", "clonmel", "tramore", "wexford", "galway", "tipperary", "listowel", "killarney",
                       "ballinrobe", "bellewstown", "kilbeggan", "roscommon", "sligo", "downpatrick", "downroyal",
                       "curragh", "dundalk") and not m:
            return "Ireland"
        if not m:
            return "?"
        n = int(m.group(1))
        return "Class 1-2" if n <= 2 else "Class 3" if n == 3 else "Class 4" if n == 4 else "Class 5-7"
    for cl in ("Class 1-2", "Class 3", "Class 4", "Class 5-7", "Ireland"):
        g = [r for r in rows if cls_of(r) == cl]
        if not g:
            continue
        out.append(f"  {cl}")
        for lo, hi, name in ((0, 2, "0-2"), (3, 4, "3-4"), (5, 6, "5-6")):
            out.append(f"    score {name}  " + block([r for r in g if lo <= r["score"] <= hi]))
        out.append(f"    stays further at a stiff track " + block([r for r in g if r["grp"] == "stiff" and r["box"]["trip"]]))
        out.append(f"    course form                    " + block([r for r in g if r["box"]["course form"]]))
    out += ["", "CHELTENHAM ONLY:"]
    ch = [r for r in rows if r["ck"] == "cheltenham"]
    for lo, hi, name in ((0, 2, "0-2"), (3, 4, "3-4"), (5, 6, "5-6")):
        out.append(f"  score {name}  " + block([r for r in ch if lo <= r["score"] <= hi]))
    for b in ("course form", "trip", "clean jumper"):
        out.append(f"  {b:15} yes " + block([r for r in ch if r["box"][b]]))
    return "\n".join(out)
