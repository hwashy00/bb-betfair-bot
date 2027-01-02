"""Harry 2 Jan 2027: 'I want to focus on darts while I have the api, can we make sure we extract every data set possible as cleanly as possible'.

Statorium (PDC Basic, paid by the month). Two halves, so nothing ever has to be downloaded twice:

  FETCH  `dartsall --fetch`  the raw answer to everything the API offers, kept word for word in darts.sqlite. About one call a second, carries on where it stopped.
     every league and season (women's, youth and ones with no year in the name too), each season's calendar (rounds, format, dates, prize money) · every played match we haven't got
     · matches Statorium has changed since we took them, and recent ones that came without legs · every player (born, hand, home, titles, career stats) · every venue · today's Order of Merit
     (there's no going back for an old one, so it's taken daily)
  TIDY   `dartsall`          rebuilds clean tables from the raw answers, no internet, then reports what's there and what's wrong with it.
     sd_match   one row a match: player ids, round, format, venue, score, and a flag for each thing that can be trusted
     sd_stat    all 19 match stats, each side, made / tried where given. Missing is missing, never 0
     sd_leg     who threw first, who won it, darts, first nine, what the loser had left
     sd_visit   every visit: score, darts used, what was left before it
     sd_dart    every dart: number, treble / double / single, points, what was left before it, was he on a double
     sd_player, sd_venue, sd_rank (Order of Merit by day), sd_season

The old tables (st_match, st_leg) keep the same matches as before (men's, year known), only newer, so every older darts test still reads what it always did.
Women's and undated ones are in the sd_ tables only.

WHAT 'CLEAN' MEANS, the same for every match:
  stats_ok   there's an average for both. A 0 average = no stats taken, so all 19 are missing. Checkout % of 0 for a player who won a leg is impossible, so it's missing. 180s of 0 count only if
             the 140s and 100s were counted as well
  legs_ok    every leg of the match is there (as many as the score says), each won by the player who took the last dart, and the winner of each scored exactly 501 (or the start score)
  darts_ok   legs_ok, and the darts in every visit add up to the visit
  twin       the same match under another number: same two players, same score, and either the same two averages within 2 days, or the same day when one has no averages. Only the fuller counts.
             (Players do meet twice in a weekend on the floor, so the same score on its own isn't enough.)"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
import zlib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from . import dartsstat as S
from .dartself import norm

log = logging.getLogger(__name__)
VERSION = 2
EXTRA = ("holds", "not_held", "nine", "co_made", "co_tried", "b0_40", "b41_56", "b57_80", "b81_90", "b91_130", "b131_170", "b171_177")       # worked out by them from the legs: all 0 when there are none
FIRST_TAKEN = "2026-12-13"            # the first big download; anything changed since is taken again
RECENT, GIVE_UP = 120, 20
STATS = {"average 3 darts": "avg", "thrown 180": "t180", "thrown over 140": "t140", "thrown over 100": "t100", "highest checkout": "hco", "checkouts over 100": "co100", "checkouts accuracy": "co_pct",
         "holds of throw": "holds", "throws not held": "not_held", "nine darts finisher": "nine", "checkouts made": "co_made", "checkouts tried": "co_tried", "thrown 0-40": "b0_40",
         "thrown 41-56": "b41_56", "thrown 57-80": "b57_80", "thrown 81-90": "b81_90", "thrown 91-130": "b91_130", "thrown 131-170": "b131_170", "thrown 171-177": "b171_177"}
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS st_raw (kind TEXT, id TEXT, fetched TEXT, raw BLOB, PRIMARY KEY (kind, id))",
    "CREATE TABLE IF NOT EXISTS st_taken (match_id INTEGER PRIMARY KEY, fetched TEXT)",
    "CREATE TABLE IF NOT EXISTS sd_done (match_id INTEGER PRIMARY KEY, sig INTEGER)",
    "CREATE TABLE IF NOT EXISTS sd_match (match_id INTEGER PRIMARY KEY, day TEXT, time TEXT, league_id INTEGER, league TEXT, season_id INTEGER, season TEXT, women INTEGER, round TEXT, home_id INTEGER, home TEXT,"
    " away_id INTEGER, away TEXT, score_h INTEGER, score_a INTEGER, best_sets INTEGER, best_legs INTEGER, start INTEGER, venue_id INTEGER, legs INTEGER, visits INTEGER, darts INTEGER,"
    " stats_ok INTEGER, legs_ok INTEGER, darts_ok INTEGER, why TEXT, twin INTEGER, avg_h REAL, avg_a REAL, avg_from TEXT)",
    "CREATE INDEX IF NOT EXISTS sd_match_day ON sd_match (day)",
    "CREATE INDEX IF NOT EXISTS sd_match_season ON sd_match (season_id)",
    "CREATE TABLE IF NOT EXISTS sd_stat (match_id INTEGER, field TEXT, h REAL, a REAL, made_h REAL, made_a REAL, tried_h REAL, tried_a REAL, PRIMARY KEY (match_id, field)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS sd_leg (match_id INTEGER, set_no INTEGER, leg_no INTEGER, first INTEGER, winner INTEGER, darts_h INTEGER, darts_a INTEGER, first9_h INTEGER, first9_a INTEGER, left_h INTEGER,"
    " left_a INTEGER, checkout INTEGER, ok INTEGER, PRIMARY KEY (match_id, set_no, leg_no)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS sd_visit (match_id INTEGER, set_no INTEGER, leg_no INTEGER, visit INTEGER, home INTEGER, score INTEGER, darts INTEGER, before INTEGER, PRIMARY KEY (match_id, set_no, leg_no, visit)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS sd_dart (match_id INTEGER, set_no INTEGER, leg_no INTEGER, visit INTEGER, dart INTEGER, home INTEGER, points INTEGER, number INTEGER, ring TEXT, before INTEGER, on_double INTEGER,"
    " PRIMARY KEY (match_id, set_no, leg_no, visit, dart)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS sd_player (player_id INTEGER PRIMARY KEY, name TEXT, key TEXT, country TEXT, born TEXT, hand TEXT, gender TEXT, darts TEXT, home TEXT, titles INTEGER)",
    "CREATE TABLE IF NOT EXISTS sd_venue (venue_id INTEGER PRIMARY KEY, name TEXT, city TEXT, address TEXT)",
    "CREATE TABLE IF NOT EXISTS sd_rank (day TEXT, player_id INTEGER, name TEXT, rank INTEGER, money REAL, PRIMARY KEY (day, player_id))",
    "CREATE TABLE IF NOT EXISTS sd_season (season_id INTEGER PRIMARY KEY, league_id INTEGER, league TEXT, name TEXT, starts TEXT, ends TEXT, winner_id INTEGER, listed INTEGER, played INTEGER)")


def ensure(db) -> None:
    S.ensure(db)
    cols = [r[1] for r in db.execute("PRAGMA table_info(sd_match)")]
    if cols and "avg_from" not in cols:          # older layout: the clean tables are only ever rebuilt from the raw answers, so start them again
        for t in ("sd_done", "sd_match", "sd_stat", "sd_leg", "sd_visit", "sd_dart"):
            db.execute(f"DROP TABLE IF EXISTS {t}")
    for s in SCHEMA:
        db.execute(s)
    db.commit()


def pack(x) -> bytes:
    return zlib.compress(json.dumps(x, separators=(",", ":")).encode(), 6)


def unpack(b):
    return json.loads(zlib.decompress(b))


def _int(v):
    n = S._num(v)
    return None if n is None else int(round(n))


def _venue(m: dict):
    v = m.get("matchVenue")
    return _int(v.get("venueID")) if isinstance(v, dict) else None


def women(league: str) -> bool:
    return any(x in (league or "").lower() for x in S.SKIP_LEAGUES)


# ---------------------------------------------------------------- fetch
class Refused(Exception):
    pass


class Api:
    """One call at a time, slows down when told to, and stops for good after 20 refusals in a row (a cancelled key)."""

    def __init__(self, getter=None, sleep=time.sleep, pause: float = S.PAUSE):
        self.getter, self.sleep, self.pause, self.calls, self.errors, self.streak = getter, sleep, pause, 0, [], 0

    def __call__(self, path: str, **params):
        for go in range(3):
            self.sleep(self.pause)
            self.calls += 1
            try:
                out = S.get(path, self.getter, **params)
                self.streak = 0
                return out
            except RuntimeError as e:
                if "429" in str(e) or "Too Many" in str(e):
                    self.sleep(60 * (go + 1))
                    continue
                self.errors.append(f"{path}: {str(e)[:120]}")
                break
        self.streak += 1
        if self.streak >= GIVE_UP:
            raise Refused(f"stopped: {GIVE_UP} refusals in a row, the last on {path}")
        return None


def keep(db, kind: str, id_, x) -> None:
    db.execute("INSERT OR REPLACE INTO st_raw VALUES (?,?,?,?)", (kind, str(id_), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), pack(x)))
    db.commit()


def match_of(x) -> dict | None:
    """The match itself out of a 'get match' answer (never one of its head-to-heads)."""
    got = S._items(x or {}, "matchID")
    return got[0] if got else None


def save_match(db, mid: int, m: dict, lg: dict, s: dict) -> None:
    """Men's with a year: the same tables as ever. The rest: raw only, for the sd_ tables."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    if women(lg["name"]) or S._year(s["name"]) is None:
        keep(db, "match", mid, dict(m, _league_id=lg["id"], _league=lg["name"], _season_id=s["id"], _season=s["name"]))
    else:
        row, legs = S.parse_match(m)
        row.update(match_id=mid, league_id=lg["id"], league=lg["name"], season_id=s["id"], season=s["name"], raw=pack(m))
        db.execute(f"INSERT OR REPLACE INTO st_match ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
        db.execute("DELETE FROM st_leg WHERE match_id = ?", (mid,))
        db.executemany("INSERT OR REPLACE INTO st_leg VALUES (?,?,?,?,?,?,?,?,?,?,?)", [(mid, *leg[1:]) for leg in legs])
    db.execute("INSERT OR REPLACE INTO st_taken VALUES (?,?)", (mid, now))
    db.commit()


def fuller(new: dict, old: dict | None) -> bool:
    """Never swap a fuller record for an emptier one."""
    if not old:
        return True
    size = lambda m: (len(S._dicts(m.get("score") or {}, "attempts")), sum(S._num(x.get("homeValue")) is not None for x in m.get("statistic") or []))  # noqa: E731
    return size(new) >= size(old)


def raw_match(db, mid: int) -> dict | None:
    r = db.execute("SELECT raw FROM st_match WHERE match_id = ?", (mid,)).fetchone() or db.execute("SELECT raw FROM st_raw WHERE kind = 'match' AND id = ?", (str(mid),)).fetchone()
    return unpack(r[0]) if r and r[0] else None


def changed(api: Api, since: datetime) -> dict[int, str]:
    """{match: when Statorium last touched it}."""
    out: dict[int, str] = {}
    for u in S._dicts(api(f"updates/{int(since.timestamp())}") or [], "elementID"):
        if str(u.get("elementName")) == "match" and str(u.get("changes")) != "delete" and str(u.get("elementID")).isdigit():
            k = int(u["elementID"])
            out[k] = max(out.get(k, ""), str(u.get("lastUpd") or ""))
    return out


def fetch(db, getter=None, sleep=time.sleep, pause: float = S.PAUSE, today: date | None = None) -> dict:
    ensure(db)
    api, n, today = Api(getter, sleep, pause), Counter(), today or date.today()
    start = datetime.now(timezone.utc)
    have = {r[0] for r in db.execute("SELECT match_id FROM st_match")} | {int(r[0]) for r in db.execute("SELECT id FROM st_raw WHERE kind = 'match'")}
    stored = dict(db.execute("SELECT id, fetched FROM st_raw WHERE kind = 'calendar'"))
    where: dict[int, tuple] = {}            # match -> its league and season, for the refresh
    stop = ""
    try:
        x = api("ranking/")
        if S._dicts(x or {}, "rank"):
            keep(db, "ranking", today.isoformat(), x)
            n["order of merit"] += 1
        todo = []
        for lg in S._items(api("leagues/") or {}, "leagueID"):
            L = dict(id=S._id(lg, "leagueID"), name=S._name(lg, "leagueName"))
            x = api(f"leagues/{L['id']}/")
            if x is None:
                continue
            keep(db, "league", L["id"], x)
            n["leagues"] += 1
            for s in S._items(x, "seasonID"):
                todo.append((L, dict(id=S._id(s, "seasonID"), name=S._name(s, "seasonName"))))
        todo.sort(key=lambda t: -(S._year(t[1]["name"]) or 0))             # newest first
        print(f"  {n['leagues']} leagues, {len(todo)} seasons", flush=True)
        for i, (L, s) in enumerate(todo, 1):
            if i % 50 == 0:
                print(f"  season {i}/{len(todo)} · {n['new matches']} new matches · {api.calls} calls", flush=True)
            y, k = S._year(s["name"]), str(s["id"])
            if k in stored and y is not None and y < today.year - 1:         # an old season we've already read doesn't change
                cal = unpack(db.execute("SELECT raw FROM st_raw WHERE kind = 'calendar' AND id = ?", (k,)).fetchone()[0])
            else:
                if k not in stored or y is None or y >= today.year - 1:
                    d = api(f"seasons/{s['id']}/")
                    if d is not None:
                        keep(db, "season", k, dict(d, _league_id=L["id"], _league=L["name"], _name=s["name"]) if isinstance(d, dict) else d)
                        n["seasons"] += 1
                cal = api("matches/", season_id=s["id"])
                if cal is None:
                    continue
                keep(db, "calendar", k, cal)
            played = [m for m in S._items(cal, "matchID") if S._played(m)]
            if not women(L["name"]) and y is not None:
                db.execute("INSERT OR REPLACE INTO st_season VALUES (?,?,?,?,?,datetime('now'))", (s["id"], L["id"], L["name"], s["name"], len(played)))
                db.commit()
            for m in played:
                mid = _int(S._id(m, "matchID"))
                where[mid] = (L, s)
                if mid in have:
                    continue
                full = match_of(api(f"matches/{mid}/"))
                if full:
                    save_match(db, mid, full, L, s)
                    have.add(mid)
                    n["new matches"] += 1
        # matches that have changed since we took them, and recent ones that came without their legs
        last = db.execute("SELECT fetched FROM st_raw WHERE kind = 'updates'").fetchone()
        since = datetime.fromisoformat((last[0][:10] if last else FIRST_TAKEN) + "T00:00:00+00:00")
        taken, touched = dict(db.execute("SELECT match_id, fetched FROM st_taken")), changed(api, since)
        again = {k for k, when in touched.items() if k in have and k in where and when.replace(" ", "T") > taken.get(k, FIRST_TAKEN)}
        bare = [r[0] for r in db.execute("SELECT match_id FROM st_match WHERE day >= ? AND (COALESCE(visits, 0) = 0 OR avg_h IS NULL)", ((today - timedelta(days=RECENT)).isoformat(),))]
        # 2 Jan 2027: they've added 12 stats (doubles tried, holds, scoring bands) since December to every match with legs, and not listed it as a change
        again |= {r[0] for r in db.execute("SELECT match_id FROM st_match m WHERE visits > 0 AND NOT EXISTS (SELECT 1 FROM sd_stat t WHERE t.match_id = m.match_id AND t.field = 'holds')") if r[0] in where and r[0] not in taken}
        again |= {k for k in bare if k in where and taken.get(k, FIRST_TAKEN)[:10] < (today - timedelta(days=7)).isoformat()}
        print(f"  {len(again)} matches to take again (changed since, or came short)", flush=True)
        for i, k in enumerate(sorted(again, reverse=True), 1):
            full = match_of(api(f"matches/{k}/"))
            if full and fuller(full, raw_match(db, k)):
                save_match(db, k, full, *where[k])
                n["matches taken again"] += 1
            elif full:
                db.execute("INSERT OR REPLACE INTO st_taken VALUES (?,?)", (k, start.strftime("%Y-%m-%dT%H:%M:%S")))
                db.commit()
            if i % 200 == 0:
                print(f"  again {i}/{len(again)}", flush=True)
        keep(db, "updates", "last", dict(matches=len(touched)))
        n["people"], n["venues"] = people(db, api), venues(db, api)
    except Refused as e:
        stop = str(e)
    return dict(n=dict(n), calls=api.calls, errors=api.errors, stop=stop)


def ids(db) -> tuple[Counter, set]:
    """Every player's number with how often he's played, and every venue's, from the calendars."""
    who, at = Counter(), set()
    for (raw,) in db.execute("SELECT raw FROM st_raw WHERE kind = 'calendar'"):
        for m in S._items(unpack(raw), "matchID"):
            for side in ("homeParticipant", "awayParticipant"):
                k = _int((m.get(side) or {}).get("participantID"))
                if k:
                    who[k] += 1
            v = _venue(m)
            if v:
                at.add(v)
    return who, at


def people(db, api: Api) -> int:
    got, n = {int(r[0]) for r in db.execute("SELECT id FROM st_raw WHERE kind = 'player'")}, 0
    todo = [k for k, _c in ids(db)[0].most_common() if k not in got]
    print(f"  {len(todo)} players to look up", flush=True)
    for i, k in enumerate(todo, 1):
        x = api(f"players/{k}/", showstat="true", include="titles")
        if S._dicts(x or {}, "playerID"):
            keep(db, "player", k, x)
            n += 1
        if i % 250 == 0:
            print(f"  player {i}/{len(todo)}", flush=True)
    return n


def venues(db, api: Api) -> int:
    got, n = {int(r[0]) for r in db.execute("SELECT id FROM st_raw WHERE kind = 'venue'")}, 0
    for k in sorted(ids(db)[1] - got):
        x = api(f"venues/{k}/")
        if S._dicts(x or {}, "venueName"):
            keep(db, "venue", k, x)
            n += 1
    return n


# ---------------------------------------------------------------- tidy
def stats_of(m: dict) -> tuple[dict, bool, list]:
    """{field: [h, a, made_h, made_a, tried_h, tried_a]}, were stats taken, what was thrown out."""
    out, why = {}, []
    for s in m.get("statistic") or []:
        k = STATS.get(str(s.get("fieldName", "")).strip().lower())
        if k:
            out[k] = [S._num(s.get(a + b)) for b in ("Value", "Made", "Tried") for a in ("home", "away")]
    avg = out.get("avg")
    if not avg or not all(avg[:2]) or not all(20 <= v <= 180 for v in avg[:2]):
        return {}, False, ["no averages"] if not out else ["average of 0 or nonsense"]
    if not any(out[k][i] for k in EXTRA if k in out for i in (0, 1)):
        for k in EXTRA:
            out.pop(k, None)
    won = [_int((m.get(s) or {}).get("score")) or 0 for s in ("homeParticipant", "awayParticipant")]
    for i in (0, 1):
        get = lambda k: (out.get(k) or [None] * 6)[i]  # noqa: E731
        made, tried = get("co_made"), get("co_tried")
        if made and tried and made <= tried and "co_pct" in out:             # the floor has the darts but a % of 0
            out["co_pct"][i] = round(100 * made / tried, 2)
        if "co_pct" in out and (get("co_pct") == 0 and won[i] > 0 or (get("co_pct") or 0) > 100):
            out["co_pct"][i] = None
            why.append("checkout % of 0 for a winner of legs")
        if "hco" in out and (get("hco") == 0 and won[i] > 0 or (get("hco") or 0) > 170):
            out["hco"][i] = None
            why.append("highest checkout of 0 for a winner of legs")
        if get("t180") == 0 and not get("t140") and not get("t100"):
            for k in ("t180", "t140", "t100"):
                if k in out:
                    out[k][i] = None
            why.append("no 180s, 140s or 100s counted")
        pct, tried = get("co_pct"), get("co_tried")
        if pct and pct < 8 and pct == int(pct) and not tried:              # 4 and 9 in a match with plenty of legs: checkouts hit, not a %
            out["co_pct"][i] = None
            why.append("checkout % that looks like a count")
    return out, True, why


def on_double(left: int) -> bool:
    return left == 50 or 2 <= left <= 40 and left % 2 == 0


def legs_of(mid: int, m: dict) -> dict:
    """Every leg, visit and dart, and whether they add up."""
    start = _int(m.get("startScore")) or 501
    legs, visits, darts, why = [], [], [], []
    for si, st in enumerate(((m.get("score") or {}).get("sets")) or [], 1):
        sn = _int(st.get("set")) or si
        for li, lg in enumerate(st.get("legs") or [], 1):
            th = lg.get("throws") or []
            if not th:
                continue
            ln, left, used, nine, n, adds, last = _int(lg.get("leg")) or li, [start, start], [0, 0], [0, 0], [0, 0], True, None
            for vi, t in enumerate(th, 1):
                home, sc, at = S._home(t), _int(t.get("score")) or 0, _int(t.get("attempts"))
                w, before = 1 - home, left[1 - home]                      # w: 0 = home's column
                by = sorted((d for d in t.get("bythrow") or [] if isinstance(d, dict)), key=lambda d: _int(d.get("throwOrdering")) or 0)
                hit = [_int(d.get("throwPoints")) or 0 for d in by]
                at = at or len(by) or 3
                visits.append((mid, sn, ln, vi, home, sc, at, before))
                bust = sc == 0 and sum(hit) > 0 and (before - sum(hit) < 2)
                adds &= bool(by) and len(by) <= 3 and (sum(hit) == sc or bust)
                now = before
                for di, d in enumerate(by, 1):
                    darts.append((mid, sn, ln, vi, di, home, hit[di - 1], _int(d.get("segment")), str(d.get("segmentType") or ""), now, int(on_double(now))))
                    now -= hit[di - 1]
                left[w] -= sc
                used[w] += at
                n[w] += 1
                if n[w] <= 3:
                    nine[w] += sc
                last = (w, sc)
            ok = left[last[0]] == 0 and left[1 - last[0]] >= 2
            if not ok:
                why.append("a leg that doesn't come down to 0")
            legs.append((mid, sn, ln, S._home(th[0]), 1 - last[0], used[0], used[1], nine[0], nine[1], left[0], left[1], last[1] if ok else None, int(ok), adds))
    return dict(legs=legs, visits=visits, darts=darts, why=why)


def whole(m: dict, legs: list, sets: bool) -> bool:
    """Does what's there match the score?"""
    won = [_int((m.get(s) or {}).get("score")) for s in ("homeParticipant", "awayParticipant")]
    if not legs or None in won or not all(g[12] for g in legs):
        return False
    if not sets:
        return [sum(g[4] == 1 for g in legs), sum(g[4] == 0 for g in legs)] == won
    by = defaultdict(lambda: [0, 0])
    for g in legs:
        by[g[1]][1 - g[4]] += 1
    return [sum(h > a for h, a in by.values()), sum(a > h for h, a in by.values())] == won


def average(st: dict, visits: list, lok: bool) -> tuple:
    """The true 3-dart average where every leg is there: points over darts. Otherwise theirs, which on TV events leaves the winning visit at 3 darts (see report)."""
    if lok:
        out = []
        for home in (1, 0):
            sc, n = sum(v[5] for v in visits if v[4] == home), sum(v[6] for v in visits if v[4] == home)
            out.append(round(3 * sc / n, 2) if n else None)
        if None not in out:
            return (*out, "legs")
    return (*st["avg"][:2], "theirs") if "avg" in st else (None, None, None)


def rounds(db) -> dict[int, tuple]:
    """{match: (round, league id, league, season id, season)} from the calendars."""
    out = {}
    for sid, raw in db.execute("SELECT id, raw FROM st_raw WHERE kind = 'calendar'"):
        for md in S._dicts(unpack(raw), "matches"):
            for m in md.get("matches") or []:
                if isinstance(m, dict) and _int(S._id(m, "matchID")) is not None:
                    out[_int(S._id(m, "matchID"))] = str(md.get("matchdayName") or "") or None
    return out


def one(db, mid: int, m: dict, at: dict, rnd: str | None) -> Counter:
    st, sok, why = stats_of(m)
    best = _int(m.get("bestOfSets"))
    g = legs_of(mid, m)
    sets = (best or 0) > 1 or len({x[1] for x in g["legs"]}) > 1
    lok = whole(m, g["legs"], sets)
    dok = lok and bool(g["darts"]) and all(x[13] for x in g["legs"])
    if g["legs"] and not lok and not g["why"]:
        g["why"].append("legs don't match the score")
    if lok and g["darts"] and not dok:
        g["why"].append("darts don't add up to the visit")
    for t in ("sd_stat", "sd_leg", "sd_visit", "sd_dart"):
        db.execute(f"DELETE FROM {t} WHERE match_id = ?", (mid,))
    h, a = m.get("homeParticipant") or {}, m.get("awayParticipant") or {}
    db.execute("INSERT OR REPLACE INTO sd_match VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,?)", (
        mid, str(m.get("matchDate") or "")[:10], str(m.get("matchTime") or "")[:5], at["league_id"], at["league"], at["season_id"], at["season"], int(women(at["league"])), rnd,
        _int(h.get("participantID")), S._name(h, "participantName").strip(), _int(a.get("participantID")), S._name(a, "participantName").strip(), _int(h.get("score")), _int(a.get("score")),
        best, _int(m.get("bestOfLegs")), _int(m.get("startScore")), _venue(m), len(g["legs"]), len(g["visits"]), len(g["darts"]),
        int(sok), int(lok), int(dok), "; ".join(sorted(set(why + g["why"]))) or None, *average(st, g["visits"], lok)))
    db.executemany("INSERT INTO sd_stat VALUES (?,?,?,?,?,?,?,?)", [(mid, k, *v) for k, v in st.items()])
    db.executemany("INSERT OR REPLACE INTO sd_leg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [x[:13] for x in g["legs"]])
    db.executemany("INSERT OR REPLACE INTO sd_visit VALUES (?,?,?,?,?,?,?,?)", g["visits"])
    db.executemany("INSERT OR REPLACE INTO sd_dart VALUES (?,?,?,?,?,?,?,?,?,?,?)", g["darts"])
    return Counter(set(why + g["why"]))


def twins(db) -> int:
    """The same match under two numbers: the emptier one points at the fuller."""
    db.execute("UPDATE sd_match SET twin = NULL")
    by, avg = defaultdict(list), {m: (h, a) for m, h, a in db.execute("SELECT match_id, h, a FROM sd_stat WHERE field = 'avg'")}
    for mid, day, h, a, sh, sa, full in db.execute("SELECT match_id, day, home, away, score_h, score_a, darts * 4 + visits * 2 + stats_ok * 100 FROM sd_match"):
        try:
            date.fromisoformat(day)
        except ValueError:                     # 0000-00-00
            continue
        v = avg.get(mid, (None, None))
        x = sorted(((norm(h), sh, v[0]), (norm(a), sa, v[1])), key=lambda p: p[0])
        by[tuple(p[:2] for p in x)].append((day, -full, mid, tuple(p[2] for p in x)))

    def same(d, v, e, w) -> bool:
        return abs((date.fromisoformat(e) - date.fromisoformat(d)).days) <= 2 if v == w and None not in v else d == e and (None in v or None in w)
    n = 0
    for rows in by.values():
        for d, f, mid, v in rows if len(rows) > 1 else ():
            near = [(g, k) for e, g, k, w in rows if k != mid and same(d, v, e, w)]
            if near and min(near) < (f, mid):
                db.execute("UPDATE sd_match SET twin = ? WHERE match_id = ?", (min(near)[1], mid))
                n += 1
    return n


def others(db) -> None:
    """Players, venues, seasons and the Order of Merit."""
    for k, raw in db.execute("SELECT id, raw FROM st_raw WHERE kind = 'player'").fetchall():
        x = unpack(raw)
        p = next(iter(S._dicts(x, "playerID")), None)
        if not p:
            continue
        more = p.get("additionalInfo")
        more = more if isinstance(more, dict) else {str(i.get("name") or i.get("fieldName")): i.get("value") for i in more or [] if isinstance(i, dict)}
        name = S._name(p, "fullName") or f"{p.get('firstName') or ''} {p.get('lastName') or ''}".strip()
        titles = next((v for d in S._dicts(x, "titles") for v in [d["titles"]]), None)
        db.execute("INSERT OR REPLACE INTO sd_player VALUES (?,?,?,?,?,?,?,?,?,?)", (
            int(k), name, norm(name), (p.get("country") or {}).get("name") if isinstance(p.get("country"), dict) else p.get("country"), more.get("Date of Birth"), more.get("Laterality"), more.get("Gender"),
            more.get("Darts used"), more.get("Home town"), len(titles) if isinstance(titles, (list, dict)) else _int(titles)))
    for k, raw in db.execute("SELECT id, raw FROM st_raw WHERE kind = 'venue'").fetchall():
        v = next(iter(S._dicts(unpack(raw), "venueName")), {})
        db.execute("INSERT OR REPLACE INTO sd_venue VALUES (?,?,?,?)", (int(k), v.get("venueName"), v.get("venueCity"), v.get("venueAddress")))
    for day, raw in db.execute("SELECT id, raw FROM st_raw WHERE kind = 'ranking'").fetchall():
        db.executemany("INSERT OR REPLACE INTO sd_rank VALUES (?,?,?,?,?)", [(day, _int(r.get("playerID")), S._name(r, "fullName"), _int(r.get("rank")), S._num("".join(c for c in str(r.get("points") or "") if c.isdigit() or c == ".")))
                                                                            for r in S._dicts(unpack(raw), "rank") if _int(r.get("playerID"))])
    cal = {}
    for k, raw in db.execute("SELECT id, raw FROM st_raw WHERE kind = 'calendar'"):
        ms = S._items(unpack(raw), "matchID")
        cal[k] = (len(ms), sum(map(S._played, ms)))
    for k, raw in db.execute("SELECT id, raw FROM st_raw WHERE kind = 'season'").fetchall():
        x = unpack(raw)
        s = next((d for d in S._dicts(x, "startDate")), {})
        win = s.get("winner")
        db.execute("INSERT OR REPLACE INTO sd_season VALUES (?,?,?,?,?,?,?,?,?)", (int(k), x.get("_league_id") if isinstance(x, dict) else None, x.get("_league") if isinstance(x, dict) else None,
                                                                                x.get("_name") if isinstance(x, dict) else s.get("seasonName"), s.get("startDate"), s.get("endDate"),
                                                                                _int(win.get("participantID")) if isinstance(win, dict) else _int(win), *cal.get(k, (None, None))))


def tidy(db) -> Counter:
    ensure(db)
    done, rnd, n, bad = dict(db.execute("SELECT match_id, sig FROM sd_done")), rounds(db), Counter(), 0
    jobs = [(r[0], "st_match") for r in db.execute("SELECT match_id FROM st_match WHERE raw IS NOT NULL")] + [(int(r[0]), "st_raw") for r in db.execute("SELECT id FROM st_raw WHERE kind = 'match'")]
    print(f"  tidying {len(jobs)} matches", flush=True)
    for i, (mid, tab) in enumerate(jobs, 1):
        if tab == "st_match":
            raw, *at = db.execute("SELECT raw, league_id, league, season_id, season FROM st_match WHERE match_id = ?", (mid,)).fetchone()
        else:
            raw, at = db.execute("SELECT raw FROM st_raw WHERE kind = 'match' AND id = ?", (str(mid),)).fetchone()[0], None
        sig = zlib.crc32(raw + f"|{VERSION}|{rnd.get(mid)}".encode())
        if done.get(mid) == sig:
            continue
        try:
            m = unpack(raw)
        except (ValueError, zlib.error):
            bad += 1
            continue
        at = dict(zip(("league_id", "league", "season_id", "season"), at or (m.get("_league_id"), m.get("_league"), m.get("_season_id"), m.get("_season"))))
        try:
            one(db, mid, m, at, rnd.get(mid))
        except (TypeError, ValueError, AttributeError, KeyError, IndexError) as e:      # one odd record mustn't lose the rest; its raw answer is kept
            n["odd"] += 1
            if n["odd"] <= 3:
                print(f"  match {mid} didn't fit: {type(e).__name__} {str(e)[:100]}", flush=True)
            continue
        db.execute("INSERT OR REPLACE INTO sd_done VALUES (?,?)", (mid, sig))
        n["tidied"] += 1
        if n["tidied"] % 500 == 0:
            db.commit()
        if i % 5000 == 0:
            print(f"  {i}/{len(jobs)}", flush=True)
    others(db)
    n["twins"], n["unreadable"] = twins(db), bad
    db.commit()
    return n


def shape(db) -> list[str]:
    """What a full record looks like, names only, to check nothing in it is being missed."""
    r = db.execute("SELECT match_id FROM sd_match ORDER BY darts DESC, visits DESC LIMIT 1").fetchone()
    m = raw_match(db, r[0]) if r else None
    if not m:
        return []
    th = S._dicts(m.get("score") or {}, "attempts")
    known = {"matchID", "matchDate", "matchTime", "homeParticipant", "awayParticipant", "score", "statistic", "startScore", "bestOfSets", "bestOfLegs", "matchVenue", "matchStatus"}
    seen = {str(s.get("fieldName")).strip() for s in m.get("statistic") or []}
    return ["\nTHE FULLEST MATCH, to check nothing's missed", f"  also in it, kept raw but not in a table: {', '.join(k for k in m if k not in known and not k.startswith('_')) or 'nothing'}",
            f"  stats we don't know the name of: {', '.join(sorted(s for s in seen if s.lower() not in STATS)) or 'none'}",
            f"  score holds: {', '.join((m.get('score') or {}).keys())} · a visit holds: {', '.join(th[0].keys()) if th else '-'} · a dart holds: {', '.join((th[0].get('bythrow') or [{}])[0].keys()) if th else '-'}"]


def averages(db) -> list[str]:
    """Are their averages right? Floor and TV apart: against the legs (by darts, and with every visit counted as three), and against Mastercaller."""
    out = ["\nTHEIR AVERAGES, floor and TV apart (how far theirs is from each, on average)"]
    tv = lambda lg: "floor" if "players championships" in (lg or "").lower() else "TV"  # noqa: E731
    rows = defaultdict(list)
    for lg, t, x, y in db.execute("SELECT m.league, t.h, 3.0 * SUM(v.score) / SUM(v.darts), 1.0 * SUM(v.score) / COUNT(*) FROM sd_match m JOIN sd_stat t ON t.match_id = m.match_id AND t.field = 'avg'"
                                  " JOIN sd_visit v ON v.match_id = m.match_id AND v.home = 1 WHERE m.legs_ok AND m.twin IS NULL GROUP BY m.match_id"):
        rows[tv(lg)].append((t - x, t - y))
    for k, v in rows.items():
        out.append(f"  {k}, {len(v)} matches with every leg: {sum(a for a, _b in v) / len(v):+.2f} from points over darts · {sum(b for _a, b in v) / len(v):+.2f} from points a visit (winning visit counted as 3 darts)")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'mc_match'").fetchone():
        return out
    mc = defaultdict(list)
    for d, a, x, s, b, y, r in db.execute("SELECT day, p1_name, p1_avg, p1_score, p2_name, p2_avg, p2_score FROM mc_match WHERE p1_avg > 20 AND p2_avg > 20"):
        mc[tuple(sorted((norm(a), norm(b))))].append((d, {norm(a): (x, s), norm(b): (y, r)}))
    gap = defaultdict(list)
    for d, lg, h, a, sh, sa, x, y in db.execute("SELECT m.day, m.league, m.home, m.away, m.score_h, m.score_a, t.h, t.a FROM sd_match m JOIN sd_stat t ON t.match_id = m.match_id AND t.field = 'avg' WHERE m.twin IS NULL AND m.day >= '2019'"):
        h, a = norm(h), norm(a)
        for e, who in mc.get(tuple(sorted((h, a))), ()):
            if h != a and abs(_days(d) - _days(e)) <= 1 and (who[h][1], who[a][1]) == (sh, sa):
                gap[(tv(lg), d[:4])] += [x - who[h][0], y - who[a][0]]
                break
    for k in ("floor", "TV"):
        ys = sorted(y for t, y in gap if t == k)
        if ys:
            out.append(f"  {k} against Mastercaller: " + " · ".join(f"{y} {sum(gap[(k, y)]) / len(gap[(k, y)]):+.2f} (n{len(gap[(k, y)]) // 2})" for y in ys))
    return out


def _days(d: str) -> int:
    try:
        return date.fromisoformat(d).toordinal()
    except ValueError:
        return 0


def report(db) -> str:
    q = lambda s, *a: db.execute(s, a).fetchall()  # noqa: E731
    out = ["EVERYTHING WE HOLD FROM STATORIUM (sd_ tables in darts.sqlite), twins left out", "", "BY YEAR: matches · good stats · checkouts made and tried · every leg · every dart"]
    for y, n, s, c, lg, d in q("SELECT substr(day, 1, 4), COUNT(*), SUM(stats_ok), SUM(EXISTS (SELECT 1 FROM sd_stat t WHERE t.match_id = m.match_id AND t.field IN ('co_tried', 'co_pct') AND t.tried_h > 0"
                               " OR t.match_id = m.match_id AND t.field = 'co_tried' AND t.h > 0)), SUM(legs_ok), SUM(darts_ok) FROM sd_match m WHERE twin IS NULL GROUP BY 1 ORDER BY 1"):
        out.append(f"  {y or 'no date'}: {n} · {s or 0} · {c or 0} · {lg or 0} · {d or 0}")
    size = {t: q(f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("sd_leg", "sd_visit", "sd_dart", "sd_player", "sd_venue", "sd_season")}
    out.append(f"  in all: {size['sd_leg']:,} legs · {size['sd_visit']:,} visits · {size['sd_dart']:,} darts · {size['sd_player']:,} players · {size['sd_venue']} venues · {size['sd_season']} seasons"
               f" · Order of Merit on {q('SELECT COUNT(DISTINCT day) FROM sd_rank')[0][0]} days")
    a, z = q("SELECT MIN(day), MAX(day) FROM sd_match WHERE day != ''")[0]
    out.append(f"  from {a} to {z}")
    out += ["\nTHE 19 STATS: matches with each one for both players"]
    have = {k: n for k, n in q("SELECT field, SUM(h IS NOT NULL AND a IS NOT NULL) FROM sd_stat JOIN sd_match USING(match_id) WHERE twin IS NULL GROUP BY 1")}
    out.append("  " + " · ".join(f"{k} {have.get(v, 0)}" for k, v in STATS.items()))
    out.append("\nWITH EVERY DART, by event")
    got = q("SELECT league, COUNT(*), MIN(day), MAX(day) FROM sd_match WHERE darts_ok AND twin IS NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 12")
    out += [f"  {lg}: {n} ({a} to {z})" for lg, n, a, z in got] or ["  none"]
    why = Counter()
    for w, n in q("SELECT why, COUNT(*) FROM sd_match WHERE why IS NOT NULL GROUP BY 1"):
        for p in w.split("; "):
            why[p] += n
    out += ["\nTHROWN OUT OR FLAGGED (matches)", *(f"  {p}: {n}" for p, n in why.most_common()), f"  the same match twice: {q('SELECT COUNT(*) FROM sd_match WHERE twin IS NOT NULL')[0][0]}"]
    # two ways of counting the same thing
    out += averages(db)
    same = q("SELECT COUNT(*), SUM(ABS(v.n - t.h) < 0.5) FROM sd_match m JOIN sd_stat t ON t.match_id = m.match_id AND t.field = 't180' JOIN (SELECT match_id, SUM(score = 180) n FROM sd_visit WHERE home = 1 GROUP BY 1) v"
             " ON v.match_id = m.match_id WHERE m.legs_ok AND t.h IS NOT NULL")[0]
    hit = q("SELECT COUNT(*), SUM(t.h = v.n) FROM sd_match m JOIN sd_stat t ON t.match_id = m.match_id AND t.field = 'co_made' JOIN (SELECT match_id, SUM(winner = 1) n FROM sd_leg GROUP BY 1) v ON v.match_id = m.match_id"
            " WHERE m.legs_ok AND t.h IS NOT NULL")[0]
    say = lambda r: f"{(r[1] or 0) / r[0]:.0%} of {r[0]}" if r[0] else "nothing to compare"  # noqa: E731
    out += ["\nDO THE LEGS AGREE WITH THE STATS", f"  180s counted from the visits match the 180s stat: {say(same)}", f"  checkouts made match the legs won: {say(hit)}"]
    gap = q("SELECT league, name, played, (SELECT COUNT(*) FROM sd_match m WHERE m.season_id = s.season_id) n FROM sd_season s WHERE played > n ORDER BY played - n DESC")
    out += ["\nSTILL MISSING: " + (f"{sum(r[2] - r[3] for r in gap)} played matches in {len(gap)} seasons, most in " + ", ".join(f"{r[1]} ({r[2] - r[3]})" for r in gap[:5]) if gap
                                  else "nothing, every played match they list is here" if size["sd_season"] else "can't say until --fetch has run")]
    return "\n".join(out + shape(db))


def holds(m: dict | None) -> str:
    """What's in one match record, in a line."""
    if not m:
        return "nothing"
    th, st = S._dicts(m.get("score") or {}, "attempts"), {str(s.get("fieldName")).strip().lower(): s for s in m.get("statistic") or []}
    filled = [k for k in STATS if k in st and S._num(st[k].get("homeValue")) is not None]
    darts = sum(len(t.get("bythrow") or []) for t in th)
    return f"{len(filled)} of the 19 stats · {len(th)} visits · {darts} single darts"


def look(db, getter=None, sleep=time.sleep) -> str:
    """A handful of calls, nothing saved: does the live API have more in a match than we kept (2 Jan: no darts and only 7 of 19 stats in any stored match)?"""
    api, out = Api(getter, sleep), ["WHAT THE LIVE API GIVES US NOW, against what we kept (nothing saved)"]
    try:
        r = db.execute("SELECT league_id, league FROM st_match WHERE league LIKE '%World%Championship%' AND league NOT LIKE '%outh%' ORDER BY day DESC LIMIT 1").fetchone()
        new = None
        if r:
            ss = sorted(S._items(api(f"leagues/{r[0]}/") or {}, "seasonID"), key=lambda s: -(S._year(S._name(s, "seasonName")) or 0))
            for s in ss[:2]:
                ms = [m for m in S._items(api("matches/", season_id=S._id(s, "seasonID")) or {}, "matchID") if S._played(m)]
                if ms:
                    new = max(ms, key=lambda m: str(m.get("matchDate")))
                    out.append(f"  newest Worlds season: {S._name(s, 'seasonName')}, {len(ms)} played, up to {str(new.get('matchDate'))[:10]}")
                    break
        todo = [("newest Worlds match", _int(S._id(new, "matchID")))] if new else []
        for lab, q in (("newest we hold with legs", "visits > 0 ORDER BY day DESC"), ("a floor match we hold", "visits > 0 AND league LIKE '%Players Championships%' ORDER BY day DESC"), ("2024, no legs kept", "day LIKE '2024%' AND COALESCE(visits, 0) = 0 AND s180_h > 0 ORDER BY day DESC")):
            x = db.execute(f"SELECT match_id FROM st_match WHERE {q} LIMIT 1").fetchone()
            if x:
                todo.append((lab, x[0]))
        for lab, k in todo:
            m = match_of(api(f"matches/{k}/"))
            who = f"{S._name(m.get('homeParticipant') or {}, 'participantName')} v {S._name(m.get('awayParticipant') or {}, 'participantName')}, {str(m.get('matchDate'))[:10]}" if m else "no answer"
            out += [f"\n  {lab} ({who})", f"     live: {holds(m)}", f"     kept: {holds(raw_match(db, k))}"]
            th = S._dicts((m or {}).get("score") or {}, "attempts")
            if m is not None:
                out.append("     stats named: " + (", ".join(f"{s.get('fieldName')} {s.get('homeValue')}/{s.get('awayValue')}" for s in m.get("statistic") or []) or "none") + (f" · a visit holds: {', '.join(th[0])}" if th else ""))
        x = api("ranking/")
        out.append(f"\n  Order of Merit: {len(S._dicts(x or {}, 'rank'))} players")
        p = db.execute("SELECT raw FROM st_match WHERE visits > 0 ORDER BY day DESC LIMIT 1").fetchone()
        pid = _int((unpack(p[0]).get("homeParticipant") or {}).get("participantID")) if p else None
        if pid:
            x = api(f"players/{pid}/", showstat="true", include="titles")
            d = next(iter(S._dicts(x or {}, "playerID")), {})
            out.append(f"  a player's record holds: {', '.join(d) or 'nothing'}" + (f" · and beside it: {', '.join(k for k in x if k not in ('gmtUpdated', 'player')) or 'nothing'}" if isinstance(x, dict) else ""))
        u = S._dicts(api(f"updates/{int(datetime.fromisoformat(FIRST_TAKEN + 'T00:00:00+00:00').timestamp())}") or [], "elementID")
        out.append(f"  changed since {FIRST_TAKEN}: " + (" · ".join(f"{k} {n}" for k, n in Counter(str(x.get("elementName")) for x in u).most_common()) or "nothing"))
    except Refused as e:
        out.append(f"  {e}")
    # why does our own average only match theirs in 71% of matches?
    last = db.execute("SELECT darts, COUNT(*) FROM sd_visit WHERE score = before AND score > 0 GROUP BY 1 ORDER BY 1").fetchall()
    out.append("\n  darts used in the winning visit: " + (" · ".join(f"{d}: {n}" for d, n in last) or "none kept"))
    gap = db.execute("SELECT m.league, COUNT(*), AVG(v.x - t.h), SUM(ABS(v.x - t.h) < 0.6) FROM sd_match m JOIN sd_stat t ON t.match_id = m.match_id AND t.field = 'avg' JOIN (SELECT match_id, 3.0 * SUM(score) / SUM(darts) x FROM sd_visit"
                     " WHERE home = 1 GROUP BY 1) v ON v.match_id = m.match_id WHERE m.legs_ok GROUP BY 1 ORDER BY 2 DESC LIMIT 8").fetchall()
    out += [f"  our average v theirs, {lg}: {ok} of {n} match, ours {d:+.2f} on average" for lg, n, d, ok in gap]
    return "\n".join(out + [f"  refused: {e}" for e in api.errors[:5]])


def our_turn(db, tries: int = 10, each: int = 30) -> bool:
    """Can we write? Says so out loud while it waits for whatever else has the darts database (2 Jan: five silent minutes, then an error)."""
    for i in range(tries):
        try:
            db.execute(f"PRAGMA busy_timeout = {each * 1000}")
            db.execute("BEGIN IMMEDIATE")
            db.commit()
            db.execute("PRAGMA busy_timeout = 300000")
            return True
        except sqlite3.OperationalError as e:
            if "locked" not in str(e):
                raise
            print(f"  something else has the darts database, waiting ({i + 1}/{tries})", flush=True)
    return False


def run(db, go: bool = False, getter=None, sleep=time.sleep) -> str:
    head = ""
    if not our_turn(db):
        return "STOPPED: something else still has the darts database. Nothing was changed."
    if go:
        f = fetch(db, getter, sleep)
        head = "FETCHED: " + (" · ".join(f"{k} {v}" for k, v in f["n"].items()) or "nothing") + f" · {f['calls']} calls" + (f"\n  {len(f['errors'])} refused, e.g. {f['errors'][0]}" if f["errors"] else "") + (f"\n  {f['stop']}" if f["stop"] else "") + "\n\n"
    n = tidy(db)
    return head + report(db) + f"\n\n  tidied this time: {n['tidied']} matches" + (f", {n['unreadable']} unreadable" if n["unreadable"] else "") + (f", {n['odd']} that didn't fit the tables" if n["odd"] else "")
