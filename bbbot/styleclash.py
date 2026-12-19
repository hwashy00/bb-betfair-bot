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
                  f.ph, f.pd, f.pa, f.avh, f.avd, f.ava, x.xgh, x.xga, x.ppdah, x.ppdaa, x.deeph, x.deepa
           FROM fb f LEFT JOIN xg x ON x.div=f.div AND x.date=f.date AND x.home=f.home AND x.away=f.away
           WHERE f.div=? ORDER BY f.date""", (div,)).fetchall()
    keys = ["season", "date", "home", "away", "hg", "ag", "hs", "as", "hst", "ast", "hf", "af", "ph", "pd", "pa",
            "avh", "avd", "ava", "xgh", "xga", "ppdah", "ppdaa", "deeph", "deepa"]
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


def build(matches: list[dict]) -> list[dict]:
    """One row per team per match: the team's stats in the match + pre-match profiles of it and its opponent."""
    hist: dict = defaultdict(lambda: deque(maxlen=N_PREV))
    league = {k: deque(maxlen=380) for k in ("shots", "sot", "fouls")}
    out = []
    for m in matches:
        vals = [_num(m.get(k)) for k in ("hs", "as", "hst", "ast", "hf", "af", "xgh", "xga", "ppdah", "ppdaa",
                                          "deeph", "deepa")]
        if any(v is None for v in vals):
            continue  # needs both football-data stats and Understat tactics
        hs, as_, hst, ast, hf, af, xgh, xga, ppdah, ppdaa, deeph, deepa = vals
        rec = {"h": {"shots": hs, "shots_al": as_, "sot": hst, "sot_al": ast, "fouls": hf, "fdrawn": af,
                     "xg": xgh, "xga": xga, "ppda": ppdah, "deep": deeph, "deep_al": deepa},
               "a": {"shots": as_, "shots_al": hs, "sot": ast, "sot_al": hst, "fouls": af, "fdrawn": hf,
                     "xg": xga, "xga": xgh, "ppda": ppdaa, "deep": deepa, "deep_al": deeph}}
        teams = {"h": m["home"], "a": m["away"]}
        lg = {k: (sum(v) / len(v) if len(v) >= 50 else None) for k, v in league.items()}
        prof = {}
        for s in "ha":
            h_ = hist[teams[s]]
            prof[s] = ({k: sum(x[k] for x in h_) / len(h_) for k in rec[s]} if len(h_) >= MIN_PREV else None)
        if prof["h"] and prof["a"] and all(lg.values()):
            for s, o in (("h", "a"), ("a", "h")):
                t, op = prof[s], prof[o]
                row = {"season": m["season"], "date": m["date"], "team": teams[s], "opp": teams[o], "side": s,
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
                            "clash_xg": t["xg"] * op["xga"]})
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
         "clash_xg": "CLASH: team's xG x opponent's xG allowed", "win_p": "market win chance (Pinnacle)"}


def report(db, div: str = "E0") -> str:
    rows = build(load(db, div))
    if not rows:
        return "no matches with both football-data stats and Understat xG - run fbdl and xgdl first"
    rows_o = [r for r in rows if r["win_p"] is not None]
    tr = [r for r in rows if r["season"] <= TRAIN_TO]
    te = [r for r in rows if r["season"] > TRAIN_TO]
    tro = [r for r in rows_o if r["season"] <= TRAIN_TO]
    teo = [r for r in rows_o if r["season"] > TRAIN_TO]
    seas = sorted({r["season"] for r in rows})
    out = [f"STYLE CLASH TEST 1 - {div} · {len(rows) // 2} matches with stats + xG ({seas[0]}-{seas[-1]}) · "
           f"fitted on {len({r['season'] for r in tr})} seasons to {TRAIN_TO} ({len(tr) // 2} matches), "
           f"BLIND check on {len({r['season'] for r in te})} later seasons ({len(te) // 2} matches)",
           "profiles = each team's previous 10 league games only. Score = average miss per team per match "
           "(lower = better); 'gap closed' = how much of B0's miss each step removes", ""]
    tactic_cols = [c for c in FEATS if c not in ("avg", "b1", "home")]
    for st, label in STATS.items():
        y = np.array([r[f"y_{st}"] for r in te], float)
        yo = np.array([r[f"y_{st}"] for r in teo], float)
        b0 = np.array([r[f"{st}_avg"] for r in te])
        mb1 = fit(tr, st, ["b1", "home"])
        m1 = fit(tr, st, FEATS)
        m2 = fit(tro, st, FEATS + ODDS)
        m1o = fit(tro, st, FEATS)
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
    """Predicted shots / SOT / fouls for an upcoming match from the latest profiles (model M1, fitted on all seasons)."""
    matches = load(db, div)
    rows = build(matches)
    hist: dict = defaultdict(lambda: deque(maxlen=N_PREV))
    for m in matches:
        vals = [_num(m.get(k)) for k in ("hs", "as", "hst", "ast", "hf", "af", "xgh", "xga", "ppdah", "ppdaa",
                                          "deeph", "deepa")]
        if any(v is None for v in vals):
            continue
        hs, as_, hst, ast, hf, af, xgh, xga, ppdah, ppdaa, deeph, deepa = vals
        hist[m["home"]].append({"shots": hs, "shots_al": as_, "sot": hst, "sot_al": ast, "fouls": hf, "fdrawn": af,
                                "xg": xgh, "xga": xga, "ppda": ppdah, "deep": deeph, "deep_al": deepa})
        hist[m["away"]].append({"shots": as_, "shots_al": hs, "sot": ast, "sot_al": hst, "fouls": af, "fdrawn": hf,
                                "xg": xga, "xga": xgh, "ppda": ppdaa, "deep": deepa, "deep_al": deeph})

    def find(name):
        n = name.lower()
        return next((t for t in hist if t.lower() == n), None) or next((t for t in hist if n in t.lower()), None)
    th, ta = find(home), find(away)
    if not th or not ta:
        return f"team not found ({home} / {away}) - names as football-data spells them, e.g. 'Man City', 'Tottenham'"
    recent = rows[-760:]
    lg = {st: sum(r[f"y_{st}"] for r in recent) / len(recent) for st in STATS}
    prof = {t: {k: sum(x[k] for x in hist[t]) / len(hist[t]) for k in hist[t][0]} for t in (th, ta)}
    out = [f"{th} v {ta} - predicted from each side's last {N_PREV} league games (model M1, untested on this match)"]
    for t, o, home_ in ((th, ta, 1.0), (ta, th, 0.0)):
        p, q = prof[t], prof[o]
        row = {"home": home_, "t_xg": p["xg"], "o_xga": q["xga"], "t_ppda": p["ppda"], "o_ppda": q["ppda"],
               "t_deep": p["deep"], "o_deep_al": q["deep_al"], "t_fouls": p["fouls"], "o_fdrawn": q["fdrawn"],
               "clash_press": (1 / p["ppda"]) * (1 / q["ppda"]) * 100, "clash_xg": p["xg"] * q["xga"]}
        bits = []
        for st, label in STATS.items():
            allowed = {"shots": "shots_al", "sot": "sot_al", "fouls": "fdrawn"}[st]
            row[f"{st}_avg"] = p[st]
            row[f"{st}_b1"] = p[st] * q[allowed] / lg[st]
            m1 = fit(rows, st, FEATS)
            bits.append(f"{label} {float(predict(m1, [row], st)[0]):.1f} (own avg {p[st]:.1f})")
        out.append(f"  {t}: " + " · ".join(bits) + f" · presses PPDA {p['ppda']:.1f} · xG {p['xg']:.2f}")
    return "\n".join(out)
