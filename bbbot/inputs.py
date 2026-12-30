"""Harry 30 Dec: 'build it' - our price has been getting worse since about November (`rules --sharper`: the pull +65% in October, +52%, +38%, +30% over Christmas) while the
bookies' hasn't changed. Has something going INTO our price gone missing or changed?

  1. THE RESULTS WE STORED. Each day's results are fetched once, the evening after, and never again. The test's years were downloaded in one go long afterwards. So: ask the feed
     for the same days again and set what it says now beside what we kept. If ratings turn up late, or get altered later, live has been running on less than the test had.
  2. THE NUMBERS OUR PRICE IS MADE FROM. Every one of them, on the list's races (GB Class 4-5 and Ireland), 1 November to 30 December this year against last.
Nothing is saved or changed.

Written down before running:
  RATINGS TURN UP LATE     if, over the last 14 days, the feed now has a rating for 5+ in 100 more runners than we stored
  RATINGS GET CHANGED      if 10%+ of the ratings we stored in the last 21 days are different now (the test would then have been using hindsight)
  A NUMBER HAS CHANGED     if it's filled in for 5+ in 100 fewer or more horses than last year, or its average has moved by a fifth of its usual spread"""
from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

from . import ownlive, ownsp
from .classmark import LOW

WHAT = (("rating (RPR)", "rpr"), ("SP", "sp_dec"), ("mark", "or"), ("beaten distance", "ovr_btn"), ("trainer", "trainer_id"), ("jockey", "jockey_id"), ("finishing position", "position"))
GROUPS = ("1 to 7 days ago", "8 to 14 days ago", "15 to 21 days ago", "about a month ago", "about 11 months ago")


def _v(x):
    s = str(x if x is not None else "").strip()
    try:
        return float(s)
    except ValueError:
        return None if s in ("", "-", "–", "—", "None") else s


def _get(r: dict, k: str):
    """The feed gives the rating as performance_rating (rpr on some races): read it the way factors._add_race does."""
    return _v((r.get("rpr") or r.get("performance_rating")) if k == "rpr" else r.get(k))


def group(day: date, today: date) -> str:
    n = (today - day).days
    return GROUPS[0] if n <= 7 else GROUPS[1] if n <= 14 else GROUPS[2] if n <= 21 else GROUPS[3] if n < 100 else GROUPS[4]


def asked(api, day: str) -> list[dict]:
    out: list = []
    while True:
        got = api._get("/v1/results", start_date=day, end_date=day, region=["gb", "ire"], limit=100, skip=len(out)).get("results") or []
        out += got
        if len(got) < 100:
            return out


def again(db, api, today: date) -> dict:
    """{group: {what: [runners, had it, has it now, had both and it's different, total change]}} for jumps races."""
    from .factors import code
    days = [today - timedelta(days=n) for n in (*range(1, 22), 30, 34, 38, 335, 339, 343)]     # the feed only goes back 12 months
    out = {g: {w: [0, 0, 0, 0, 0.0] for w, _k in WHAT} | {"runners we never got": [0, 0, 0, 0, 0.0]} for g in GROUPS}
    for d in days:
        kept = {rid: json.loads(raw) for rid, raw in db.execute("SELECT race_id, raw FROM races WHERE day=?", (d.isoformat(),))}
        if not kept:
            continue
        o = out[group(d, today)]
        try:
            said = asked(api, d.isoformat())
        except RuntimeError as e:                    # one day refused mustn't lose the rest
            print(f"  {d}: the feed wouldn't say ({str(e)[:90]})", flush=True)
            continue
        for rc in said:
            if code(str(rc.get("type") or "")) not in ("H", "C"):
                continue
            was = {r.get("horse_id"): r for r in (kept.get(str(rc.get("race_id"))) or {}).get("runners") or []}
            for r in rc.get("runners") or []:
                q = was.get(r.get("horse_id"))
                o["runners we never got"][0] += 1
                o["runners we never got"][3] += q is None
                if q is None:
                    continue
                for w, k in WHAT:
                    a, b, c = _get(q, k), _get(r, k), o[w]
                    c[0] += 1
                    c[1] += a is not None
                    c[2] += b is not None
                    if a is not None and b is not None and a != b:
                        c[3] += 1
                        c[4] += abs(b - a) if isinstance(a, float) and isinstance(b, float) else 0.0
        time.sleep(0.3)
    return out


def numbers(hist_path: str, base, today: date) -> list[dict]:
    """Each number our price is made from, in the list's races, this November and December against last year's."""
    f = sqlite3.connect(f"file:{base / 'features.sqlite'}?mode=ro", uri=True, timeout=60)
    cls = dict(f.execute("SELECT race_id, MAX(cls) FROM features WHERE date >= ? GROUP BY race_id", (f"{today.year - 1}-11-01",)))
    f.close()
    names, got, gain = ownsp.BASE + ["hurdle"] + ownsp.MORE, {}, defaultdict(float)
    for region in ("GB", "IRE"):
        for y in (today.year - 1, today.year):
            d = ownsp.table(hist_path, base, first=f"{y}-11-01", last=min(f"{y}-12-31", (today.replace(year=y) + timedelta(days=1)).isoformat()), region=region)
            keep = np.array([region == "IRE" or cls.get(r) in LOW for r in d["race"]], bool)
            got.setdefault(y, []).append(d["X"][keep] if len(keep) else d["X"])
        try:
            import lightgbm as lgb
            m = lgb.Booster(model_str=ownlive.model(hist_path, base, region)["trees"])
            g = m.feature_importance("gain")
            every = names + [c for c in names if c in ownsp.OWN]        # the second lot are the same numbers against the race
            for c, v in zip(every, g / max(g.sum(), 1)):
                gain[c] += v / 2
        except Exception as e:  # noqa: BLE001 - how much each counts is only for the order they're shown in
            print(f"  no weights for {region}: {e}", flush=True)
    a, b = (np.vstack(got[y]).astype(float) for y in (today.year - 1, today.year))
    out = []
    for i, c in enumerate(names):
        x, y = a[:, i], b[:, i]
        fx, fy = np.mean(~np.isnan(x)) if len(x) else 0.0, np.mean(~np.isnan(y)) if len(y) else 0.0
        mx, my, sd = (np.nanmean(x) if fx else np.nan), (np.nanmean(y) if fy else np.nan), (np.nanstd(x) if fx else np.nan)
        out.append(dict(name=c, n=(len(x), len(y)), was=float(fx), now=float(fy), mean=(float(mx), float(my)), moved=float((my - mx) / sd) if fx and fy and sd > 0 else 0.0, counts=float(gain[c])))
    return out


def odd(r: dict) -> bool:
    return abs(r["now"] - r["was"]) >= 0.05 or abs(r["moved"]) >= 0.2


def report(o: dict, nums: list[dict]) -> str:
    from .why import PLAIN as said
    out = ["NOTHING IS SAVED OR CHANGED", "", "1. THE RESULTS WE STORED, AGAINST WHAT THE FEED SAYS NOW (jumps)"]
    for g in GROUPS:
        n = o[g]["runners we never got"]
        if not n[0]:
            out.append(f"  {g}: nothing stored")
            continue
        out.append(f"  {g} ({n[0]} runners, {n[3]} we never got)")
        for w, _k in WHAT:
            c = o[g][w]
            if c[0] and (c[1] != c[2] or c[3] or w == WHAT[0][0]):
                out.append(f"    {w}: stored for {c[1] / c[0]:.0%}, there now for {c[2] / c[0]:.0%}" + (f" · {c[3]} of {c[1]} since changed ({c[3] / max(c[1], 1):.0%}), by {c[4] / c[3]:.1f} on average" if c[3] else ""))
    r14 = [sum(o[g][WHAT[0][0]][k] for g in GROUPS[:2]) for k in range(5)]
    r21 = [sum(o[g][WHAT[0][0]][k] for g in GROUPS[:3]) for k in range(5)]
    late, altered = r14[0] and (r14[2] - r14[1]) / r14[0] >= 0.05, r21[1] and r21[3] / r21[1] >= 0.10
    seen = r21[0] and max(r21[1], r21[2]) / r21[0] >= 0.3               # about 6 in 10 have one: far fewer means it's being looked for in the wrong place
    out += ["\n2. THE NUMBERS OUR PRICE IS MADE FROM · GB Class 4-5 and Ireland, 1 November to now, last year against this",
            f"  {nums[0]['n'][0]} horses last year, {nums[0]['n'][1]} this · the ones that count most come first"]
    bad = sorted((r for r in nums if odd(r)), key=lambda r: -r["counts"])
    for r in bad:
        out.append(f"  {said.get(r['name'], r['name'])}: there for {r['was']:.0%} -> {r['now']:.0%} · average {r['mean'][0]:.3g} -> {r['mean'][1]:.3g} · counts for {r['counts']:.0%} of our price")
    top = [r for r in sorted(nums, key=lambda r: -r["counts"])[:8] if not odd(r)]
    out += ["  nothing out of the ordinary"] if not bad else []
    out += ["  the biggest ones that look normal: " + ", ".join(said.get(r["name"], r["name"]) for r in top)] if top else []
    out += ["\nVERDICT (written down before running)", f"  RATINGS TURN UP LATE: {'CANNOT TELL, hardly any found' if not seen else 'YES' if late else 'NO'}",
            f"  RATINGS GET CHANGED AFTERWARDS: {'CANNOT TELL, hardly any found' if not seen else 'YES' if altered else 'NO'}",
            f"  NUMBERS THAT HAVE CHANGED SINCE LAST YEAR: {len(bad)} of {len(nums)}"]
    return "\n".join(out)


def run(hist, hist_path: str, base, api, today: date | None = None) -> str:
    today = today or date.today()
    print("  asking the feed again for 27 days", flush=True)
    o = again(hist.db, api, today)
    return report(o, numbers(hist_path, base, today))
