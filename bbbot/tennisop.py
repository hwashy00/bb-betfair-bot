"""Harry 24 Dec: 'can we get bookie prices?' for Challenger tennis. A look only: writes nothing, changes nothing.

OddsPapi keeps timed prices from January 2026 (/historical-odds, outside the monthly quota, 5 s between calls). This shows
  1. which bookies our key may read (the plan was bought as Pinnacle only, so most should be refused),
  2. how many finished men's Challenger singles it lists in three weeks of the year (1 request a week, 3 or so in all + 2),
  3. for a few of them, when Pinnacle's first price went up and how far it moved by the start.
The API key is never printed."""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timezone

import numpy as np

from .dartsop import Client, _list

TENNIS, WINNER, PIN = 12, "121", "pinnacle+30"
WEEKS = ((date(2026, 1, 12), date(2026, 1, 18)), (date(2026, 6, 8), date(2026, 6, 14)), (date(2026, 11, 16), date(2026, 11, 22)))
UK = ("bet365", "williamhill", "paddypower", "ladbrokes", "coral", "betfred", "skybet", "betvictor", "unibet", "betway", "boylesports", "betfair-ex")
EACH = 6


def _when(s) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def challenger(fx: dict) -> bool:
    cat = str(fx.get("categoryName") or "").lower()
    names = f"{fx.get('participant1Name')} {fx.get('participant2Name')}"
    low = f"{cat} {fx.get('tournamentName')}".lower()
    return "challenger" in cat and "/" not in names and "doubles" not in low and "women" not in low


def finished(fx: dict) -> bool:
    return str(fx.get("statusId")) == "2" or str(fx.get("statusName") or "").lower().startswith("finish")


def path(hist: dict, book: str, start: datetime) -> list[list[tuple[float, float]]]:
    """Each player's prices before the start: [(hours before, price), ...], oldest first."""
    books = (hist.get("bookmakers") if isinstance(hist, dict) else None) or {}
    one = books.get(book) or (next(iter(books.values())) if len(books) == 1 else None) or {}      # 'pinnacle+30' may come back as 'pinnacle'
    outs = ((one.get("markets") or {}).get(WINNER) or {}).get("outcomes") or {}
    got = []
    for _k, od in sorted(outs.items()):
        s = []
        for pl in (od.get("players") or {}).values():
            for x in pl if isinstance(pl, list) else [pl]:
                t = _when(x.get("createdAt")) if isinstance(x, dict) else None
                if t and t < start and x.get("price") and x.get("active", True):
                    s.append(((start - t).total_seconds() / 3600, float(x["price"])))
        got.append(sorted(s, reverse=True))
    return got


def at(p: list[tuple[float, float]], hours: float) -> float | None:
    """The price showing that many hours before the start."""
    s = [v for h, v in p if h >= hours]
    return s[-1] if s else None


def _allowed(acc, out: list) -> None:
    found = []

    def walk(x, name=""):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, str(k))
        elif isinstance(x, list) and "book" in name.lower():
            found.extend(str(b.get("slug") or b.get("bookmaker") or b.get("name") or "?") if isinstance(b, dict) else str(b) for b in x)
        elif isinstance(x, str) and "book" in name.lower():
            found.append(x)
    walk(acc)
    out.append("1. BOOKIES ON OUR PLAN: " + (", ".join(found[:30]) + (f" ... {len(found)} in all" if len(found) > 30 else "") if found else "the account page doesn't say"))


def probe(key: str, c=None) -> str:
    c = c or Client(key)
    out = ["ODDSPAPI TENNIS CHECK - men's Challenger singles (nothing is saved)"]
    try:
        _allowed(c.get("/account"), out)
    except Exception as e:  # noqa: BLE001
        out.append(f"1. account: {e}")
    try:
        have = {str(b.get("slug") or b.get("bookmaker") or ""): b for b in _list(c.get("/bookmakers")) if isinstance(b, dict)}
    except Exception:  # noqa: BLE001
        have = {}
    out.append("\n2. FINISHED CHALLENGER MATCHES LISTED")
    pick = []
    for a, b in WEEKS:
        try:
            fl = _list(c.get("/fixtures", sportId=TENNIS, **{"from": a.isoformat(), "to": b.isoformat()}))
        except Exception as e:  # noqa: BLE001
            out.append(f"  {a} to {b}: {e}")
            continue
        ch = [f for f in fl if challenger(f) and finished(f) and _when(f.get("startTime"))]
        out.append(f"  {a} to {b}: {len(ch)} (all tennis: {len(fl)})")
        if not ch and fl:
            out.append("     levels: " + ", ".join(f"{k} {n}" for k, n in Counter(str(f.get("categoryName")) for f in fl).most_common(10)))
        pick += [ch[k] for k in sorted({int(i) for i in np.linspace(0, len(ch) - 1, min(EACH, len(ch)))})] if ch else []
    out.append("\n3. PINNACLE'S PRICES, player 1 of a few matches (hours before the scheduled start)")
    first, moves, n = [], {24: [], 12: [], 6: [], 2: []}, 0
    for f in pick:
        start = _when(f["startTime"])
        who = f"{f.get('participant1Name')} v {f.get('participant2Name')} ({f.get('tournamentName')}, {start:%d %b})"
        try:
            ps = path(c.get("/historical-odds", gap=5.2, fixtureId=f.get("fixtureId"), bookmakers=PIN), PIN, start)
        except Exception as e:  # noqa: BLE001
            out.append(f"  {who}: {e}")
            if "403" in str(e):
                break
            continue
        if not ps or not ps[0]:
            out.append(f"  {who}: no prices")
            continue
        p, n = ps[0], n + 1
        first.append(p[0][0])
        bits = [f"first up {p[0][0]:.0f}h before at {p[0][1]:.2f}"]
        for h in moves:
            v = at(p, h)
            if v:
                moves[h].append(abs(np.log(v / p[-1][1])))
                bits.append(f"{h}h {v:.2f}")
        out.append(f"  {who}: " + " · ".join(bits) + f" · last {p[-1][1]:.2f}")
    if n:
        out.append(f"  TYPICALLY: first up {np.median(first):.0f} hours before · how far off the last price: " + " · ".join(
            f"{h}h {np.exp(np.median(m)) - 1:.1%} (n{len(m)})" for h, m in moves.items() if m))
    out.append("\n4. CAN OUR KEY READ THE UK BOOKIES? (one finished match)")
    if not pick:
        return "\n".join(out + ["  no match to try", "FINISHED"])
    f = pick[-1]
    for bk in UK:
        if have and bk not in have:
            near = [s for s in have if bk.split("-")[0] in s][:4]
            out.append(f"  {bk}: not a name they use" + (f" (they have {', '.join(near)})" if near else ""))
            continue
        try:
            ps = path(c.get("/historical-odds", gap=5.2, fixtureId=f.get("fixtureId"), bookmakers=bk), bk, _when(f["startTime"]))
            out.append(f"  {bk}: YES" + (f" · first up {ps[0][0][0]:.0f}h before, {len(ps[0])} prices" if ps and ps[0] else " · but no prices for this match"))
        except Exception as e:  # noqa: BLE001
            out.append(f"  {bk}: no - {e}")
    return "\n".join(out + ["FINISHED"])


# ------------------------------------------------------------------ over/under games lines (Harry 2 Jan: 'I want to test over unders though')

def total_ids(mk: list) -> dict:
    """{market id: line} for whole-match total games, from OddsPapi's own list of markets."""
    out = {}
    for x in mk:
        name = str(x.get("marketName") or x.get("name") or "").lower()
        if "total games" in name and "participant" not in name and "set" not in name and str(x.get("period") or "result").lower() in ("result", "fulltime"):
            try:
                out[str(x.get("marketId") or x.get("id"))] = float(x.get("handicap"))
            except (TypeError, ValueError):
                continue
    return out


def line_paths(hist: dict, ids: dict, start: datetime) -> dict:
    """{line: [hours before the start each side's first price went up, number of prices]} for lines with BOTH sides priced before the start."""
    books = (hist.get("bookmakers") if isinstance(hist, dict) else None) or {}
    one = books.get(PIN) or (next(iter(books.values())) if len(books) == 1 else None) or {}
    out = {}
    for k, m in (one.get("markets") or {}).items():
        if str(k) not in ids:
            continue
        ups, n = [], 0
        for od in (m.get("outcomes") or {}).values():
            hrs = [(start - t).total_seconds() / 3600 for pl in (od.get("players") or {}).values() for x in (pl if isinstance(pl, list) else [pl])
                   if isinstance(x, dict) and x.get("price") and x.get("active", True) and (t := _when(x.get("createdAt"))) and t < start]
            if hrs:
                ups.append(max(hrs))
                n += len(hrs)
        if len(ups) == 2:
            out[ids[str(k)]] = (min(ups), n)
    return out


def lines(key: str, base, c=None, each: int = 12) -> str:
    """A look only: does the price history hold Pinnacle's over/under games lines for Challengers, how early, and can we get the final score?
    No price and no result is printed (2026 is the locked year) and nothing is saved. About 6 of the month's requests."""
    import json
    import sqlite3

    from .tennis import connect as tconnect
    from .tennisdog import both_sides
    c = c or Client(key)
    out = ["OVER/UNDER GAMES LINES - can we get them? A look only: no prices, no results, nothing saved", "\n1. PINNACLE, men's Challengers"]
    f = base / "tennisop.sqlite"
    if not f.exists():
        return "No Challenger match list here yet - run tennisop --download first."
    db = sqlite3.connect(f"file:{f}?mode=ro", uri=True, timeout=60)
    fx = db.execute("SELECT fid, start, p1, p2, raw FROM fx JOIN px USING (fid) WHERE n > 0 AND start < '2026-09-01' ORDER BY start").fetchall()
    db.close()
    if not fx:
        return "No Challenger matches with Pinnacle prices on file."
    try:
        mk = _list(c.get("/markets", sportId=TENNIS))
    except Exception as e:  # noqa: BLE001
        return "\n".join(out + [f"  the list of markets: {e}", "FINISHED"])
    ids = total_ids(mk)
    if not ids:
        names = Counter(str(x.get("marketName") or x.get("name")) for x in mk if isinstance(x, dict))
        return "\n".join(out + ["  no total games markets by that name. They have: " + ", ".join(k for k, _n in names.most_common(40)), "FINISHED"])
    out.append(f"  OddsPapi lists {len(ids)} total games lines ({min(ids.values()):g} to {max(ids.values()):g})")
    pick = [fx[int(i)] for i in sorted({int(i) for i in np.linspace(0, len(fx) - 1, min(each, len(fx)))})]
    got, first = 0, []
    for fid, start, p1, p2, _raw in pick:
        t = _when(start)
        try:
            ls = line_paths(c.get("/historical-odds", gap=5.2, fixtureId=fid, bookmakers=PIN), ids, t)
        except Exception as e:  # noqa: BLE001
            out.append(f"  {start[:10]} {p1} v {p2}: {e}")
            if "403" in str(e) or "401" in str(e):
                break
            continue
        if not ls:
            out.append(f"  {start[:10]} {p1} v {p2}: no games lines")
            continue
        got += 1
        up = max(h for h, _n in ls.values())
        first.append(up)
        out.append(f"  {start[:10]} {p1} v {p2}: {len(ls)} lines with both sides, first up {up:.0f}h before, {sum(n for _h, n in ls.values())} prices")
    out.append(f"  IN ALL: {got} of {len(pick)} matches have games lines" + (f", typically first up {np.median(first):.0f} hours before" if first else ""))
    out.append("\n2. THE FINAL SCORE (our results file stops in June 2026). Field names only, never the values")
    fid, _s, _a, _b, raw = pick[len(pick) // 2]
    out.append("  on the match itself: " + (", ".join(k for k in json.loads(raw) if re.search("score|result|settle|winner", k, re.I)) or "nothing"))
    for path_ in ("/scores", "/settlements"):
        try:
            x = c.get(path_, fixtureId=fid)
            x = x[0] if isinstance(x, list) and x else x
            out.append(f"  {path_}: " + ("answers, with " + ", ".join(list(x)[:12]) if isinstance(x, dict) and x else "nothing there"))
        except Exception as e:  # noqa: BLE001
            out.append(f"  {path_}: no - {str(e)[:120]}")
    out.append("\n3. BETFAIR, every level, in the months we've fetched (before 2026)")
    p = base / "tennis.sqlite"
    rows = tconnect(str(p)).execute("SELECT day, defn, early, pre, ticks FROM tbf_mkt WHERE mtype='COMBINED_TOTAL' AND day < '2026'").fetchall() if p.exists() else []
    if rows:
        a, b = sum(both_sides(r[1], r[2]) for r in rows), sum(both_sides(r[1], r[3]) for r in rows)
        out.append(f"  {len(rows)} games markets, {min(r[0] for r in rows)} to {max(r[0] for r in rows)} · both sides priced: 2 hours before {a}, at the start {b} · "
                   f"20+ trades before the start {sum((r[4] or 0) >= 20 for r in rows)}")
    else:
        out.append("  none fetched")
    return "\n".join(out + ["FINISHED"])
