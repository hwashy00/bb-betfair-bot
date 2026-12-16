"""Betfair's free daily price files (promo.betfair.com/betfairsp/prices) - every GB/IRE win-market runner:
BSP, morning (pre-11am) average price, pre-off min/max, and IN-PLAY min/max (bets over £100 payout).

Harry 15 Dec 2026: the front-runner trade - back a likely front-runner at BSP, leave a lay in at a fraction of it;
front-runners lead, so they often trade short in running even when they're caught. If the lay is matched the
profit is locked whatever the result. IPMIN says whether it would have been matched.
Also: back in the morning (MORNINGWAP) and lay at the off (BSP) - the price-move trade.
"""
from __future__ import annotations

import csv
import io
import logging
import re
import time
from datetime import date, datetime, timedelta

log = logging.getLogger(__name__)
URL = "https://promo.betfair.com/betfairsp/prices/dwbfprices{region}win{d}.csv"
COMM = 0.02


def ensure(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS bfsp (date TEXT, region TEXT, event_id TEXT, menu TEXT, event TEXT,"
               " event_dt TEXT, sel_id TEXT, name TEXT, win INTEGER, bsp REAL, ppwap REAL, morningwap REAL,"
               " ppmax REAL, ppmin REAL, ipmax REAL, ipmin REAL, mvol REAL, ppvol REAL, ipvol REAL,"
               " PRIMARY KEY (event_id, sel_id))")
    db.execute("CREATE TABLE IF NOT EXISTS bfsp_days (date TEXT, region TEXT, n INTEGER, PRIMARY KEY (date, region))")
    db.execute("CREATE INDEX IF NOT EXISTS bfsp_date ON bfsp(date)")
    # 16 Dec fix: a file's name is NOT the race day (the file for the 13th holds the 12th's races) - use EVENT_DT
    db.execute("UPDATE bfsp SET date = substr(event_dt,7,4)||'-'||substr(event_dt,4,2)||'-'||substr(event_dt,1,2)"
               " WHERE event_dt LIKE '__-__-____%' AND date <> substr(event_dt,7,4)||'-'||substr(event_dt,4,2)||'-'||"
               "substr(event_dt,1,2)")
    db.commit()


def _f(x):
    try:
        v = float(str(x).strip())
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def parse(text: str, region: str, day: str) -> list[tuple]:
    rows = []
    rd = csv.DictReader(io.StringIO(text))
    rd.fieldnames = [str(h or "").strip().upper() for h in (rd.fieldnames or [])]
    for r in rd:
        g = {k: (v or "").strip() for k, v in r.items() if k}
        if not g.get("SELECTION_ID"):
            continue
        dt = g.get("EVENT_DT") or ""
        race_day = f"{dt[6:10]}-{dt[3:5]}-{dt[0:2]}" if len(dt) >= 10 and dt[2] == "-" else day
        rows.append((race_day, region, g.get("EVENT_ID"), g.get("MENU_HINT"), g.get("EVENT_NAME"), g.get("EVENT_DT"),
                     g.get("SELECTION_ID"), g.get("SELECTION_NAME"), int(_f(g.get("WIN_LOSE")) or 0),
                     _f(g.get("BSP")), _f(g.get("PPWAP")), _f(g.get("MORNINGWAP")), _f(g.get("PPMAX")),
                     _f(g.get("PPMIN")), _f(g.get("IPMAX")), _f(g.get("IPMIN")), _f(g.get("MORNINGTRADEDVOL")),
                     _f(g.get("PPTRADEDVOL")), _f(g.get("IPTRADEDVOL"))))
    return rows


def download(db, start: date, end: date, session=None, pause: float = 0.4, show=print) -> int:
    """Resumable: days already loaded are skipped. Returns runner rows written."""
    import requests
    ensure(db)
    s = session or requests.Session()
    done = {(d, r) for d, r in db.execute("SELECT date, region FROM bfsp_days")}
    n, d = 0, start
    while d <= end:
        for region in ("uk", "ire"):
            key = (d.isoformat(), region)
            if key in done:
                continue
            url = URL.format(region=region, d=d.strftime("%d%m%Y"))
            try:
                r = s.get(url, timeout=30)
                rows = parse(r.text, region, d.isoformat()) if r.status_code == 200 else []
            except Exception as e:  # noqa: BLE001
                log.warning("bfprices %s: %s", url, e)
                time.sleep(2)
                continue
            db.executemany("INSERT OR IGNORE INTO bfsp VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.execute("INSERT OR REPLACE INTO bfsp_days VALUES (?,?,?)", (d.isoformat(), region, len(rows)))
            db.commit()
            n += len(rows)
            time.sleep(pause)
        if d.day == 1:
            show(f"  {d.isoformat()} · {n} runners so far")
        d += timedelta(days=1)
    return n


def _norm(x: str) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)", "", str(x or "").lower()))


def _rows(db) -> list[dict]:
    """bfprices joined to our index: running style (usual, before the race), race pace setup, code, going, course."""
    styles: dict = {}
    for rid, hid, st in db.execute("SELECT p.race_id, p.horse_id, p.style FROM pstyle p JOIN races2 ra USING(race_id)"
                                   " WHERE ra.date >= (SELECT MIN(date) FROM bfsp)"):  # 1GB server: only the years we need
        styles.setdefault(rid, {})[hid] = st
    day_runs: dict = {}
    for rid, hid, horse, date_, course, typ, going, hcap, field in db.execute(
            "SELECT r.race_id, r.horse_id, r.horse, ra.date, ra.course, ra.type, ra.going, ra.hcap, ra.field"
            " FROM runs r JOIN races2 ra USING(race_id) WHERE ra.date >= (SELECT MIN(date) FROM bfsp)"):
        day_runs[(date_, _norm(horse))] = (rid, hid, course, typ, going, hcap, field)
    from .factors import code
    from .history import _going
    out = []
    for date_, name, win, bsp, mwap, ipmin, ipmax, mvol in db.execute(
            "SELECT date, name, win, bsp, morningwap, ipmin, ipmax, mvol FROM bfsp WHERE bsp > 1"):
        hit = day_runs.get((date_, _norm(name)))
        if not hit:
            continue
        rid, hid, course, typ, going, hcap, field = hit
        st = styles.get(rid, {})
        mine = st.get(hid)
        fronts = sum(1 for v in st.values() if v == "F")
        out.append({"date": date_, "win": win, "bsp": bsp, "mwap": mwap, "ipmin": ipmin, "mvol": mvol or 0,
                    "style": mine, "lone": mine == "F" and fronts == 1, "fronts": fronts, "code": code(typ or ""),
                    "going": _going(going), "hcap": bool(hcap), "field": field or 0, "course": course})
    return out


def _trade(rows, frac: float) -> tuple[int, int, float, float]:
    """Back £1 at BSP, lay at BSP*frac in running (matched if IPMIN <= that). Equal-profit green-up:
    lay stake = B/L, profit both ways = B/L - 1 (minus commission). Unmatched = the normal back bet."""
    n = hit = 0
    pl = 0.0
    for r in rows:
        b = r["bsp"]
        lay = max(1.01, b * frac)
        n += 1
        if r["ipmin"] and r["ipmin"] <= lay:
            hit += 1
            pl += (b / lay - 1) * (1 - COMM)
        else:
            pl += (b - 1) * (1 - COMM) if r["win"] else -1.0
    plain = sum((r["bsp"] - 1) * (1 - COMM) if r["win"] else -1.0 for r in rows)
    return n, hit, pl, plain


def report(db) -> str:
    ensure(db)
    nd, nr = db.execute("SELECT COUNT(DISTINCT date), COUNT(*) FROM bfsp").fetchone()
    if not nr:
        return "No Betfair price files yet - run: bfsp --download"
    rows = _rows(db)
    out = [f"FRONT-RUNNER TRADE (Harry) - Betfair's free files, {nd} days, {nr} runners, {len(rows)} matched to our "
           "races (style = usual running style from earlier runs, no lookahead)",
           "Back £1 at BSP, leave a lay at X% of BSP in running. Matched = profit locked win or lose. 2% commission.",
           "ROI per £1 backed · 'just back' = the same horses with no lay"]

    def block(title, sel):
        if len(sel) < 100:
            return
        out.append(f"\n{title} (n{len(sel)})")
        for frac in (0.75, 0.5, 0.33, 0.25):
            n, hit, pl, plain = _trade(sel, frac)
            out.append(f"  lay at {frac:.0%} of BSP: matched {hit / n:.0%} · ROI {pl / n:+.1%} · just back {plain / n:+.1%}")
    for cd, lab in (("HC", "JUMPS"), ("F", "FLAT")):
        jr = [r for r in rows if (r["code"] in "HCB") == (cd == "HC")]
        block(f"{lab}: every runner", jr)
        block(f"{lab}: front-runners (usual style F)", [r for r in jr if r["style"] == "F"])
        block(f"{lab}: LONE front-runner (the only F in the field)", [r for r in jr if r["lone"]])
        block(f"{lab}: lone front-runner, BSP 3.0-10.0", [r for r in jr if r["lone"] and 3 <= r["bsp"] <= 10])
        block(f"{lab}: lone front-runner, BSP 10.0-30.0", [r for r in jr if r["lone"] and 10 < r["bsp"] <= 30])
        block(f"{lab}: hold-up horses (style H) - for comparison", [r for r in jr if r["style"] == "H"])
        for g in ("good", "soft/heavy"):
            block(f"{lab}: lone front-runner on {g}", [r for r in jr if r["lone"] and r["going"] == g])
    yrs = sorted({r["date"][:4] for r in rows})
    out.append("\nLONE FRONT-RUNNER, JUMPS, lay at 50% - by year (an edge must hold every year):")
    for y in yrs:
        sel = [r for r in rows if r["lone"] and r["code"] in "HCB" and r["date"][:4] == y]
        if len(sel) >= 50:
            n, hit, pl, plain = _trade(sel, 0.5)
            out.append(f"  {y}: n{n} matched {hit / n:.0%} · ROI {pl / n:+.1%} · just back {plain / n:+.1%}")
    # the morning -> off price-move trade (needs morning trading on the horse)
    mm = [r for r in rows if r["mwap"] and r["mvol"] >= 50]
    if len(mm) >= 100:
        out.append(f"\nMORNING → OFF (back at the pre-11am average, lay at BSP), runners with £50+ traded before 11am"
                   f" (n{len(mm)}):")
        sh = sum(1 for r in mm if r["bsp"] < r["mwap"])
        gain = sum((r["mwap"] / r["bsp"] - 1) * (1 - COMM) for r in mm) / len(mm)
        out.append(f"  shortened by the off: {sh / len(mm):.0%} · average locked P/L per £1 if you always trade out at "
                   f"BSP: {gain:+.1%} (this is the market's drift/steam on average - our picks are tested separately)")
    return "\n".join(out)
