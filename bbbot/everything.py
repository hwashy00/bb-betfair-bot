"""Harry 22 Dec: 'do a full breakdown of the results in the past year, read every single result and check patterns which
gets backed'. Every jumps runner, 17 March - December 2025, at the proper Betfair price 1 hour before the off.

Everything known by then is turned into yes/no facts: the 80-odd already tried plus what we never looked at - each
trainer, jockey, owner, sire, wind ops, stable switches, how far they've travelled, how the last run read, jockey changes,
and the words in the racecard write-up - and then every PAIR of the common facts. Found on the test tracks, checked on
the held-back tracks. Trying thousands of things guarantees flukes: only what's still worth money on the tracks that
played no part in finding it counts."""
from __future__ import annotations

import hashlib
import json
import pickle
import re
import sqlite3
import zlib
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import numpy as np

from . import obvious, shorten, steam
from .bftest import _norm

MIN_ONE, MIN_PAIR = 50, 80  # horses needed on EACH half of the tracks
GROUPS = ("galloping", "sharp", "stiff")  # Harry 22 Dec: one at a time, galloping first
# Named BEFORE looking at sharp and stiff tracks (22 Dec, from the galloping run): horses that led last time get backed late
WATCH = (("last run: led",), ("last run: led", "price 6/1-12/1"))
STOP = set("the and for has had was were with that this from but his her its who can may not are you all have been over".split())


def _txt(v) -> str:
    return str(v or "").strip()


def _words(text: str) -> set:
    w = [x for x in re.findall(r"[a-z']+", text.lower()) if len(x) > 2 and x not in STOP]
    return set(w) | {f"{a} {b}" for a, b in zip(w, w[1:])}


def extras(hist_path: str, d: dict) -> tuple[dict, dict]:
    """(facts, coverage) from the stored racecards and the horses' last runs. One short read at a time."""
    db = sqlite3.connect(hist_path, timeout=60)
    n = len(d["bsp"])
    has = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    by_race = defaultdict(list)
    for i in range(n):
        by_race[d["race_id"][i]].append(i)
    cat = {k: np.full(n, "", object) for k in ("trainer", "jockey", "owner", "sire", "yard location", "sex")}
    num = {k: np.full(n, np.nan) for k in ("t14", "wt", "claim", "last_btn", "last_sp", "km")}
    flag = {k: np.zeros(n, bool) for k in ("wind op since last run", "new trainer in the last 90 days", "new owner in the last 90 days",
                                           "headgear first time (card)", "same jockey as last time", "different jockey from last time",
                                           "last run: travelled well", "last run: stayed on", "last run: jumping mistake",
                                           "last run: led", "last run: held up", "trainer runs 2+ in the race",
                                           "trainer's only runner at the meeting")}
    words: list = [set() for _ in range(n)]
    meet: Counter = Counter()
    who: dict = {}
    for rid, idx in by_race.items():
        got = db.execute("SELECT raw FROM cards WHERE race_id=?", (rid,)).fetchone() if "cards" in has else None
        rn = {x.get("horse_id"): x for x in json.loads(zlib.decompress(got[0])).get("runners") or []} if got else {}
        tcount = Counter(_txt(x.get("trainer")) for x in rn.values())
        for i in idx:
            day, crs = str(d["date"][i])[:10], str(d["course"][i])
            x = rn.get(d["horse_id"][i]) or {}
            t = _txt(x.get("trainer"))
            cat["trainer"][i], cat["jockey"][i] = t, re.sub(r"\s*\(\d+\)$", "", _txt(x.get("jockey")))
            cat["owner"][i], cat["sire"][i] = _txt(x.get("owner")), _txt(x.get("sire"))
            cat["yard location"][i], cat["sex"][i] = _txt(x.get("trainer_location")), _txt(x.get("sex"))
            who[i] = (day, crs, t)
            try:
                num["t14"][i] = float((x.get("trainer_14_days") or {}).get("percent"))
            except (TypeError, ValueError, AttributeError):
                pass
            for key, col in (("prev_trainers", "new trainer in the last 90 days"), ("prev_owners", "new owner in the last 90 days")):
                for y in x.get(key) or []:
                    m = re.search(r"\d{4}-\d{2}-\d{2}", str(y.get("change_date") if isinstance(y, dict) else y))
                    if m and 0 <= (date.fromisoformat(day) - date.fromisoformat(m.group(0))).days <= 90:
                        flag[col][i] = True
            flag["wind op since last run"][i] = _txt(x.get("wind_surgery_run")) == "1"
            flag["headgear first time (card)"][i] = _txt(x.get("headgear_run")) == "1"
            flag["trainer runs 2+ in the race"][i] = bool(t) and tcount[t] >= 2
            words[i] = _words(" ".join(_txt(x.get(k)) for k in ("spotlight", "comment")))
    for v in {(w, d["race_id"][i]) for i, w in who.items()}:
        meet[v[0]] += 1
    for i, w in who.items():
        flag["trainer's only runner at the meeting"][i] = bool(w[2]) and meet[w] == 1 and not flag["trainer runs 2+ in the race"][i]
    for i in range(n):
        hid, day = d["horse_id"][i], str(d["date"][i])[:10]
        rows = db.execute("SELECT ra.date, ra.type, ru.jockey_id, ru.btn, ru.sp, ru.trav, ru.stayed, ru.err, ru.style, ru.wt, ru.claim"
                          " FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse_id=?", (hid,)).fetchall()
        rows = sorted((r for r in rows if r[0]), key=lambda r: str(r[0]))
        prev = [r for r in rows if str(r[0])[:10] < day]
        now = [r for r in rows if str(r[0])[:10] == day]
        if now:
            num["wt"][i], num["claim"][i] = now[0][9] or np.nan, now[0][10] or 0
        if prev:
            p = prev[-1]
            num["last_btn"][i] = p[3] if p[3] is not None else np.nan
            num["last_sp"][i] = p[4] or np.nan
            flag["last run: travelled well"][i], flag["last run: stayed on"][i] = bool(p[5]), bool(p[6])
            flag["last run: jumping mistake"][i] = bool(p[7])
            st = str(p[8] or "").lower()
            flag["last run: led"][i], flag["last run: held up"][i] = st == "f", st == "h"
            if now and now[0][2] and p[2]:
                flag["same jockey as last time"][i] = now[0][2] == p[2]
                flag["different jockey from last time"][i] = now[0][2] != p[2]
    if "cardx" in has:
        cols = [r[1] for r in db.execute("PRAGMA table_info(cardx)")]
        if "km" in cols:
            for i in range(n):
                r = db.execute("SELECT km FROM cardx WHERE race_id=? AND horse_id=?", (d["race_id"][i], d["horse_id"][i])).fetchone()
                if r and r[0] is not None:
                    num["km"][i] = r[0]
    db.close()
    p = d["ex10"]
    F = dict(flag)
    with np.errstate(invalid="ignore", divide="ignore"):
        F.update({
            "trainer 25%+ winners last 14 days (card)": num["t14"] >= 25, "trainer 0% last 14 days (card)": num["t14"] == 0,
            "jockey claims 5lb+": num["claim"] >= 5, "beaten less than 3L last time": (num["last_btn"] > 0) & (num["last_btn"] < 3),
            "beaten 3-10L last time": (num["last_btn"] >= 3) & (num["last_btn"] < 10), "beaten 20L+ last time": num["last_btn"] >= 20,
            "half its last SP or shorter": p <= 0.5 * num["last_sp"], "double its last SP or bigger": p >= 2 * num["last_sp"],
            "travelled 200km+": num["km"] >= 200, "travelled 350km+": num["km"] >= 350, "local, under 50km": num["km"] < 50})
    for k, v in cat.items():
        for val, c in Counter(v).items():
            if val and c >= 2 * MIN_ONE:
                F[f"{k}: {val}"] = v == val
    wc = Counter(w for s in words for w in s)
    for w, c in wc.items():
        if max(4 * MIN_ONE, 0.01 * n) <= c <= 0.6 * n:
            F[f'write-up says "{w}"'] = np.array([w in s for s in words])
    dow = np.array([date.fromisoformat(str(x)[:10]).weekday() for x in d["date"]])
    for k, nm in enumerate(("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")):
        F[nm] = dow == k
    cover = {"trainer": np.mean(cat["trainer"] != ""), "sire": np.mean(cat["sire"] != ""), "write-up": np.mean([bool(s) for s in words]),
             "travel": np.mean(~np.isnan(num["km"])), "wind op": np.mean(flag["wind op since last run"]),
             "last run": np.mean(~np.isnan(num["last_sp"]))}
    return F, cover


def search(F: dict, w: np.ndarray, pl: np.ndarray, sp_ratio: np.ndarray, held: np.ndarray, pairable: list, cover: dict) -> str:
    a, b = ~held, held
    backed = sp_ratio <= 0.9

    def line(lab, m):
        return (f"  {lab}\n     n{int(m.sum())} · backed {backed[m].mean():.0%} · worth: found on {w[m & a].mean():+.1%}, checked on "
                f"{w[m & b].mean():+.1%} · profit {pl[m & a].mean():+.0%} / {pl[m & b].mean():+.0%}")

    def score(m):  # what it's worth on the test tracks, marked down for small numbers
        x = w[m & a]
        return x.mean() - x.std() / np.sqrt(len(x))
    ones = [(score(m), k, m) for k, m in F.items() if (m & a).sum() >= MIN_ONE and (m & b).sum() >= MIN_ONE]
    ones.sort(key=lambda x: -x[0])
    names = [k for k in pairable if (F[k] & a).sum() >= MIN_PAIR]
    X = np.column_stack([F[k] for k in names]).astype(np.float32)
    A, wa = X[a], w[a].astype(np.float32)
    N, W, W2 = A.T @ A, A.T @ (A * wa[:, None]), A.T @ (A * (wa ** 2)[:, None])
    NB = X[b].T @ X[b]
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = W / N
        sc = mean - np.sqrt(np.maximum(W2 / N - mean ** 2, 0) / N)
    ok = np.triu((N >= MIN_PAIR) & (NB >= MIN_PAIR), 1)
    for i in range(len(names)):  # a pair must be more than one of its halves on its own
        ok[i] &= (N[i] < 0.9 * N[i, i]) & (N[i] < 0.9 * np.diag(N))
    ii, jj = np.where(ok)
    order = np.argsort(-sc[ii, jj])
    pairs = [(sc[ii[k], jj[k]], f"{names[ii[k]]} + {names[jj[k]]}", F[names[ii[k]]] & F[names[jj[k]]]) for k in order[:200]]
    al = np.ones(len(w), bool)
    out = ["EVERY RESULT, EVERY PATTERN - jumps, 17 March to December 2025 · 20/1 or shorter · Betfair price 1 HOUR before the "
           "off · 'worth' = that price against Betfair SP after commission (over 0 = a good bet) · backed = 10%+ shorter by SP · "
           "FOUND on the test tracks, CHECKED on tracks that played no part",
           "  on file: " + " · ".join(f"{k} {v:.0%}" for k, v in cover.items()),
           f"  tried: {len(ones)} single facts and {int(ok.sum())} pairs", "", line("EVERY HORSE", al),
           "\nBEST 15 SINGLE FACTS:"] + [line(k, m) for _s, k, m in ones[:15]]
    out.append("\nTHE ONE TO WATCH, named after the galloping run - led last time:")
    for ks in WATCH:
        if all(k in F for k in ks):
            m = np.logical_and.reduce([F[k] for k in ks])
            if (m & a).sum() >= 10 and (m & b).sum() >= 10:
                out.append(line(" + ".join(ks), m))
    out += ["\nBEST 15 PAIRS:"] + [line(k, m) for _s, k, m in pairs[:15]]
    for lab, tab, k in (("single facts", ones, 50), ("pairs", pairs, 200)):
        top = [m for _s, _k, m in tab[:k]]
        if top:
            fa, fb = [w[m & a].mean() for m in top], [w[m & b].mean() for m in top]
            out.append(f"\nHOW MUCH SURVIVED - best {len(top)} {lab}: worth {np.mean(fa):+.1%} where they were found, {np.mean(fb):+.1%} "
                       f"where they were checked · over 0 where found: {sum(x > 0 for x in fa)}, still over 0 when checked: "
                       f"{sum(x > 0 and y > 0 for x, y in zip(fa, fb))}")
    good = [(k, m) for _s, k, m in ones[:50] + pairs if w[m & a].mean() > 0 and w[m & b].mean() > 0]
    out.append("\nWORTH MORE THAN IT COST ON BOTH: " + ("none" if not good else ""))
    out += [line(k, m) for k, m in good[:25]]
    return "\n".join(out)


def load(hist_path: str, base: Path, mins: int, year: int) -> dict:
    """The 1-hour prices take 10+ minutes to work out, so they're kept for next time."""
    f = base / f"at{mins}_{year}.pkl"
    if f.exists():
        return pickle.loads(f.read_bytes())
    d = shorten.load_at(hist_path, base, year, mins)
    if len(d["bsp"]) > 15000:
        f.write_bytes(pickle.dumps(d))
    return d


def run(hist_path: str, base: Path, group: str = "galloping", mins: int = 60) -> str:
    year = steam.LOCK_YEAR if steam.FINAL else 2025
    print("prices 1 hour before the off", flush=True)
    d = load(hist_path, base, mins, year)
    keep = np.array([str(x or "").startswith(group) for x in d["shape"]], bool)
    d = {k: v[keep] for k, v in d.items()}
    n = len(d["bsp"])
    if n < 100:
        return "Not enough price histories yet (oddsdl --tenam)."
    print("the obvious signs", flush=True)
    idx = {(int(str(d["date"][i])[:10].replace("-", "")), _norm(d["horse"][i] or "")): i for i in range(n)}
    S, _k, _h = obvious.points(sqlite3.connect(hist_path, timeout=60), idx, n, {})
    base_f = {k.replace(" at 10am", "").replace("10am price", "price"): np.asarray(v, bool) for k, v in shorten.facts(d, S).items()}
    base_f.update({k: np.asarray(v, bool) for k, v in shorten.money_facts(d).items()})
    print("racecards and last runs", flush=True)
    ex, cover = extras(hist_path, d)
    F = {**base_f, **{k: np.asarray(v, bool) for k, v in ex.items()}}
    pairable = [k for k in F if not k.startswith(("trainer: ", "jockey: ", "owner: ", "sire: ", "yard location: ", "write-up"))]
    print(f"{len(F)} facts - looking for patterns", flush=True)
    held = np.array([int(hashlib.md5(str(c).encode()).hexdigest(), 16) % 2 == 0 for c in d["course"]], bool)
    w = shorten.worth(d["ex10"], d["bsp"])
    pl = np.where(d["won"] == 1, (d["ex10"] - 1) * (1 - shorten.COMM), -1.0)
    side = [", ".join(sorted({str(c) for c in d["course"][m]})) for m in (~held, held)]
    return (f"*** {group.upper()} TRACKS ONLY ***\nfound on: {side[0]}\nchecked on: {side[1]}\n\n"
            + search(F, w, pl, d["bsp"] / d["ex10"], held, pairable, cover))
