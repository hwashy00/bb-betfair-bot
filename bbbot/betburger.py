"""BetBurger value-bet API client."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)


class BetBurgerError(RuntimeError):
    pass


class BetBurgerClient:
    def __init__(self, url: str, token: str, filter_id: str, per_page: int = 50, dump_dir: str | None = None):
        if not token or not filter_id:
            raise BetBurgerError("BB_TOKEN and BB_FILTER_ID must be set")
        self.url = url
        self.token = token
        self.filter_id = filter_id
        self.per_page = per_page
        self.dump_dir = Path(dump_dir) if dump_dir else None
        self.session = requests.Session()
        self.session.headers.update({"accept": "application/json"})

    def fetch(self, dump: bool = False) -> dict:
        resp = self.session.post(
            self.url,
            params={"access_token": self.token, "per_page": self.per_page, "search_filter": [self.filter_id]},
            timeout=10,
        )
        if resp.status_code in (401, 403):
            raise BetBurgerError(f"BetBurger auth failed ({resp.status_code}) - token may have rotated")
        resp.raise_for_status()
        payload = resp.json()
        if dump and self.dump_dir:
            self.dump_dir.mkdir(parents=True, exist_ok=True)
            path = self.dump_dir / f"bb_{int(time.time())}.json"
            path.write_text(json.dumps(payload, indent=2, default=str))
            log.info("dumped response to %s", path)
        return payload
