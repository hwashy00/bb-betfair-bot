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


def _ctx(r: dict, price: float, c: str) -> dict:
    """Race-context 'factors' so the miner can find angles WITHIN a type of race or price range."""
    from .factors import _class_band

    cls = "Ireland" if r.get("region") == "IRE" else _class_band(r.get("cls"))
    fld = r.get("field") or 0
    return {
        "race: class": f"{cls} {'handicap' if r.get('hcap') else 'non-handicap'}",
        "race: type": r.get("rtype") or c,
        "race: field": "≤7" if fld <= 7 else "8-11" if fld <= 11 else "12-15" if fld <= 15 else "16+",
        "price": "<3" if price < 3 else "3-5" if price < 5 else "5-10" if price < 10 else "10-20/1",
    }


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
            if v is None:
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


MAX_PRICE = 21.0  # Harry never backs bigger than 20/1, so angles are mined only on runners at 20/1 or shorter


def collect(hist, max_price: float = MAX_PRICE) -> Data:
    from .factors import target_rows

    d = Data()
    for f, price, won, day, c, rid, r in target_rows(hist, with_row=True, era=("2016-01-01", "2023-12-31"),
                                                     bsp_from="2024-01-01"):
        if price > max_price:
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


def mine(d: Data, rules: dict = RULES, shuffles: int = 2, seed: int = 7, max_tokens: int = 1500) -> dict:
    flat, offs, per, price, won, race = d.arrays()
    nrun = len(per)
    p = 1.0 / price
    band = _band(price)
    run_of = np.repeat(np.arange(nrun), np.diff(offs))
    # keep tokens with enough runners in EVERY period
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

    def period_tables(wins: np.ndarray, extra: bool) -> list[dict]:
        res = []
        for k in range(3):
            m = per == k
            idx = np.where(m)[0]
            if len(idx) == 0:
                res.append({key: np.zeros((T, T)) for key in ("n", "w", "e", "v", "pl", "cn")})
                continue
            pos = np.full(nrun, -1)
            pos[idx] = np.arange(len(idx))
            rm = m[t_rows]
            rows_k, cols_k = pos[t_rows[rm]], t_cols[rm]
            ea = _adj_expected(p[idx], band[idx], wins[idx])
            wts = {"w": wins[idx], "e": ea, "v": ea * (1 - np.clip(ea, 0, 0.99))}
            if extra:
                wts.update({"n": np.ones(len(idx)), "pl": pl[idx], "cn": capped[idx].astype(np.float64)})
            res.append(_tables(cols_k, rows_k, len(idx), T, wts))
        return res

    real = period_tables(won, extra=True)
    found = _survivors(real, real, rules)
    luck = []
    rng = np.random.default_rng(seed)
    for _ in range(shuffles):
        fake = period_tables(simulate_wins(p, race.astype(np.int64), rng), extra=False)
        for k in range(3):
            fake[k]["n"] = real[k]["n"]
        luck.append(len(_survivors(fake, real, rules)["pos"]))
    n_tests = int(np.triu((np.stack([real[k]["n"] for k in range(3)]) >= rules["min_period_n"]).all(0)).sum())
    return {"names": names, "found": found, "luck": luck, "tests": n_tests, "tokens": T,
            "runners": [int((per == k).sum()) for k in range(3)]}


def _survivors(tab: list[dict], real: list[dict], rules: dict) -> dict:
    n = np.stack([t["n"] for t in tab])
    w = np.stack([t["w"] for t in tab])
    e = np.stack([t["e"] for t in tab])
    v = np.stack([t["v"] for t in tab])
    with np.errstate(divide="ignore", invalid="ignore"):
        ae = np.where(e > 0, w / e, 0.0)
        N, W, E, V = n.sum(0), w.sum(0), e.sum(0), v.sum(0)
        AE = np.where(E > 0, W / E, 0.0)
        Z = np.where(V > 0, (W - E) / np.sqrt(V), 0.0)
    T = N.shape[0]
    single = np.diag(N)
    upper = np.triu(np.ones((T, T), dtype=bool))
    # a pair that is (almost) the same horses as one of its parts adds nothing new
    newinfo = np.eye(T, dtype=bool) | (N < 0.85 * np.minimum(single[:, None], single[None, :]))
    enough = (n >= rules["min_period_n"]).all(0) & (N >= rules["min_n"]) & upper & newinfo
    pos = enough & (ae >= rules["period_ae"]).all(0) & (AE >= rules["ae"]) & (Z >= rules["z"])
    neg = enough & (ae <= rules["neg_period_ae"]).all(0) & (AE <= rules["neg_ae"]) & (Z <= rules["neg_z"])

    def rows(mask, sign):
        ii, jj = np.where(mask)
        out = []
        for i, j in zip(ii.tolist(), jj.tolist()):
            pl = sum(real[k]["pl"][i, j] for k in range(3))
            cn = sum(real[k]["cn"][i, j] for k in range(3))
            out.append({"i": i, "j": j, "n": int(N[i, j]), "ae": float(AE[i, j]), "z": float(Z[i, j]),
                        "periods": [float(x) for x in ae[:, i, j]], "pn": [int(x) for x in n[:, i, j]],
                        "roi": float(pl / cn) if cn else 0.0,
                        "worst": float(ae[:, i, j].min() if sign > 0 else ae[:, i, j].max())})
        out.sort(key=lambda r: (-r["worst"], -r["z"]) if sign > 0 else (r["worst"], r["z"]))
        return out
    return {"pos": rows(pos, 1), "neg": rows(neg, -1)}


def _label(names: list[str], r: dict) -> str:
    a, b = names[r["i"]], names[r["j"]]
    return a if r["i"] == r["j"] else f"{a}  +  {b}"


def report(res: dict, top: int = 25, neg_top: int = 12, rules: dict = RULES) -> str:
    names, found, luck = res["names"], res["found"], res["luck"]
    real_n = len(found["pos"])
    chance = sum(luck) / len(luck) if luck else float("nan")
    if not luck:
        verdict = "(no shuffle check run)"
    elif real_n >= 3 * max(chance, 1):
        verdict = "✅ far more than luck gives - real angles are likely in here"
    elif real_n > chance + 2 * math.sqrt(max(chance, 1)):
        verdict = "🟡 a bit more than luck - treat the top ones as candidates only"
    else:
        verdict = "❌ no more than luck gives - nothing here to trust yet"
    out = [f"⛏️ ANGLE MINER · {date.today().isoformat()}",
           f"Runners {' / '.join(f'{p} {n:,}' for p, n in zip(PERIODS, res['runners']))}",
           f"Runners at 20/1 or shorter only · {res['tokens']} factor values · {res['tests']:,} single + paired angles tested",
           f"Rule: beats same-price horses in ALL 3 periods (≥{rules['period_ae']}), overall ≥{rules['ae']}, "
           f"z≥{rules['z']}, n≥{rules['min_period_n']} each period",
           f"Found {real_n} · luck alone finds ~{chance:.0f} (shuffled results, {len(luck)} runs)",
           verdict, "",
           "TOP ANGLES · vs same price 16-19 / 20-23 / 24-26 · overall · runners · ROI (pre-2024 at fair SP)"]
    seen = set()
    k = 0
    for r in found["pos"]:
        if (r["n"], round(r["ae"], 4)) in seen:
            continue
        seen.add((r["n"], round(r["ae"], 4)))
        k += 1
        if k > top:
            break
        pp = " / ".join(f"{x:.2f}" for x in r["periods"])
        out.append(f"{k}. {_label(names, r)}\n   {pp} · {r['ae']:.2f} z{r['z']:+.1f} · n{r['n']} · ROI {r['roi']:+.0%}")
    if found["neg"]:
        out += ["", "WORST (avoid / lay candidates)"]
        for r in found["neg"][:neg_top]:
            pp = " / ".join(f"{x:.2f}" for x in r["periods"])
            out.append(f"• {_label(names, r)}\n   {pp} · {r['ae']:.2f} z{r['z']:+.1f} · n{r['n']}")
    return "\n".join(out)


def save(res: dict, base: Path) -> None:
    names = res["names"]
    keep = [{"tokens": sorted({names[r["i"]], names[r["j"]]}), **{k: r[k] for k in ("n", "ae", "z", "periods", "pn", "roi")}}
            for r in res["found"]["pos"][:100]]
    neg = [{"tokens": sorted({names[r["i"]], names[r["j"]]}), **{k: r[k] for k in ("n", "ae", "z", "periods")}}
           for r in res["found"]["neg"][:50]]
    (base / "miner_angles.json").write_text(json.dumps({"date": date.today().isoformat(), "luck": res["luck"],
                                                         "found": len(res["found"]["pos"]), "angles": keep,
                                                         "negatives": neg}, indent=1))


def run(hist, base: Path, shuffles: int = 2) -> str:
    t = time.time()
    d = collect(hist)
    t1 = time.time()
    res = mine(d, shuffles=shuffles)
    text = report(res) + f"\n\n(collect {t1 - t:.0f}s · mine {time.time() - t1:.0f}s)"
    (base / "miner_report.txt").write_text(text)
    save(res, base)
    return text
