"""Tomorrow's card at one course with Harry's notes (16 Dec 2026) - for reading, not auto-betting.

For every runner: its last two runs (track, place/field, lengths beaten, how it was ridden, days ago) and flags:
  RULE 6     won from the front two runs ago, held up/midfield and beaten last time (locked rule B also needs money
             30->10 min, 3/1-20/1 at 10 min)
  STEAMER?   handicap hurdle -> locked rule A: back it if it shortens 20%+ from 60 to 30 min and is 3/1-20/1
  stiff-beaten   last run at an Exeter-type track, finished but beaten (Exeter hunch - didn't hold across the group)
  course winner / local yard notes from the Exeter course report (small samples - hunches, not rules)
"""
from __future__ import annotations

from datetime import date

from .courses import _clean
from .factors import code
from .rules import BACK, EXETER_GROUP, PACE

STYLE = {"F": "led", "P": "prominent", "M": "midfield", "H": "held up"}
# Exeter course report (A/E vs Betfair 30-min, 40+ runners): small local yards underrated, Hobbs & White overbet
LOCAL_PLUS = {"Polly Gundry", "Chris Honour", "Susan Gardner", "Mrs Jane Williams", "Evan Williams", "Chris Down",
              "Keiran Burke", "Nicky Martin"}
LOCAL_MINUS = {"Philip Hobbs & Johnson White", "Linda Blackford"}


def _runs(db, hid: str, before: str) -> list[tuple]:
    return db.execute(
        "SELECT ra.date, ra.course, ru.pos, ru.nf, ru.ovr, ra.field, ru.style, ra.type, ra.cls, ra.going"
        " FROM runs ru JOIN races2 ra USING(race_id) WHERE ru.horse_id = ? AND ra.date < ?"
        " ORDER BY ra.date DESC, ra.off DESC LIMIT 8", (hid, before)).fetchall()


def _desc(r, today: str) -> str:
    d, crs, pos, nf, ovr, field, st, typ, cls, going = r
    days = (date.fromisoformat(today) - date.fromisoformat(d[:10])).days
    res = "PU/F/UR" if (nf or pos is None) else ("WON" if pos == 1 else f"{pos}/{field or '?'}"
                                                 + (f" {ovr:.0f}L" if ovr is not None else ""))
    return f"{_clean(str(crs or ''))} {res}{' ' + STYLE[st] if st in STYLE else ''} ({days}d, {going or '?'})"


def run(hist, api, course: str = "Exeter", day: str = "tomorrow") -> str:
    db = hist.db
    want = _clean(course)
    cards = [rc for rc in api.racecards(day) if _clean(str(rc.get("course") or "")) == want]
    if not cards:
        return f"No {course} racecards for {day} yet (cards usually appear the evening before)."
    today = str(cards[0].get("date") or date.today().isoformat())[:10]
    out = [f"{want.upper()} {today} - Harry's notes (flags = things to look at, not bets)"]
    for rc in sorted(cards, key=lambda r: str(r.get("off_time") or r.get("off") or "")):
        typ = str(rc.get("type") or "")
        name = str(rc.get("race_name") or "")
        hcap = "handicap" in name.lower() or "h'cap" in name.lower()
        steam = code(typ) == "H" and hcap
        out.append("")
        out.append(f"{rc.get('off_time') or rc.get('off') or '?'} · {name[:60]} · {rc.get('race_class') or ''} · "
                   f"{rc.get('distance') or rc.get('distance_f') or ''} · going {rc.get('going') or '?'}")
        if steam:
            out.append("  STEAMER RULE race (handicap hurdle): back anything 3/1-20/1 that shortens 20%+ from 60 to 30 "
                       "min before the off")
        quiet = []
        for rn in rc.get("runners") or []:
            hid = rn.get("horse_id")
            horse = rn.get("horse") or "?"
            trainer = rn.get("trainer") or ""
            runs = _runs(db, hid, today) if hid else []
            flags = []
            if len(runs) >= 2:
                last, prev = runs[0], runs[1]
                if (prev[2] == 1 and not prev[3] and prev[6] in PACE and last[6] in BACK and last[2] not in (None, 1)
                        and not last[3]):
                    flags.append("RULE 6 (won up with the pace, then held up & beaten)")
            if runs:
                last = runs[0]
                if (_clean(str(last[1] or "")) in EXETER_GROUP and not last[3] and last[2] not in (None, 1)):
                    flags.append("stiff-track beaten last time")
                if any(_clean(str(r[1] or "")) == want and r[2] == 1 and not r[3] for r in runs):
                    flags.append(f"won here before (market tends to overrate)")
            sts = [r[6] for r in runs if r[6] in STYLE][:6]
            usual = ""
            if len(sts) >= 2:
                sc = sum({"F": 1, "P": 2, "M": 3, "H": 4}[s] for s in sts) / len(sts)
                usual = "usually " + ("leads" if sc < 1.6 else "prominent" if sc < 2.5 else "midfield" if sc < 3.3
                                      else "held up")
            if trainer in LOCAL_PLUS:
                flags.append(f"{trainer}: underrated here (small sample)")
            if trainer in LOCAL_MINUS:
                flags.append(f"{trainer}: overbet here (small sample)")
            if flags or runs:
                line = f"  {horse} ({trainer}){' · ' + usual if usual else ''}"
                hist_ = " | ".join(_desc(r, today) for r in runs[:2]) if runs else "no runs on file"
                if flags:
                    out.append(line)
                    out.append(f"     last: {hist_}")
                    out.append("     >> " + " · ".join(flags))
                else:
                    quiet.append(f"{horse}: {hist_}")
            else:
                quiet.append(f"{horse}: no runs on file")
        if quiet:
            out.append("  others:")
            out += [f"     {q}" for q in quiet]
    return "\n".join(out)
