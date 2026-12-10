"""Own odds for every runner: the Betfair price, adjusted only by factors that beat BSP in BOTH test periods
(last 12 months and 2024-25). Everything else is left to the market.

fit  -> tissue.json (factor weights), with an honest check: fit on 2024-25, judge on the last 12 months.
card -> today's UK/IRE races priced: our odds vs Betfair, with the reasons.
"""
from __future__ import annotations

import json
import logging
import math
import re
from datetime import date, datetime, timezone

from .courses import _clean
from .factors import COLS, RUN_SQL, factors_for, race_type, run_sql
from .history import stats

log = logging.getLogger(__name__)

# survivors of both tests (see histreport --factors and --factors --older)
ROBUST = [
    ("CORE: on win mark, poor lately, conditions ok", "yes", "core angle"),
    ("CORE yes × class", "Class 4", "core angle, Class 4"),
    ("CORE yes × class", "Ireland", "core angle, Ireland"),
    ("won LTO × hot", "cold", "won LTO in a weak race"),
    ("LTO race hot × close", "cold, close", "ran close in a weak race"),
    ("top weight", "big field", "top weight, big field"),
    ("won this race last year", "yes", "won this race last year"),
    ("headgear", "2nd-4th time", "headgear 2nd-4th time"),
    ("hurdle debut, bumper runs", "3+", "3+ bumpers before hurdling"),
]


def _logit(p):
    p = min(max(p, 1e-4), 0.98)
    return math.log(p / (1 - p))


def _x(f: dict) -> list[float]:
    return [1.0 if f.get(k) == v else 0.0 for k, v, _ in ROBUST]


def _fit(rows, ridge: float = 30.0):
    import numpy as np
    X = np.array([[1.0, _logit(1 / b)] + _x(f) for f, b, _w in rows])
    y = np.array([float(w) for _f, _b, w in rows])
    w = np.zeros(X.shape[1])
    w[1] = 1.0
    reg = np.full(X.shape[1], ridge)
    reg[:2] = 0
    for _ in range(30):
        p = 1 / (1 + np.exp(-X @ w))
        g = X.T @ (p - y) + reg * w
        H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(reg + 1e-9)
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-7:
            break
    return w


def _prob(w, pm: float, f: dict) -> float:
    z = w[0] + w[1] * _logit(pm) + sum(b * x for b, x in zip(w[2:], _x(f)))
    return 1 / (1 + math.exp(-z))


def fit(hist, path: str, since: str = "2023-07-01") -> str:
    import numpy as np
    rows_new, rows_old = [], []
    from .factors import target_rows
    start = _hist_start(hist)
    for f, bsp, won, day, _c, _rid in target_rows(hist, since=since):
        (rows_new if day >= start else rows_old).append((f, bsp, won))
    if not rows_old or not rows_new:
        return "Not enough data - run factorindex first."
    # honest check: weights from 2024-25 only, judged on the last 12 months
    w_old = _fit(rows_old)
    yt = np.array([float(w) for *_x2, w in rows_new])
    pm = np.array([min(max(1 / b, 1e-4), 0.98) for _f, b, _w in rows_new])
    po = np.array([_prob(w_old, 1 / b, f) for f, b, _w in rows_new])

    def ll(p):
        p = np.clip(p, 1e-6, 1 - 1e-6)
        return float(-(yt * np.log(p) + (1 - yt) * np.log(1 - p)).mean())

    out = [f"TISSUE CHECK · weights from 2024-25 ({len(rows_old)} runs) · judged on last 12 months ({len(rows_new)} runs)",
           f"log-loss: BSP {ll(pm):.5f} vs ours {ll(po):.5f} → {'MORE accurate than BSP' if ll(po) < ll(pm) else 'not better than BSP'}",
           "Value bets in the last 12 months (our price beat BSP, 2% commission, ROI ignores BSP>50):"]
    for edge in (1.03, 1.05, 1.10):
        sel = [{"bsp": b, "won": wn} for (f, b, wn), p in zip(rows_new, po) if p * b * 0.98 > edge]
        if sel:
            s = stats(sel)
            out.append(f"  edge >{(edge - 1) * 100:.0f}%: n{s['n']} A/E {s['ae']:.2f} z{s['z']:+.1f} ROI {s['roi']:+.1%}")
    # final weights: all data
    w = _fit(rows_old + rows_new)
    json.dump({"weights": list(map(float, w)), "factors": ROBUST, "fitted": date.today().isoformat(),
               "runs": len(rows_old) + len(rows_new)}, open(path, "w"), indent=1)
    out.append("")
    out.append(f"Saved weights from all {len(rows_old) + len(rows_new)} runs. market slope {w[1]:.3f}")
    for (k, v, label), b in zip(ROBUST, w[2:]):
        out.append(f"  ×{math.exp(b):.2f} on the odds · {label}")
    return "\n".join(out)


def _hist_start(hist) -> str:
    return hist.db.execute("SELECT MIN(date) FROM races2 WHERE in_hist=1").fetchone()[0] or "9999"


# ------------------------------------------------------------------ live card
def _name(s: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)", "", (s or "").lower()))


def _num(x):
    try:
        return float(re.sub(r"[^\d.]", "", str(x)))
    except (TypeError, ValueError):
        return None


def _prev_runs(db, horse_id: str, before: str) -> list[dict]:
    sql = run_sql(db, RUN_SQL.replace("WHERE r.horse_id IS NOT NULL", "WHERE r.horse_id = ? AND ra.date < ?"))
    prev = []
    for row in db.execute(sql, (horse_id, before)):
        r = dict(zip(COLS, row))
        fld = r["field"] or 0
        if r["brank"] and fld >= 4 and r["bsp"]:
            r["pve"] = (r["brank"] - (r["pos"] if r["pos"] else fld)) / fld
        prev.append(r)
    return prev


def _target(rc: dict, rn: dict, field: int, wts: list[float], day: str | None = None) -> dict:
    name = str(rc.get("race_name") or "").lower()
    y = _num(rc.get("distance_y") or rc.get("dist_y"))
    dist = y / 220 if y else _num(rc.get("distance_f") or rc.get("dist_f"))
    return {"race_id": None, "horse_id": rn.get("horse_id"), "horse": rn.get("horse"),
            "date": day or date.today().isoformat(), "course": rc.get("course"), "type": rc.get("type"),
            "hcap": int("handicap" in name or "h'cap" in name), "going": rc.get("going"), "dist": dist,
            "region": str(rc.get("region") or "").upper(), "field": field,
            "rating": _num(rn.get("ofr") or rn.get("or")), "wt": _num(rn.get("lbs") or rn.get("weight_lbs")),
            "age": _num(rn.get("age")), "headgear": rn.get("headgear") or "",
            "trainer_id": rn.get("trainer_id"), "jockey_id": rn.get("jockey_id"),
            "wmax": max(wts) if wts else None, "wmin": min(wts) if wts else None, "cls": rc.get("race_class"),
            "rtype": race_type(name, "handicap" in name or "h'cap" in name),
            "claim": _num(rn.get("jockey_claim_lbs") or rn.get("claim")), "draw": _num(rn.get("draw"))}


def betfair_win_books(bf, countries) -> list[dict]:
    """Today's WIN markets with best back/lay per runner name."""
    f = bf.filters
    now = datetime.now(timezone.utc)
    end = now.replace(hour=23, minute=59)
    cats = bf.client.betting.list_market_catalogue(
        filter=f.market_filter(event_type_ids=["7"], market_countries=countries, market_type_codes=["WIN"],
                               market_start_time=f.time_range(from_=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                              to=end.strftime("%Y-%m-%dT%H:%M:%SZ"))),
        market_projection=["RUNNER_DESCRIPTION", "EVENT", "MARKET_START_TIME"], max_results=200)
    out = []
    ids = [c.market_id for c in cats]
    books = {}
    for i in range(0, len(ids), 10):
        for b in bf.client.betting.list_market_book(
                market_ids=ids[i:i + 10], price_projection=f.price_projection(price_data=f.price_data(ex_best_offers=True))):
            books[b.market_id] = b
    for c in cats:
        b = books.get(c.market_id)
        if not b:
            continue
        prices = {}
        for r in b.runners:
            if r.status != "ACTIVE":
                continue
            atb = r.ex.available_to_back if r.ex else []
            atl = r.ex.available_to_lay if r.ex else []
            back = atb[0].price if atb else None
            lay = atl[0].price if atl else None
            prices[r.selection_id] = (back, lay)
        st = c.market_start_time if c.market_start_time.tzinfo else c.market_start_time.replace(tzinfo=timezone.utc)
        out.append({"venue": (c.event.venue if c.event else "") or "", "start": st,
                    "runners": {_name(r.runner_name): prices.get(r.selection_id) for r in c.runners or []},
                    "matched": float(getattr(b, "total_matched", 0) or 0)})
    return out


def _match(books, rc):
    course = _name(_clean(rc.get("course", "")))
    off = rc.get("off_dt")
    try:
        t = datetime.fromisoformat(str(off)).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None
    for b in books:
        if _name(b["venue"]) == course and abs((b["start"] - t).total_seconds()) <= 300:
            return b
    return None


def price_card(hist, api, bf, path: str, countries=("GB", "IE"), only_next: int | None = None,
               min_edge: float = 0.05) -> str:
    try:
        model = json.load(open(path))
    except OSError:
        return "No tissue yet - run: histreport --tissue"
    w = model["weights"]
    books = betfair_win_books(bf, list(countries))
    cards = [rc for rc in api.racecards() if str(rc.get("region", "")).upper() in ("GB", "IRE")]
    now = datetime.now(timezone.utc)

    def off(rc):
        try:
            return datetime.fromisoformat(str(rc.get("off_dt"))).astimezone(timezone.utc)
        except (TypeError, ValueError):
            return now
    cards = sorted((rc for rc in cards if off(rc) >= now), key=off)
    nh = [rc for rc in cards if any(x in str(rc.get("type", "")).lower() for x in ("hurdle", "chase", "nh flat"))]
    if only_next:
        nh = nh[:only_next]
    lines = [f"🐎 OWN ODDS · {len(nh)} NH races · ours vs Betfair (★ = ours {min_edge:.0%}+ shorter)"]
    for rc in nh:
        b = _match(books, rc)
        runners = rc.get("runners") or []
        wts = [x for x in (_num(r.get("lbs")) for r in runners) if x]
        rows = []
        for rn in runners:
            pr = b["runners"].get(_name(rn.get("horse"))) if b else None
            if not pr or not pr[0]:
                continue
            back, lay = pr
            mid = (1 / back + 1 / lay) / 2 if lay else 1 / back
            t = _target(rc, rn, len(runners), wts)
            f = factors_for(hist.db, t, _prev_runs(hist.db, t["horse_id"], t["date"])) if t["horse_id"] else {}
            rows.append((rn.get("horse"), back, mid, f))
        if not rows:
            continue
        tot = sum(r[2] for r in rows)
        priced = []
        for horse, back, mid, f in rows:
            pm = mid / tot
            priced.append((horse, back, _prob(w, pm, f), [lab for (k, v, lab) in ROBUST if f.get(k) == v]))
        s = sum(p for _h, _b, p, _r in priced)
        from zoneinfo import ZoneInfo
        t_off = off(rc).astimezone(ZoneInfo("Europe/London")).strftime("%H:%M")
        lines.append(f"\n{rc.get('course')} {t_off} · {rc.get('race_name', '')[:40]} · {rc.get('going', '')}")
        for horse, back, p, why in sorted(priced, key=lambda x: -x[2]):
            ours = 1 / (p / s)
            star = "★" if back and back * (p / s) * 0.98 > 1 + min_edge else " "
            note = (" · " + ", ".join(why)) if why else ""
            lines.append(f"{star} {horse[:20]:20} {ours:6.2f} vs {back:6.2f}{note}")
    if len(lines) == 1:
        lines.append("No NH races to price right now.")
    return "\n".join(lines)
