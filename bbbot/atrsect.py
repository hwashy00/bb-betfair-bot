"""Harry 19 Dec: At The Races sectional times - personal research only, kept on the server, never shared.
Polite: one page every few seconds, normal browser headers, no proxy rotation. This file starts with a PROBE:
fetch one day's results list and one race result page, and report where the sectional data sits (in the page, or a
separate data link) so the scraper can be built on the right thing."""
from __future__ import annotations

import re
import time

import requests

BASE = "https://www.attheraces.com"
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                     "Chrome/131.0 Safari/537.36",
       "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8", "Accept-Language": "en-GB,en;q=0.9"}
PAUSE = 4.0


def _get(s, url):
    time.sleep(PAUSE)
    try:
        r = s.get(url, headers=HDR, timeout=30)
        return r.status_code, r.text
    except requests.RequestException as e:
        return -1, str(e)


def _atr_day(day: str) -> str:
    from datetime import date
    d = date.fromisoformat(day)
    return f"{d.day:02d}-{d.strftime('%B')}-{d.year}"


def probe(day: str, url: str | None = None, jumps_course: str = "Uttoxeter") -> str:
    s = requests.Session()
    out = []
    race_url = url
    if not race_url:
        lst = f"{BASE}/results/{_atr_day(day)}"
        code, html = _get(s, lst)
        out.append(f"results list {lst} -> HTTP {code}, {len(html)} chars")
        links = sorted(set(re.findall(r'href="(/results/[^"#?]+/\d{4})"', html)))
        out.append(f"  race result links found: {len(links)}")
        out += [f"    {x}" for x in links[:12]]
        pick = [x for x in links if jumps_course.lower() in x.lower()] or links
        if not pick:
            out.append("  no race links - page layout differs; first 1500 chars:")
            out.append(html[:1500])
            return "\n".join(out)
        race_url = BASE + pick[0]
    code, html = _get(s, race_url)
    out.append(f"\nrace page {race_url} -> HTTP {code}, {len(html)} chars")
    low = html.lower()
    out.append(f"  mentions: sectional x{low.count('sectional')} · tpd x{low.count('tpd')} · "
               f"finishing speed x{low.count('finishing speed')} · stride x{low.count('stride')}")
    cand = set(re.findall(r'["\'](/[^"\'\s<>]*sectional[^"\'\s<>]*)["\']', html, re.I))
    cand |= set(re.findall(r'["\'](https?://[^"\'\s<>]*(?:sectional|tpd|tracking|api)[^"\'\s<>]*)["\']', html, re.I))
    cand |= set(re.findall(r'data-[a-z-]*url="([^"]+)"', html, re.I))
    out.append(f"  sectional/data links in the page: {len(cand)}")
    out += [f"    {c}" for c in sorted(cand)[:25]]
    for m in list(re.finditer(r"sectional", html, re.I))[:4]:
        out.append("  ...context: " + re.sub(r"\s+", " ", html[max(0, m.start() - 200): m.end() + 250]))
    tried = 0
    for c in sorted(cand):  # try the first few sectional links to see what comes back (JSON = easy)
        if "sectional" not in c.lower() or tried >= 3:
            continue
        tried += 1
        u = c if c.startswith("http") else BASE + c
        code2, body = _get(s, u)
        kind = "JSON" if body.strip()[:1] in "[{" else "HTML/other"
        out.append(f"\n  try {u} -> HTTP {code2}, {len(body)} chars, {kind}\n    " + re.sub(r"\s+", " ", body[:700]))
    return "\n".join(out)
