"""Mastercaller (free) match results with 3-dart averages -> darts.sqlite (table mc_match).

One page per day: https://mastercaller.com/matchcenter/YYYY/MM/DD lists every tournament played that day with,
per match: round, start time, both players (player link slug = a stable id), each player's 3-dart average and the
score (legs or sets; the winner's box is green). robots.txt: none (404). Polite: one page every PAUSE seconds,
plain User-Agent, resumable (days already fetched are skipped; today and the last 3 days are refetched because
results fill in).

Layout this parser relies on (seen 2026-12-12):
  <h3 ...> International Darts Open 2019 </h3>          tournament
  <div class="md:pr-3 text-lg font-semibold bg-[#181818]"> Last 32 </div>     round
  <svg ...>...</svg> 13:00 </span>                         start time
  <a href=".../players/nathan-aspinall"><img><span ...>Nathan Aspinall</span></a> <div class="text-base">99.26</div>
  <div class="grid flex-shrink-0 ... w-7 h-7 ... bg-green-500 rounded-md"> 6 </div>          score box
If the site changes, `dartsmcdl --day=2019-09-14` shows what is parsed (expect Aspinall 99.26 6-3 Pipe 96.79).

Pass 2 (`dartsmcdl --events`): day pages show only part of some tournaments (a Players Championship: just the
final), so each tournament's 'See All Results' page is fetched too - same match layout, with date headers
<div class="md:pr-3 text-base font-semibold bg-[#181818]"> Mon 12 Feb </div> (no year: taken from the start)."""
from __future__ import annotations

import html as _html
import logging
import re
import time
from datetime import date, timedelta

from .darts import UA

log = logging.getLogger(__name__)
BASE = "https://mastercaller.com/matchcenter/"
PAUSE = 3.0
REFETCH_DAYS = 3

_TOKEN = re.compile(
    r'<h3[^>]*>\s*(?P<tour>[^<]+?)\s*</h3>'
    r'|text-lg font-semibold bg-\[#181818\]">\s*(?P<round>[^<]+?)\s*<'
    r'|text-base font-semibold bg-\[#181818\]">\s*(?P<date>[A-Z][a-z]{2} \d{1,2} [A-Z][a-z]{2})\s*<'
    r'|</svg>\s*(?P<time>\d\d:\d\d)\s*</span>'
    r'|href="https://mastercaller\.com/players/(?P<slug>[^"/]+)"[^>]*>\s*<span[^>]*>(?P<name>[^<]+)</span>\s*</a>'
    r'(?:\s*<div class="text-base">\s*(?P<avg>[\d.]+)?\s*</div>)?'
    r'|class="(?P<boxcls>grid flex-shrink-0[^"]*w-7 h-7[^"]*)">\s*(?P<score>\d+)\s*</div>',
    re.S)


def ensure(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS mc_match (day TEXT, tournament TEXT, round TEXT, time TEXT,
                  p1 TEXT, p1_name TEXT, p1_avg REAL, p1_score INTEGER,
                  p2 TEXT, p2_name TEXT, p2_avg REAL, p2_score INTEGER, winner INTEGER,
                  PRIMARY KEY (day, tournament, round, p1, p2))""")
    db.execute("CREATE INDEX IF NOT EXISTS mc_p1 ON mc_match (p1, day)")
    db.execute("CREATE INDEX IF NOT EXISTS mc_p2 ON mc_match (p2, day)")
    db.execute("CREATE TABLE IF NOT EXISTS mc_days (day TEXT PRIMARY KEY, matches INTEGER, fetched TEXT)")
    # every tournament's full results page (day pages only show part of a Players Championship: the final)
    db.execute("""CREATE TABLE IF NOT EXISTS mc_events (url TEXT PRIMARY KEY, tournament TEXT, first_day TEXT,
                  last_day TEXT, fetched TEXT, matches INTEGER)""")
    db.commit()


def _date_of(label: str, first_day: str) -> str:
    """'Mon 12 Feb' on a results page -> ISO date: the year that puts it closest to the day we first saw the
    tournament (handles Dec -> Jan both ways: the 2019 Worlds started 13 Dec 2018 but we first saw it 1 Jan 2019)."""
    from datetime import datetime
    start = date.fromisoformat(first_day)
    dm = label.split(" ", 1)[1]
    cands = []
    for y in (start.year - 1, start.year, start.year + 1):
        try:
            cands.append(datetime.strptime(f"{dm} {y}", "%d %b %Y").date())
        except ValueError:  # 29 Feb in a non-leap year
            continue
    return min(cands, key=lambda d: abs((d - start).days)).isoformat()


def parse(page: str, day: str, tournament: str | None = None) -> list[dict]:
    """Every match on one matchcenter day page (players without a score yet are kept with score None).
    tournament= : a tournament results page - every match belongs to it, and 'Mon 12 Feb' headers give the day
    (day= is then the tournament's first day, used for the year)."""
    first_day = day
    page = re.sub(r"<svg\b(?:(?!</svg>).)*", "<svg>", page, flags=re.S)  # keep '</svg>' for the time token
    page = re.sub(r"<img\b[^>]*>", "", page)
    out, tour, rnd, tm = [], tournament, None, None
    players, scores = [], []

    def flush():
        nonlocal players, scores
        if len(players) == 2:
            (s1, n1, a1), (s2, n2, a2) = players
            sc = scores[:2] + [(None, None)] * (2 - len(scores[:2]))
            (v1, c1), (v2, c2) = sc
            if "bg-green" in (c1 or "") and "bg-green" not in (c2 or ""):
                win = 1
            elif "bg-green" in (c2 or "") and "bg-green" not in (c1 or ""):
                win = 2
            elif v1 is not None and v2 is not None and v1 != v2:
                win = 1 if v1 > v2 else 2
            else:
                win = 0  # not played yet / draw
            out.append({"day": day, "tournament": tour, "round": rnd, "time": tm,
                        "p1": s1, "p1_name": n1, "p1_avg": a1, "p1_score": v1,
                        "p2": s2, "p2_name": n2, "p2_avg": a2, "p2_score": v2, "winner": win})
        players, scores = [], []

    for m in _TOKEN.finditer(page):
        if m.group("tour"):
            if tournament:
                continue
            flush()
            tour, rnd = _html.unescape(m.group("tour")).strip(), None
        elif m.group("date"):
            if tournament:
                flush()
                try:
                    day = _date_of(m.group("date"), first_day)
                except ValueError:
                    pass
        elif m.group("round"):
            flush()
            rnd = _html.unescape(m.group("round")).strip()
        elif m.group("time"):
            if len(players) == 2:
                flush()
            if not players:
                tm = m.group("time")
        elif m.group("slug"):
            if len(players) == 2:
                flush()
            avg = m.group("avg")
            players.append((m.group("slug"), _html.unescape(m.group("name")).strip(),
                            float(avg) if avg and 20 < float(avg) < 130 else None))
        elif m.group("score") is not None:
            scores.append((int(m.group("score")), m.group("boxcls")))
    flush()
    return out


_LINK = re.compile(r'<h3[^>]*>\s*(?P<tour>[^<]+?)\s*</h3>'
                   r'|href="(?P<url>https://mastercaller\.com/tournaments/[^"]+/results)"', re.S)


def result_links(page: str) -> list[tuple[str, str]]:
    """(tournament, its 'See All Results' url) for every tournament on a day page."""
    out, tour = [], None
    for m in _LINK.finditer(page):
        if m.group("tour"):
            tour = _html.unescape(m.group("tour")).strip()
        elif tour and (not out or out[-1][1] != m.group("url")):
            out.append((tour, m.group("url")))
    return out


def save_links(db, links, day: str) -> None:
    for tour, url in links:
        db.execute("""INSERT INTO mc_events (url, tournament, first_day, last_day) VALUES (?, ?, ?, ?)
                      ON CONFLICT(url) DO UPDATE SET first_day = MIN(first_day, excluded.first_day),
                      last_day = MAX(last_day, excluded.last_day)""", (url, tour, day, day))


def _get(url):
    import requests

    return requests.get(url, headers=UA, timeout=30)


def fetch_day(d: date, get=None, with_links: bool = False):
    r = (get or _get)(f"{BASE}{d.year}/{d.month:02d}/{d.day:02d}")
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    rows = parse(r.text, d.isoformat())
    return (rows, result_links(r.text)) if with_links else rows


def save(db, rows) -> None:
    cols = ("day", "tournament", "round", "time", "p1", "p1_name", "p1_avg", "p1_score",
            "p2", "p2_name", "p2_avg", "p2_score", "winner")
    db.executemany(f"INSERT OR REPLACE INTO mc_match VALUES ({','.join('?' * len(cols))})",
                   [tuple(r[c] or ("" if c in ("tournament", "round") else None) for c in cols) for r in rows])


def download_events(db, get=None, pause: float | None = None, log_every: int = 100) -> tuple[int, int, list]:
    """Pass 2: every tournament's full results page (all rounds, e.g. a Players Championship's last 128).
    Resumable: pages fetched are skipped, except tournaments that finished in the last few days."""
    ensure(db)
    pause = PAUSE if pause is None else pause
    fresh = (date.today() - timedelta(days=REFETCH_DAYS)).isoformat()
    todo = db.execute("SELECT url, tournament, first_day FROM mc_events WHERE fetched IS NULL OR last_day >= ? "
                      "ORDER BY first_day", (fresh,)).fetchall()
    pages = n = streak = 0
    errors = []
    t0 = time.time()
    for url, tour, first in todo:
        try:
            r = (get or _get)(url)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            rows = parse(r.text, first, tournament=tour)
            save(db, rows)
            db.execute("UPDATE mc_events SET fetched = datetime('now'), matches = ? WHERE url = ?", (len(rows), url))
            db.commit()
            n += len(rows)
            streak = 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"{url[40:]}: {str(e)[:100]}")
            streak += 1
        pages += 1
        if streak >= 20:
            errors.append("stopped: 20 errors in a row")
            break
        if pages % log_every == 0:
            log.info("dartsmc events: %d/%d pages, %d matches, %.0f min", pages, len(todo), n, (time.time() - t0) / 60)
        time.sleep(pause)
    return pages, n, errors


def download(db, start: date, end: date, get=None, pause: float | None = None) -> tuple[int, int, list]:
    """Day by day, resumable. Returns (days fetched, matches saved, errors)."""
    ensure(db)
    pause = PAUSE if pause is None else pause
    have = {d for (d,) in db.execute("SELECT day FROM mc_days")}
    fresh = (date.today() - timedelta(days=REFETCH_DAYS)).isoformat()
    days = n = streak = 0
    errors = []
    d = start
    t0 = time.time()
    while d <= end:
        iso = d.isoformat()
        if iso in have and iso < fresh:
            d += timedelta(days=1)
            continue
        try:
            rows, links = fetch_day(d, get, with_links=True)
            save(db, rows)
            save_links(db, links, iso)
            db.execute("INSERT OR REPLACE INTO mc_days VALUES (?, ?, datetime('now'))", (iso, len(rows)))
            db.commit()
            n += len(rows)
            streak = 0
        except Exception as e:  # noqa: BLE001
            errors.append(f"{iso}: {str(e)[:120]}")
            streak += 1
        days += 1
        if streak >= 20:  # site down / blocking us: stop rather than hammer it
            errors.append("stopped: 20 errors in a row")
            break
        if d.day == 1:
            log.info("dartsmc %s: %d days, %d matches, %.0f min", iso, days, n, (time.time() - t0) / 60)
        time.sleep(pause)
        d += timedelta(days=1)
    return days, n, errors


def summary(db) -> str:
    ensure(db)
    out = ["MASTERCALLER MATCHES (darts.sqlite mc_match)"]
    rows = db.execute("""SELECT substr(day,1,4), COUNT(*), SUM(p1_avg IS NOT NULL AND p2_avg IS NOT NULL),
                         SUM(winner > 0) FROM mc_match GROUP BY 1 ORDER BY 1""").fetchall()
    out.append("  per year: matches (with both averages, with a winner): "
               + " ".join(f"{y}:{n}({a},{w})" for y, n, a, w in rows))
    top = db.execute("""SELECT tournament, COUNT(*) FROM mc_match GROUP BY
                        rtrim(tournament, '0123456789 ') ORDER BY 2 DESC LIMIT 12""").fetchall()
    out.append("  biggest tournaments: " + ", ".join(f"{t[:30]}:{c}" for t, c in top))
    ev = db.execute("SELECT COUNT(*), SUM(fetched IS NOT NULL) FROM mc_events").fetchone()
    out.append(f"  tournaments with a results page: {ev[0]} (fetched {ev[1] or 0})")
    days = db.execute("SELECT COUNT(*), SUM(matches > 0) FROM mc_days").fetchone()
    out.append(f"  days fetched {days[0]}, with matches {days[1] or 0}")
    return "\n".join(out)
