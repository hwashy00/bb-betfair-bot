"""Racing backtests against Betfair SP on 12 months of UK/IRE results from The Racing API (Standard plan).

  download: one date at a time, raw race JSON into history.sqlite (stays on the server)
  backtest: every runner's running style from its PREVIOUS runs only (no peeking at the race itself),
            then ROI backing at BSP (2% commission on winnings) and A/E (wins / BSP-implied wins),
            split by style x race type / going / distance / field size / course.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections import defaultdict
from datetime import date, timedelta

from .pace import RacingApi, style_of_comment

log = logging.getLogger(__name__)


class History:
    def __init__(self, path: str):
        # Plain rollback journal (WAL got corrupted once with several jobs at once): one heavy job at a time.
        self.db = sqlite3.connect(path, timeout=120)
        self.db.execute("CREATE TABLE IF NOT EXISTS races (race_id TEXT PRIMARY KEY, day TEXT, raw TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS days (day TEXT PRIMARY KEY, n INTEGER)")
        self.db.commit()

    def download(self, api: RacingApi, days: int = 365, regions=("gb", "ire")) -> int:
        today = date.today()
        got = 0
        done = {r[0] for r in self.db.execute("SELECT day FROM days")}
        for i in range(days, 0, -1):
            d = (today - timedelta(days=i)).isoformat()
            if d in done:
                continue
            n = self.fetch_day(api, d, regions)
            got += n
            if i % 30 == 0:
                log.info("history: up to %s, %d races so far", d, got)
        return got

    def fetch_day(self, api: RacingApi, d: str, regions=("gb", "ire"), mark: bool = True) -> int:
        """All results for one day. mark=False for a day still in progress (today): it gets fetched again later."""
        n, skip = 0, 0
        today = d == date.today().isoformat()
        while True:
            if today:  # the date-range endpoint only has finished days; today's results live here
                data = api._get("/v1/results/today", region=list(regions), limit=100, skip=skip)
            else:
                data = api._get("/v1/results", start_date=d, end_date=d, region=list(regions), limit=100, skip=skip)
            races = data.get("results") or []
            for rc in races:
                rid = str(rc.get("race_id") or f"{d}-{rc.get('course')}-{rc.get('off') or rc.get('time')}")
                self.db.execute("INSERT OR REPLACE INTO races VALUES (?,?,?)", (rid, d, json.dumps(rc)))
            n += len(races)
            if len(races) < 100:
                break
            skip += 100
        if mark:
            self.db.execute("INSERT OR REPLACE INTO days VALUES (?,?)", (d, n))
        self.db.commit()
        return n

    def races(self):
        for day, raw in self.db.execute("SELECT day, raw FROM races ORDER BY day, race_id"):
            yield day, json.loads(raw)


def _f(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _won(pos) -> bool:
    return str(pos).strip() == "1"


def _dist_bucket(rc) -> str:
    y = _f(rc.get("dist_y"))
    f = _f(rc.get("dist_f")) if y is None else y / 220
    if f is None:
        return "?"
    return "5-6f" if f < 6.5 else "7-8f" if f < 8.5 else "9-12f" if f < 12.5 else "13-20f" if f < 20.5 else "20f+"


EXCHANGES = ("betfair exchange", "matchbook", "smarkets", "betdaq", "betconnect", "exchange")


def is_exchange(name) -> bool:
    """Exchange prices in the odds feeds are thin early on (a few quid at silly prices) and pay commission,
    so 'best bookie price' must leave them out."""
    n = str(name or "").lower()
    return any(x in n for x in EXCHANGES)


def bookie_prices(odds) -> list[tuple[float, str]]:
    """(decimal, bookmaker) for real bookmakers only."""
    out = []
    for o in odds or []:
        if is_exchange(o.get("bookmaker")):
            continue
        p = _f(o.get("decimal"))
        if p and p > 1:
            out.append((p, o.get("bookmaker") or ""))
    return out


def _going(g: str) -> str:
    g = (g or "").lower()
    if "heavy" in g or "soft" in g:
        return "soft/heavy"
    if "firm" in g or "fast" in g:
        return "firm/fast"
    if "standard" in g or "slow" in g:
        return "AW"
    return "good" if "good" in g else (g or "?")


def runner_rows(hist: History):
    """One row per runner with a BSP, style from its previous runs (chronological, no lookahead)."""
    past: dict[str, list[str]] = defaultdict(list)  # horse_id -> styles of earlier runs, newest last
    for day, rc in hist.races():
        runners = rc.get("runners") or []
        field = len(runners)
        rtype = str(rc.get("type") or "?")
        for rn in runners:
            hid = rn.get("horse_id")
            prev = [s for s in past.get(hid, [])[-6:]]
            style = None
            if len(prev) >= 2:
                avg = sum({"F": 1, "P": 2, "M": 3, "H": 4}[s] for s in prev) / len(prev)
                style = "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"
            bsp = _f(rn.get("bsp"))
            if bsp:
                yield {
                    "day": day, "course": rc.get("course", "?"), "type": rtype, "going": _going(rc.get("going")),
                    "dist": _dist_bucket(rc), "field": "2-7" if field <= 7 else "8-11" if field <= 11 else "12+",
                    "style": style or "?", "bsp": bsp, "won": _won(rn.get("position")),
                }
        for rn in runners:  # learn from this race AFTER using it
            st = style_of_comment(rn.get("comment") or "")
            if st and rn.get("horse_id"):
                past[rn["horse_id"]].append(st)


def summarise(rows: list[dict], key, commission: float = 0.02, min_n: int = 300) -> list[tuple]:
    """[(group, n, wins, ROI at BSP, A/E)] best first."""
    g: dict = defaultdict(lambda: [0, 0, 0.0, 0.0])
    for r in rows:
        k = key(r)
        if k is None:
            continue
        s = g[k]
        s[0] += 1
        s[1] += r["won"]
        s[2] += (r["bsp"] - 1) * (1 - commission) if r["won"] else -1.0
        s[3] += 1 / r["bsp"]
    out = [(k, n, w, pl / n, (w / e) if e else 0) for k, (n, w, pl, e) in g.items() if n >= min_n]
    return sorted(out, key=lambda t: -t[3])


def report(hist: History, min_n: int = 300) -> str:
    rows = list(runner_rows(hist))
    lines = [f"{len(rows):,} runners with BSP · {len({r['day'] for r in rows})} days",
             "ROI = backing every runner at BSP, after 2% commission. A/E > 1 = beats the market."]

    def block(title, key, top=12):
        res = summarise(rows, key, min_n=min_n)
        if not res:
            return
        lines.append(f"\n== {title} ==")
        for k, n, w, roi, ae in res[:top]:
            label = " · ".join(map(str, k)) if isinstance(k, tuple) else str(k)
            lines.append(f"{label[:44]:44} n={n:6,} win {w / n * 100:4.1f}%  ROI {roi * 100:+6.1f}%  A/E {ae:.2f}")
        if len(res) > top:
            lines.append("  ... worst:")
            for k, n, w, roi, ae in res[-3:]:
                label = " · ".join(map(str, k)) if isinstance(k, tuple) else str(k)
                lines.append(f"{label[:44]:44} n={n:6,} win {w / n * 100:4.1f}%  ROI {roi * 100:+6.1f}%  A/E {ae:.2f}")

    block("by running style", lambda r: r["style"])
    block("style x race type", lambda r: (r["style"], r["type"]))
    block("style x going", lambda r: (r["style"], r["going"]))
    block("style x distance", lambda r: (r["style"], r["dist"]))
    block("style x field size", lambda r: (r["style"], r["field"]))
    block("front-runners by course", lambda r: r["course"] if r["style"] == "F" else None, top=10)
    block("hold-up horses by course", lambda r: r["course"] if r["style"] == "H" else None, top=10)
    block("price band", lambda r: "<3" if r["bsp"] < 3 else "3-6" if r["bsp"] < 6 else "6-12" if r["bsp"] < 12
          else "12-25" if r["bsp"] < 25 else "25+")
    return "\n".join(lines)


# ---------- edge finder: discover on the first half, confirm on the second ----------
GROUPINGS = {
    "style·type": lambda r: (r["style"], r["type"]),
    "style·going": lambda r: (r["style"], r["going"]),
    "style·dist": lambda r: (r["style"], r["dist"]),
    "style·field": lambda r: (r["style"], r["field"]),
    "style·course": lambda r: (r["style"], r["course"]),
    "style·type·going": lambda r: (r["style"], r["type"], r["going"]),
    "style·type·dist": lambda r: (r["style"], r["type"], r["dist"]),
    "style·course·dist": lambda r: (r["style"], r["course"], r["dist"]),
}


def stats(rows, commission: float = 0.02, cap: float = 50.0) -> dict:
    """A/E with a z-score (how many standard errors from 'no edge'), and ROI ignoring BSP > cap
    (a few 100/1 winners otherwise decide everything)."""
    n = len(rows)
    w = sum(r["won"] for r in rows)
    e = sum(1 / r["bsp"] for r in rows)
    var = sum((1 / r["bsp"]) * (1 - 1 / r["bsp"]) for r in rows)
    capped = [r for r in rows if r["bsp"] <= cap]
    pl = sum((r["bsp"] - 1) * (1 - commission) if r["won"] else -1.0 for r in capped)
    return {"n": n, "w": w, "ae": (w / e) if e else 0, "z": ((w - e) / var ** 0.5) if var else 0,
            "roi": (pl / len(capped)) if capped else 0}


def edge_finder(hist: History, min_n: int = 150, z_find: float = 2.0) -> str:
    rows = [r for r in runner_rows(hist) if r["style"] != "?"]
    days = sorted({r["day"] for r in rows})
    if len(days) < 60:
        return "not enough history for a split test"
    mid = days[len(days) // 2]
    first = [r for r in rows if r["day"] < mid]
    second = [r for r in rows if r["day"] >= mid]
    tested, found = 0, []
    for gname, key in GROUPINGS.items():
        g1, g2 = defaultdict(list), defaultdict(list)
        for r in first:
            g1[key(r)].append(r)
        for r in second:
            g2[key(r)].append(r)
        for k, rs in g1.items():
            if len(rs) < min_n:
                continue
            tested += 1
            a = stats(rs)
            if abs(a["z"]) >= z_find:
                b = stats(g2.get(k, []))
                found.append((gname, k, a, b))
    held = [f for f in found if f[3]["n"] >= min_n // 2 and (f[3]["z"] > 1.0) == (f[2]["z"] > 0)
            and abs(f[3]["z"]) > 1.0]
    lines = [f"Edge finder: {tested} angles tested on {days[0]}..{mid}, checked on {mid}..{days[-1]}",
             f"{len(found)} looked like an edge in the first half (|z|>={z_find}); by luck alone expect ~{tested * 0.045:.0f}.",
             f"{len(held)} held up in the second half (same direction, |z|>1):",
             "  angle                                   | 1st half n  A/E  z    | 2nd half n  A/E  z    ROI(bsp<=50)"]
    for gname, k, a, b in sorted(held, key=lambda f: -abs(f[3]["z"])):
        label = " · ".join(map(str, k))
        lines.append(f"  {label[:40]:40}| {a['n']:6} {a['ae']:.2f} {a['z']:+.1f} | {b['n']:6} {b['ae']:.2f} "
                     f"{b['z']:+.1f} {b['roi'] * 100:+.1f}%")
    flops = [f for f in found if f not in held][:8]
    if flops:
        lines.append("\nLooked good in the first half but vanished (luck):")
        for gname, k, a, b in flops:
            lines.append(f"  {' · '.join(map(str, k))[:40]:40}| A/E {a['ae']:.2f} z {a['z']:+.1f} -> {b['ae']:.2f} z {b['z']:+.1f}")
    return "\n".join(lines)


# ---------- pedigree: which sires' (or damsires') stock suit a race type ----------
def pedigree_rows(hist: History, type_word: str = "nh flat", min_f: float = 15.0, max_f: float = 17.5):
    """Runners (with BSP) in races of this type and trip. Adds sire/damsire and whether it's a debut
    (no earlier run in our data; only trusted after the first 90 days of history)."""
    seen: set = set()
    first_day = None
    for day, rc in hist.races():
        first_day = first_day or day
        rtype = str(rc.get("type") or "").lower()
        y = _f(rc.get("dist_y"))
        furlongs = (y / 220) if y else None
        ok = type_word in rtype and furlongs is not None and min_f <= furlongs <= max_f
        for rn in rc.get("runners") or []:
            hid = rn.get("horse_id")
            bsp = _f(rn.get("bsp"))
            if ok and bsp:
                debut = None
                if day >= (date.fromisoformat(first_day) + timedelta(days=90)).isoformat():
                    debut = hid not in seen
                yield {"day": day, "sire": rn.get("sire") or "?", "damsire": rn.get("damsire") or "?",
                       "bsp": bsp, "won": _won(rn.get("position")), "debut": debut,
                       "region": str(rc.get("region") or "?")}
            if hid:
                seen.add(hid)


def pedigree_report(hist: History, type_word: str = "nh flat", min_f: float = 15.0, max_f: float = 17.5,
                    min_n: int = 25) -> str:
    rows = list(pedigree_rows(hist, type_word, min_f, max_f))
    if not rows:
        return f"no {type_word} runners between {min_f:g}f and {max_f:g}f in the data"
    all_s = stats(rows)
    lines = [f"{type_word.upper()} {min_f:g}-{max_f:g}f: {all_s['n']:,} runners, A/E {all_s['ae']:.2f} overall",
             "A/E > 1 = wins more than BSP expects. z = how sure (|z| >= 2 is worth a look, < 1.5 is noise).",
             f"Only groups with {min_n}+ runners. Small samples - treat as leads, not proof."]
    deb = [r for r in rows if r["debut"] is True]
    exp = [r for r in rows if r["debut"] is False]
    if deb and exp:
        a, b = stats(deb), stats(exp)
        lines.append(f"Debutants: n={a['n']} A/E {a['ae']:.2f} z {a['z']:+.1f} · "
                     f"had run before: n={b['n']} A/E {b['ae']:.2f} z {b['z']:+.1f}")
    for field in ("sire", "damsire"):
        g = defaultdict(list)
        for r in rows:
            g[r[field]].append(r)
        res = [(k, stats(v)) for k, v in g.items() if len(v) >= min_n and k != "?"]
        res.sort(key=lambda kv: -kv[1]["z"])
        lines.append(f"\n== by {field} (best to worst, {len(res)} with {min_n}+ runners) ==")
        show = res[:10] + ([("...", None)] if len(res) > 14 else []) + (res[-4:] if len(res) > 14 else res[10:])
        for k, st in show:
            if st is None:
                lines.append("  ...")
                continue
            lines.append(f"  {k[:30]:30} n={st['n']:4} wins {st['w']:3}  A/E {st['ae']:.2f}  z {st['z']:+.1f}  "
                         f"ROI {st['roi'] * 100:+.0f}%")
        # debutants by sire: where the market knows least
        gd = defaultdict(list)
        for r in deb:
            gd[r[field]].append(r)
        dres = [(k, stats(v)) for k, v in gd.items() if len(v) >= max(12, min_n // 2) and k != "?"]
        dres.sort(key=lambda kv: -kv[1]["z"])
        if dres:
            lines.append(f"  debutants only, top {field}s:")
            for k, st in dres[:6]:
                lines.append(f"    {k[:28]:28} n={st['n']:3} wins {st['w']:2}  A/E {st['ae']:.2f}  z {st['z']:+.1f}")
    return "\n".join(lines)


# ---------- pedigree model: score each runner's sire + damsire for THIS race's conditions ----------
def _cond(going: str) -> str:
    return "soft" if going in ("soft/heavy", "yielding") else "good"


class PedigreeModel:
    """Learns, from past results, how each sire's and damsire's stock perform against BSP in bumpers:
    overall, on this ground, and first time out. Small samples are shrunk towards 'no edge' (A/E 1.0),
    so a sire needs real evidence before it moves the score.

    score = sire factor x damsire factor (each an A/E estimate). 1.00 = nothing special.
    """

    def __init__(self, prior: float = 8.0):
        self.prior = prior  # pseudo-runs of 'A/E 1.0' added to every group
        self.t: dict = defaultdict(lambda: [0.0, 0.0])  # key -> [wins, expected wins]

    def fit(self, rows) -> "PedigreeModel":
        for r in rows:
            e = 1 / r["bsp"]
            for side in ("sire", "damsire"):
                name = r[side]
                if name == "?":
                    continue
                keys = [(side, name), (side, name, _cond(r.get("going", "good")))]
                if r.get("debut"):
                    keys.append((side, name, "debut"))
                for k in keys:
                    self.t[k][0] += r["won"]
                    self.t[k][1] += e
        return self

    def _ae(self, key) -> float:
        w, e = self.t.get(key, (0.0, 0.0))
        k = self.prior * 0.12  # prior expected wins ~ prior runs at ~8/1
        return (w + k) / (e + k)

    def factor(self, side: str, name: str, going: str, debut: bool | None) -> float:
        if not name or name == "?":
            return 1.0
        # blend (geometric): overall record with its record on this ground, then first-time-out record
        f = (self._ae((side, name)) * self._ae((side, name, _cond(going)))) ** 0.5
        if debut:
            f = (f * self._ae((side, name, "debut"))) ** 0.5
        return max(0.5, min(2.0, f))

    def score(self, sire: str, damsire: str, going: str, debut: bool | None) -> float:
        return self.factor("sire", sire, going, debut) * self.factor("damsire", damsire, going, debut)


def bumper_rows(hist: History, min_f: float = 14.0, max_f: float = 18.5):
    """All bumper runners with BSP, ground and debut flag (for the model)."""
    seen: set = set()
    first_day = None
    for day, rc in hist.races():
        first_day = first_day or day
        rtype = str(rc.get("type") or "").lower()
        y = _f(rc.get("dist_y"))
        fur = (y / 220) if y else None
        ok = "nh flat" in rtype and fur is not None and min_f <= fur <= max_f
        for rn in rc.get("runners") or []:
            hid = rn.get("horse_id")
            bsp = _f(rn.get("bsp"))
            if ok and bsp:
                trusted = day >= (date.fromisoformat(first_day) + timedelta(days=90)).isoformat()
                yield {"day": day, "sire": rn.get("sire") or "?", "damsire": rn.get("damsire") or "?",
                       "going": _going(rc.get("going")), "bsp": bsp, "won": _won(rn.get("position")),
                       "debut": (hid not in seen) if trusted else None, "horse": rn.get("horse")}
            if hid:
                seen.add(hid)


def pedigree_model_test(hist: History) -> str:
    """Walk-forward: learn on the first half, score the second half's runners, check A/E by score."""
    rows = list(bumper_rows(hist))
    if len(rows) < 500:
        return f"only {len(rows)} bumper runners - not enough"
    days = sorted({r["day"] for r in rows})
    mid = days[len(days) // 2]
    model = PedigreeModel().fit([r for r in rows if r["day"] < mid])
    test = [r for r in rows if r["day"] >= mid]
    for r in test:
        r["score"] = model.score(r["sire"], r["damsire"], r["going"], r["debut"])
    lines = [f"Pedigree model: learned on {days[0]}..{mid}, tested on {mid}..{days[-1]} "
             f"({len(test)} bumper runners it had never seen)",
             "If the model works, higher scores should have higher A/E in the test period.",
             "  score band      n     wins   A/E   z     ROI(bsp<=50)"]
    for lo, hi, label in ((0, 0.9, "< 0.90 (avoid)"), (0.9, 1.1, "0.90-1.10"), (1.1, 1.3, "1.10-1.30"),
                          (1.3, 9, "1.30+  (bet)")):
        grp = [r for r in test if lo <= r["score"] < hi]
        if grp:
            st = stats(grp)
            lines.append(f"  {label:14} {st['n']:5} {st['w']:6}   {st['ae']:.2f}  {st['z']:+.1f}  {st['roi'] * 100:+.1f}%")
    deb = [r for r in test if r["debut"] and r["score"] >= 1.3]
    if deb:
        st = stats(deb)
        lines.append(f"  debutants scoring 1.30+: n={st['n']} wins {st['w']} A/E {st['ae']:.2f} z {st['z']:+.1f}")
    return "\n".join(lines)


# ---------- live: today's bumpers, scored, logged for forward testing ----------
def _ensure_picks(hist: History) -> None:
    hist.db.execute("CREATE TABLE IF NOT EXISTS pedpicks (day TEXT, race TEXT, horse_id TEXT, horse TEXT,"
                    " score REAL, debut INTEGER, PRIMARY KEY (day, horse_id))")
    hist.db.commit()


def todays_bumpers(hist: History, api) -> list[dict]:
    """[{race, off, going, runners: [(score, horse, sire, damsire, debut, horse_id)]}] for today's UK/IRE bumpers."""
    model = PedigreeModel().fit(bumper_rows(hist))
    known = {rn.get("horse_id") for _, rc in hist.races() for rn in (rc.get("runners") or [])}
    out = []
    for rc in api.racecards():
        if str(rc.get("region") or "").upper() not in ("GB", "IRE"):
            continue
        if "nh flat" not in str(rc.get("type") or "").lower():
            continue
        going = _going(rc.get("going"))
        runners = []
        for rn in rc.get("runners") or []:
            form = str(rn.get("form") or "").strip("-/ ")
            debut = (not form) if "form" in rn else (rn.get("horse_id") not in known)
            sc = model.score(rn.get("sire") or "?", rn.get("damsire") or "?", going, debut)
            runners.append((sc, rn.get("horse", "?"), rn.get("sire") or "?", rn.get("damsire") or "?", debut,
                            rn.get("horse_id")))
        runners.sort(key=lambda t: -t[0])
        out.append({"race": f"{rc.get('course', '?')} {rc.get('off_time') or rc.get('off', '')}".strip(),
                    "going": rc.get("going") or "?", "runners": runners})
    return out


def log_picks(hist: History, bumpers: list[dict]) -> int:
    _ensure_picks(hist)
    day = date.today().isoformat()
    n = 0
    for b in bumpers:
        for sc, horse, _s, _d, debut, hid in b["runners"]:
            if hid:
                hist.db.execute("INSERT OR REPLACE INTO pedpicks VALUES (?,?,?,?,?,?)",
                                (day, b["race"], hid, horse, sc, int(bool(debut))))
                n += 1
    hist.db.commit()
    return n


def bumpers_text(bumpers: list[dict], min_score: float = 1.2) -> str:
    if not bumpers:
        return "🐎 No UK/IRE bumpers today"
    lines = ["🐎 Bumper pedigree ratings (test – tracked vs BSP, not a tip). 1.00 = average for the race type."]
    for b in bumpers:
        top = [r for r in b["runners"] if r[0] >= min_score][:3]
        if not top:
            continue
        lines.append(f"\n{b['race']} · {b['going']}")
        for sc, horse, sire, dam, debut, _ in top:
            lines.append(f"  {sc:.2f} {horse} ({sire} / {dam}){' · debut' if debut else ''}")
    return "\n".join(lines) if len(lines) > 1 else "🐎 Bumpers today, but no runner rates 1.20+ on pedigree"


def picks_report(hist: History) -> str:
    """Forward test: logged pedigree scores vs what actually happened at BSP."""
    _ensure_picks(hist)
    res = {}
    for day, rc in hist.races():
        for rn in rc.get("runners") or []:
            res[(day, rn.get("horse_id"))] = (_f(rn.get("bsp")), _won(rn.get("position")))
    rows = []
    for day, hid, sc in hist.db.execute("SELECT day, horse_id, score FROM pedpicks"):
        bsp, won = res.get((day, hid), (None, False))
        if bsp:
            rows.append({"bsp": bsp, "won": won, "score": sc})
    if not rows:
        return "Pedigree forward test: no settled runners yet"
    lines = [f"Pedigree forward test: {len(rows)} settled bumper runners"]
    for lo, hi, label in ((0, 1.0, "< 1.00"), (1.0, 1.2, "1.00-1.20"), (1.2, 9, "1.20+")):
        g = [r for r in rows if lo <= r["score"] < hi]
        if g:
            st = stats(g)
            lines.append(f"  {label:10} n={st['n']:4} wins {st['w']:3} A/E {st['ae']:.2f} z {st['z']:+.1f}")
    return "\n".join(lines)


# ---------- how the track is riding TODAY: early winners' running style -> later races ----------
def _off_key(rc) -> str:
    return str(rc.get("off_dt") or rc.get("off") or rc.get("time") or "")


def intraday_bias_test(hist: History, min_earlier: int = 3) -> str:
    """At each meeting, after `min_earlier` races, did the winners race up with the pace or come from behind?
    Then: in the LATER races that day, do horses whose usual style suits that bias beat their BSP?
    (Market may be slow to adjust to how the track is riding.)"""
    from itertools import groupby

    # pass 1: each horse's style from previous runs (reuse runner_rows logic) keyed by (day, race, horse)
    past: dict[str, list[str]] = defaultdict(list)
    meetings: dict[tuple, list] = defaultdict(list)
    for day, rc in hist.races():
        meetings[(day, rc.get("course"))].append(rc)
    rows = []
    for (day, course), races in sorted(meetings.items()):
        races.sort(key=_off_key)
        early_styles: list[str] = []  # winners' styles in today's earlier races (from their own comment)
        for rc in races:
            runners = rc.get("runners") or []
            if len(early_styles) >= min_earlier:
                up = sum(s in ("F", "P") for s in early_styles) / len(early_styles)
                bias = "pace" if up >= 0.75 else "closers" if up <= 0.25 else "fair"
                for rn in runners:
                    prev = past.get(rn.get("horse_id"), [])[-6:]
                    bsp = _f(rn.get("bsp"))
                    if len(prev) < 2 or not bsp:
                        continue
                    avg = sum({"F": 1, "P": 2, "M": 3, "H": 4}[x] for x in prev) / len(prev)
                    style = "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"
                    rows.append({"bias": bias, "style": style, "bsp": bsp, "won": _won(rn.get("position")),
                                 "day": day, "type": str(rc.get("type") or "?")})
            for rn in runners:  # learn after the race
                st = style_of_comment(rn.get("comment") or "")
                if st and rn.get("horse_id"):
                    past[rn["horse_id"]].append(st)
                if _won(rn.get("position")) and st:
                    early_styles.append(st)
    if not rows:
        return "no data for the track-bias test (race times missing?)"
    days = sorted({r["day"] for r in rows})
    mid = days[len(days) // 2]
    lines = ["How the track is riding today (from earlier winners) -> later races, vs BSP",
             "  bias    · style   | all year n  A/E   z   | 1st half A/E z | 2nd half A/E z"]
    for bias in ("pace", "closers", "fair"):
        for style in ("F", "P", "M", "H"):
            g = [r for r in rows if r["bias"] == bias and r["style"] == style]
            if len(g) < 150:
                continue
            a = stats(g)
            h1 = stats([r for r in g if r["day"] < mid])
            h2 = stats([r for r in g if r["day"] >= mid])
            lines.append(f"  {bias:7} · {style:5}   | {a['n']:6} {a['ae']:.2f} {a['z']:+.1f} | "
                         f"{h1['ae']:.2f} {h1['z']:+.1f}      | {h2['ae']:.2f} {h2['z']:+.1f}")
    lines.append("Real edge = A/E above 1 in BOTH halves (e.g. 'pace · F' if front-runners keep winning on a "
                 "pace-favouring day).")
    return "\n".join(lines)
