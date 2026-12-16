"""Daily value list: our own odds for every GB/IRE jumps runner vs the best bookie price.

Rule (from the exam on unseen 2026 races): back when the bookie price is at least 10% bigger than our price,
and only between 5.0 and 20.0 (4/1 - 19/1) - shorter had no edge, 20/1+ lost. TEST: logged, settled vs the
price we saw and vs BSP. Not a bet."""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

from .factors import code, factors_for
from .history import _f, bookie_prices, stats
from .miner import _ctx
from .tissue import _prev_runs, _target

GAP = 1.10
LO, HI = 5.0, 20.0


def load(base: Path, name: str | None = None) -> dict | None:
    from .valuetest import MODEL_FILE
    f = base / (name or MODEL_FILE)
    if not f.exists():
        return None
    m = json.loads(f.read_text())
    m["idx"] = {t: i for i, t in enumerate(m["tokens"])}
    return m


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 0.98)
    return math.log(p / (1 - p))


def day_plan(cards: list[dict]) -> dict:
    """Which meetings each trainer and jockey is at that day (from the declarations) - for the jockey pecking order."""
    tr: dict = {}
    jk: dict = {}
    for rc in cards:
        for rn in rc.get("runners") or []:
            if rn.get("trainer_id"):
                tr.setdefault(rn["trainer_id"], set()).add(rc.get("course"))
            if rn.get("jockey_id"):
                jk.setdefault(rn["jockey_id"], set()).add(rc.get("course"))
    return {"trainer": tr, "jockey": jk}


def price_race(hist, model: dict, rc: dict, day: str, plan: dict | None = None) -> list[dict]:
    """Our odds for every runner in one race (form odds sum to 100%, then blended with the bookie price)."""
    runners = [rn for rn in rc.get("runners") or [] if rn.get("horse_id")]
    wts = [w for w in (_f(r.get("lbs")) for r in runners) if w]
    c = code(str(rc.get("type") or ""))
    rows = []
    from .factors import usual_style
    targets = []
    for rn in runners:
        t = _target(rc, rn, len(runners), wts, day)
        t["race_id"] = rc.get("race_id")
        t["sire"] = rn.get("sire")  # live: the card's sire (backtest: looked up in horsesire)
        t["field_sires"] = [(x.get("horse_id"), x.get("sire")) for x in runners]
        targets.append((rn, t, _prev_runs(hist.db, t["horse_id"], t["date"])))
    # the field's usual styles - the pace setup the backtest reads from pstyle (no result exists yet)
    pace = {t["horse_id"]: st for _rn, t, prev in targets if (st := usual_style(prev))}
    for rn, t, prev in targets:
        best, bookie = max(bookie_prices(rn.get("odds")), default=(None, ""))
        t["pace_styles"] = pace
        if plan is not None:
            t["day_plan"] = plan
        f = factors_for(hist.db, t, prev)
        f.update(_ctx(t, best or 0.0, c))
        contrib = [(model["w"][model["idx"][f"{k} = {v}"]], f"{k} = {v}") for k, v in f.items()
                   if v is not None and f"{k} = {v}" in model["idx"]]
        s = sum(c for c, _ in contrib)
        rows.append({"horse_id": t["horse_id"], "horse": rn.get("horse"), "s": s, "price": best, "bookie": bookie,
                     "contrib": contrib, "toks": [f"{k} = {v}" for k, v in f.items() if v is not None]})
    if not rows:
        return []
    # why: factors that set this horse apart from the others in the race (shared ones explain nothing)
    share: dict = {}
    for r in rows:
        for _c, tok in r["contrib"]:
            share[tok] = share.get(tok, 0) + 1
    for r in rows:
        own = [(c * (1 - share[tok] / len(rows)), tok) for c, tok in r["contrib"] if share[tok] < len(rows)]
        pos = sorted((x for x in own if x[0] > 0.02), reverse=True)[:3]
        neg = sorted(x for x in own if x[0] < -0.02)[:2]
        r["why"] = [("✓", tok, math.exp(c)) for c, tok in pos] + [("✗", tok, math.exp(c)) for c, tok in neg]
    mx = max(r["s"] for r in rows)
    tot = sum(math.exp(r["s"] - mx) for r in rows)
    a, b, cc = model["blend"]
    for r in rows:
        r["form"] = math.exp(r["s"] - mx) / tot
        if r["price"]:
            z = a + b * _logit(1 / r["price"]) + cc * _logit(r["form"])
            r["ours"] = 1 / (1 + math.exp(-z))
        else:
            r["ours"] = None
    return rows


def todays(hist, api, model: dict | None, day: str) -> list[dict]:
    if not model:
        return []
    cards = api.racecards("tomorrow") if day > date.today().isoformat() else api.racecards()
    from . import pricelog  # every runner's price, the night before (first write wins)
    pricelog.snapshot(hist.db, cards, day, "night" if day > date.today().isoformat() else "morning")
    picks = []
    plan = day_plan(cards)
    for rc in cards:
        if str(rc.get("region", "")).upper() not in ("GB", "IRE") or code(str(rc.get("type") or "")) not in "HCB":
            continue
        for r in price_race(hist, model, rc, day, plan):
            if r["ours"] and r["price"] and LO <= r["price"] <= HI and r["ours"] * r["price"] >= GAP:
                name = str(rc.get("race_name") or "").lower()
                hcap = "handicap" in name or "h'cap" in name
                picks.append({**r, "race_id": rc.get("race_id"), "race": f"{rc.get('course')} {t24(rc.get('off_time'))}",
                              "cls": _cls_short(rc), "marks": markers(r, r["ours"] * r["price"] - 1),
                              "flags": flags(r),
                              "edge": r["ours"] * r["price"] - 1, "how": bet_type(len(rc.get("runners") or []), hcap),
                              # non-handicaps: model lost money there in the 2026 exam (Class 4 -30%) -> watch only
                              "watch": not hcap})
    picks.sort(key=lambda p: p["race"])
    return picks


def _cls_short(rc: dict) -> str:
    import re
    if str(rc.get("region", "")).upper() == "IRE":
        return "IRE"
    m = re.search(r"(\d)", str(rc.get("race_class") or ""))
    return f"C{m.group(1)}" if m else ""


# From the 2026 exam ("who gets backed"): picks with these were backed hard by the off far more often than the
# 39% average, checked on the half of the year they weren't found on - so being on early pays most here.
MARKERS = (("lowest mark", lambda tok: tok.startswith("plateau") and "falling" in tok),
           ("dropped 5lb+", lambda tok: "mark dropped since poor runs = dropped" in tok),
           ("won this race last year", lambda tok: tok == "won this race last year = yes"))


# Harry's rules (2025-26 exam): a comeback flop from a horse that goes well fresh is a warning (our picks -37% at
# BSP); a comeback flop from a needs-a-run type is fine (+19%); on its winning mark after a HOT win +13% vs -9% cold.
FLAG_FLOP = "⚠️ flopped on comeback, has won fresh"
FLAGS = ((FLAG_FLOP, "COMEBACK FLOP LTO × fresh record = has WON fresh"),
         ("✅ needs a run - 2nd run back", "COMEBACK FLOP LTO × fresh record = poor fresh, improved next time (needs a run)"),
         ("🔥 on win mark, hot win", "WIN MARK × win race hot = below/on win mark, hot win"))


FLAG_CLAIMER = "🚩 inexperienced claimer"
# Harry's 14 Dec ideas (17:30 exam, our picks): big trip change -40% to -83% at BSP (~175), a fancied flop that was
# already fit after a poor run -62% (50), 2nd run back after a comeback where it never travelled -29% (166)
FLAG_TRIP = "⚠️ big trip change (4f+)"
FLAG_FITFLOP = "⚠️ flopped when fit, after a poor run"
FLAG_NOTRAV = "⚠️ 2nd run back, never travelled on comeback"


def _claimer_flag(toks: set) -> str | None:
    """🚩 a 7lb/10lb claimer with only 1-4 wins in 12 months (Harry; exam: A/E 0.66-0.71, our picks -16% to -67% at
    BSP). 'No wins ever' was NOT worse than its price - the market marks those down already."""
    t = next((x for x in toks if x.startswith("CLAIMER × jockey wins = ")), None)
    if t and ("7lb, 1-4 wins in 12m" in t or "10lb, 1-4 wins in 12m" in t):
        return f"{FLAG_CLAIMER} ({t.split(' = ', 1)[1]})"
    return None


def flags(r: dict) -> list[str]:
    toks = set(r.get("toks") or [])
    out = [lab for lab, tok in FLAGS if tok in toks]
    if any(x.startswith(("TRIP MOVE × evidence (same code) = drop 4f+", "TRIP MOVE × evidence (same code) = up 4f+"))
           for x in toks):
        out.append(FLAG_TRIP)
    if "FANCIED FLOP LTO × fitness = flop when fit, after a poor run" in toks:
        out.append(FLAG_FITFLOP)
    if "2ND RUN BACK × comeback run = poor, never travelled" in toks:
        out.append(FLAG_NOTRAV)
    cf = _claimer_flag(toks)
    if cf:
        out.append(cf)
    sj = next((x.split(" = ", 1)[1] for x in toks if x.startswith("STABLE JOCKEY pecking order × jockey = ")), "")
    if sj == "rarely rides for yard, strong":  # outside booking of a good jockey: our picks +74% / +47% at BSP
        out.append("✅ good jockey booked from outside the yard")
    if "FANCIED FLOP LTO × class move = down in class" in toks:  # our picks +118% / +109% at BSP (52)
        out.append("✅ fancied flop last time, dropping in class")
    return out


def markers(r: dict, edge: float) -> list[str]:
    toks = [tok for _c, tok in r.get("contrib") or []]
    out = ["edge 30%+"] if edge >= 0.30 else []
    out += [lab for lab, f in MARKERS if any(f(t) for t in toks)]
    return out


def t24(off) -> str:
    """Racecards give '1:25' for 13:25: jumps racing runs ~11:00-21:00, so 1-9 o'clock is afternoon/evening."""
    try:
        h, m = str(off or "").split(":")[:2]
        h = int(h)
        return f"{h + 12 if 1 <= h <= 9 else h:02d}:{int(m[:2]):02d}"
    except (ValueError, TypeError):
        return str(off or "")


def bet_type(field: int, hcap: bool) -> str:
    """From the each-way test on unseen 2026 races: 5-7 runners (2 places at ¼) the place half lost money;
    8+ runners it made money, and in 12+ handicaps (3-4 places at ¼) it beat the win half."""
    if field >= 12 and hcap:
        return "EW ★ (big handicap: place half the best part)"
    if field >= 9:
        return "EW"
    if field == 8:
        return "EW (8 declared: a non-runner makes it 2 places - then win only)"
    return "WIN only (under 8 runners)"


def _ensure(db, table: str = "valuepicks") -> None:
    db.execute(f"CREATE TABLE IF NOT EXISTS {table} (day TEXT, race_id TEXT, horse_id TEXT, horse TEXT, race TEXT,"
               " ours REAL, price REAL, bookie TEXT, watch INTEGER DEFAULT 0, PRIMARY KEY (day, horse_id))")
    cols = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
    if "watch" not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN watch INTEGER DEFAULT 0")
    if "cls" not in cols:  # C1..C7 / IRE - the BSP bot leaves Class 1-2 alone
        db.execute(f"ALTER TABLE {table} ADD COLUMN cls TEXT")
    if "flag" not in cols:  # Harry's flags, '|'-joined - the BSP bot skips comeback flops that have won fresh
        db.execute(f"ALTER TABLE {table} ADD COLUMN flag TEXT")
    db.commit()


def log(hist, picks: list[dict], day: str, table: str = "valuepicks") -> None:
    """First sighting wins: the price logged is the earliest one we saw (re-runs don't overwrite it)."""
    _ensure(hist.db, table)
    for p in picks:
        hist.db.execute(f"INSERT OR IGNORE INTO {table} (day, race_id, horse_id, horse, race, ours, price, bookie, watch,"
                        " cls, flag) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (day, p["race_id"], p["horse_id"], p["horse"], p["race"], p["ours"], p["price"], p["bookie"],
                         int(bool(p.get("watch"))), p.get("cls"), "|".join(p.get("flags") or []) or None))
    hist.db.commit()


def relog(hist, picks: list[dict], day: str, table: str = "valuepicks") -> None:
    """Replace any of today's rows that were logged at an exchange price with the bookie price now."""
    from .history import is_exchange
    _ensure(hist.db, table)
    for p in picks:
        old = hist.db.execute(f"SELECT bookie FROM {table} WHERE day=? AND horse_id=?", (day, p["horse_id"])).fetchone()
        if old and is_exchange(old[0]):
            hist.db.execute(f"DELETE FROM {table} WHERE day=? AND horse_id=?", (day, p["horse_id"]))
    hist.db.commit()
    log(hist, picks, day, table)


def _frac(p: float) -> str:
    return f"{p - 1:.0f}/1" if p >= 2 else f"{p:.2f}"


def text(picks: list[dict], when: str, model: dict | None) -> str:
    if not model:
        return "💷 Value list: no model yet - run valuefit"
    head = (f"💷 Value list {when} ({len(picks)}) – our odds vs best BOOKIE price (no exchanges), 10%+ bigger, "
            f"4/1-19/1. Prices move fast: bet at the price shown or not at all. TEST: logged, not a bet. "
            f"(model {model.get('fitted')})")
    bet = [p for p in picks if not p.get("watch")]
    watch = [p for p in picks if p.get("watch")]
    head = head.replace(f"({len(picks)})", f"({len(bet)} handicaps)")
    if not bet:
        lines = [head, "  none"]
    else:
        lines = [head]
    for p in bet:
        lines.append(f"• {p['race']} · {p['horse']} · ours {_frac(1 / p['ours'])} vs {p['price']:.2f} {p['bookie']}"
                     f" (+{p['edge']:.0%}) → {p.get('how', 'WIN')}")
        for mark, tok, x in p.get("why") or []:
            lines.append(f"    {mark} {tok} (×{x:.2f})")
    if watch:
        lines.append(f"\n👀 Non-handicaps – WATCH ONLY, the model lost money there in testing ({len(watch)}): "
                     + " · ".join(f"{p['race']} {p['horse']} {p['price']:.2f}" for p in watch))
    return "\n".join(lines)


def report(hist, table: str = "valuepicks", title: str = "💷 Value list") -> str:
    _ensure(hist.db, table)
    from .history import is_exchange
    # rows logged at an exchange price (before bookies-only, 9 Dec) don't count
    rows = [r for r in hist.db.execute(f"SELECT day, race_id, horse_id, price, bookie, horse, ours, cls FROM {table}"
                                      " WHERE COALESCE(watch, 0) = 0") if not is_exchange(r[4])]
    if not rows:
        return f"{title}: nothing logged yet"
    norm = lambda x: "".join(ch for ch in str(x or "").lower().split("(")[0] if ch.isalnum())  # noqa: E731
    res, by_name = {}, {}
    for d, rc in hist.races():
        for rn in rc.get("runners") or []:
            pos = str(rn.get("position") or "").strip()
            hit = (_f(rn.get("bsp")), pos == "1", _f(rn.get("sp_dec")), pos)
            res[(rc.get("race_id"), rn.get("horse_id"))] = hit
            by_name[(d, norm(rn.get("horse")))] = hit
    # settle on the RESULT (the feed's BSP is often blank); BSP stats only where a BSP exists. Non-runners drop out.
    settled = []
    for day, rid, hid, price, _bk, horse, ours, cls in rows:
        hit = res.get((rid, hid)) or by_name.get((day, norm(horse)))
        if not hit or not hit[3] or hit[3].upper() in ("NR", "RR"):
            continue
        bsp, won, sp, _pos = hit
        settled.append({"bsp": bsp, "won": won, "px": price, "sp": sp,
                        "edge": (price * ours - 1) if ours else None, "cls": cls})
    if not settled:
        return f"{title}: {len(rows)} logged, none settled yet"
    n = len(settled)
    w = sum(r["won"] for r in settled)
    roi_px = sum((r["px"] - 1) if r["won"] else -1 for r in settled) / n
    with_bsp = [r for r in settled if r["bsp"]]
    bsp_txt = ""
    if with_bsp:
        s = stats(with_bsp)
        bsp_txt = f" · at BSP {s['roi']:+.1%} · A/E vs BSP {s['ae']:.2f} ({len(with_bsp)} with a BSP)"
    with_sp = [r for r in settled if r["sp"]]
    moved = ""
    if with_sp:
        short = sum(r["sp"] < r["px"] for r in with_sp) / len(with_sp)
        drift = sum(r["sp"] > r["px"] for r in with_sp) / len(with_sp)
        bog = sum((max(r["px"], r["sp"]) - 1) if r["won"] else -1 for r in with_sp) / len(with_sp)
        moved = (f"\n   prices by the off: {short:.0%} shortened (we beat SP) · {drift:.0%} drifted · "
                 f"ROI with BOG {bog:+.1%}")
    pts = sum((r["px"] - 1) if r["won"] else -1 for r in settled)
    clv = ""
    if with_sp:  # beating the SP is the quick, low-noise sign of real value (results take months)
        avg = sum(r["px"] / r["sp"] for r in with_sp) / len(with_sp) - 1
        clv = f"\n   price logged vs SP: on average {avg:+.0%} bigger than the SP (above 0 = we beat the market)"

    def grp(lab, keep):
        g = [r for r in settled if keep(r)]
        if not g:
            return None
        gp = sum((r["px"] - 1) if r["won"] else -1 for r in g)
        return f"{lab} {len(g)} · {sum(r['won'] for r in g)} won · {gp:+.1f}pt"
    parts = [grp("edge 10-20%", lambda r: r["edge"] is not None and r["edge"] < 0.20),
             grp("20-30%", lambda r: r["edge"] is not None and 0.20 <= r["edge"] < 0.30),
             grp("30%+", lambda r: r["edge"] is not None and r["edge"] >= 0.30),
             grp("Class 1-2", lambda r: r["cls"] in ("C1", "C2"))]
    split = "\n   " + " | ".join(p for p in parts if p) if any(parts) else ""
    return (f"{title} so far: {n} settled · {w} won · {pts:+.1f}pt · ROI at the price logged {roi_px:+.1%}"
            + bsp_txt + moved + clv + split)


def results(hist, day: str, table: str = "valuepicks") -> str:
    """Every value-list horse for `day`, settled: where it finished, the price logged vs BSP/SP, and the P/L
    to 1pt win at the logged price (each-way rows also show what 1pt EW returned, standard terms)."""
    _ensure(hist.db, table)
    from .valuetest import ew_terms
    rows = hist.db.execute(f"SELECT race_id, horse_id, horse, race, price, bookie, COALESCE(watch, 0) FROM {table}"
                           " WHERE day=? ORDER BY race", (day,)).fetchall()
    if not rows:
        return f"Nothing logged for {day}."
    races, by_name = {}, {}
    norm = lambda x: "".join(ch for ch in str(x or "").lower().split("(")[0] if ch.isalnum())  # noqa: E731
    for d, rc in hist.races():
        if d == day:
            races[rc.get("race_id")] = rc
            for r in rc.get("runners") or []:
                by_name[norm(r.get("horse"))] = (rc, r)
    nrs = aband = 0
    from datetime import date as _date
    past = day < _date.today().isoformat()

    def _match(rid, hid, horse):
        rn = next((r for r in (races.get(rid) or {}).get("runners") or [] if r.get("horse_id") == hid), None)
        return rn or (by_name.get(norm(horse)) or (None, None))[1] or races.get(rid)

    meet = lambda race: str(race).rsplit(" ", 1)[0]  # noqa: E731  "Doncaster 12:21" -> "Doncaster"
    has_res = {meet(r[3]) for r in rows if _match(r[0], r[1], r[2])}
    lines, tot_w, tot_ew, n_w, n_ew, wins, places, unsettled = [
        f"{'🏇 FLAT' if table != 'valuepicks' else '💷'} Value list results {day} (1pt each)"], 0.0, 0.0, 0, 0, 0, 0, 0
    for rid, hid, horse, race, px, bk, watch in rows:
        rc = races.get(rid)
        rn = next((r for r in (rc or {}).get("runners") or [] if r.get("horse_id") == hid), None)
        if rn is None and norm(horse) in by_name:  # ids can differ between racecard and results feeds
            rc, rn = by_name[norm(horse)]
        pos = str((rn or {}).get("position") or "").strip()
        if (not rn and races.get(rid)) or pos.upper() in ("NR", "NON-RUNNER"):
            nrs += 1  # its race has a result but the horse isn't in it: a non-runner, stakes back
            lines.append(f"  🚫 {race} {horse} {px:.2f} – non-runner, void")
            continue
        if not rn and past and races and meet(race) not in has_res:
            aband += 1  # past day, results are in for other meetings but nothing for this one: abandoned
            lines.append(f"  🚫 {race} {horse} {px:.2f} – meeting abandoned, void")
            continue
        if not rn or not pos:
            unsettled += 1
            lines.append(f"  ⏳ {race} {horse} {px:.2f} – no result yet")
            continue
        name = str(rc.get("race_name") or "").lower()
        hcap = "handicap" in name or "h'cap" in name
        field = sum(str(r.get("position") or "").strip() not in ("", "NR") for r in rc.get("runners") or []) or len(rc["runners"])
        pl, fr = ew_terms([field], [hcap])
        pl, fr = int(pl[0]), float(fr[0])
        won = pos == "1"
        placed = pos.isdigit() and int(pos) <= pl
        win_pl = (px - 1) if won else -1.0
        bsp, sp = _f(rn.get("bsp")), _f(rn.get("sp_dec"))
        mark = "🏆" if won else "🥈" if placed else "❌"
        extra = ""
        if not watch:
            tot_w += win_pl
            n_w += 1
            wins += won
            places += placed
            if field >= 8:
                ew = win_pl + (((px - 1) * fr) if placed else -1.0)
                tot_ew += ew
                n_ew += 1
                extra = f" · EW {ew:+.2f}"
        tag = " (watch)" if watch else ""
        lines.append(f"  {mark} {race} {horse}{tag}: {pos}/{field} · took {px:.2f} {bk} · SP {sp or '-'} · BSP "
                     f"{bsp or '-'} · win {win_pl:+.2f}{extra}")
    if n_w:
        lines.append(f"\nBetting list: {n_w} bets · {wins} won · {places} placed · win P/L {tot_w:+.2f}pt "
                     f"(ROI {tot_w / n_w:+.0%})" + (f" · EW ones ({n_ew}) {tot_ew:+.2f}pt" if n_ew else ""))
    if nrs:
        lines.append(f"{nrs} non-runner(s) - void, not counted")
    if aband:
        lines.append(f"{aband} at abandoned meeting(s) - void, not counted")
    if unsettled:
        lines.append(f"{unsettled} without a result yet – results download at 17:30, or run again later")
    return "\n".join(lines)


def moves(hist, api, model: dict | None, day: str) -> str:
    """Every horse on the value list for `day`: our price, the price we logged, and the best bookie price now."""
    _ensure(hist.db)
    logged = {hid: (horse, race, px, bk, w) for hid, horse, race, px, bk, w in hist.db.execute(
        "SELECT horse_id, horse, race, price, bookie, COALESCE(watch, 0) FROM valuepicks WHERE day=?", (day,))}
    if not logged:
        return f"Nothing logged for {day}."
    now = {}
    if model:
        cards = api.racecards("tomorrow") if day > date.today().isoformat() else api.racecards()
        plan = day_plan(cards)
        for rc in cards:
            if not any(rn.get("horse_id") in logged for rn in rc.get("runners") or []):
                continue
            for r in price_race(hist, model, rc, day, plan):
                if r["horse_id"] in logged:
                    now[r["horse_id"]] = r
    lines = [f"💷 Value list {day}: our price · price logged · best bookie price now (↓ = shortened, market agrees)"]
    short = drift = 0
    for hid, (horse, race, px, bk, w) in sorted(logged.items(), key=lambda kv: kv[1][1]):
        r = now.get(hid)
        cur = r["price"] if r else None
        ours = f"{_frac(1 / r['ours'])}" if r and r.get("ours") else "-"
        if cur and px:
            mv = cur / px - 1
            arrow = "↓" if mv < -0.02 else "↑" if mv > 0.02 else "="
            short += mv < -0.02
            drift += mv > 0.02
            nowtxt = f"{cur:.2f} {arrow}{abs(mv):.0%}"
        else:
            nowtxt = "no price / non-runner"
        lines.append(f"{'👀 ' if w else ''}{race} · {horse} · ours {ours} · logged {px:.2f} {bk} · now {nowtxt}")
    if short + drift:
        lines.append(f"Shortened {short} · drifted {drift} · (shortening after we log = beating the market)")
    return "\n".join(lines)


def slip(value_picks: list[dict], core_picks: list[dict] | None = None, title: str = "🧾 BETTING SLIP") -> str:
    """Every bet for the night in one place, grouped by bookie: value list (handicaps) + GB core picks up to 20/1.
    Irish core picks go in a BSP section (Betfair). A horse on both lists appears once."""
    rows: dict = {}
    for p in value_picks or []:
        if p.get("watch"):
            continue
        how = "WIN" if p.get("how", "").startswith("WIN") else "EW"
        rows[(p["race"], p["horse"])] = {"bookie": p["bookie"] or "?", "price": p["price"], "key": p["horse"],
                                        "min": 1.10 / p["ours"], "how": how, "tag": "💷",
                                        "edge": p.get("edge"), "cls": p.get("cls"), "marks": p.get("marks") or [],
                                        "flags": p.get("flags") or []}
    bsp = []
    for p in core_picks or []:
        if p.get("band") == "Ireland":
            bsp.append(f"  {p['race']} {p['horse']}" + (" ⭐" if p.get("star") else ""))
            continue
        if not p.get("price") or p["price"] > 21:
            continue
        key = (p["race"], p["horse"])
        same = next((k for k, v in rows.items() if v.get("key") == p["horse"]), None)
        if same:
            rows[same]["tag"] += "🎯"
        else:
            rows[key] = {"bookie": p.get("bookie") or "?", "price": p["price"], "min": None, "how": "WIN",
                         "tag": "🎯⭐" if p.get("star") else "🎯"}
    if not rows and not bsp:
        return f"{title}: nothing tonight"
    out = [f"{title} · all tonight's bets by bookie ({len(rows)}) · 💷 value list · 🎯 core pick · "
           "min = still 10%+ over our price (skip below it) · +% = edge · C4/IRE = class · ⭐ = most likely to be "
           "backed by the off (edge 30%+, lowest mark, dropped 5lb+, won this race last year) - be on early · "
           "⚠️ flopped on its comeback but has won fresh = think twice (our picks -37% at BSP) · ✅ needs-a-run type "
           "second time back · 🔥 on its winning mark after a hot win · 🚩 inexperienced 7lb/10lb claimer (1-4 wins in 12m) · ✅ good jockey booked from outside the yard · "
           "✅ fancied flop last time, dropping in class"]
    from .bspbot import left_out, one_per_race
    vals = [{"race": race, "edge": r.get("edge"), "cls": r.get("cls"), "flag": "|".join(r.get("flags") or []),
             "_k": (race, horse)} for (race, horse), r in rows.items() if r.get("min")]
    for v in one_per_race(vals):
        rows[v["_k"]]["out"] = left_out(v)
    by_bk: dict = {}
    for (race, horse), r in rows.items():
        by_bk.setdefault(r["bookie"], []).append((race, horse, r))
    for bk, items in sorted(by_bk.items(), key=lambda kv: -len(kv[1])):
        out.append(f"{bk} ({len(items)})")
        for race, horse, r in sorted(items, key=lambda x: x[0]):
            mn = f" (min {r['min']:.2f})" if r["min"] else ""
            extra = (f" · +{r['edge']:.0%}" if r.get("edge") is not None else "") + (f" · {r['cls']}" if r.get("cls") else "")
            star = (" ⭐ " + ", ".join(r["marks"])) if r.get("marks") else ""
            star += "".join(f" · {fl}" for fl in r.get("flags") or [])
            skip = f" · ⏭️ bot skips: {r['out']}" if r.get("out") else ""
            out.append(f"  {r['tag']} {race} {horse} {r['price']:.2f}{mn} {r['how']}{extra}{star}{skip}")
    if bsp:
        out.append(f"Betfair BSP – Irish core picks ({len(bsp)})")
        out += bsp
    return "\n".join(out)


def past_day(hist, api, model: dict, day: str) -> str:
    """What the CURRENT model + rules would have listed on a past `day`, with the results. Racecards are
    re-fetched (Racing API Pro). Price: the night-before price we logged where the horse was on the list,
    otherwise the card's bookie price now (nearer the off, so shorteners can drop out). For checking snags."""
    from .bspbot import left_out
    cards, skip = [], 0
    while True:
        data = api._get("/v1/racecards/pro", date=day, limit=100, skip=skip)
        got = data.get("racecards") or []
        cards += got
        if len(got) < 100:
            break
        skip += 100
    norm = lambda x: "".join(ch for ch in str(x or "").lower().split("(")[0] if ch.isalnum())  # noqa: E731
    logged = {norm(h): (p, bk) for h, p, bk in hist.db.execute(
        "SELECT horse, price, bookie FROM valuepicks WHERE day=?", (day,))}
    res = {}
    for d, rc in hist.races():
        if d == day:
            for rn in rc.get("runners") or []:
                res[norm(rn.get("horse"))] = (str(rn.get("position") or "").strip(), _f(rn.get("sp_dec")))
    plan = day_plan(cards)
    a, b, cc = model["blend"]
    out, bets = [], []
    for rc in cards:
        if str(rc.get("region", "")).upper() not in ("GB", "IRE") or code(str(rc.get("type") or "")) not in "HCB":
            continue
        name = str(rc.get("race_name") or "").lower()
        if not ("handicap" in name or "h'cap" in name):
            continue
        for r in price_race(hist, model, rc, day, plan):
            lg = logged.get(norm(r["horse"]))
            src = "logged"
            if lg and lg[0]:
                r["price"], r["bookie"] = lg
                z = a + b * _logit(1 / r["price"]) + cc * _logit(r["form"])
                r["ours"] = 1 / (1 + math.exp(-z))
            else:
                src = "card"
            if not (r["ours"] and r["price"] and LO <= r["price"] <= HI and r["ours"] * r["price"] >= GAP):
                continue
            edge = r["ours"] * r["price"] - 1
            fl = flags(r)
            lo = left_out({"cls": _cls_short(rc), "edge": edge, "flag": "|".join(fl)})
            pos, sp = res.get(norm(r["horse"]), ("?", None))
            won = pos == "1"
            if pos.upper() in ("NR", "RR"):
                mark = "🚫"
            else:
                mark = "🏆" if won else "🥈" if pos in ("2", "3") else "❌"
                if not lo and pos not in ("", "?"):
                    bets.append((r["price"] - 1) if won else -1.0)
            out.append((t24(rc.get("off_time")), str(rc.get("course")), f"  {mark} {'✅' if not lo else '⏭️'} {rc.get('course')} {t24(rc.get('off_time'))} {r['horse']}"
                       f" {r['price']:.2f} ({src}) +{edge:.0%} · {_cls_short(rc)} → {pos or '?'}"
                       f"{f' SP {sp:.1f}' if sp else ''}{' · ' + ' '.join(fl) if fl else ''}{' – ' + lo if lo else ''}"))
    out = [x[2] for x in sorted(out)]
    head = (f"🔎 {day} with the CURRENT model (fitted {model.get('fitted')}) and today's rules · ✅ = would bet, "
            "⏭️ = left out · price 'logged' = last night's list, 'card' = card price now (nearer the off)")
    tail = (f"Would-bet: {len(bets)} · {sum(1 for x in bets if x > 0)} won · {sum(bets):+.1f}pt at the price shown"
            if bets else "Would-bet: none settled")
    return "\n".join([head] + (out or ["  no value picks"]) + [tail])
