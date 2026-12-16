"""Course report (Harry, 16 Dec 2026): what wins at ONE track, split by ground (good / soft / heavy).

Plain facts from every jumps race at the course since 2016: win % and A/E (winners / what BETFAIR'S price 30 min
before the off said, margin removed race by race - above 1.00 = underrated) + ROI backing them all at that price.
(First version used the bookies' SP, which flatters things - SP has biases Betfair mostly corrects.) Running style only from 2024 (the
comments in running start then): 'where it raced' = from that race's own comment (describes winners, can't be
known beforehand); 'usual style' = from its previous runs (known before the race).
"""
from __future__ import annotations

import time
from datetime import date

import numpy as np

from .courses import _clean
from .factors import code
from .rules import EXETER_GROUP, going_group

STYLE = {"F": "front runner", "P": "prominent", "M": "midfield", "H": "held up"}


def run(hist, course: str = "Exeter", trainer_names: dict | None = None, horse_names: dict | None = None,
        winners: bool = False) -> str:
    t0 = time.time()
    db = hist.db
    want = _clean(course)
    races = {}
    races_cls = {}
    for rid, d, crs, typ, going, dist, field, cls in db.execute(
            "SELECT race_id, date, course, type, going, dist, field, cls FROM races2 WHERE date >= '2016-01-01'"):
        if _clean(str(crs or "")) == want and code(str(typ or "")) != "F":
            races[rid] = (d[:10], code(str(typ or "")), going_group(going), dist or 0, field or 0)
            races_cls[rid] = str(cls or "")
    if not races:
        return f"COURSE REPORT: no jumps races found at {course}"
    from .bftest import _norm
    days = {v[0] for v in races.values()}
    bf = {}
    for d, nm, p30, a30 in db.execute("SELECT day, name, p30, a30 FROM bfhist WHERE p30 > 1"):
        if d in days and a30 is not None and a30 <= 15:
            bf[(d, _norm(nm))] = p30
    hn = horse_names or {}
    rows = []
    disp = []
    hids = set()
    for rid, hid, horse, pos, nf, sp, style, age, tid in db.execute(
            "SELECT race_id, horse_id, horse, pos, nf, sp, style, age, trainer_id FROM runs"):
        if rid in races:
            px = bf.get((races[rid][0], hn.get(hid) or _norm(horse)), 0.0)  # Betfair 30 min before the off
            rows.append((rid, hid, 1 if pos == 1 and not nf else 0, px, style, age or 0, tid))
            disp.append(horse or hid)
            hids.add(hid)
    try:
        pst = {(r, h): s for r, h, s in db.execute("SELECT race_id, horse_id, style FROM pstyle") if r in races}
    except Exception:  # noqa: BLE001
        pst = {}
    # each horse's runs (any course) to know: course winner before? days since last run? last run at an Exeter-type track?
    hist_runs: dict = {}
    for hid, d, crs, pos, nf, ovr, field, rg, rd, rt, rc in db.execute(
            "SELECT ru.horse_id, ra.date, ra.course, ru.pos, ru.nf, ru.ovr, ra.field, ra.going, ra.dist, ra.type, ra.cls"
            " FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= '2012-01-01' ORDER BY ra.date"):
        if hid in hids:
            hist_runs.setdefault(hid, []).append((d[:10], _clean(str(crs or "")), pos == 1 and not nf,
                                                  None if (nf or pos is None) else (0.0 if pos == 1 else ovr),
                                                  pos if not nf else None, field or 0, rg or "", rd or 0, rt or "",
                                                  rc or ""))
    # market chance from Betfair's 30-min price, margin removed race by race (whole races only)
    by_race: dict = {}
    for k, r in enumerate(rows):
        by_race.setdefault(r[0], []).append(k)
    q = np.zeros(len(rows))
    fav_rank = np.zeros(len(rows), int)
    for rid, ks in by_race.items():
        sps = [rows[k][3] for k in ks]
        if all(s > 1 for s in sps) and sum(rows[k][2] for k in ks) == 1:
            inv = np.array([1 / s for s in sps])
            q[ks] = inv / inv.sum()
            order = np.argsort(-inv, kind="stable")
            for rank, j in enumerate(order, 1):
                fav_rank[ks[j]] = rank
    ok = q > 0
    won = np.array([r[2] for r in rows])
    goingg = np.array([races[r[0]][2] for r in rows])
    yr = np.array([int(races[r[0]][0][:4]) for r in rows])
    cats: dict[str, dict[str, np.ndarray]] = {}

    def add(section, label, mask):
        cats.setdefault(section, {})[label] = mask

    n = len(rows)
    # code + trip
    cd = np.array([races[r[0]][1] for r in rows])
    for c_, lab in (("H", "hurdles"), ("C", "chases"), ("B", "bumpers")):
        add("RACE TYPE", lab, cd == c_)
    dist = np.array([races[r[0]][3] for r in rows])
    add("TRIP", "up to 2m2f", dist <= 18.4)
    add("TRIP", "2m3f - 2m7f", (dist > 18.4) & (dist < 23.5))
    add("TRIP", "3m+", dist >= 23.5)
    # market
    for lo, hi, lab in ((1, 1, "favourite"), (2, 2, "2nd favourite"), (3, 3, "3rd favourite"),
                        (4, 6, "4th-6th in the betting"), (7, 99, "7th+ in the betting")):
        add("IN THE BETTING (Betfair 30 min)", lab, (fav_rank >= lo) & (fav_rank <= hi))
    # style
    sty = np.array([r[4] or "" for r in rows])
    for s_, lab in STYLE.items():
        add("WHERE IT RACED (from the race comment, 2024+: describes winners)", lab, sty == s_)
    ust = np.array([pst.get((r[0], r[1]), "") for r in rows])
    for s_, lab in STYLE.items():
        add("USUAL STYLE before the race (2024+: known beforehand)", lab, ust == s_)
    # age
    age = np.array([r[5] for r in rows])
    for lo, hi, lab in ((1, 4, "4yo or younger"), (5, 5, "5yo"), (6, 6, "6yo"), (7, 7, "7yo"), (8, 8, "8yo"),
                        (9, 99, "9yo+")):
        add("AGE", lab, (age >= lo) & (age <= hi))
    # course form, days since run, last run at an Exeter-type track
    cw = np.zeros(n, bool)
    ran_here = np.zeros(n, bool)
    gap = np.full(n, -1)
    last_group = np.zeros(n, bool)
    last_group_won = np.zeros(n, bool)
    lastrun: dict = {}
    lbtn = np.full(n, np.nan)       # last run: lengths beaten (NaN = didn't finish / unknown)
    lnf = np.zeros(n, bool)         # last run: pulled up / fell / unseated / refused
    lback = np.zeros(n, bool)       # last run: finished in the back third of the field
    for k, r in enumerate(rows):
        d = races[r[0]][0]
        prev = [x for x in hist_runs.get(r[1], []) if x[0] < d]
        if prev:
            gap[k] = (date.fromisoformat(d) - date.fromisoformat(prev[-1][0])).days
            ran_here[k] = any(x[1] == want for x in prev)
            cw[k] = any(x[1] == want and x[2] for x in prev)
            last_group[k] = prev[-1][1] in EXETER_GROUP
            last_group_won[k] = last_group[k] and prev[-1][2]
            lp = prev[-1]
            lastrun[k] = lp
            if lp[4] is None:
                lnf[k] = True
            else:
                if lp[3] is not None:
                    lbtn[k] = lp[3]
                lback[k] = lp[5] >= 6 and lp[4] > lp[5] * 2 / 3
    add("COURSE FORM", "won here before", cw)
    add("COURSE FORM", "ran here, never won", ran_here & ~cw)
    add("COURSE FORM", "never run here", ~ran_here & (gap >= 0))
    for lo, hi, lab in ((0, 14, "0-14 days"), (15, 30, "15-30 days"), (31, 60, "31-60 days"), (61, 120, "61-120 days"),
                        (121, 365, "121-365 days"), (366, 99999, "over a year")):
        add("DAYS SINCE LAST RUN", lab, (gap >= lo) & (gap <= hi))
    add("DAYS SINCE LAST RUN", "debut", gap < 0)
    add("LAST RUN", "at an Exeter-type track, WON", last_group_won)
    add("LAST RUN", "at an Exeter-type track, didn't win", last_group & ~last_group_won)
    add("LAST RUN", "somewhere else", ~last_group & (gap >= 0))
    lost = last_group & ~last_group_won
    sec = "LAST RUN at an Exeter-type track, BEATEN - by how far"
    add(sec, "2nd-ish: within 3 lengths", lost & (lbtn <= 3))
    add(sec, "3-10 lengths", lost & (lbtn > 3) & (lbtn <= 10))
    add(sec, "10-25 lengths", lost & (lbtn > 10) & (lbtn <= 25))
    add(sec, "beaten 25+ lengths", lost & (lbtn > 25))
    add(sec, "finished but distance unknown", lost & ~lnf & np.isnan(lbtn))
    add(sec, "PULLED UP / FELL / UNSEATED", lost & lnf)
    add(sec, "finished in the back third", lost & lback)
    add(sec, "ALL BEATEN, EXCLUDING non-finishers", lost & ~lnf)

    px30 = np.array([r[3] for r in rows])
    pl = np.where(won > 0, (px30 - 1) * 0.98, -1.0)

    if winners:  # Harry: pull the winners out and read them - why did they win?
        sel = [k for k in range(n) if ok[k] and won[k] and last_group[k] and not last_group_won[k] and not lnf[k]]
        sel.sort(key=lambda k: races[rows[k][0]][0])
        names = trainer_names or {}
        lines = [f"WINNERS AT {want.upper()} whose last run was at an Exeter-type track, finished but beaten "
                 f"({len(sel)} winners, 2016-26) · price = Betfair 30 min before the off",
                 "  date · horse · 30-min price · today: type trip going class · trainer",
                 "     LAST RUN: date course · position/field · lengths beaten · going trip class · days since"]
        for k in sel:
            r = rows[k]
            d, cd_, gg_, dist_, _f = races[r[0]]
            lp = lastrun[k]
            fur = f"{dist_:.0f}f" if dist_ else "?"
            lfur = f"{lp[7]:.0f}f" if lp[7] else "?"
            gap_ = (date.fromisoformat(d) - date.fromisoformat(lp[0])).days
            lines.append(f"  {d} · {disp[k]} · {r[3]:.2f} · {cd_} {fur} {gg_} {races_cls.get(r[0], '')} · "
                         f"{names.get(r[6], r[6] or '?')}")
            lines.append(f"     LAST RUN: {lp[0]} {lp[1]} · {lp[4]}/{lp[5]} · "
                         f"{'?' if lp[3] is None else f'{lp[3]:.1f}L'} · {lp[6]} {lfur} {lp[9]} · {gap_} days")
        return "\n".join(lines)

    def cell(m):
        k = int((m & ok).sum())
        if k < 25:
            return f"n{k}"
        w = won[m & ok].sum()
        b = m & ok & (px30 >= 4) & (px30 <= 21)
        roi = f"ROI 3/1-20/1 {pl[b].mean():+.0%}" if b.sum() >= 25 else "ROI n/a"
        return f"{w / k:.0%} won, A/E {w / q[m & ok].sum():.2f}, {roi} (n{k})"
    nr = len(races)
    gcount = {g: sum(1 for v in races.values() if v[2] == g) for g in ("good", "soft", "heavy")}
    out = [f"COURSE REPORT · {want.upper()} · every jumps race 2016-26: {nr:,} races ({gcount['good']} good, "
           f"{gcount['soft']} soft, {gcount['heavy']} heavy) · {n:,} runners",
           "  each line: GOOD | SOFT | HEAVY - win % · A/E vs BETFAIR 30 min before the off (1.00 = priced right) · "
           "ROI backing the 3/1-20/1 ones at that price (2% comm, big outsiders left out - one 100/1 winner skews it) · only races where every runner had a 30-min price "
           f"({len(set(r[0] for r, o_ in zip(rows, ok) if o_)):,} races)",
           "  ALL RUNNERS: " + " | ".join(f"{g} {cell(goingg == g)}" for g in ("good", "soft", "heavy"))]
    for sec, items in cats.items():
        out.append(f"  {sec}:")
        for lab, m in items.items():
            out.append(f"    {lab:30} " + " | ".join(cell(m & (goingg == g)) for g in ("good", "soft", "heavy")))
    # trainers
    tids = np.array([r[6] or "" for r in rows])
    tr = []
    for t in set(tids):
        m = (tids == t) & ok
        if t and m.sum() >= 40:
            bb = m & (px30 >= 4) & (px30 <= 21)
            tr.append((won[m].sum() / q[m].sum(), t, int(m.sum()), int(won[m].sum()),
                       pl[bb].mean() if bb.sum() else 0.0))
    tr.sort(reverse=True)
    names = trainer_names or {}
    out.append("  TRAINERS (40+ runners here, all ground) - best and worst A/E:")
    for ae, t, k, w, roi in tr[:8]:
        out.append(f"    {names.get(t, t)[:28]:28} {w}/{k} won ({w / k:.0%}) · A/E {ae:.2f} · ROI 3/1-20/1 {roi:+.0%}")
    out.append("    ...")
    for ae, t, k, w, roi in tr[-4:]:
        out.append(f"    {names.get(t, t)[:28]:28} {w}/{k} won ({w / k:.0%}) · A/E {ae:.2f} · ROI 3/1-20/1 {roi:+.0%}")
    out.append(f"  years covered: {yr.min()}-{yr.max()} · ({time.time() - t0:.0f}s)")
    return "\n".join(out)
