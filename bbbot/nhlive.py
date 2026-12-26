"""Harry 25 Dec: 'what about the new rule for non handicaps' ... 'do it'. The rule in backed.py, kept as a QUIET PAPER LOG.

Every evening, after the two Rule L lists: every GB and Irish race over jumps that isn't a handicap (no hunter chases). Start from the bookies' price
with the margin taken out, move it by the reasons (learnt once on GB 2025-26, then saved and never refitted), and log anything whose best price is 10%+
bigger than that guess at SP, 20/1 or shorter. Exactly the test's rule and figures. Nothing is ever sent to Telegram.

Why only a log: Ireland 2025 gave +4.3% / +21.1% from 129 bets, too few to judge. Judged on ONE number after 100 bets: the price against Betfair SP.
If it's beating SP by then, Ireland 2026 gets opened (rules --getsbacked with BB_FINAL=1); if not, it's binned."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

from . import backed, bspguess, bredfor, missed, nhguide, novsp, ownlive, sirescore
from .bspguess import MAXP

MODEL = "value_model_backed.json"      # deploy/update.sh leaves value_model*.json alone
REGIONS = ("GB", "IRE")


def model(hist_path: str, base, figs: dict, ped: dict) -> dict:
    f = Path(base) / MODEL
    if f.exists():
        return json.loads(f.read_text())
    print("  first run: learning what each reason is worth (GB 2025-26)", flush=True)
    b, R, _typ, cut = backed.gather(hist_path, base, "GB", (2025, 2026), figs, ped)
    if not b or len(b["bsp"]) < 200:
        raise RuntimeError("not enough GB races with night-before prices to learn from")
    m = backed.learn(R, b, list(R)) | {"cut": [float(x) for x in cut]}
    f.write_text(json.dumps(m))
    return m


def first_prices(api, rid: str, hid: str, r: dict) -> dict:
    """{bookie: its first price}, from the price history on the card or, if there's none, the horse's own odds page."""
    now = datetime.max.replace(tzinfo=timezone.utc)      # everything on the page so far
    got = bspguess.book(r.get("odds") or [], now)[1]
    if not got:
        try:
            got = bspguess.book(api._get(f"/v1/odds/{rid}/{hid}").get("odds") or [], now)[1]
        except Exception:  # noqa: BLE001 - one missing page only costs that horse its 'already shortened' figure
            got = {}
    return got


def board(rcs: list[dict], api) -> tuple[dict, dict, float]:
    """(the bookies' prices tonight in the shape the test used, races left out, share of prices with a first price to compare)"""
    races, seen, have = {}, 0, 0
    for rc in rcs:
        rs = ownlive.runners(rc)
        px = [ownlive.bookies(r) for r in rs]
        full = all(len(p) >= bspguess.MIN_BK for p in px)
        rows = []
        for r, now in zip(rs, px):
            then = first_prices(api, rc["race_id"], r["horse_id"], r) if full else {}
            seen, have = seen + len(now) * full, have + sum(b in then for b in now) * full
            rows.append(dict(course=str(rc.get("course")), horse=r["horse_id"], field=len(rs), bsp=2.0, won=0, now=now, first={b: then.get(b, p) for b, p in now.items()},
                             late=1 / np.mean([1 / p for p in now.values()]) if now else 0.0, facts=[0.0] * len(bspguess.FACTS)))      # bsp, won, late: not known, not used
        if rows:
            races[rc["race_id"]] = rows
    b, why = bspguess.build(races)
    return b, why, have / seen if seen else 0.0


def guess(hist_path: str, base, api, rcs: dict, day: str) -> tuple[list[dict], dict, float]:
    """(every runner in a fully priced race, with bet = True on the bets; races left out; share of first prices found)"""
    figs, ped = backed.background(hist_path, base)
    m = model(hist_path, base, figs, ped)
    own = nhguide.model(hist_path, base)
    out, why, had = [], {}, []
    for region in REGIONS:
        cards = rcs.get(region) or []
        if not cards:
            continue
        d = nhguide.figures(hist_path, base, cards, day, region)      # form first; the prices are read after
        fresh = {rc["race_id"]: rc for rc in ownlive.wanted(ownlive.cards(api, day), region, hcap=False)}
        cards = [fresh[rc["race_id"]] for rc in cards if rc["race_id"] in fresh]
        b, w, h = board(cards, api)
        for k, v in w.items():
            why[k] = why.get(k, 0) + v
        if not len(b["race"]):
            continue
        had.append(h)
        runner = {(rc["race_id"], r["horse_id"]): (rc, r) for rc in cards for r in ownlive.runners(rc)}
        kin = {r["horse_id"]: (bredfor._nm(r.get("sire")), bredfor._nm(r.get("dam")), bredfor._nm(r.get("damsire"))) for _rc, r in runner.values() if r.get("sire")} | ped
        a, _b = ownlive.to_rows(cards, day, hcap=0)
        todo = [(x[0], x[12], day, x[4], x[3], x[7], None, 1, x[18]) for x in a]
        at = {k: i for i, k in enumerate(zip(d["race"], d["horse"]))}
        ix = np.array([at.get(k, -1) for k in zip(b["race"], b["horse"])], int)
        pull = lambda v: np.where((ix >= 0).reshape((-1,) + (1,) * (v.ndim - 1)), v[np.maximum(ix, 0)], np.nan)  # noqa: E731
        n = len(ix)
        if len(at):
            X, mine = pull(d["X"]), pull(novsp.apply(own, d))
            sire = pull(sirescore.Book().figures(hist_path, d, kin, day, todo)[:, sirescore.SCORE])
        else:
            X, mine, sire = np.full((n, len(novsp.NAMES)), np.nan), np.full(n, np.nan), np.full(n, np.nan)
        ids = np.unique(b["race"].astype(str), return_inverse=True)[1]
        rank = missed.ranks(b["race"], b["horse"], b["course"], [day] * n, figs)["any"]
        R = backed.reasons(X, ids, b["fair"], b["X"], mine) | backed.four(X, rank, sire, tuple(m["cut"]))
        sp = backed.guess_sp(m, R, b)
        for i in range(n):
            rc, r = runner[(b["race"][i], b["horse"][i])]
            now = b["now"][i]
            top = max(now, key=now.get)
            out.append(dict(day=day, race=rc["race_id"], hid=r["horse_id"], horse=r.get("horse"), course=rc.get("course"), off=clock(rc), name=rc.get("race_name"), ours=float(sp[i]),
                            best=now[top], bookie=top, main=now, bet=bool(backed.EDGE * sp[i] <= now[top] <= MAXP), whole=True, why=[k for k in R if R[k][i]]))
    return out, why, float(np.mean(had)) if had else 0.0


def clock(rc: dict) -> str:
    from zoneinfo import ZoneInfo
    try:
        return datetime.fromisoformat(str(rc["off_dt"])).astimezone(ZoneInfo("Europe/London")).strftime("%H:%M")
    except (KeyError, ValueError):
        return str(rc.get("off_time") or "")


def at_main(prices: dict, ours: float) -> float | None:
    """The best main bookie, if that's 10%+ over our guess too."""
    ps = [p for b, p in prices.items() if b.lower().replace(" ", "") in ownlive._KEY and backed.EDGE * ours <= p <= MAXP]
    return max(ps) if ps else None


def score(hist) -> str:
    out = ownlive.score(hist, "NH") + "\n" + ownlive.score(hist, "NH", at_main, "  the same at the main bookies only")
    last = hist.db.execute(f"SELECT MAX(day), COUNT(DISTINCT day) FROM {ownlive.TAB['NH']}").fetchone()
    return out + (f"\n  last racing day logged: {last[0]} ({last[1]} days so far)" if last[0] else "")


def every_price(rows: list[dict]) -> str:
    """Our guess at SP for every runner, race by race, shortest first."""
    by: dict = {}
    for r in rows:
        by.setdefault((r["off"], str(r["course"]), r["race"]), []).append(r)
    out = ["\n\nEVERY HORSE: our guess at SP · best bookie price now"]
    for (off, crs, _r), rs in sorted(by.items(), key=lambda x: x[0]):
        out.append(f"\n{off} {crs} - {rs[0]['name']}")
        out += [f"  {r['horse']}: {r['ours']:.1f} · {r['best']:g} {r['bookie']}" + ("  <- PAPER BET" if r["bet"] else "") for r in sorted(rs, key=lambda r: r["ours"])]
    return "\n".join(out)


class OneTrack:
    """The cards for one track only, with the ground changed if you say so ('heavy rain at Kempton'). Previews only: nothing from here is ever logged."""

    def __init__(self, api, course: str = "", going: str = ""):
        self.api, self.course, self.going = api, course.lower(), going

    def _get(self, path, *a, **k):
        if not path.startswith("/v1/racecards"):
            return self.api._get(path, *a, **k)
        if k.get("skip"):
            return {"racecards": []}
        # every page first, then the filter: a busy day is more than one page, and a filtered page would look like the last one
        return {"racecards": [rc | ({"going": self.going} if self.going else {}) for rc in ownlive.cards(self.api, k["date"]) if self.course in str(rc.get("course") or "").lower()]}


def run(hist, hist_path: str, base, api, day: str, preview: bool = False, full: bool = False, course: str = "", going: str = "") -> str:
    if course or going:
        api, preview = OneTrack(api, course, going), True
    every = ownlive.cards(api, day)
    rcs = {g: ownlive.wanted(every, g, hcap=False) for g in REGIONS}
    if not any(rcs.values()):
        return f"No GB or Irish jumps non-handicaps on {day}.\n\n" + score(hist)
    print(f"  {len(rcs['GB'])} GB and {len(rcs['IRE'])} Irish races for {day}", flush=True)
    rows, why, had = guess(hist_path, base, api, rcs, day)
    bets = [r for r in rows if r["bet"]]
    out = [f"{'PREVIEW - nothing logged. ' if preview else ''}NON-HANDICAPS, GB and Ireland - {date.fromisoformat(day):%A %d %B} · PAPER ONLY, NOT PROVEN, never sent to Telegram",
           f"  {len(bets)} bets from {len({r['race'] for r in rows})} races · the best price is 10%+ over our guess at SP"
           + (" · left out: " + ", ".join(f"{k} {n}" for k, n in why.items()) if why else ""),
           f"  first prices found for {had:.0%} of tonight's prices" + ("" if had >= 0.5 else "  ⚠️ the test had these for nearly all: 'already shortened' is mostly blank")]
    if going:
        out.append(f"  priced as if the ground is {going.upper()}")
    for r in sorted(bets, key=lambda r: (r["off"], str(r["course"]))):
        out += [f"\n{r['off']} {r['course']} - {r['horse']}", f"  we guess SP {r['ours']:.1f} · {r['bookie']} {r['best']:g}"]
    if not preview:
        ownlive.log(hist.db, rows, "NH")
    return "\n".join(out) + (every_price(rows) if full else "") + "\n\n" + score(hist)
