"""Premier League bet builders (Harry, 20 Dec): can we predict 2-3 leg team builders - result / double chance, goals,
BTTS, corners, cards - better than multiplying the legs? The legs of a builder are linked (a big favourite winning, over
2.5 goals and lots of corners tend to come together), and bookies price those links with big margins.

Method ("similar matches"): describe every match BEFORE kick-off by
  fair home / draw chance and fair over-2.5 chance (de-margined Pinnacle closing, else average closing),
  expected total corners and the home side's share (each team's last 10 matches, corners for and against),
  expected cards (teams' last 10, cards for and against) and the referee's card rate (last 20 games).
A builder's chance = how often that exact combination landed in the K most similar EARLIER matches (all leagues),
smoothed towards the independent estimate. Independent = the same neighbours' single-leg rates multiplied.

Honest test: every 2- and 3-leg builder (legs from different groups) in Premier League seasons from TEST_FROM,
using only matches before each season. Log loss / Brier (lower = better), calibration by predicted chance, and the
combinations where multiplying the legs is most wrong."""
from __future__ import annotations

import math
from collections import defaultdict, deque
from itertools import combinations

import numpy as np

from .devig import power
from .football import connect

K = 400
SMOOTH = 20
MIN_HIST = 5
TEST_LEAGUE = "E0"
TEST_FROM = "2122"

# (group, name, settle(fthg, ftag, corners, cards) -> bool)
LEGS = [("result", "home win", lambda h, a, c, k: h > a), ("result", "draw", lambda h, a, c, k: h == a),
        ("result", "away win", lambda h, a, c, k: h < a), ("result", "home or draw", lambda h, a, c, k: h >= a),
        ("result", "away or draw", lambda h, a, c, k: h <= a), ("result", "no draw", lambda h, a, c, k: h != a)]
for ln in (1.5, 2.5, 3.5):
    LEGS += [("goals", f"over {ln} goals", lambda h, a, c, k, ln=ln: h + a > ln),
             ("goals", f"under {ln} goals", lambda h, a, c, k, ln=ln: h + a < ln)]
LEGS += [("btts", "BTTS yes", lambda h, a, c, k: h > 0 and a > 0),
         ("btts", "BTTS no", lambda h, a, c, k: h == 0 or a == 0)]
for ln in (8.5, 9.5, 10.5, 11.5):
    LEGS += [("corners", f"over {ln} corners", lambda h, a, c, k, ln=ln: c > ln),
             ("corners", f"under {ln} corners", lambda h, a, c, k, ln=ln: c < ln)]
for ln in (2.5, 3.5, 4.5, 5.5):
    LEGS += [("cards", f"over {ln} cards", lambda h, a, c, k, ln=ln: k > ln),
             ("cards", f"under {ln} cards", lambda h, a, c, k, ln=ln: k < ln)]
NL = len(LEGS)
GROUP = [g for g, _, _ in LEGS]
SCORE_GROUPS = {"result", "goals", "btts"}


def possible(legs) -> bool:
    """Can these legs all land together? Score legs are checked over every scoreline (corners/cards are free)."""
    sc = [i for i in legs if GROUP[i] in SCORE_GROUPS]
    return any(all(LEGS[i][2](h, a, 10, 4) for i in sc) for h in range(10) for a in range(10))


PAIRS = [(i, j) for i, j in combinations(range(NL), 2) if GROUP[i] != GROUP[j] and possible((i, j))]
TRIPLES = [(i, j, m) for i, j, m in combinations(range(NL), 3)
           if len({GROUP[i], GROUP[j], GROUP[m]}) == 3 and possible((i, j, m))]
BANDS = (0.05, 0.10, 0.20, 0.35, 0.50, 1.01)


def _fair3(r):
    for p in ("pc", "avc", "p", "av"):
        h, d, a = r.get(f"{p}h"), r.get(f"{p}d"), r.get(f"{p}a")
        if h and d and a and min(h, d, a) > 1:
            return power([h, d, a])
    return None


def _fair_ou(r):
    for p in ("pc", "avc", "p", "av"):
        o, u = r.get(f"{p}o"), r.get(f"{p}u")
        if o and u and min(o, u) > 1:
            return power([o, u])[0]
    return None


def load(db, keep: dict | None = None):
    """-> (meta list (div, season, date, home, away), features X, outcomes O (n x NL bool)).
    keep: filled with the rolling team / referee / league state after the last match (for upcoming fixtures)."""
    cols = ["div", "season", "date", "home", "away", "fthg", "ftag", "hc", "ac", "hy", "ay", "hr", "ar", "referee",
            "pch", "pcd", "pca", "avch", "avcd", "avca", "ph", "pd", "pa", "avh", "avd", "ava",
            "pco", "pcu", "avco", "avcu", "po", "pu", "avo", "avu"]
    have = {c[1] for c in db.execute("PRAGMA table_info(fb)")}
    sel = ", ".join(f'"{c}"' if c in have else "NULL" for c in cols)
    q = f"SELECT {sel} FROM fb WHERE fthg IS NOT NULL ORDER BY date"
    team = defaultdict(lambda: deque(maxlen=10))   # (div, team) -> (corners for, against, cards for, against)
    ref = defaultdict(lambda: deque(maxlen=20))    # referee -> total cards
    lg_cards = defaultdict(lambda: deque(maxlen=200))
    meta, X, O = [], [], []
    for row in db.execute(q):
        r = dict(zip(cols, row))
        hc, ac = r["hc"], r["ac"]
        cards = None
        if r["hy"] is not None and r["ay"] is not None:
            cards = r["hy"] + r["ay"] + (r["hr"] or 0) + (r["ar"] or 0)
        th, ta = team[(r["div"], r["home"])], team[(r["div"], r["away"])]
        f3, fo = _fair3(r), _fair_ou(r)
        rf = (r["referee"] or "").strip()
        if (hc is not None and ac is not None and cards is not None and f3 and fo
                and len(th) >= MIN_HIST and len(ta) >= MIN_HIST):
            h_cf = sum(x[0] for x in th) / len(th)
            h_ca = sum(x[1] for x in th) / len(th)
            a_cf = sum(x[0] for x in ta) / len(ta)
            a_ca = sum(x[1] for x in ta) / len(ta)
            exp_h, exp_a = (h_cf + a_ca) / 2, (a_cf + h_ca) / 2
            exp_k = (sum(x[2] + x[3] for x in th) / len(th) + sum(x[2] + x[3] for x in ta) / len(ta)) / 2
            lgk = lg_cards[r["div"]]
            base = sum(lgk) / len(lgk) if lgk else exp_k
            rk = (sum(ref[rf]) / len(ref[rf])) if (rf and len(ref[rf]) >= 5) else base
            X.append([f3[0], f3[1], fo, exp_h + exp_a, exp_h / max(exp_h + exp_a, 1e-9), exp_k, rk])
            h, a, c = r["fthg"], r["ftag"], hc + ac
            O.append([bool(fn(h, a, c, cards)) for _, _, fn in LEGS])
            meta.append((r["div"], r["season"], r["date"], r["home"], r["away"]))
        if hc is not None and ac is not None and cards is not None:
            hk = r["hy"] + (r["hr"] or 0)
            ak = r["ay"] + (r["ar"] or 0)
            th.append((hc, ac, hk, ak))
            ta.append((ac, hc, ak, hk))
            if rf:
                ref[rf].append(cards)
            lg_cards[r["div"]].append(cards)
    if keep is not None:
        keep.update(team=team, ref=ref, lg_cards=lg_cards)
    return meta, np.array(X, dtype=float), np.array(O, dtype=np.float32)


def features_for(keep, div, home, away, f3, fo, referee=None):
    """Feature vector for an upcoming match from the rolling state (None if a team has too little history)."""
    th, ta = keep["team"].get((div, home)), keep["team"].get((div, away))
    if not th or not ta or len(th) < MIN_HIST or len(ta) < MIN_HIST:
        return None
    h_cf = sum(x[0] for x in th) / len(th)
    h_ca = sum(x[1] for x in th) / len(th)
    a_cf = sum(x[0] for x in ta) / len(ta)
    a_ca = sum(x[1] for x in ta) / len(ta)
    exp_h, exp_a = (h_cf + a_ca) / 2, (a_cf + h_ca) / 2
    exp_k = (sum(x[2] + x[3] for x in th) / len(th) + sum(x[2] + x[3] for x in ta) / len(ta)) / 2
    lgk = keep["lg_cards"].get(div)
    base = sum(lgk) / len(lgk) if lgk else exp_k
    rf = keep["ref"].get(referee) if referee else None
    rk = sum(rf) / len(rf) if rf and len(rf) >= 5 else base
    return [f3[0], f3[1], fo, exp_h + exp_a, exp_h / max(exp_h + exp_a, 1e-9), exp_k, rk], (exp_h, exp_a, exp_k)


ALIAS = {"man utd": "Man United", "nottm forest": "Nott'm Forest", "nottingham forest": "Nott'm Forest",
         "sheff utd": "Sheffield United", "spurs": "Tottenham", "wolverhampton": "Wolves", "newcastle utd": "Newcastle",
         "west ham utd": "West Ham", "brighton and hove albion": "Brighton", "leeds utd": "Leeds"}


def fd_name(name, known):
    """Betfair team name -> football-data name."""
    import difflib
    n = name.strip()
    if n.lower() in ALIAS:
        return ALIAS[n.lower()]
    if n in known:
        return n
    m = difflib.get_close_matches(n, list(known), n=1, cutoff=0.6)
    return m[0] if m else None


def leg_index(text):
    """'home win, over 2.5 goals, over 9.5 corners' -> leg indexes (None for any not understood)."""
    names = {nm.lower(): i for i, (_, nm, _) in enumerate(LEGS)}
    out = []
    for part in text.split(","):
        t = " ".join(part.strip().lower().split())
        t = t.replace("btts", "btts").replace("o2.5", "over 2.5 goals")
        out.append(names.get(t) if t in names else names.get(t.replace("btts", "BTTS".lower())))
    return out


def single_corner_mean(single):
    """Expected total corners implied by the similar matches' over/under 8.5-11.5 corner rates."""
    nm = {n: i for i, (_, n, _) in enumerate(LEGS)}
    lines = [(ln, single[nm[f"over {ln} corners"]]) for ln in (8.5, 9.5, 10.5, 11.5)]
    best, err = 10.0, 9e9
    for lam10 in range(60, 160):
        lam = lam10 / 10
        e = 0.0
        for ln, p in lines:
            k = int(ln + 0.5)
            q = 1 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k))
            e += (q - p) ** 2
        if e < err:
            best, err = lam, e
    return best


def anchored(single, f3, fo):
    """Single-leg chances: result legs and over/under 2.5 from this match's own fair prices, the rest (other goal
    lines, BTTS, corners, cards) from the similar matches - goal lines/BTTS scaled to agree with this match's O2.5."""
    a = np.array(single, dtype=float)
    h, d, aw = f3
    nm = {n: i for i, (_, n, _) in enumerate(LEGS)}
    for n, v in (("home win", h), ("draw", d), ("away win", aw), ("home or draw", h + d), ("away or draw", aw + d),
                 ("no draw", h + aw), ("over 2.5 goals", fo), ("under 2.5 goals", 1 - fo)):
        a[nm[n]] = v
    # other goal lines: shift by how far the neighbours' over 2.5 was from this match's
    shift = fo - single[nm["over 2.5 goals"]]
    for ln in ("1.5", "3.5"):
        o = min(max(single[nm[f"over {ln} goals"]] + shift * (0.6 if ln == "1.5" else 0.8), 0.01), 0.99)
        a[nm[f"over {ln} goals"]], a[nm[f"under {ln} goals"]] = o, 1 - o
    b = min(max(single[nm["BTTS yes"]] + shift * 0.7, 0.01), 0.99)
    a[nm["BTTS yes"]], a[nm["BTTS no"]] = b, 1 - b
    return a


def check(db, fixtures, legs_text=None, match_q=None, k=K) -> str:
    """fixtures: [(home, away, kickoff, (fair h, d, a), fair over 2.5)] -> chances for the common legs per match, or
    one builder's chance + fair odds for the chosen match."""
    keep = {}
    meta, X, O = load(db, keep)
    sd = X.std(0) + 1e-9
    known = {t for (d, t) in keep["team"] if d == TEST_LEAGUE}
    out = []
    for home, away, ko, f3, fo in fixtures:
        if match_q and match_q.lower() not in f"{home} {away}".lower():
            continue
        h, a = fd_name(home, known), fd_name(away, known)
        ff = features_for(keep, TEST_LEAGUE, h, a, f3, fo) if h and a else None
        if not ff:
            out.append(f"{home} v {away}: not enough history for {home if not h else away}")
            continue
        x, (eh, ea, ek) = ff
        single, pair, trip, kk = predict(X, O, np.array(x), sd, k)
        anchor = anchored(single, f3, fo)
        out.append(f"⚽ {home} v {away} {ko} · fair H {f3[0]:.0%} D {f3[1]:.0%} A {f3[2]:.0%} · O2.5 {fo:.0%} · "
                   f"exp corners {eh + ea:.1f} · exp cards {ek:.1f}")
        # team corners: recent for/against rates, tilted by how one-sided the price is (favourites win more corners)
        tilt = (f3[0] - f3[2]) * 0.35
        sh = min(max(eh / max(eh + ea, 1e-9) + tilt * 0.5, 0.2), 0.8)
        tot = single_corner_mean(single)
        ch, ca = tot * sh, tot * (1 - sh)

        def tpo(lam, ln):
            k = int(ln + 0.5)
            return 1 - sum(math.exp(-lam) * lam ** i / math.factorial(i) for i in range(k))
        out.append(f"   team corners (approx): {home} {ch:.1f} → " +
                   " · ".join(f"o{ln} {1 / max(tpo(ch, ln), 1e-6):.2f}" for ln in (3.5, 4.5, 5.5, 6.5)) +
                   f" | {away} {ca:.1f} → " +
                   " · ".join(f"o{ln} {1 / max(tpo(ca, ln), 1e-6):.2f}" for ln in (2.5, 3.5, 4.5, 5.5)))
        if legs_text:
            ix = leg_index(legs_text)
            if None in ix:
                bad = [p.strip() for p, i in zip(legs_text.split(","), ix) if i is None]
                out.append(f"   didn't understand: {', '.join(bad)} - use the leg names below")
                out.append("   legs: " + ", ".join(nm for _, nm, _ in LEGS))
                continue
            if not possible(ix):
                out.append("   those legs can't all land together")
                continue
            ind = float(np.prod([anchor[i] for i in ix]))
            nn_ind = float(np.prod([single[i] for i in ix]))
            if len(ix) == 1:
                joint = single[ix[0]]
            elif len(ix) == 2:
                joint = pair[ix[0], ix[1]]
            elif len(ix) == 3:
                joint = trip[ix[0], ix[1], ix[2]]
            else:
                idx = np.argpartition((((X - np.array(x)) / sd) ** 2).sum(1), k)[:k]
                joint = float(np.prod(O[idx][:, ix], axis=1).mean())
            # the similar matches give the LINK between the legs (joint / their own legs multiplied); the legs
            # themselves come from this match's prices where we have them (result, over/under 2.5)
            lift = ((joint * kk + SMOOTH * nn_ind) / (kk + SMOOTH)) / max(nn_ind, 1e-9)
            p = min(ind * lift, 0.99)
            out.append(f"   {' + '.join(LEGS[i][1] for i in ix)}")
            out.append(f"   true chance {p:.1%} · FAIR ODDS {1 / max(p, 1e-6):.2f} (legs multiplied {ind:.1%})")
            out.append("   bookie price above fair odds = the free bet keeps more of its value")
        else:
            for g in ("result", "goals", "btts", "corners", "cards"):
                cells = [f"{nm} {1 / max(anchor[i], 1e-6):.2f}" for i, (gg, nm, _) in enumerate(LEGS) if gg == g]
                out.append(f"   {g}: " + " · ".join(cells))
        out.append("")
    return "\n".join(out).rstrip() or "no Premier League matches found"


PL_COMPETITION_ID = "10932509"  # Betfair's English Premier League


def betfair_fixtures(bf, hours=30, competition="English Premier League"):
    """Upcoming PL matches from Betfair: fair 1X2 (from MATCH_ODDS) and fair over 2.5 (OVER_UNDER_25), mid prices."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    comp_ids = [PL_COMPETITION_ID]
    try:  # look the id up by name, in case Betfair ever changes it
        comps = bf.client.betting.list_competitions(filter={"eventTypeIds": ["1"]}, lightweight=True) or []
        found = [c["competition"]["id"] for c in comps if (c.get("competition") or {}).get("name") == competition]
        comp_ids = found or comp_ids
    except Exception:  # noqa: BLE001
        pass
    flt = {"eventTypeIds": ["1"], "competitionIds": comp_ids, "marketTypeCodes": ["MATCH_ODDS", "OVER_UNDER_25"],
           "marketStartTime": {"from": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                               "to": (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")}}
    cats = bf.client.betting.list_market_catalogue(
        filter=flt, market_projection=["COMPETITION", "EVENT", "MARKET_START_TIME", "RUNNER_DESCRIPTION",
                                       "MARKET_DESCRIPTION"], max_results=200, lightweight=True) or []
    cats = [c for c in cats if (c.get("competition") or {}).get("name") == competition]
    ids = [c["marketId"] for c in cats]
    books = {}
    for i in range(0, len(ids), 20):
        for b in bf.client.betting.list_market_book(
                market_ids=ids[i:i + 20], price_projection={"priceData": ["EX_BEST_OFFERS"]}, lightweight=True) or []:
            books[b["marketId"]] = b

    def mid(r):
        ex = r.get("ex") or {}
        bk = (ex.get("availableToBack") or [{}])[0].get("price")
        ly = (ex.get("availableToLay") or [{}])[0].get("price")
        if bk and ly:
            return (bk + ly) / 2
        return bk or ly or r.get("lastPriceTraded")
    ev = {}
    for c in cats:
        e = c["event"]["id"]
        d = ev.setdefault(e, {"name": c["event"]["name"], "ko": c.get("marketStartTime", "")})
        b = books.get(c["marketId"])
        if not b:
            continue
        pr = {r["selectionId"]: mid(r) for r in b.get("runners") or []}
        names = {r["selectionId"]: r.get("runnerName", "") for r in c.get("runners") or []}
        srt = {r["selectionId"]: r.get("sortPriority", 9) for r in c.get("runners") or []}
        mt = (c.get("description") or {}).get("marketType")
        if mt == "MATCH_ODDS":
            sel = sorted(pr, key=lambda s: srt.get(s, 9))
            if len(sel) == 3 and all(pr[s] for s in sel):
                d["home"], d["away"] = names[sel[0]], names[sel[1]]
                d["p3"] = (pr[sel[0]], pr[sel[2]], pr[sel[1]])  # home, draw, away
        elif mt == "OVER_UNDER_25":
            ov = [s for s in pr if "Over" in names.get(s, "")]
            un = [s for s in pr if "Under" in names.get(s, "")]
            if ov and un and pr[ov[0]] and pr[un[0]]:
                d["ou"] = (pr[ov[0]], pr[un[0]])
    out = []
    for d in sorted(ev.values(), key=lambda d: d["ko"]):
        if "p3" in d and "ou" in d:
            out.append((d["home"], d["away"], d["ko"][11:16] + " UTC", tuple(power(list(d["p3"]))),
                        power(list(d["ou"]))[0]))
    return out


def predict(Xtr, Otr, x, sd, k=K):
    """K nearest earlier matches -> (single-leg rates, pair matrix, triple tensor flattened over the neighbours)."""
    d = (((Xtr - x) / sd) ** 2).sum(1)
    idx = np.argpartition(d, min(k, len(d) - 1))[:k]
    N = Otr[idx]
    single = N.mean(0)
    pair = (N.T @ N) / len(N)
    trip = ((N[:, :, None] * N[:, None, :]).reshape(len(N), NL * NL).T @ N).reshape(NL, NL, NL) / len(N)
    return single, pair, trip, len(N)


def run(path: str) -> str:
    db = connect(path)
    meta, X, O = load(db)
    if not len(X):
        return "⚽ BET BUILDERS: no matches with corners, cards and prices"
    seasons = sorted({m[1] for m in meta if m[0] == TEST_LEAGUE and m[1] >= TEST_FROM})
    idx = {2: np.array(PAIRS), 3: np.array(TRIPLES)}
    nb = len(BANDS)
    acc = {n: {meth: {"ll": 0.0, "br": 0.0, "n": 0, "cp": np.zeros(nb), "ch": np.zeros(nb), "cn": np.zeros(nb)}
               for meth in ("ind", "nn")} for n in (2, 3)}
    cmb = {n: {"n": 0, "ind": np.zeros(len(idx[n])), "nn": np.zeros(len(idx[n])), "hit": np.zeros(len(idx[n]))}
           for n in (2, 3)}
    n_test = 0
    for s in seasons:
        first = min(m[2] for m in meta if m[1] == s and m[0] == TEST_LEAGUE)
        tr = np.array([m[2] < first for m in meta])
        te = np.array([m[0] == TEST_LEAGUE and m[1] == s for m in meta])
        if tr.sum() < 5 * K or not te.any():
            continue
        Xtr, Otr = X[tr], O[tr]
        sd = Xtr.std(0) + 1e-9
        for i in np.where(te)[0]:
            n_test += 1
            single, pair, trip, kk = predict(Xtr, Otr, X[i], sd)
            o = O[i]
            for n in (2, 3):
                I = idx[n]
                if n == 2:
                    ind = single[I[:, 0]] * single[I[:, 1]]
                    joint = pair[I[:, 0], I[:, 1]]
                    hit = o[I[:, 0]] * o[I[:, 1]]
                else:
                    ind = single[I[:, 0]] * single[I[:, 1]] * single[I[:, 2]]
                    joint = trip[I[:, 0], I[:, 1], I[:, 2]]
                    hit = o[I[:, 0]] * o[I[:, 1]] * o[I[:, 2]]
                nn = (joint * kk + SMOOTH * ind) / (kk + SMOOTH)
                for meth, p in (("ind", ind), ("nn", nn)):
                    p = np.clip(p, 1e-4, 1 - 1e-4)
                    a = acc[n][meth]
                    a["ll"] += float(-(hit * np.log(p) + (1 - hit) * np.log(1 - p)).sum())
                    a["br"] += float(((p - hit) ** 2).sum())
                    a["n"] += len(p)
                    band = np.searchsorted(BANDS, p, side="right")
                    a["cp"] += np.bincount(band, weights=p, minlength=nb)[:nb]
                    a["ch"] += np.bincount(band, weights=hit, minlength=nb)[:nb]
                    a["cn"] += np.bincount(band, minlength=nb)[:nb]
                c = cmb[n]
                c["n"] += 1
                c["ind"] += ind
                c["nn"] += nn
                c["hit"] += hit
    if not n_test:
        return "⚽ BET BUILDERS: no Premier League test seasons with enough earlier matches"
    out = [f"⚽ BET BUILDERS · Premier League {seasons[0][:2]}/{seasons[0][2:]} on, {n_test} matches never seen by the "
           f"model · {len(PAIRS)} 2-leg + {len(TRIPLES)} 3-leg builders per match",
           f"'similar' = how often the combo landed in the {K} most similar earlier matches (any league); "
           "'multiply' = the legs' chances multiplied", ""]
    labels = ["<5%", "5-10%", "10-20%", "20-35%", "35-50%", "50%+"]
    for n in (2, 3):
        a, b = acc[n]["ind"], acc[n]["nn"]
        out.append(f"{n}-LEG BUILDERS ({a['n']} predictions)")
        out.append(f"   log loss  multiply {a['ll'] / a['n']:.4f} · similar {b['ll'] / b['n']:.4f}   (lower = better)")
        out.append(f"   Brier     multiply {a['br'] / a['n']:.4f} · similar {b['br'] / b['n']:.4f}")
        out.append("   predicted   multiply: said -> landed      similar: said -> landed")
        for j, lab in enumerate(labels):
            cells = []
            for meth in ("ind", "nn"):
                x = acc[n][meth]
                cells.append(f"{x['cp'][j] / x['cn'][j]:5.1%} -> {x['ch'][j] / x['cn'][j]:5.1%} n{int(x['cn'][j]):<7}"
                             if x["cn"][j] else "-")
            out.append(f"   {lab:7}     {cells[0]:26} {cells[1]}")
        out.append("")
    names = [nm for _, nm, _ in LEGS]
    rows = []
    for n in (2, 3):
        c = cmb[n]
        for j, comb in enumerate(idx[n]):
            si, sn, act = c["ind"][j] / c["n"], c["nn"][j] / c["n"], c["hit"][j] / c["n"]
            if si < 0.03:
                continue
            se = math.sqrt(max(act * (1 - act), 1e-9) / c["n"])
            rows.append(((act - si) / se, " + ".join(names[x] for x in comb), si, sn, act, c["n"]))
    rows.sort(key=lambda r: -abs(r[0]))
    out.append("WHERE MULTIPLYING IS MOST WRONG (avg chance per match · landed · n test matches)")
    for z, nm, si, sn, act, n in rows[:15]:
        out.append(f"   {nm}: multiply {si:.1%} · similar {sn:.1%} · landed {act:.1%} (n{n})")
    return "\n".join(out)
