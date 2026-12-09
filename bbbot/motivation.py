"""End-of-season motivation: does the market misprice teams with nothing to play for vs teams fighting for
something? (Wheatcroft skipped the last 6 games for exactly this reason - 'hard to model'.)

For every match the live league table is rebuilt from results BEFORE that match. In each team's last 8 league
games it is labelled by what is still mathematically possible (3 points x games left):
  dead     - can't reach the top places line and can't be caught by the relegation line (or already relegated)
  fight    - relegation still possible and within 6 points of the drop zone (or in it)
  chase    - top places (title / promotion / play-offs / Europe) still reachable, within 6 points of the line
             (or inside and still catchable)
  alive    - something mathematically possible but not close
Lines per league are approximate (play-off / Europe places vary by season and split leagues are treated as one
table) - good enough to separate 'nothing to play for' from 'everything to play for'.

Tested like the other football scans: back at Pinnacle's OPEN, CLV vs de-margined Pinnacle CLOSE, ROI at the close
and at the best closing price, periods [12-19|19+]."""
from __future__ import annotations

from collections import defaultdict

from .football import LEAGUES, Agg, _bet1x2, _betou, connect

# div -> (last 'good' position: promotion / play-off / Europe, number of relegation places)
LINES = {"E0": (7, 3), "E1": (6, 3), "E2": (6, 4), "E3": (7, 2), "EC": (7, 4), "SC0": (6, 2), "SC1": (4, 2),
         "SC2": (4, 2), "SC3": (4, 1), "D1": (6, 3), "D2": (3, 3), "I1": (6, 3), "I2": (8, 4), "SP1": (6, 3),
         "SP2": (6, 4), "F1": (5, 3), "F2": (5, 3), "N1": (5, 3), "B1": (6, 2), "P1": (5, 3), "T1": (5, 4),
         "G1": (4, 2)}
LATE = 8      # label teams in their last LATE league games
CLOSE = 6     # points: 'close to the line'
COLS = ["season", "date", "home", "away", "fthg", "ftag", "ph", "pd", "pa", "pch", "pcd", "pca", "pu", "po",
        "pcu", "pco", "mxch", "mxcd", "mxca", "mxcu", "mxco"]


def status(team, table, total, good, releg):
    """table: team -> [pts, gd, played]. Returns dead / fight / chase / alive."""
    order = sorted(table, key=lambda t: (-table[t][0], -table[t][1]))
    n = len(order)
    pos = order.index(team) + 1
    pts = table[team][0]
    rem = lambda t: total[t] - table[t][2]  # noqa: E731
    good = min(good, n - 1)
    first_down = n - releg + 1  # first relegation position
    # upwards
    if pos > good:
        tgt = order[good - 1]
        up_alive = pts + 3 * rem(team) >= table[tgt][0]
        up_close = up_alive and table[tgt][0] - pts <= CLOSE
    else:
        chaser = order[good]
        up_alive = table[chaser][0] + 3 * rem(chaser) >= pts
        up_close = up_alive and pts - table[chaser][0] <= CLOSE
    # downwards
    if releg <= 0:
        down_alive = down_close = False
    elif pos >= first_down:
        safe_t = order[first_down - 2]
        down_alive = pts + 3 * rem(team) >= table[safe_t][0]  # False = already relegated
        down_close = down_alive
        if not down_alive:
            return "dead"
    else:
        drop_t = order[first_down - 1]
        down_alive = table[drop_t][0] + 3 * rem(drop_t) >= pts
        down_close = down_alive and pts - table[drop_t][0] <= CLOSE
    if not up_alive and not down_alive:
        return "dead"
    if down_close:
        return "fight"
    if up_close:
        return "chase"
    return "alive"


def scan(db):
    """Yield (row, home_status, away_status) for every late-season match with a label."""
    last = db.execute("SELECT MAX(season) FROM fb").fetchone()[0]
    for div, (good, releg) in LINES.items():
        rows = [dict(zip(COLS, r)) for r in db.execute(
            "SELECT " + ", ".join(f'"{c}"' for c in COLS) + " FROM fb WHERE div=? AND season<? ORDER BY date, home",
            (div, last))]
        by_season = defaultdict(list)
        for r in rows:
            by_season[r["season"]].append(r)
        for season, games in by_season.items():
            total = defaultdict(int)
            for r in games:
                total[r["home"]] += 1
                total[r["away"]] += 1
            table = {t: [0, 0, 0] for t in total}
            for r in games:
                h, a = r["home"], r["away"]
                if total[h] - table[h][2] <= LATE or total[a] - table[a][2] <= LATE:
                    sh = status(h, table, total, good, releg) if total[h] - table[h][2] <= LATE else "early"
                    sa = status(a, table, total, good, releg) if total[a] - table[a][2] <= LATE else "early"
                    yield dict(r, div=div), sh, sa
                hg, ag = r["fthg"], r["ftag"]
                for t, gf, ga in ((h, hg, ag), (a, ag, hg)):
                    table[t][0] += 3 if gf > ga else 1 if gf == ga else 0
                    table[t][1] += gf - ga
                    table[t][2] += 1


def run(path: str) -> str:
    db = connect(path)
    A = defaultdict(Agg)
    best = defaultdict(lambda: [0, 0.0])
    counts = defaultdict(int)
    mot = ("fight", "chase")

    def bet(key, r, kind, sel, late):
        b = _bet1x2(r, sel) if kind == "1x2" else _betou(r, sel)
        if not b:
            return
        A[key].add(*b, late)
        pk = {("1x2", 0): "mxch", ("1x2", 1): "mxcd", ("1x2", 2): "mxca", ("ou", "u"): "mxcu", ("ou", "o"): "mxco"}[(kind, sel)]
        price = r.get(pk)
        if price:
            won = b[1] > -1
            best[key][0] += 1
            best[key][1] += price - 1 if won else -1.0

    for r, sh, sa in scan(db):
        late = r["season"] >= "1920"
        counts[(sh, sa)] += 1
        bet(("all late", "home"), r, "1x2", 0, late)
        bet(("all late", "draw"), r, "1x2", 1, late)
        bet(("all late", "away"), r, "1x2", 2, late)
        bet(("all late", "under"), r, "ou", "u", late)
        bet(("all late", "over"), r, "ou", "o", late)
        # motivated vs dead
        for (me, opp, i) in ((sh, sa, 0), (sa, sh, 2)):
            if me in mot and opp == "dead":
                side = "home" if i == 0 else "away"
                bet((f"{me} v dead", f"back {me} ({side})"), r, "1x2", i, late)
                bet((f"{me} v dead", "back dead side"), r, "1x2", 2 - i, late)
                bet((f"{me} v dead", "draw"), r, "1x2", 1, late)
                bet((f"{me} v dead", "under"), r, "ou", "u", late)
                bet((f"{me} v dead", "over"), r, "ou", "o", late)
        if sh == "dead" and sa == "dead":
            for lab, kind, sel in (("home", "1x2", 0), ("draw", "1x2", 1), ("away", "1x2", 2),
                                   ("under", "ou", "u"), ("over", "ou", "o")):
                bet(("dead v dead", lab), r, kind, sel, late)
        if sh in mot and sa in mot:
            for lab, kind, sel in (("home", "1x2", 0), ("draw", "1x2", 1), ("away", "1x2", 2),
                                   ("under", "ou", "u"), ("over", "ou", "o")):
                bet(("both motivated", lab), r, kind, sel, late)
            if sh == "fight" and sa == "fight":
                bet(("relegation six-pointer", "draw"), r, "1x2", 1, late)
                bet(("relegation six-pointer", "under"), r, "ou", "u", late)

    out = ["🏁 END-OF-SEASON MOTIVATION · each team's last 8 league games, 2012/13-2024/25",
           "Back at Pinnacle OPEN. CLV vs de-margined close · [12-19|19+] · ROI cl/op at Pinnacle · best = ROI at "
           "best closing price · ★ CLV > 2.5 SE", ""]
    for group in ("all late", "fight v dead", "chase v dead", "dead v dead", "both motivated", "relegation six-pointer"):
        keys = sorted(k for k in A if k[0] == group)
        if not keys:
            continue
        out.append(group.upper())
        for k in keys:
            b = best.get(k)
            bt = f" best {b[1] / b[0]:+.1%}" if b and b[0] else ""
            out.append("  " + A[k].line(k[1], 18) + bt)
    tot = sum(counts.values())
    out += ["", f"Matches labelled: {tot}. Most common pairs (home v away):"]
    out += [f"  {h:5} v {a:5} {n}" for (h, a), n in sorted(counts.items(), key=lambda x: -x[1])[:10]]
    return "\n".join(out)
