"""Optional Telegram alerts."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, token: str = "", chat_id: str = ""):
        self.token, self.chat_id = token, chat_id
        self.sent: dict[str, float] = {}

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
