"""Proper 10am prices (Harry 22 Dec: 'anything we do needs to be at 10am prices').

The free Betfair history only has the last price TRADED by 10am (up to an hour old). The Racing API's runner odds carry
every price CHANGE with its time, Betfair Exchange included, since 17 March 2025. This fetches them for every jumps runner
and works out the price that was really on offer at 10am.

Everything is written to its own file (odds10.sqlite): history.sqlite is only read, and never held open, because the live
bot writes to it all afternoon. Resumable - just run it again."""
from __future__ import annotations

import json
import sqlite3
import time
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from .factors import code
from .livereplay import exchange_at
from .oddshist import START, price_at

UK = ZoneInfo("Europe/London")
PAUSE = 0.4  # at least this many seconds from one request to the next: leaves room under the API's 5 a second for the live bot


def _open(out_path: str):
    out = sqlite3.connect(out_path, timeout=60)
    out.execute("CREATE TABLE IF NOT EXISTS raw10 (race_id TEXT, horse_id TEXT, raw BLOB, PRIMARY KEY (race_id, horse_id))")
    out.execute("CREATE TABLE IF NOT EXISTS p10 (race_id TEXT, horse_id TEXT, day TEXT, ex10 REAL, ex60 REAL, ex30 REAL,"
                " best10 REAL, PRIMARY KEY (race_id, horse_id))")
    out.commit()
    return out


def todo_list(hist_path: str, out) -> tuple[list, int]:
    """Runners still to fetch - 2025 first (what the tests are built on), bumpers last - and how many are stored."""
    db = sqlite3.connect(hist_path, timeout=60)
    try:
        rows = [(str(d)[:10], code(str(t or "")), r, h) for d, t, r, h in db.execute(
            "SELECT ra.date, ra.type, ru.race_id, ru.horse_id FROM runs ru JOIN races2 ra USING(race_id)"
            " WHERE ra.date >= ? AND ru.horse_id IS NOT NULL", (START,))]
        try:
            have = {(r, h) for r, h in db.execute("SELECT race_id, horse_id FROM odds_raw")}
        except sqlite3.OperationalError:
            have = set()
    finally:
        db.close()
    have |= {(r, h) for r, h in out.execute("SELECT race_id, horse_id FROM raw10")}
    rows = [x for x in rows if x[1] in ("H", "C", "B")]
    todo = sorted((x for x in rows if (x[2], x[3]) not in have), key=lambda x: (x[1] == "B", x[0][:4], x[0], x[2]))
    return [(r, h) for _d, _c, r, h in todo], len(rows) - len(todo)


def _pack(odds: list) -> bytes:
    return zlib.compress(json.dumps(odds, separators=(",", ":")).encode())


def _ask(api, rid: str, hid: str, pause: float):
    """One runner's price history; None if it can't be had, 'refused' if the API turns us away."""
    for go in range(4):
        try:
            return api._get(f"/v1/odds/{rid}/{hid}").get("odds") or []
        except RuntimeError as e:
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                return "refused"
            if "HTTP 404" in str(e):
                return None
            wait = 5
        except (OSError, ValueError):  # connection dropped / half an answer
            wait = 15
        time.sleep(wait * (go + 1) if pause and go < 3 else 0)
    return None


def _prices(odds: list, off: str):
    """(Betfair at 10am, 60 min, 30 min, best bookie at 10am), or None if the off time can't be read."""
    try:
        t = datetime.fromisoformat(off)
    except (TypeError, ValueError):
        return None
    loc = t.astimezone(UK)
    ten = datetime(loc.year, loc.month, loc.day, 10, tzinfo=UK)
    return (exchange_at(odds, ten), exchange_at(odds, t - timedelta(minutes=60)),
            exchange_at(odds, t - timedelta(minutes=30)), price_at(odds, ten))


def download(hist_path: str, out_path: str, api, pause: float = PAUSE) -> str:
    out = _open(out_path)
    todo, stored = todo_list(hist_path, out)
    print(f"jumps runners since {START}: {stored} already stored, {len(todo)} to fetch", flush=True)
    t0, failed, batch = time.time(), 0, []

    def save():
        out.executemany("INSERT OR REPLACE INTO raw10 VALUES (?,?,?)", batch)
        out.commit()
        batch.clear()
    for i, (rid, hid) in enumerate(todo, 1):
        began = time.time()
        odds = _ask(api, rid, hid, pause)
        if odds == "refused":
            save()
            raise SystemExit("Racing API refused the request")
        if odds is None:
            failed += 1
        else:
            batch.append((rid, hid, _pack(odds)))
        time.sleep(max(0.0, pause - (time.time() - began)))
        if i % 200 == 0:
            save()
            left = (len(todo) - i) * (time.time() - t0) / i / 60
            print(f"  {i}/{len(todo)} (~{left:.0f} min left)", flush=True)
    save()
    out.close()
    return f"fetched {len(todo) - failed}, failed {failed} (run it again to retry those)"


def build(hist_path: str, out_path: str) -> str:
    """Work out the prices at 10am / 60 / 30 min from the stored histories, then check them."""
    print("reading the race list", flush=True)
    out = _open(out_path)
    db = sqlite3.connect(hist_path, timeout=60)
    off = {(r, h): (o, str(d)[:10]) for r, h, o, d, t in db.execute(
        "SELECT ru.race_id, ru.horse_id, ra.off, ra.date, ra.type FROM runs ru JOIN races2 ra USING(race_id)"
        " WHERE ra.date >= ? AND ru.horse_id IS NOT NULL", (START,)).fetchall() if code(str(t or "")) in ("H", "C", "B")}
    done = {(r, h) for r, h in out.execute("SELECT race_id, horse_id FROM p10")}

    def work(con, table):
        keys = [k for k in con.execute(f"SELECT race_id, horse_id FROM {table}").fetchall() if k in off and k not in done]
        rows = []
        print(f"working out prices from {table}: {len(keys)} runners", flush=True)
        for i, (rid, hid) in enumerate(keys, 1):  # one short read at a time: the live bot needs to write to this database
            (raw,) = con.execute(f"SELECT raw FROM {table} WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
            o_s, day = off[(rid, hid)]
            px = _prices(json.loads(zlib.decompress(raw)), o_s)
            if px is None:
                continue
            rows.append((rid, hid, day, *px))
            done.add((rid, hid))
            if i % 2000 == 0:
                print(f"  {i}/{len(keys)}", flush=True)
            if len(rows) >= 2000:
                out.executemany("INSERT OR REPLACE INTO p10 VALUES (?,?,?,?,?,?,?)", rows)
                out.commit()
                rows.clear()
        out.executemany("INSERT OR REPLACE INTO p10 VALUES (?,?,?,?,?,?,?)", rows)
        out.commit()
    work(out, "raw10")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone():
        work(db, "odds_raw")
    db.close()
    print("adding up the races", flush=True)
    txt = check(out, off)
    out.close()
    return txt


def check(out, off: dict) -> str:
    """Are the prices believable? A real set of back prices can't add up to under 100%. No results are looked at."""
    got = {(r, h): (d, e, b) for r, h, d, e, b in out.execute("SELECT race_id, horse_id, day, ex10, best10 FROM p10")}
    lines = ["PROPER 10am PRICES - every jumps runner since 17 March 2025"]
    races: dict = {}
    for k in off:
        races.setdefault(k[0], []).append(got.get(k))
    for y in ("2025", "2026"):
        ks = [k for k, v in off.items() if v[1][:4] == y]
        if not ks:
            continue
        ex = sum(1 for k in ks if k in got and got[k][1])
        full = [sum(1 / g[1] for g in v) for r, v in races.items() if len(v) > 1 and all(g and g[1] for g in v)
                and v[0][0][:4] == y]
        r = [got[k][1] / got[k][2] for k in ks if k in got and got[k][1] and got[k][2]]
        s = (f"  {y}: {len(ks)} runners · history stored {sum(k in got for k in ks) / len(ks):.0%} · Betfair price at 10am "
             f"{ex / len(ks):.0%}")
        if full:
            s += (f" · {len(full)} races fully priced, middle book {np.median(full):.1%}, under 100% in "
                  f"{np.mean(np.array(full) < 1):.0%}")
        if r:
            s += f" · v best bookie at 10am {np.median(r) - 1:+.0%}"
        lines.append(s)
    return "\n".join(lines)


def proper(hist_db) -> dict:
    """{(race_id, horse_id): Betfair price really on offer at 10am} from odds10.sqlite, or {} if not built yet."""
    from pathlib import Path
    path = next((r[2] for r in hist_db.execute("PRAGMA database_list") if r[1] == "main"), "")
    f = Path(path).parent / "odds10.sqlite" if path else None
    if not f or not f.exists():
        return {}
    con = sqlite3.connect(f"file:{f}?mode=ro", uri=True, timeout=60)
    try:
        return {(r, h): p for r, h, p in con.execute("SELECT race_id, horse_id, ex10 FROM p10 WHERE ex10 > 1")}
    except sqlite3.OperationalError:
        return {}
    finally:
        con.close()


def fetch(hist_db, api, keys: list, pause: float = PAUSE) -> int:
    """Get the proper 10am price for just these (race_id, horse_id) runners now, without waiting for the full download
    (which can carry on alongside). Returns how many are priced."""
    from pathlib import Path
    path = next(r[2] for r in hist_db.execute("PRAGMA database_list") if r[1] == "main")
    out = _open(str(Path(path).parent / "odds10.sqlite"))
    stored = hist_db.execute("SELECT 1 FROM sqlite_master WHERE name='odds_raw'").fetchone()
    done = {(r, h) for r, h in out.execute("SELECT race_id, horse_id FROM p10")}
    todo = [k for k in keys if k not in done]
    print(f"proper 10am prices: {len(keys)} runners needed, {len(todo)} to work out or fetch", flush=True)
    for i, (rid, hid) in enumerate(todo, 1):
        q = "SELECT raw FROM {} WHERE race_id=? AND horse_id=?"
        r = out.execute(q.format("raw10"), (rid, hid)).fetchone()
        r = r or (hist_db.execute(q.format("odds_raw"), (rid, hid)).fetchone() if stored else None)
        off, day = hist_db.execute("SELECT off, date FROM races2 WHERE race_id=?", (rid,)).fetchone()
        if r:
            odds = json.loads(zlib.decompress(r[0]))
        else:
            began = time.time()
            odds = _ask(api, rid, hid, pause)
            if odds == "refused":
                raise SystemExit("Racing API refused the request")
            time.sleep(max(0.0, pause - (time.time() - began)))
            if odds is None:
                continue
            out.execute("INSERT OR REPLACE INTO raw10 VALUES (?,?,?)", (rid, hid, _pack(odds)))
        px = _prices(odds, off)
        if px:
            out.execute("INSERT OR REPLACE INTO p10 VALUES (?,?,?,?,?,?,?)", (rid, hid, str(day)[:10], *px))
        out.commit()  # every runner: never holds the file against the full download
        if i % 50 == 0:
            print(f"  {i}/{len(todo)}", flush=True)
    n = sum(1 for k in keys if (out.execute("SELECT ex10 FROM p10 WHERE race_id=? AND horse_id=?", k).fetchone() or [0])[0])
    out.close()
    return n


def verify(hist_db, api, days: list[str]) -> str:
    """Harry 22 Dec ('I don't think this is right at all'): is the Racing API's 'Betfair Exchange' price the real one? Set
    it beside the best back prices our own bot took from Betfair at 60 / 30 min (every runner) and at 10am (Rule I's
    bets). Prices only, no results."""
    from .factors import _has_table
    from .livetest import norm
    q = ",".join("?" * len(days))
    who = {(str(d)[:10], norm(h)): (r, hid) for d, h, r, hid in hist_db.execute(
        "SELECT ra.date, ru.horse, ru.race_id, ru.horse_id FROM runs ru JOIN races2 ra USING(race_id) WHERE ra.date >= ?"
        " AND ra.date <= ?", (min(days), max(days)))}
    names = {(m, s): (d, norm(h)) for d, m, s, h in hist_db.execute(
        f"SELECT day, market_id, sel, horse FROM livetest WHERE day IN ({q})", days)}
    if _has_table(hist_db, "bspall"):
        names.update({(m, s): (d, norm(h)) for d, m, s, h in hist_db.execute(
            f"SELECT day, market_id, sel, horse FROM bspall WHERE day IN ({q})", days)})
    ours: dict = {}  # (snap) -> [(race_id, horse_id), our price]
    for m, s, snap, p in hist_db.execute(
            f"SELECT market_id, sel, snap, price FROM livepx WHERE day IN ({q}) AND snap IN ('p60','p30')", days):
        k = who.get(names.get((m, s)))
        if k and p:
            ours.setdefault(snap, []).append((k, p))
    for d, h, p in hist_db.execute(f"SELECT day, horse, taken FROM livetest WHERE rule='I' AND day IN ({q})", days):
        k = who.get((d, norm(h)))
        if k and p:
            ours.setdefault("10am", []).append((k, p))
    keys = sorted({k for v in ours.values() for k, _p in v})
    fetch(hist_db, api, keys)
    from pathlib import Path
    path = next(r[2] for r in hist_db.execute("PRAGMA database_list") if r[1] == "main")
    con = sqlite3.connect(str(Path(path).parent / "odds10.sqlite"), timeout=60)
    api_px = {k: con.execute("SELECT ex10, ex60, ex30 FROM p10 WHERE race_id=? AND horse_id=?", k).fetchone() for k in keys}
    con.close()
    size: dict = {}
    for r, _h in who.values():
        size[r] = size.get(r, 0) + 1
    out = ["IS THE RACING API'S BETFAIR PRICE RIGHT? - v the price our own bot took from Betfair at the same moment · "
           + ", ".join(days)]
    for snap, col, lab in (("p60", 1, "60 min"), ("p30", 2, "30 min"), ("10am", 0, "10am (Rule I bets)")):
        pairs = [(k, p, api_px[k][col]) for k, p in ours.get(snap, []) if api_px.get(k) and api_px[k][col]]
        if not pairs:
            out.append(f"  {lab}: nothing to compare")
            continue
        r = np.array([a / p for _k, p, a in pairs])
        s = (f"  {lab}: {len(pairs)} runners · API v ours, middle {np.median(r) - 1:+.1%} · within 5% of ours "
             f"{np.mean(np.abs(r - 1) <= 0.05):.0%} · more than 20% out {np.mean(np.abs(r - 1) > 0.2):.0%}")
        by: dict = {}
        for k, p, a in pairs:
            by.setdefault(k[0], []).append((1 / p, 1 / a))
        full = [v for rid, v in by.items() if len(v) == size.get(rid)]
        if full and snap != "10am":
            s += (f" · prices add up to: ours {np.median([sum(x[0] for x in v) for v in full]):.1%}, API "
                  f"{np.median([sum(x[1] for x in v) for v in full]):.1%} ({len(full)} races)")
        out.append(s)
        if snap == "10am":
            out += [f"     ours {p:.2f} · API {a:.2f}" for _k, p, a in pairs]
    return "\n".join(out)
