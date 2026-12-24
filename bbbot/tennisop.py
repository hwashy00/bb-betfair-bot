"""Harry 24 Dec: 'can we get bookie prices?' for Challenger tennis. A look only: writes nothing, changes nothing.

OddsPapi keeps timed prices from January 2026 (/historical-odds, outside the monthly quota, 5 s between calls). This shows
  1. which bookies our key may read (the plan was bought as Pinnacle only, so most should be refused),
  2. how many finished men's Challenger singles it lists in three weeks of the year (1 request a week, 3 or so in all + 2),
  3. for a few of them, when Pinnacle's first price went up and how far it moved by the start.
The API key is never printed."""
from __future__ import annotations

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
