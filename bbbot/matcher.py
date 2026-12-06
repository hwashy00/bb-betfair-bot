"""Match a BetBurger signal to a Betfair Match Odds market and runner.

Pure functions here; Betfair calls live in betfair.py.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

MARKET_ID_RE = re.compile(r"\b1\.\d{6,}\b")
SELECTION_RE = re.compile(r"selection(?:_?id)?[=/:](\d+)", re.I)
STOPWORDS = {"fc", "afc", "cf", "sc", "ac", "fk", "sk", "bk", "if", "the", "club", "de", "cd", "ud", "united"}
DRAW_NAMES = {"the draw", "draw"}


def extract_ids(links: list[str]) -> tuple[str | None, int | None]:
    market_id = selection_id = None
    for link in links:
        if market_id is None and (m := MARKET_ID_RE.search(link)):
            market_id = m.group(0)
        if selection_id is None and (s := SELECTION_RE.search(link)):
            selection_id = int(s.group(1))
    return market_id, selection_id


def norm(name: str) -> str:
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9 ]", " ", name.lower())
    tokens = [t for t in name.split() if t not in STOPWORDS]
    return " ".join(tokens) or name.strip()


def similarity(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    return SequenceMatcher(None, a, b).ratio()


def pick_event_name(event_names: list[str], home: str, away: str, threshold: float = 0.7) -> int | None:
    """Betfair event names look like 'Arsenal v Chelsea'. Returns the index of the best match."""
    best_i, best = None, 0.0
    for i, name in enumerate(event_names):
        parts = re.split(r"\s+(?:v|vs|@)\s+", name, maxsplit=1, flags=re.I)
        if len(parts) != 2:
            continue
        score = min(similarity(parts[0], home), similarity(parts[1], away))
        if score > best:
            best_i, best = i, score
    return best_i if best >= threshold else None


def pick_runner(
    runners: list[tuple[int, str]], outcome: str, home: str, away: str, threshold: float = 0.7
) -> int | None:
    """runners = [(selection_id, runner_name)]. outcome in home|away|draw."""
    if outcome == "draw":
        for sid, name in runners:
            if name.strip().lower() in DRAW_NAMES:
                return sid
        return None
    target = home if outcome == "home" else away if outcome == "away" else None
    if target is None:
        return None
    best_sid, best = None, 0.0
    for sid, name in runners:
        if name.strip().lower() in DRAW_NAMES:
            continue
        sc = similarity(name, target)
        if sc > best:
            best_sid, best = sid, sc
    return best_sid if best >= threshold else None
