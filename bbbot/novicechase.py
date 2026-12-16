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


def _norm(x) -> str:
    import re
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)", "", str(x or "").lower()))


def betfair_map(db) -> dict:
    """(date, normalised name) -> (BSP, pre-off weighted average price) from Betfair's free daily files (bfsp)."""
    if not _has(db, "bfsp"):
        return {}
    from .bfsp import ensure as _bf_fix
    _bf_fix(db)  # puts every row on its race day
    return {(d, _norm(n)): (b, w) for d, n, b, w in db.execute("SELECT date, name, bsp, ppwap FROM bfsp WHERE bsp > 1")}


def collect(db, horse_names: dict | None = None) -> tuple[list[dict], dict]:
    """Every novice chase runner since 2016 with Harry's flags. Careers loaded only for horses that ran in one."""
    horses = [h for (h,) in db.execute(
        "SELECT DISTINCT r.horse_id FROM runs r JOIN races2 ra USING(race_id) WHERE ra.type LIKE '%chase%' AND"
        " COALESCE(ra.hcap,0)=0 AND (ra.rtype LIKE '%novice%' OR ra.rtype LIKE '%beginner%' OR ra.rtype LIKE"
        " '%maiden%') AND r.horse_id IS NOT NULL")]
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire")) if _has(db, "horsesire") else {}
    bf = betfair_map(db)
    names = horse_names or {}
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
            bfp = bf.get((t[0], names.get(hid, ""))) if names.get(hid) else None
            out.append({"date": t[0], "sp": t[10], "bsp": (bfp[0] if bfp else None) or t[11],
                        "wap": bfp[1] if bfp else None, "won": t[6] == 1, "trainer": t[12],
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


def report(db, names: dict | None = None, horse_names: dict | None = None) -> str:
    rows, rec = collect(db, horse_names)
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
    out += model_section(rows)
    out += betfair_section(rows)
    out.append("")
    top = sorted(((t, a) for t, a in rec.items() if t and a[0] >= 40), key=lambda x: -x[1][1] / x[1][2])[:12]
    out.append("Yards best with novice chasers (whole period, 40+ runners, A/E vs SP):")
    for t, a in top:
        out.append(f"  {(names or {}).get(t, t)[:30]:30} n{a[0]:<4} won {a[1]:<3} A/E {a[1] / a[2]:.2f}")
    return "\n".join(out)


def model_section(rows) -> list[str]:
    """Harry's rules as a small model: logistic regression of win on [market (log-odds of 1/SP), each like/dislike],
    trained 2016-2024, tested 2025-26. It learns how much each rule should SHIFT the market's price."""
    import math

    import numpy as np
    feats = LIKES + DISLIKES

    def X(rs):
        return np.array([[math.log((1 / r["sp"]) / max(1e-6, 1 - 1 / r["sp"]))]
                         + [1.0 if f in r["flags"] else 0.0 for f in feats] for r in rs])

    def fit(Xm, y, ridge=2.0, iters=40):
        Xm = np.column_stack([np.ones(len(y)), Xm])
        w = np.zeros(Xm.shape[1])
        for _ in range(iters):
            p = 1 / (1 + np.exp(-Xm @ w))
            g = Xm.T @ (p - y) + ridge * np.r_[0, w[1:]]
            h = (Xm * (p * (1 - p))[:, None]).T @ Xm + ridge * np.eye(len(w))
            w -= np.linalg.solve(h, g)
        return w

    def pred(w, Xm):
        return 1 / (1 + np.exp(-(np.column_stack([np.ones(len(Xm)), Xm]) @ w)))

    def ll(p, y):
        p = np.clip(p, 1e-6, 1 - 1e-6)
        return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
    tr = [r for r in rows if r["date"] < "2025"]
    te = [r for r in rows if r["date"] >= "2025"]
    if len(tr) < 2000 or len(te) < 300:
        return ["HARRY'S NOVICE MODEL: too few runners"]
    ytr = np.array([r["won"] for r in tr], float)
    yte = np.array([r["won"] for r in te], float)
    w_mkt = fit(X(tr)[:, :1], ytr)
    w = fit(X(tr), ytr)
    p_mkt, p = pred(w_mkt, X(te)[:, :1]), pred(w, X(te))
    out = ["", "HARRY'S NOVICE MODEL - SP + your rules only, trained 2016-2024, tested on 2025-26 (never seen):",
           f"  accuracy 2025-26 (lower = better): SP alone {ll(p_mkt, yte):.4f} · SP + your rules {ll(p, yte):.4f}",
           "  what each rule is worth, on top of the price (×odds of winning):"]
    for f, wt in sorted(zip(feats, w[2:]), key=lambda x: -x[1]):
        out.append(f"    ×{math.exp(wt):.2f}  {f}")
    sp = np.array([r["sp"] for r in te])
    bsp = np.array([r["bsp"] or 0 for r in te])
    yr = np.array([r["date"][:4] for r in te])
    out.append("  BETS - back when our price is X% shorter than SP (2025-26), at SP · BSP:")
    for lo, hi, lab in ((1.0, 1e9, "any price"), (3.0, 13.0, "2/1-12/1")):
        for gap in (1.05, 1.10, 1.20, 1.30):
            m = (p * sp >= gap) & (sp >= lo) & (sp < hi)
            k = int(m.sum())
            if k < 20:
                continue
            r_sp = np.where(yte[m] > 0, sp[m] - 1, -1.0).mean()
            hb = m & (bsp > 1)
            r_b = np.where(yte[hb] > 0, (bsp[hb] - 1) * 0.98, -1.0).mean() if hb.sum() else float("nan")
            by = " | ".join(f"{y} n{int((m & (yr == y)).sum())} {np.where(yte[m & (yr == y)] > 0, sp[m & (yr == y)] - 1, -1.0).mean():+.0%}"
                            for y in ("2025", "2026") if (m & (yr == y)).sum() >= 10)
            out.append(f"    {lab:9} {gap - 1:>4.0%}+ shorter: n{k:<4} won {int(yte[m].sum()):<3} · SP {r_sp:+.0%} · "
                       f"BSP {r_b:+.0%} (n{int(hb.sum())}) · {by}")
    return out


def betfair_section(rows) -> list[str]:
    """The same idea on BETFAIR: market = BSP (no bookie margin), bets taken at Betfair's pre-off weighted average
    price (mostly the last few minutes - the nearest thing to '10 min before' for every runner) and at BSP."""
    import math

    import numpy as np
    feats = LIKES + DISLIKES
    rs = [r for r in rows if r["bsp"] and r["bsp"] > 1]
    n_wap = sum(1 for r in rs if r.get("wap"))
    out = ["", f"HARRY'S NOVICE MODEL ON BETFAIR - market = BSP · {len(rs):,} novice chase runners with a BSP "
               f"({n_wap:,} with Betfair's pre-off average price)"]
    tr = [r for r in rs if r["date"] < "2025"]
    te = [r for r in rs if r["date"] >= "2025"]
    if len(tr) < 1000 or len(te) < 300:
        return out + [f"  too few with a BSP (train {len(tr)}, test {len(te)}) - is the Betfair download (bfsp) done?"]

    def X(sub):
        return np.array([[math.log((1 / r["bsp"]) / max(1e-6, 1 - 1 / r["bsp"]))]
                         + [1.0 if f in r["flags"] else 0.0 for f in feats] for r in sub])

    def fit(Xm, y, ridge=2.0, iters=40):
        Xm = np.column_stack([np.ones(len(y)), Xm])
        w = np.zeros(Xm.shape[1])
        for _ in range(iters):
            p = 1 / (1 + np.exp(-Xm @ w))
            g = Xm.T @ (p - y) + ridge * np.r_[0, w[1:]]
            h = (Xm * (p * (1 - p))[:, None]).T @ Xm + ridge * np.eye(len(w))
            w -= np.linalg.solve(h, g)
        return w

    def pred(w, Xm):
        return 1 / (1 + np.exp(-(np.column_stack([np.ones(len(Xm)), Xm]) @ w)))

    def ll(p, y):
        p = np.clip(p, 1e-6, 1 - 1e-6)
        return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
    ytr = np.array([r["won"] for r in tr], float)
    yte = np.array([r["won"] for r in te], float)
    w0, w = fit(X(tr)[:, :1], ytr), fit(X(tr), ytr)
    p0, p = pred(w0, X(te)[:, :1]), pred(w, X(te))
    out.append(f"  trained on {len(tr):,} runners to 2024, tested on {len(te):,} in 2025-26 · accuracy: BSP alone "
               f"{ll(p0, yte):.4f} · BSP + your rules {ll(p, yte):.4f}")
    out.append("  what each rule is worth on top of BSP (×odds of winning):")
    for f, wt in sorted(zip(feats, w[2:]), key=lambda x: -x[1]):
        out.append(f"    ×{math.exp(wt):.2f}  {f}")
    bsp = np.array([r["bsp"] for r in te])
    wap = np.array([r.get("wap") or 0 for r in te])
    yr = np.array([r["date"][:4] for r in te])
    out.append("  BETS 2025-26 - back when our price is X% shorter than the Betfair price · ROI at the pre-off average"
               " price · at BSP (2% commission):")
    for lo, hi, lab in ((1.0, 1e9, "any price"), (3.0, 13.0, "2/1-12/1"), (13.0, 51.0, "12/1-50/1")):
        for gap in (1.05, 1.10, 1.20, 1.30):
            m = (p * bsp >= gap) & (bsp >= lo) & (bsp < hi)
            k = int(m.sum())
            if k < 20:
                continue
            r_b = np.where(yte[m] > 0, (bsp[m] - 1) * 0.98, -1.0)
            hw = m & (wap > 1)
            r_w = np.where(yte[hw] > 0, (wap[hw] - 1) * 0.98, -1.0).mean() if hw.sum() >= 10 else float("nan")
            by = " | ".join(f"{y} n{int((m & (yr == y)).sum())} BSP "
                            f"{np.where(yte[m & (yr == y)] > 0, (bsp[m & (yr == y)] - 1) * 0.98, -1.0).mean():+.0%}"
                            for y in ("2025", "2026") if (m & (yr == y)).sum() >= 10)
            out.append(f"    {lab:9} {gap - 1:>4.0%}+ shorter: n{k:<4} won {int(yte[m].sum()):<3} · pre-off avg "
                       f"{r_w:+.0%} (n{int(hw.sum())}) · BSP {r_b.mean():+.0%} · {by}")
    base = np.where(yte > 0, (bsp - 1) * 0.98, -1.0).mean()
    out.append(f"  (baseline: every novice chase runner 2025-26 at BSP {base:+.0%})")
    return out
