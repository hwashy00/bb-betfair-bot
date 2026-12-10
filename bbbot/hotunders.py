"""Hot matches -> back UNDER 2.5. Harry's idea: when the market expects a goal-fest (over 2.5 very short, think City v
Liverpool) the overs are over-bet and the under is value.

"Hot" is judged on the average bookmaker OVER 2.5 price at the same time you'd bet (opening price for the opening
test, closing price for the closing test - no look-ahead). Every over-price band is shown, hot to cold, so the hot
bands can be compared with the rest (a real effect should show a gradient). All 22 leagues, 2012/13 on.

Per band: how often the under landed vs Pinnacle's fair (de-margined) chance, how often BTTS 'no' landed (no BTTS
prices in the data - just how often it happened), and level-stakes ROI on UNDER 2.5 at Pinnacle / Bet365 / average /
best, ± SE, [2012-19 | 2019+] split."""
from __future__ import annotations

from collections import defaultdict

from .devig import power
from .football import LEAGUES, TOP, connect
from .formscan import Roi

SPLIT = "2019-07-01"
# (label, upper bound of the average OVER 2.5 price)
BANDS = (("over < 1.40", 1.40), ("over 1.40-1.50", 1.50), ("over 1.50-1.60", 1.60), ("over 1.60-1.70", 1.70),
         ("over 1.70-2.00", 2.00), ("over 2.00+ (cold)", 99.0))
HOT = 1.60  # "hot" for the league-group lines
# timing -> (avg over col for the band, [(book, under col)], pinnacle (under, over) cols for the fair chance)
TIMES = {
    "OPENING": ("avo", [("Pinnacle", "pu"), ("Bet365", "b365u"), ("average", "avu"), ("best", "mxu")], ("pu", "po")),
    "CLOSING": ("avco", [("Pinnacle", "pcu"), ("Bet365", "b365cu"), ("average", "avcu"), ("best", "mxcu")],
                ("pcu", "pco")),
}
COLS = ["div", "date", "fthg", "ftag", "avo", "avco", "pu", "po", "pcu", "pco", "b365u", "b365cu", "avu", "avcu",
        "mxu", "mxcu"]


def _band(price):
    for i, (_, hi) in enumerate(BANDS):
        if price < hi:
            return i
    return len(BANDS) - 1


class Cal:
    """How often the under / BTTS-no landed vs Pinnacle's fair chance."""
    __slots__ = ("n", "under", "btts_no", "nf", "fair", "hit_f")

    def __init__(self):
        self.n = self.under = self.btts_no = self.nf = 0
        self.fair = self.hit_f = 0.0

    def text(self):
        if not self.n:
            return ""
        s = f"under landed {self.under / self.n:.1%}"
        if self.nf:
            s += f" (Pinnacle fair {self.fair / self.nf:.1%} on {self.nf} with Pinnacle: landed {self.hit_f / self.nf:.1%})"
        return s + f" · BTTS no {self.btts_no / self.n:.1%}"


def run(path: str) -> str:
    db = connect(path)
    q = f"SELECT {', '.join(COLS)} FROM fb WHERE fthg IS NOT NULL AND ftag IS NOT NULL"
    roi = defaultdict(Roi)   # (timing, band, book) -> Roi
    grp = defaultdict(Roi)   # (timing, group, book) -> Roi, hot matches only
    cal = defaultdict(Cal)   # (timing, band)
    n_all = 0
    for row in db.execute(q):
        r = dict(zip(COLS, row))
        if r["div"] not in LEAGUES:
            continue
        n_all += 1
        goals = r["fthg"] + r["ftag"]
        under = goals <= 2
        btts_no = r["fthg"] == 0 or r["ftag"] == 0
        late = r["date"] >= SPLIT
        group = "top 5 leagues" if r["div"] in TOP else "other 17 leagues"
        for timing, (ov_col, books, (pu, po)) in TIMES.items():
            ov = r[ov_col]
            if not ov or ov <= 1:
                continue
            b = _band(ov)
            c = cal[(timing, b)]
            c.n += 1
            c.under += under
            c.btts_no += btts_no
            if r[pu] and r[po] and r[pu] > 1 and r[po] > 1:
                fu = power([r[pu], r[po]])[0]
                c.nf += 1
                c.fair += fu
                c.hit_f += under
            for book, col in books:
                pr = r[col]
                if not pr or pr <= 1:
                    continue
                pl = pr - 1 if under else -1.0
                roi[(timing, b, book)].add(pl, late)
                if ov < HOT:
                    grp[(timing, group, book)].add(pl, late)
    out = [f"⚽ HOT MATCH UNDERS · back UNDER 2.5 · {n_all} matches, 22 leagues, 2012/13 on",
           "Band = average OVER 2.5 price at the time of the bet. ROI ± SE [2012-19|2019+] · ★ ROI > 2.5 SE", ""]
    for timing, (_, books, _) in TIMES.items():
        out.append(f"=== {timing} PRICES ===")
        for b, (label, _) in enumerate(BANDS):
            c = cal.get((timing, b))
            if not c or not c.n:
                continue
            out.append(f"{label.upper()}  (n{c.n})")
            out.append(f"   {c.text()}")
            for book, _ in books:
                r = roi.get((timing, b, book))
                if r and r.n:
                    out.append(f"   {book:9} n{r.n:<6} {r.text()}")
        out.append(f"HOT (over < {HOT:.2f}) BY LEAGUE GROUP")
        for group in ("top 5 leagues", "other 17 leagues"):
            for book, _ in books:
                r = grp.get((timing, group, book))
                if r and r.n:
                    out.append(f"   {group[:10]:10} {book:9} n{r.n:<5} {r.text()}")
        out.append("")
    return "\n".join(out).rstrip()
