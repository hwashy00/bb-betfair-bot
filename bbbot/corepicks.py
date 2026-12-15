"""Live forward test of Harry's core angle: every morning list today's NH runners that fit it, log them,
and score the logged ones against BSP once results are in. Test mode - nothing is bet."""
from __future__ import annotations

from datetime import date, datetime, timezone

from .factors import _class_band, factors_for
from .history import _f, bookie_prices, stats
from .tissue import _prev_runs, _target

CORE = "CORE: on win mark, poor lately, conditions ok"


def _ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS corepicks (day TEXT, race_id TEXT, horse_id TEXT, horse TEXT,"
               " race TEXT, band TEXT, PRIMARY KEY (day, horse_id))")
    db.execute("CREATE TABLE IF NOT EXISTS corepx (day TEXT, horse_id TEXT, at TEXT, bookie REAL, betfair REAL,"
               " PRIMARY KEY (day, horse_id, at))")
    db.commit()


def snapshot(hist, api, bf=None, label: str = "morning") -> int:
    """Record the best bookie price (racecard odds) and Betfair back price NOW for today's core picks."""
    from .tissue import _match, _name, betfair_win_books
    _ensure(hist.db)
    day = date.today().isoformat()
    picks = {hid for (hid,) in hist.db.execute("SELECT horse_id FROM corepicks WHERE day=?", (day,))}
    if not picks:
        return 0
    books = []
    if bf is not None:
        try:
            books = betfair_win_books(bf, ["GB", "IE"])
        except Exception:  # noqa: BLE001 - Betfair optional
            books = []
    n = 0
    for rc in api.racecards():
        b = _match(books, rc) if books else None
        for rn in rc.get("runners") or []:
            hid = rn.get("horse_id")
            if hid not in picks:
                continue
            best = max((p for p, _b in bookie_prices(rn.get("odds"))), default=None)
            bfp = None
            if b:
                pr = b["runners"].get(_name(rn.get("horse")))
                bfp = pr[0] if pr else None
            hist.db.execute("INSERT OR REPLACE INTO corepx VALUES (?,?,?,?,?)", (day, hid, label, best, bfp))
            n += 1
    hist.db.commit()
    return n


def todays(hist, api, day: str | None = None) -> list[dict]:
    """Core-angle horses on `day`'s cards (default today; 'tomorrow' for the evening run)."""
    picks = []
    target_day = day or date.today().isoformat()
    cards = api.racecards("tomorrow") if day and day > date.today().isoformat() else api.racecards()
    for rc in cards:
        if str(rc.get("region", "")).upper() not in ("GB", "IRE"):
            continue
        if not any(x in str(rc.get("type", "")).lower() for x in ("hurdle", "chase")):
            continue
        runners = rc.get("runners") or []
        wts = [w for w in (_f(r.get("lbs")) for r in runners) if w]
        for rn in runners:
            if not rn.get("horse_id"):
                continue
            t = _target(rc, rn, len(runners), wts, target_day)
            t["race_id"] = rc.get("race_id")
            f = factors_for(hist.db, t, _prev_runs(hist.db, t["horse_id"], t["date"]))
            # core loses in Class 1-3 at every price (2016-26 and the 2025-26 bookie-price test)
            core = f.get(CORE) == "yes" and f.get("CORE yes × class") not in ("Class 3", "Class 1-2")
            c3 = bool(t["hcap"]) and _class_band(t["cls"]) == "Class 3" \
                and f.get("LTO race hot × close") == "cold, beaten far"
            if core or c3:
                try:
                    from zoneinfo import ZoneInfo
                    off = datetime.fromisoformat(str(rc.get("off_dt"))).astimezone(ZoneInfo("Europe/London"))
                    when = off.strftime("%H:%M")
                except (TypeError, ValueError):
                    when = str(rc.get("off_time") or "")
                best = max(bookie_prices(rn.get("odds")), default=(None, None))
                staying_hurdle = "hurdle" in str(rc.get("type", "")).lower() and (t["dist"] or 0) >= 23.5
                band = "C3 angle" if c3 and not core else f.get("CORE yes × class", "?")
                picks.append({"race_id": rc.get("race_id"), "horse_id": t["horse_id"], "horse": rn.get("horse"),
                              "race": f"{rc.get('course')} {when}", "band": band,
                              "star": band in ("Class 4", "Ireland") and not staying_hurdle,
                              "mark": f.get("mark vs last win", ""), "price": best[0], "bookie": best[1]})
    picks.sort(key=lambda p: p["race"])
    return picks


def log(hist, picks, day: str | None = None) -> None:
    """Log picks for `day`, and their first-show best bookie price."""
    _ensure(hist.db)
    day = day or date.today().isoformat()
    for p in picks:
        hist.db.execute("INSERT OR REPLACE INTO corepicks VALUES (?,?,?,?,?,?)",
                        (day, p["race_id"], p["horse_id"], p["horse"], p["race"], p["band"]))
        if p.get("price"):
            hist.db.execute("INSERT OR REPLACE INTO corepx VALUES (?,?,?,?,?)",
                            (day, p["horse_id"], "first show", p["price"], None))
    hist.db.commit()


def text(picks, when: str = "today") -> str:
    if not picks:
        return f"🎯 Core angle / Class 3 angle: no qualifiers {when}"
    core = [p for p in picks if p["band"] != "C3 angle"]
    c3 = [p for p in picks if p["band"] == "C3 angle"]

    def line(p, mark):
        if p["band"] == "Ireland":
            how = "→ back at BSP on Betfair (Irish bookies open tight: BSP did better)"
        elif p.get("price"):
            how = f"→ bet NOW: {p['price']:.2f} {p['bookie']}"
        else:
            how = "→ not priced yet - check again later this evening"
        return f"{mark} {p['race']} · {p['horse']} ({p['band']}) {how}"
    lines = [f"🎯 Core angle {when} ({len(core)}) – back near its winning mark after poor runs. ⭐ = Class 4 / Ireland. "
             "GB: take the first-show price tonight - by 10am the edge has mostly gone (first show ⭐ +22.5%, "
             "no BOG needed - that was the no-BOG figure). Ireland: BSP. Class 1-3 left out (no edge). TEST: tracked, not a bet."]
    lines += [line(p, "⭐" if p.get("star") else "•") for p in core] or ["  none"]
    lines.append(f"\n🔄 Class 3 angle ({len(c3)}) – WATCH ONLY (no edge proven over 2016-26)")
    lines += [line(p, "•") for p in c3] or ["  none"]
    return "\n".join(lines)


def report(hist) -> str:
    _ensure(hist.db)
    import re as _re

    def nm(x):
        return _re.sub(r"[^a-z0-9]", "", _re.sub(r"\(.*?\)", "", str(x or "").lower()))
    # the feed's BSP is often blank: settle on the result, at BSP if there is one, else at SP
    res, by_name = {}, {}
    for day, rc in hist.races():
        for rn in rc.get("runners") or []:
            pos = str(rn.get("position") or "").strip()
            if not pos or pos.upper() in ("NR", "RR"):
                continue
            v = (_f(rn.get("bsp")) or _f(rn.get("sp_dec")), pos == "1")
            res[(rc.get("race_id"), rn.get("horse_id"))] = v
            by_name[(day, nm(rn.get("horse")))] = v
    rows = []
    for day, rid, hid, horse, band in hist.db.execute("SELECT day, race_id, horse_id, horse, band FROM corepicks"):
        bsp, won = res.get((rid, hid)) or by_name.get((day, nm(horse))) or (None, False)
        if bsp:
            rows.append({"bsp": bsp, "won": won, "band": band, "day": day, "hid": hid})
    if not rows:
        return "🎯 Core forward test: nothing settled yet"
    px_all = {}
    for d, h, at, bk, bfp in hist.db.execute("SELECT day, horse_id, at, bookie, betfair FROM corepx"):
        px_all.setdefault(at, {})[(d, h)] = (bk, bfp)
    s = stats(rows)
    out = [f"🎯 Core forward test: {s['n']} settled · {s['w']} won · A/E {s['ae']:.2f} · ROI {s['roi']:+.1%}"
           " at BSP (SP where the feed has no BSP)"]
    for at, label in (("first show", "first-show"), ("morning", "10am")):
        px = px_all.get(at, {})
        mrows = []
        for r in rows:
            bk, bfp = px.get((r["day"], r["hid"]), (None, None))
            if bk:
                mrows.append((r, bk, bfp))
        if mrows:
            shorter = sum(1 for r, bk, _ in mrows if r["bsp"] < bk)
            roi_bk = sum((bk - 1) if r["won"] else -1 for r, bk, _ in mrows) / len(mrows)
            roi_bsp = sum((r["bsp"] - 1) * 0.98 if r["won"] else -1 for r, _bk, _ in mrows) / len(mrows)
            out.append(f"  {label} best bookie ({len(mrows)}): BSP shorter for {shorter} · ROI at {label} price "
                       f"{roi_bk:+.1%} vs at BSP {roi_bsp:+.1%}")
    for lab, g in (("20/1 or shorter (your range)", [r for r in rows if r["bsp"] <= 21]),
                   ("bigger than 20/1", [r for r in rows if r["bsp"] > 21])):
        if g:
            st = stats(g)
            out.append(f"  {lab}: n{st['n']} A/E {st['ae']:.2f} ROI {st['roi']:+.1%}")
    for band in ("Class 4", "Ireland", "C3 angle", "Class 1-2", "Class 5-7"):
        g = [r for r in rows if r["band"] == band]
        if g:
            st = stats(g)
            out.append(f"  {band}: n{st['n']} A/E {st['ae']:.2f} ROI {st['roi']:+.1%}")
    return "\n".join(out)


def live_text(hist, api, bf=None) -> str:
    """Today's core picks with the best bookie price and Betfair back price right now."""
    from .tissue import _match, _name, betfair_win_books
    _ensure(hist.db)
    day = date.today().isoformat()
    picks = {hid: (horse, race, band) for hid, horse, race, band in hist.db.execute(
        "SELECT horse_id, horse, race, band FROM corepicks WHERE day=?", (day,))}
    if not picks:
        return "🎯 No core picks logged today (they're made by the 06:05 job)"
    books = []
    if bf is not None:
        try:
            books = betfair_win_books(bf, ["GB", "IE"])
        except Exception:  # noqa: BLE001
            books = []
    rows = []
    for rc in api.racecards():
        b = _match(books, rc) if books else None
        for rn in rc.get("runners") or []:
            hid = rn.get("horse_id")
            if hid not in picks:
                continue
            best = max(bookie_prices(rn.get("odds")), default=(None, None))
            bfp = None
            if b:
                pr = b["runners"].get(_name(rn.get("horse")))
                bfp = pr[0] if pr else None
            horse, race, band = picks[hid]
            rows.append((race, horse, band, best, bfp))
    rows.sort()
    star = {"Class 4": "⭐", "Ireland": "⭐"}
    out = ["🎯 Core picks now – best bookie price · Betfair back (TEST, not a bet)"]
    for race, horse, band, (bp, bk), bfp in rows:
        bk_txt = f"{bp:.2f} ({bk})" if bp else "no price yet"
        bf_txt = f"{bfp:.2f}" if bfp else "-"
        out.append(f"{star.get(band, '•')} {race} · {horse}: {bk_txt} · BF {bf_txt}")
    return "\n".join(out)
