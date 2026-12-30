"""RULE L - OUR OWN SP, live paper test (Harry 23 Dec 2026). Passed 2025 (+22% / +28%) and the locked 2026 (+21% / +20%) in ownsp.py.

Every evening, straight after the nightly job: price every runner in tomorrow's GB jumps handicaps from form alone (the SAME saved
model as the test: learnt 2016-23, levelled 2024, never refitted), and only then get the bookies' prices. A bet = one of the main
bookies is 25%+ bigger than our price, 20/1 or shorter. Paper only: listed on Telegram, logged, and judged on ONE number, the price
against Betfair SP, after 100 bets. As in the test, a race only counts if every runner is priced by 3+ bookies, and bets in races that
lose a runner afterwards are kept out of the score (the bookie would cut the price).

RULE L IRELAND (24 Dec): the same in Irish jumps handicaps (region="IRE"), with its own model, table and tally. Passed 2025 (+20% / +22%) and the
locked 2026 (+22% / +23%) in irish.py, and at the main bookies one at a time (+15% / +17% both years)."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import featuretable, ownsp
from .bspguess import CAP, MAXP, MIN_BK
from .factors import _num, code, grade_of
from .livetest import norm
from .oddshist import _dec, is_exchange

MODELS = {"GB": "value_model_ownsp.json", "IRE": "value_model_ownsp_ire.json"}   # deploy/update.sh leaves value_model*.json alone
EDGE, TARGET = ownsp.EDGE, 100
NAME = {"GB": "RULE L", "IRE": "RULE L IRELAND", "NH": "NON-HANDICAPS (nhlive.py)"}
RACES = {"GB": "GB jumps handicaps", "IRE": "Irish jumps handicaps"}
SAID = {"GB": "about +20% at the best price of ALL bookies", "IRE": "about +22% at the best price of ALL bookies, +15% at one main bookie",
        "NH": "+4% and +21% on the two halves of Ireland 2025, too few to trust"}
TAB = {"GB": "ownlive", "IRE": "ownlive_ire", "NH": "nhlive"}
MAIN = ("Bet365", "William Hill", "Ladbrokes", "Coral", "Betfred", "Paddy Power", "Betfair Sportsbook", "Sky Bet", "Bet Victor",
        "Boyle Sports", "Betway", "Unibet")
_KEY = {b.lower().replace(" ", ""): b for b in MAIN} | {"boylesports": "Boyle Sports", "skybet": "Sky Bet", "betvictor": "Bet Victor"}
TABLE = ("CREATE TABLE IF NOT EXISTS ownlive (day TEXT, race_id TEXT, horse_id TEXT, horse TEXT, course TEXT, off TEXT, ours REAL, best REAL,"
         " bookie TEXT, prices TEXT, bet INTEGER, ts TEXT, PRIMARY KEY (day, race_id, horse_id))")


def cards(api, day: str) -> list[dict]:
    """Every racecard for the day (Boxing Day alone is more than one page)."""
    out: list = []
    while True:
        got = api._get("/v1/racecards/pro", date=day, limit=100, skip=len(out)).get("racecards") or []
        out += got
        if len(got) < 100:
            return out


def wanted(rcs: list[dict], region: str = "GB", hcap: bool = True) -> list[dict]:
    """Jumps handicaps - or with hcap=False every other race over jumps, hunter chases left out."""
    def ok(rc):
        name = str(rc.get("race_name") or "").lower()
        return (str(rc.get("region") or "").upper() == region and code(str(rc.get("type") or "")) in ("H", "C")
                and ("handicap" in name or "h'cap" in name) == hcap and (hcap or "hunter" not in name) and len(runners(rc)) > 1 and "abandon" not in str(rc.get("race_status") or "").lower())
    return [rc for rc in rcs if ok(rc)]


def runners(rc: dict) -> list[dict]:
    rs = [r for r in rc.get("runners") or [] if r.get("horse_id") and str(r.get("number") or "").upper() != "NR"]
    return [r for r in rs if not reserve(r)] if str(rc.get("region") or "").upper() == "IRE" else rs


def reserve(r: dict) -> bool:
    """Irish cards carry reserves (R1, R2 ...), who only run if another horse comes out."""
    n = str(r.get("number") or "").strip()
    return bool(n) and not n.isdigit()


def _dist(rc: dict):
    y = _num(rc.get("distance_y") or rc.get("dist_y"))
    return round(y / 220, 1) if y else _num(str(rc.get("distance_f") or rc.get("dist_f") or "").rstrip("f"))


def to_rows(rcs: list[dict], day: str, hcap: int = 1) -> tuple[list, list]:
    """The races to come in the two shapes the tables read: (featuretable rows, ownsp rows). No result columns, of course."""
    a, b = [], []
    for rc in sorted(rcs, key=lambda x: (str(x.get("off_dt") or ""), str(x.get("race_id")))):
        rs = runners(rc)
        lbs = [_num(r.get("lbs") or r.get("weight_lbs")) for r in rs]
        top = max((w for w in lbs if w), default=None)
        for r, w in zip(rs, lbs):
            mark = _num(r.get("ofr") or r.get("or"))
            a.append((rc["race_id"], day, str(rc.get("off_dt") or ""), rc.get("course"), rc.get("type"), hcap, rc.get("going"), _dist(rc),
                      str(rc.get("race_class") or rc.get("class") or ""), grade_of(rc), str(rc.get("region") or "GB").upper(), top, r["horse_id"], r.get("horse"), None, 1, None, w,
                      _num(r.get("age")), mark))
            b.append((rc["race_id"], r["horse_id"], rc.get("type"), r.get("trainer_id"), r.get("jockey_id"), None, 1, None, None, mark,
                      _num(r.get("jockey_claim_lbs") or r.get("jockey_claim") or r.get("claim")), None))
    return a, b


def filled(a: list, b: list) -> str:
    """How much of what the model needs is on the cards. A field the feed has renamed would otherwise go missing quietly."""
    n = max(len(a), 1)
    got = {"mark": sum(x[19] is not None for x in a), "weight": sum(x[17] is not None for x in a), "age": sum(x[18] is not None for x in a),
           "trip": sum(x[7] is not None for x in a), "ground": sum(featuretable.going5(x[6]) >= 0 for x in a),
           "class": sum(bool(x[8]) or x[10] == "IRE" for x in a),   # no class in Ireland, in the test either
          
           "trainer": sum(bool(x[3]) for x in b), "jockey": sum(bool(x[4]) for x in b)}
    low = [f"{k} {v / n:.0%}" for k, v in got.items() if v < 0.9 * n]
    if not low:
        return "cards complete"
    dry = sorted({f"{x[3]} ('{x[6] or 'blank'}')" for x in a if featuretable.going5(x[6]) < 0})
    return "⚠️ MISSING FROM THE CARDS: " + ", ".join(low) + (" · no ground for " + ", ".join(dry) if dry and got["ground"] < 0.9 * n else "")


def model(hist_path: str, base, region: str = "GB") -> dict:
    """The model exactly as tested; made once from the factor table, then kept."""
    f = Path(base) / MODELS[region]
    if f.exists():
        return json.loads(f.read_text())
    print("  first run: learning the model (2016-23, levelled on 2024)", flush=True)
    m = ownsp.fit(ownsp.table(hist_path, base, last="2025-01-01", region=region))
    f.write_text(json.dumps(m))
    return m


def figures(hist_path: str, base, rcs: list[dict], day: str, region: str = "GB") -> dict:
    """Every runner's form figures, the same as the tests used. No bookie price is looked at."""
    a, b = to_rows(rcs, day)
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        fp = str(Path(tmp) / "tomorrow.sqlite")
        db = sqlite3.connect(hist_path, timeout=120)
        featuretable.build(db, fp, {}, write_from=day, progress=None, extra=a, prices=False)
        db.close()
        return ownsp.table(hist_path, base, first=day, last=nxt, feats=fp, extra=b, extra_gb={rc["race_id"] for rc in rcs}, region=region)


def price(hist_path: str, base, rcs: list[dict], day: str, region: str = "GB") -> dict:
    """{(race_id, horse_id): our SP}. No bookie price is looked at."""
    m = model(hist_path, base, region)
    d = figures(hist_path, base, rcs, day, region)
    if not len(d["race"]):
        return {}
    return {(r, h): float(p) for r, h, p in zip(d["race"], d["horse"], ownsp.apply(m, d))}


def bookies(r: dict) -> dict:
    out = {}
    for o in r.get("odds") or []:
        b, p = str(o.get("bookmaker") or "").strip(), _dec(o.get("decimal"))
        if b and p and not is_exchange(b):
            out[b] = p
    return out


def choose(rcs: list[dict], ours: dict, day: str) -> tuple[list[dict], list[str]]:
    """(every priced runner, with bet = True on the bets; races left out)."""
    out, skipped = [], []
    for rc in sorted(rcs, key=lambda x: str(x.get("off_dt") or "")):
        rs = runners(rc)
        px = [bookies(r) for r in rs]
        when = str(rc.get("off_time") or "")
        try:
            from zoneinfo import ZoneInfo
            when = datetime.fromisoformat(str(rc["off_dt"])).astimezone(ZoneInfo("Europe/London")).strftime("%H:%M")
        except (KeyError, ValueError):
            pass
        if any((rc["race_id"], r["horse_id"]) not in ours for r in rs):
            skipped.append(f"{when} {rc.get('course')} (we have no price)")
            continue
        few = sum(len(p) < MIN_BK for p in px)
        if few:
            skipped.append(f"{when} {rc.get('course')} ({len(rs) - few} of {len(rs)} horses priced)")
        for r, p in zip(rs, px):
            mine = ours[(rc["race_id"], r["horse_id"])]
            main = {_KEY[b.lower().replace(" ", "")]: v for b, v in p.items() if b.lower().replace(" ", "") in _KEY}
            good = {b: v for b, v in main.items() if mine * EDGE <= v <= MAXP}
            top = max(main, key=main.get) if main else None
            out.append(dict(day=day, race=rc["race_id"], hid=r["horse_id"], horse=r.get("horse"), course=rc.get("course"), off=when, ours=mine,
                            best=max(good.values()) if good else (main[top] if top else 0.0), bookie=max(good, key=good.get) if good else top, good=good,
                            main=main, bet=bool(good) and not few, whole=not few))
    return out, skipped


def log(db, rows: list[dict], region: str = "GB") -> int:
    """First list of the day stands: running it again never changes what was logged."""
    tab = TAB[region]
    db.execute(TABLE.replace("ownlive", tab))
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    rows = [r for r in rows if r["whole"]]   # a race not priced up yet can still be logged by a later run
    done = {r for r, in db.execute(f"SELECT DISTINCT race_id FROM {tab} WHERE day=?", (rows[0]["day"] if rows else "",))}
    new = [r for r in rows if r["race"] not in done]
    db.executemany(f"INSERT OR IGNORE INTO {tab} VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
        (r["day"], r["race"], r["hid"], r["horse"], r["course"], r["off"], r["ours"], r["best"], r["bookie"], json.dumps(r["main"]), int(r["bet"]), ts)
        for r in new])
    db.commit()
    return len(new)


def quick(hist_path: str) -> dict:
    """Every past run's time figure, as in rules --missed. The clock below is only a mark on the list: it never decides a bet."""
    from . import missed
    from .rules import race_time_flags
    db = sqlite3.connect(hist_path, timeout=120)
    try:
        return missed.figures(race_time_flags(db, tracks=None, source="careers", walk=True), {})
    finally:
        db.close()


def clocks(runs: list[tuple], figs: dict) -> dict:
    """{(day, race, horse_id): place on times at similar tracks, 0 = none}. runs: (day, race, horse_id, course), whole races, times from before the day only."""
    from . import missed
    if not runs:
        return {}
    day, race, hid, crs = zip(*runs)
    return {k: int(r) for k, r in zip(zip(day, race, hid), missed.ranks(race, hid, crs, day, figs)["any"])}


def mark(db, region: str, figs: dict) -> int:
    """Save the clocks of every logged race that hasn't got them yet."""
    db.execute("CREATE TABLE IF NOT EXISTS ownclock (tab TEXT, day TEXT, race_id TEXT, horse_id TEXT, place INTEGER, PRIMARY KEY (tab, day, race_id, horse_id))")
    tab = TAB[region]
    todo = db.execute(f"SELECT day, race_id, horse_id, course FROM {tab} t WHERE NOT EXISTS (SELECT 1 FROM ownclock c WHERE c.tab=? AND c.day=t.day AND c.race_id=t.race_id)", (tab,)).fetchall()
    got = clocks(todo, figs)
    db.executemany("INSERT OR IGNORE INTO ownclock VALUES (?,?,?,?,?)", [(tab, *k, p) for k, p in got.items()])
    db.commit()
    return len(got)


def clock_score(hist, region: str) -> str:
    """The tally again: bets with a clock (quickest or 2nd quickest) against the rest."""
    if not hist.db.execute("SELECT 1 FROM sqlite_master WHERE name='ownclock'").fetchone():
        return ""
    got = {(d, r, h): p for d, r, h, p in hist.db.execute("SELECT day, race_id, horse_id, place FROM ownclock WHERE tab=?", (TAB[region],))}
    if not got:
        return ""
    fast = {k for k, p in got.items() if p in (1, 2)}
    return "\n" + "\n".join(score(hist, region, only=ks, label=lab) for lab, ks in (("  ⏱ quickest two on times", fast), ("  the rest", set(got) - fast)))


def text(rows: list[dict], skipped: list[str], day: str, region: str = "GB") -> str:
    bets = [r for r in rows if r["bet"]]
    out = [f"🧮 {NAME[region]} · OUR OWN SP - {date.fromisoformat(day):%A %d %B}", f"PAPER ONLY. {len(bets)} bets from {len({r['race'] for r in rows if r['whole']})} {RACES[region]} · "
           "a bookie 25%+ bigger than the price we make it"]
    for r in bets:
        ps = " · ".join(f"{b} {p:g}" for b, p in sorted(r["good"].items(), key=lambda x: -x[1]))
        out.append(f"\n{r['off']} {r['course']} - {r['horse']}{' ✅' if r.get('tick') else ''}{' ⏱' if r.get('clock') in (1, 2) else ''}\n  we say {r['ours']:.1f} · back at {r['ours'] * EDGE:.1f} or bigger\n  {ps}")
    if any(r.get("clock") in (1, 2) for r in bets):
        out.append("\n⏱ = quickest or 2nd quickest on times at similar tracks. Just a mark: every bet above counts the same")
    if any(r.get("tick") for r in bets):
        out.append("\n✅ = our price mixed with the bookies' says it's too big as well. Just a mark: every bet above counts the same")
    if skipped:
        out.append(f"\nLeft out, not every horse is priced by {MIN_BK}+ bookies yet: {', '.join(skipped)}")
    return "\n".join(out)


def tonight(db, day: str, most: int | None = None) -> str:
    """Harry 27 Dec: '10 bets a day is perfect for me'. One message for GB and Ireland together: the `most` bets whose price is furthest above ours. Which ten is
    only a way of keeping the list short: every bet stays logged and counts in the tally.
    Harry 29 Dec, after --nowlist: 'send through every class 4/5, leave the others, don't worry about !' - so no limit unless `most` is given, and a ⚠️ is
    only a mark now: in Class 4-5 it's 1 bet in 12 and those did no worse (+19.8% and +23.8% v +28.6% and +19.2%)."""
    from .classmark import LOW, classes
    from .gapmark import STAR, big
    from .laidmark import marked as laid_
    rows, priced, laid, cls = [], {}, laid_(db), classes(db)
    has = lambda t: db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone()  # noqa: E731
    for region in ("GB", "IRE"):
        tab = TAB[region]
        if not has(tab):
            priced[region] = 0
            continue
        priced[region] = db.execute(f"SELECT COUNT(DISTINCT race_id) FROM {tab} WHERE day=?", (day,)).fetchone()[0]
        tick_ = {(r, h) for r, h in db.execute("SELECT race_id, horse_id FROM owntick WHERE tab=? AND day=? AND tick=1", (tab, day))} if has("owntick") else set()
        quick_ = {(r, h) for r, h in db.execute("SELECT race_id, horse_id FROM ownclock WHERE tab=? AND day=? AND place IN (1, 2)", (tab, day))} if has("ownclock") else set()
        old_ = {(r, h) for r, h in db.execute("SELECT race_id, horse_id FROM ownold WHERE tab=? AND day=? AND old=1", (tab, day))} if has("ownold") else set()
        for rid, hid, horse, crs, off, ours, best, px in db.execute(f"SELECT race_id, horse_id, horse, course, off, ours, best, prices FROM {tab} WHERE day=? AND bet=1", (day,)):
            rows.append(dict(horse=horse, course=crs, off=off, ours=ours, best=best, over=best / ours, tick=(rid, hid) in tick_, clock=(rid, hid) in quick_, old=(rid, hid) in old_, laid=laid.get((day, norm(horse)), (False, None)),
                             high=region == "GB" and cls.get((day, rid)) is not None and cls[(day, rid)] not in LOW,   # Harry 29 Dec: GB Class 4 and 5 only. A class we couldn't read stays in
                             good={b: v for b, v in json.loads(px).items() if ours * EDGE <= v <= MAXP}))
    low = [r for r in rows if not r["high"]]
    top, posh = sorted(low, key=lambda r: -r["over"])[:most], len(rows) - len(low)
    out = [f"🧮 RULE L · {date.fromisoformat(day):%A %d %B}",
           f"PAPER ONLY. {len(rows)} bets from {priced['GB']} GB and {priced['IRE']} Irish handicaps" + (f" - here are the {most} furthest above our price" if most and len(low) > most else "")
           + (f"\n{posh} left out: Class 1 to 3" if posh else "")]
    for r in sorted(top, key=lambda r: (r["off"], r["course"])):
        ps = " · ".join(f"{b} {p:g}" for b, p in sorted(r["good"].items(), key=lambda x: -x[1]))
        out.append(f"\n{r['off']} {r['course']} - {r['horse']}{' ' + STAR if big(r['best'], r['ours']) else ''}{' 🔥' if r['old'] else ''}{' ⚠️' if r['laid'][0] else ''}{' ✅' if r['tick'] else ''}{' ⏱' if r['clock'] else ''}\n  we say {r['ours']:.1f} · back at {r['ours'] * EDGE:.1f} or bigger\n  {ps}")
    if any(big(r["best"], r["ours"]) for r in top):
        out.append(f"\n{STAR} = 50% or more above our price")
    if any(r["old"] for r in top):
        out.append("\n🔥 = good old form")
    if any(r["laid"][0] for r in top):
        out.append("\n⚠️ = Betfair is too big as well")
    if len(rows) > len(top):
        out.append(f"\nThe other {len(rows) - len(top)} are saved and scored as well")
    return "\n".join(out)


def every_price(rows: list[dict]) -> str:
    """Our price for every runner, race by race."""
    by = defaultdict(list)
    for r in rows:
        by[(r["off"], r["course"], r["race"])].append(r)
    out = []
    for (off, crs, _r), rs in sorted(by.items(), key=lambda x: x[0][:2]):
        out.append(f"\n{off} {crs}")
        out += [f"  {r['horse']}: we say {r['ours']:.1f}" + (f" · best main bookie {r['best']:g} {r['bookie']}" if r["best"] else " · no bookie price yet") + ("  <- BET" if r["bet"] else "")
                for r in sorted(rs, key=lambda r: r["ours"])]
    return "\n".join(out)


def settle(hist, api) -> list[str]:
    """Fetch the results of logged days the evening job hasn't got to yet, today included. Not marked as done: the evening job still fetches
    them again once the ratings are in."""
    db, days = hist.db, set()
    for tab in TAB.values():
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (tab,)).fetchone():
            days |= {d for d, in db.execute(f"SELECT DISTINCT day FROM {tab} WHERE bet=1 AND day <= ?", (date.today().isoformat(),))}
    got = []
    for d in sorted(days - {r[0] for r in db.execute("SELECT day FROM days")}):
        try:
            got.append(f"{d}: {hist.fetch_day(api, d, mark=False)} results")
        except Exception as e:  # noqa: BLE001 - no results just means the tally waits
            got.append(f"{d}: couldn't fetch the results ({e})")
    return got


def score(hist, region: str = "GB", pick=None, label: str = "", only=None) -> str:
    """The tally: price taken against Betfair SP. pick(prices, ours): the price to score instead of the one logged (None = no bet). only: just these (day, race_id, horse_id)."""
    db = hist.db
    db.execute(TABLE.replace("ownlive", TAB[region]))
    rows = db.execute(f"SELECT day, race_id, horse, ours, best, bet, prices, horse_id FROM {TAB[region]}").fetchall()
    if only is not None:
        rows = [r[:5] + (int(bool(r[5]) and (r[0], r[1], r[7]) in only),) + r[6:] for r in rows]
    if pick:
        got = [pick(json.loads(r[6]), r[3]) if r[5] else None for r in rows]
        rows = [r[:4] + (p, int(p is not None)) for r, p in zip(rows, got)]
    if not any(r[5] for r in rows):
        return f"{label or NAME[region]}: no bets logged yet"
    sp: dict = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='bspall'").fetchone():
        sp = {(str(d)[:10], norm(h)): b for d, h, b in db.execute("SELECT day, horse, bsp FROM bspall WHERE bsp > 1")}
    days, ran, won = {r[0] for r in rows}, set(), set()
    for d, rc in hist.races():
        if d in days:
            for rn in rc.get("runners") or []:
                if str(rn.get("position") or "").strip().upper() != "NR":
                    ran.add((d, norm(rn.get("horse"))))
                if str(rn.get("position") or "").strip() == "1":
                    won.add((d, norm(rn.get("horse"))))
    race = defaultdict(list)
    for r in rows:
        race[(r[0], r[1])].append(r)
    got, wait, nr, nosp = [], 0, 0, 0
    for (d, _rid), rs in race.items():
        bets, keys = [r for r in rs if r[5]], [(d, norm(r[2])) for r in rs]
        if not any(k in ran for k in keys):
            wait += len(bets)
        elif not all(k in ran for k in keys):
            nr += len(bets)
        else:
            for r in bets:
                b = sp.get((d, norm(r[2])))
                if b:
                    got.append((r[4], b, r[3], (d, norm(r[2])) in won))
                else:
                    nosp += 1
    out = f"{label or NAME[region]} SO FAR: {len(got)} of {TARGET} bets"
    if got:
        p, b, o, w = (np.array([g[k] for g in got], float) for k in range(4))
        v = np.minimum(p / b, CAP) - 1
        gt = 2 * v.std(ddof=1) / np.sqrt(len(v)) if len(v) > 1 else float("nan")
        out += (f" · worth {v.mean():+.1%} against SP (give or take {gt:.1%}; the test said {SAID[region]}) · went off shorter than taken {np.mean(b < p):.0%} · "
                f"{int(w.sum())} won v {np.sum(1 / b):.1f} expected")
    more = [f"{n} {t}" for n, t in ((wait, "waiting for results"), (nr, "in races that lost a runner (not counted)"), (nosp, "with no SP on file")) if n]
    return out + (" · " + ", ".join(more) if more else "")


# Tattersalls Rule 4: (a non-runner priced up to these decimal odds, taken off the winnings)
RULE4 = ((1.115, .90), (1.19, .85), (1.26, .80), (1.31, .75), (1.41, .70), (1.54, .65), (1.62, .60), (1.81, .55), (1.96, .50), (2.21, .45), (2.51, .40),
         (2.76, .35), (3.26, .30), (4.01, .25), (5.01, .20), (6.51, .15), (10.01, .10), (15.01, .05))


def cut(gone: list[float]) -> float:
    """How much of the winnings goes when horses at these prices come out (90% at most)."""
    return min(sum(next((d for top, d in RULE4 if p <= top), 0.0) for p in gone), 0.90)


def paid(hist, regions=("GB", "IRE")) -> list[dict]:
    """Harry 27 Dec: 'it won't void my bets, so how do we add that' - every logged bet whose horse ran, the price cut by Rule 4 for horses that came out.
    An estimate: a non-runner's price is the best main bookie's when the list was made (ours if there was none), not the one on the day."""
    db, has = hist.db, lambda t: hist.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone()
    race = defaultdict(list)
    for region in regions:
        if has(TAB[region]):
            for r in db.execute(f"SELECT day, race_id, horse, ours, best, bet FROM {TAB[region]}"):
                race[(region, r[0], r[1])].append(r)
    sp = {(str(d)[:10], norm(h)): b for d, h, b in db.execute("SELECT day, horse, bsp FROM bspall WHERE bsp > 1")} if has("bspall") else {}
    days, pos = {k[1] for k in race}, {}
    for d, rc in hist.races():
        if d in days:
            for rn in rc.get("runners") or []:
                pos[(d, norm(rn.get("horse")))] = str(rn.get("position") or "").strip().upper()
    out = []
    for (region, d, rid), rs in race.items():
        ran = [pos.get((d, norm(r[2])), "NR") != "NR" for r in rs]
        if not any(ran):
            continue
        off = cut([r[4] or r[3] for r, k in zip(rs, ran) if not k])
        for r, k in zip(rs, ran):
            b = sp.get((d, norm(r[2])))
            if r[5] and k and b:
                out.append(dict(day=d, key=norm(r[2]), price=1 + (r[4] - 1) * (1 - off), off=off, sp=b, won=pos[(d, norm(r[2]))] == "1", region=region, race=rid, ours=r[3], best=r[4]))
    return out


def paid_line(rows: list[dict], label: str) -> str:
    """The second total. Never the one Rule L is judged on: that stays score()."""
    if not rows:
        return f"{label}: nothing yet"
    v = np.array([min(r["price"] / r["sp"], CAP) - 1 for r in rows])
    gt = f" (give or take {2 * v.std(ddof=1) / np.sqrt(len(v)):.1%})" if len(v) > 1 else ""
    pts, sps = sum(r["price"] - 1 if r["won"] else -1 for r in rows), sum((r["sp"] - 1) * 0.98 if r["won"] else -1 for r in rows)
    return (f"{label}: {len(v)} bets, {sum(r['off'] > 0 for r in rows)} with the price cut · worth {v.mean():+.1%}{gt} · beat SP with {int((v > 0).sum())} · "
            f"{sum(r['won'] for r in rows)} won v {sum(1 / r['sp'] for r in rows):.1f} expected · £5 on each: £{5 * pts:+.0f}, at SP £{5 * sps:+.0f}")


def daysheet(hist, day: str) -> str:
    """Harry 27 Dec: 'score today's bets' - every logged bet of one day, GB and Ireland: price logged, Betfair SP, where it finished, and the
    day's worth and win/loss at one point a bet. A look only: the verdict stays with the tally (score), and bets in races that lost a runner are shown but not counted, as there."""
    db = hist.db
    has = lambda t: db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone()  # noqa: E731
    sp = {norm(h): b for h, b in db.execute("SELECT horse, bsp FROM bspall WHERE substr(day, 1, 10)=? AND bsp > 1", (day,))} if has("bspall") else {}
    pos: dict = {}
    for d, rc in hist.races():
        if d == day:
            for rn in rc.get("runners") or []:
                pos[norm(rn.get("horse"))] = str(rn.get("position") or "").strip()
    out, worth, took, atsp, won = [f"RULE L'S BETS, {date.fromisoformat(day):%A %d %B}"], [], 0.0, 0.0, 0
    n, real = 0, {r['key']: r for r in paid(hist) if r['day'] == day}
    from .oldmark import marked
    fire = marked(db)
    from .gapmark import STAR, big
    from .laidmark import marked as laid_
    laid = laid_(db)
    for region in ("GB", "IRE"):
        if not has(TAB[region]):
            continue
        race = defaultdict(list)
        for r in db.execute(f"SELECT race_id, horse, course, off, best, bet, bookie, ours FROM {TAB[region]} WHERE day=? ORDER BY off, course", (day,)):
            race[r[0]].append(r)
        for rs in race.values():
            keys = [norm(r[1]) for r in rs]
            run, whole = any(k in pos for k in keys), all(k in pos and pos[k].upper() != "NR" for k in keys)
            for _rid, horse, crs, off, best, bet, bookie, ours in rs:
                if not bet:
                    continue
                n += 1
                k = norm(horse)
                b, p = sp.get(k), pos.get(k)
                line = f"{off} {crs} - {horse}{' ' + STAR if big(best, ours) else ''}{' 🔥' if fire.get((day, k)) else ''}{' ⚠️' if laid.get((day, k), (False,))[0] else ''}: took {best:g} {bookie or ''}".rstrip() + (f", SP {b:g}" if b else ", no SP yet")
                if not run:
                    out.append(line + " · no result yet")
                    continue
                line += " · " + ("WON" if p == "1" else "non-runner" if p is None or p.upper() == "NR" else f"finished {p}" if p.isdigit() else p or "no position")
                if not whole:
                    r = real.get(k)
                    out.append(line + " · not in the main total, the race lost a runner" + (f" · you'd be paid {r['price']:.1f}, {min(r['price'] / b, CAP) - 1:+.0%}" if r else ""))
                    continue
                if not b:
                    out.append(line)
                    continue
                worth.append(min(best / b, CAP) - 1)
                w = p == "1"
                won, took, atsp = won + w, took + (best - 1 if w else -1), atsp + ((b - 1) * 0.98 if w else -1)
                out.append(line + f" · {worth[-1]:+.0%}")
    if not n:
        return f"{day}: no bets logged"
    if worth:
        out.append(f"\n{len(worth)} of {n} counted · beat SP with {sum(v > 0 for v in worth)} · worth {np.mean(worth):+.1%} · {won} won · "
                   f"one point on each: {took:+.1f} at the prices taken, {atsp:+.1f} at SP")
    if real:
        out.append("\n" + paid_line(list(real.values()), "AS YOU'D BE PAID"))
    return "\n".join(out)


def post(txt: str, send) -> None:
    """Long days go out as several messages, a bet never cut in half."""
    chunk = ""
    for part in txt.split("\n\n"):
        for bit in ([part] if len(part) < 3500 else part.split("\n")):
            if len(chunk) + len(bit) > 3700:
                send(chunk)
                chunk = ""
            chunk += bit + "\n\n"
    if chunk.strip():
        send(chunk.strip())


def backed_edge() -> float:
    from .backed import EDGE as over      # 10%, as in the test (rule L's own 25% is EDGE here)
    return over


def run(hist, hist_path: str, base, api, day: str, send=None, preview: bool = False, full: bool = False, region: str = "GB") -> str:
    rcs = wanted(cards(api, day), region)
    if not rcs:
        return f"No {RACES[region]} on {day}."
    print(f"  pricing {sum(len(runners(rc)) for rc in rcs)} runners in {len(rcs)} races for {day}", flush=True)
    check = filled(*to_rows(rcs, day))
    print("  " + check, flush=True)
    out = sum(reserve(r) for rc in rcs for r in rc.get("runners") or []) if region == "IRE" else 0
    if out:
        print(f"  {out} reserves / non-runners left off", flush=True)
    ours = price(hist_path, base, rcs, day, region)
    figs = None
    try:
        figs = quick(hist_path)
    except Exception as e:  # noqa: BLE001 - the clock is an extra: the list goes out without it
        print(f"  no times tonight: {e}", flush=True)
    from . import tick
    mix = form = None
    try:
        mix = tick.saved(base) if figs is not None else None
        form = figures(hist_path, base, rcs, day, region) if mix else None
    except Exception as e:  # noqa: BLE001 - the tick is an extra too
        print(f"  no ticks tonight: {e}", flush=True)
    fresh = {rc["race_id"]: rc for rc in wanted(cards(api, day), region)}   # our prices are made: only now the bookies', as they stand this minute
    rows, skipped = choose([fresh[rc["race_id"]] for rc in rcs if rc["race_id"] in fresh], ours, day)
    if figs is not None:
        place = clocks([(day, r["race"], r["hid"], r["course"]) for r in rows], figs)
        for r in rows:
            r["clock"] = place[(day, r["race"], r["hid"])]
    if form is not None:
        try:
            has = {r["race"] for r in rows if r["bet"] and r["whole"]}
            guess, had = tick.mixed(mix, form, ours, [rc for rid, rc in fresh.items() if rid in has], api, figs, day)
            for r in rows:
                r["mixed"] = guess.get((r["race"], r["hid"]))
                r["tick"] = bool(r["mixed"] and r["best"] and r["best"] >= backed_edge() * r["mixed"])
            print(f"  ticks: {sum(r['bet'] and r['tick'] for r in rows)} of {sum(r['bet'] for r in rows)} bets · first prices found for {had:.0%}"
                  + ("" if had >= 0.5 else " ⚠️ the test had nearly all of them"), flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"  no ticks tonight: {e}", flush=True)
            for r in rows:
                r["mixed"], r["tick"] = None, False
    txt = text(rows, skipped, day, region) + ("" if check == "cards complete" else f"\n\n{check}")
    if not preview:
        hist.db.execute(TABLE.replace("ownlive", TAB[region]))
        old = {r for r, in hist.db.execute(f"SELECT DISTINCT race_id FROM {TAB[region]} WHERE day=?", (day,))}
        log(hist.db, rows, region)
        tick.save(hist.db, TAB[region], [r for r in rows if r["whole"] and r["race"] not in old])
        if figs is not None:
            mark(hist.db, region, figs)
        txt += "\n\n" + score(hist, region) + tick.score(hist, region) + clock_score(hist, region)
        if send:
            post(txt, send)
    else:
        txt = "PREVIEW - nothing logged or sent\n" + txt
    return txt + ("\n\nEVERY PRICE" + every_price(rows) if full else "")
