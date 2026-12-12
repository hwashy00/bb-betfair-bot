"""Darts - step 0: probes. Nothing is stored, nothing is bet.

dartsprobe answers "what data can we actually get from THIS server" before any downloader is written:
  1. Betfair historic BASIC (free): is Darts on the account, which sport name the historic API uses for it,
     which market types / how many files per month (recent month + a 2019 month), and any other collection
     lists the API returns (competitions/events) so we can see which tournaments are covered.
  2. Results/stats websites (DartsDatabase, Darts Orakel, Mastercaller): reachable from the server or not, page
     size, title, whether tables carry averages / 180s / checkout % / legs, the first table rows and the most
     common link patterns - enough to write a polite scraper against the real page structure.
Polite: one request every 2 s, a plain User-Agent, a handful of pages only.

RULE: all darts data lives in its OWN file, darts.sqlite next to history.sqlite (/opt/bbbot/darts.sqlite) - never in
history.sqlite - so darts downloads can run any time without locking the racing jobs. Always open it via connect()."""
from __future__ import annotations

import bz2
import html
import json
import os
import re
import tempfile
import sqlite3
import time
from collections import Counter
from datetime import date, timedelta

DB_FILE = "darts.sqlite"


def db_path(cfg) -> str:
    """darts.sqlite in the same folder as history.sqlite (cfg.db_path) - a separate file, never history.sqlite."""
    from pathlib import Path
    return str(Path(cfg.db_path).resolve().parent / DB_FILE)


def connect(path: str) -> sqlite3.Connection:
    """Open darts.sqlite (WAL, so the model can read while a download writes). Refuses the racing database."""
    from pathlib import Path
    if Path(path).name != DB_FILE:
        raise ValueError(f"darts data must go in {DB_FILE}, not {Path(path).name}")
    db = sqlite3.connect(path, timeout=300)
    db.execute("PRAGMA journal_mode=WAL")
    db.commit()
    return db


DB_NAME = "darts.sqlite"


def db_file(cfg) -> str:
    """/opt/bbbot/darts.sqlite (the folder history.sqlite is in) - darts never writes to history.sqlite."""
    from pathlib import Path

    return str(Path(cfg.db_path).resolve().parent / DB_NAME)


def connect(path: str) -> sqlite3.Connection:
    """Open the darts database. Refuses any file not called darts.sqlite (or a test/copy of it)."""
    from pathlib import Path

    name = Path(path).name
    if path != ":memory:" and not name.startswith("darts"):
        raise ValueError(f"darts data must go in {DB_NAME}, not {name}")
    db = sqlite3.connect(path, timeout=300)
    db.execute("PRAGMA journal_mode=WAL")
    return db


SPORT_NAMES = ("Darts", "Other Sports")
UA = {"User-Agent": "Mozilla/5.0 (bbbot-darts research; low volume)"}
WEB_PAGES = (
    ("DartsDatabase home", "https://www.dartsdatabase.co.uk/"),
    ("DartsDatabase PDC events list", "https://www.dartsdatabase.co.uk/events-pdc.php"),
    ("DartsDatabase event (PC Finals 2026)",
     "https://www.dartsdatabase.co.uk/display-event.php?eid=25861&tna=Players+Championship+Finals&eda=2026"),
    ("Darts Orakel player stats", "https://dartsorakel.com/playerstats"),
    ("Darts Orakel events", "https://dartsorakel.com/events"),
    ("Mastercaller home", "https://mastercaller.com/"),
)
KEYWORDS = ("average", "avg", "180", "checkout", "legs", "throw", "darts thrown")


# ---------------------------------------------------------------- Betfair historic

def bf_probe(bf, today: date | None = None) -> str:
    today = today or date.today()
    last = date(today.year, today.month, 1) - timedelta(days=1)
    spans = ((date(last.year, last.month, 1), last), (date(2019, 6, 1), date(2019, 6, 30)))
    out = ["BETFAIR HISTORIC (BASIC) - DARTS"]
    try:
        mine = bf.client.historic.get_my_data() or []
        sports = sorted({f"{x.get('sport')} / {x.get('plan')}" for x in mine})
        out.append("on your historic account: " + (", ".join(sports) or "nothing"))
        if not any("dart" in s.lower() for s in sports):
            out.append("  ⚠ Darts is not listed - add it (free) on historicdata.betfair.com: Darts, Basic plan, "
                       "earliest date to now. If Darts isn't offered there, look under 'Other Sports'.")
    except Exception as e:  # noqa: BLE001
        out.append(f"get_my_data ERROR {str(e)[:160]}")
    for sport in SPORT_NAMES:
        for a, b in spans:
            out.append(_options(bf, sport, a, b))
            time.sleep(2)
    return "\n".join(out)


def _options(bf, sport: str, a: date, b: date) -> str:
    try:
        opts = bf.client.historic.get_collection_options(
            sport, "Basic Plan", str(a.day), str(a.month), str(a.year), str(b.day), str(b.month), str(b.year))
    except Exception as e:  # noqa: BLE001
        return f"{sport!r} {a:%Y-%m}: ERROR {str(e)[:160]}"
    return format_options(sport, a, opts)


def format_options(sport: str, a: date, opts: dict) -> str:
    """Every *Collection list the API returned, biggest counts first (market types, countries, events...)."""
    lines = [f"{sport!r} {a:%Y-%m}:"]
    for key, val in sorted((opts or {}).items()):
        if not isinstance(val, list) or not val:
            continue
        items = sorted(val, key=lambda x: -(x.get("count") or 0) if isinstance(x, dict) else 0)
        shown = [f"{x.get('name')}:{x.get('count')}" if isinstance(x, dict) else str(x) for x in items[:15]]
        more = f" (+{len(items) - 15} more)" if len(items) > 15 else ""
        lines.append(f"  {key} [{len(items)}]: " + ", ".join(shown) + more)
    if len(lines) == 1:
        lines.append("  (nothing returned)")
    return "\n".join(lines)


# ---------------------------------------------------------------- websites

def web_probe(get=None) -> str:
    if get is None:
        import requests

        def get(url):
            return requests.get(url, headers=UA, timeout=30)
    out = ["RESULTS / STATS WEBSITES (fetched from this server)"]
    for i, (label, url) in enumerate(WEB_PAGES):
        if i:
            time.sleep(2)
        try:
            r = get(url)
            out.append(summarise(label, url, r.status_code, r.text))
        except Exception as e:  # noqa: BLE001
            out.append(f"{label}: ERROR {str(e)[:160]}")
    return "\n\n".join(out)


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def summarise(label: str, url: str, status: int, page: str) -> str:
    page = page or ""
    title = _text(m.group(1)) if (m := re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)) else "-"
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    tables = re.findall(r"<table[^>]*>(.*?)</table>", body, re.S | re.I)
    low = _text(body).lower()
    kw = [k for k in KEYWORDS if k in low]
    out = [f"{label}: HTTP {status}, {len(page) // 1024} KB, title {title[:70]!r}, {len(tables)} tables",
           f"  url {url}", f"  keywords seen: {', '.join(kw) or 'none'}"]
    if re.search(r"subscribe|log ?in to|members only|1-day pass", low):
        out.append("  note: page mentions subscribe / login")
    rows = []
    for t in tables:
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S | re.I):
            cells = [_text(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)]
            if any(cells):
                rows.append(" | ".join(c[:25] for c in cells[:10]))
        if len(rows) >= 6:
            break
    out += [f"  row: {r}" for r in rows[:6]]
    hrefs = re.findall(r'href="([^"#]+)"', body, re.I)
    pats = Counter(re.sub(r"=[^&]*", "=", re.sub(r"\d+", "N", h.split("//")[-1].split("/", 1)[-1]))[:60]
                   for h in hrefs if not h.startswith(("mailto:", "javascript:")))
    out.append("  link patterns: " + ", ".join(f"{p} ×{c}" for p, c in pats.most_common(8)))
    xhr = sorted(set(re.findall(r"""["'](/?(?:api|ajax|json)[^"'\s]{0,80})["']""", page, re.I)))[:6]
    if xhr:
        out.append("  api-looking urls in page: " + ", ".join(xhr))
    return "\n".join(out)


# ---------------------------------------------------------------- step 0b: sample the files / result pages

DARTS_EVENT_TYPE = "3503"  # Betfair's eventTypeId for darts
SAMPLE_DAYS = (date(2026, 11, 4), date(2026, 11, 15), date(2019, 6, 8))


def market_head(lines) -> dict | None:
    """First marketDefinition in a stream file + the market id (only what the sample needs)."""
    for line in lines:
        msg = json.loads(line)
        for mc in msg.get("mc") or []:
            d = mc.get("marketDefinition")
            if d:
                return {"market_id": mc.get("id"), **{k: d.get(k) for k in (
                    "eventTypeId", "eventId", "eventName", "marketType", "countryCode", "marketTime", "name")},
                        "runners": [r.get("name") for r in d.get("runners") or []]}
    return None


def sample_files(bf, days=SAMPLE_DAYS, cap: int = 150) -> str:
    """Darts sits inside Betfair's 'Other Sports' files with everything else. For a few days: list the
    MATCH_ODDS files, download up to `cap` per day and count what sport each is (eventTypeId), so we know how
    much has to be downloaded to get the darts, and whether the file path carries the event id."""
    from concurrent.futures import ThreadPoolExecutor

    out = ["BETFAIR 'Other Sports' MATCH_ODDS - which files are darts (eventTypeId 3503)"]
    tmp = tempfile.mkdtemp(prefix="dartsprobe")

    def fetch(path):
        local = bf.client.historic.download_file(path, store_directory=tmp)
        try:
            with bz2.open(local, "rt") as fh:
                return path, market_head(fh)
        finally:
            os.remove(local)

    for d in days:
        t = time.time()
        try:
            files = bf.client.historic.get_file_list(
                "Other Sports", "Basic Plan", str(d.day), str(d.month), str(d.year), str(d.day), str(d.month),
                str(d.year), market_types_collection=["MATCH_ODDS"], file_type_collection=["M"])
        except Exception as e:  # noqa: BLE001
            out.append(f"{d}: file list ERROR {str(e)[:160]}")
            continue
        heads, errs = [], 0
        with ThreadPoolExecutor(max_workers=4) as pool:
            for fut in [pool.submit(fetch, p) for p in files[:cap]]:
                try:
                    heads.append(fut.result())
                except Exception:  # noqa: BLE001
                    errs += 1
        out.append(summarise_sample(d, files, heads, errs, time.time() - t))
        time.sleep(2)
    return "\n".join(out)


def summarise_sample(d, files, heads, errs, secs) -> str:
    types = Counter(str((h or {}).get("eventTypeId")) for _, h in heads)
    darts = [(p, h) for p, h in heads if h and str(h.get("eventTypeId")) == DARTS_EVENT_TYPE]
    lines = [f"{d}: {len(files)} files listed, {len(heads)} read ({errs} errors) in {secs:.0f}s · by eventTypeId: "
             + ", ".join(f"{k}:{v}" for k, v in types.most_common(8)),
             f"  darts: {len(darts)} of {len(heads)} read"]
    if files:
        lines.append(f"  example path: {files[0]}")
    for p, h in darts[:6]:
        lines.append(f"  {h['marketTime'][:16]} {h['eventName']} [{h['countryCode']}] event {h['eventId']}"
                     f" · in path: {str(h['eventId']) in p}")
    return "\n".join(lines)


def page_probe(get=None) -> str:
    """One finished Darts Orakel event result page + one Mastercaller tournament page and its matchcenter.
    Also looks INSIDE scripts for embedded JSON (Mastercaller builds its pages from it)."""
    if get is None:
        import requests

        def get(url):
            return requests.get(url, headers=UA, timeout=30)
    out = ["RESULT PAGES"]
    try:
        ev = get("https://dartsorakel.com/events").text
        links = re.findall(r'href="(https://dartsorakel\.com/events/result/[^"]+)"', ev)
        # a past PDC-ish event: prefer Players Championship / European Tour names
        pick = next((u for u in links if re.search(r"players-championship|european|open|trophy|grand-prix", u)),
                    links[-1] if links else None)
        if pick:
            time.sleep(2)
            r = get(pick)
            out.append(summarise("Orakel event result", pick, r.status_code, r.text))
            out.append(scripts_info(r.text))
            m = re.search(r'href="(https://dartsorakel\.com/match/[^"]+)"', r.text)
            if m:
                time.sleep(2)
                r2 = get(m.group(1))
                out.append(summarise("Orakel match page", m.group(1), r2.status_code, r2.text))
    except Exception as e:  # noqa: BLE001
        out.append(f"Orakel: ERROR {str(e)[:160]}")
    try:
        time.sleep(2)
        home = get("https://mastercaller.com/").text
        tl = re.findall(r'href="((?:https://mastercaller\.com)?/tournaments/[^"]+)"', home)
        for label, url in (("Mastercaller tournament", tl[0] if tl else None),
                           ("Mastercaller matchcenter", "/matchcenter")):
            if not url:
                continue
            url = url if url.startswith("http") else "https://mastercaller.com" + url
            time.sleep(2)
            r = get(url)
            out.append(summarise(label, url, r.status_code, r.text))
            out.append(scripts_info(r.text))
    except Exception as e:  # noqa: BLE001
        out.append(f"Mastercaller: ERROR {str(e)[:160]}")
    return "\n\n".join(out)


def scripts_info(page: str) -> str:
    """What data hides in the page's scripts: JSON blobs (Next/Nuxt/ld+json), stat words, API-ish urls."""
    page = page or ""
    blobs = []
    for attrs, body in re.findall(r"<script([^>]*)>(.*?)</script>", page, re.S | re.I):
        sid = re.search(r'id="([^"]+)"', attrs)
        typ = re.search(r'type="(application/(?:ld\+)?json)"', attrs, re.I)
        if typ or (sid and body.lstrip().startswith(("{", "["))):
            blobs.append((sid.group(1) if sid else "", typ.group(1) if typ else "", body))
    scripts = " ".join(re.findall(r"<script[^>]*>(.*?)</script>", page, re.S | re.I))
    low = scripts.lower()
    kw = {k: low.count(k) for k in ("average", "avg", "180", "checkout", "legs", "\"score\"")}
    out = ["  scripts: " + f"{len(scripts) // 1024} KB · json blobs: "
           + (", ".join(f"{i or t} ({len(b) // 1024} KB)" for i, t, b in blobs[:5]) or "none")
           + " · words in scripts: " + ", ".join(f"{k}:{v}" for k, v in kw.items() if v)]
    for k in ("average", "checkout", "avg"):
        i = low.find(k)
        if i >= 0:
            out.append(f"  near '{k}': " + re.sub(r"\s+", " ", scripts[max(0, i - 80):i + 120]))
            break
    apis = sorted(set(re.findall(r"""["'`](https?://[^"'`\s]*(?:api|graphql|json)[^"'`\s]{0,80})["'`]""", page,
                                 re.I)))[:6]
    if apis:
        out.append("  api urls: " + ", ".join(apis))
    return "\n".join(out)


def mc_probe(get=None, day: str = "2019/09/14", name: str = "Aspinall", url: str | None = None) -> str:
    """Mastercaller: robots.txt + the raw HTML layout around one known match on one matchcenter day page."""
    if get is None:
        import requests

        def get(url):
            return requests.get(url, headers=UA, timeout=30)
    out = ["MASTERCALLER PROBE"]
    try:
        r = get("https://mastercaller.com/robots.txt")
        out.append(f"robots.txt HTTP {r.status_code}:")
        out += ["  " + ln for ln in r.text.splitlines()[:30]]
    except Exception as e:  # noqa: BLE001
        out.append(f"robots.txt ERROR {str(e)[:120]}")
    time.sleep(2)
    url = url or f"https://mastercaller.com/matchcenter/{day}"
    try:
        r = get(url)
        page = r.text
        out.append(f"\n{url}: HTTP {r.status_code}, {len(page) // 1024} KB")
        classes = Counter(c for cs in re.findall(r'class="([^"]+)"', page) for c in cs.split())
        out.append("top classes: " + ", ".join(f"{c}×{n}" for c, n in classes.most_common(30)))
        i = page.find(name)
        if i < 0:
            out.append(f"'{name}' not found on the page")
        else:
            body = re.sub(r"\s+", " ", page[max(0, i - 2500):i + 1500])
            body = re.sub(r'(src|srcset|style)="[^"]*"', "", body)
            out.append(f"HTML around '{name}':")
            out.append(body)
    except Exception as e:  # noqa: BLE001
        out.append(f"{url} ERROR {str(e)[:120]}")
    return "\n".join(out)
