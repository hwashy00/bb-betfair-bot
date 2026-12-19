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


RTV = "https://www.racingtv.com"


def probe_rtv(day: str, course: str = "Uttoxeter") -> str:
    """Harry 19 Dec: same probe on racingtv.com (ATR blocks servers). One normal request per page, 4s apart."""
    s = requests.Session()
    out = []
    pages = [f"{RTV}/results/{day}", f"{RTV}/results"]
    html, got = "", None
    for u in pages:
        code, html = _get(s, u)
        out.append(f"results page {u} -> HTTP {code}, {len(html)} chars")
        if code == 403:
            out.append("  BLOCKED (403) - Racing TV refuses servers too")
            return "\n".join(out)
        if code == 200:
            got = u
            break
    if not got:
        return "\n".join(out)
    links = sorted(set(re.findall(r'href="(/results/[^"#?]+)"', html)))
    out.append(f"  result links found: {len(links)}")
    out += [f"    {x}" for x in links[:15]]
    apis = sorted(set(re.findall(r'["\'](https?://[^"\'\s<>]*api[^"\'\s<>]*)["\']', html, re.I)))
    out.append(f"  api-looking URLs in the page: {len(apis)} · __NEXT_DATA__: {'__NEXT_DATA__' in html} · "
               f"nuxt: {'__NUXT__' in html}")
    out += [f"    {a}" for a in apis[:10]]
    pick = [x for x in links if course.lower() in x.lower() and x.count("/") >= 4] or \
        [x for x in links if x.count("/") >= 4]
    if not pick:
        out.append("  no individual race links - first 1200 chars:\n" + html[:1200])
        return "\n".join(out)
    u = RTV + pick[0]
    code, page = _get(s, u)
    low = page.lower()
    out.append(f"\nrace page {u} -> HTTP {code}, {len(page)} chars")
    out.append(f"  mentions: sectional x{low.count('sectional')} · raceiq x{low.count('raceiq')} · "
               f"tpd x{low.count('tpd')} · furlong x{low.count('furlong')}")
    cand = set(re.findall(r'["\'](/[^"\'\s<>]*sectional[^"\'\s<>]*)["\']', page, re.I))
    cand |= set(re.findall(r'["\'](https?://[^"\'\s<>]*(?:sectional|raceiq|tpd|api)[^"\'\s<>]*)["\']', page, re.I))
    out.append(f"  sectional/data links: {len(cand)}")
    out += [f"    {c}" for c in sorted(cand)[:25]]
    for m in list(re.finditer(r"sectional", page, re.I))[:3]:
        out.append("  ...context: " + re.sub(r"\s+", " ", page[max(0, m.start() - 200): m.end() + 250]))
    tried = 0
    for c in sorted(cand):
        if "sectional" not in c.lower() or tried >= 3:
            continue
        tried += 1
        u2 = c if c.startswith("http") else RTV + c
        code2, body = _get(s, u2)
        kind = "JSON" if body.strip()[:1] in "[{" else "HTML/other"
        out.append(f"\n  try {u2} -> HTTP {code2}, {len(body)} chars, {kind}\n    " + re.sub(r"\s+", " ", body[:700]))
    return "\n".join(out)


def probe_rtv_js(day: str) -> str:
    """Racing TV's pages are an app shell: the data comes from api.racingtv.com. Read the site's own JavaScript (the
    page's script files) and list the API paths it calls - results, sectionals, race pages."""
    s = requests.Session()
    out = []
    code, html = _get(s, f"{RTV}/results/{day}")
    srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    srcs = [x if x.startswith("http") else RTV + x for x in srcs if "racingtv" in x or x.startswith("/")]
    out.append(f"results page HTTP {code} · own script files: {len(srcs)}")
    out += [f"    {x}" for x in srcs[:12]]
    found: dict = {}
    for u in srcs[:6]:
        c2, js = _get(s, u)
        out.append(f"  {u[-60:]} -> HTTP {c2}, {len(js)} chars")
        for m in re.finditer(r'["\'`](/?(?:v\d+/)?[a-z0-9_\-/]*(?:result|sectional|race|meeting|raceiq|tracking)'
                             r'[a-z0-9_\-/${}.:]*)["\'`]', js, re.I):
            p = m.group(1)
            if 4 < len(p) < 120 and "/" in p:
                found.setdefault(p, re.sub(r"\s+", " ", js[max(0, m.start() - 80): m.end() + 80]))
        for m in re.finditer(r"sectional", js, re.I):
            k = "ctx:" + js[max(0, m.start() - 60): m.end() + 60]
            if len([x for x in found if x.startswith("ctx:")]) < 8:
                found.setdefault(k, "")
    paths = [p for p in found if not p.startswith("ctx:")]
    out.append(f"\nAPI-looking paths in the site's JavaScript: {len(paths)}")
    out += [f"    {p}" for p in sorted(paths)[:60]]
    out.append("\n'sectional' in the JavaScript (context):")
    out += [f"    {re.sub(chr(10), ' ', k[4:])}" for k in found if k.startswith("ctx:")]
    return "\n".join(out)
