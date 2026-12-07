"""Running style for every horse, automatically, from The Racing API's post-race comments.

Each morning: today's racecards -> for each runner its recent results -> the analyst comment from
each run ("made all", "tracked leaders", "held up in rear") -> a style:
  F front-runner · P prominent · M midfield · H hold-up
Used to tag racing alerts and to split racing CLV by style (is the front-runner idea real?).
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from .matcher import norm

log = logging.getLogger(__name__)

BASE = "https://api.theracingapi.com"
STYLE_ICON = {"F": "🏃 front-runner", "P": "↗️ prominent", "M": "➖ midfield", "H": "🐢 hold-up"}

# order matters: first match wins, most specific first
PATTERNS = [
    ("F", r"\bmade (all|most|virtually all)\b|\bset (the )?(pace|strong pace)\b|\bmade (the )?running\b|"
          r"\bled\b|\bdisputed (the )?lead\b|\bwith leader\b|\bpressed leader\b|"
          r"\b(went|soon|straight) (straight )?(to the )?front\b|\bin front\b|\bat the head\b"),
    ("P", r"\bprominent\b|\btracked (the )?leaders?\b|\bchased (the )?leaders?\b|\bclose up\b|\bhandy\b|"
          r"\bchased leader\b|\bin touch\b|\bclose[ -]up\b"),
    ("H", r"\bheld up\b|\bin rear\b|\btowards rear\b|\bdropped in\b|\bbehind\b|\bwell in rear\b|"
          r"\bdetached\b|\bslowly away\b|\bdwelt\b"),
    ("M", r"\bmidfield\b|\bmid[- ]division\b|\bmid-pack\b"),
]
SCORE = {"F": 1, "P": 2, "M": 3, "H": 4}


def style_of_comment(comment: str) -> str | None:
    c = (comment or "").lower()
    # "led" inside "led until"/"led briefly" still means it raced up front early
    for code, pat in PATTERNS:
        if re.search(pat, c):
            return code
    return None


def style_of_runs(comments: list[str], min_runs: int = 2) -> tuple[str | None, int]:
    """(style, runs used) from the most recent comments (newest first, up to 6)."""
    codes = [s for s in (style_of_comment(c) for c in comments[:6]) if s]
    if len(codes) < min_runs:
        return None, len(codes)
    avg = sum(SCORE[c] for c in codes) / len(codes)
    style = "F" if avg < 1.6 else "P" if avg < 2.5 else "M" if avg < 3.3 else "H"
    return style, len(codes)


def _find_runner_comments(obj, horse_id: str, out: list) -> None:
    """Walk any JSON shape and collect `comment`s on runner objects for this horse (newest first as given)."""
    if isinstance(obj, dict):
        if obj.get("horse_id") == horse_id and obj.get("comment"):
            out.append(str(obj["comment"]))
        for v in obj.values():
            _find_runner_comments(v, horse_id, out)
    elif isinstance(obj, list):
        for v in obj:
            _find_runner_comments(v, horse_id, out)


class RacingApi:
    def __init__(self, user: str, password: str, cache_dir: str = "."):
        self.s = requests.Session()
        self.s.auth = (user, password)
        self.last = 0.0
        self.requests = 0
        self.cache = Path(cache_dir) / "pace_cache.json"
        self.styles: dict[str, tuple[str, int]] = {}  # norm(horse) -> (style, runs)
        self.day = ""
        try:
            d = json.loads(self.cache.read_text())
            self.day, self.styles = d.get("day", ""), {k: tuple(v) for k, v in d.get("styles", {}).items()}
        except Exception:
            pass

    def _get(self, path: str, **params):
        for _ in range(3):
            gap = 0.25 - (time.time() - self.last)  # paid plans: 5 requests/second
            if gap > 0:
                time.sleep(gap)
            self.last = time.time()
            r = self.s.get(f"{BASE}{path}", params=params, timeout=30)
            self.requests += 1
            if r.status_code == 429:
                time.sleep(2)
                continue
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code} {r.text[:200]}")
            return r.json()
        raise RuntimeError("rate limited")

    def todays_runners(self, regions: tuple = ("GB", "IRE")) -> list[tuple[str, str, str]]:
        """[(horse_id, horse, course)] for today's UK/IRE racecards (first plan endpoint that works)."""
        last_err = None
        for path in ("/v1/racecards/standard", "/v1/racecards/basic", "/v1/racecards/free"):
            try:
                data = self._get(path, day="today")
            except Exception as e:
                last_err = e
                continue
            out = []
            for rc in (data.get("racecards") or []):
                reg = str(rc.get("region") or "").upper()
                if regions and reg and reg not in regions:
                    continue
                for rn in rc.get("runners") or []:
                    if rn.get("horse_id"):
                        out.append((rn["horse_id"], rn.get("horse", ""), rc.get("course", "")))
            return out
        raise RuntimeError(f"racecards: {last_err}")

    def comments(self, horse_id: str) -> list[str]:
        last_err = None
        for path in (f"/v1/racecards/{horse_id}/results", f"/v1/horses/{horse_id}/results"):
            try:
                data = self._get(path)
            except Exception as e:
                last_err = e
                continue
            out: list[str] = []
            _find_runner_comments(data, horse_id, out)
            return out
        raise RuntimeError(f"horse results: {last_err}")

    def refresh(self, force: bool = False) -> int:
        """Work out styles for today's runners once a day. Returns how many horses got a style."""
        today = datetime.now(timezone.utc).date().isoformat()
        if self.day == today and self.styles and not force:
            return len(self.styles)
        runners = self.todays_runners()
        styles: dict[str, tuple[str, int]] = {}
        for horse_id, horse, _course in runners:
            key = norm(re.sub(r"\s*\([A-Z]{2,3}\)\s*$", "", horse))  # drop "(IRE)", "(FR)"
            if key in styles:
                continue
            try:
                st, n = style_of_runs(self.comments(horse_id))
            except Exception as e:
                if "401" in str(e) or "403" in str(e):
                    # plan doesn't include horse form: stop for today instead of hammering every horse
                    log.warning("pace: horse form not on this Racing API plan (%s) - no styles today", e)
                    break
                log.warning("pace %s: %s", horse, e)
                continue
            if st:
                styles[key] = (st, n)
        self.day, self.styles = today, styles
        try:
            self.cache.write_text(json.dumps({"day": today, "styles": styles}))
        except Exception:
            pass
        log.info("pace: styles for %d of %d runners today (%d requests)", len(styles), len(runners), self.requests)
        return len(styles)

    def style(self, horse: str) -> str | None:
        key = norm(re.sub(r"\s*\([A-Z]{2,3}\)\s*$", "", horse or ""))
        hit = self.styles.get(key)
        return hit[0] if hit else None
