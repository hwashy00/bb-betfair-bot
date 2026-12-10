"""Tennis: unlucky losers / lucky winners and form on the wrong surface, ATP + WTA main tour.

Data (free), into tennis.sqlite next to the bot's other databases:
  ts   - per-match serve/return stats: Jeff Sackmann's ATP/WTA files (GitHub original taken down; archived mirror on
         Hugging Face). Points won by each player = service points won + return points won.
  todds - tennis-data.co.uk: every ATP/WTA main-tour match with Bet365 / Pinnacle / best / average prices.
  The two are joined by date (Sackmann dates are the tournament start) + both players' surname and first initial.

Angles (back the player in his/her NEXT match, ROI at Pinnacle / best / average / Bet365, random-bet p, periods):
  unlucky loser   - lost the last match but won ≥50% (or ≥52%) of the points
  bad run, ok pts - lost 2+ of the last 3 but averaged ≥49% of points
  wrong-surface slump - lost 2+ of the last 3 on OTHER surfaces, now on their best surface (career win rate on it
                    beats their overall rate by 8+ points)
  fade lucky winner - won the last match with <48% of points won -> back the opponent next time"""
from __future__ import annotations

import io
import logging
import math
import re
import sqlite3
import time
import unicodedata
from collections import defaultdict, deque
from datetime import date, timedelta

import numpy as np

log = logging.getLogger(__name__)
HF = "https://huggingface.co"
HF_DATASET = "Aneeshers/tennis-sackmann-archive"
TD = "http://www.tennis-data.co.uk"
FIRST_YEAR = 2013  # tennis-data .xlsx (with Pinnacle) from here; older years are .xls
SHUFFLES = 500


# added 10 Dec for the style-matchup test (aces, first serves in, service games, height, hand, rank, minutes)
EXTRA = (("w_ace", "REAL"), ("w_df", "REAL"), ("w_1stin", "REAL"), ("w_svgms", "REAL"), ("l_ace", "REAL"),
         ("l_df", "REAL"), ("l_1stin", "REAL"), ("l_svgms", "REAL"), ("w_ht", "REAL"), ("l_ht", "REAL"),
         ("w_hand", "TEXT"), ("l_hand", "TEXT"), ("w_rank", "REAL"), ("l_rank", "REAL"), ("minutes", "REAL"))
TS_COLS = ("tour, tdate, tourney, surface, level, round, best_of, winner, loser, score, w_svpt, w_1won, w_2won, "
           "l_svpt, l_1won, l_2won, w_bpf, w_bps, l_bpf, l_bps, " + ", ".join(c for c, _ in EXTRA))


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=300)
    db.execute("""CREATE TABLE IF NOT EXISTS ts (tour TEXT, tdate TEXT, tourney TEXT, surface TEXT, level TEXT,
                  round TEXT, best_of INTEGER, winner TEXT, loser TEXT, score TEXT, w_svpt REAL, w_1won REAL,
                  w_2won REAL, l_svpt REAL, l_1won REAL, l_2won REAL, w_bpf REAL, w_bps REAL, l_bpf REAL,
                  l_bps REAL, PRIMARY KEY (tour, tdate, tourney, winner, loser, round))""")
    have = {c[1] for c in db.execute("PRAGMA table_info(ts)")}
    for col, typ in EXTRA:
        if col not in have:
            db.execute(f"ALTER TABLE ts ADD COLUMN {col} {typ}")
    db.execute("""CREATE TABLE IF NOT EXISTS todds (tour TEXT, mdate TEXT, tournament TEXT, surface TEXT,
                  series TEXT, round TEXT, winner TEXT, loser TEXT, comment TEXT, b365w REAL, b365l REAL, psw REAL,
                  psl REAL, maxw REAL, maxl REAL, avgw REAL, avgl REAL, PRIMARY KEY (tour, mdate, winner, loser))""")
    from .bftennis import ensure
    ensure(db)  # Betfair tables (bftennisdl), empty until downloaded
    db.commit()
    return db


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ download

def _hf_files(s) -> list[str]:
    """Every CSV path in the mirror (recursive tree listing)."""
    r = s.get(f"{HF}/api/datasets/{HF_DATASET}/tree/main", params={"recursive": "true"}, timeout=60)
    r.raise_for_status()
    return [x["path"] for x in r.json() if x.get("type") == "file" and x["path"].endswith(".csv")]


def stats_rows(text: str, tour: str) -> list[tuple]:
    import csv
    out = []
    for m in csv.DictReader(io.StringIO(text)):
        d = (m.get("tourney_date") or "").strip()
        if len(d) != 8 or not m.get("winner_name") or not m.get("loser_name"):
            continue
        out.append((tour, f"{d[:4]}-{d[4:6]}-{d[6:]}", m.get("tourney_name"), m.get("surface"), m.get("tourney_level"),
                    m.get("round"), int(_f(m.get("best_of")) or 3), m["winner_name"], m["loser_name"], m.get("score"),
                    _f(m.get("w_svpt")), _f(m.get("w_1stWon")), _f(m.get("w_2ndWon")), _f(m.get("l_svpt")),
                    _f(m.get("l_1stWon")), _f(m.get("l_2ndWon")), _f(m.get("w_bpFaced")), _f(m.get("w_bpSaved")),
                    _f(m.get("l_bpFaced")), _f(m.get("l_bpSaved")),
                    _f(m.get("w_ace")), _f(m.get("w_df")), _f(m.get("w_1stIn")), _f(m.get("w_SvGms")),
                    _f(m.get("l_ace")), _f(m.get("l_df")), _f(m.get("l_1stIn")), _f(m.get("l_SvGms")),
                    _f(m.get("winner_ht")), _f(m.get("loser_ht")), (m.get("winner_hand") or "").strip() or None,
                    (m.get("loser_hand") or "").strip() or None, _f(m.get("winner_rank")), _f(m.get("loser_rank")),
                    _f(m.get("minutes"))))
    return out


def odds_rows(content: bytes, tour: str) -> list[tuple]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    head = [str(h).strip() if h is not None else "" for h in next(rows)]
    ix = {h: i for i, h in enumerate(head)}
    out = []
    for r in rows:
        g = lambda k: r[ix[k]] if k in ix and ix[k] < len(r) else None  # noqa: E731
        d = g("Date")
        if not d or not g("Winner") or not g("Loser"):
            continue
        ds = d.date().isoformat() if hasattr(d, "date") else str(d)[:10]
        out.append((tour, ds, g("Tournament"), g("Surface"), g("Series") or g("Tier"), g("Round"),
                    str(g("Winner")).strip(), str(g("Loser")).strip(), g("Comment"), _f(g("B365W")), _f(g("B365L")),
                    _f(g("PSW")), _f(g("PSL")), _f(g("MaxW")), _f(g("MaxL")), _f(g("AvgW")), _f(g("AvgL"))))
    return out


def odds_links(s) -> list[tuple[int, str, str]]:
    """(year, 'ATP'/'WTA', absolute url) read from the data page each time - the site moved its files under a
    changing folder name in 2026, so links are never hard-coded."""
    r = s.get(f"{TD}/alldata.php", timeout=30)
    r.raise_for_status()
    return parse_links(r.text, r.url)


def parse_links(html: str, base: str) -> list[tuple[int, str, str]]:
    from urllib.parse import urljoin
    out = []
    for href, year, w in re.findall(r'href=["\']?([^"\' >]*?(\d{4})(w?)/\d{4}\.xlsx)', html, re.I):
        out.append((int(year), "WTA" if w else "ATP", urljoin(base, href)))
    return sorted(set(out))


def download(path: str) -> str:
    import requests
    db = connect(path)
    s = requests.Session()
    s.headers["User-Agent"] = "bbbot-research/1.0"
    out = []
    try:
        files = _hf_files(s)
    except Exception as e:  # noqa: BLE001
        files = []
        out.append(f"stats mirror listing failed: {str(e)[:120]}")
    pat = re.compile(r"(atp|wta)_matches_(\d{4})\.csv$")
    got = defaultdict(int)
    for p in files:
        m = pat.search(p)
        if not m or int(m.group(2)) < FIRST_YEAR - 1:
            continue
        tour = m.group(1).upper()
        try:
            r = s.get(f"{HF}/datasets/{HF_DATASET}/resolve/main/{p}", timeout=60)
            r.raise_for_status()
            rows = stats_rows(r.text, tour)
        except Exception as e:  # noqa: BLE001
            out.append(f"{p}: {str(e)[:80]}")
            continue
        db.executemany(f"INSERT OR REPLACE INTO ts ({TS_COLS}) VALUES (" + ",".join("?" * 35) + ")", rows)
        db.commit()
        got[tour] += len(rows)
    out.append("stats: " + ", ".join(f"{k} {v} matches" for k, v in sorted(got.items())) if got else "stats: none")
    ogot = defaultdict(int)
    try:
        links = odds_links(s)
    except Exception as e:  # noqa: BLE001
        links = []
        out.append(f"odds page failed: {str(e)[:120]}")
    if not links:
        out.append("odds: no file links found on tennis-data.co.uk/alldata.php - the page layout has changed")
    for year, tour, url in links:
        if year < FIRST_YEAR:
            continue
        try:
            r = s.get(url, timeout=60)
            if r.status_code != 200:
                out.append(f"odds {tour} {year}: HTTP {r.status_code}")
                continue
            rows = odds_rows(r.content, tour)
        except Exception as e:  # noqa: BLE001
            out.append(f"odds {tour} {year}: {str(e)[:80]}")
            continue
        db.executemany("INSERT OR REPLACE INTO todds VALUES (" + ",".join("?" * 17) + ")", rows)
        db.commit()
        ogot[tour] += len(rows)
        time.sleep(0.5)
    out.append("odds: " + ", ".join(f"{k} {v} matches" for k, v in sorted(ogot.items())))
    return "\n".join(out)


# ------------------------------------------------------------------ names

def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def td_key(name: str) -> str:
    """tennis-data 'Carreno Busta P.' / 'Auger-Aliassime F.' -> 'carrenobusta p'."""
    toks = _ascii(name).split()
    if len(toks) >= 2 and ("." in toks[-1] or len(toks[-1]) <= 2):
        sur, ini = "".join(toks[:-1]), toks[-1][0]
    else:
        sur, ini = "".join(toks), ""
    return re.sub(r"[^a-z]", "", sur) + " " + ini


def sk_keys(name: str) -> set[str]:
    """Sackmann 'Pablo Carreno Busta' -> {'carrenobusta p', 'busta p'} (every surname split)."""
    toks = _ascii(name).replace("-", " ").split()
    if len(toks) < 2:
        return {re.sub(r"[^a-z]", "", "".join(toks)) + " "}
    return {re.sub(r"[^a-z]", "", "".join(toks[k:])) + " " + toks[0][0] for k in range(1, len(toks))}


# ------------------------------------------------------------------ analysis

def _band(p):
    for i, b in enumerate((1.3, 1.6, 2.0, 2.6, 3.5, 6.0)):
        if p < b:
            return i
    return 6


class Roi:
    __slots__ = ("n", "pl", "pl2", "n1", "p1", "n2", "p2")

    def __init__(self):
        self.n = self.n1 = self.n2 = 0
        self.pl = self.pl2 = self.p1 = self.p2 = 0.0

    def add(self, v, late):
        self.n += 1
        self.pl += v
        self.pl2 += v * v
        if late:
            self.n2 += 1
            self.p2 += v
        else:
            self.n1 += 1
            self.p1 += v

    def text(self, p=None):
        if not self.n:
            return "-"
        r = self.pl / self.n
        se = math.sqrt(max(self.pl2 / self.n - r * r, 0) / self.n)
        a = f"{self.p1 / self.n1:+.1%}" if self.n1 >= 30 else "-"
        b = f"{self.p2 / self.n2:+.1%}" if self.n2 >= 30 else "-"
        pv = f" p={p:.3f}" if p is not None else ""
        star = " ★" if self.n >= 200 and r > 2.5 * se else ""
        return f"{r:+.1%}±{se:.1%} [{a}|{b}]{pv}{star}"


BOOKS = (("Pinnacle", "ps"), ("best", "max"), ("average", "avg"), ("Bet365", "b365"))
# Betfair (bftennisdl + link), after commission on winnings. "Pin same" = Pinnacle on exactly the Betfair-linked
# matches, so the two can be compared like for like; "BF busy" = pre-off price, only markets with at least the
# median number of pre-match price changes (thin markets' last trade may not be a price you'd get)
BF_BOOKS = ("BF early (-2h)", "BF pre-off", "BF busy", "Pin same")
ALL_BOOKS = tuple(b for b, _ in BOOKS) + BF_BOOKS
COMM = 0.02
SPLIT = "2019-01-01"


def matched(db):
    """Odds rows joined to stats rows: yields dicts in date order with both players' stats when available."""
    idx = defaultdict(list)  # (tour, winner key, loser key) -> [(tdate, stats row)]
    for r in db.execute("SELECT * FROM ts"):
        for wk in sk_keys(r[7]):
            for lk in sk_keys(r[8]):
                idx[(r[0], wk, lk)].append(r)
    q = ("SELECT o.*, l.ew, l.el, l.prew, l.prel, l.ticks, l.bf_ok FROM todds o "
         "LEFT JOIN tbf_link l USING (tour, mdate, winner, loser) ORDER BY o.mdate")
    cur = db.execute(q)
    cols = [c[0] for c in cur.description]
    for o in cur:
        m = dict(zip(cols, o))
        cands = idx.get((m["tour"], td_key(m["winner"]), td_key(m["loser"])), [])
        md = date.fromisoformat(m["mdate"])
        st = next((c for c in cands if timedelta(days=-3) <= md - date.fromisoformat(c[1]) <= timedelta(days=21)), None)
        m["stats"] = st
        yield m


def _points_share(st, for_winner: bool):
    """Share of all points won by the winner (or loser) in a stats row; None if stats missing."""
    w_sv, w1, w2, l_sv, l1, l2 = st[10], st[11], st[12], st[13], st[14], st[15]
    if not all(x is not None for x in (w_sv, w1, w2, l_sv, l1, l2)) or not (w_sv + l_sv):
        return None
    w_pts = (w1 + w2) + (l_sv - l1 - l2)
    share = w_pts / (w_sv + l_sv)
    return share if for_winner else 1 - share


SET_RE = re.compile(r"(\d+)-(\d+)(?:\(\d+\))?")


def features(st, is_w: bool) -> dict:
    """What happened to one player in a stats row (Sackmann scores are from the winner's side):
    tiebreaks won/lost, games for/against, break points created/conceded, close deciding-set loss, retirement."""
    score = (st[9] or "").upper()
    retired = any(x in score for x in ("RET", "W/O", "DEF", "ABD", "UNK"))
    sets = [(int(a), int(b)) for a, b in SET_RE.findall(score)]
    if not is_w:
        sets = [(b, a) for a, b in sets]
    tb_won = sum(1 for a, b in sets if (a, b) == (7, 6))
    tb_lost = sum(1 for a, b in sets if (a, b) == (6, 7))
    gf, ga = sum(a for a, _ in sets), sum(b for _, b in sets)
    # break points the player CREATED = break points the opponent FACED
    w_bpf, l_bpf = st[16], st[18]
    bp_for, bp_against = (l_bpf, w_bpf) if is_w else (w_bpf, l_bpf)
    best_of = st[6] or 3
    decider = len(sets) == best_of and not retired
    a, b = sets[-1] if sets else (0, 0)
    close_decider_loss = decider and b > a and (b - a <= 2)
    return {"retired": retired, "tb_won": tb_won, "tb_lost": tb_lost, "gf": gf, "ga": ga,
            "sets_lost": sum(1 for a, b in sets if b > a),
            "bp_for": bp_for, "bp_against": bp_against, "close_decider_loss": close_decider_loss}


# more ways to lose unluckily (Harry, 10 Dec) - back the LOSER next match; a retirement/walkover never counts
UNLUCKY = (
    ("lost 2+ tiebreaks", lambda f, sh: f["tb_lost"] >= 2),
    ("lost 2+ tiebreaks, ≥50% pts", lambda f, sh: f["tb_lost"] >= 2 and sh is not None and sh >= 0.50),
    ("made more break points than winner", lambda f, sh: f["bp_for"] is not None and f["bp_against"] is not None
     and f["bp_for"] > f["bp_against"]),
    ("made 3+ more break points", lambda f, sh: f["bp_for"] is not None and f["bp_against"] is not None
     and f["bp_for"] >= f["bp_against"] + 3),
    ("won more games but lost", lambda f, sh: f["gf"] > f["ga"]),
    ("lost a close deciding set (≤2 games/TB)", lambda f, sh: f["close_decider_loss"]),
    ("lost close decider, ≥50% pts", lambda f, sh: f["close_decider_loss"] and sh is not None and sh >= 0.50),
    ("any unlucky sign + ≥50% pts", lambda f, sh: sh is not None and sh >= 0.50 and (
        f["tb_lost"] >= 2 or f["gf"] > f["ga"] or f["close_decider_loss"]
        or (f["bp_for"] or 0) > (f["bp_against"] or 0))),
    ("unlucky loser ≥52% pts, no retirements", lambda f, sh: sh is not None and sh >= 0.52),
)


# --grid (Harry, 10 Dec): robustness of "won more games but lost" + fading players who lost 2+ tiebreaks.
# Each test sees (features of the player's last match, their points share, the tour of the NEXT match).
WMG = "WON MORE GAMES BUT LOST - back the loser next match"
FADE = "LOST 2+ TIEBREAKS - back their NEXT OPPONENT"
GRID = (
    (WMG, "all", lambda f, sh, tour: True),
    (WMG, "by 1 game", lambda f, sh, tour: f["gf"] - f["ga"] == 1),
    (WMG, "by 2 games", lambda f, sh, tour: f["gf"] - f["ga"] == 2),
    (WMG, "by 3+ games", lambda f, sh, tour: f["gf"] - f["ga"] >= 3),
    (WMG, "and ≥50% pts", lambda f, sh, tour: sh is not None and sh >= 0.50),
    (WMG, "but <50% pts", lambda f, sh, tour: sh is not None and sh < 0.50),
    (WMG, "ATP", lambda f, sh, tour: tour == "ATP"),
    (WMG, "WTA", lambda f, sh, tour: tour == "WTA"),
    (FADE, "all", lambda f, sh, tour: True),
    (FADE, "they had ≥50% pts", lambda f, sh, tour: sh is not None and sh >= 0.50),
    (FADE, "they had <50% pts", lambda f, sh, tour: sh is not None and sh < 0.50),
    (FADE, "every set they lost was a TB", lambda f, sh, tour: f["tb_lost"] == f["sets_lost"]),
    (FADE, "3+ tiebreaks lost", lambda f, sh, tour: f["tb_lost"] >= 3),
    (FADE, "ATP", lambda f, sh, tour: tour == "ATP"),
    (FADE, "WTA", lambda f, sh, tour: tour == "WTA"),
)
GRID_BOOKS = ("Pinnacle", "best", "BF pre-off", "Pin same")


def _grid_fired(lf, ls, tour, year, key, opp):
    """(angle label, who to back) for the --grid tests, incl. one '· year' label per angle family."""
    out = []
    if lf["gf"] > lf["ga"]:
        out += [(f"{WMG}|{v}", key) for fam, v, t in GRID if fam == WMG and t(lf, ls, tour)]
        out.append((f"{WMG}|· {year}", key))
    if lf["tb_lost"] >= 2:
        out += [(f"{FADE}|{v}", opp) for fam, v, t in GRID if fam == FADE and t(lf, ls, tour)]
        out.append((f"{FADE}|· {year}", opp))
    return out


def run(path: str, seed: int = 9, grid: bool = False) -> str:
    db = connect(path)
    hist = defaultdict(lambda: deque(maxlen=3))      # player key -> (won, pts share, surface, features)
    surf = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # player -> surface -> [wins, matches]
    tot = defaultdict(lambda: [0, 0])
    pools = defaultdict(list)                         # (book, band, late) -> P/L of every possible bet
    picks = defaultdict(lambda: defaultdict(list))
    roi = defaultdict(Roi)
    n_all = n_stats = n_bf = 0
    tk = sorted(t for (t,) in db.execute("SELECT ticks FROM tbf_link WHERE bf_ok=1 AND ticks IS NOT NULL"))
    busy = tk[len(tk) // 2] if tk else None
    angles = ("unlucky loser (≥50% pts)", "unlucky loser (≥52% pts)", "bad run, ok points",
              "wrong-surface slump, now on best surface", "fade lucky winner (<48% pts)") + tuple(a for a, _ in UNLUCKY)
    for m in matched(db):
        n_all += 1
        late = m["mdate"] >= SPLIT
        s_ = (m["surface"] or "").strip()
        players = ((td_key(m["winner"]), True), (td_key(m["loser"]), False))
        if players[0][0] == players[1][0]:  # can't tell the two apart (same surname + initial) - skip
            continue
        prices = {bk: (m[f"{c}w"], m[f"{c}l"]) for bk, c in BOOKS}
        net = {}  # Betfair books: commission on winnings
        if m.get("bf_ok"):
            n_bf += 1
            prices["BF early (-2h)"] = (m["ew"], m["el"])
            prices["BF pre-off"] = (m["prew"], m["prel"])
            if busy is not None and (m["ticks"] or 0) >= busy:
                prices["BF busy"] = (m["prew"], m["prel"])
            prices["Pin same"] = (m["psw"], m["psl"])
            net = {"BF early (-2h)", "BF pre-off", "BF busy"}
        band_ref = {True: m["avgw"] or m["maxw"], False: m["avgl"] or m["maxl"]}
        bet_pl = {}
        for key, is_w in players:
            if not band_ref[is_w]:
                continue
            band = _band(band_ref[is_w])
            for bk, (pw, plo) in prices.items():
                pr = pw if is_w else plo
                if pr and pr > 1:
                    v = (pr - 1) * ((1 - COMM) if bk in net else 1) if is_w else -1.0
                    bet_pl[(key, bk)] = (v, band)
                    pools[(bk, band, late)].append(v)
        # angles fire from history BEFORE this match
        for key, is_w in players:
            h = list(hist[key])
            opp = players[1][0] if key == players[0][0] else players[0][0]
            fired = []
            if h:
                lw, ls, _, lf = h[-1]
                if grid and (lw or not lf or lf["retired"]):
                    h = []  # grid tests only fire after a (non-retirement) loss
            if h:
                if not lw and ls is not None and ls >= 0.50:
                    fired.append(("unlucky loser (≥50% pts)", key))
                if not lw and ls is not None and ls >= 0.52:
                    fired.append(("unlucky loser (≥52% pts)", key))
                if lw and ls is not None and ls < 0.48:
                    fired.append(("fade lucky winner (<48% pts)", opp))
                if not lw and lf and not lf["retired"]:
                    fired += [(ang, key) for ang, test in UNLUCKY if test(lf, ls)]
                    if grid:
                        fired = _grid_fired(lf, ls, m["tour"], m["mdate"][:4], key, opp)
            if len(h) == 3 and not grid:
                losses = sum(1 for w, *_ in h if not w)
                shares = [x for _, x, *_ in h if x is not None]
                if losses >= 2 and len(shares) == 3 and sum(shares) / 3 >= 0.49:
                    fired.append(("bad run, ok points", key))
                if losses >= 2 and all(sf != s_ for w, _, sf, _ in h if not w) and s_:
                    t, sv = tot[key], surf[key][s_]
                    if t[1] >= 20 and sv[1] >= 10 and sv[0] / sv[1] >= t[0] / t[1] + 0.08:
                        fired.append(("wrong-surface slump, now on best surface", key))
            for ang, who in fired:
                for bk in ALL_BOOKS:
                    if (who, bk) in bet_pl:
                        v, band = bet_pl[(who, bk)]
                        roi[(ang, bk)].add(v, late)
                        picks[(ang, bk)][(band, late)].append(v)
        # update history after the match
        st = m["stats"]
        if st:
            n_stats += 1
        for key, is_w in players:
            share = _points_share(st, is_w) if st else None
            hist[key].append((is_w, share, s_, features(st, is_w) if st else None))
            tot[key][1] += 1
            tot[key][0] += is_w
            if s_:
                surf[key][s_][1] += 1
                surf[key][s_][0] += is_w
    rng = np.random.default_rng(seed)
    pv = {}
    for key, cells in picks.items():
        actual = sum(sum(v) for v in cells.values())
        sims = np.zeros(SHUFFLES)
        for (band, late), v in cells.items():
            pool = np.asarray(pools.get((key[1], band, late), []), dtype=np.float32)
            if len(pool):
                sims += pool[rng.integers(0, len(pool), size=(SHUFFLES, len(v)))].sum(axis=1)
        pv[key] = float(np.mean(sims >= actual))
    out = [f"🎾 TENNIS · {n_all} ATP+WTA main-tour matches with odds ({FIRST_YEAR} on), {n_stats} with point stats",
           f"Back the player next match. ROI ± SE [{FIRST_YEAR}-18|2019+] · p = share of {SHUFFLES} random same-odds "
           "bet sets doing as well (low = not luck) · ★ ROI > 2.5 SE", ""]
    if grid:
        out += _grid_text(roi, pv)
        angles = ()
    for ang in angles:
        n = max((roi[(ang, bk)].n for bk, _ in BOOKS), default=0)
        out.append(f"{ang.upper()}  (n{n})")
        for bk in ALL_BOOKS:
            r = roi.get((ang, bk))
            if r and r.n:
                out.append(f"   {bk:14} n{r.n:<5} {r.text(pv.get((ang, bk)))}")
    if n_bf:
        out.insert(2, f"Betfair: {n_bf} matches with exchange prices (2% commission; BF busy = ≥{busy} pre-match "
                      "price changes; Pin same = Pinnacle on those same matches)")
    else:
        out.insert(2, "Betfair: no exchange prices yet (run bftennisdl)")
    if n_stats < 0.5 * max(n_all, 1) and not grid:
        out.append(f"\n⚠ only {n_stats}/{n_all} odds rows matched to point stats - name matching needs a look")
    return "\n".join(out)


def _grid_text(roi, pv) -> list[str]:
    out = []
    for fam in (WMG, FADE):
        out.append(fam)
        for f2, v, _ in GRID:
            if f2 != fam:
                continue
            ang = f"{fam}|{v}"
            n = max((roi[(ang, bk)].n for bk in GRID_BOOKS if (ang, bk) in roi), default=0)
            out.append(f" {v.upper()}  (n{n})")
            for bk in GRID_BOOKS:
                r = roi.get((ang, bk))
                if r and r.n:
                    out.append(f"   {bk:10} n{r.n:<5} {r.text(pv.get((ang, bk)))}")
        out.append(" BY YEAR    Pinnacle          BF pre-off (2% comm)")
        years = sorted({a.split("|· ")[1] for (a, _) in roi if a.startswith(fam + "|· ")})
        for y in years:
            ang = f"{fam}|· {y}"
            cells = []
            for bk in ("Pinnacle", "BF pre-off"):
                r = roi.get((ang, bk))
                cells.append(f"n{r.n:<4} {r.pl / r.n:+6.1%}" if r and r.n else f"{'-':12}")
            out.append(f"   {y}    {cells[0]:16}  {cells[1]}")
        out.append("")
    return out
