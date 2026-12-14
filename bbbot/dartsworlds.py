"""Darts WORLD CHAMPIONSHIP only - does the Worlds play differently? Read-only on darts.sqlite.

Statorium Worlds matches ('PDC World Darts Championship', Dec 2018 on) with Betfair last pre-play match prices.
Edition = the January the tournament ends in (Dec 2025 matches belong to the 2026 Worlds).
Everything about a player uses EARLIER matches only (earlier editions, or earlier days for averages).

1. WORLDS SPECIALISTS - did a player beat his price at earlier Worlds (wins minus what the prices said, from
   MIN_PRIOR+ earlier Worlds matches)? Back the over-achievers / fade the under-achievers in the next edition.
2. ALLY PALLY AVERAGE - his average at earlier Worlds minus his average everywhere else (recent, weighted).
3. ALREADY PLAYED - a player who has already won a match at this Worlds v one playing his first (seeds who
   start in round 2 in the 96-player years).
4. CHRISTMAS BREAK - matches from 27 Dec to the end v before Christmas.
5. PRICE BANDS at the Worlds + Total Sets and Total 180s Unders on Worlds matches only."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from .darts180 import _is_over, _line_of, _show
from .dartself import norm
from .dartspress import _bf, _price, is_worlds

HL = 40
MIN_PRIOR = 4
CAP = 15.0


def edition(day: str) -> int:
    y, m = int(day[:4]), int(day[5:7])
    return y + 1 if m >= 11 else y


def _st(db):
    from .dartsstat import ensure
    ensure(db)
    return db.execute("""SELECT match_id, day, league, home, away, score_h, score_a, avg_h, avg_a FROM st_match
                         WHERE day != '' ORDER BY day, match_id""").fetchall()


def rows(db):
    """Worlds matches with a Betfair price + everything known before each one."""
    st = _st(db)
    idx = _bf(db, {norm(r[3]) for r in st} | {norm(r[4]) for r in st})
    dec = 0.5 ** (1 / HL)
    other = defaultdict(lambda: [0.0, 0.0])          # non-Worlds average (weighted)
    w_avg = defaultdict(lambda: [0.0, 0])            # Worlds average sum / matches, earlier editions
    w_res = defaultdict(lambda: [0.0, 0])            # Worlds wins - expected, matches, earlier editions
    pending = defaultdict(list)                      # edition -> updates to apply when the edition is over
    played = defaultdict(set)                        # edition -> players who have played (earlier days)
    done_ed = set()
    out = []
    i = 0
    while i < len(st):
        j = i
        while j < len(st) and st[j][1] == st[i][1]:
            j += 1
        day = st[i][1]
        ed_now = edition(day)
        for ed in [e for e in pending if e < ed_now and e not in done_ed]:  # an earlier Worlds has finished
            for kind, p, a, b in pending[ed]:
                (w_res if kind == "res" else w_avg)[p][0] += a
                (w_res if kind == "res" else w_avg)[p][1] += b
            done_ed.add(ed)
        today_played = []
        for _, d, league, h, a, sh, sa, ah, aa in st[i:j]:
            H, A = norm(h), norm(a)
            if is_worlds(league):
                ed = edition(d)
                pr = _price(idx, H, A, d)
                if pr and sh is not None and sa is not None and sh != sa:
                    ih, ia = 1 / pr[H][0], 1 / pr[A][0]
                    ph = ih / (ih + ia)
                    f = {}
                    for me in (H, A):
                        o = other.get(me)
                        wa = w_avg.get(me)
                        wr = w_res.get(me)
                        f[me] = {"other": o[0] / o[1] if o and o[1] else None,
                                 "w_avg": wa[0] / wa[1] if wa and wa[1] >= MIN_PRIOR else None,
                                 "w_res": (wr[0] / wr[1]) if wr and wr[1] >= MIN_PRIOR else None,
                                 "w_n": wr[1] if wr else 0,
                                 "played": me in played[ed]}
                    out.append({"day": d, "ed": ed, "p": (H, A), "price": (pr[H][0], pr[A][0]),
                                "won": (pr[H][1], pr[A][1]), "chance": (ph, 1 - ph), "f": (f[H], f[A])})
                    for me, won, chance in ((H, pr[H][1], ph), (A, pr[A][1], 1 - ph)):
                        pending[ed].append(("res", me, won - chance, 1))
                for me, av in ((H, ah), (A, aa)):
                    if av:
                        pending[ed].append(("avg", me, av, 1))
                    today_played.append((ed, me))
            else:
                for me, av in ((H, ah), (A, aa)):
                    if av:
                        o = other[me]
                        o[0] = o[0] * dec + av
                        o[1] = o[1] * dec + 1
        for ed, me in today_played:
            played[ed].add(me)
        i = j
    return out


def report(rs) -> list[str]:
    eds = sorted({m["ed"] for m in rs})
    out = ["DARTS - WORLD CHAMPIONSHIP ONLY (Statorium results, Betfair last pre-play prices)",
           f"Worlds matches with a price: {len(rs)} · editions: " +
           ", ".join(f"{e} ({sum(1 for m in rs if m['ed'] == e)})" for e in eds),
           "  (year columns below = the edition, e.g. 26 = Dec 2025 - Jan 2026)", ""]
    g = defaultdict(list)
    for m in rs:
        for i in (0, 1):
            me, op = m["f"][i], m["f"][1 - i]
            price, won = m["price"][i], m["won"][i]
            if not (1.01 <= price <= CAP):
                continue
            b = (f"{m['ed']}-01-01", price, won)
            fav = price < m["price"][1 - i]
            # 1 specialists
            if me["w_res"] is not None:
                if me["w_res"] >= 0.10:
                    g["1 beat his price at earlier Worlds by 10%+"].append(b)
                    g["1 ... as " + ("favourite" if fav else "underdog")].append(b)
                if me["w_res"] <= -0.10:
                    g["1 fell short at earlier Worlds by 10%+"].append(b)
                if op["w_res"] is not None and me["w_res"] - op["w_res"] >= 0.15:
                    g["1 better Worlds record than his opponent by 15%+"].append(b)
            # 2 ally pally average
            if me["w_avg"] is not None and me["other"]:
                gap = me["w_avg"] - me["other"]
                if gap >= 2:
                    g["2 averages 2+ higher at the Worlds than elsewhere"].append(b)
                if gap <= -2:
                    g["2 averages 2+ LOWER at the Worlds than elsewhere"].append(b)
                if op["w_avg"] is not None and op["other"] and gap - (op["w_avg"] - op["other"]) >= 3:
                    g["2 steps up 3+ more than his opponent at the Worlds"].append(b)
            # 3 already played
            if me["played"] and not op["played"]:
                g["3 already played at this Worlds, opponent hasn't"].append(b)
                g["3 ... and he's the underdog" if not fav else "3 ... and he's the favourite"].append(b)
            # 4 christmas
            d = date.fromisoformat(m["day"])
            after = (d.month == 12 and d.day >= 27) or d.month == 1
            if fav:
                g["4 favourites before Christmas" if not after else "4 favourites after the Christmas break"].append(b)
            # 5 price bands
            band = ("odds-on under 1.3" if price < 1.3 else "1.3-1.6" if price < 1.6 else "1.6-2.0" if price < 2.0
                    else "2.0-3.0" if price < 3.0 else "3.0-5.0" if price < 5.0 else "5.0+")
            g[f"5 price {band}"].append(b)
    sections = [("1. WORLDS SPECIALISTS (earlier Worlds only, players with 4+ Worlds matches)", "1 "),
                ("2. ALLY PALLY AVERAGE (earlier Worlds average v his recent average elsewhere)", "2 "),
                ("3. ALREADY PLAYED v FIRST MATCH", "3 "),
                ("4. CHRISTMAS BREAK", "4 "),
                ("5. PRICE BANDS AT THE WORLDS (back everyone in the band)", "5 ")]
    order5 = ["odds-on under 1.3", "1.3-1.6", "1.6-2.0", "2.0-3.0", "3.0-5.0", "5.0+"]
    for title, pre in sections:
        out.append(title)
        keys = [k for k in g if k.startswith(pre)]
        if pre == "5 ":
            keys = [f"5 price {b}" for b in order5 if f"5 price {b}" in g]
        for k in keys:
            out.append(_show(k[2:], g[k]))
        if not keys:
            out.append("  no bets")
        out.append("")
    # persistence: players' Worlds record in odd v even editions
    by = defaultdict(lambda: {"a": [0.0, 0], "b": [0.0, 0]})
    for m in rs:
        side = "a" if m["ed"] % 2 else "b"
        for i in (0, 1):
            c = by[m["p"][i]][side]
            c[0] += m["won"][i] - m["chance"][i]
            c[1] += 1
    pairs = [(v["a"][0] / v["a"][1], v["b"][0] / v["b"][1]) for v in by.values()
             if v["a"][1] >= 5 and v["b"][1] >= 5]
    if len(pairs) >= 8:
        mx = sum(x for x, _ in pairs) / len(pairs)
        my = sum(y for _, y in pairs) / len(pairs)
        sxy = sum((x - mx) * (y - my) for x, y in pairs)
        sxx = sum((x - mx) ** 2 for x, _ in pairs)
        syy = sum((y - my) ** 2 for _, y in pairs)
        r = sxy / (sxx * syy) ** 0.5 if sxx and syy else 0.0
        out.append(f"IS 'WORLDS PLAYER' A REAL THING? {len(pairs)} players with 5+ Worlds matches in both odd and "
                   f"even years: correlation of beating the price {r:+.2f} (near 0 = luck; 0.3+ = a real trait). Few matches "
                   f"per player, so even a real trait shows weakly here - read with the rules above")
    return out


def totals_report(db, rs) -> list[str]:
    """Total Sets and Total 180s main lines on Worlds matches only."""
    from .darts180 import matches_with_markets
    from .dartshcap import total_events
    days = {m["day"] for m in rs}
    near = lambda d: any(abs((date.fromisoformat(d) - date.fromisoformat(x)).days) <= 1 for x in days)
    g = defaultdict(list)
    tev, _ = total_events(db)
    cache = {}
    for e in tev:
        if e["unit"] != "sets":
            continue
        ok = cache.setdefault(e["day"], near(e["day"]))
        if not ok:
            continue
        for r in e["rows"]:
            if r["pre"] and 1.5 <= r["pre"] <= 3.0:
                g[f"Total Sets {'OVER' if r['side'] == 'over' else 'UNDER'} main lines"].append(
                    (f"{edition(e['day'])}-01-01", r["pre"], r["won"]))
    for m in matches_with_markets(db):
        if not m["total"] or not cache.setdefault(m["day"], near(m["day"])):
            continue
        for r in m["total"]:
            if r["pre"] and 1.5 <= r["pre"] <= 3.0 and _line_of(r) is not None:
                g[f"Total 180s {'OVER' if _is_over(r['runner']) else 'UNDER'} main lines"].append(
                    (f"{edition(m['day'])}-01-01", r["pre"], r["won"]))
    out = ["6. WORLDS SIDE MARKETS (Betfair, days with Worlds matches)"]
    for k in ("Total Sets OVER main lines", "Total Sets UNDER main lines", "Total 180s OVER main lines",
              "Total 180s UNDER main lines"):
        out.append(_show(k, g.get(k, [])))
    return out


def run(db) -> str:
    rs = rows(db)
    if not rs:
        return "No Worlds matches with Betfair prices."
    return "\n".join(report(rs) + [""] + totals_report(db, rs))
