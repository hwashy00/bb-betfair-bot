"""Optional Telegram alerts."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)


import os as _os

# Harry 21 Dec: the OLD racing models (core picks, miner probation, value lists, BSP paper bots) keep logging and
# keep their tallies, but no longer send Telegram messages - he ended up betting them. BB_OLD_ALERTS=on brings them back.
OLD_ALERTS = _os.environ.get("BB_OLD_ALERTS") == "on"


class Notifier:
    def __init__(self, token: str = "", chat_id: str = ""):
        self.token, self.chat_id = token, chat_id
        self.sent: dict[str, float] = {}
        self._offset: int | None = None
        self.pending: list[str] = []

    def commands(self) -> list[str]:
        """New /commands sent to the bot from YOUR chat only (others are ignored)."""
        out, self.pending = self.pending, []
        if not (self.token and self.chat_id):
            return out
        params = {"timeout": 0, "allowed_updates": '["message"]'}
        if self._offset is not None:
            params["offset"] = self._offset
        try:
            r = requests.get(f"https://api.telegram.org/bot{self.token}/getUpdates", params=params, timeout=10)
            updates = r.json().get("result", [])
        except Exception as e:
            log.warning("telegram poll failed: %s", e)
            return out
        for u in updates:
            self._offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if str(msg.get("chat", {}).get("id")) != str(self.chat_id):
                continue
            text = (msg.get("text") or "").strip().lower()
            if text.startswith("/"):
                out.append(text.split()[0].split("@")[0])
        return out

    def send(self, text: str) -> None:
        log.info("ALERT %s", text.replace("\n", " | "))
        if not (self.token and self.chat_id):
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                data={"chat_id": self.chat_id, "text": text},
                timeout=10,
            )
        except Exception as e:
            log.warning("telegram failed: %s", e)

    def once(self, key: str, price: float, text: str) -> None:
        """Alert once per key, or again only if the price has improved by 3%+ (not every tick)."""
        old = self.sent.get(key)
        if old is not None and price < old * 1.03:
            return
        self.sent[key] = price
        self.send(text if old is None else f"🔁 Better price now (was {old:.2f})\n" + text)
