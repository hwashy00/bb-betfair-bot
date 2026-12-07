"""How hard each course's fences are, from a year of results.

Chases only (hunter chases left out - amateurs skew falls). For each course:
falls/unseats per 100 runners, and jumping errors read from the analyst comments.
Index 100 = average course; above 100 = harder to jump.
"""
from __future__ import annotations

import re

from .courses import _clean

FALL = {"F", "UR", "BD", "RR", "REF", "CO", "SU"}
ERR = re.compile(r"mistake|blunder|jumped (?:badly|poorly|slowly|left|right|awkwardly)|hit (?:the |\d|fence|last|\w+ last)"
                 r"|untidy|awkward|hesitant|clumsy|error|not fluent|outjumped|jumping (?:let|not)", re.I)


def fence_rows(hist, kind: str = "chase"):
    for _day, rc in hist.races():
        t = str(rc.get("type") or "").lower()
        name = str(rc.get("race_name") or "").lower()
        if kind not in t or "hunter" in name:
            continue
        course = _clean(rc.get("course", "?"))
        for rn in rc.get("runners") or []:
            pos = str(rn.get("position") or "").upper().strip()
            yield course, pos in FALL, bool(ERR.search(rn.get("comment") or ""))


def fence_table(hist, min_n: int = 150, kind: str = "chase"):
    agg: dict[str, list[int]] = {}
    for course, fell, err in fence_rows(hist, kind):
        a = agg.setdefault(course, [0, 0, 0])
        a[0] += 1
        a[1] += fell
        a[2] += err
    tot = [sum(v[i] for v in agg.values()) for i in range(3)]
    if not tot[0]:
        return [], 0.0, 0.0
    fall_avg, err_avg = tot[1] / tot[0], tot[2] / tot[0]
    rows = []
    for c, (n, f, e) in agg.items():
        if n < min_n:
            continue
        fr, er = f / n, e / n
        idx = 100 * (0.5 * fr / fall_avg + 0.5 * er / err_avg) if fall_avg and err_avg else 100
        rows.append((c, n, fr, er, idx))
    rows.sort(key=lambda r: -r[4])
    return rows, fall_avg, err_avg


def fence_report(hist, min_n: int = 150, kind: str = "chase") -> str:
    rows, fa, ea = fence_table(hist, min_n, kind)
    if not rows:
        return f"No {kind} data yet."
    out = [f"{kind.upper()}S - hardest to jump first ({min_n}+ runners)",
           f"avg: {fa:.1%} fall/UR, {ea:.1%} jumping errors. 100 = average", ""]
    for c, n, fr, er, idx in rows:
        bar = "█" * max(1, round(idx / 10))
        out.append(f"{c[:13]:13} {idx:4.0f} {bar}")
        out.append(f"{'':13} fall {fr:.1%} · err {er:.1%} · n{n}")
    return "\n".join(out)
