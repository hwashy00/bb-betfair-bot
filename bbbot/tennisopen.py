"""Harry 25 Dec: rule L's idea in men's Challenger tennis - our own price from form v PINNACLE'S EARLY prices (tennisopdl.py).

Betfair 2 hours out was already right. Pinnacle's first price is about 8% from its last and most of that goes in a few hours, so this looks
earlier, at three moments: when the price FIRST goes up; 9PM UK the night before (if it's up by then); 8AM UK on the day (matches starting
after 8.30). Our price: tennischall.py's, learnt on Challengers up to 2022, results from earlier days only. After the results archive runs
out, results come from Betfair's own markets.

'worth' = the price you could take (Pinnacle's, their margin in it) against their LAST price before the start with the margin taken out.
The start = the scheduled or the real one, whichever is earlier, so no in-play price gets in.

JUDGED, written down before running, on JANUARY-AUGUST 2026: at 8AM, price 10%+ bigger than ours, 20/1 or shorter; 100+ bets on each half
of the tournaments; worth over 0 by more than the give or take on both. 8am because Harry can really bet then. Not judged: the other two.
September-December stays locked; BB_FINAL=1 opens it once, if this passes. Nobody can bet at Pinnacle from here: a pass only says early
prices can be beaten, and that it's worth getting the UK bookies'."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import zlib
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from . import steam, tennischall, tennissp
from .market2h import give_take
from .tennis import _ascii, connect, sk_keys
from .tennisop import _when

UK, EDGE, MAXP, MIN_N, LOCK = ZoneInfo("Europe/London"), 1.10, 21.0, 100, "2026-09-01"
MOMENTS = ("8AM ON THE DAY", "9PM THE NIGHT BEFORE", "WHEN IT FIRST GOES UP")


def city(name: str) -> str:
    """'ATP Challenger Nonthaburi 2, Thailand Men Singles' and Sackmann's 'Nonthaburi 2 CH' -> 'nonthaburi'."""
    s = re.sub(r"\b(atp|challenger|ch|qualifying|qualification|q)\b", " ", _ascii(str(name)).lower().split(",")[0])
    return re.sub(r"[^a-z]", "", s)


def showing(rows: list, t: datetime) -> float | None:
    """The price you could take at time t, or None if it wasn't up (or was suspended)."""
    now = None
    for when, price, live in rows:
        if when > t:
            break
        now = price if live else None
    return now


def prices(raw: bytes) -> tuple[list, list] | None:
    px = json.loads(zlib.decompress(raw))
    if not px.get("121") or not px.get("122"):
        return None
    return tuple([(_when(t), float(p), bool(a)) for t, p, a in px[k]] for k in ("121", "122"))


def moments(px: tuple, start: datetime) -> tuple[list, tuple] | None:
    """[(price 1, price 2, hours before) or None for each of MOMENTS], and the fair last chance of player 1 - None if there's no fair last price."""
    last = [next((p for w, p, a in reversed(rows) if w < start and a), None) for rows in px]
    if not all(last) or not 0.99 <= 1 / last[0] + 1 / last[1] <= 1.2:
        return None
    local = start.astimezone(UK)
    eight = datetime.combine(local.date(), time(8), UK)
    nine = datetime.combine(local.date() - timedelta(days=1), time(21), UK)
    both = [w for rows in px for w, _p, _a in rows if w < start and showing(px[0], w) and showing(px[1], w)]
    out = []
    for t in (eight if eight <= start - timedelta(minutes=30) else None, nine, min(both) if both else None):
        a, b = (showing(px[0], t), showing(px[1], t)) if t else (None, None)
        ok = a and b and 0.99 <= 1 / a + 1 / b <= 1.2
        out.append((a, b, (start - t).total_seconds() / 3600, t) if ok else None)
    return out, (1 / last[0]) / (1 / last[0] + 1 / last[1])


def fixtures(op, lo: str, hi: str) -> list[dict]:
    out = []
    for fid, start, p1, p2, event, raw, px in op.execute(
            "SELECT fid, start, p1, p2, event, raw, px FROM fx JOIN px USING (fid) WHERE n > 0 AND start >= ? AND start < ? ORDER BY start", (lo, hi)):
        t = [x for x in (_when(start), _when(json.loads(raw).get("trueStartTime"))) if x]
        rows = prices(px)
        got = moments(rows, min(t)) if t and rows else None
        if got:
            out.append(dict(id=fid, day=min(t).date().isoformat(), p1=p1, p2=p2, city=city(event), at=got[0], last=got[1]))
    return out


class Names:
    """Who's who: a name from any feed -> the results archive's spelling, only when there's no doubt."""

    def __init__(self, ms: list[dict]):
        self.by = defaultdict(set)
        for who in {x for m in ms if m["day"] >= "2021" for x in (m["w"], m["l"])}:
            for k in sk_keys(who):
                self.by[k].add(who)

    def find(self, name: str) -> str | None:
        s = _ascii(str(name))
        if "," in s:
            a, b = s.split(",", 1)
            s = f"{b.strip()} {a.strip()}"
        got = set().union(*(self.by.get(k, set()) for k in sk_keys(s))) if s.strip() else set()
        me = tennischall._who(s)
        return me if me in got else next(iter(got)) if len(got) == 1 else None


def after_archive(db, ms: list[dict], names: Names, surf: dict) -> tuple[list[dict], str]:
    """Betfair's results for the men we know, from the day after the archive's last matched one. surf: {(pair, day): surface}."""
    end = max((m["day"] for m in ms if m["mk"]), default="")
    out = []
    for mid, day, p1, p2, win, e1, e2, a, b, tk in db.execute(
            "SELECT market_id, day, p1, p2, winner, e1, e2, pre1, pre2, ticks FROM tbf WHERE winner IN (0, 1) AND day > ? ORDER BY day", (end,)):
        x, y = names.find(p1), names.find(p2)
        if not x or not y or x == y:
            continue
        w, lo, px = (x, y, (e1, e2, a, b)) if win == 0 else (y, x, (e2, e1, b, a))
        out.append(dict(day=day, tourney="", surface=surf.get((frozenset((x, y)), day), ""), chall=False, level="", qual=False, w=w, l=lo, share=None, wr=None, lr=None,
                        mk=(day, mid, *px, tk)))
    return out, end


def report(fx: list[dict], ours: dict, what: str) -> str:
    use = [f for f in fx if f["id"] in ours]
    out = [f"MEN'S CHALLENGERS: OUR PRICE FROM FORM v PINNACLE'S EARLY PRICES - {what} · 'worth' = the price you take against Pinnacle's last one with their margin "
           "taken out (over 0 = a good bet)",
           f"  {len(use)} matches we could price, of {len(fx)} with Pinnacle prices · by month: " + " · ".join(f"{k} {v}" for k, v in sorted(Counter(f["day"][:7] for f in use).items()))]
    if len(use) < 200:
        return "\n".join(out + ["Not enough matches to go on."])
    first = [f["at"][2][3].astimezone(UK).hour for f in use if f["at"][2]]
    if first:
        out.append(f"  first price goes up: midnight-7am {np.mean([h < 7 for h in first]):.0%} · 7am-noon {np.mean([7 <= h < 12 for h in first]):.0%} · noon-6pm "
                   f"{np.mean([12 <= h < 18 for h in first]):.0%} · 6pm-midnight {np.mean([h >= 18 for h in first]):.0%} (UK time)")
    half = lambda c: int(hashlib.md5(c.encode()).hexdigest(), 16) % 2 == 0  # noqa: E731
    judged = []
    for k, name in enumerate(MOMENTS):
        rows = [(f["at"][k][s], (f["last"], 1 - f["last"])[s], (ours[f["id"]], 1 - ours[f["id"]])[s], 1 / f["at"][k][s] / (1 / f["at"][k][0] + 1 / f["at"][k][1]),
                 half(f["city"]), f["at"][k][2]) for f in use if f["at"][k] for s in (0, 1)]
        ids = np.array([f["id"] for f in use if f["at"][k] for _s in (0, 1)], object)
        out.append(f"\n{k + 1}. {name}" + (" (judged)" if k == 0 else ""))
        if len(rows) < 100:
            out.append(f"  too few ({len(rows) // 2} matches)")
            judged.append(None)
            continue
        took, last, q, fair, held, hrs = (np.array(c, float) for c in zip(*rows))
        held, ok, v, gap = held > 0.5, took <= MAXP, took * last - 1, took * q
        off = lambda p: f"{np.exp(np.median(np.abs(np.log(p[ok] / last[ok])))) - 1:.1%}"  # noqa: B023,E731
        x, w = np.log(fair / q), np.log(fair / last)      # noqa: F841
        pull = float((x[ok] * w[ok]).sum() / max((x[ok] ** 2).sum(), 1e-9))
        out += [f"  {len(rows) // 2} matches, typically {np.median(hrs):.0f} hours before the start · Pinnacle typically {off(fair)} from its last price, ours {off(q)}",
                f"  when we disagree, how far does the price move towards ours? (0% = ignore us, 100% = we were right) {pull:.0%}"]

        def h(m):
            return f"{v[m].mean():+.1%} (give or take {give_take(v[m], ids[m]):.1%}, n{int(m.sum())})" if m.sum() >= 30 else f"too few (n{int(m.sum())})"  # noqa: B023
        for lab, m in (("every player", gap > 0), ("smaller than our price", gap < 1), ("0-10% bigger", (gap >= 1) & (gap < 1.1)), ("10-25% bigger", (gap >= 1.1) & (gap < 1.25)),
                       ("25%+ bigger", gap >= 1.25), ("10%+ BIGGER", gap >= EDGE)):
            m = m & ok
            out.append(f"  {lab}: test {h(m & ~held)} · held-back {h(m & held)}" + (f" · shortened {(1 / last[m] < 1 / fair[m]).mean():.0%} of the time" if m.any() and lab == "10%+ BIGGER" else ""))
        J = (gap >= EDGE) & ok
        judged.append([(int(m.sum()), bool(m.sum() >= MIN_N and v[m].mean() > give_take(v[m], ids[m]))) for m in (J & ~held, J & held)])
    out.append("\nJUDGED (8am):")
    j = judged[0]
    if j is None or min(n for n, _g in j) < MIN_N:
        out.append(f"  TOO FEW TO JUDGE ({' test, '.join(str(n) for n, _g in j) + ' held-back' if j else 'hardly any priced'}; needs {MIN_N} on each)")
    else:
        out.append("  " + ("PASSED" if all(g for _n, g in j) else "FAILED") + " · worth over 0 by more than the give or take: " + " · ".join(
            f"{s} {'yes' if g else 'NO'}" for s, (_n, g) in zip(("test", "held-back"), j)))
    return "\n".join(out)


def run(base) -> str:
    if not (base / "tennisop.sqlite").exists():
        return "No Pinnacle prices here yet - run tennisop --download first."
    path = tennissp.best_file(base)
    db = connect(path)
    tennischall.fetch(db)
    op = sqlite3.connect(f"file:{base / 'tennisop.sqlite'}?mode=ro", uri=True, timeout=120)
    lo, hi = (LOCK, "2027-01-01") if steam.FINAL else ("2026-01-01", LOCK)
    fx = fixtures(op, lo, hi)
    # names, dates and tournaments only (no prices): to know the surface of the matches Betfair gives us the result of
    every = [(p1, p2, city(ev), str(s)[:10]) for p1, p2, ev, s in op.execute("SELECT p1, p2, event, start FROM fx WHERE start < ?", (hi,))]
    op.close()
    print(f"  {len(fx)} matches with Pinnacle prices; reading every result in order", flush=True)
    ms = tennischall.matches(db)
    names, ground, played = Names(ms), {}, defaultdict(list)
    for m in ms:                                   # oldest first, so the latest surface each town was played on
        if m["chall"] and m["surface"]:
            ground.setdefault(city(m["tourney"]), []).append((m["day"], m["surface"]))
            if m["day"] >= "2025-12-01":
                played[frozenset((m["w"], m["l"]))].append((m["day"], m["surface"]))

    def surface(a, b, town, day):
        d = date.fromisoformat(day)
        near = [s for q, s in played.get(frozenset((a, b)), ()) if abs((date.fromisoformat(q) - d).days) <= 17]
        old = [s for q, s in ground.get(town, ()) if q < day]
        return near[0] if near else old[-1] if old else ""
    surf = {}
    for p1, p2, town, day in every:
        a, b = names.find(p1), names.find(p2)
        if a and b:
            s = surface(a, b, town, day)
            for k in (-1, 0, 1):
                surf.setdefault((frozenset((a, b)), (date.fromisoformat(day) + timedelta(days=k)).isoformat()), s)
    more, end = after_archive(db, ms, names, surf)
    ms = [m for m in ms if m["day"] < hi] + [m for m in more if m["day"] < hi]
    ms.sort(key=lambda m: m["day"])
    ask, known, grounded = defaultdict(list), 0, 0
    for f in fx:
        a, b = names.find(f["p1"]), names.find(f["p2"])
        if a and b:
            known += 1
            s = surface(a, b, f["city"], f["day"])
            grounded += bool(s)
            ask[f["day"]].append((f["id"], a, b, s))
    newest = max((m["day"] for m in more if m["day"] < hi), default=end)
    print(f"  results archive runs to {end}, Betfair results on from there to {newest} ({len(more)}) · both players known in {known}, surface known in {grounded}\n  learning", flush=True)
    d = tennischall.build(ms, dict(ask))
    got = d.pop("asked")
    ids = list(got)
    if len(ids) < 200:
        return f"Only {len(ids)} matches we can price - not enough."
    n = len(ids)
    p, _top = tennissp.price(dict(X=np.vstack([d["X"], np.array([got[i] for i in ids], float)]), pre=np.concatenate([d["pre"], np.full(n, 0.5)]),
                                  year=np.concatenate([d["year"], np.full(n, 2026.0)]), tour=np.array(["Challenger"] * (len(d["pre"]) + n), object)), tennischall.FEATS)
    txt = report(fx, dict(zip(ids, p[-n:])), "SEPTEMBER-DECEMBER 2026, opened once" if steam.FINAL else "January-August 2026")
    if steam.FINAL and "Not enough" not in txt:
        from .ownsp import opened
        txt = opened(path, "--opening") + "\n" + txt
    return txt
