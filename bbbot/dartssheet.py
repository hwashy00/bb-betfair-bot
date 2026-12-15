"""Darts WORLDS CHEAT SHEET - one Telegram block per upcoming World Championship match (not yet in play), with
everything we know, each item marked TESTED (backtest held up) or INFO (not a proven edge). Never bets.

Per match:
  prices      Betfair best back (and money there) for both players
  model       our test model (last price + finishing + form trend) -> fair price + EV   [TESTED at the close]
  shrinks     average at earlier Worlds v his recent average elsewhere; 2+ lower = 'shrinks' [TESTED lean, A/E 0.90]
  stage       stage average minus floor average                                        [lean since 2024]
  form        recent average (last ~3) minus his long-run level                          [INFO]
  stats       last 20 Statorium matches: average, 180s per leg, checkout %               [INFO]
  180s        Betfair Total / Most 180s lines; our lean: Unders on the main lines, never Overs [TESTED lean]
  checkout    highest-checkout fair prices from the match odds                           [TESTED shape, bookies untested]
Format (first to N sets) from the Correct Score market when Betfair lists one."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from .dartself import name_map, norm
from .dartspress import is_floor, is_worlds
from .dartsworlds import edition

SHRINK = 2.0      # Worlds average this much below his average elsewhere = shrinks
STAGE_GAP = 2.0
FORM_GAP = 2.0
MIN_WORLDS = 4    # earlier-Worlds matches needed for the shrink flag
LEGS_PER_SET = 4.1


def worlds_state(db, today: date | None = None) -> dict:
    """norm(statorium name) -> {worlds_avg, worlds_n, other_avg, stage, floor, form} as of now.
    Worlds average: COMPLETED editions only (not the one being played)."""
    from .dartsstat import ensure
    ensure(db)
    today = today or date.today()
    cur = edition(today.isoformat())
    dl, ds = 0.5 ** (1 / 40), 0.5 ** (1 / 3)
    d30 = 0.5 ** (1 / 30)
    s = defaultdict(lambda: defaultdict(float))
    for day, league, h, a, ah, aa in db.execute(
            "SELECT day, league, home, away, avg_h, avg_a FROM st_match WHERE day != '' ORDER BY day, match_id"):
        for name, av in ((norm(h), ah), (norm(a), aa)):
            if not av:
                continue
            f = s[name]
            if is_worlds(league):
                if edition(day) < cur:
                    f["w"] += av
                    f["wn"] += 1
            else:
                f["o"] = f["o"] * dl + av
                f["ow"] = f["ow"] * dl + 1
            f["l"] = f["l"] * dl + av
            f["lw"] = f["lw"] * dl + 1
            f["r"] = f["r"] * ds + av
            f["rw"] = f["rw"] * ds + 1
            k = "fl" if is_floor(league) else "st"
            f[k] = f[k] * d30 + av
            f[k + "w"] = f[k + "w"] * d30 + 1
            f[k + "c"] += 1
    out = {}
    for name, f in s.items():
        g = lambda a, w: f[a] / f[w] if f[w] else None  # noqa: E731
        out[name] = {"worlds_avg": g("w", "wn"), "worlds_n": int(f["wn"]), "other_avg": g("o", "ow"),
                     "stage": (g("st", "stw") - g("fl", "flw")) if f["stc"] >= 5 and f["flc"] >= 5 else None,
                     "form": (g("r", "rw") - g("l", "lw")) if f["lw"] >= 10 else None}
    return out


def _num(x, fmt="{:+.1f}"):
    return fmt.format(x) if x is not None else "-"


def block(m, b, model, stats, ws, nm, m180, side, hc_line) -> str | None:
    """One match. m = match-odds market, b = its book, nm = betfair norm -> statorium norm."""
    from .dartslive import ev
    (s0, n0), (s1, n1) = m["runners"]
    r0, r1 = b["runners"].get(s0) or {}, b["runners"].get(s1) or {}
    start = m["start"].strftime("%a %H:%M") if m["start"] else ""
    n_sets = (side or {}).get("n")
    lines = [f"🎯 {n0} v {n1} · {start}" + (f" · first to {n_sets} sets" if n_sets else "")]
    lines.append(f"  Betfair: {n0} {r0.get('back') or 0:.2f} (£{r0.get('size') or 0:.0f}) · "
                 f"{n1} {r1.get('back') or 0:.2f} (£{r1.get('size') or 0:.0f})")
    notes = []
    # model [TESTED]
    p0, p1 = model.player(n0), model.player(n1)
    l0, l1 = r0.get("ltp") or r0.get("back"), r1.get("ltp") or r1.get("back")
    if p0 and p1 and l0 and l1:
        c0 = model.chance(l0, l1, p0, p1)
        parts = []
        for name, r, p in ((n0, r0, c0), (n1, r1, 1 - c0)):
            e = ev(r["back"], p) if r.get("back") else None
            parts.append(f"{name} {1 / p:.2f}" + (f" (EV {e:+.0%})" if e is not None else ""))
            if e is not None and e >= 0.05:
                notes.append(f"✅ model value: {name} @ {r['back']:.2f} (EV {e:+.0%})")
        lines.append("  Model [TESTED]: " + " · ".join(parts))
    else:
        lines.append("  Model [TESTED]: not rated (too few matches on record)")
    # player rows
    for bn in (n0, n1):
        k = nm.get(norm(bn), "")
        w = ws.get(k) or {}
        st = stats.get(k) or {}
        shrink = (w["worlds_avg"] - w["other_avg"]) if w.get("worlds_avg") and w.get("other_avg") and \
            w.get("worlds_n", 0) >= MIN_WORLDS else None
        bits = [f"Worlds v elsewhere {_num(shrink)} ({w.get('worlds_n', 0)} m)",
                f"stage v floor {_num(w.get('stage'))}", f"form {_num(w.get('form'))}"]
        if st:
            bits.append(f"avg {st['avg']:.1f}" if st.get("avg") else "avg -")
            if st.get("s180_leg") is not None:
                bits.append(f"180s/leg {st['s180_leg']:.2f}")
            if st.get("co") is not None and st["co"] >= 15:  # under 15% is bad Statorium data
                bits.append(f"checkout {st['co']:.0f}%")
        lines.append(f"  {bn}: " + " · ".join(bits))
        if shrink is not None and shrink <= -SHRINK:
            notes.append(f"⚠️ {bn} shrinks at the Worlds ({shrink:+.1f} avg) - lean against [TESTED lean]")
        if w.get("form") is not None and w["form"] >= FORM_GAP:
            notes.append(f"📈 {bn} in form (+{w['form']:.1f} on his level) [INFO]")
    sg = [(ws.get(nm.get(norm(x), ""), {}) or {}).get("stage") for x in (n0, n1)]
    if None not in sg and abs(sg[0] - sg[1]) >= STAGE_GAP:
        better = n0 if sg[0] > sg[1] else n1
        notes.append(f"🎭 {better} better on stage by {abs(sg[0] - sg[1]):.1f} [lean since 2024]")
    # 180s - combos left out (punters overpay, A/E 0.88), empty prices left out, Total 180s: main line only
    for mname, rs in m180.get(m.get("event_id", ""), []):
        ml = mname.lower()
        if "checkout" in ml or "win" in ml:
            continue
        rs = [x for x in rs if x[1] and x[1] > 1.01]
        if not rs:
            continue
        if ml.startswith("total 180"):
            main = main_line(rs)
            if main:
                line, over, under = main
                lines.append(f"  Total 180s main line {line:g}: Under {under:.2f} · Over {over:.2f}")
                notes.append(f"🎯 Total 180s: lean UNDER {line:g} @ {under:.2f} (exchange), never Overs [TESTED lean]")
            continue
        lines.append(f"  {mname}: " + " · ".join(f"{r} {bk:.2f}" for r, bk, _ in rs[:6]))
    if hc_line:
        lines.append(hc_line.replace("  highest checkout fair", "  Hi-checkout fair"))
    lines += ["  " + n for n in notes] if notes else ["  (no flags)"]
    return "\n".join(lines)


def main_line(rs):
    """(line, over price, under price) for the Total 180s line priced nearest evens on both sides, or None.
    rs = [(label like 'Over 8.5', best back, size)]."""
    import re
    lines = defaultdict(dict)
    for label, bk, _ in rs:
        mt = re.search(r"(over|under)\D*(\d+(?:\.\d+)?)", (label or "").lower())
        if mt:
            lines[float(mt.group(2))][mt.group(1)] = bk
    best = None
    for line, d in lines.items():
        if "over" in d and "under" in d and 1.4 <= d["over"] <= 3.2 and 1.4 <= d["under"] <= 3.2:
            gap = abs(math.log(d["over"]) - math.log(d["under"]))
            if best is None or gap < best[0]:
                best = (gap, line, d["over"], d["under"])
    return best[1:] if best else None


def sheet(markets, books, model, stats, ws, m180, sides, hc=None, now=None) -> list[str]:
    from .dartslive import _comp_match, _hc_line
    now = now or datetime.now(timezone.utc)
    names = set(stats) | set(ws)
    out = []
    for m in sorted(markets, key=lambda x: x["start"] or now):
        if len(m["runners"]) != 2 or "- test" in m["event"].lower():
            continue
        if not _comp_match("world championship", m.get("competition") or ""):
            continue
        b = books.get(m["market_id"])
        if not b or b["inplay"] or b["status"] != "OPEN":
            continue
        (_, n0), (_, n1) = m["runners"]
        nm = name_map({norm(n0), norm(n1)}, names)
        hl = _hc_line(hc, books, m, nm.get(norm(n0), ""), nm.get(norm(n1), ""), n0, n1) if hc else None
        out.append(block(m, b, model, stats, ws, nm, m180, sides.get(m.get("event_id", "")), hl))
    head = (f"📋 WORLDS CHEAT SHEET · {now:%a %d %b %H:%M} UTC · {len(out)} matches not yet started\n"
            "TESTED = held up in backtests at the closing price · lean = small/recent edge · INFO = context only.\n"
            "Prices move - re-run near the start: dartslive --sheet. Small stakes: these are 2-6% edges.")
    return [head] + out if out else [head + "\n\nNo upcoming Worlds matches open right now."]


def send_sheet(bf, db, note, hours: float = 36) -> str:
    import logging
    from .dartshcaplive import fetch_side_markets
    from .dartslive import Model, fetch_180_markets, fetch_books, fetch_markets, player_stats
    log = logging.getLogger(__name__)
    now = datetime.now(timezone.utc)
    markets = fetch_markets(bf, now, ahead=timedelta(hours=hours))
    books = fetch_books(bf, [m["market_id"] for m in markets]) if markets else {}
    ev_ids = sorted({m.get("event_id") for m in markets if m.get("event_id")})
    m180, sides, hc = {}, {}, None
    try:
        m180 = fetch_180_markets(bf, ev_ids)
    except Exception as e:  # noqa: BLE001
        log.warning("180s markets: %s", e)
    try:
        sides = fetch_side_markets(bf, ev_ids)
    except Exception as e:  # noqa: BLE001
        log.warning("side markets: %s", e)
    try:
        from .dartshco import live_hc
        hc = live_hc(db)
    except Exception as e:  # noqa: BLE001
        log.warning("highest checkout model: %s", e)
    model = Model.build(db, refit=False)
    parts = sheet(markets, books, model, player_stats(db), worlds_state(db), m180, sides, hc, now)
    msg = ""
    for p in parts:  # Telegram: pack blocks into messages under ~3800 characters
        if len(msg) + len(p) + 2 > 3800:
            note.send(msg)
            msg = ""
        msg += ("\n\n" if msg else "") + p
    if msg:
        note.send(msg)
    return "\n\n".join(parts)
