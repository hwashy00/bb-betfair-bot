"""Harry 24 Dec: 'do challenger only' - our own price v Betfair 2 hours before the start, men's CHALLENGER matches.

On the main tour (tennissp.py) Betfair was already right 2 hours out. Fewer people look at Challengers, so it may be slower there.

Results: Sackmann's qualifying + Challenger files (table tch, fetched the first time), with the main-tour ones (ts) so a player's rating
carries over. Betfair: tbf already holds every singles match; matched on both names, a few days either side of the week, same winner.

What goes in (player 1 minus player 2, all from matches on earlier days): as tennissp.py, plus world ranking. A match with no Betfair
market has no exact date, so it only counts once its tournament is over. Learnt on Challengers up to 2022 (on where Betfair finished),
tried on 2023-25, 2026 locked (BB_FINAL=1 opens it once).

JUDGED, written down before running: 10%+ bigger than ours at 2 hours, 20/1 or shorter; 100+ bets on each half of the tournaments; worth
over 0 against the price at the start, after 2% commission, by more than the give or take on both halves. AND, because quiet markets can
show an old trade nobody could still get, the busier half of the markets has to come out over 0 on both halves too."""
from __future__ import annotations

import math
import re
from array import array
from collections import Counter, defaultdict, deque
from datetime import date, timedelta
from itertools import groupby

import numpy as np

from . import steam, tennissp
from .tennis import HF, HF_DATASET, TS_COLS, _hf_files, connect, sk_keys, stats_rows
from .tennismodel import _k, _logit
from .tennissp import _pair

FEATS = ("Elo", "Elo on the surface", "how the market has rated them", "how the market has rated them on the surface", "results against the odds lately",
         "points won, last year", "matches in the last 14 days", "days since last match", "head to head", "world ranking")
FIRST, SPAN = 2014, 16      # a fortnight's slam is the longest any event runs
WHAT = "men's CHALLENGER singles"


def fetch(db, get=None) -> str:
    """Sackmann's qualifying + Challenger files into tch (same columns as ts). Kept apart so no other test changes."""
    db.execute("CREATE TABLE IF NOT EXISTS tch AS SELECT * FROM ts WHERE 0")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS tch_one ON tch (tour, tdate, tourney, winner, loser, round)")
    if db.execute("SELECT 1 FROM tch LIMIT 1").fetchone():
        return ""
    if get is None:
        import requests
        s = requests.Session()
        s.headers["User-Agent"] = "bbbot-research/1.0"
        files = [p for p in _hf_files(s) if (m := re.search(r"atp_matches_qual_chall_(\d{4})\.csv$", p)) and int(m.group(1)) >= FIRST]

        def one(p):
            r = s.get(f"{HF}/datasets/{HF_DATASET}/resolve/main/{p}", timeout=90)
            r.raise_for_status()
            return r.text
        get = {p: (lambda p=p: one(p)) for p in files}
    every: list = []            # all of it or none of it: a half-finished download must not look finished
    for p, g in sorted(get.items()):
        every += stats_rows(g(), "ATP")
    db.executemany(f"INSERT OR REPLACE INTO tch ({TS_COLS}) VALUES (" + ",".join("?" * 35) + ")", every)
    db.commit()
    return f"fetched {len(every)} qualifying and Challenger matches from {len(get)} files"


def _markets(db, men: set, met: set, before: str = "9999") -> dict:
    """Betfair markets by both names, only for pairs who met in the men's files (it holds every singles match there is; small server)."""
    idx = defaultdict(list)
    for r in db.execute("SELECT market_id, day, p1, p2, winner, e1, e2, pre1, pre2, ticks FROM tbf WHERE winner IN (0, 1) AND day < ?", (before,)):
        w, lo = (sk_keys(x) & men for x in ((r[2], r[3]) if r[4] == 0 else (r[3], r[2])))
        if not w or not lo:
            continue
        px = (r[5], r[6], r[7], r[8]) if r[4] == 0 else (r[6], r[5], r[8], r[7])
        row = (r[1], r[0], *px, r[9])
        for a in w:
            for b in lo:
                if hash((a, b)) in met:
                    idx[(a, b)].append(row)
    return idx


def matches(db, before: str = "9999", more: tuple = ()) -> list[dict]:
    """Every men's match, oldest first, with its Betfair market if there is one. before: nothing from that day on is even read (a locked year).
    more: extra number columns of the results files to bring along (m["more"], NaN where missing)."""
    used, out = set(), []
    q = "SELECT tdate, tourney, surface, level, round, winner, loser, w_svpt, w_1won, w_2won, l_svpt, l_1won, l_2won, w_rank, l_rank, '{0}'" + "".join(f", {c}" for c in more) + " FROM {0} WHERE tour='ATP' AND tdate >= ? AND tdate < ?"
    seen = set()
    rows = sorted(db.execute(f"{q.format('ts')} UNION ALL {q.format('tch')}", (f"{FIRST}-01-01", before) * 2), key=lambda r: (r[0], str(r[1]), str(r[4]), r[5], r[6]))
    idx = _markets(db, {k for nm in {x for r in rows for x in (r[5], r[6])} for k in sk_keys(nm)},
                   {hash((a, b)) for r in rows for a in sk_keys(r[5]) for b in sk_keys(r[6])}, before)
    rows.reverse()
    while rows:                 # used up as it goes, to keep the memory down
        r = rows.pop()
        k = (r[0], r[5], r[6], r[4])
        if k in seen:
            continue
        seen.add(k)
        t0 = date.fromisoformat(r[0])
        lo, hi = (t0 - timedelta(days=4)).isoformat(), (t0 + timedelta(days=SPAN)).isoformat()
        got = sorted({m for a in sk_keys(r[5]) for b in sk_keys(r[6]) for m in idx.get((a, b), ()) if lo <= m[0] <= hi and m[1] not in used})
        mk = got[0] if got else None
        if mk:
            used.add(mk[1])
        sv = [r[7], r[8], r[9], r[10], r[11], r[12]]
        share = None
        if all(v is not None for v in sv) and sv[0] and sv[3]:
            share = (sv[1] + sv[2] + sv[3] - sv[4] - sv[5]) / (sv[0] + sv[3])
        out.append(dict(day=mk[0] if mk else hi, tourney=r[1], surface=(r[2] or "").strip(), chall=str(r[3]).strip().upper() == "C", level=str(r[3]),
                        qual=str(r[4]).upper().startswith("Q") and str(r[4]).upper() != "QF", w=_who(r[5]), l=_who(r[6]),
                        share=share, wr=r[13], lr=r[14], mk=mk))
        if more:
            out[-1]["more"] = array("d", [math.nan if v is None else v for v in r[16:]])
    out.sort(key=lambda m: m["day"])
    return out


def _who(name: str) -> str:
    return re.sub(r"[^a-z ]", "", str(name).lower().replace("-", " ")).strip()


def build(ms: list[dict], ask: dict | None = None) -> dict:
    """Form figures for every Challenger match with Betfair prices. A day's matches are all read before any is learnt from.
    ask: {day: [(id, player 1, player 2, surface), ...]} - matches to work out figures for as well (r["asked"] = {id: figures})."""
    elo, mkt, n, nm = defaultdict(float), defaultdict(float), defaultdict(int), defaultdict(int)
    form, pts, days, h2h = defaultdict(lambda: deque(maxlen=8)), defaultdict(deque), defaultdict(lambda: deque(maxlen=30)), defaultdict(int)
    out: dict = {k: [] for k in ("X", "early", "pre", "won", "year", "tour", "event", "ticks", "id", "qualifying", "main draw")}
    seen_rank: dict = {}
    asked: dict = {}
    waiting = sorted(ask or {}, reverse=True)

    def figures(a, b, s, rank, d):
        def gap(book, key):
            return book[(a, key)] - book[(b, key)]

        def own(f):
            return f(a) - f(b)

        def share(p):
            while pts[p] and (d - pts[p][0][0]).days > 365:
                pts[p].popleft()
            return sum(x[1] - 0.5 for x in pts[p]) / (len(pts[p]) + 5)
        return [gap(elo, "") / 174, gap(elo, s) / 174, gap(mkt, ""), gap(mkt, s), own(lambda p: sum(form[p]) / (len(form[p]) + 3)), own(share) * 10,
                own(lambda p: sum(0 < (d - z).days <= 14 for z in days[p])), own(lambda p: min((d - days[p][-1]).days, 60) if days[p] else 60) / 10,
                (h2h[(a, b)] - h2h[(b, a)]) / (h2h[(a, b)] + h2h[(b, a)] + 2), -own(lambda p: math.log(min(rank.get(p) or 1500, 1500)))]

    def answer(upto):
        while waiting and (upto is None or waiting[-1] <= upto):
            q = waiting.pop()
            for i, a, b, s in ask[q]:
                if a != b and min(n[(a, "")], n[(b, "")]) >= 10:
                    asked[i] = figures(a, b, s, seen_rank, date.fromisoformat(q))
    for day, g in groupby(ms, key=lambda m: m["day"]):
        answer(day)
        g, d = list(g), date.fromisoformat(day)
        for m in g:
            m["pre"] = _pair(m["mk"][4], m["mk"][5]) if m["mk"] else None
            early = _pair(m["mk"][2], m["mk"][3]) if m["mk"] else None
            a, b = sorted((m["w"], m["l"]))
            if not m["chall"] or early is None or m["pre"] is None or a == b or min(n[(a, "")], n[(b, "")]) < 10:
                continue
            y = a == m["w"]
            x = figures(a, b, m["surface"], {m["w"]: m["wr"], m["l"]: m["lr"]}, d)
            for k, v in zip(out, (x, early if y else 1 - early, m["pre"] if y else 1 - m["pre"], y, int(day[:4]), "Challenger", re.sub(r"[^a-z]", "", str(m["tourney"]).lower()),
                                  m["mk"][6] or 0, m["mk"][1], m["qual"], not m["qual"])):
                out[k].append(v)
        for m in g:
            w, lo, s = m["w"], m["l"], m["surface"]
            for key in ("", s) if s else ("",):
                e = 1 / (1 + 10 ** ((elo[(lo, key)] - elo[(w, key)]) / 400))
                for p, sg in ((w, 1), (lo, -1)):
                    n[(p, key)] += 1
                    elo[(p, key)] += sg * _k(n[(p, key)]) * (1 - e)
                if m["pre"] is not None:
                    miss = _logit(m["pre"]) - (mkt[(w, key)] - mkt[(lo, key)])
                    for p, sg in ((w, 1), (lo, -1)):
                        nm[(p, key)] += 1
                        mkt[(p, key)] += sg * miss * max(0.12, 1 / (nm[(p, key)] + 1)) / 1.5
            if m["pre"] is not None:
                form[w].append(1 - m["pre"])
                form[lo].append(m["pre"] - 1)
            for p, v in ((w, m["share"]), (lo, None if m["share"] is None else 1 - m["share"])):
                if m["mk"]:
                    days[p].append(d)
                if v is not None:
                    pts[p].append((d, v))
            h2h[(w, lo)] += 1
            for p, v in ((w, m["wr"]), (lo, m["lr"])):
                if v:
                    seen_rank[p] = v
    answer(None)
    r = {k: np.array(v, object if k in ("tour", "event", "id") else float) for k, v in out.items()}
    r["X"] = r["X"].reshape(-1, len(FEATS))
    if ask is not None:
        r["asked"] = asked
    return r


def run(base, get=None) -> str:
    path = tennissp.best_file(base)
    db = connect(path)
    said = fetch(db, get)
    if said:
        print("  " + said, flush=True)
    print("  matching results to Betfair", flush=True)
    ms = matches(db)
    ch = [m for m in ms if m["chall"]]
    if not ch:
        return f"No Challenger matches found. Levels in the files: {dict(Counter(m['level'] for m in ms).most_common(12))}"
    tot, hit = Counter(m["day"][:4] for m in ch), Counter(m["day"][:4] for m in ch if m["mk"])
    cover = "  Challenger matches found on Betfair: " + " · ".join(f"{y} {hit[y]}/{tot[y]}" for y in sorted(tot) if y >= "2016" and (y < "2026" or steam.FINAL))
    print("  learning", flush=True)
    d = build(ms)
    p, top = tennissp.price(d, FEATS)
    if not steam.FINAL:
        keep = d["year"] < 2026
        d, p = {k: v[keep] for k, v in d.items()}, p[keep]
    txt = tennissp.report(d, p, top, (2026,) if steam.FINAL else (2023, 2024, 2025), WHAT, ("main draw", "qualifying"), True)
    if steam.FINAL and not txt.startswith("Only"):
        from .ownsp import opened
        txt = opened(path, "--challenger") + "\n" + txt
    return cover + "\n" + txt
