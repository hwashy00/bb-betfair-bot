"""Club locations (free, Wikidata) for travel-distance angles.

One SPARQL query per country returns every association football club with coordinates: home stadium (P115 -> P625)
if known, else headquarters (P159), else the town it's in (P131). football-data team names are matched by the same
fuzzy name similarity as the xG linking (xg.sim), preferring well-known clubs (more Wikipedia sitelinks) on ties.
Unmatched / low-confidence names are listed so they can be fixed by hand in OVERRIDE."""
from __future__ import annotations

import math
import time

from .xg import sim

COUNTRY_QID = {"GB": "Q145", "DE": "Q183", "IT": "Q38", "ES": "Q29", "FR": "Q142", "NL": "Q55", "BE": "Q31",
               "PT": "Q45", "TR": "Q43", "GR": "Q41"}
DIV_CC = {"E": "GB", "S": "GB", "D": "DE", "I": "IT", "F": "FR", "N": "NL", "B": "BE", "P": "PT", "T": "TR", "G": "GR"}
# hand fixes: (country, football-data name) -> (lat, lon)
OVERRIDE: dict[tuple[str, str], tuple[float, float]] = {}

QUERY = """
SELECT ?club ?clubLabel ?alias ?lat ?lon ?links WHERE {
  ?club wdt:P31 wd:Q476028; wdt:P17 wd:%s; wikibase:sitelinks ?links.
  OPTIONAL { ?club wdt:P115/p:P625/psv:P625 ?v. ?v wikibase:geoLatitude ?vlat; wikibase:geoLongitude ?vlon. }
  OPTIONAL { ?club wdt:P159/p:P625/psv:P625 ?h. ?h wikibase:geoLatitude ?hlat; wikibase:geoLongitude ?hlon. }
  OPTIONAL { ?club wdt:P131/p:P625/psv:P625 ?t. ?t wikibase:geoLatitude ?tlat; wikibase:geoLongitude ?tlon. }
  BIND(COALESCE(?vlat, ?hlat, ?tlat) AS ?lat) BIND(COALESCE(?vlon, ?hlon, ?tlon) AS ?lon)
  FILTER(BOUND(?lat))
  OPTIONAL { ?club skos:altLabel ?alias FILTER(LANG(?alias) = "en") }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}"""


def _ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS team_geo (cc TEXT, team TEXT, lat REAL, lon REAL, matched TEXT,
                  score REAL, PRIMARY KEY (cc, team))""")
    db.commit()


def fetch_clubs(session, cc: str) -> list[dict]:
    r = session.get("https://query.wikidata.org/sparql", params={"query": QUERY % COUNTRY_QID[cc], "format": "json"},
                    headers={"User-Agent": "bbbot-research/1.0 (football travel study)",
                             "Accept": "application/sparql-results+json"}, timeout=180)
    r.raise_for_status()
    clubs = {}
    for b in r.json()["results"]["bindings"]:
        q = b["club"]["value"]
        c = clubs.setdefault(q, {"name": b.get("clubLabel", {}).get("value", ""), "aliases": set(),
                                 "lat": float(b["lat"]["value"]), "lon": float(b["lon"]["value"]),
                                 "links": int(b.get("links", {}).get("value", 0))})
        if "alias" in b:
            c["aliases"].add(b["alias"]["value"])
    return list(clubs.values())


def best_match(team: str, clubs: list[dict]):
    best = None
    for c in clubs:
        s = max([sim(team, c["name"])] + [sim(team, a) for a in c["aliases"]])
        key = (s, c["links"])
        if best is None or key > best[0]:
            best = (key, c)
    return (best[1], best[0][0]) if best else (None, 0.0)


def download(db) -> str:
    import requests

    _ensure(db)
    s = requests.Session()
    out, bad = [], []
    for cc in COUNTRY_QID:
        prefixes = [p for p, c in DIV_CC.items() if c == cc]
        teams = sorted({t for (t,) in db.execute(
            "SELECT DISTINCT home FROM fb WHERE " + " OR ".join("div LIKE ?" for _ in prefixes),
            [p + "%" for p in prefixes])})
        if not teams:
            continue
        try:
            clubs = fetch_clubs(s, cc)
        except Exception as e:  # noqa: BLE001
            out.append(f"{cc}: Wikidata query failed ({str(e)[:100]})")
            continue
        rows, low = [], []
        for t in teams:
            if (cc, t) in OVERRIDE:
                lat, lon = OVERRIDE[(cc, t)]
                rows.append((cc, t, lat, lon, "override", 1.0))
                continue
            c, sc = best_match(t, clubs)
            if c and sc >= 0.75:
                rows.append((cc, t, c["lat"], c["lon"], c["name"], sc))
                if sc < 0.9:
                    low.append(f"{t}→{c['name']}")
            else:
                bad.append(f"{cc}:{t}")
        db.executemany("INSERT OR REPLACE INTO team_geo VALUES (?,?,?,?,?,?)", rows)
        db.commit()
        out.append(f"{cc}: {len(rows)}/{len(teams)} teams placed ({len(clubs)} clubs on Wikidata)"
                   + (f" · check: {', '.join(low[:6])}" if low else ""))
        time.sleep(2)
    if bad:
        out.append(f"NOT placed ({len(bad)}): " + ", ".join(bad[:40]))
    return "\n".join(out)


def km(a, b) -> float:
    (la1, lo1), (la2, lo2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def coords(db) -> dict:
    """(div letter country, team) -> (lat, lon)."""
    _ensure(db)
    return {(cc, t): (lat, lon) for cc, t, lat, lon in db.execute("SELECT cc, team, lat, lon FROM team_geo")}

