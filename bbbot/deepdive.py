"""Harry 23 Dec: 'how far can you go into the results? We need to find out everything about these winners... can we get 2
hours before.' One track's 2025 handicap hurdles (from 17 March, when proper Betfair prices start): every runner in full -
winners and the horses they beat - as a page to read on a phone. 2025 is the year for LOOKING; 2026 is locked, is the only
check left for whatever he spots, and nothing dated 2026 is read here.

Each query on history.sqlite is one short read, so it is safe while racing is on."""
from __future__ import annotations

import base64
import html
import json
import re
import sqlite3
import zlib
from collections import defaultdict
from datetime import date, datetime

from .careers import unpack
from .courses import _clean
from .factors import code
from .gofront import GROUPS, TRACKS, habit
from .shorten import COMM, TIMES, _names, _tags, exchange_line, prices_at
from .tenam import START, UK
from .winners import GO, _fig, _things
from .winners import load as load_rows

END = "2026-01-01"
STYLE = {"F": "led", "P": "prominent", "M": "midfield", "H": "held up"}
SHOW = [k for k, (lab, _m) in enumerate(TIMES) if lab in ("2 hours", "1 hour", "30 min")]
H2, H1, M30 = SHOW
RUNS = ("race_id", "date", "course", "type", "hcap", "going", "dist", "cls", "field", "pos", "btn", "rating", "wt", "headgear", "style",
        "trav", "sp", "bsp", "jockey_id", "trainer_id")


def _d(x) -> str:
    x = str(x)[:10]
    return f"{x[8:10]}/{x[5:7]}/{x[2:4]}"


def _raw(db, rid: str, has: set) -> dict:
    for t in ("races", "oldraces"):
        if t in has:
            got = db.execute(f"SELECT raw FROM {t} WHERE race_id=?", (rid,)).fetchone()
            if got and got[0]:
                return json.loads(zlib.decompress(got[0]) if isinstance(got[0], bytes) else got[0])
    return {}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def at_track(db, course: str) -> list:
    """Every jumps run there since 2021: (day, trainer, jockey, won) - one race at a time."""
    names = [c for (c,) in db.execute("SELECT DISTINCT course FROM races2").fetchall() if c and _clean(c).lower() == course.lower()]
    races = db.execute(f"SELECT race_id, date, type FROM races2 WHERE date >= '2021-01-01' AND date < ? AND course IN ({','.join('?' * len(names))})",
                       (END, *names)).fetchall()
    out = []
    for rid, day, typ in races:
        if code(str(typ or "")) in ("H", "C"):
            out += [(str(day)[:10], t, j, p == 1) for t, j, p in
                    db.execute("SELECT trainer_id, jockey_id, pos FROM runs WHERE race_id=?", (rid,)).fetchall()]
    return out


def gather(hist_path: str, base, course: str) -> list[dict]:
    """One dict per race, runners in finishing order. Everything under a runner is from before the race except the keys
    pos / won / bsp / today / later."""
    rows = [r for r in load_rows(str(base / "features.sqlite"), "2025", [course]) if START <= str(r["date"])[:10] < END]
    db = sqlite3.connect(hist_path, timeout=60)
    odds = sqlite3.connect(str(base / "odds10.sqlite"), timeout=60)
    has = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    track = at_track(db, _clean(course))
    raws: dict = {}

    def raw(rid):
        if rid not in raws:
            rc = _raw(db, rid, has)
            raws[rid] = {x.get("horse_id"): (str(x.get("comment") or "").strip(), x.get("jockey") or "", x.get("ovr_btn"))
                         for x in rc.get("runners") or []} if rc else {}
        return raws[rid]

    def career(hid):
        """race_id -> (comment, jockey) from the horse's own career record: that's where most race comments are."""
        got = db.execute("SELECT raw FROM careers WHERE horse_id=?", (hid,)).fetchone() if "careers" in has else None
        out = {}
        try:
            for rc in unpack(got[0]) if got else []:
                x = next((x for x in rc.get("runners") or [] if x.get("horse_id") == hid), None)
                if x:
                    out[rc.get("race_id")] = (str(x.get("comment") or "").strip(), x.get("jockey") or "")
        except (ValueError, zlib.error, AttributeError):  # one damaged record shouldn't stop the page
            pass
        return out

    def said(mine, rid, hid):
        a, b = mine.get(rid, ("", "")), raw(rid).get(hid, ("", "", None))
        return a[0] or b[0], a[1] or b[1]

    by = defaultdict(list)
    for r in rows:
        by[r["race_id"]].append(r)
    races = []
    for rid, v in sorted(by.items(), key=lambda kv: (str(kv[1][0]["date"]), str(kv[1][0]["off"]))):
        card, rs = _names(db, rid), []
        for r in v:
            hid, day = r["horse_id"], str(r["date"])[:10]
            c = card.get(hid) or {}
            q = ("SELECT ra.race_id, ra.date, ra.course, ra.type, ra.hcap, ra.going, ra.dist, ra.cls, ra.field, ru.pos, ru.ovr, ru.rating,"
                 " ru.wt, ru.headgear, ru.style, ru.trav, ru.sp, ru.bsp, ru.jockey_id, ru.trainer_id FROM runs ru JOIN races2 ra"
                 " USING(race_id) WHERE ru.horse_id=? AND ra.date < ?")
            al = sorted((dict(zip(RUNS, x)) for x in db.execute(q, (hid, END)).fetchall()), key=lambda x: str(x["date"]), reverse=True)
            now = next((x for x in al if x["race_id"] == rid), {})
            past = [x for x in al if str(x["date"])[:10] < day]
            later = [x for x in al if str(x["date"])[:10] > day]
            mine = career(hid)
            for x in past[:8]:
                x["comment"], x["jockey"] = said(mine, x["race_id"], hid)
            got = odds.execute("SELECT raw FROM raw10 WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
            if not got and "odds_raw" in has:
                got = db.execute("SELECT raw FROM odds_raw WHERE race_id=? AND horse_id=?", (rid, hid)).fetchone()
            px = [None] * len(TIMES)
            try:
                off = datetime.fromisoformat(str(r["off"]))
                if got and off.tzinfo:
                    px = [p if p > 1 else None for p in prices_at(exchange_line(json.loads(zlib.decompress(got[0]))), off)]
            except ValueError:
                pass
            jumps = [x for x in past if code(str(x["type"] or "")) in ("H", "C")]
            T = [w for d, t, _j, w in track if d < day and t and t == now.get("trainer_id")]
            J = [w for d, _t, j, w in track if d < day and j and j == now.get("jockey_id")]
            wins = [x for x in past if x["pos"] == 1 and x["hcap"] and code(str(x["type"] or "")) == "H" and x["rating"]]
            changed = [str(y.get("change_date") if isinstance(y, dict) else y)[:10] for y in c.get("prev_trainers") or []]
            new = any(re.match(r"\d{4}-\d\d-\d\d$", x) and 0 <= (date.fromisoformat(day) - date.fromisoformat(x)).days <= 90 for x in changed)
            rs.append(dict(
                r, px=px, past=past, now=now, habit=habit([x["style"] for x in jumps]), here=[x for x in jumps if _clean(x["course"] or "") == _clean(course)],
                trainer=c.get("trainer"), jockey=c.get("jockey"), headgear=c.get("headgear"), sire=c.get("sire"),
                hg1=str(c.get("headgear_run") or "") == "1", wind1=str(c.get("wind_surgery_run") or "") == "1", newyard=new,
                t14=_num((c.get("trainer_14_days") or {}).get("percent")) if isinstance(c.get("trainer_14_days"), dict) else None,
                T=(len(T), sum(T)), J=(len(J), sum(J)), lastwin=wins[0]["rating"] if wins else None,
                samejock=bool(past) and bool(now.get("jockey_id")) and past[0]["jockey_id"] == now.get("jockey_id"),
                today=said(mine, rid, hid)[0], later=[(str(x["date"])[:10], x["course"], x["pos"]) for x in reversed(later)][:3],
                tags=_tags(r, c), things=sorted(_things(r, c))))
        lead = sum(x["habit"] == GROUPS[0] for x in rs)
        for x in rs:
            x["things"] = sorted(set(x["things"]) | more(x, rs, lead))
        rs.sort(key=lambda x: (x["pos"] or 99, x["bsp"] or 999))
        p2 = [x["px"][H2] for x in rs]
        races.append(dict(race_id=rid, date=str(v[0]["date"])[:10], off=str(v[0]["off"]), dist=v[0]["dist"], going5=v[0]["going5"], cls=v[0]["cls"],
                          leaders=lead, runners=rs, late_nr=all(p2) and sum(1 / p for p in p2) < 0.95))
    db.close()
    odds.close()
    return races


def more(x: dict, rs: list, lead: int) -> set:
    """Extra yes / no facts, all known before the race."""
    p, wts = x["past"][0] if x["past"] else {}, sorted((y["wt"] or 0 for y in rs), reverse=True)
    btn = p.get("btn") if p.get("pos") and p["pos"] > 1 else None
    yr = [y for y in x["past"] if (date.fromisoformat(str(x["date"])[:10]) - date.fromisoformat(str(y["date"])[:10])).days <= 365]
    mark = x["rating"]
    return {n for n, ok in (
        (x["habit"] or "", bool(x["habit"])), ("usually leads and is the only one", x["habit"] == GROUPS[0] and lead == 1),
        ("won at THIS track before", any(y["pos"] == 1 for y in x["here"])), ("ran at this track before, never won", bool(x["here"]) and not any(y["pos"] == 1 for y in x["here"])),
        ("first time at this track", not x["here"]), ("same jockey as last time", x["samejock"]), ("different jockey", bool(x["past"]) and not x["samejock"]),
        ("trainer 15%+ at this track (10+ runners)", x["T"][0] >= 10 and x["T"][1] / x["T"][0] >= .15),
        ("trainer under 8% at this track (10+ runners)", x["T"][0] >= 10 and x["T"][1] / x["T"][0] < .08),
        ("jockey 15%+ at this track (10+ rides)", x["J"][0] >= 10 and x["J"][1] / x["J"][0] >= .15),
        ("yard in form (20%+ last 14 days)", (x["t14"] or 0) >= 20), ("yard cold (no winners last 14 days)", x["t14"] == 0),
        ("first run since a wind op", x["wind1"]), ("first time in this headgear", x["hg1"]), ("new trainer in the last 90 days", x["newyard"]),
        ("on a mark no higher than its last win", bool(mark and x["lastwin"]) and mark <= x["lastwin"]),
        ("higher mark than its last win", bool(mark and x["lastwin"]) and mark > x["lastwin"]), ("never won a handicap hurdle", not x["lastwin"]),
        ("beaten under 5 lengths last time", btn is not None and btn < 5), ("beaten 20+ lengths last time", btn is not None and btn >= 20),
        ("travelled well last time", bool(p.get("trav"))), ("last run over fences", code(str(p.get("type") or "")) == "C"), ("last run on the Flat", bool(p) and code(str(p.get("type") or "")) == "F"),
        ("won in the last year", any(y["pos"] == 1 for y in yr)), ("no win in the last year", bool(yr) and not any(y["pos"] == 1 for y in yr)),
        ("5 or fewer jumps runs", (x["n_jumps"] or 0) <= 5), ("20+ jumps runs", (x["n_jumps"] or 0) >= 20), ("top weight", bool(x["wt"]) and x["wt"] == wts[0]),
        ("bottom third of the weights", bool(x["wt"]) and wts.index(x["wt"]) >= 2 * len(wts) / 3)) if ok and n}


def table(races: list[dict]) -> list[tuple]:
    """fact, ran, won, expected at SP, share of winners, share of runners, 2-hour price v SP, profit at the 2-hour price per bet."""
    al = [x for rc in races for x in rc["runners"] if x["bsp"] and x["bsp"] > 1]
    nw, out = max(1, sum(x["won"] == 1 for x in al)), []
    good = {id(x) for rc in races if not rc["late_nr"] for x in rc["runners"] if x["px"][H2]}
    for t in ["EVERY RUNNER"] + sorted({t for x in al for t in x["things"]}):
        rs = al if t == "EVERY RUNNER" else [x for x in al if t in x["things"]]
        w, e = sum(x["won"] == 1 for x in rs), sum(1 / x["bsp"] for x in rs)
        p = [x for x in rs if id(x) in good]
        mv = sum(1 / x["bsp"] for x in p) / sum(1 / x["px"][H2] for x in p) - 1 if p else None
        pl = sum((x["px"][H2] - 1) * (1 - COMM) if x["won"] == 1 else -1 for x in p) / len(p) if p else None
        if len(rs) >= 15:
            out.append((t, len(rs), w, e, w / nw, len(rs) / len(al), mv, pl))
    return out[:1] + sorted(out[1:], key=lambda x: -(x[2] / x[3]))


def _px(x: dict) -> str:
    f = lambda p: f"{p:.1f}" if p else "?"  # noqa: E731
    return f"{f(x['px'][H2])} → {f(x['px'][H1])} → {f(x['px'][M30])} → SP {f(x['bsp'])}"


def _run(x: dict) -> str:
    e = lambda s: html.escape(str(s))  # noqa: E731
    pos = f"{x['pos']}/{x['field'] or '?'}" if x["pos"] else "didn't finish"
    kind = {"H": "hurdle", "C": "chase", "B": "bumper", "F": "flat"}[code(str(x["type"] or ""))]
    bits = [f"{(x['dist'] or 0) / 8:.1f}m", e(x["going"] or "?"), ("hcap " if x["hcap"] else "") + kind, e(x["cls"] or "")]
    if x["rating"]:
        bits.append(f"mark {x['rating']:.0f}")
    if x["pos"] and x["pos"] > 1 and x["btn"] is not None:
        bits.append(f"beaten {x['btn']:g}L")
    pr = x["bsp"] or x["sp"]
    if pr:
        bits.append(f"SP {pr:.1f}")
    if x["style"] in STYLE:
        bits.append(STYLE[x["style"]])
    if x.get("jockey"):
        bits.append(e(x["jockey"]))
    cm = f"<i>{e(x['comment'])}</i>" if x.get("comment") else ""
    return f"<li{' class=w' if x['pos'] == 1 else ''}><b>{pos}</b> {_d(x['date'])} {e(x['course'])} · {' · '.join(b for b in bits if b)}{cm}</li>"


def _runner(x: dict, opened: bool) -> str:
    e = lambda s: html.escape(str(s))  # noqa: E731
    pos = "WON" if x["won"] == 1 else f"{x['pos']}." if x["pos"] else "DNF"
    w = [y for y in x["past"] if y["pos"] == 1]
    lines = [f"form {_fig(x)} · {x['days_off'] if x['days_off'] is not None else '?'} days off · aged {x['age'] or '?'} · "
             f"mark {x['rating'] or 0:.0f}" + (f" (last won off {x['lastwin']:.0f})" if x["lastwin"] else " (never won a handicap hurdle)"),
             f"{e(x['trainer'] or '?')}: {x['T'][1]} from {x['T'][0]} here since 2021" + (f", {x['t14']:.0f}% last 14 days" if x["t14"] is not None else ""),
             f"{e(x['jockey'] or '?')}: {x['J'][1]} from {x['J'][0]} here" + (" · same jockey as last time" if x["samejock"] else ""),
             f"runs here: {len(x['here'])}, won {sum(y['pos'] == 1 for y in x['here'])} · {x['habit'] or 'running style not known'}"]
    ch = x["tags"] + [t for t, ok in (("FIRST TIME IN HEADGEAR", x["hg1"]), ("FIRST RUN SINCE WIND OP", x["wind1"]), ("NEW TRAINER", x["newyard"])) if ok]
    lines.append(e(" · ".join(ch) or "nothing stands out"))
    lines.append("all wins: " + ("; ".join(f"{e(y['course'])} {(y['dist'] or 0) / 8:.1f}m {e(y['going'] or '?')}" + (f" off {y['rating']:.0f}" if y["rating"] else "")
                                           for y in w[:8]) or "none"))
    past = "".join(_run(y) for y in x["past"][:8])
    aft = ""
    if x["today"]:
        aft += f"<p class=a>In the race: {e(x['today'])}</p>"
    if x["later"]:
        aft += "<p class=a>Next runs: " + " · ".join(f"{e(c)} {p or 'DNF'}" for _dd, c, p in x["later"]) + "</p>"
    return (f"<details{' open' if opened else ''} class='r{' won' if x['won'] == 1 else ''}'><summary><b>{pos}</b> {e(x['horse'])} <span>{_px(x)}</span></summary>"
            + "".join(f"<p>{ln}</p>" for ln in lines) + f"<ol>{past}</ol>{aft}</details>")


CSS = """body{font:16px/1.45 -apple-system,system-ui,sans-serif;margin:0 auto;max-width:760px;padding:14px;color:#1c2321;background:#fff}
h1{font-size:22px;margin:4px 0}h2{font-size:18px;margin:26px 0 8px}p{margin:4px 0}summary{cursor:pointer;padding:9px 2px}
.race{border-top:2px solid #1c2321}.r{border-top:1px solid #cdd5d1;padding:0 0 4px 8px}.r.won{border-left:4px solid #1d7a4c}
summary span{display:block;color:#4a5752;font-size:14px;font-variant-numeric:tabular-nums}ol{list-style:none;margin:6px 0;padding:0}
li{border-top:1px dotted #cdd5d1;padding:6px 0;font-size:14px}li.w b{color:#1d7a4c}li i{display:block;color:#4a5752}.a{color:#6b4a12;font-size:14px}
.t{overflow-x:auto}table{border-collapse:collapse;font-size:14px;width:100%}td,th{padding:6px 5px;border-top:1px solid #cdd5d1;text-align:right;vertical-align:top}
td:first-child,th:first-child{text-align:left}"""


def page(races: list[dict], course: str) -> str:
    e = html.escape
    n = sum(len(r["runners"]) for r in races)
    out = [f"<!DOCTYPE html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{e(course)} 2025</title>"
           f"<style>{CSS}</style><h1>{e(course)} handicap hurdles, 2025</h1><p>{len(races)} races, {n} runners. Tap a race to open it, then tap any horse. "
           "Prices are Betfair 2 hours → 1 hour → 30 minutes before → SP. Brown text happened during or after the race, so you couldn't have used it.</p><h2>The races</h2>"]
    for rc in races:
        rs = rc["runners"]
        w = next((x for x in rs if x["won"] == 1), None)
        t = datetime.fromisoformat(rc["off"]) if "T" in rc["off"] else None
        go = GO[int(rc["going5"])] if rc["going5"] is not None and rc["going5"] >= 0 else "?"
        cl = f"Class {rc['cls'] - 4}" if rc["cls"] and rc["cls"] >= 5 else "graded" if rc["cls"] else "?"
        head = f"{_d(rc['date'])}{f' {t.astimezone(UK) if t.tzinfo else t:%H:%M}' if t else ''} · {(rc['dist'] or 0) / 8:.1f}m · {go} · {cl} · {len(rs)} ran"
        out.append(f"<details class=race><summary><b>{e(w['horse']) if w else 'no winner on file'}</b> {_px(w) if w else ''}<span>{head}</span></summary>"
                   f"<p>{rc['leaders']} usual front-runner{'' if rc['leaders'] == 1 else 's'} in the race"
                   + (" · a horse probably came out in the last 2 hours, so the early prices look bigger than they were" if rc["late_nr"] else "") + "</p>"
                   + "".join(_runner(x, x["won"] == 1) for x in rs) + "</details>")
    tb = table(races)
    out.append("<h2>What the winners had that the losers didn't</h2><p>'Should have won' is what Betfair SP expected. Compare that with 'won'. With this many "
               "lines on so few races, some will look good by luck alone.</p><div class=t><table><tr><th>Known before the race<th>Ran<th>Won<th>Should have won"
               "<th>Profit at 2-hour price</tr>")
    out += [f"<tr><td>{e(t)}<td>{a}<td>{b}<td>{c:.1f}<td>{f'{pl:+.0%}' if pl is not None else '?'}</tr>" for t, a, b, c, _s, _r, _m, pl in tb]
    out.append("</table></div>")
    data = base64.b64encode(zlib.compress(json.dumps(races, default=str).encode(), 9)).decode()  # so Claude can work on the same numbers
    return "\n".join(out) + f"<script type='application/x-data' id=d>{data}</script></html>"


def send(token: str, chat: str, path, caption: str, mime: str = "text/html") -> bool:
    """To Harry's own Telegram. Errors are named only by type: their text would contain the token."""
    import requests
    if not token or not chat:
        return False
    try:
        with open(path, "rb") as f:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendDocument", data={"chat_id": chat, "caption": caption},
                              files={"document": (path.name, f, mime)}, timeout=120)
        return r.status_code == 200
    except requests.RequestException as err:
        print(f"Telegram: {type(err).__name__}")
        return False


FOUR = ("Newton Abbot", "Bangor", "Stratford", "Taunton")
SPOTTED = ("won last time", "mark up 3lb+", "won in the last year", "aged 8+", "no win in the last year", "mark down 3lb+")  # seen at Newton Abbot


def _sum(rs: list) -> str:
    """rs = slim runners: (things, won, bsp, 2-hour price or None, horse)."""
    if not rs:
        return "none"
    w, e = sum(r[1] for r in rs), sum(1 / r[2] for r in rs)
    g = sorted(((r[3] - 1) * (1 - COMM) if r[1] else -1.0 for r in rs if r[3]), reverse=True)
    sp = sum((r[2] - 1) * (1 - COMM) if r[1] else -1.0 for r in rs) / len(rs)
    out = f"{len(rs)} ran · {w} won v {e:.1f} expected · SP {sp:+.0%}"
    if g:
        out += f" · 2-hour {sum(g) / len(g):+.0%} ({sum(g):+.1f} pts" + (f", {sum(g[1:]):+.1f} without its best winner)" if g[0] > 0 else ")")
    return out


def compare(by: dict) -> str:
    """Harry 23 Dec: 'run the same with all the similar tracks'. The six things were spotted at Newton Abbot, so the other three
    tracks are the check; the longer list underneath is only for looking."""
    new = [r for t, v in by.items() if t != "Newton Abbot" for r in v]
    al = [r for v in by.values() for r in v]
    out = ["THE FOUR TRACKS, handicap hurdles 17 March - December 2025 · expected = winners Betfair SP says it should have had · "
           "2-hour = profit per bet at the Betfair price 2 hours out (races with a likely late non-runner left out)",
           f"\nEVERY HORSE\n  other three: {_sum(new)}\n  all four: {_sum(al)}", "\nTHE SIX THINGS SPOTTED AT NEWTON ABBOT:"]
    for f in SPOTTED:
        out.append(f"\n{f.upper()}\n  OTHER THREE (the check): {_sum([r for r in new if f in r[0]])}")
        out += [f"  {t}: {_sum([r for r in v if f in r[0]])}" for t, v in by.items()]
    tab = []
    for f in {f for r in al for f in r[0]} - set(SPOTTED):
        a, b = ([r for r in v if f in r[0]] for v in (by.get("Newton Abbot", []), new))
        if len(a) >= 15 and len(b) >= 25:
            x, y = (sum(r[1] for r in v) / sum(1 / r[2] for r in v) for v in (a, b))
            tab.append((min(x, y), max(x, y), f, a + b))
    for lab, rows in (("EVERYTHING ELSE that won MORE than expected at Newton Abbot AND the other three", sorted((t for t in tab if t[0] > 1), reverse=True)),
                      ("EVERYTHING ELSE that won LESS than expected at both", sorted((t for t in tab if t[1] < 1), key=lambda t: t[1]))):
        out.append(f"\n{lab} (of {len(tab)} things):")
        out += [f"  {t[2]}: {_sum(t[3])}" for t in rows[:8]] or ["  none"]
    return "\n".join(out)


def slim(races: list[dict]) -> list:
    return [(set(x["things"]), x["won"] == 1, x["bsp"], None if rc["late_nr"] else x["px"][H2], x["horse"])
            for rc in races for x in rc["runners"] if x["bsp"] and x["bsp"] > 1]


def run_four(hist_path: str, base, token: str = "", chat: str = "") -> str:
    by, out = {}, []
    for t in FOUR:  # one track in memory at a time: the server only has 1GB
        print(f"  {t}...", flush=True)
        races = gather(hist_path, base, t)
        if races:
            by[t] = slim(races)
        out.append(_save(races, base, t, token, chat))
    return "\n".join(out) + "\n\n" + compare(by)


def run(hist_path: str, base, course: str | None, token: str = "", chat: str = "") -> str:
    c = next((t for t in TRACKS if _clean(t).lower() == _clean(course or "Newton Abbot").lower()), None)
    if not c:
        return "Track must be one of: " + ", ".join(TRACKS)
    return _save(gather(hist_path, base, c), base, c, token, chat)


def _save(races: list[dict], base, c: str, token: str, chat: str) -> str:
    if not races:
        return f"No handicap hurdles found at {c} from 17 March to December 2025."
    path = base / f"{c.replace(' ', '-')}-2025.html"
    path.write_text(page(races, c), encoding="utf-8")
    al = [x for rc in races for x in rc["runners"]]
    cov = lambda f: f"{sum(bool(f(x)) for x in al) / len(al):.0%}"  # noqa: E731
    ok = send(token, chat, path, f"{c} handicap hurdles 2025 - every runner")
    return (f"{c.upper()} 2025: {len(races)} races, {len(al)} runners · file {path.stat().st_size / 1e6:.1f}MB\n"
            f"  2-hour price on file for {cov(lambda x: x['px'][H2])} · running style {cov(lambda x: x['habit'])} · a race comment from an earlier run "
            f"{cov(lambda x: any(y.get('comment') for y in x['past']))} · trainer's name {cov(lambda x: x['trainer'])}\n"
            f"  races where a horse probably came out late: {sum(rc['late_nr'] for rc in races)}\n"
            + ("SENT TO YOUR TELEGRAM" if ok else f"NOT SENT - the file is on the server: {path}"))
