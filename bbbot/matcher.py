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


def similarity_loose(a: str, b: str) -> float:
    """For players and US teams: 'Carlos Alcaraz' ~ 'C Alcaraz', 'Los Angeles Lakers' ~ 'LA Lakers'.
    Not used for football, where shared surnames-style tokens ('Madrid') would mislead."""
    base = similarity(a, b)
    ta, tb = norm(a).split(), norm(b).split()
    if ta and tb and ta[-1] == tb[-1] and len(ta[-1]) >= 4:
        return max(base, 0.85)
    return base


def pick_event_name(event_names: list[str], home: str, away: str, threshold: float = 0.7,
                    loose: bool = False) -> int | None:
    """Betfair event names look like 'Arsenal v Chelsea' (or 'Away @ Home' for US sports).
    Either orientation is accepted. Returns the index of the best match."""
    sim = similarity_loose if loose else similarity
    best_i, best = None, 0.0
    for i, name in enumerate(event_names):
        parts = re.split(r"\s+(?:v|vs|@)\s+", name, maxsplit=1, flags=re.I)
        if len(parts) != 2:
            continue
        score = max(min(sim(parts[0], home), sim(parts[1], away)),
                    min(sim(parts[0], away), sim(parts[1], home)))
        if score > best:
            best_i, best = i, score
    return best_i if best >= threshold else None


def pick_runner(
    runners: list[tuple[int, str]], outcome: str, home: str, away: str, threshold: float = 0.7,
    loose: bool = False,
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
        sc = (similarity_loose if loose else similarity)(name, target)
        if sc > best:
            best_sid, best = sid, sc
    return best_sid if best >= threshold else None
