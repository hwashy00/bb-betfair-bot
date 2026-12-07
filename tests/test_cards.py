import sqlite3
from datetime import date

from bbbot import cards


class H:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")


class Api:
    def _get(self, path, **p):
        rcs = [{"race_id": f"{p['date']}-{i}", "region": "GB" if i < 3 else "FR",
                "runners": [{"horse_id": "a", "odds": [{"decimal": "4.0", "history": [{"decimal": "5.0"}]}],
                             "wind_surgery": "y" if i == 0 else ""}]} for i in range(4)]
        return {"racecards": rcs, "total": 4}


def test_download_and_coverage():
    h = H()
    n = cards.download(h, Api(), start=date(2025, 1, 1), end=date(2025, 1, 2))
    assert n == 6
    assert cards.download(h, Api(), start=date(2025, 1, 1), end=date(2025, 1, 2)) == 0  # resumed
    cov = cards.coverage(h)
    assert "6 races" in cov and "price history: 6" in cov and "example history" in cov
