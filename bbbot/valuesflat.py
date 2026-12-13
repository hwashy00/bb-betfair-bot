"""FLAT value list - separate from jumps (own model, own table, own tally).

Rule from the Flat exam on unseen 2026 races (all from the random 1-in-3 sample, so not biased):
GB Class 5-7 handicaps, bookie first-show price 4/1-19/1 and at least 10% bigger than our price
-> +64% ROI (293 bets, 1.29 vs same price). Class 4 about break-even, Ireland and non-handicaps lost.
TEST: logged and settled like the jumps list. Back at the first-show price or not at all.
"""
from __future__ import annotations

import re
from datetime import date

from .factors import code
from .values import GAP, HI, LO, _frac, markers, price_race, t24

MODEL_FILE = "value_model_flat.json"
TABLE = "valuepicks_flat"
TITLE = "🏇 FLAT value list"


def class_num(rc: dict) -> int | None:
    m = re.search(r"(\d)", str(rc.get("race_class") or ""))
    return int(m.group(1)) if m else None


def todays(hist, api, model: dict | None, day: str, cards: list | None = None) -> list[dict]:
    if not model:
        return []
    if cards is None:
        cards = api.racecards("tomorrow") if day > date.today().isoformat() else api.racecards()
    picks = []
    from .values import day_plan
    plan = day_plan(cards)
    for rc in cards:
        if str(rc.get("region", "")).upper() != "GB" or code(str(rc.get("type") or "")) != "F":
            continue
        name = str(rc.get("race_name") or "").lower()
        if not ("handicap" in name or "h'cap" in name) or (class_num(rc) or 0) < 5:
            continue
        for r in price_race(hist, model, rc, day, plan):
            if r["ours"] and r["price"] and LO <= r["price"] <= HI and r["ours"] * r["price"] >= GAP:
                field = len(rc.get("runners") or [])
                picks.append({**r, "race_id": rc.get("race_id"), "race": f"{rc.get('course')} {t24(rc.get('off_time'))}",
                              "edge": r["ours"] * r["price"] - 1, "how": _flat_how(field), "watch": False,
                              "cls": f"C{class_num(rc)}", "marks": markers(r, r["ours"] * r["price"] - 1)})
    picks.sort(key=lambda p: p["race"])
    return picks


def _flat_how(field: int) -> str:
    """Flat exam: EW paid in 5-11 runners (8-11: place part +33%); big-field handicaps 12-15 lost (only 73 bets)."""
    if field >= 12:
        return "WIN only (big field: EW lost in testing)"
    if field >= 8:
        return "EW"
    if field >= 5:
        return "EW (2 places)"
    return "WIN only"


def text(picks: list[dict], when: str, model: dict | None) -> str:
    if not model:
        return f"{TITLE}: no model yet - run valuefit --flat"
    head = (f"{TITLE} {when} ({len(picks)}) – GB Class 5-7 handicaps, best BOOKIE price 10%+ bigger than our odds, "
            f"4/1-19/1. Separate tally from jumps. Bet at the price shown or not at all. (model {model.get('fitted')})")
    lines = [head] if picks else [head, "  none"]
    for p in picks:
        lines.append(f"• {p['race']} · {p['horse']} · ours {_frac(1 / p['ours'])} vs {p['price']:.2f} {p['bookie']}"
                     f" (+{p['edge']:.0%}) · {p.get('cls')} → {p['how']}")
        for mark, tok, x in p.get("why") or []:
            lines.append(f"    {mark} {tok} (×{x:.2f})")
    return "\n".join(lines)


def message(hist, api, base, day: str, when: str, log_it: bool = True) -> str:
    from . import values
    model = values.load(base, MODEL_FILE)
    picks = todays(hist, api, model, day)
    if log_it:
        values.log(hist, picks, day, TABLE)
    return (text(picks, when, model) + "\n\n" + values.slip(picks, None, "🧾 FLAT SLIP") + "\n\n"
            + values.report(hist, TABLE, TITLE))
