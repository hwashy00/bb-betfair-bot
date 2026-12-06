"""Optional Telegram alerts."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)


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
        """Alert once per key, or again only if the price has improved."""
        if key in self.sent and price <= self.sent[key]:
            return
        self.sent[key] = price
        self.send(text)
