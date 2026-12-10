"""In-play: does the market overreact when the UNDERDOG scores first?

Data: bf_ip (Betfair Match Odds last-traded price every minute from kick-off, BASIC files) + bf_mo (pre-match price
5 minutes before kick-off, winner). BASIC files carry no score, so the first goal is found from prices: within two
minutes one team's win chance (de-margined 1/price) jumps 10+ points and the draw's falls - a red card moves the
draw the other way, so it isn't mistaken for a goal. Detection is checked against real half-time / full-time scores
for matches linked to football-data.

Then, 2 minutes after the first goal (market re-opened and settled), at the exchange's prices:
  calibration: implied win chance of the underdog vs how often it actually won (overreaction -> actual < implied)
  bets (2% commission): back favourite, back draw, lay underdog, back underdog
split by how big an underdog it was before kick-off and by when the goal came; [2016-18 | 2019+]."""
from __future__ import annotations

import json
import math
import zlib
from collections import defaultdict

JUMP = 0.10     # a goal moves the scorer's win chance at least this much within 2 minutes...
SETTLE = 2      # ...and we price the bets this many minutes after it
HT_SHIFT = 15   # path minute -> rough match minute after half-time (the break is inside the path)
COMM = 0.02


def implied(row):
    """[h, d, a] last-traded prices -> de-margined probabilities, or None."""
    if not row or any(p is None or p <= 1 for p in row):
        return None
    inv = [1 / p for p in row]
    s = sum(inv)
    return [x / s for x in inv]


def first_goal(path):
    """(path minute, scorer 0=home / 2=away) of the first goal detected from price jumps, or None."""
    probs = [implied(r) for r in path]
    for t in range(2, len(probs)):
        a, b = probs[t - 2], probs[t]
        if not a or not b:
            continue
        if b[1] < a[1] - 0.03:
            for side in (0, 2):
                if b[side] - a[side] >= JUMP:
                    # first minute where the jump is visible
                    t0 = t - 1 if probs[t - 1] and probs[t - 1][side] - a[side] >= JUMP else t
                    return t0, side
    return None


DET = {"up": 0.08, "down": 0.05, "eq_down": 0.15, "eq_up": 0.02, "win": 2}


def goals(path, det=None):
    """Every goal detected from price jumps: [(path minute, side 0/2)]. Within 2 minutes either
      - taking the lead: the scorer's win chance rises 8+ points and the other team's falls 5+, or
      - an equaliser: the other (leading) team's chance crashes 15+ points while the scorer's rises
    (most of an equaliser's move goes to the draw). Red cards usually move less than both."""
    d = det or DET
    w = d["win"]
    probs = [implied(r) for r in path]
    out, t = [], w
    while t < len(probs):
        a, b = probs[t - w], probs[t]
        hit = None
        if a and b:
            for side in (0, 2):
                up, down = b[side] - a[side], a[2 - side] - b[2 - side]
                # a goal also makes the draw less likely unless it's an equaliser - use the draw as a third clue
                if (up >= d["up"] and down >= d["down"]) or (down >= d["eq_down"] and up >= d["eq_up"]) \
                        or (up >= d["up"] and b[1] < a[1] - d["down"]):
                    hit = side
        if hit is not None:
            mid_ = probs[t - 1]
            t0 = t - 1 if mid_ and (mid_[hit] - a[hit] >= d["up"] / 2 or a[2 - hit] - mid_[2 - hit] >= d["eq_down"] / 2) else t
            out.append((t0, hit))
            t += 4  # don't count the same goal twice while the market settles
        else:
            t += 1
    return out


def score_at(gl, t):
    """(home, away) goals before path minute t."""
    return sum(1 for m, s in gl if m < t and s == 0), sum(1 for m, s in gl if m < t and s == 2)


def path_minute(match_min):
    """Match minute -> path minute (second half sits after a ~15 minute half-time break)."""
    return match_min if match_min <= 45 else match_min + HT_SHIFT


def match_minute(t):
    return t if t <= 47 else max(46, t - HT_SHIFT)


def _band(price):
    return "2.5-4" if price < 4 else "4-7" if price < 7 else "7+"


def _when(m):
    return "0-30'" if m <= 30 else "31-60'" if m <= 60 else "61-80'"


class Book:
    __slots__ = ("n", "imp", "won", "pl", "pl2", "n1", "pl1", "n2", "pl2_")

    def __init__(self):
        self.n = self.n1 = self.n2 = 0
        self.imp = self.won = self.pl = self.pl2 = self.pl1 = self.pl2_ = 0.0

    def add(self, pl, late):
        self.n += 1
        self.pl += pl
        self.pl2 += pl * pl
        if late:
            self.n2 += 1
            self.pl2_ += pl
        else:
            self.n1 += 1
            self.pl1 += pl

    def roi(self):
        if not self.n:
            return "-"
        m = self.pl / self.n
        se = math.sqrt(max(self.pl2 / self.n - m * m, 0) / self.n)
        a = f"{self.pl1 / self.n1:+.0%}" if self.n1 >= 30 else "-"
        b = f"{self.pl2_ / self.n2:+.0%}" if self.n2 >= 30 else "-"
        star = "★" if self.n >= 100 and m > 2.5 * se else ""
        return f"{m:+.1%}±{se:.1%}[{a}|{b}]{star}"


def _back(price, won):
    return (price - 1) * (1 - COMM) if won else -1.0


def _lay(price, won):
    """Lay £1 (backer's stake): +£1 less commission if it loses, -(price-1) if it wins. Per £1 of liability."""
    return (1 - COMM) / (price - 1) if not won else -1.0


def run(db) -> str:
    from .bffb import _ensure
    _ensure(db)
    q = ("SELECT m.market_id, m.day, m.winner, m.h5, m.d5, m.a5, i.path FROM bf_mo m JOIN bf_ip i "
         "ON i.market_id=m.market_id WHERE i.path IS NOT NULL AND m.winner IS NOT NULL AND m.h5 AND m.a5 AND m.d5")
    cal = defaultdict(lambda: [0, 0.0, 0])  # (who, band, when) -> [n, implied win, actual wins]
    books = defaultdict(Book)
    goals = {}
    n_matches = n_goal = 0
    for mid, day, winner, h5, d5, a5, blob in db.execute(q):
        path = json.loads(zlib.decompress(blob))
        n_matches += 1
        fg = first_goal(path)
        if not fg:
            continue
        t, side = fg
        goals[mid] = (t, side)
        n_goal += 1
        if t + SETTLE >= len(path):
            continue
        after = path[t + SETTLE]
        if not implied(after):
            continue
        fav = 0 if h5 <= a5 else 2
        dog = 2 - fav
        dog_pre = (h5, d5, a5)[dog]
        if dog_pre < 2.5:  # too close to call a favourite / underdog
            continue
        who = "underdog scored" if side == dog else "favourite scored"
        band, when = _band(dog_pre), _when(match_minute(t))
        late = day >= "2019-01-01"
        p_scorer = implied(after)[side]
        c = cal[(who, band, when)]
        c[0] += 1
        c[1] += p_scorer
        c[2] += winner == side
        for key in ((who, band, when), (who, band, "all"), (who, "all", "all")):
            books[key + ("back fav",)].add(_back(after[fav], winner == fav), late)
            books[key + ("back draw",)].add(_back(after[1], winner == 1), late)
            books[key + ("lay dog",)].add(_lay(after[dog], winner == dog), late)
            books[key + ("back dog",)].add(_back(after[dog], winner == dog), late)
    out = ["⚽⏱ IN-PLAY · does the market overreact when the underdog scores first?",
           f"{n_matches} matches with in-play prices · first goal found in {n_goal} "
           f"({n_goal / max(n_matches, 1):.0%}; real share of matches with a goal ≈ 92%)",
           _check(db, goals), "",
           "SCORER'S WIN CHANCE: priced 2 min after the goal vs how often they actually won "
           "(actual < priced = overreaction)"]
    for who in ("underdog scored", "favourite scored"):
        out.append(who.upper() + " first (underdog's pre-match price · minute of goal)")
        for band in ("2.5-4", "4-7", "7+"):
            for when in ("0-30'", "31-60'", "61-80'"):
                n, imp, won = cal.get((who, band, when), (0, 0, 0))
                if n >= 30:
                    se = math.sqrt((won / n) * (1 - won / n) / n)
                    out.append(f"  {band:5} {when:6} n{n:<5} priced {imp / n:.0%} actual {won / n:.0%}±{se:.0%} "
                               f"(gap {won / n - imp / n:+.1%})")
    out += ["", f"BETS 2 min after the first goal, Betfair prices, {COMM:.0%} commission · ROI ±SE [2016-18|2019+]",
            "(lay dog = P/L per £1 of liability)"]
    for who in ("underdog scored", "favourite scored"):
        out.append(who.upper())
        for band in ("all", "2.5-4", "4-7", "7+"):
            key = (who, band, "all")
            n = books[key + ("back fav",)].n
            if n < 30:
                continue
            out.append(f"  dog {band:5} n{n:<5} fav {books[key + ('back fav',)].roi()} · draw "
                       f"{books[key + ('back draw',)].roi()} · lay dog {books[key + ('lay dog',)].roi()} · dog "
                       f"{books[key + ('back dog',)].roi()}")
    out += _late_level(db)
    out += ["", "Caveats: last-traded prices (no spread), ~5-8s in-play bet delay not modelled, goal minute from "
            "prices (±1 min). A real edge should show in BOTH periods and in the calibration gap."]
    return "\n".join(out)


def _check(db, goals: dict) -> str:
    """Detection vs real scores for matches linked to football-data."""
    q = ("SELECT l.market_id, f.hthg, f.htag, f.fthg, f.ftag FROM bf_link l JOIN fb f ON f.div=l.div AND "
         "f.date=l.date AND f.home=l.home AND f.away=l.away JOIN bf_ip i ON i.market_id=l.market_id "
         "WHERE i.path IS NOT NULL")
    n00 = fp = nfh = ok_fh = ng = found = 0
    for mid, hthg, htag, fthg, ftag in db.execute(q):
        g = goals.get(mid)
        if fthg == 0 and ftag == 0:
            n00 += 1
            fp += g is not None
            continue
        ng += 1
        found += g is not None
        if g and g[0] <= 40 and hthg is not None:
            nfh += 1
            ok_fh += (hthg if g[1] == 0 else htag) >= 1
    if not (n00 or ng):
        return "Detection check: no linked matches with in-play prices yet."
    return (f"Detection check on {n00 + ng} linked matches: goal found in {found / max(ng, 1):.0%} of games that "
            f"had one · false alarm in {fp / max(n00, 1):.0%} of 0-0s · first-half scorer right "
            f"{ok_fh / max(nfh, 1):.0%} of the time (n{nfh})")


def _fav_band(p):
    return "<1.5" if p < 1.5 else "1.5-2.0" if p < 2.0 else "2.0-2.5"


def _late_level(db) -> list[str]:
    """Favourite level late on: priced win chance vs actual, + bets at Betfair prices."""
    q = ("SELECT m.market_id, m.day, m.winner, m.h5, m.a5, i.path FROM bf_mo m JOIN bf_ip i ON i.market_id=m.market_id "
         "WHERE i.path IS NOT NULL AND m.winner IS NOT NULL AND m.h5 AND m.a5")
    cal = defaultdict(lambda: [0, 0.0, 0, 0.0, 0])  # key -> [n, fav priced, fav won, draw priced, draw won]
    books = defaultdict(Book)
    for mid, day, winner, h5, a5, blob in db.execute(q):
        fav_pre = min(h5, a5)
        if fav_pre >= 2.5:
            continue
        fav = 0 if h5 <= a5 else 2
        path = json.loads(zlib.decompress(blob))
        gl = goals(path)
        late = day >= "2019-01-01"
        for mm in (70, 80):
            t = path_minute(mm)
            if t >= len(path):
                continue
            hg, ag = score_at(gl, t)
            if hg != ag:
                continue
            pr = implied(path[t])
            if not pr:
                continue
            state = "0-0" if hg == 0 else "score draw"
            for key in ((mm, _fav_band(fav_pre), state), (mm, "all", "all")):
                c = cal[key]
                c[0] += 1
                c[1] += pr[fav]
                c[2] += winner == fav
                c[3] += pr[1]
                c[4] += winner == 1
                row = path[t]
                books[key + ("back fav",)].add(_back(row[fav], winner == fav), late)
                books[key + ("back draw",)].add(_back(row[1], winner == 1), late)
                books[key + ("lay fav",)].add(_lay(row[fav], winner == fav), late)
    out = ["", "FAVOURITE LEVEL LATE ON (score from price jumps; fav = shorter side 5 min before KO, under 2.5)",
           "priced vs actual win chance · actual < priced = favourite overrated", _score_check(db)]
    for mm in (70, 80):
        out.append(f"AT {mm}' LEVEL")
        for band in ("all", "<1.5", "1.5-2.0", "2.0-2.5"):
            for state in (("all",) if band == "all" else ("0-0", "score draw")):
                key = (mm, band, state)
                n, fp, fw, dp, dw = cal.get(key, (0, 0, 0, 0, 0))
                if n < 50:
                    continue
                out.append(f"  fav {band:7} {state:10} n{n:<5} fav priced {fp / n:.0%} won {fw / n:.0%} · "
                           f"draw priced {dp / n:.0%} won {dw / n:.0%}")
                out.append(f"      back fav {books[key + ('back fav',)].roi()} · back draw "
                           f"{books[key + ('back draw',)].roi()} · lay fav {books[key + ('lay fav',)].roi()}")
    return out


def _score_check(db) -> str:
    q = ("SELECT f.fthg, f.ftag, i.path FROM bf_link l JOIN fb f ON f.div=l.div AND f.date=l.date AND "
         "f.home=l.home AND f.away=l.away JOIN bf_ip i ON i.market_id=l.market_id WHERE i.path IS NOT NULL")
    n = exact = level_ok = 0
    for fthg, ftag, blob in db.execute(q):
        gl = goals(json.loads(zlib.decompress(blob)))
        h, a = score_at(gl, 10 ** 6)
        n += 1
        exact += (h, a) == (fthg, ftag)
        level_ok += (h == a) == (fthg == ftag)
    if not n:
        return "Score check: no linked matches yet."
    return (f"Score check on {n} linked matches: full-time score exactly right {exact / n:.0%} · "
            f"level-or-not right {level_ok / n:.0%}")


def tune(db, limit: int = 15000) -> str:
    """Try detector settings on linked matches with real scores; rank by exact full-time score + level-at-HT."""
    import itertools
    q = ("SELECT f.hthg, f.htag, f.fthg, f.ftag, i.path FROM bf_link l JOIN fb f ON f.div=l.div AND f.date=l.date "
         "AND f.home=l.home AND f.away=l.away JOIN bf_ip i ON i.market_id=l.market_id WHERE i.path IS NOT NULL "
         f"AND f.hthg IS NOT NULL LIMIT {int(limit)}")
    data = [(ht_h, ht_a, ft_h, ft_a, [implied(r) for r in json.loads(zlib.decompress(b))])
            for ht_h, ht_a, ft_h, ft_a, b in db.execute(q)]
    if not data:
        return "tune: no linked matches with in-play prices yet."
    res = []
    for up, down, eq, w in itertools.product((0.05, 0.06, 0.08, 0.10), (0.02, 0.03, 0.05), (0.08, 0.10, 0.15), (2, 3)):
        det = {"up": up, "down": down, "eq_down": eq, "eq_up": 0.02, "win": w}
        exact = level_ft = level_ht = 0
        for ht_h, ht_a, ft_h, ft_a, probs in data:
            gl = _goals_from_probs(probs, det)
            h, a = sum(s == 0 for _, s in gl), sum(s == 2 for _, s in gl)
            exact += (h, a) == (ft_h, ft_a)
            level_ft += (h == a) == (ft_h == ft_a)
            hh = sum(1 for m, s in gl if m <= 47 and s == 0)
            ha = sum(1 for m, s in gl if m <= 47 and s == 2)
            level_ht += (hh == ha) == (ht_h == ht_a)
        n = len(data)
        res.append((exact / n, level_ft / n, level_ht / n, det))
    res.sort(key=lambda x: -(x[0] + x[1] + x[2]))
    out = [f"🔧 GOAL DETECTOR TUNING on {len(data)} linked matches (exact FT score · level-or-not FT · at HT)",
           f"current: {_fmt(next(r for r in res if r[3] == {**DET}), True) if any(r[3] == DET for r in res) else DET}"]
    out += [_fmt(r) for r in res[:8]]
    return "\n".join(out)


def _fmt(r, _cur=False):
    e, lf, lh, d = r
    return (f"exact {e:.0%} · level FT {lf:.0%} · level HT {lh:.0%} · up {d['up']} down {d['down']} "
            f"eq {d['eq_down']} window {d['win']}")


def _goals_from_probs(probs, det):
    """goals() on already-converted probabilities (for tuning speed)."""
    d, w = det, det["win"]
    out, t = [], w
    while t < len(probs):
        a, b = probs[t - w], probs[t]
        hit = None
        if a and b:
            for side in (0, 2):
                up, down = b[side] - a[side], a[2 - side] - b[2 - side]
                if (up >= d["up"] and down >= d["down"]) or (down >= d["eq_down"] and up >= d["eq_up"]) \
                        or (up >= d["up"] and b[1] < a[1] - d["down"]):
                    hit = side
        if hit is not None:
            out.append((t, hit))
            t += 4
        else:
            t += 1
    return out
