"""Harry 19 Dec - bet builder Test 1: can the STYLE CLASH predict how a match is played?

For every Premier League match (football-data + Understat, 2014/15 on) each team gets a style profile built ONLY from
its previous 10 league matches (nothing from the match itself): shots for/against, shots on target for/against,
fouls committed/drawn, xG for/against, pressing (PPDA - passes the opponent makes per defensive action; LOW = presses
hard), and deep completions for/allowed (passes into the area near goal - attacking territory).

Each team's shots, shots on target and fouls in the match are predicted four ways:
  B0  plain average      - the team's own last-10 average
  B1  attack v defence   - the team's average x what the opponent usually allows / league average, + home/away
  M1  + style clash      - B1 plus the tactics: both teams' pressing, territory, xG, fouls, and two clash terms
                           (press v press -> open game; one side's attack quality v the other's defensive quality)
  M2  + match odds       - M1 plus the pre-match Pinnacle win chance (how strong the market thinks each side is)
Fitted on 2014/15-2021/22, checked BLIND on 2022/23 on. Score = average miss (MAE) per team per match, and how
much of the miss each step removes versus B0. M1 beating B1 on the blind seasons = tactics add something."""
from __future__ import annotations

from collections import defaultdict, deque

import numpy as np

TRAIN_TO = "2122"  # seasons up to and including 2021/22 are for fitting; later seasons are the blind check
N_PREV = 10
MIN_PREV = 6
STATS = {"shots": "shots", "sot": "shots on target", "fouls": "fouls"}
FEATS = ["avg", "b1", "home", "t_xg", "o_xga", "t_ppda", "o_ppda", "t_deep", "o_deep_al", "t_fouls", "o_fdrawn",
         "clash_press", "clash_xg"]
# Harry 19 Dec: Understat down -> same test from football-data alone. Style proxies: corners won/allowed (territory),
# share of the game's shots (dominance), shots on target per shot (chance quality), fouls committed/drawn, cards
FEATS_FD = ["avg", "b1", "home", "t_corners", "o_corners_al", "t_dom", "o_dom", "t_acc", "o_acc_al", "t_fouls",
            "o_fdrawn", "t_cards", "clash_open", "clash_dom"]
ODDS = ["win_p"]


def _num(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def load(db, div: str = "E0") -> list[dict]:
    rows = db.execute(
        """SELECT f.season, f.date, f.home, f.away, f.fthg, f.ftag, f.hs, f.as_, f.hst, f.ast, f.hf, f.af,
                  f.ph, f.pd, f.pa, f.avh, f.avd, f.ava, f.hc, f.ac, f.hy, f.ay, x.xgh, x.xga, x.ppdah, x.ppdaa, x.deeph, x.deepa
           FROM fb f LEFT JOIN xg x ON x.div=f.div AND x.date=f.date AND x.home=f.home AND x.away=f.away
           WHERE f.div=? ORDER BY f.date""", (div,)).fetchall()
    keys = ["season", "date", "home", "away", "hg", "ag", "hs", "as", "hst", "ast", "hf", "af", "ph", "pd", "pa",
            "avh", "avd", "ava", "hc", "ac", "hy", "ay", "xgh", "xga", "ppdah", "ppdaa", "deeph", "deepa"]
    return [dict(zip(keys, r)) for r in rows]


def _win_p(m: dict, side: str):
    o = [_num(m.get(k)) for k in ("ph", "pd", "pa")]
    if not all(o):
        o = [_num(m.get(k)) for k in ("avh", "avd", "ava")]
    if not all(o) or min(o) <= 1:
        return None
    inv = [1 / x for x in o]
    s = sum(inv)
    return inv[0] / s if side == "h" else inv[2] / s


def build(matches: list[dict], use_xg: bool = True) -> list[dict]:
    """One row per team per match: the team's stats in the match + pre-match profiles of it and its opponent.
    use_xg=False: football-data only (no Understat) - xG / pressing / territory are left out, proxies used."""
    hist: dict = defaultdict(lambda: deque(maxlen=N_PREV))
    league = {k: deque(maxlen=380) for k in ("shots", "sot", "fouls")}
    out = []
    for m in matches:
        fd = [_num(m.get(k)) for k in ("hs", "as", "hst", "ast", "hf", "af", "hc", "ac", "hy", "ay")]
        us = [_num(m.get(k)) for k in ("xgh", "xga", "ppdah", "ppdaa", "deeph", "deepa")]
        if any(v is None for v in fd) or (use_xg and any(v is None for v in us)):
            continue  # needs the football-data stats (and Understat tactics when use_xg)
        hs, as_, hst, ast, hf, af, hc, ac, hy, ay = fd
        xgh, xga, ppdah, ppdaa, deeph, deepa = us if use_xg else (0, 0, 1, 1, 0, 0)
        rec = {"h": {"shots": hs, "shots_al": as_, "sot": hst, "sot_al": ast, "fouls": hf, "fdrawn": af,
                     "xg": xgh, "xga": xga, "ppda": ppdah, "deep": deeph, "deep_al": deepa,
                     "corners": hc, "corners_al": ac, "cards": hy, "dom": hs / (hs + as_) if hs + as_ else 0.5,
                     "acc": hst / hs if hs else 0.3, "acc_al": ast / as_ if as_ else 0.3},
               "a": {"shots": as_, "shots_al": hs, "sot": ast, "sot_al": hst, "fouls": af, "fdrawn": hf,
                     "xg": xga, "xga": xgh, "ppda": ppdaa, "deep": deepa, "deep_al": deeph,
                     "corners": ac, "corners_al": hc, "cards": ay, "dom": as_ / (hs + as_) if hs + as_ else 0.5,
                     "acc": ast / as_ if as_ else 0.3, "acc_al": hst / hs if hs else 0.3}}
        teams = {"h": m["home"], "a": m["away"]}
        lg = {k: (sum(v) / len(v) if len(v) >= 50 else None) for k, v in league.items()}
        prof = {}
        for s in "ha":
            h_ = hist[teams[s]]
            prof[s] = ({k: sum(x[k] for x in h_) / len(h_) for k in rec[s]} if len(h_) >= MIN_PREV else None)
        if prof["h"] and prof["a"] and all(lg.values()):
            for s, o in (("h", "a"), ("a", "h")):
                t, op = prof[s], prof[o]
                gl = {"h": _num(m.get("hg")), "a": _num(m.get("ag"))}
                row = {"season": m["season"], "date": m["date"], "team": teams[s], "opp": teams[o], "side": s,
                       "gf": gl[s], "ga": gl[o],
                       "home": 1.0 if s == "h" else 0.0, "win_p": _win_p(m, s)}
                for st in STATS:
                    allowed = {"shots": "shots_al", "sot": "sot_al", "fouls": "fdrawn"}[st]
                    row[f"y_{st}"] = rec[s][st]
                    row[f"{st}_avg"] = t[st]
                    row[f"{st}_b1"] = t[st] * op[allowed] / lg[st]
                row.update({"t_xg": t["xg"], "o_xga": op["xga"], "t_ppda": t["ppda"], "o_ppda": op["ppda"],
                            "t_deep": t["deep"], "o_deep_al": op["deep_al"], "t_fouls": t["fouls"],
                            "o_fdrawn": op["fdrawn"],
                            # both press hard (low PPDA both sides) -> open, end-to-end game
                            "clash_press": (1 / t["ppda"]) * (1 / op["ppda"]) * 100,
                            "clash_xg": t["xg"] * op["xga"],
                            "t_corners": t["corners"], "o_corners_al": op["corners_al"], "t_dom": t["dom"],
                            "o_dom": op["dom"], "t_acc": t["acc"], "o_acc_al": op["acc_al"], "t_cards": t["cards"],
                            # both sides normally take lots of shots -> open game; dominant side v dominant side
                            "clash_open": t["shots"] * op["shots"] / 100, "clash_dom": t["dom"] * op["dom"]})
                out.append(row)
        for s in "ha":
            hist[teams[s]].append(rec[s])
        for st in league:
            league[st].append((hs + as_) / 2 if st == "shots" else (hst + ast) / 2 if st == "sot" else (hf + af) / 2)
    return out


def _x(rows, st, cols):
    X = []
    for r in rows:
        v = []
        for c in cols:
            v.append(r[f"{st}_{c}"] if c in ("avg", "b1") else r[c])
        X.append(v)
    return np.array(X, float)


def fit(rows, st, cols, lam: float = 1.0):
    X = _x(rows, st, cols)
    y = np.array([r[f"y_{st}"] for r in rows], float)
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1
    Z = np.c_[np.ones(len(X)), (X - mu) / sd]
    P = np.eye(Z.shape[1]) * lam
    P[0, 0] = 0
    w = np.linalg.solve(Z.T @ Z + P, Z.T @ y)
    return {"w": w, "mu": mu, "sd": sd, "cols": cols}


def predict(model, rows, st):
    X = _x(rows, st, model["cols"])
    Z = np.c_[np.ones(len(X)), (X - model["mu"]) / model["sd"]]
    return Z @ model["w"]


NAMES = {"avg": "team's own average", "b1": "attack x opponent's defence", "home": "playing at home",
         "t_xg": "team's xG (chance quality)", "o_xga": "opponent's xG allowed", "t_ppda": "team's pressing (PPDA)",
         "o_ppda": "opponent's pressing (PPDA)", "t_deep": "team's deep completions (territory)",
         "o_deep_al": "opponent's deep completions allowed", "t_fouls": "team's usual fouls",
         "o_fdrawn": "opponent's usual fouls drawn", "clash_press": "CLASH: both teams press hard",
         "clash_xg": "CLASH: team's xG x opponent's xG allowed", "win_p": "market win chance (Pinnacle)",
         "t_corners": "team's corners won (territory)", "o_corners_al": "opponent's corners allowed",
         "t_dom": "team's share of shots (dominance)", "o_dom": "opponent's share of shots",
         "t_acc": "team's shots on target per shot", "o_acc_al": "opponent's SOT per shot allowed",
         "t_cards": "team's usual cards", "clash_open": "CLASH: both sides usually shoot a lot (open game)",
         "clash_dom": "CLASH: both sides usually dominate"}


def report(db, div: str = "E0") -> str:
    matches = load(db, div)
    n_xg = sum(1 for m in matches if _num(m.get("xgh")) is not None)
    use_xg = n_xg >= 1500
    feats = FEATS if use_xg else FEATS_FD
    rows = build(matches, use_xg)
    if not rows:
        return (f"no usable matches: {len(matches)} {div} matches in football-data, {n_xg} with Understat xG - "
                "run fbdl first")
    rows_o = [r for r in rows if r["win_p"] is not None]
    tr = [r for r in rows if r["season"] <= TRAIN_TO]
    te = [r for r in rows if r["season"] > TRAIN_TO]
    tro = [r for r in rows_o if r["season"] <= TRAIN_TO]
    teo = [r for r in rows_o if r["season"] > TRAIN_TO]
    seas = sorted({r["season"] for r in rows})
    out = [("" if use_xg else f"UNDERSTAT xG/PRESSING NOT AVAILABLE ({n_xg} matches have it) - FOOTBALL-DATA ONLY: "
            "style = corners (territory), share of shots (dominance), shots on target per shot, fouls, cards\n")
           + f"STYLE CLASH TEST 1 - {div} · {len(rows) // 2} matches with stats ({seas[0]}-{seas[-1]}) · "
           f"fitted on {len({r['season'] for r in tr})} seasons to {TRAIN_TO} ({len(tr) // 2} matches), "
           f"BLIND check on {len({r['season'] for r in te})} later seasons ({len(te) // 2} matches)",
           "profiles = each team's previous 10 league games only. Score = average miss per team per match "
           "(lower = better); 'gap closed' = how much of B0's miss each step removes", ""]
    tactic_cols = [c for c in feats if c not in ("avg", "b1", "home")]
    for st, label in STATS.items():
        y = np.array([r[f"y_{st}"] for r in te], float)
        yo = np.array([r[f"y_{st}"] for r in teo], float)
        b0 = np.array([r[f"{st}_avg"] for r in te])
        mb1 = fit(tr, st, ["b1", "home"])
        m1 = fit(tr, st, feats)
        m2 = fit(tro, st, feats + ODDS)
        m1o = fit(tro, st, feats)
        p_b1, p_m1 = predict(mb1, te, st), predict(m1, te, st)
        p_m1o, p_m2 = predict(m1o, teo, st), predict(m2, teo, st)
        base = float(np.abs(y - y.mean()).mean())
        mae = {"guess the league average": base, "B0 plain average": float(np.abs(y - b0).mean()),
               "B1 attack v defence": float(np.abs(y - p_b1).mean()), "M1 + style clash": float(np.abs(y - p_m1).mean())}
        m1o_mae, m2_mae = float(np.abs(yo - p_m1o).mean()), float(np.abs(yo - p_m2).mean())
        b0m = mae["B0 plain average"]
        out.append(f"{label.upper()} (per team per match, blind seasons average {y.mean():.1f})")
        for k, v in mae.items():
            gap = (b0m - v) / b0m * 100
            out.append(f"  {k:<26} miss {v:5.2f}" + (f"   gap closed vs B0 {gap:+5.1f}%" if k != "B0 plain average" else ""))
        out.append(f"  {'M2 + match odds':<26} miss {m2_mae:5.2f}   (vs M1 on the same {len(teo) // 2} matches "
                   f"{m1o_mae:.2f}: odds add {(m1o_mae - m2_mae) / m1o_mae * 100:+.1f}%)")
        # what the tactics do: change in prediction per 1 standard deviation of each feature (fitted model M1)
        eff = sorted(((m1["w"][1 + i], c) for i, c in enumerate(m1["cols"]) if c in tactic_cols),
                     key=lambda x: -abs(x[0]))
        out.append("  tactics that move it most (change per typical swing in that factor): " + " · ".join(
            f"{NAMES[c]} {w:+.2f}" for w, c in eff[:4]))
        out.append("")
    out.append("READ: M1 beating B1 on the blind seasons by a clear margin (a few %) = the style clash tells us "
               "something the plain averages don't. Under ~1% = tactics add next to nothing at team level.")
    return "\n".join(out)


def preview(db, home: str, away: str, div: str = "E0") -> str:
    """Predicted shots / SOT / fouls for an upcoming match from the latest profiles (model M1, fitted on all seasons).
    Works by adding the fixture as a dummy last match, so its profiles are built exactly as in the test."""
    matches = load(db, div)
    n_xg = sum(1 for m in matches if _num(m.get("xgh")) is not None)
    use_xg = n_xg >= 1500
    feats = FEATS if use_xg else FEATS_FD
    names = {m["home"] for m in matches[-400:]} | {m["away"] for m in matches[-400:]}

    def find(name):
        n = name.lower()
        return next((t for t in names if t.lower() == n), None) or next((t for t in names if n in t.lower()), None)
    th, ta = find(home), find(away)
    if not th or not ta:
        return f"team not found ({home} / {away}) - names as football-data spells them, e.g. 'Man City', 'Tottenham'"
    dummy = {k: 1 for k in matches[-1]}
    dummy.update({"season": "9999", "date": "9999-12-31", "home": th, "away": ta, "ph": None, "pd": None, "pa": None,
                  "avh": None, "avd": None, "ava": None})
    rows = build(matches + [dummy], use_xg)
    fx = [r for r in rows if r["date"] == "9999-12-31"]
    hist = [r for r in rows if r["date"] != "9999-12-31"]
    if len(fx) != 2:
        return f"not enough recent games on file for {th} / {ta} (need {MIN_PREV}+ each)"
    out = [f"{th} v {ta} - predicted from each side's last {N_PREV} league games "
           f"({'with' if use_xg else 'WITHOUT'} Understat tactics; model M1, a guide not a tested price)"]
    for r in fx:
        bits = []
        for st, label in STATS.items():
            m1 = fit(hist, st, feats)
            bits.append(f"{label} {float(predict(m1, [r], st)[0]):.1f} (own avg {r[f'{st}_avg']:.1f})")
        out.append(f"  {r['team']}: " + " · ".join(bits))
    return "\n".join(out)


def links_report(db, div: str = "E0") -> str:
    """Harry 19 Dec - bet builder Test A: are the legs LINKED? For each match the favourite (higher de-margined
    Pinnacle win chance) and the underdog; each side's shots / SOT / fouls line = the half-line nearest our predicted
    number (model M2, fitted on the early seasons only), so each 'over' is roughly a coin flip on its own.
    LIFT = P(both legs land) / (P(leg 1) x P(leg 2)). 1.00 = unrelated. Above 1 = they help each other (a bet builder
    priced as if unrelated would be too BIG - value). Below 1 = they fight each other (avoid). Early seasons and the
    blind later seasons shown separately - a link only counts if it holds in both."""
    matches = load(db, div)
    use_xg = sum(1 for m in matches if _num(m.get("xgh")) is not None) >= 1500
    feats = (FEATS if use_xg else FEATS_FD) + ODDS
    rows = [r for r in build(matches, use_xg) if r["win_p"] is not None and r["gf"] is not None]
    tr = [r for r in rows if r["season"] <= TRAIN_TO]
    for st in STATS:
        mdl = fit(tr, st, feats)
        for r, pr in zip(rows, predict(mdl, rows, st)):
            r[f"p_{st}"] = float(pr)
            r[f"line_{st}"] = max(0.5, round(float(pr) - 0.5) + 0.5)
    # pair the two rows of each match
    by: dict = {}
    for r in rows:
        by.setdefault((r["date"], r["team"] if r["side"] == "h" else r["opp"]), {})[r["side"]] = r
    games = []
    for g in by.values():
        if "h" in g and "a" in g:
            h, a = g["h"], g["a"]
            fav, dog = (h, a) if h["win_p"] >= a["win_p"] else (a, h)
            games.append({"season": h["season"], "fav": fav, "dog": dog, "fav_p": fav["win_p"],
                          "fav_win": fav["gf"] > fav["ga"]})

    def over(r, st):
        return r[f"y_{st}"] > r[f"line_{st}"]
    combos = [("Fav wins + UNDERDOG shots over", lambda g: over(g["dog"], "shots")),
              ("Fav wins + UNDERDOG shots on target over", lambda g: over(g["dog"], "sot")),
              ("Fav wins + FAVOURITE shots over", lambda g: over(g["fav"], "shots")),
              ("Fav wins + FAVOURITE shots on target over", lambda g: over(g["fav"], "sot")),
              ("Fav wins + FAVOURITE fouls over", lambda g: over(g["fav"], "fouls")),
              ("Fav wins + UNDERDOG fouls over", lambda g: over(g["dog"], "fouls"))]
    bands = [("all favourites", 0, 1), ("fav under 55%", 0, .55), ("fav 55-70%", .55, .70), ("fav 70%+", .70, 1)]
    out = [f"LINK TEST A - {div} · {len(games)} matches · lines = nearest half-line to our predicted number, so each "
           "'over' is ~50/50 alone",
           "LIFT = how often both land / (leg 1 x leg 2). 1.00 unrelated · above 1 = legs help each other (bookie "
           "pricing them as unrelated = too generous) · below 1 = they fight. early = to 2021/22, BLIND = later", ""]
    for name, leg2 in combos:
        out.append(name.upper())
        for bname, lo, hi in bands:
            cells = []
            for per, gs in (("early", [g for g in games if g["season"] <= TRAIN_TO]),
                            ("BLIND", [g for g in games if g["season"] > TRAIN_TO])):
                gs = [g for g in gs if lo <= g["fav_p"] < hi or (hi == 1 and g["fav_p"] >= lo)]
                n = len(gs)
                if n < 80:
                    cells.append(f"{per} n={n} too few")
                    continue
                pa = sum(g["fav_win"] for g in gs) / n
                pb = sum(leg2(g) for g in gs) / n
                pab = sum(g["fav_win"] and leg2(g) for g in gs) / n
                lift = pab / (pa * pb) if pa * pb else 0
                # rough +- for the lift (binomial on the joint count)
                se = (pab * (1 - pab) / n) ** 0.5 / (pa * pb) if pa * pb else 0
                cells.append(f"{per} n={n}: fav win {pa:.0%} · over {pb:.0%} · both {pab:.0%} · LIFT {lift:.2f} "
                             f"(±{se:.2f})")
            out.append(f"  {bname:<14} " + "  |  ".join(cells))
        out.append("")
    out.append("HOW TO USE: lift 1.15 means the pair lands 15% more often than the two prices multiplied together - "
               "so fair bet builder odds are ~15% SHORTER than the legs multiplied. If a bookie's bet builder price "
               "is close to the legs multiplied (or bigger), that pair is the one to use a free bet on.")
    return "\n".join(out)


def similar_report(db, home: str, away: str, div: str = "E0", k: int = 150, odds: str = "") -> str:
    """Harry 19 Dec: find the past matches that looked most like this one before kick-off and show what happened.
    Each side described by its last 10 league games (attack v defence shots and SOT, share of shots, SOT per shot,
    corners, fouls; + pressing and xG when Understat is there; + the match odds if given as --hda=H,D,A).
    Nearest k past matches by those numbers (all scaled to the same size), home side v home side."""
    matches = load(db, div)
    use_xg = sum(1 for m in matches if _num(m.get("xgh")) is not None) >= 1500
    names = {m["home"] for m in matches[-400:]} | {m["away"] for m in matches[-400:]}

    def find(name):
        n = name.lower()
        return next((t for t in names if t.lower() == n), None) or next((t for t in names if n in t.lower()), None)
    th, ta = find(home), find(away)
    if not th or not ta:
        return f"team not found ({home} / {away}) - names as football-data spells them, e.g. 'Man City', 'Tottenham'"
    dummy = {kk: 1 for kk in matches[-1]}
    o = [x.strip() for x in odds.split(",")] if odds else []
    dummy.update({"season": "9999", "date": "9999-12-31", "home": th, "away": ta,
                  "ph": o[0] if len(o) == 3 else None, "pd": o[1] if len(o) == 3 else None,
                  "pa": o[2] if len(o) == 3 else None, "avh": None, "avd": None, "ava": None})
    rows = build(matches + [dummy], use_xg)
    pair: dict = {}
    for r in rows:
        pair.setdefault((r["date"], r["team"] if r["side"] == "h" else r["opp"]), {})[r["side"]] = r
    games = [g for g in pair.values() if "h" in g and "a" in g]
    fx = next((g for g in games if g["h"]["date"] == "9999-12-31"), None)
    if not fx:
        return f"not enough recent games on file for {th} / {ta} (need {MIN_PREV}+ each)"
    past = [g for g in games if g["h"]["date"] != "9999-12-31" and g["h"]["gf"] is not None]

    def vec(g):
        h, a = g["h"], g["a"]
        v = [h["shots_b1"], h["sot_b1"], a["shots_b1"], a["sot_b1"], h["t_dom"], a["t_dom"], h["t_acc"], a["t_acc"],
             h["t_corners"], a["t_corners"], h["t_fouls"], a["t_fouls"]]
        if use_xg:
            v += [h["t_ppda"], a["t_ppda"], h["t_xg"], a["t_xg"]]
        return v
    use_odds = fx["h"]["win_p"] is not None
    X = np.array([vec(g) for g in past], float)
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1
    Z = (X - mu) / sd
    z0 = (np.array(vec(fx), float) - mu) / sd
    d = ((Z - z0) ** 2).sum(1)
    if use_odds:  # the market's view of strength counts as much as three of the style numbers
        wp = np.array([g["h"]["win_p"] if g["h"]["win_p"] is not None else np.nan for g in past])
        sdw = np.nanstd(wp) or 0.1
        d = d + 3 * np.nan_to_num(((wp - fx["h"]["win_p"]) / sdw) ** 2, nan=25.0)
    near = [past[i] for i in np.argsort(d)[:k]]
    n = len(near)

    def pct(f):
        return sum(1 for g in near if f(g)) / n

    hw, dr, aw = pct(lambda g: g["h"]["gf"] > g["h"]["ga"]), pct(lambda g: g["h"]["gf"] == g["h"]["ga"]), \
        pct(lambda g: g["h"]["gf"] < g["h"]["ga"])
    out = [f"{th} v {ta} - the {n} most similar past {div} matches (home side like {th} now, away side like {ta} "
           f"now, judged on each side's last {N_PREV} games" + (" + pressing/xG" if use_xg else ", no pressing data")
           + (" + these match odds" if use_odds else "; add --hda=H,D,A (match odds) to match on strength too") + ")",
           f"  this match - {th}: shots {fx['h']['shots_avg']:.1f} SOT {fx['h']['sot_avg']:.1f} share of shots "
           f"{fx['h']['t_dom']:.0%} · {ta}: shots {fx['a']['shots_avg']:.1f} SOT {fx['a']['sot_avg']:.1f} share "
           f"{fx['a']['t_dom']:.0%}" + (f" · {th} win chance {fx['h']['win_p']:.0%}" if use_odds else ""),
           f"  RESULT in those matches: home win {hw:.0%} · draw {dr:.0%} · away win {aw:.0%} · over 2.5 goals "
           f"{pct(lambda g: g['h']['gf'] + g['h']['ga'] > 2.5):.0%} · both scored "
           f"{pct(lambda g: g['h']['gf'] > 0 and g['h']['ga'] > 0):.0%}"]
    for side, nm in (("h", th), ("a", ta)):
        sot = [g[side]["y_sot"] for g in near]
        out.append(f"  {nm}-type SHOTS ON TARGET: average {sum(sot) / n:.1f} · over 3.5 "
                   f"{pct(lambda g: g[side]['y_sot'] > 3.5):.0%} · over 4.5 {pct(lambda g: g[side]['y_sot'] > 4.5):.0%}"
                   f" · over 5.5 {pct(lambda g: g[side]['y_sot'] > 5.5):.0%} · over 6.5 "
                   f"{pct(lambda g: g[side]['y_sot'] > 6.5):.0%} · shots average "
                   f"{sum(g[side]['y_shots'] for g in near) / n:.1f} · fouls average "
                   f"{sum(g[side]['y_fouls'] for g in near) / n:.1f}")
    out.append(f"  {th} WIN + {th} SOT OVER (both together, and the link = together / (win x over)):")
    for line in (3.5, 4.5, 5.5, 6.5):
        po = pct(lambda g: g["h"]["y_sot"] > line)
        pj = pct(lambda g: g["h"]["gf"] > g["h"]["ga"] and g["h"]["y_sot"] > line)
        lift = pj / (hw * po) if hw * po else 0
        out.append(f"     over {line}: together {pj:.0%} -> fair bet builder odds {1 / pj if pj else 0:.2f} · "
                   f"link {lift:.2f}")
    out.append("  closest examples: " + " · ".join(
        f"{g['h']['date'][:7]} {g['h']['team']} {int(g['h']['gf'])}-{int(g['h']['ga'])} {g['a']['team']} "
        f"(SOT {int(g['h']['y_sot'])}-{int(g['a']['y_sot'])})" for g in near[:6]))
    out.append(f"  (with {n} matches every % is about ±{100 * (0.25 / n) ** 0.5:.0f} points - a guide, not exact)")
    return "\n".join(out)
