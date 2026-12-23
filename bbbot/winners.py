"""Harry 23 Dec: 'extract all the winners from the tracks, give them to me and I'll see if I can spot an edge.' Handicap
hurdles at Aintree and the four tracks he says ride like it. One year at a time; 2025 is kept back to check whatever he
spots and 2026 is locked. Only things known before the race are shown, bar SP. At the end: how common each thing was among
the winners AND among every runner - something half the winners had means nothing if half the losers had it too."""
from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict

from .courses import _clean
from .gofront import TRACKS
from .shorten import _names, _tags

GO = ("good to firm", "good", "good to soft", "soft", "heavy")


def _fig(r) -> str:
    return "".join("X" if p == 99 else "0" if p > 9 else str(int(p)) for p in (r["pos3"], r["pos2"], r["pos1"]) if p is not None) or "-"


def _things(r, rn: dict) -> set:
    """Plain yes / no facts about a runner, for the count at the end."""
    out = {t for t in _tags(r, rn) if not re.match(r"(up|down) \d+f|mark |headgear ", t)}
    tc, mk = r["trip_chg"], r["rating_chg2"]
    out |= {n for n, ok in (
        ("up 3f+ in trip", tc is not None and tc >= 3), ("down 3f+ in trip", tc is not None and tc <= -3),
        ("mark down 3lb+", mk is not None and mk <= -3), ("mark up 3lb+", mk is not None and mk >= 3),
        ("wearing headgear", bool(rn.get("headgear"))), ("won last time", r["pos1"] == 1), ("2nd or 3rd last time", r["pos1"] in (2, 3)),
        ("4th or worse last time", bool(r["pos1"]) and 4 <= r["pos1"] < 99), ("didn't finish last time", r["pos1"] == 99),
        ("back within 21 days", r["days_off"] is not None and r["days_off"] <= 21), ("off 60+ days", (r["days_off"] or 0) >= 60),
        ("aged 4-5", (r["age"] or 99) <= 5), ("aged 8+", (r["age"] or 0) >= 8), ("jockey claiming", bool(re.search(r"\(\d+\)", str(rn.get("jockey") or "")))),
        ("ran at one of the five before", r["five"][0] > 0), ("won at one of the five before", r["five"][1] > 0),
        ("last run was at one of the five", r["last_five"])) if ok}
    return out


def load(feat_path: str, year: str, tracks) -> list[dict]:
    con = sqlite3.connect(f"file:{feat_path}?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    five = {_clean(t).lower() for t in TRACKS}
    want = {_clean(t).lower() for t in tracks}
    names = [r[0] for r in con.execute("SELECT DISTINCT course FROM features") if r[0] and _clean(r[0]).lower() in want]
    q = ",".join("?" * len(names))
    by = defaultdict(list)
    for r in con.execute(f"SELECT * FROM features WHERE date < ? AND horse_id IN (SELECT horse_id FROM features WHERE course IN ({q})"
                         " AND code='H' AND hcap=1 AND date >= ? AND date < ?) ORDER BY horse_id, date, off",
                         (f"{int(year) + 1}-01-01", *names, f"{year}-01-01", f"{int(year) + 1}-01-01")):
        by[r["horse_id"]].append(r)
    con.close()
    out = []
    for rs in by.values():
        ran = won = 0
        last = None
        for r in rs:
            here = _clean(r["course"] or "").lower()
            if here in want and r["code"] == "H" and r["hcap"] and str(r["date"])[:4] == year:
                out.append(dict(r, five=(ran, won), last_five=bool(last) and _clean(last).lower() in five, last_course=last))
            if here in five:
                ran, won = ran + 1, won + (r["won"] == 1)
            last = r["course"]
    return out


def run(hist_path: str, base, year: str = "2024", course: str | None = None) -> str:
    if not "2023" <= year <= "2024":
        return "Pick 2023 or 2024: 2025 is kept back to check your idea on, 2026 is locked, and trainers' names only start in 2023."
    tracks = [t for t in TRACKS if not course or _clean(t).lower() == _clean(course).lower()]
    if not tracks:
        return "Track must be one of: " + ", ".join(TRACKS)
    rows = load(str(base / "features.sqlite"), year, tracks)
    races = defaultdict(list)
    for r in rows:
        races[r["race_id"]].append(r)
    db = sqlite3.connect(hist_path, timeout=60)
    out = [f"WINNERS OF HANDICAP HURDLES, {year} - {', '.join(tracks)} · form: latest run last, X = didn't finish · 'five' = these five "
           "tracks: runs-wins there before"]
    W, A, nw, na, cur = Counter(), Counter(), 0, 0, None
    for rid, v in sorted(races.items(), key=lambda kv: (_clean(kv[1][0]["course"]), str(kv[1][0]["date"]), str(kv[1][0]["off"]))):
        nm = _names(db, rid)
        for r in v:
            na += 1
            A.update(_things(r, nm.get(r["horse_id"], {})))
        w = next((r for r in v if r["won"] == 1), None)
        if not w:
            continue
        rn = nm.get(w["horse_id"], {})
        nw += 1
        W.update(_things(w, rn))
        if _clean(w["course"]) != cur:
            cur = _clean(w["course"])
            out.append(f"\n===== {cur.upper()} =====")
        g = GO[int(w["going5"])] if w["going5"] is not None and w["going5"] >= 0 else "?"
        cls = f"Class {w['cls'] - 4}" if w["cls"] and w["cls"] >= 5 else "graded" if w["cls"] else "?"
        fav = min((r for r in v if r["bsp"]), key=lambda r: r["bsp"], default=None)
        tags = _tags(w, rn)
        sp = f"{w['bsp']:.1f}" if w["bsp"] else "?"
        out.append(f"\n{w['horse']} · SP {sp} · {str(w['date'])[8:10]}/{str(w['date'])[5:7]} · {w['dist'] / 8:.1f} miles, {g}, {cls}, {len(v)} ran"
                    f"\n  form {_fig(w)} · {w['days_off'] if w['days_off'] is not None else '?'} days · last ran {w['last_course'] or '-'} · five "
                    f"{w['five'][0]}-{w['five'][1]} · aged {w['age'] or '?'} · {rn.get('trainer') or '?'} / {rn.get('jockey') or '?'}"
                    f"\n  {' · '.join(tags) or 'nothing stands out'}")
        if fav and fav is not w:
            f_ = nm.get(fav["horse_id"], {})
            out.append(f"  beat the favourite {fav['horse']} ({fav['bsp']:.1f}, form {_fig(fav)}, {f_.get('trainer') or '?'})")
    db.close()
    out.append(f"\n{nw} winners from {na} runners\n\nHOW COMMON EACH THING WAS - winners v every runner (a real edge is much more common in the winners):")
    for t, c in sorted(A.items(), key=lambda kv: -((W[kv[0]] / max(nw, 1)) / (kv[1] / na))):
        if c >= 0.03 * na:
            out.append(f"  {t}: {W[t] / max(nw, 1):.0%} of winners v {c / na:.0%} of runners")
    return "\n".join(out)
