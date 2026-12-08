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

# Phrases for where a horse raced EARLY. Comments are read clause by clause (split on " - " / commas)
# and the first clause that says where it was decides - later moves ("led 2f out") don't count.
PATTERNS = [
    ("F", r"\bmade (all|most|virtually all)\b|\bset (the |a )?(strong |steady )?pace\b|\bmade (the )?running\b|"
          r"\bdisputed (the )?lead\b|\bwith leader\b|"
          r"\bpressed (the )?leaders?\b|\b(went|soon|straight) (straight )?(to the )?front\b|\bin front\b|"
          r"\bat the head\b|\bsoon led\b|^led\b|\bled early\b|\bled until\b|\bled to\b|\bled briefly\b"),
    ("P", r"\b(front|leading|lead) (group|rank|bunch)\b|\bup with the pace\b|\bwith the pace\b|\bon the pace\b|\bjust behind the pace\b|\bclose to the pace\b|\bbehind the (leaders?|pace)\b|\bprominent\b|"
          r"\btracked (the )?(leaders?|pace)\b|\bchased (the )?(leaders?|pace)\b|\bclose up\b|\bhandy\b|"
          r"\bin touch\b|\bhandily placed\b|\bwell placed\b"),
    ("M", r"\bmid[- ]?(field|division|pack)\b|\bin the pack\b|\bsat mid\b|\bmiddle of the (field|pack)\b"),
    ("H", r"\bheld up\b|\bsettled (at|towards|in) (the )?(rear|back)\b|\b(in|at|towards) (the )?(rear|back)\b|"
          r"\blast group\b|\brear group\b|\bbackmarkers?\b|\brear of the field\b|\bdropped in\b|\bdetached\b|\bslowly away\b|\bdwelt\b|"
          r"\bbehind early\b|\bnear last\b|\bin last\b"),
]
SCORE = {"F": 1, "P": 2, "M": 3, "H": 4}


def style_of_comment(comment: str) -> str | None:
    """Early position from one race comment: first clause that names a position wins."""
    c = (comment or "").lower()
    for clause in re.split(r"\s+[-–]\s+|;|,", c):
        clause = clause.strip()
        for code, pat in PATTERNS:
            if re.search(pat, clause):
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

    def racecards(self, day: str = "today") -> list[dict]:
        """Today's (or tomorrow's) racecards, richest plan endpoint first."""
        last_err = None
        when = datetime.now(timezone.utc).date()
        if day == "tomorrow":
            when = when.fromordinal(when.toordinal() + 1)
        for path in ("/v1/racecards/pro", "/v1/racecards/standard", "/v1/racecards/basic", "/v1/racecards/free"):
            try:
                kw = {"day": day} if path != "/v1/racecards/pro" else {"date": when.isoformat(), "limit": 100}
                data = self._get(path, **kw)
                return data.get("racecards") or []
            except Exception as e:
                last_err = e
        raise RuntimeError(f"racecards: {last_err}")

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
