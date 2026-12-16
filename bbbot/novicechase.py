"""Harry's novice chase checklist (16 Dec 2026), tested as plain RULES on every novice/beginners'/maiden chase
(non-handicap) since 2016. No fitting, so every year is a fair test. Settled at SP (every runner has one) and BSP.

Likes:  first chase + switched early (≤4 hurdle runs) · first chase + jumps pedigree · 2nd/3rd chase + unlucky last time
        (one jumping error, or beaten ≤5L) · 2nd/3rd chase + needed the run (last run was its first back) ·
        stepping up in trip / bred to stay · yard good with novice chasers (its record BEFORE the race) ·
        track match (good hurdle form at the same type of track).
Dislikes: lots of hurdle runs (8+) · too short (chasing at ≤2m2f, good hurdle form only at 2m4f+).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date

from .courses import group as track_group
from .factors import code, sire_kind

log = logging.getLogger(__name__)
LIKES = ["switched early (chase debut)", "jumps pedigree (chase debut)", "unlucky last time (2nd/3rd chase)",
         "needed the run (2nd/3rd chase)", "stepping up / bred to stay", "yard good with novice chasers",
         "track match", "hot form last time (2nd/3rd chase)", "hot AND close last time (2nd/3rd chase)"]
DISLIKES = ["lots of hurdle runs (8+)", "too short for it"]


def _good(p) -> bool:
    return (p[6] is not None and p[6] <= 3) or (p[7] is not None and p[7] <= 5)


def _is_novice(rtype, typ, hcap) -> bool:
    rt = (rtype or "").lower()
    return code(typ or "") == "C" and not hcap and any(w in rt for w in ("novice", "beginner", "maiden"))


def collect(db) -> tuple[list[dict], dict]:
    """Every novice chase runner since 2016 with Harry's flags. Careers loaded only for horses that ran in one."""
    horses = [h for (h,) in db.execute(
        "SELECT DISTINCT r.horse_id FROM runs r JOIN races2 ra USING(race_id) WHERE ra.type LIKE '%chase%' AND"
        " COALESCE(ra.hcap,0)=0 AND (ra.rtype LIKE '%novice%' OR ra.rtype LIKE '%beginner%' OR ra.rtype LIKE"
        " '%maiden%') AND r.horse_id IS NOT NULL")]
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire")) if _has(db, "horsesire") else {}
    out = []
    # columns: 0 date 1 type 2 rtype 3 hcap 4 dist 5 course 6 pos 7 ovr 8 nf 9 err 10 sp 11 bsp 12 trainer 13 race_id
    q = ("SELECT ra.date, ra.type, ra.rtype, ra.hcap, ra.dist, ra.course, r.pos, r.ovr, r.nf, r.err, r.sp, r.bsp,"
         " r.trainer_id, r.race_id FROM runs r JOIN races2 ra USING(race_id) WHERE r.horse_id=?"
         " ORDER BY ra.date, ra.off")
    has_hot = _has(db, "hotlist")
    for k, hid in enumerate(horses):
        runs = db.execute(q, (hid,)).fetchall()
        kind = sire_kind(db, sire.get(hid))
        for i, t in enumerate(runs):
            if not _is_novice(t[2], t[1], t[3]) or not t[10] or t[10] <= 1:
                continue
            prev = runs[:i]
            hrd = [p for p in prev if code(p[1] or "") == "H"]
            chs = [p for p in prev if code(p[1] or "") == "C"]
            if len(chs) > 2:
                continue  # Harry: first three chases
            stage = len(chs) + 1
            fl = set()
            if stage == 1 and len(hrd) <= 4:
                fl.add(LIKES[0])
            if stage == 1 and kind in ("jumps sire", "chase sire"):
                fl.add(LIKES[1])
            if stage >= 2 and chs:
                lc = chs[-1]
                if (lc[9] and (lc[7] is None or lc[7] <= 10)) or (lc[6] != 1 and lc[7] is not None and lc[7] <= 5):
                    fl.add(LIKES[2])
            if stage >= 2 and len(prev) >= 2:
                gap = (date.fromisoformat(prev[-1][0]) - date.fromisoformat(prev[-2][0])).days
                if gap >= 60 and (date.fromisoformat(t[0]) - date.fromisoformat(prev[-1][0])).days < 60:
                    fl.add(LIKES[3])
            good_h = [p for p in hrd if _good(p) and p[4]]
            long_form = any(p[4] >= 20 for p in good_h)
            if prev and t[4] and prev[-1][4] and (long_form or kind == "chase sire") and t[4] >= prev[-1][4] + 2:
                fl.add(LIKES[4])
            if stage >= 2 and chs and has_hot:
                # Harry: hot form - of the first four in its last chase, did half of those that have run since
                # (before today) run well next time?
                lc = chs[-1]
                g = db.execute("SELECT good FROM hotlist WHERE race_id=? AND horse_id<>? AND ndate<?",
                               (lc[13], hid, t[0])).fetchall()
                if len(g) >= 2 and sum(1 for x in g if x[0]) / len(g) >= 0.5:  # NULL = failed to finish next time
                    fl.add(LIKES[7])
                    if lc[7] is not None and lc[7] <= 5:
                        fl.add(LIKES[8])
            grp = track_group(t[5], t[1])
            if grp != "?" and any(track_group(p[5], p[1]) == grp for p in good_h):
                fl.add(LIKES[6])
            if len(hrd) >= 8:
                fl.add(DISLIKES[0])
            if t[4] and t[4] <= 18 and good_h and all(p[4] >= 20 for p in good_h):
                fl.add(DISLIKES[1])
            out.append({"date": t[0], "sp": t[10], "bsp": t[11], "won": t[6] == 1, "trainer": t[12],
                        "stage": stage, "flags": fl})
        if k % 5000 == 0:
            log.info("novice chases: %d/%d horses", k, len(horses))
    # yard record with novice chasers BEFORE each race (A/E vs SP, 20+ runners)
    out.sort(key=lambda r: r["date"])
    rec: dict = defaultdict(lambda: [0, 0, 0.0])
    day_buf, cur = [], None
    for r in out + [{"date": "9999"}]:
        if r["date"] != cur:
            for x in day_buf:
                a = rec[x["trainer"]]
                a[0] += 1
                a[1] += x["won"]
                a[2] += 1 / x["sp"]
            day_buf, cur = [], r["date"]
        if r["date"] == "9999":
            break
        a = rec[r["trainer"]]
        if r["trainer"] and a[0] >= 20 and a[1] / a[2] >= 1.1:
            r["flags"].add(LIKES[5])
        day_buf.append(r)
    return out, rec


def _has(db, name) -> bool:
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _line(rows) -> str:
    n = len(rows)
    if n < 30:
        return f"n{n} (too few)"
    w = sum(r["won"] for r in rows)
    ae = w / sum(1 / r["sp"] for r in rows)
    roi = sum((r["sp"] - 1) if r["won"] else -1.0 for r in rows) / n
    b = [r for r in rows if r["bsp"] and r["bsp"] > 1]
    rb = (sum((r["bsp"] - 1) * 0.98 if r["won"] else -1.0 for r in b) / len(b)) if b else float("nan")
    per = []
    for lo, hi, lab in (("2016", "2021", "16-20"), ("2021", "2025", "21-24"), ("2025", "2027", "25-26")):
        sub = [r for r in rows if lo <= r["date"] < hi]
        if len(sub) >= 20:
            per.append(f"{lab} {sum((r['sp'] - 1) if r['won'] else -1.0 for r in sub) / len(sub):+.0%}")
    return (f"n{n:<5} won {w:<4} A/E {ae:.2f} · SP {roi:+.0%} · BSP {rb:+.0%} (n{len(b)}) · by period at SP: "
            + " | ".join(per))


def report(db, names: dict | None = None) -> str:
    rows, rec = collect(db)
    if not rows:
        return "No novice chase runners found - is the factor index built?"
    out = [f"HARRY'S NOVICE CHASE CHECKLIST - every novice/beginners'/maiden chase runner (non-handicap, first 3 chases)"
           f" since 2016: {len(rows):,} runners. Rules, not fitted - every year is a fair test.",
           "A/E vs SP: about 0.85 is normal (the bookies' margin) - compare against the 'every runner' line.", ""]
    for band, lo, hi in (("ALL PRICES", 1.0, 1e9), ("SP 2/1-12/1 (where you'd bet)", 3.0, 13.0)):
        base = [r for r in rows if lo <= r["sp"] < hi]
        out.append(f"== {band} ==")
        out.append(f"  {'every runner':40} {_line(base)}")
        for f in LIKES:
            out.append(f"  👍 {f:37} {_line([r for r in base if f in r['flags']])}")
        for f in DISLIKES:
            out.append(f"  👎 {f:37} {_line([r for r in base if f in r['flags']])}")
        for need in (1, 2, 3):
            sel = [r for r in base if sum(f in r["flags"] for f in LIKES) >= need
                   and not any(f in r["flags"] for f in DISLIKES)]
            out.append(f"  ✅ {need}+ likes, no dislikes{'':20} {_line(sel)}")
        out.append("")
    top = sorted(((t, a) for t, a in rec.items() if t and a[0] >= 40), key=lambda x: -x[1][1] / x[1][2])[:12]
    out.append("Yards best with novice chasers (whole period, 40+ runners, A/E vs SP):")
    for t, a in top:
        out.append(f"  {(names or {}).get(t, t)[:30]:30} n{a[0]:<4} won {a[1]:<3} A/E {a[1] / a[2]:.2f}")
    return "\n".join(out)
