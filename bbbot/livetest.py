"""LIVE paper test of the two LOCKED rules (from 17 Dec 2026). No money moves.

Runs inside the daily paper bot (bspbot, 10:55 until the last race): takes Betfair's BEST BACK price (what you could
actually get, not the last trade) for every GB/IRE win market 60, 30 and 10 minutes before the off, and logs:
  A) STEAMER: handicap hurdle (Betfair name has 'Hcap' and 'Hrd'), shortened 20%+ from 60 to 30 min, 3/1-20/1 at
     30 min -> paper bet at the 30-min best back price
  B) RULE 6 + money: jumps; won racing up with the pace two runs ago, held up/midfield and beaten last time;
     shortened 5%+ from 30 to 10 min, 3/1-20/1 at 10 min -> paper bet at the 10-min best back price
  C) STIFF-TRACK NOVICE (added 17 Dec): novice/maiden/beginners hurdle or chase (not a handicap) at one of Harry's 10
     Exeter-type tracks, horse has PLACED before at one of them, 3/1-20/1 at 30 min -> paper bet at the 30-min price
  D) PEDIGREE SAYS SHORTER (added 17 Dec, passed Exeter+Chepstow, 5 blind tracks and the 3 held-back ones): jumps race
     at one of the 10 stiff tracks; each runner's SIRE scored on its stock's record (wins vs expected, all tracks,
     before today, 20+ runs) in the same code, trip band and going group; rank the scored runners (4+) on that score
     and on the 30-min price; back any ranked 3+ places higher on pedigree than in the market, 3/1-20/1 at 30 min
  E) BEST PEDIGREE, NOVICE HURDLE (added 17 Dec): non-handicap novice / maiden / juvenile hurdle (4+ runners) at one
     of the 10 stiff tracks; back the runner with the best sire score (same scoring as D), 3/1-20/1 at 30 min
  G) FLAT-BRED, SHARP TRACKS (added 17 Dec, passed the blind check on Taunton/Stratford/Catterick): non-handicap
     novice / maiden / juvenile hurdle (4+ runners) at one of 17 sharp/tight tracks; runner's sire's stock ran 50%+ of
     their races on the Flat (before today, 20+ runs); 3/1-8/1 at 30 min
  F) SAME AS E AT THE 12 GALLOPING FLAT TRACKS (Ffos Las type), but only 3/1-8/1 at 30 min (Harry 17 Dec: bigger
     than 8/1 = connections don't fancy it). NOT proven: the galloping blind check of 3/1-20/1 failed; the 3/1-8/1
     band was picked after seeing it was the best band in all three tests - live is its only honest test
  H) PROMINENT, NO-LEADER RACE, SHARP TRACK (added 19 Dec): 8/1-20/1 at 30 min
  I) (20 Dec: now at 10am, no last-time-out winners - see rule_i_morning) TIME PICK, SIMILAR TRACKS (added 19 Dec): jumps race; each runner's best weight-adjusted time figure from its last
     5 timed runs at the SAME TRACK TYPE as today (stiff / galloping / sharp); back the quickest if 3s+ clear of the
     next, 20/1 or shorter at 30 min (backtest +13.5% on 904 test-track bets, +23.1% on 315 held-back)
Settled from the results (and Betfair SP) the next day. `bbbot livetest` prints the tally.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

log = logging.getLogger(__name__)
PACE, BACK = {"F", "P"}, {"M", "H"}
RULE_NAMES = {  # Harry 21 Dec: one clear name per live rule (shown first in every alert)
    "A": "🔥 handicap hurdle STEAMER",
    "B": "🎯 RULE 6 horse + backed late",
    "C": "⛰️ STIFF-TRACK NOVICE, placed at a stiff track",
    "D": "🧬 PEDIGREE says shorter (stiff tracks)",
    "E": "🌱 BEST PEDIGREE novice hurdler (stiff)",
    "F": "🏁 BEST PEDIGREE novice hurdler (galloping, 3/1-8/1)",
    "G": "⚡ FLAT-BRED novice hurdler, sharp track",
    "H": "🏃 PROMINENT in a NO-LEADER race, sharp track",
    "I": "⏱️ QUICKEST ON THE CLOCK at similar tracks (10am)",
    "J": "🪂 DNF in last 2 + PACE SUITS",
    "K": "💪 FITNESS PATTERN - back at the track it showed form",
}
MUTED = {"A"}  # Harry 22 Dec: still logged and tallied, but no Telegram alert (A lost on the test tracks in 2026)
RULE_I_ON = False  # Harry 20 Dec: rule I switched off - break-even over 2019-26 (walk-forward, 8,300 bets)
JUMPS = re.compile(r"\b(hrd|hurdle|chs|chase)\b", re.I)
WINDOWS = {"p60": (60, 52), "p30": (30, 24), "p10": (10, 6)}  # take the snapshot once, within (from, to) minutes


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)", "", str(name or "").lower()))


def ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS livepx (day TEXT, market_id TEXT, sel INTEGER, snap TEXT, price REAL,"
               " PRIMARY KEY (market_id, sel, snap))")
    db.execute("CREATE TABLE IF NOT EXISTS livetest (day TEXT, rule TEXT, market_id TEXT, sel INTEGER, horse TEXT,"
               " venue TEXT, race TEXT, start TEXT, p60 REAL, p30 REAL, p10 REAL, taken REAL,"
               " PRIMARY KEY (rule, market_id, sel))")
    if "score" not in {r[1] for r in db.execute("PRAGMA table_info(livetest)")}:  # 17 Dec: sire score (D/E/F)
        db.execute("ALTER TABLE livetest ADD COLUMN score REAL")
    if "tag" not in {r[1] for r in db.execute("PRAGMA table_info(livetest)")}:  # 19 Dec: rule I split (close / pace)
        db.execute("ALTER TABLE livetest ADD COLUMN tag TEXT")
    db.commit()


def is_hcap_hurdle(market_name: str) -> bool:
    n = market_name.lower()
    return ("hcap" in n or "handicap" in n) and ("hrd" in n or "hurdle" in n)


STIFF = {"Exeter", "Chepstow", "Carlisle", "Sandown", "Cheltenham", "Hexham", "Towcester", "Ascot", "Warwick",
         "Leicester"}
NOVICE = re.compile(r"\b(nov|novice|novices|mdn|maiden|beg|beginners?)\b", re.I)


GALLOP = {"Aintree", "Ayr", "Doncaster", "Haydock", "Huntingdon", "Newbury", "Newcastle", "Wincanton", "Worcester",
          "Ffos Las", "Wetherby", "Uttoxeter"}


SHARP = {"Bangor", "Cartmel", "Fakenham", "Fontwell", "Hereford", "Kempton", "Ludlow", "Market Rasen", "Musselburgh",
         "Newton Abbot", "Perth", "Plumpton", "Sedgefield", "Southwell", "Taunton", "Stratford", "Catterick"}


def sire_flat(db, day: str) -> dict:
    """sire -> share of its stock's runs (before `day`, all codes, from June 2014) that were on the Flat - rule G."""
    from .factors import code
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    agg: dict = {}
    for hid, typ in db.execute("SELECT ru.horse_id, ra.type FROM runs ru JOIN races2 ra USING(race_id)"
                               " WHERE ra.date >= '2014-06-01' AND ra.date < ? AND ru.horse_id IS NOT NULL", (day,)):
        s_ = sire.get(hid)
        if s_:
            a = agg.setdefault(s_, [0, 0])
            a[0] += 1
            a[1] += code(str(typ or "")) == "F"
    return {s_: a[1] / a[0] for s_, a in agg.items() if a[0] >= 20}


def is_stiff_novice(market_name: str, venue: str) -> bool:
    n = market_name.lower()
    return (venue in STIFF and bool(NOVICE.search(n)) and ("hcap" not in n and "handicap" not in n)
            and bool(JUMPS.search(n)))


def stiff_placed_names(db, day: str) -> set:
    """Normalised names of horses that have PLACED (top 3) over jumps at one of the 10 stiff tracks before `day`."""
    from .courses import _clean
    out = set()
    for horse, crs, pos in db.execute(
            "SELECT ru.horse, ra.course, ru.pos FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date < ? AND ru.pos BETWEEN 1 AND 3 AND (ru.nf IS NULL OR ru.nf = 0)", (day,)):
        if horse and _clean(str(crs or "")) in STIFF:
            out.add(norm(horse))
    return out


def rule6_names(db, day: str) -> set:
    """Normalised names of horses whose last two runs (before `day`) fit rule 6."""
    out = set()
    last: dict = {}
    for hid, horse, d, pos, nf, st in db.execute(
            "SELECT ru.horse_id, ru.horse, ra.date, ru.pos, ru.nf, ru.style FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= date(?, '-400 days') AND ra.date < ? ORDER BY ra.date, ra.off", (day, day)):
        sq = last.setdefault(hid, [])
        sq.append((horse, pos, nf, st))
        if len(sq) > 2:
            sq.pop(0)
    for hid, sq in last.items():
        if len(sq) < 2:
            continue
        (h1, p1, nf1, s1), (h2, p2, nf2, s2) = sq
        if p1 == 1 and not nf1 and s1 in PACE and s2 in BACK and not nf2 and p2 not in (None, 1):
            nm = norm(h2 or h1)
            if nm:
                out.add(nm)
    return out


def fetch_cards(api, day: str) -> list[dict]:
    """All of today's Pro racecards (paged - the plain call stops at 100)."""
    out, skip = [], 0
    try:
        while True:
            data = api._get("/v1/racecards/pro", date=day, limit=100, skip=skip)
            got = data.get("racecards") or []
            out += got
            skip += len(got)
            if not got or skip >= int(data.get("total") or 0):
                break
    except Exception:  # noqa: BLE001
        log.exception("livetest: racecards")
        if not out:
            out = api.racecards()
    return out


def sire_table(db, day: str) -> dict:
    """(sire, code, trip band, going group) -> [runs, wins, expected] over every jumps race before `day` (as the
    backtest: all tracks, field = runners on file, expected = 1/field)."""
    from .factors import code
    from .rules import _band, going_group
    sire = dict(db.execute("SELECT horse_id, sire FROM horsesire").fetchall())
    agg: dict = {}
    cur, rows, key = None, [], None

    def flush():
        if not rows or key is None:
            return
        fld = len(rows)
        if fld < 2:
            return
        for hid, pos, nf in rows:
            s_ = sire.get(hid)
            if not s_:
                continue
            a = agg.setdefault((s_,) + key, [0, 0, 0.0])
            a[0] += 1
            a[1] += 1 if (pos == 1 and not nf) else 0
            a[2] += 1 / fld
    for rid, typ, dist, going, hid, pos, nf in db.execute(
            "SELECT ra.race_id, ra.type, ra.dist, ra.going, ru.horse_id, ru.pos, ru.nf FROM runs ru JOIN races2 ra"
            " USING(race_id) WHERE ra.date >= '2014-06-01' AND ra.date < ? AND ru.horse_id IS NOT NULL"
            " ORDER BY ra.race_id", (day,)):
        if rid != cur:
            flush()
            cur, rows = rid, []
            c = code(str(typ or ""))
            key = (c, _band(dist or 0.0), going_group(going)) if c in ("H", "C", "B") else None
        rows.append((hid, pos, nf))
    flush()
    return agg


def card_dist(rc: dict) -> float:
    def f(x):
        try:
            return float(str(x).rstrip("fy"))
        except (TypeError, ValueError):
            return 0.0
    y = f(rc.get("distance_y") or rc.get("dist_y"))
    return round(y / 220, 1) if y else f(rc.get("distance_f") or rc.get("dist_f"))


def pedigree_races(db, cards: list[dict], agg: dict, flat: dict | None = None) -> list[dict]:
    """Today's jumps races at the 10 stiff tracks: {course, off (UTC datetime or None), scores {norm name: score}}."""
    from .courses import _clean
    from .factors import code
    from .rules import _band, going_group
    from .factors import race_type
    from .rules import NOVICE_TYPES
    out = []
    for rc in cards or []:
        crs = _clean(str(rc.get("course") or ""))
        c = code(str(rc.get("type") or ""))
        if crs not in STIFF | GALLOP | SHARP or c not in ("H", "C", "B"):
            continue
        key = (c, _band(card_dist(rc)), going_group(rc.get("going")))
        rname = str(rc.get("race_name") or "")
        hcap = "handicap" in rname.lower() or "h'cap" in rname.lower()
        nov_hrd = c == "H" and not hcap and race_type(rname.lower(), hcap) in NOVICE_TYPES
        shown = {}
        scores = {}
        flatsh = {}  # rule G: norm name -> (share of sire's stock runs on the Flat, display name)
        allrn = []  # every runner: (norm name, display name, sire)
        for rn in rc.get("runners") or []:
            s_ = None
            if rn.get("horse_id"):
                s_ = (db.execute("SELECT sire FROM horsesire WHERE horse_id=?", (rn["horse_id"],)).fetchone()
                      or [None])[0]
            s_ = s_ or rn.get("sire")
            allrn.append((norm(rn.get("horse")), re.sub(r"\s*\(.*?\)", "", str(rn.get("horse") or "")).strip(),
                          s_ or "?"))
            if flat and s_ and s_ in flat:
                flatsh[norm(rn.get("horse"))] = (flat[s_], re.sub(r"\s*\(.*?\)", "", str(rn.get("horse") or "")).strip())
            a = agg.get((s_,) + key) if s_ else None
            if a and a[0] >= 20:
                scores[norm(rn.get("horse"))] = (a[1] + 1) / (a[2] + 1)
                shown[norm(rn.get("horse"))] = re.sub(r"\s*\(.*?\)", "", str(rn.get("horse") or "")).strip()
        off = None
        try:
            off = datetime.fromisoformat(str(rc.get("off_dt")))
        except (TypeError, ValueError):
            pass
        out.append({"course": crs, "off": off, "scores": scores, "shown": shown, "nov_hrd": nov_hrd,
                    "stiff": crs in STIFF, "kind": "stiff" if crs in STIFF else "gallop" if crs in GALLOP else "sharp",
                    "flat": flatsh, "all": allrn,
                    "field": len(rc.get("runners") or []), "name": rname, "time": str(rc.get("off_time") or "")})
    return out


def rule_e_list(ped: list, stiff: bool = True) -> list[str]:
    """Today's best-pedigree runner in each rule E (stiff) or rule F (galloping) race - before prices."""
    lines = []
    for r in sorted((r for r in ped if r.get("nov_hrd") and r.get("field", 0) >= 4 and r["scores"]
                     and r.get("kind", "stiff") == ("stiff" if stiff else "gallop")),
                    key=lambda r: (r["off"] is None, r["off"] or 0)):
        ranked = sorted(r["scores"].items(), key=lambda kv: -kv[1])
        when = r["off"].strftime("%H:%M") if r["off"] else r.get("time") or "?"
        best = r["shown"].get(ranked[0][0], ranked[0][0])
        nxt = (f" (next {r['shown'].get(ranked[1][0], ranked[1][0])} {ranked[1][1]:.2f})" if len(ranked) > 1 else "")
        lines.append(f"  {r['course']} {when} · {best} - sire score {ranked[0][1]:.2f}{nxt}"
                     f" · {len(ranked)}/{r['field']} runners scored")
    return lines


def rule_g_list(ped: list) -> list[str]:
    """Today's flat-bred runners in the rule G races (sharp-track novice hurdles) - before prices."""
    lines = []
    for r in sorted((r for r in ped if r.get("kind") == "sharp" and r.get("nov_hrd") and r.get("field", 0) >= 4),
                    key=lambda r: (r["off"] is None, r["off"] or 0)):
        fb = sorted(((sh, nm) for sh, nm in (r.get("flat") or {}).values() if sh >= 0.5), reverse=True)
        if fb:
            when = r["off"].strftime("%H:%M") if r["off"] else r.get("time") or "?"
            lines.append(f"  {r['course']} {when} · " + ", ".join(f"{nm} ({sh:.0%} Flat)" for sh, nm in fb))
    return lines


def today_text(e: list, f: list, g: list | None = None) -> str:
    out = []
    if e:
        out.append("🌱 RULE E today - best pedigree, novice hurdles, STIFF tracks (paper bet if 3/1-20/1 at 30 min):")
        out += e
    if f:
        out.append("🏁 RULE F today - best pedigree, novice hurdles, GALLOPING tracks (paper bet if 3/1-8/1 at 30 min):")
        out += f
    if g:
        out.append("⚡ RULE G today - FLAT-BRED runners, novice hurdles, SHARP tracks (paper bet if 3/1-8/1 at 30 min):")
        out += g
    return "\n".join(out) if out else "No novice hurdles at the stiff, galloping or sharp tracks today."


def loose_styles(db, names: set) -> dict:
    """Harry 19 Dec rule H: norm name -> (times LED, average position, runs) over its last 6 runs with a style
    (last 2 years). Position: led 1, prominent 2, midfield 3, held up 4 - as the pace backtest."""
    from datetime import date as _d, timedelta as _td
    since = (_d.today() - _td(days=730)).isoformat()
    sty = {"F": 1, "P": 2, "M": 3, "H": 4}
    seen: dict = {}
    for horse, st in db.execute("SELECT r.horse, r.style FROM runs r JOIN races2 ra USING(race_id)"
                                " WHERE ra.date >= ? AND r.style IN ('F','P','M','H') ORDER BY ra.date DESC", (since,)):
        k = norm(horse)
        if k in names and len(seen.setdefault(k, [])) < 6:
            seen[k].append(sty[st])
    return {k: (v.count(1), sum(v) / len(v), len(v)) for k, v in seen.items() if len(v) >= 2}


def rule_h_pick(runners: dict, prices: dict, styles: dict) -> list:
    """Rule H for one race: runners {sel: name}, prices {sel: 30-min price} (runners still in the race), styles from
    loose_styles. Returns [(sel, price)] - PROMINENT racers at 8/1-20/1 in a race with NO NATURAL LEADER (no runner that
    led in 2+ of its last 6 runs). Needs 5+ runners and a known style for 60%+ of them (as the backtest)."""
    live = {s: n for s, n in runners.items() if prices.get(s)}
    if len(live) < 5:
        return []
    known = {s: styles[norm(n)] for s, n in live.items() if norm(n) in styles}
    if len(known) < max(4, 0.6 * len(live)):
        return []
    if any(led >= 2 for led, _a, _n in known.values()):
        return []
    return [(s, prices[s]) for s, (_led, avg, _n) in known.items() if avg < 2.5 and 9 < prices[s] <= 21]


def dnf_last2(db, names: set, day: str) -> dict:
    """Harry 20 Dec rule J: norm name -> True if it did NOT FINISH (fell / unseated / pulled up / refused...) in one of
    its last 2 JUMPS runs before today."""
    from .factors import code
    from datetime import date as _d, timedelta as _td
    since = (_d.fromisoformat(day) - _td(days=1095)).isoformat()
    seen: dict = {}
    for horse, pos, nf, typ in db.execute("SELECT r.horse, r.pos, r.nf, ra.type FROM runs r JOIN races2 ra USING(race_id)"
                                          " WHERE ra.date >= ? AND ra.date < ? ORDER BY ra.date DESC", (since, day)):
        k = norm(horse)
        if k not in names or code(str(typ or "")) not in ("H", "C"):
            continue
        v = seen.setdefault(k, [])
        if len(v) < 2:
            v.append(bool(nf) or pos is None)
    return {k: any(v) for k, v in seen.items()}


def fitness_pattern(v: list) -> tuple | None:
    """Rule K for one horse. v = its last 5 jumps runs, newest first: (place or None, lengths behind the winner, SP, course, field, day)."""
    from datetime import date as _d
    if len(v) < 4:
        return None
    last, before = v[0], v[1:4]
    bad = sum(1 for p_, ov, *_ in before if p_ is None or (ov is not None and float(ov) >= 20))
    p_, ov, sp, crs, fld, _dt = last
    try:
        stepped = p_ is not None and p_ > 1 and (p_ <= ((fld or 0) + 1) // 2 or (ov is not None and float(ov) <= 15))
        big = sp is not None and float(sp) >= 17
    except (TypeError, ValueError):
        return None
    if bad >= 2 and stepped and big:
        return crs, float(sp), len(v) >= 5 and (_d.fromisoformat(v[3][5]) - _d.fromisoformat(v[4][5])).days >= 60
    return None


def fitness_list(db, names: set, day: str) -> dict:
    """Harry 21 Dec rule K (passed 2016-25 + the locked 2026): norm name -> (course of its improved run, its SP then,
    bad patch began after a break) for horses whose last 5 jumps runs fit the FITNESS PATTERN: 2+ of the 3 runs
    before last pulled up / fell / beaten 20L+, then a clear step up last time (finished, didn't win, first half of
    the field or beaten 15L or less) at SP 16/1+. Today's race and track are checked at 30 min."""
    from .courses import _clean
    from .factors import code
    seen: dict = {}
    for horse, pos, nf, ovr, sp, crs, fld, typ, dt in db.execute(
            "SELECT r.horse, r.pos, r.nf, r.ovr, r.sp, ra.course, ra.field, ra.type, ra.date FROM runs r"
            " JOIN races2 ra USING(race_id) WHERE ra.date >= date(?, '-1500 days') AND ra.date < ?"
            " ORDER BY ra.date DESC", (day, day)):
        k = norm(horse)
        if k not in names or code(str(typ or "")) not in ("H", "C"):
            continue
        v = seen.setdefault(k, [])
        if len(v) < 5:
            v.append((None if (nf or pos is None) else int(pos), ovr, sp, _clean(str(crs or "")), fld, str(dt)[:10]))
    out = {}
    for k, v in seen.items():
        f = fitness_pattern(v)
        if f:
            out[k] = f
    return out


def rule_j_pick(runners: dict, prices: dict, styles: dict, dnf: dict) -> list:
    """Rule J for one jumps race (any track): a DNF in one of its last 2 jumps runs + today's pace SUITS it - PROMINENT
    in a race with NO NATURAL LEADER, or HELD UP with 2+ natural leaders (strong pace). 20/1 or shorter at 30 min.
    Same pace reading as rule H (5+ runners, a style for 60%+). Returns [(sel, price, 'prominent, no leader'|...)]."""
    live = {s: n for s, n in runners.items() if prices.get(s)}
    if len(live) < 5:
        return []
    known = {s: styles[norm(n)] for s, n in live.items() if norm(n) in styles}
    if len(known) < max(4, 0.6 * len(live)):
        return []
    leaders = sum(1 for led, _a, _n in known.values() if led >= 2)
    out = []
    for s, (led, avg, _n) in known.items():
        if not dnf.get(norm(live[s])) or not 1 < prices[s] <= 21 or led >= 2:
            continue
        if leaders == 0 and avg < 2.5:
            out.append((s, prices[s], "prominent, no leader"))
        elif leaders >= 2 and avg >= 3.3:
            out.append((s, prices[s], "held up, strong pace"))
    return out


def rule_i_pick(runners: dict, prices: dict, race: dict) -> list:
    """Rule I for one race: runners {sel: name}, prices {sel: 30-min price}, race from time_races (track type, trip,
    {norm name: horse_id}, figures, styles). Returns [(sel, price, gap secs, close, hot, pace)] - the quickest runner
    on its best SIMILAR-TRACK figure, 3s+ clear of the next, 20/1 or shorter. Needs 3+ live runners with a similar-track
    figure and a figure (any track) for half the field (as the backtest)."""
    live = {s: n for s, n in runners.items() if prices.get(s)}
    hid = {s: race["ids"].get(norm(n)) for s, n in live.items()}
    figs = {s: race["figs"].get(h) or [] for s, h in hid.items() if h}
    anyf = {s: min(f[0] for f in v) for s, v in figs.items() if v}
    if len(anyf) < max(3, len(live) / 2):
        return []
    sim = {s: min((f for f in v if f[1] == race["g"]), key=lambda f: f[0]) for s, v in figs.items()
           if any(f[1] == race["g"] for f in v)}
    if len(sim) < 3:
        return []
    o = sorted(sim, key=lambda s: sim[s][0])
    gap = (sim[o[1]][0] - sim[o[0]][0]) * race["dist"]
    s0 = o[0]
    if gap < 3 or not (1 < prices[s0] <= 21):
        return []
    cls = {s: race["sty"][h] for s, h in hid.items() if h in race["sty"]}  # 1 = natural leader, 2 = not
    pace = "unknown"
    if len(cls) >= max(4, 0.6 * len(live)):
        nl = sum(1 for c in cls.values() if c == 1)
        pace = "strong" if nl >= 2 else "steady" if nl == 1 else "no leader"
    return [(s0, prices[s0], gap, sim[s0][2], sim[s0][3], pace)]


def time_races(db, cards: list[dict], day: str) -> list[dict]:
    """Today's jumps races (hurdles + chases) for rule I: {course, off, g, dist, ids, figs, sty}."""
    from .courses import _clean, group
    from .factors import code
    from .rules import time_figs_today
    races = []
    for rc in cards or []:
        if code(str(rc.get("type") or "")) not in ("H", "C"):
            continue
        crs = _clean(str(rc.get("course") or ""))
        off = None
        try:
            off = datetime.fromisoformat(str(rc.get("off_dt")))
        except (TypeError, ValueError):
            pass
        ids = {norm(rn.get("horse")): rn.get("horse_id") for rn in rc.get("runners") or [] if rn.get("horse_id")}
        races.append({"course": crs, "off": off, "g": group(crs, "Hurdle"), "dist": card_dist(rc), "ids": ids})
    hids = {h for r in races for h in r["ids"].values()}
    if not hids:
        return []
    figs = time_figs_today(db, hids, day)
    since = (datetime.fromisoformat(day) - timedelta(days=730)).date().isoformat()
    sty: dict = {}
    for h, st in db.execute("SELECT ru.horse_id, ru.style FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ?"
                            " AND ru.style IN ('F','P','M','H') ORDER BY ra.date DESC", (since,)):
        if h in hids and len(sty.setdefault(h, [])) < 6:
            sty[h].append(st)
    sty1 = {h: (1 if v.count("F") >= 2 else 2) for h, v in sty.items() if len(v) >= 2}
    for r in races:
        r["figs"], r["sty"] = figs, sty1
    return [r for r in races if r["dist"]]


class LiveTest:
    def __init__(self, db, note, day: str, markets: list[dict], cards: list[dict] | None = None):
        self.db, self.note, self.day = db, note, day
        ensure(db)
        self.markets = markets
        self.watched = False
        try:
            self.r6 = rule6_names(db, day)
        except Exception:  # noqa: BLE001
            log.exception("livetest: rule 6 list")
            self.r6 = set()
        try:
            self.stiffp = stiff_placed_names(db, day)
        except Exception:  # noqa: BLE001
            log.exception("livetest: stiff-placed list")
            self.stiffp = set()
        self.ped: list = []
        if cards:
            try:
                self.ped = pedigree_races(db, cards, sire_table(db, day), sire_flat(db, day))
                log.info("livetest: rule D - %d stiff-track jumps races with pedigree scores", len(self.ped))
            except Exception:  # noqa: BLE001
                log.exception("livetest: rule D pedigree")
            e, f, g = rule_e_list(self.ped), rule_e_list(self.ped, stiff=False), rule_g_list(self.ped)
            if (e or f or g) and not db.execute("SELECT 1 FROM livepx WHERE day=? LIMIT 1", (day,)).fetchone():
                try:  # once a day (not again if the bot is restarted mid-day)
                    self.note.send(today_text(e, f, g))
                except Exception:  # noqa: BLE001
                    log.exception("livetest: rule E list")
        self.hsty: dict = {}  # Harry 19 Dec rule H: running styles for the jumps races at the sharp tracks
        try:
            from .courses import _clean, group
            hm = [m for m in markets if JUMPS.search(m.get("name") or "")
                  and group(_clean(str(m.get("venue") or "")), "Hurdle") == "sharp"]
            self.hsty = loose_styles(db, {norm(nm) for m in hm for nm in m["runners"].values()})
            self.h_markets = {m["market_id"] for m in hm}
            log.info("livetest: rule H - %d jumps races at sharp tracks, %d runners with a style", len(hm), len(self.hsty))
        except Exception:  # noqa: BLE001
            log.exception("livetest: rule H styles")
            self.h_markets = set()
        self.jsty: dict = {}  # Harry 20 Dec rule J: styles + DNF-in-last-2 for EVERY jumps race (any track)
        self.jdnf: dict = {}
        try:
            jm = [m for m in markets if JUMPS.search(m.get("name") or "")]
            jn = {norm(nm) for m in jm for nm in m["runners"].values()}
            self.jsty = loose_styles(db, jn)
            self.jdnf = dnf_last2(db, jn, day)
            self.j_markets = {m["market_id"] for m in jm}
            log.info("livetest: rule J - %d jumps races, %d runners with a style, %d with a DNF in the last 2",
                     len(jm), len(self.jsty), sum(self.jdnf.values()))
        except Exception:  # noqa: BLE001
            log.exception("livetest: rule J")
            self.j_markets = set()
        self.kfit: dict = {}  # Harry 21 Dec rule K: horses fitting the fitness pattern (jumps handicaps)
        try:
            km = [m for m in markets if JUMPS.search(m.get("name") or "")
                  and re.search(r"\b(hcap|handicap)\b", m.get("name") or "", re.I)]
            self.kfit = fitness_list(db, {norm(nm) for m in km for nm in m["runners"].values()}, day)
            self.k_markets = {m["market_id"] for m in km}
            log.info("livetest: rule K - %d jumps handicaps, %d horses fit the pattern", len(km), len(self.kfit))
        except Exception:  # noqa: BLE001
            log.exception("livetest: rule K")
            self.k_markets = set()
        self.irace: list = []  # Harry 19 Dec rule I: time figures for today's jumps races
        if cards and RULE_I_ON:
            try:
                self.irace = time_races(db, cards, day)
                log.info("livetest: rule I - %d jumps races with time figures", len(self.irace))
            except Exception:  # noqa: BLE001
                log.exception("livetest: rule I times")
        self.snaps: dict = {}
        for mid, sel, snap, px in db.execute("SELECT market_id, sel, snap, price FROM livepx WHERE day=?", (day,)):
            self.snaps[(mid, sel, snap)] = px
        self.done = {(r[0], r[1], r[2]) for r in db.execute("SELECT rule, market_id, sel FROM livetest WHERE day=?",
                                                            (day,))}
        self.taken_snap = {(m, s) for (m, _sel, s) in self.snaps}

    def register(self) -> None:
        """Tell the watchdog (livewatch) which races should get prices today."""
        from .livewatch import register
        register(self.db, self.day, self.markets)
        self.watched = True

    def due(self, now: datetime) -> dict:
        """{snap: [markets]} whose window is open now and not yet snapped."""
        out: dict = {}
        for m in self.markets:
            mins = (m["start"] - now).total_seconds() / 60
            for snap, (hi, lo) in WINDOWS.items():
                if lo < mins <= hi and (m["market_id"], snap) not in self.taken_snap:
                    out.setdefault(snap, []).append(m)
        return out

    def step(self, now: datetime, prices) -> None:
        due = self.due(now)
        if not due:
            return
        try:  # always commit - an error part-way must never leave a write open (it locked the DB on 17 Dec)
            self._step(due, prices)
        finally:
            self.db.commit()

    def _step(self, due: dict, prices) -> None:
        ids = sorted({m["market_id"] for ms in due.values() for m in ms})
        books = prices(ids)
        for snap, ms in due.items():
            for m in ms:
                b = books.get(m["market_id"]) or {}
                if b.get("inplay"):
                    continue
                if not b.get("runners"):  # Harry 22 Dec: no prices came back - try again next pass, don't tick it off
                    if b.get("status") == "CLOSED" and self.watched:  # abandoned: not a missed race
                        self.db.execute("UPDATE livemkt SET closed=1 WHERE market_id=?", (m["market_id"],))
                    continue
                for sel, (px, _size) in (b.get("runners") or {}).items():
                    self.snaps[(m["market_id"], sel, snap)] = px
                    self.db.execute("INSERT OR REPLACE INTO livepx VALUES (?,?,?,?,?)",
                                    (self.day, m["market_id"], sel, snap, px))
                self.taken_snap.add((m["market_id"], snap))
                checks = ((self._rule_a, {}), (self._rule_c, {}), (self._rule_d, {}), (self._rule_e, {}),
                          (self._rule_e, {"galloping": True}), (self._rule_g, {}), (self._rule_h, {}),
                          (self._rule_i, {}), (self._rule_j, {}), (self._rule_k, {})) if snap == "p30" else \
                    ((self._rule_b, {}),) if snap == "p10" else ()
                for fn, kw in checks:  # one rule failing must not stop the others
                    try:
                        fn(m, **kw)
                    except Exception:  # noqa: BLE001
                        log.exception("livetest: %s %s", fn.__name__, m.get("market_id"))

    def _log(self, rule: str, m: dict, sel: int, taken: float, score: float | None = None, tag: str | None = None) -> None:
        if (rule, m["market_id"], sel) in self.done:
            return
        g = lambda s: self.snaps.get((m["market_id"], sel, s))  # noqa: E731
        horse = m["runners"].get(sel, str(sel))
        self.db.execute("INSERT OR REPLACE INTO livetest (day, rule, market_id, sel, horse, venue, race, start, p60,"
                        " p30, p10, taken, score, tag) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (self.day, rule, m["market_id"], sel, horse, m["venue"], m["name"], m["start"].isoformat(),
                         g("p60"), g("p30"), g("p10"), taken, score, tag))
        self.done.add((rule, m["market_id"], sel))
        if rule in MUTED:
            log.info("livetest: rule %s (muted) %s %s @ %.2f", rule, m["venue"], horse, taken)
            return
        lab = RULE_NAMES[rule]
        when = m["start"].strftime("%H:%M")
        try:
            sc = ""
            if rule in ("J", "K"):
                sc = f" · {tag or ''}"
            elif score is not None and rule == "I":
                sc = f" · {score:.0f}s clear on time · {tag or ''}"
            elif score is not None and rule == "G":
                sc = f" · sire's stock {score:.0%} on the Flat"
            elif score is not None:
                sc = f" · sire score {score:.2f}{' (above 1.5)' if score > 1.5 else ''}"
                if 4 <= taken <= 11:
                    sc += " · in 3/1-10/1"
            trail = "" if rule == "I" else \
                f" (60m {g('p60') or '-'} → 30m {g('p30') or '-'} → 10m {g('p10') or '-'})"
            # Harry 21 Dec: make it obvious which rule it is - rule letter + name on its own line first
            self.note.send(f"🧪 RULE {rule} · {lab}\n{m['venue']} {when} · {horse}\npaper bet at {taken:.2f}{sc}{trail}")
        except Exception:  # noqa: BLE001
            log.exception("livetest note")

    def _rule_a(self, m: dict) -> None:
        if not is_hcap_hurdle(m["name"]):
            return
        for sel in m["runners"]:
            p60, p30 = self.snaps.get((m["market_id"], sel, "p60")), self.snaps.get((m["market_id"], sel, "p30"))
            if p60 and p30 and 4 <= p30 <= 21 and p60 / p30 >= 1.20:
                self._log("A", m, sel, p30)

    def _rule_c(self, m: dict) -> None:
        from .courses import _clean
        if not self.stiffp or not is_stiff_novice(m["name"], _clean(str(m.get("venue") or ""))):
            return
        for sel, horse in m["runners"].items():
            p30 = self.snaps.get((m["market_id"], sel, "p30"))
            if p30 and 4 <= p30 <= 21 and norm(horse) in self.stiffp:
                self._log("C", m, sel, p30)

    def _race_ped(self, m: dict):
        from .courses import _clean
        crs = _clean(str(m.get("venue") or ""))
        for r in self.ped:
            if r["course"] == crs and r["off"] is not None and abs((r["off"] - m["start"]).total_seconds()) <= 300:
                return r
        return None

    def _rule_d(self, m: dict) -> None:
        if not self.ped:
            return
        r = self._race_ped(m)
        if not r or not r.get("stiff", True):  # rule D: the 10 stiff tracks only (blind-tested there)
            return
        rows = []
        for sel, horse in m["runners"].items():
            sc = r["scores"].get(norm(horse))
            p30 = self.snaps.get((m["market_id"], sel, "p30"))
            if sc is not None and p30 and p30 > 1:
                rows.append((sel, sc, p30))
        if len(rows) < 4:
            return
        ped_rank = {sel: k for k, (sel, _s, _p) in enumerate(sorted(rows, key=lambda x: -x[1]), 1)}
        mkt_rank = {sel: k for k, (sel, _s, _p) in enumerate(sorted(rows, key=lambda x: x[2]), 1)}
        for sel, sc_, p30 in rows:
            if 4 <= p30 <= 21 and mkt_rank[sel] - ped_rank[sel] >= 3:
                self._log("D", m, sel, p30, sc_)

    def _rule_e(self, m: dict, galloping: bool = False) -> None:
        if not self.ped:
            return
        r = self._race_ped(m)
        if (not r or not r.get("nov_hrd") or r.get("field", 0) < 4
                or r.get("kind", "stiff") != ("gallop" if galloping else "stiff")):
            return
        rows = []
        for sel, horse in m["runners"].items():
            sc = r["scores"].get(norm(horse))
            if sc is not None:
                rows.append((sc, sel))
        if not rows:
            return
        best_sc, sel = max(rows)
        p30 = self.snaps.get((m["market_id"], sel, "p30"))
        if galloping:
            if p30 and 4 <= p30 <= 9:
                self._log("F", m, sel, p30, best_sc)
        elif p30 and 4 <= p30 <= 21:
            self._log("E", m, sel, p30, best_sc)

    def _rule_g(self, m: dict) -> None:
        if not self.ped:
            return
        r = self._race_ped(m)
        if not r or r.get("kind") != "sharp" or not r.get("nov_hrd") or r.get("field", 0) < 4:
            return
        for sel, horse in m["runners"].items():
            fs = (r.get("flat") or {}).get(norm(horse))
            p30 = self.snaps.get((m["market_id"], sel, "p30"))
            if fs and fs[0] >= 0.5 and p30 and 4 <= p30 <= 9:
                self._log("G", m, sel, p30, fs[0])

    def _rule_h(self, m: dict) -> None:
        """Harry 19 Dec: jumps race at a SHARP track with NO NATURAL LEADER - every PROMINENT racer at 8/1-20/1 at 30 min
        (backtest 2024-26: +38.5% on 428 test-track bets, +31.6% on 146 held-back)."""
        if m["market_id"] not in getattr(self, "h_markets", set()):
            return
        prices = {sel: self.snaps.get((m["market_id"], sel, "p30")) for sel in m["runners"]}
        for sel, px in rule_h_pick(m["runners"], prices, self.hsty):
            self._log("H", m, sel, px)

    def _rule_j(self, m: dict) -> None:
        """Harry 20 Dec: looks out of form (a DNF in one of its last 2 jumps runs) but today's pace suits it. Any jumps
        track, 20/1 or shorter at 30 min. Profile 2025-26 +52% (seen data); blind 2024 too thin (20 bets, +36%).
        Tag: set-up · track type · whether it's also a rule H bet."""
        if m["market_id"] not in getattr(self, "j_markets", set()):
            return
        from .courses import _clean, group
        prices = {sel: self.snaps.get((m["market_id"], sel, "p30")) for sel in m["runners"]}
        g_ = group(_clean(str(m.get("venue") or "")), "Hurdle") or "?"
        hset = {s for s, _p in rule_h_pick(m["runners"], prices, self.hsty)} \
            if m["market_id"] in getattr(self, "h_markets", set()) else set()
        for sel, px, setup in rule_j_pick(m["runners"], prices, self.jsty, self.jdnf):
            self._log("J", m, sel, px, tag=f"{setup} · {g_} track · {'also rule H' if sel in hset else 'not rule H'}")

    def _rule_k(self, m: dict) -> None:
        """Harry 21 Dec: FITNESS PATTERN back at the SAME track as its improved run. Jumps handicap, 20/1 or shorter
        at 30 min (settled at SP in the backtest: 2016-25 +17.9% / +17.1%, locked 2026 +78% / +4%)."""
        if m["market_id"] not in getattr(self, "k_markets", set()):
            return
        from .courses import _clean
        venue = _clean(str(m.get("venue") or ""))
        for sel, horse in m["runners"].items():
            f = self.kfit.get(norm(horse))
            px = self.snaps.get((m["market_id"], sel, "p30"))
            if not f or not px or not 1 < px <= 21 or f[0] != venue:
                continue
            tag = (f"last time {f[1] - 1:.0f}/1 here" + (" · after a break" if f[2] else "")
                   + (" · market noticed" if px <= f[1] / 2 else ""))
            self._log("K", m, sel, px, tag=tag)

    def _rule_i(self, m: dict) -> None:
        """Harry 19 Dec: quickest on its best similar-track time figure, 3s+ clear, 20/1 or shorter at 30 min."""
        if not RULE_I_ON or not JUMPS.search(m.get("name") or "") or not getattr(self, "irace", None):
            return
        from .courses import _clean
        crs = _clean(str(m.get("venue") or ""))
        race = next((r for r in self.irace if r["course"] == crs and r["off"] is not None
                     and abs((r["off"] - m["start"]).total_seconds()) <= 300), None)
        if not race:
            return
        prices = {sel: self.snaps.get((m["market_id"], sel, "p30")) for sel in m["runners"]}
        for sel, px, gap, close, hot, pace in rule_i_pick(m["runners"], prices, race):
            tag = (f"{'close' if close else 'not close'} · pace {pace} · "
                   + {3: "won its fast run", 1: "beaten by a horse that won again", 2: "winner didn't win again",
                      0: "winner not run since"}[hot])
            self._log("I", m, sel, px, gap, tag)

    def _rule_b(self, m: dict) -> None:
        if not JUMPS.search(m["name"]) or not self.r6:
            return
        for sel, horse in m["runners"].items():
            if norm(horse) not in self.r6:
                continue
            p30, p10 = self.snaps.get((m["market_id"], sel, "p30")), self.snaps.get((m["market_id"], sel, "p10"))
            if p30 and p10 and 4 <= p10 <= 21 and p30 / p10 >= 1.05:
                self._log("B", m, sel, p10)


RULE_A_TARGET = 100


def rule_a_sp(hist, bets: bool = False) -> str:
    """Harry 23 Dec: Rule A picked at 30 minutes but backed at BETFAIR SP, beside the 30-min price, on the same bets. The
    backtests say steamers drift back a bit near the off, so SP is the price it's judged on, after 100 bets."""
    db = hist.db
    ensure(db)
    rows = db.execute("SELECT day, market_id, sel, horse, venue, start, p60, taken FROM livetest WHERE rule='A' ORDER BY start").fetchall()
    if not rows:
        return "  RULE A AT SP: no bets logged yet"
    has = db.execute("SELECT 1 FROM sqlite_master WHERE name='bspall'").fetchone()
    sp = {(m, s): b for m, s, b in db.execute("SELECT b.market_id, b.sel, b.bsp FROM bspall b JOIN livetest l ON"
                                             " l.market_id = b.market_id AND l.sel = b.sel WHERE l.rule='A' AND b.bsp > 1")} if has else {}
    days, winners, done = {r[0] for r in rows}, set(), set()
    for d, rc in hist.races():
        if d in days:
            for rn in rc.get("runners") or []:
                done.add((d, norm(rn.get("horse"))))
                if str(rn.get("position") or "").strip() == "1":
                    winners.add((d, norm(rn.get("horse"))))
    n = w = pend = nosp = 0
    at_sp = at30 = exp = ratio = 0.0
    lines = []
    for d, m, sel, horse, venue, start, p60, taken in rows:
        k, b = (d, norm(horse)), sp.get((m, sel))
        head = f"  {str(start)[:16].replace('T', ' ')} {venue} {horse} · 60 min {p60 or 0:.2f} -> 30 min {taken:.2f} -> SP {f'{b:.2f}' if b else '?'}"
        if k not in done:  # no result yet (or it was taken out after 30 minutes)
            pend += 1
            lines.append(head + " · no result yet (or came out)")
            continue
        if not b:
            nosp += 1
            lines.append(head + " · no SP on file, not counted")
            continue
        won = k in winners
        n, w, exp, ratio = n + 1, w + won, exp + 1 / b, ratio + b / taken
        at_sp += (b - 1) * 0.98 if won else -1.0
        at30 += (taken - 1) * 0.98 if won else -1.0
        lines.append(head + (" · WON" if won else " · lost"))
    out = f"  RULE A AT SP (judged after {RULE_A_TARGET}): {n} of {RULE_A_TARGET} bets"
    if n:
        out += (f" · {w} won v {exp:.1f} expected · at SP {at_sp:+.1f} pts ({at_sp / n:+.0%}) · same bets at the 30-min price "
                f"{at30:+.1f} pts ({at30 / n:+.0%}) · SP on average {ratio / n - 1:+.0%} v the 30-min price")
    out += (f" · {pend} with no result yet (or came out)" if pend else "") + (f" · {nosp} with no SP on file" if nosp else "")
    return "\n".join([out] + (lines if bets else []))


def report(hist) -> str:
    db = hist.db
    ensure(db)
    rows = db.execute("SELECT day, rule, horse, venue, start, p60, p30, p10, taken FROM livetest ORDER BY start").fetchall()
    if not rows:
        return ("🧪 LIVE TEST (locked rules A steamer, B rule 6, C stiff-track novice, D pedigree says shorter, E best pedigree novice hurdle, F same at galloping tracks 3/1-8/1, G flat-bred at sharp tracks 3/1-8/1, H prominent in no-leader jumps races at sharp tracks 8/1-20/1, I quickest on the clock at similar tracks 3s+ clear): "
                "no paper bets yet.")
    days = {r[0] for r in rows}
    winners = set()
    for d, rc in hist.races():
        if d in days:
            for rn in rc.get("runners") or []:
                if str(rn.get("position") or "").strip() == "1":
                    winners.add((d, norm(rn.get("horse"))))
    out = ["🧪 LIVE TEST - locked rules, real best-back prices, no money · A = handicap hurdle steamer, "
           "B = rule 6 + backed 30->10 min, C = stiff-track novice placed at a stiff track, D = pedigree says shorter, "
           "E = best pedigree novice hurdle (stiff), F = same at galloping tracks, 3/1-8/1 only, "
           "G = flat-bred novice hurdler at a sharp track, 3/1-8/1, H = prominent racer in a no-leader jumps race at a "
           "sharp track, 8/1-20/1, I = quickest on the clock at similar tracks, 3s+ clear, 20/1 or shorter, "
           "J = DNF in last 2 jumps runs + today's pace suits (prominent/no leader, held up/strong), any jumps track, "
           "20/1 or shorter, K = fitness pattern (bad patch, then a clear step up at 16/1+) back at the same track, "
           "jumps handicap, 20/1 or shorter"]
    tally = {"A": [0, 0, 0.0, 0], "B": [0, 0, 0.0, 0], "C": [0, 0, 0.0, 0], "D": [0, 0, 0.0, 0],
             "E": [0, 0, 0.0, 0], "F": [0, 0, 0.0, 0],
             "G": [0, 0, 0.0, 0], "H": [0, 0, 0.0, 0], "I": [0, 0, 0.0, 0], "J": [0, 0, 0.0, 0], "K": [0, 0, 0.0, 0]}
    lines = []
    for d, rule, horse, venue, start, p60, p30, p10, taken in rows:
        res = None
        if any(x == d for x, _ in winners):
            res = (d, norm(horse)) in winners
        t = tally[rule]
        if res is None:
            t[3] += 1
            tag = "pending"
        else:
            t[0] += 1
            t[1] += int(res)
            t[2] += (taken - 1) * 0.98 if res else -1.0
            tag = "WON" if res else "lost"
        lines.append(f"  {rule} {start[:16].replace('T', ' ')} {venue} {horse} @ {taken:.2f} -> {tag}")
    for r, (n, w, pl, pend) in tally.items():
        roi = f"{pl / n:+.1%}" if n else "-"
        out.append(f"  rule {r}: {n} settled, {w} won, {pl:+.1f} pts (ROI {roi}){f' · {pend} pending' if pend else ''}")
    if tally["A"][0] or tally["A"][3]:
        out.append(rule_a_sp(hist))
    # Harry 17 Dec: pedigree bets split 3/1-8/1 vs 8/1-20/1 (is "over 8/1 = connections don't fancy it" right?)
    band = {}
    for d, rule, horse, venue, start, p60, p30, p10, taken in rows:
        if rule not in ("D", "E", "F") or not any(x == d for x, _ in winners):
            continue
        won = (d, norm(horse)) in winners
        t = band.setdefault((rule, "3/1-8/1" if taken <= 9 else "8/1-20/1"), [0, 0, 0.0])
        t[0] += 1
        t[1] += int(won)
        t[2] += (taken - 1) * 0.98 if won else -1.0
    # Harry 17 Dec: rule E split - sire score above 1.5, and score above 1.5 at 3/1-10/1 (backtest +32.5% / +33.4%)
    esplit = {"score above 1.5": [0, 0, 0.0], "score 1.5 or below": [0, 0, 0.0], "above 1.5 + 3/1-10/1": [0, 0, 0.0]}
    for d, rule, horse, venue, start, sc, taken in db.execute(
            "SELECT day, rule, horse, venue, start, score, taken FROM livetest WHERE rule='E'"):
        if sc is None or not any(x == d for x, _ in winners):
            continue
        won = (d, norm(horse)) in winners
        keys = ["score above 1.5" if sc > 1.5 else "score 1.5 or below"]
        if sc > 1.5 and taken <= 11:
            keys.append("above 1.5 + 3/1-10/1")
        for k in keys:
            t = esplit[k]
            t[0] += 1
            t[1] += int(won)
            t[2] += (taken - 1) * 0.98 if won else -1.0
    if any(v[0] for v in esplit.values()):
        out.append("  RULE E BY SIRE SCORE: " + " · ".join(
            f"{k} {n} bets {w} won {pl:+.1f}pts" for k, (n, w, pl) in esplit.items()))
    if band:
        out.append("  PEDIGREE RULES BY PRICE: " + " · ".join(
            f"{r} {b} {n} bets {w} won {pl:+.1f}pts" for (r, b), (n, w, pl) in sorted(band.items())))
    # Harry 19 Dec: rule I split by price, close / not close on the fast run, and today's pace
    isplit: dict = {}
    for d, horse, sc, taken, tag in db.execute("SELECT day, horse, score, taken, tag FROM livetest WHERE rule='I'"):
        if not any(x == d for x, _ in winners):
            continue
        won = (d, norm(horse)) in winners
        parts = [p.strip() for p in str(tag or "").split("·")]
        keys = ["up to 8/1" if taken <= 9 else "8/1-20/1"]
        keys += [p for p in parts[:2] if p]
        for k in keys:
            t = isplit.setdefault(k, [0, 0, 0.0])
            t[0] += 1
            t[1] += int(won)
            t[2] += (taken - 1) * 0.98 if won else -1.0
    jsplit: dict = {}  # Harry 20 Dec: rule J by set-up, track type, rule H overlap
    for d, horse, taken, tag in db.execute("SELECT day, horse, taken, tag FROM livetest WHERE rule='J'"):
        if not any(x == d for x, _ in winners):
            continue
        won = (d, norm(horse)) in winners
        for k in [p.strip() for p in str(tag or "").split("·") if p.strip()]:
            t = jsplit.setdefault(k, [0, 0, 0.0])
            t[0] += 1
            t[1] += int(won)
            t[2] += (taken - 1) * 0.98 if won else -1.0
    try:  # Harry 21 Dec: rule K - the REAL 10am price v the 30-min price it was bet at
        kk = db.execute("SELECT k.p10am, l.taken, k.size FROM k10am k JOIN livetest l ON l.day = k.day AND"
                        " l.market_id = k.market_id AND l.sel = k.sel AND l.rule = 'K'").fetchall()
        if kk:
            big = sum(1 for a, t, _s in kk if a and t and a > t)
            avg = sum(a / t for a, t, _s in kk if a and t) / len(kk)
            out.append(f"  RULE K 10am v 30 min: {len(kk)} bets · 10am price bigger in {big} ({big / len(kk):.0%}) · "
                       f"10am / 30-min price on average {avg:.2f} · typical £ at 10am "
                       f"{sorted(s_ for _a, _t, s_ in kk)[len(kk) // 2]:.0f}")
    except Exception:  # noqa: BLE001
        pass
    if jsplit:
        out.append("  RULE J SPLIT: " + " · ".join(f"{k} {n} bets {w} won {pl:+.1f}pts" for k, (n, w, pl) in jsplit.items()))
    if isplit:
        out.append("  RULE I SPLIT: " + " · ".join(f"{k} {n} bets {w} won {pl:+.1f}pts" for k, (n, w, pl) in isplit.items()))
    # Harry: also the tally at Exeter + Chepstow only
    sub = {"A": [0, 0, 0.0], "B": [0, 0, 0.0], "C": [0, 0, 0.0], "D": [0, 0, 0.0], "E": [0, 0, 0.0], "F": [0, 0, 0.0], "G": [0, 0, 0.0], "H": [0, 0, 0.0], "I": [0, 0, 0.0], "J": [0, 0, 0.0], "K": [0, 0, 0.0]}
    for d, rule, horse, venue, start, p60, p30, p10, taken in rows:
        if str(venue or "") not in ("Exeter", "Chepstow") or not any(x == d for x, _ in winners):
            continue
        won = (d, norm(horse)) in winners
        t = sub[rule]
        t[0] += 1
        t[1] += int(won)
        t[2] += (taken - 1) * 0.98 if won else -1.0
    out.append("  EXETER + CHEPSTOW only: " + " · ".join(
        f"{r} {n} bets {w} won {pl:+.1f}pts" for r, (n, w, pl) in sub.items()))
    return "\n".join(out + lines)


def all_runners_text(ped: list) -> str:
    """Harry 19 Dec: every runner in today's novice hurdles at the stiff / galloping / sharp tracks, with its sire, sire
    score (rule E/F scoring) and the share of the sire's stock runs on the Flat (rule G)."""
    out = []
    for r in sorted((r for r in ped if r.get("nov_hrd")), key=lambda r: (r["off"] is None, r["off"] or 0)):
        when = r["off"].strftime("%H:%M") if r["off"] else r.get("time") or "?"
        kind = {"stiff": "STIFF (rule E)", "gallop": "GALLOPING (rule F)", "sharp": "SHARP (rule G)"}.get(r.get("kind"), "")
        out.append(f"{r['course']} {when} · {r.get('name', '')[:50]} · {kind}")
        rows = []
        for key, nm, sire in r.get("all", []):
            sc = r["scores"].get(key)
            fl = (r.get("flat") or {}).get(key)
            rows.append((-(sc or 0), nm, sire, sc, fl))
        best = max((x[3] for x in rows if x[3] is not None), default=None)
        for _k, nm, sire, sc, fl in sorted(rows):
            tag = " <- best pedigree" if sc is not None and sc == best else ""
            tag += " <- FLAT-BRED" if fl and fl[0] >= 0.5 else ""
            out.append(f"   {nm[:24]:<24} sire {sire[:22]:<22} score {sc:.2f}" if sc is not None else
                       f"   {nm[:24]:<24} sire {sire[:22]:<22} score  -  ")
            out[-1] += f"  Flat {fl[0]:.0%}" if fl else "  Flat  -"
            out[-1] += tag
    return "\n".join(out) if out else "No novice hurdles at the stiff, galloping or sharp tracks today."


def lto_winners(db, hids: set, day: str) -> set:
    """horse_ids whose LAST run before `day` (any code, results on file) was a win."""
    hids = [h for h in hids if h]
    last: dict = {}
    for i in range(0, len(hids), 500):
        chunk = hids[i:i + 500]
        q = ",".join("?" * len(chunk))
        for h, pos, d in db.execute(f"SELECT ru.horse_id, ru.pos, ra.date FROM runs ru JOIN races2 ra USING(race_id) "
                                    f"WHERE ru.horse_id IN ({q}) AND ra.date < ?", (*chunk, day)):
            if h not in last or str(d) > last[h][0]:
                last[h] = (str(d), pos)
    return {h for h, (_d, pos) in last.items() if str(pos).split(".")[0] == "1"}


def rule_i_morning(db, note, day: str, markets: list[dict], cards: list[dict], prices, dry: bool = False) -> str:
    """Harry 20 Dec: RULE I AT 10am (paper). Backtest 2019-26 at the 10am Betfair price, no LTO winners: +5.3% on
    4,934 test-track bets, +6.2% on 1,674 held-back (+2.8% / +3.8% a tick worse). Jumps race; each runner's best
    weight-adjusted time at the SAME TRACK GROUP from its last 5 timed runs (past year); back the quickest if 3s+
    clear, 20/1 or shorter at 10am, and NOT a last-time-out winner. Logs the money available at the price."""
    from .courses import _clean
    races = time_races(db, cards, day)
    hids = {h for r in races for h in r["ids"].values()}
    lto = lto_winners(db, hids, day)
    jm = [m for m in markets if JUMPS.search(m.get("name") or "")]
    books = prices([m["market_id"] for m in jm]) if jm else {}
    lt = None if dry else LiveTest(db, note, day, markets, cards)
    out = [f"RULE I AT 10am - {day} · {len(races)} jumps races with time figures · {len(jm)} jumps markets"]
    for m in sorted(jm, key=lambda m: m["start"]):
        crs = _clean(str(m.get("venue") or ""))
        race = next((r for r in races if r["course"] == crs and r["off"] is not None
                     and abs((r["off"] - m["start"]).total_seconds()) <= 300), None)
        b = books.get(m["market_id"]) or {}
        if not race or b.get("inplay"):
            continue
        run = b.get("runners") or {}
        px = {sel: v[0] for sel, v in run.items()}
        for sel, p, gap, close, hot, pace in rule_i_pick(m["runners"], px, race):
            hid = race["ids"].get(norm(m["runners"].get(sel, "")))
            horse = m["runners"].get(sel, str(sel))
            size = run.get(sel, (0, 0))[1]
            when = m["start"].strftime("%H:%M")
            if hid in lto:
                out.append(f"  skip {m['venue']} {when} {horse} @ {p} - won last time out")
                continue
            tag = (f"{'close' if close else 'not close'} · pace {pace} · not LTO winner · "
                   f"£{size:.0f} available at {p} at 10am")
            out.append(f"  BET  {m['venue']} {when} {horse} @ {p} · {gap:.0f}s clear · {tag}")
            if lt is not None:
                lt.snaps[(m["market_id"], sel, "am")] = p
                lt._log("I", m, sel, p, gap, tag)
    # Harry 21 Dec: RULE K at 10am - record (no bet, no message) the REAL best-back price + money available for every
    # horse that fits the fitness pattern back at the same track, to compare with its 30-min price over the months
    try:
        db.execute("CREATE TABLE IF NOT EXISTS k10am (day TEXT, market_id TEXT, sel INTEGER, horse TEXT, venue TEXT,"
                   " start TEXT, p10am REAL, size REAL, PRIMARY KEY (day, market_id, sel))")
        km = [m for m in jm if re.search(r"\b(hcap|handicap)\b", m.get("name") or "", re.I)]
        kfit = lt.kfit if lt is not None else fitness_list(db, {norm(nm) for m in km for nm in m["runners"].values()},
                                                           day)
        for m in sorted(km, key=lambda m: m["start"]):
            b = books.get(m["market_id"]) or {}
            run = b.get("runners") or {}
            venue = _clean(str(m.get("venue") or ""))
            for sel, horse in m["runners"].items():
                f = kfit.get(norm(horse))
                if not f or f[0] != venue or sel not in run:
                    continue
                p, size = run[sel]
                out.append(f"  K10  {m['venue']} {m['start'].strftime('%H:%M')} {horse} · £{size:.0f} available at {p}"
                           f" at 10am (last time {f[1] - 1:.0f}/1 here) - recorded, the bet is decided at 30 min")
                if not dry:
                    db.execute("INSERT OR REPLACE INTO k10am VALUES (?,?,?,?,?,?,?,?)",
                               (day, m["market_id"], sel, horse, m["venue"], m["start"].isoformat(), p, size))
    except Exception:  # noqa: BLE001
        log.exception("rule K 10am capture")
    if lt is not None or not dry:
        db.commit()
    return "\n".join(out)


def review(hist, day: str) -> str:
    """Harry 21 Dec: go through a day's jumps results together. Per race: the predicted pace (same reading as rules
    H/J), the WINNER and 2nd with their price, running style, last 2 jumps runs (oldest first, F/U/P = didn't finish),
    days off, and any live-test bets in the race."""
    from datetime import date as _d
    from .courses import _clean, group
    from .factors import code
    db = hist.db
    rcs = [rc for d, rc in db.execute("SELECT day, raw FROM races WHERE day=? ORDER BY race_id", (day,))]
    import json as _j
    rcs = [_j.loads(r) if isinstance(r, str) else r for r in rcs]
    rcs = [rc for rc in rcs if code(str(rc.get("type") or "")) in ("H", "C")]
    if not rcs:
        return f"No jumps results on file for {day} yet - run: bbbot results --day {day} (fetches them), then this again."
    names = {norm(rn.get("horse") or "") for rc in rcs for rn in rc.get("runners") or []}
    sty = loose_styles(db, names)
    last: dict = {}
    for horse, pos, nf, typ, dt in db.execute(
            "SELECT r.horse, r.pos, r.nf, ra.type, ra.date FROM runs r JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= date(?, '-1095 days') AND ra.date < ? ORDER BY ra.date DESC", (day, day)):
        k = norm(horse)
        if k not in names or code(str(typ or "")) not in ("H", "C"):
            continue
        v = last.setdefault(k, [])
        if len(v) < 2:
            v.append(("P" if (nf or pos is None) else str(pos), str(dt)[:10]))
    bets: dict = {}
    for rule, horse, taken in db.execute("SELECT rule, horse, taken FROM livetest WHERE day=?", (day,)):
        bets.setdefault(norm(horse), []).append(f"{rule}@{taken:.1f}")
    S = lambda led, avg: "LEADS" if led >= 2 else "prominent" if avg < 2.5 else "midfield" if avg < 3.3 else "held up"  # noqa: E731
    out = [f"RESULTS REVIEW {day} - jumps · pace = natural leaders (led in 2+ of last 6) · last 2 = jumps runs, oldest "
           "first, P = didn't finish · off = days since last run · bets = our live-test paper bets"]
    rcs.sort(key=lambda r: (str(r.get("course")), str(r.get("off") or r.get("off_time") or "")))
    for rc in rcs:
        rn_ = rc.get("runners") or []
        known = [sty[norm(r.get("horse") or "")] for r in rn_ if norm(r.get("horse") or "") in sty]
        nl = sum(1 for led, _a, _n in known if led >= 2)
        if len(rn_) < 5 or len(known) < max(4, 0.6 * len(rn_)):
            pace = "pace unreadable"
        else:
            pace = "STRONG pace (2+ leaders)" if nl >= 2 else "ONE leader" if nl == 1 else "NO LEADER"
        crs = _clean(str(rc.get("course") or ""))
        out.append(f"\n{rc.get('off') or rc.get('off_time') or ''} {crs} ({group(crs, 'Hurdle') or '?'}) · "
                   f"{rc.get('type')} {rc.get('dist_f') or rc.get('dist') or ''} · {rc.get('class') or ''} · "
                   f"{len(rn_)} ran · {pace}")
        for rn in sorted(rn_, key=lambda r: int(str(r.get("position") or 99)) if str(r.get("position") or "").isdigit() else 99)[:2]:
            k = norm(rn.get("horse") or "")
            st = sty.get(k)
            l2 = last.get(k, [])
            form = "-".join(p for p, _dt in reversed(l2)) or "no jumps runs"
            off = (_d.fromisoformat(day) - _d.fromisoformat(l2[0][1])).days if l2 else None
            out.append(f"   {rn.get('position')}. {rn.get('horse')} {rn.get('sp') or ''} · "
                       f"{S(st[0], st[1]) if st else 'style unknown'} · last 2: {form}"
                       f"{f' · off {off}d' if off is not None else ''}"
                       f"{' · BETS ' + ', '.join(bets[k]) if k in bets else ''}")
        ours = [f"{r.get('horse')} ({', '.join(bets[norm(r.get('horse') or '')])}, {r.get('position')})"
                for r in rn_ if norm(r.get("horse") or "") in bets
                and str(r.get("position") or "") not in ("1", "2")]
        if ours:
            out.append("   our other bets: " + "; ".join(ours))
    return "\n".join(out)


def preview_k(db, cards: list[dict], day: str) -> str:
    """Harry 21 Dec: tomorrow's RULE K candidates from the racecards (form only - the bet is still decided at 30 min,
    20/1 or shorter). Jumps handicaps; horses that fit the fitness pattern and run at the SAME track as their
    improved run."""
    from .courses import _clean
    from .factors import code
    rows = []
    for rc in cards:
        typ = str(rc.get("type") or "")
        name = str(rc.get("race_name") or "")
        if code(typ) not in ("H", "C") or not re.search(r"\b(hcap|handicap)\b", name, re.I):
            continue
        rows.append(rc)
    names = {norm(r.get("horse") or "") for rc in rows for r in rc.get("runners") or []}
    fit = fitness_list(db, names, day)
    out = [f"RULE K PREVIEW {day} - fitness pattern, back at the track of its improved run (bet decided at 30 min, "
           f"20/1 or shorter, settled at SP) · {len(rows)} jumps handicaps checked"]
    for rc in sorted(rows, key=lambda r: (str(r.get("off_time") or r.get("off") or ""), str(r.get("course")))):
        crs = _clean(str(rc.get("course") or ""))
        for r in rc.get("runners") or []:
            f = fit.get(norm(r.get("horse") or ""))
            if f and f[0] == crs:
                out.append(f"  {rc.get('off_time') or rc.get('off') or ''} {crs} · {r.get('horse')} · improved run here "
                           f"last time at {f[1] - 1:.0f}/1{' · after a break' if f[2] else ''}")
    if len(out) == 1:
        out.append("  none")
    return "\n".join(out)


def health(db, since: str = "2026-12-17") -> str:
    """Harry 22 Dec 'we should be getting way more bets': did the bot get its prices each day, and how close do the
    handicap hurdlers come to Rule A's 20%? Races from the results (races2), prices from livepx."""
    from .factors import code
    ensure(db)
    db.execute("CREATE TABLE IF NOT EXISTS bspall (day TEXT, market_id TEXT, sel INTEGER, horse TEXT, venue TEXT,"
               " start TEXT, bsp REAL, PRIMARY KEY (market_id, sel))")
    race_of, races = {}, {}
    for rid, d, typ, hcap, horse in db.execute(
            "SELECT ra.race_id, ra.date, ra.type, ra.hcap, ru.horse FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= ?", (since,)):
        c = code(str(typ or ""))
        race_of[(str(d)[:10], norm(horse))] = rid
        races[rid] = (str(d)[:10], c != "F", c == "H" and bool(hcap))
    name = {(m, s): (d, norm(h)) for d, m, s, h in db.execute(
        "SELECT day, market_id, sel, horse FROM bspall WHERE day >= ?", (since,))}
    for d, m, s, h in db.execute("SELECT day, market_id, sel, horse FROM livetest WHERE day >= ?", (since,)):
        name.setdefault((m, s), (d, norm(h)))
    px: dict = {}
    seen: dict = {}  # snap -> day -> markets priced
    m2r: dict = {}
    for d, m, s, snap, p in db.execute("SELECT day, market_id, sel, snap, price FROM livepx WHERE day >= ?", (since,)):
        px.setdefault((d, m, s), {})[snap] = p
        seen.setdefault(snap, {}).setdefault(d, set()).add(m)
        rid = race_of.get(name.get((m, s)))
        if rid:
            m2r[m] = rid
    bets: dict = {}
    for d, r in db.execute("SELECT day, rule FROM livetest WHERE day >= ?", (since,)):
        bets.setdefault(d, []).append(r)
    out = ["LIVE BOT HEALTH - did it get its prices? (races = GB/IRE results on file, all codes)"]
    tot = {k: 0 for k in ("hr", "hp", "band", 10, 15, 20)}
    for d in sorted({v[0] for v in races.values()} | {k[0] for k in px}):
        rr = [v for v in races.values() if v[0] == d]
        n = {s: len(seen.get(s, {}).get(d, ())) for s in WINDOWS}
        hh = {r for r, v in races.items() if v[0] == d and v[2]}
        ok = {m for m, r in m2r.items() if r in hh and m in seen.get("p60", {}).get(d, ())
              and m in seen.get("p30", {}).get(d, ())}
        mv = [v["p60"] / v["p30"] for (d_, m, _s), v in px.items()
              if d_ == d and m in ok and v.get("p60") and v.get("p30") and 4 <= v["p30"] <= 21]
        cnt = {t: sum(x >= 1 + t / 100 - 1e-9 for x in mv) for t in (10, 15, 20)}
        for k, v in (("hr", len(hh)), ("hp", len({m2r[m] for m in ok})), ("band", len(mv)), *cnt.items()):
            tot[k] += v
        out.append(f"\n{d}: {len(rr)} races ({sum(v[1] for v in rr)} jumps) · priced at 60m {n['p60']}, 30m {n['p30']}, "
                   f"10m {n['p10']} · bets: {' '.join(sorted(bets.get(d, []))) or 'none'}")
        out.append(f"   handicap hurdles: {len(hh)}, with both prices {len({m2r[m] for m in ok})} · 3/1-20/1 runners "
                   f"{len(mv)} · shortened 10%+ {cnt[10]}, 15%+ {cnt[15]}, 20%+ (Rule A) {cnt[20]}")
    out.append(f"\nTOTAL handicap hurdles {tot['hr']}, with both prices {tot['hp']} · 3/1-20/1 runners {tot['band']} · "
               f"shortened 10%+ {tot[10]}, 15%+ {tot[15]}, 20%+ {tot[20]}")
    try:
        hh25 = {(str(d)[:10], norm(h)) for d, t, h in db.execute(
            "SELECT ra.date, ra.type, ru.horse FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= '2025-01-01'"
            " AND ra.date < '2026-01-01' AND ra.hcap = 1") if code(str(t or "")) == "H"}
        k = up = 0
        for d, nm, p60, p30 in db.execute(
                "SELECT day, name, p60, p30 FROM bfhist WHERE day >= '2025-01-01' AND day < '2026-01-01' AND won >= 0"
                " AND p30 >= 4 AND p30 <= 21 AND a30 <= 15 AND p60 > 1 AND a60 <= 15"):
            if (d, norm(nm)) in hh25:
                k += 1
                up += p60 / p30 >= 1.20
        if k:
            out.append(f"BACKTEST 2025, handicap hurdlers 3/1-20/1 on LAST-TRADED prices: {up} of {k} shortened 20%+ "
                       f"({up / k:.1%})" + (f" v live on best-back prices {tot[20] / tot['band']:.1%}" if tot["band"] else ""))
    except Exception:  # noqa: BLE001 - no Betfair history here
        pass
    return "\n".join(out)
