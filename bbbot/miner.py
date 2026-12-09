"""Angle miner: tests every factor, and every PAIR of factors, against the market in three separate periods.

An angle only survives if it beats horses at the SAME PRICE in 2016-19, 2020-23 AND 2024-26, with enough runners
in each, and strongly overall. Then the same search is run on SHUFFLED results (winners drawn from the market's
own prices, so no real edge exists): the number of "angles" found there is what luck alone produces.

Memory: runners x factor tokens are kept as one flat integer array; the pair tables are built in chunks with numpy.
"""
from __future__ import annotations

import json
import math
import time
from array import array
from datetime import date
from pathlib import Path

import numpy as np

PERIODS = ("2016-19", "2020-23", "2024-26")
BANDS = (3.0, 5.0, 10.0, 20.0, 50.0)
RULES = {"min_period_n": 80, "min_n": 300, "period_ae": 1.03, "ae": 1.10, "z": 3.0,
         "neg_period_ae": 0.97, "neg_ae": 0.88, "neg_z": -3.0}


def _period(day: str) -> int:
    return 0 if day < "2020-01-01" else 1 if day < "2024-01-01" else 2


def _going_fine(g) -> str:
    g = str(g or "").lower()
    if "heavy" in g:
        return "heavy"
    if "soft" in g:
        return "good to soft" if "good" in g else "soft"
    if "firm" in g:
        return "good to firm" if "good" in g else "firm"
    return "good" if "good" in g else "?"


def _ctx(r: dict, price: float, c: str) -> dict:
    """Race-context 'factors' so the miner can find angles WITHIN a type of race, track, ground, trip,
    age, month or price range."""
    from .factors import _class_band

    cls = "Ireland" if r.get("region") == "IRE" else _class_band(r.get("cls"))
    fld = r.get("field") or 0
    dist = r.get("dist") or 0
    age = r.get("age")
    day = str(r.get("date") or "")
    out = {
        "race: class": f"{cls} {'handicap' if r.get('hcap') else 'non-handicap'}",
        "race: type": r.get("rtype") or c,
        "race: field": "≤7" if fld <= 7 else "8-11" if fld <= 11 else "12-15" if fld <= 15 else "16+",
        "race: course": r.get("course") or None,
        "race: going": _going_fine(r.get("going")),
        "race: trip": None if not dist else "≤2m1" if dist <= 17.5 else "2m2-2m5" if dist <= 21.5
        else "2m6-3m1" if dist <= 25.5 else "3m2+",
        "age": None if not age else ("10+" if age >= 10 else str(int(age))),
        "month": day[5:7] or None,
        "price": "<3" if price < 3 else "3-5" if price < 5 else "5-10" if price < 10 else "10-20" if price < 20 else "20+",
    }
    return {k: v for k, v in out.items() if v is not None}


class Data:
    """Every runner: period, race, price, won, and the list of factor tokens ('factor = value') it has."""

    def __init__(self):
        self.names: list[str] = []
        self._ids: dict[str, int] = {}
        self.flat = array("I")
        self.offs = array("Q", [0])
        self.per = array("b")
        self.price = array("d")
        self.won = array("b")
        self.race = array("I")
        self._races: dict = {}

    def add(self, tokens: dict, price: float, won: bool, day: str, race_id) -> None:
        for k, v in tokens.items():
            if v is None or v == "?":  # "unknown" (missing class/going data) is a data gap, not an angle
                continue
            key = f"{k} = {v}"
            i = self._ids.get(key)
            if i is None:
                i = self._ids[key] = len(self.names)
                self.names.append(key)
            self.flat.append(i)
        self.offs.append(len(self.flat))
        self.per.append(_period(day))
        self.price.append(price)
        self.won.append(1 if won else 0)
        self.race.append(self._races.setdefault(race_id, len(self._races)))

    def arrays(self):
        return (np.frombuffer(self.flat, dtype=np.uint32).astype(np.int64), np.frombuffer(self.offs, dtype=np.uint64).astype(np.int64),
                np.frombuffer(self.per, dtype=np.int8), np.frombuffer(self.price, dtype=np.float64),
                np.frombuffer(self.won, dtype=np.int8).astype(np.float64), np.frombuffer(self.race, dtype=np.uint32))


def collect(hist, only=None) -> Data:
    """only(r) -> bool keeps a subset of races, e.g. Class 3 handicaps."""
    from .factors import target_rows

    d = Data()
    for f, price, won, day, c, rid, r in target_rows(hist, with_row=True, era=("2016-01-01", "2023-12-31"),
                                                     bsp_from="2024-01-01"):
        if only and not only(r):
            continue
        f = dict(f)
        f.update(_ctx(r, price, c))
        d.add(f, price, won, day, rid)
    return d


def _band(price: np.ndarray) -> np.ndarray:
    return np.searchsorted(np.array(BANDS), price, side="right")


def _adj_expected(p: np.ndarray, band: np.ndarray, won: np.ndarray) -> np.ndarray:
    """Expected wins per runner if it were an average horse AT ITS PRICE in this period (removes the
    favourite-longshot bias and any survivor bias of the period)."""
    w = np.bincount(band, weights=won, minlength=len(BANDS) + 1)
    e = np.bincount(band, weights=p, minlength=len(BANDS) + 1)
    rate = np.where(e > 0, w / np.maximum(e, 1e-9), 1.0)
    return p * rate[band]


def simulate_wins(p: np.ndarray, race: np.ndarray, rng) -> np.ndarray:
    """One winner per race, drawn with the market's own probabilities (Gumbel-max trick)."""
    key = np.log(p) - np.log(-np.log(rng.random(len(p))))
    order = np.lexsort((-key, race))
    rs = race[order]
    first = np.ones(len(rs), dtype=bool)
    first[1:] = rs[1:] != rs[:-1]
    out = np.zeros(len(p))
    out[order[first]] = 1.0
    return out


def _tables(cols: np.ndarray, rows: np.ndarray, nrun: int, T: int, weights: dict, chunk: int = 20000) -> dict:
    """For every pair of tokens (i, j): sum of each weight over runners having both. Diagonal = single token."""
    out = {k: np.zeros((T, T)) for k in weights}
    for s in range(0, nrun, chunk):
        e = min(nrun, s + chunk)
        lo, hi = np.searchsorted(rows, s), np.searchsorted(rows, e)
        X = np.zeros((e - s, T), dtype=np.float32)
        X[rows[lo:hi] - s, cols[lo:hi]] = 1.0
        for k, w in weights.items():
            out[k] += ((X * w[s:e, None].astype(np.float32)).T @ X).astype(np.float64)
    return out


def _tables3(cols: np.ndarray, rows: np.ndarray, nrun: int, T: int, I: np.ndarray, J: np.ndarray,
             weights: dict, chunk: int = 20000) -> dict:
    """For every seed pair q = (I[q], J[q]) and every token k: sum of each weight over runners having all three."""
    K = len(I)
    out = {k: np.zeros((T, K)) for k in weights}
    if K == 0:
        return out
    for s in range(0, nrun, chunk):
        e = min(nrun, s + chunk)
        lo, hi = np.searchsorted(rows, s), np.searchsorted(rows, e)
        X = np.zeros((e - s, T), dtype=np.float32)
        X[rows[lo:hi] - s, cols[lo:hi]] = 1.0
        P = X[:, I] * X[:, J]
        for k, w in weights.items():
            out[k] += ((X * w[s:e, None].astype(np.float32)).T @ P).astype(np.float64)
    return out


def _pooled(tab: list[dict]):
    n = np.stack([t["n"] for t in tab])
    w = np.stack([t["w"] for t in tab])
    e = np.stack([t["e"] for t in tab])
    v = np.stack([t["v"] for t in tab])
    with np.errstate(divide="ignore", invalid="ignore"):
        ae = np.where(e > 0, w / e, 0.0)
        N, W, E, V = n.sum(0), w.sum(0), e.sum(0), v.sum(0)
        AE = np.where(E > 0, W / E, 0.0)
        Z = np.where(V > 0, (W - E) / np.sqrt(V), 0.0)
    return n, ae, N, AE, Z


def _passes(n, ae, N, AE, Z, rules: dict, extra_mask):
    enough = (n >= rules["min_period_n"]).all(0) & (N >= rules["min_n"]) & extra_mask
    pos = enough & (ae >= rules["period_ae"]).all(0) & (AE >= rules["ae"]) & (Z >= rules["z"])
    neg = enough & (ae <= rules["neg_period_ae"]).all(0) & (AE <= rules["neg_ae"]) & (Z <= rules["neg_z"])
    return pos, neg


def mine(d: Data, rules: dict = RULES, shuffles: int = 2, seed: int = 7, max_tokens: int = 1500,
         seeds: int = 400) -> dict:
    """Singles + pairs of every factor value, then triples grown from the `seeds` most promising pairs.
    The WHOLE search (including choosing the seed pairs) is repeated on shuffled results for the luck count."""
    flat, offs, per, price, won, race = d.arrays()
    nrun = len(per)
    p = 1.0 / price
    band = _band(price)
    run_of = np.repeat(np.arange(nrun), np.diff(offs))
    # a token with < min_period_n runners in any period can't be part of a survivor, so this cut loses nothing
    cnt = np.stack([np.bincount(flat[per[run_of] == k], minlength=len(d.names)) for k in range(3)])
    keep = np.where((cnt >= rules["min_period_n"]).all(0))[0]
    if len(keep) > max_tokens:
        keep = keep[np.argsort(-cnt[:, keep].min(0))[:max_tokens]]
    T = len(keep)
    remap = np.full(len(d.names), -1)
    remap[keep] = np.arange(T)
    names = [d.names[i] for i in keep]
    sel = remap[flat] >= 0
    t_cols, t_rows = remap[flat][sel], run_of[sel]
    capped = price <= 50
    pl = np.where(capped, np.where(won > 0, (price - 1) * 0.98, -1.0), 0.0)
    groups = []
    for k in range(3):
        idx = np.where(per == k)[0]
        pos = np.full(nrun, -1)
        pos[idx] = np.arange(len(idx))
        rm = per[t_rows] == k
        groups.append((idx, pos[t_rows[rm]], t_cols[rm]))

    def search(wins: np.ndarray, real: bool) -> dict:
        wts_all, pair_tab = [], []
        for idx, rows_k, cols_k in groups:
            ea = _adj_expected(p[idx], band[idx], wins[idx])
            wts = {"n": np.ones(len(idx)), "w": wins[idx], "e": ea, "v": ea * (1 - np.clip(ea, 0, 0.99))}
            if real:
                wts.update({"pl": pl[idx], "cn": capped[idx].astype(np.float64)})
            wts_all.append(wts)
            pair_tab.append(_tables(cols_k, rows_k, len(idx), T, wts))
        n, ae, N, AE, Z = _pooled(pair_tab)
        single = np.diag(N)
        upper = np.triu(np.ones((T, T), dtype=bool))
        newinfo = np.eye(T, dtype=bool) | (N < 0.85 * np.minimum(single[:, None], single[None, :]))
        ppos, pneg = _passes(n, ae, N, AE, Z, rules, upper & newinfo)
        # seed pairs for triples: big enough to split again, already leaning the right way in every period
        cand = np.triu(np.ones((T, T), dtype=bool), 1) & (n >= 2 * rules["min_period_n"]).all(0) \
            & (ae >= 1.0).all(0) & (AE >= 1.05)
        ci, cj = np.where(cand)
        order = np.argsort(-Z[ci, cj])[:seeds]
        I, J = ci[order], cj[order]
        trip_tab = [_tables3(cols_k, rows_k, len(idx), T, I, J, wts_all[k])
                    for k, (idx, rows_k, cols_k) in enumerate(groups)]
        n3, ae3, N3, AE3, Z3 = _pooled(trip_tab)
        kk = np.arange(T)[:, None]
        if len(I):
            base3 = np.minimum(np.minimum(N[I, J][None, :], N[kk, I[None, :]]), N[kk, J[None, :]])
            new3 = (N3 < 0.85 * base3) & (kk != I[None, :]) & (kk != J[None, :])
        else:
            new3 = np.zeros((T, 0), dtype=bool)
        tpos, _ = _passes(n3, ae3, N3, AE3, Z3, rules, new3)
        uniq: dict = {}  # the same triple can grow from any of its three pairs: count it once
        for k, q in zip(*np.where(tpos)):
            key = tuple(sorted((int(I[q]), int(J[q]), int(k))))
            if key not in uniq or Z3[k, q] > uniq[key][1]:
                uniq[key] = (int(k), float(Z3[k, q]), int(q))
        out = {"pairs": int(ppos.sum()), "triples": len(uniq),
               "tests": int(((n >= rules["min_period_n"]).all(0) & upper & newinfo).sum()),
               "tests3": int(((n3 >= rules["min_period_n"]).all(0) & new3).sum())}
        if not real:
            return out

        def row(per_n, per_ae, tot_n, tot_ae, z, plv, cnv, toks, sign):
            return {"toks": [int(t) for t in toks], "n": int(tot_n), "ae": float(tot_ae), "z": float(z),
                    "periods": [float(x) for x in per_ae], "pn": [int(x) for x in per_n],
                    "roi": float(plv / cnv) if cnv else 0.0,
                    "worst": float(min(per_ae) if sign > 0 else max(per_ae))}
        PL, CN = sum(t["pl"] for t in pair_tab), sum(t["cn"] for t in pair_tab)
        PL3, CN3 = sum(t["pl"] for t in trip_tab), sum(t["cn"] for t in trip_tab)

        def pair_rows(mask, sign):
            rs = [row(n[:, i, j], ae[:, i, j], N[i, j], AE[i, j], Z[i, j], PL[i, j], CN[i, j],
                      [i] if i == j else [i, j], sign) for i, j in zip(*np.where(mask))]
            rs.sort(key=lambda r: (-r["worst"], -r["z"]) if sign > 0 else (r["worst"], r["z"]))
            return rs
        trips = [row(n3[:, k, q], ae3[:, k, q], N3[k, q], AE3[k, q], Z3[k, q], PL3[k, q], CN3[k, q], key, 1)
                 for key, (k, _z, q) in uniq.items()]
        trips.sort(key=lambda r: (-r["worst"], -r["z"]))
        out.update({"pos": pair_rows(ppos, 1), "neg": pair_rows(pneg, -1), "tri": trips})
        return out

    found = search(won, True)
    luck = []
    rng = np.random.default_rng(seed)
    for _ in range(shuffles):
        fake = search(simulate_wins(p, race.astype(np.int64), rng), False)
        luck.append((fake["pairs"], fake["triples"]))
    return {"names": names, "found": found, "luck": [a for a, _ in luck], "luck3": [b for _, b in luck],
            "tokens": T, "runners": [int((per == k).sum()) for k in range(3)]}


def _label(names: list[str], r: dict) -> str:
    return "  +  ".join(names[t] for t in r["toks"])


def _verdict(real_n: int, luck: list) -> tuple[float, str]:
    chance = sum(luck) / len(luck) if luck else float("nan")
    if not luck:
        return chance, "(no shuffle check run)"
    if real_n >= 3 * max(chance, 1):
        return chance, "✅ far more than luck gives - real angles are likely in here"
    if real_n > chance + 2 * math.sqrt(max(chance, 1)):
        return chance, "🟡 a bit more than luck - treat the top ones as candidates only"
    return chance, "❌ no more than luck gives - nothing here to trust yet"


def report(res: dict, top: int = 25, neg_top: int = 12, top3: int = 15, rules: dict = RULES, title: str = "") -> str:
    names, found = res["names"], res["found"]
    ch2, v2 = _verdict(len(found["pos"]), res["luck"])
    ch3, v3 = _verdict(len(found["tri"]), res.get("luck3") or [])
    out = [f"⛏️ ANGLE MINER{' · ' + title if title else ''} · {date.today().isoformat()}",
           f"Runners {' / '.join(f'{p} {n:,}' for p, n in zip(PERIODS, res['runners']))}",
           f"{res['tokens']} factor values · {found['tests']:,} singles+pairs and {found['tests3']:,} triples tested",
           f"Rule: beats same-price horses in ALL 3 periods (≥{rules['period_ae']}), overall ≥{rules['ae']}, "
           f"z≥{rules['z']}, n≥{rules['min_period_n']} each period",
           f"PAIRS: found {len(found['pos'])} · luck alone ~{ch2:.0f} ({len(res['luck'])} shuffled runs) · {v2}",
           f"TRIPLES: found {len(found['tri'])} · luck alone ~{ch3:.0f} · {v3}", "",
           "TOP PAIRS · vs same price 16-19 / 20-23 / 24-26 · overall · runners · ROI (pre-2024 at BSP where downloaded, else fair SP)"]

    def block(rows, limit, numbered=True):
        seen, k, lines = set(), 0, []
        for r in rows:
            if (r["n"], round(r["ae"], 4)) in seen:
                continue
            seen.add((r["n"], round(r["ae"], 4)))
            k += 1
            if k > limit:
                break
            pp = " / ".join(f"{x:.2f}" for x in r["periods"])
            lines.append(f"{k if numbered else '•'}{'.' if numbered else ''} {_label(names, r)}\n"
                         f"   {pp} · {r['ae']:.2f} z{r['z']:+.1f} · n{r['n']} · ROI {r['roi']:+.0%}")
        return lines
    out += block(found["pos"], top)
    if found["tri"]:
        out += ["", "TOP TRIPLES"] + block(found["tri"], top3)
    if found["neg"]:
        out += ["", "WORST (avoid / lay candidates)"] + block(found["neg"], neg_top, numbered=False)
    return "\n".join(out)


def save(res: dict, base: Path, name: str = "miner_angles.json") -> None:
    names, f = res["names"], res["found"]

    def pack(rows, limit):
        return [{"tokens": sorted({names[t] for t in r["toks"]}), **{k: r[k] for k in ("n", "ae", "z", "periods", "pn", "roi")}}
                for r in rows[:limit]]
    (base / name).write_text(json.dumps(
        {"date": date.today().isoformat(), "luck": res["luck"], "found": len(f["pos"]), "angles": pack(f["pos"], 100),
         "luck3": res.get("luck3"), "found3": len(f["tri"]), "triples": pack(f["tri"], 60),
         "negatives": pack(f["neg"], 50)}, indent=1))


# Class 3 handicaps are ~1/8 of runners, so a smaller minimum sample per period
C3_RULES = {**RULES, "min_period_n": 50, "min_n": 200}


def _is_c3(r: dict) -> bool:
    from .factors import _class_band
    return bool(r.get("hcap")) and r.get("region") != "IRE" and _class_band(r.get("cls")) == "Class 3"


def run(hist, base: Path, shuffles: int = 2, c3: bool = False) -> str:
    t = time.time()
    d = collect(hist, only=_is_c3 if c3 else None)
    t1 = time.time()
    rules = C3_RULES if c3 else RULES
    res = mine(d, rules=rules, shuffles=shuffles)
    from .factors import ERA_COVER
    cov = ERA_COVER["real"] / max(1, ERA_COVER["real"] + ERA_COVER["fair"])
    text = report(res, rules=rules, title="CLASS 3 HANDICAPS" if c3 else "") + (
        f"\n\n2016-23 prices: {cov:.0%} real Betfair BSP, rest fair SP"
        f"\n(collect {t1 - t:.0f}s · mine {time.time() - t1:.0f}s)")
    (base / ("miner_c3_report.txt" if c3 else "miner_report.txt")).write_text(text)
    save(res, base, "miner_c3_angles.json" if c3 else "miner_angles.json")
    return text
