"""Harry 25 Dec: 'some good racing tomorrow, non handicaps - look at every result in them, then get the bot to work out how Betfair prices them'.

Our price for every runner in the day's GB jumps NON-handicaps, next to the main bookies. The model is novsp.py's, exactly as tested: learnt on
Betfair SP in every such race 2016-23, levelled on 2024. A GUIDE, NOT A BET LIST: backing its 25%+ gaps FAILED the locked 2026 check and was worth
about nothing at any one bookie, so nothing is logged and nothing goes to Telegram. GB only (there is no Irish model for these races)."""
from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from . import featuretable, novsp, ownlive, ownsp
from .factors import grade_of, race_type

MODEL = "value_model_novsp.json"      # deploy/update.sh leaves value_model*.json alone


def model(hist_path: str, base) -> dict:
    f = Path(base) / MODEL
    if f.exists():
        return json.loads(f.read_text())
    print("  first run: learning from every GB jumps non-handicap 2016-24", flush=True)
    d = ownsp.table(hist_path, base, last="2025-01-01", hcap=0)
    d["X"] = np.hstack([d["X"], novsp.extras(hist_path, d, "2025-01-01")])
    m = novsp.fit(d)
    f.write_text(json.dumps(m))
    return m


def figures(hist_path: str, base, rcs: list[dict], day: str, region: str = "GB") -> dict:
    """The same figures for the races to come as the tests used. No bookie price is looked at."""
    a, b = ownlive.to_rows(rcs, day, hcap=0)
    kind = {rc["race_id"]: race_type(str(rc.get("race_name") or ""), False) for rc in rcs}
    typ = {rc["race_id"]: rc.get("type") for rc in rcs}
    nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        fp = str(Path(tmp) / "tomorrow.sqlite")
        db = sqlite3.connect(hist_path, timeout=120)
        featuretable.build(db, fp, {}, write_from=day, progress=None, extra=a, prices=False)
        db.close()
        d = ownsp.table(hist_path, base, first=day, last=nxt, feats=fp, extra=b, extra_gb=set(typ), hcap=0, region=region)
    if not len(d["race"]):
        return d
    todo = [(x[0], x[1], day, typ[x[0]], 0, kind[x[0]], x[3], None, 1, None, None) for x in b]
    d["X"] = np.hstack([d["X"], novsp.extras(hist_path, d, day, todo)])
    return d


def price(hist_path: str, base, rcs: list[dict], day: str) -> dict:
    """{(race_id, horse_id): (our SP, runs over jumps)}. No bookie price is looked at."""
    m = model(hist_path, base)
    d = figures(hist_path, base, rcs, day)
    if not len(d["race"]):
        return {}
    runs = np.nan_to_num(d["X"][:, ownsp.BASE.index("n_jumps")])
    return {(r, h): (float(p), int(n)) for r, h, p, n in zip(d["race"], d["horse"], novsp.apply(m, d), runs)}


def run(hist_path: str, base, api, day: str) -> str:
    rcs = ownlive.wanted(ownlive.cards(api, day), "GB", hcap=False)
    if not rcs:
        return f"No GB jumps non-handicaps on {day}."
    print(f"  pricing {sum(len(ownlive.runners(rc)) for rc in rcs)} runners in {len(rcs)} races for {day}", flush=True)
    check = ownlive.filled(*ownlive.to_rows(rcs, day, hcap=0))
    ours = price(hist_path, base, rcs, day)
    fresh = {rc["race_id"]: rc for rc in ownlive.wanted(ownlive.cards(api, day), "GB", hcap=False)}     # our prices are made: only now the bookies'
    rows, skipped = ownlive.choose([fresh[rc["race_id"]] for rc in rcs if rc["race_id"] in fresh], {k: v[0] for k, v in ours.items()}, day)
    by: dict = {}
    for r in rows:
        by.setdefault(r["race"], []).append(r)
    out = [f"🏇 OUR PRICES FOR THE NON-HANDICAPS - {date.fromisoformat(day):%A %d %B}, GB jumps",
           "A GUIDE, NOT A BET LIST: backing the gaps in these races failed its test, and first-timers are mostly guesswork.",
           "** = the best main bookie is 25%+ bigger than us · (new) = first run over jumps"]
    for rid, rs in by.items():
        rc = fresh[rid]
        g = grade_of(rc)
        out.append(f"\n{rs[0]['off']} {rs[0]['course']} - {rc.get('race_name')}" + (f" [{g}]" if g and g.lower() not in str(rc.get("race_name")).lower() else ""))
        for r in sorted(rs, key=lambda r: r["ours"]):
            n, top = ours[(rid, r["hid"])][1], max(r["main"].values(), default=0)
            who = max(r["main"], key=r["main"].get) if r["main"] else ""
            out.append(f"  {r['horse']}{' (new)' if not n else ''}: we say {r['ours']:.1f}" + (f" · bookies {top:g} {who}" if top else " · no bookie price yet")
                       + (" **" if top and top >= r["ours"] * ownlive.EDGE and top <= ownlive.MAXP else ""))
    left = [s for s in skipped if "no price" in s]
    if left:
        out.append("\nCouldn't price: " + ", ".join(left))
    check = re.sub(r"\bmark \d+%(, )?", "", check)      # most novices have no mark yet: nothing's missing
    if re.search(r"\d%", check):
        out.append(f"\n{check}")
    return "\n".join(out)
