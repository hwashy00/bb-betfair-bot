"""Football edge hunting on free football-data.co.uk history.

`fbdl`   - every match, ~24 leagues, 2012/13 on, into football.sqlite: result, half-time, shots, shots on
           target, corners, fouls, cards, referee, and opening ("pre-match", taken ~1 day before) + closing
           prices: Pinnacle / best / average / Bet365 / Betfair exch for 1X2, O/U 2.5 and Asian handicap.
`fbedge` - tests angles by CLV: back at the OPENING Pinnacle price, compare with the de-margined Pinnacle
           CLOSE. CLV needs far fewer bets than ROI to mean something. ROI at the close shown too (± 1 SE),
           and every angle split into two periods (2012/13-2018/19 vs 2019/20+) - like racing, an angle
           only counts if it holds in both.

Runs league by league so the 1GB server never holds the whole table in memory."""
from __future__ import annotations

import csv
import io
import logging
import math
import sqlite3
import time
from collections import defaultdict, deque
from datetime import date

from .devig import power

log = logging.getLogger(__name__)

LEAGUES = {"E0": "Premier League", "E1": "Championship", "E2": "League One", "E3": "League Two",
           "EC": "National League", "SC0": "Scot Prem", "SC1": "Scot Champ", "SC2": "Scot L1",
           "SC3": "Scot L2", "D1": "Bundesliga", "D2": "Bundesliga 2", "I1": "Serie A", "I2": "Serie B",
           "SP1": "La Liga", "SP2": "Segunda", "F1": "Ligue 1", "F2": "Ligue 2", "N1": "Eredivisie",
           "B1": "Belgium", "P1": "Portugal", "T1": "Turkey", "G1": "Greece"}
# division -> country (Betfair country code). Explicit: SC* (Scotland) and SP* (Spain) both start with S.
COUNTRY = {"E0": "GB", "E1": "GB", "E2": "GB", "E3": "GB", "EC": "GB", "SC0": "GB", "SC1": "GB", "SC2": "GB",
           "SC3": "GB", "D1": "DE", "D2": "DE", "I1": "IT", "I2": "IT", "SP1": "ES", "SP2": "ES", "F1": "FR",
           "F2": "FR", "N1": "NL", "B1": "BE", "P1": "PT", "T1": "TR", "G1": "GR"}
# division -> the division below it (for promoted / relegated teams)
BELOW = {"E0": "E1", "E1": "E2", "E2": "E3", "E3": "EC", "SC0": "SC1", "SC1": "SC2", "SC2": "SC3",
         "D1": "D2", "I1": "I2", "SP1": "SP2", "F1": "F2"}
ABOVE = {v: k for k, v in BELOW.items()}
TOP = {"E0", "D1", "I1", "SP1", "F1"}

# our column -> football-data column names, first one present wins (newer name first, Betbrain fallback)
COLS = {
    "hthg": ["HTHG"], "htag": ["HTAG"], "referee": ["Referee"],
    "hs": ["HS"], "as_": ["AS"], "hst": ["HST"], "ast": ["AST"], "hc": ["HC"], "ac": ["AC"],
    "hf": ["HF"], "af": ["AF"], "hy": ["HY"], "ay": ["AY"], "hr": ["HR"], "ar": ["AR"],
}
_1X2 = {"p": ("PS", "PSC"), "mx": ("Max", "MaxC"), "av": ("Avg", "AvgC"), "b365": ("B365", "B365C"),
        "bfe": ("BFE", "BFEC")}
for k, (o, c) in _1X2.items():
    for s in "hda":
        fallback = {"mx": f"BbMx{s.upper()}", "av": f"BbAv{s.upper()}", "p": f"P{s.upper()}"}.get(k)
        COLS[f"{k}{s}"] = [f"{o}{s.upper()}"] + ([fallback] if fallback else [])
        COLS[f"{k}c{s}"] = [f"{c}{s.upper()}"]
_OU = {"p": ("P", "PC"), "mx": ("Max", "MaxC"), "av": ("Avg", "AvgC"), "b365": ("B365", "B365C"),
       "bfe": ("BFE", "BFEC")}
for k, (o, c) in _OU.items():
    for s, sym in (("u", "<"), ("o", ">")):
        COLS[f"{k}{s}"] = [f"{o}{sym}2.5"] + ([f"BbMx{sym}2.5"] if k == "mx" else
                                              [f"BbAv{sym}2.5"] if k == "av" else [])
        COLS[f"{k}c{s}"] = [f"{c}{sym}2.5"]
COLS.update({"ahl": ["AHh", "BbAHh"], "ahcl": ["AHCh"],
             "pahh": ["PAHH"], "paha": ["PAHA"], "pcahh": ["PCAHH"], "pcaha": ["PCAHA"],
             "mxahh": ["MaxAHH", "BbMxAHH"], "mxaha": ["MaxAHA", "BbMxAHA"],
             "mxcahh": ["MaxCAHH"], "mxcaha": ["MaxCAHA"],
             "avahh": ["AvgAHH", "BbAvAHH"], "avaha": ["AvgAHA", "BbAvAHA"],
             "avcahh": ["AvgCAHH"], "avcaha": ["AvgCAHA"]})
TEXT = {"referee"}
FIELDS = ["season", "div", "date", "time", "home", "away", "fthg", "ftag"] + list(COLS)


def seasons(first: int = 2012, last: int | None = None):
    if last is None:
        t = date.today()
        last = t.year if t.month >= 7 else t.year - 1
    return [f"{y % 100:02d}{(y + 1) % 100:02d}" for y in range(first, last + 1)]


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=300)  # wait for another scan/download instead of "database is locked"
    cols = ", ".join(f'"{c}" {"TEXT" if c in TEXT or c in ("season", "div", "date", "time", "home", "away") else "REAL"}'
                     for c in FIELDS)
    db.execute(f"CREATE TABLE IF NOT EXISTS fb ({cols}, PRIMARY KEY (div, date, home, away))")
    db.execute("CREATE INDEX IF NOT EXISTS fb_div ON fb (div, date)")
    return db


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _date(s: str) -> str | None:
    try:
        d, m, y = s.strip().split("/")
        y = int(y)
        y = y + 2000 if y < 100 else y
        return f"{y:04d}-{int(m):02d}-{int(d):02d}"
    except (ValueError, AttributeError):
        return None


def parse(text: str, season: str, div: str) -> list[tuple]:
    out = []
    for m in csv.DictReader(io.StringIO(text)):
        m = {(k or "").strip().lstrip("﻿"): v for k, v in m.items()}
        d = _date(m.get("Date", ""))
        h, a = (m.get("HomeTeam") or m.get("HT") or "").strip(), (m.get("AwayTeam") or m.get("AT") or "").strip()
        hg, ag = _num(m.get("FTHG") or m.get("HG")), _num(m.get("FTAG") or m.get("AG"))
        if not (d and h and a) or hg is None or ag is None:
            continue
        row = [season, div, d, (m.get("Time") or "").strip() or None, h, a, hg, ag]
        for c, names in COLS.items():
            v = next((m[n] for n in names if (m.get(n) or "").strip()), None)
            if c in TEXT:
                row.append(v.strip() if v else None)
            else:
                v = _num(v)
                # prices must be > 1; AH lines / stats can be anything
                row.append(None if v is not None and c not in COLS_RAW and v <= 1 else v)
        out.append(tuple(row))
    return out


COLS_RAW = {"hthg", "htag", "hs", "as_", "hst", "ast", "hc", "ac", "hf", "af", "hy", "ay", "hr", "ar",
            "ahl", "ahcl"}


def download(path: str, first: int = 2012, refresh: bool = False) -> str:
    import requests
    db = connect(path)
    s = requests.Session()
    sea = seasons(first)
    have = {(r[0], r[1]) for r in db.execute("SELECT DISTINCT season, div FROM fb")}
    n_new, lines = 0, []
    ph = ",".join("?" * len(FIELDS))
    for season in sea:
        got = []
        for div in LEAGUES:
            # finished seasons never change: skip them unless --refresh (the last 2 always refresh)
            if (season, div) in have and season not in sea[-2:] and not refresh:
                continue
            try:
                r = s.get(f"https://www.football-data.co.uk/mmz4281/{season}/{div}.csv", timeout=30)
                if r.status_code != 200:
                    continue
                rows = parse(r.content.decode("latin-1"), season, div)
            except Exception as e:  # noqa: BLE001
                log.warning("%s %s: %s", season, div, e)
                continue
            db.executemany(f"INSERT OR REPLACE INTO fb VALUES ({ph})", rows)
            db.commit()
            n_new += len(rows)
            got.append(f"{div}:{len(rows)}")
            time.sleep(0.3)
        if got:
            lines.append(f"20{season[:2]}/{season[2:]} " + " ".join(got))
    lines.append(f"\nstored/updated {n_new} matches; {db.execute('SELECT COUNT(*) FROM fb').fetchone()[0]} in total")
    lines.append(coverage(db))
    return "\n".join(lines)


def coverage(db) -> str:
    """How much of each column we actually have, by season - so we know what each test can use."""
    keys = ["hst", "referee", "pch", "pcu", "pu", "ahl", "pcahh", "bfech", "mxch"]
    out = ["\nCOVERAGE (% of matches with the column)", "season   n      " + " ".join(f"{k:>6}" for k in keys)]
    q = "SELECT season, COUNT(*), " + ", ".join(f'AVG("{k}" IS NOT NULL)' for k in keys) + \
        " FROM fb GROUP BY season ORDER BY season"
    for r in db.execute(q):
        out.append(f"{r[0]}  {r[1]:6d} " + " ".join(f"{100 * v:5.0f}%" for v in r[2:]))
    return "\n".join(out)


# ---------------------------------------------------------------- analysis

class Agg:
    __slots__ = ("n", "clv", "clv2", "pl", "pl2", "plo", "n1", "clv1", "n2", "clv2_")

    def __init__(self):
        self.n = self.n1 = self.n2 = 0
        self.clv = self.clv2 = self.pl = self.pl2 = self.plo = self.clv1 = self.clv2_ = 0.0

    def add(self, clv, pl_close, pl_open, late):
        self.n += 1
        self.clv += clv
        self.clv2 += clv * clv
        self.pl += pl_close
        self.pl2 += pl_close * pl_close
        self.plo += pl_open
        if late:
            self.n2 += 1
            self.clv2_ += clv
        else:
            self.n1 += 1
            self.clv1 += clv

    def line(self, label: str, w: int = 22) -> str:
        if not self.n:
            return f"{label:{w}} -"
        n = self.n
        m = self.clv / n
        se = math.sqrt(max(self.clv2 / n - m * m, 0) / n)
        r = self.pl / n
        rse = math.sqrt(max(self.pl2 / n - r * r, 0) / n)
        star = " ★" if n >= 100 and se > 0 and m > 2.5 * se else ""
        p1 = f"{self.clv1 / self.n1:+.1%}" if self.n1 >= 30 else "  -  "
        p2 = f"{self.clv2_ / self.n2:+.1%}" if self.n2 >= 30 else "  -  "
        return (f"{label:{w}} n{n:<6} CLV {m:+.1%}±{se:.1%} [{p1}|{p2}] "
                f"ROI cl {r:+.1%}±{rse:.1%} op {self.plo / n:+.1%}{star}")


HEAD = ("CLV = open Pinnacle price vs de-margined Pinnacle close. [12-19|19+] = CLV in each period.\n"
        "ROI cl/op = level stakes at close / open Pinnacle. ★ = CLV > 2.5 SE above 0.")


def _bet1x2(m, i):
    """(clv, pl_close, pl_open) backing outcome i (0 home, 1 draw, 2 away) or None if prices missing."""
    po = (m["ph"], m["pd"], m["pa"])[i]
    pc = (m["pch"], m["pcd"], m["pca"])
    if not po or not all(pc):
        return None
    fair = power(list(pc))
    res = 0 if m["fthg"] > m["ftag"] else 1 if m["fthg"] == m["ftag"] else 2
    won = res == i
    return po * fair[i] - 1, (pc[i] - 1 if won else -1.0), (po - 1 if won else -1.0)


def _betou(m, side):
    po, pu, pov = (m["pu"] if side == "u" else m["po"]), m["pcu"], m["pco"]
    if not (po and pu and pov):
        return None
    fair = power([pu, pov])
    f = fair[0] if side == "u" else fair[1]
    pc = pu if side == "u" else pov
    won = (m["fthg"] + m["ftag"] <= 2) == (side == "u")
    return po * f - 1, (pc - 1 if won else -1.0), (po - 1 if won else -1.0)


def _late(m):
    return m["season"] >= "1920"


LOAD = ["season", "div", "date", "home", "away", "fthg", "ftag", "hst", "ast", "hy", "ay", "hr", "ar",
        "referee", "ph", "pd", "pa", "pch", "pcd", "pca", "pu", "po", "pcu", "pco"]


def _matches(db, div):
    q = "SELECT " + ", ".join(f'"{c}"' for c in LOAD) + " FROM fb WHERE div = ? ORDER BY date, home"
    for r in db.execute(q, (div,)):
        yield dict(zip(LOAD, r))


def _band(x, edges, labels):
    for e, lab in zip(edges, labels):
        if x < e:
            return lab
    return labels[-1]


def analyse(path: str, sections: set[str] | None = None) -> str:
    db = connect(path)
    divs = [d for d in LEAGUES if db.execute("SELECT 1 FROM fb WHERE div=? LIMIT 1", (d,)).fetchone()]
    if not divs:
        return "No data - run fbdl first."
    want = sections or {"market", "luck", "promoted", "rest", "ref"}
    teams = defaultdict(set)  # (div, season) -> teams
    for d, s, h in db.execute("SELECT DISTINCT div, season, home FROM fb"):
        teams[(d, s)].add(h)

    A = defaultdict(Agg)  # (section, key) -> Agg
    league_rows = []
    ref_rows = defaultdict(lambda: defaultdict(list))  # div -> referee -> [(season, booking pts)]

    for div in divs:
        name = LEAGUES[div]
        tier = "top5" if div in TOP else "other"
        form = defaultdict(lambda: deque(maxlen=6))  # team -> recent (gf, ga, sotf, sota)
        last = {}  # team -> date of previous league game
        played = defaultdict(int)  # (season, team) -> games so far
        conv = [0.0, 0.0]  # running goals / SOT in this league
        moves, mk_open, mk_close = [], [], []
        mkt = defaultdict(Agg)
        season = None
        for m in _matches(db, div):
            if m["season"] != season:
                season = m["season"]
                form.clear()
            late = _late(m)
            h, a = m["home"], m["away"]
            dt = date.fromisoformat(m["date"])

            # --- market: systematic open->close drift by outcome, and fav / longshot at the close
            if "market" in want:
                for i, lab in enumerate(("home", "draw", "away")):
                    b = _bet1x2(m, i)
                    if b:
                        mkt[lab].add(*b, late)
                for side, lab in (("u", "under"), ("o", "over")):
                    b = _betou(m, side)
                    if b:
                        mkt[lab].add(*b, late)
                if m["ph"] and m["pch"]:
                    moves.append(abs(math.log(m["pch"] / m["ph"])))
                if all(m[k] for k in ("ph", "pd", "pa", "pch", "pcd", "pca")):
                    mk_open.append(1 / m["ph"] + 1 / m["pd"] + 1 / m["pa"] - 1)
                    mk_close.append(1 / m["pch"] + 1 / m["pcd"] + 1 / m["pca"] - 1)
                    pc = (m["pch"], m["pcd"], m["pca"])
                    fav = min((0, 2), key=lambda i: pc[i])
                    b = _bet1x2(m, fav)
                    A[("market", f"{tier} favourite")].add(*b, late)
                    b = _bet1x2(m, 2 - fav)
                    A[("market", f"{tier} outsider")].add(*b, late)

            # --- luck: goal difference vs shots-on-target difference, last 6 league games this season
            if "luck" in want and m["hst"] is not None and conv[1] > 500:
                c = conv[0] / conv[1]
                fh, fa = form[h], form[a]
                if len(fh) >= 4 and len(fa) >= 4:
                    lh = sum(g - x - c * (s - t) for g, x, s, t in fh) / len(fh)
                    la = sum(g - x - c * (s - t) for g, x, s, t in fa) / len(fa)
                    d = lh - la  # >0: home has been luckier -> back away (the unlucky side)
                    i = 2 if d > 0 else 0
                    band = _band(abs(d), [0.25, 0.5, 0.75, 1.0], ["<0.25", "0.25-0.5", "0.5-0.75", "0.75-1", "1+"])
                    b = _bet1x2(m, i)
                    if b:
                        A[("luck", f"unlucky side, gap {band}")].add(*b, late)
                        if abs(d) >= 0.5:
                            A[("luck", f"gap 0.5+ {tier}")].add(*b, late)
                            A[("luck", f"gap 0.5+ unlucky {'home' if i == 0 else 'away'}")].add(*b, late)
                    # goals vs SOT in both teams' games -> overs/unders
                    tot = (sum(g + x - c * (s + t) for g, x, s, t in fh) / len(fh)
                           + sum(g + x - c * (s + t) for g, x, s, t in fa) / len(fa)) / 2
                    side = "o" if tot < 0 else "u"
                    bo = _betou(m, side)
                    if bo:
                        band = _band(abs(tot), [0.25, 0.5, 0.75], ["<0.25", "0.25-0.5", "0.5-0.75", "0.75+"])
                        A[("luck", f"{'over (games were unlucky)' if side == 'o' else 'under (games were lucky)'} {band}")].add(*bo, late)

            # --- promoted / relegated teams by how many league games they've played
            if "promoted" in want:
                prev = f"{int(season[:2]) - 1:02d}{int(season[2:]) - 1:02d}"
                for i, t, o in ((0, h, a), (2, a, h)):
                    up = div in BELOW and t in teams.get((BELOW[div], prev), ())
                    down = div in ABOVE and t in teams.get((ABOVE[div], prev), ())
                    if not (up or down):
                        continue
                    g = played[(season, t)] + 1
                    band = _band(g, [6, 11, 20], ["games 1-5", "games 6-10", "games 11-19", "games 20+"])
                    kind = "promoted" if up else "relegated"
                    for lab, j in ((f"back {kind}", i), (f"oppose {kind}", 2 - i)):
                        b = _bet1x2(m, j)
                        if b:
                            A[("promoted", f"{lab} {band}")].add(*b, late)

            # --- rest days (league games only; cups/Europe missing, so top teams' rest is overstated)
            if "rest" in want and h in last and a in last:
                rh, ra = (dt - last[h]).days, (dt - last[a]).days
                if rh <= 14 and ra <= 14 and rh != ra:
                    i = 0 if rh > ra else 2
                    gap = abs(rh - ra)
                    short = min(rh, ra)
                    band = _band(gap, [2, 3, 5], ["1 day", "2 days", "3-4 days", "5+ days"])
                    b = _bet1x2(m, i)
                    if b:
                        A[("rest", f"more rested by {band}")].add(*b, late)
                        if short <= 3 and gap >= 3:
                            A[("rest", f"opp on <=3 days, gap 3+ {tier}")].add(*b, late)

            # --- referee booking points (10 a yellow, 25 a red)
            if "ref" in want and m["referee"] and m["hy"] is not None:
                pts = 10 * (m["hy"] + m["ay"]) + 25 * ((m["hr"] or 0) + (m["ar"] or 0))
                ref_rows[div][m["referee"]].append((season, pts))

            # update state after the match
            if m["hst"] is not None and m["ast"] is not None:
                form[h].append((m["fthg"], m["ftag"], m["hst"], m["ast"]))
                form[a].append((m["ftag"], m["fthg"], m["ast"], m["hst"]))
                conv[0] += m["fthg"] + m["ftag"]
                conv[1] += m["hst"] + m["ast"]
            last[h] = last[a] = dt
            played[(season, h)] += 1
            played[(season, a)] += 1

        if "market" in want and mkt:
            mv = sorted(moves)
            league_rows.append((name, len(moves), (sum(mv) / len(mv)) if mv else 0,
                                (sum(mk_open) / len(mk_open)) if mk_open else 0,
                                (sum(mk_close) / len(mk_close)) if mk_close else 0, mkt))

    out = ["FOOTBALL EDGE SCAN · " + ", ".join(sorted(want)), HEAD]
    if "market" in want:
        out += ["", "== MARKET: how far Pinnacle moves open->close (bigger = softer opening line) =="]
        for name, n, mv, mo, mc, mkt in sorted(league_rows, key=lambda r: -r[2]):
            out.append(f"{name:15} n{n:<5} avg move {mv:.1%} · margin open {mo:.1%} close {mc:.1%}")
        out += ["", "== Back every X at the OPENING Pinnacle price, by league (any ★ = a drift to exploit) =="]
        for name, n, mv, mo, mc, mkt in league_rows:
            out.append(name)
            for lab in ("home", "draw", "away", "under", "over"):
                if mkt[lab].n:
                    out.append("  " + mkt[lab].line(lab, 8))
        out += ["", "Favourite / outsider (by close):"]
        out += ["  " + A[k].line(k[1]) for k in sorted(k for k in A if k[0] == "market")]
    for sec, title in (("luck", "LUCK: goal diff vs SOT diff, last 6 games (back the unlucky side)"),
                       ("promoted", "PROMOTED / RELEGATED teams by games played"),
                       ("rest", "REST DAYS (league games only): back the more-rested team")):
        if sec in want:
            out += ["", f"== {title} =="] + ["  " + A[k].line(k[1], 34) for k in sorted((k for k in A if k[0] == sec), key=_order)]
    if "ref" in want:
        out += ["", "== REFEREES: do booking points per game carry over to next season? =="]
        out += _refs(ref_rows)
    out += ["", "Note: many angles tested at once - a lone ★ can be luck. Trust ones that show in both periods."]
    return "\n".join(out)


_BANDS = ["<0.25", "0.25-0.5", "0.5-0.75", "0.75-1", "0.75+", "1+", "games 1-5", "games 6-10", "games 11-19",
          "games 20+", "1 day", "2 days", "3-4 days", "5+ days"]


def _order(k):
    lab = k[1]
    for i, b in enumerate(_BANDS):
        if lab.endswith(b):
            return (lab[: -len(b)], i)
    return (lab, -1)


def _refs(ref_rows) -> list[str]:
    out = []
    for div, refs in ref_rows.items():
        pairs = []
        for games in refs.values():
            by = defaultdict(list)
            for s, p in games:
                by[s].append(p)
            ss = sorted(by)
            for s0, s1 in zip(ss, ss[1:]):
                if len(by[s0]) >= 10 and len(by[s1]) >= 10:
                    pairs.append((sum(by[s0]) / len(by[s0]), sum(by[s1]) / len(by[s1])))
        if len(pairs) < 15:
            continue
        xs, ys = zip(*pairs)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        cov = sum((x - mx) * (y - my) for x, y in pairs)
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        r = cov / math.sqrt(vx * vy) if vx and vy else 0
        srt = sorted(pairs)
        q = max(len(srt) // 4, 1)
        lo = sum(y for _, y in srt[:q]) / q
        hi = sum(y for _, y in srt[-q:]) / q
        out.append(f"  {LEAGUES[div]:15} ref-seasons {len(pairs):3d} · r={r:+.2f} · next season: "
                   f"strictest quarter {hi:.0f} pts vs softest {lo:.0f} (league avg {my:.0f})")
    return out or ["  (no referee data)"]
