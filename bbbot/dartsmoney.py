"""Harry 2 Jan 2027: 'so it's worth checking Betfair prices? can we do that now?' - how much money is really there on darts, MODUS above all. Watches only, never bets.

  dartsmodus --now     every darts match on Betfair now and in the next 12 hours: the price to back and to lay, the pounds waiting at each, and how much has been matched
  the paper bot        writes the same down every two minutes for each match in the 45 minutes before it's due until it goes in play (table dm_money)
  dartsmodus --money   what that adds up to, by competition, in the last reading before the off and about 10 minutes before

Betfair's start times are often placeholders, so 'before the off' counts back from when the match was first seen in play."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median

from .dartslive import fetch_markets

AHEAD = timedelta(minutes=45)


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS dm_money (market_id TEXT, at TEXT, sel INTEGER, competition TEXT, event TEXT, name TEXT, back REAL, back_size REAL, lay REAL, lay_size REAL,
                  matched REAL, inplay INTEGER, PRIMARY KEY (market_id, at, sel))""")
    db.commit()


def books(bf, ids: list[str]) -> dict[str, dict]:
    f, out = bf.filters, {}
    for i in range(0, len(ids), 40):
        for b in bf.client.betting.list_market_book(market_ids=ids[i:i + 40], price_projection=f.price_projection(price_data=f.price_data(ex_best_offers=True))):
            rs = {}
            for r in b.runners:
                atb, atl = (r.ex.available_to_back or [], r.ex.available_to_lay or []) if r.ex else ([], [])
                rs[r.selection_id] = dict(back=atb[0].price if atb else None, back_size=float(atb[0].size) if atb else 0.0, lay=atl[0].price if atl else None, lay_size=float(atl[0].size) if atl else 0.0)
            out[b.market_id] = dict(status=b.status, inplay=bool(b.inplay), matched=float(getattr(b, "total_matched", 0) or 0), runners=rs)
    return out


def snap(markets: list[dict], got: dict) -> list[dict]:
    out = []
    for m in markets:
        b = got.get(m["market_id"])
        if b and len(m["runners"]) == 2 and "- test" not in m["event"].lower():
            none = dict(back=None, back_size=0.0, lay=None, lay_size=0.0)
            out.append(dict(m, **{k: b[k] for k in ("status", "inplay", "matched")}, sides=[dict(b["runners"].get(s) or none, sel=s, name=n) for s, n in m["runners"]]))
    return out


class Watch:
    """Rides along with the paper bot."""

    def __init__(self, bf, db, markets_fn=None, books_fn=None):
        self.db, self.done = db, set()
        self.markets_fn = markets_fn or (lambda now: fetch_markets(bf, now, AHEAD))
        self.books_fn = books_fn or (lambda ids: books(bf, ids))
        ensure(db)

    def step(self, now: datetime) -> int:
        ms = [m for m in self.markets_fn(now) if m["market_id"] not in self.done]
        rows = snap(ms, self.books_fn([m["market_id"] for m in ms])) if ms else []
        for r in rows:
            if r["status"] == "CLOSED" or r["inplay"]:
                self.done.add(r["market_id"])
            if r["status"] == "CLOSED":
                continue
            self.db.executemany("INSERT OR REPLACE INTO dm_money VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
                (r["market_id"], now.isoformat(timespec="seconds"), s["sel"], r["competition"], r["event"], s["name"], s["back"], s["back_size"], s["lay"], s["lay_size"], r["matched"], int(r["inplay"])) for s in r["sides"]])
        self.db.commit()
        return len(rows)


def show(rows: list[dict], now: datetime) -> str:
    by = defaultdict(list)
    for r in rows:
        if r["status"] != "CLOSED":
            by[r["competition"] or "no competition given"].append(r)
    if not by:
        return "No darts matches on Betfair at the moment, or in the next 12 hours."
    out = [f"DARTS ON BETFAIR NOW ({now:%a %d %b %H:%M} UTC) · back price (pounds there) / lay price (pounds there)"]
    px = lambda p, s: f"{p:g} (£{s:,.0f})" if p else "nothing"  # noqa: E731
    for c, v in sorted(by.items(), key=lambda t: -len(t[1])):
        out.append(f"\n{c.upper()}: {len(v)} matches · middle match has £{median(r['matched'] for r in v):,.0f} matched")
        for r in sorted(v, key=lambda r: (not r["inplay"], r["start"] or now))[:20]:
            out.append(f"  {r['start']:%H:%M} {'IN PLAY ' if r['inplay'] else ''}£{r['matched']:,.0f} matched" if r["start"] else f"  £{r['matched']:,.0f} matched")
            out += [f"     {s['name']}: {px(s['back'], s['back_size'])} / {px(s['lay'], s['lay_size'])}" for s in r["sides"]]
        if len(v) > 20:
            out.append(f"  ... and {len(v) - 20} more")
    if not any(r["matched"] for r in rows):
        out.append("\nNothing shows as matched anywhere: that usually means the key doesn't show amounts, not that there's no money. Go by the pounds waiting.")
    return "\n".join(out)


def now_(bf, markets_fn=None, books_fn=None, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    ms = (markets_fn or (lambda t: fetch_markets(bf, t, timedelta(hours=12))))(now)
    return show(snap(ms, (books_fn or (lambda ids: books(bf, ids)))([m["market_id"] for m in ms]) if ms else {}), now)


def report(db) -> str:
    ensure(db)
    seen = defaultdict(lambda: defaultdict(list))
    off = dict(db.execute("SELECT market_id, MIN(at) FROM dm_money WHERE inplay = 1 GROUP BY 1"))
    for mid, at, comp, back, size, lay, lsize, matched in db.execute("SELECT market_id, at, competition, back, back_size, lay, lay_size, matched FROM dm_money WHERE inplay = 0 ORDER BY at"):
        if mid in off:
            seen[(comp or "no competition given", mid)][at].append((back, size, lay, lsize, matched))
    if not seen:
        return "Nothing written down yet: the paper bot has to have seen a match go in play."
    by = defaultdict(lambda: defaultdict(list))
    for (comp, mid), v in seen.items():
        ats, t = sorted(v), datetime.fromisoformat(off[mid])
        early = [a for a in ats if t - datetime.fromisoformat(a) >= timedelta(minutes=10)]
        for lab, a in (("last reading before the off", ats[-1]), ("10 minutes before", early[-1] if early else None)):
            if a:
                by[comp][lab].append(v[a])
    out = ["HOW MUCH MONEY IS THERE ON DARTS (the middle match, match winner only)"]
    for comp, labs in sorted(by.items(), key=lambda t: -max(map(len, t[1].values()))):
        out.append(f"\n{comp.upper()}")
        for lab, ms in labs.items():
            sides = [s for m in ms for s in m]
            gap = [(s[2] - s[0]) / s[0] for s in sides if s[0] and s[2]]
            out.append(f"  {lab}, {len(ms)} matches: £{median(s[1] for s in sides):,.0f} there to back at the best price · £{median(m[0][4] for m in ms):,.0f} matched so far"
                       + (f" · lay price {median(gap):.0%} above the back price" if gap else "") + f" · {sum(s[1] >= 20 for s in sides) / len(sides):.0%} of players had £20 or more")
    return "\n".join(out)
