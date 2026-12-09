import json
import pathlib
import random
import tempfile

from bbbot import oldraces
from bbbot.factors import build_index, factor_test
from bbbot.history import History


class Api:
    def __init__(self):
        self.rng = random.Random(4)

    def _get(self, path, **p):
        tid = path.split("/")[3]
        year = p["start_date"][:4]
        races = []
        for k in range(30):
            runners = []
            for pos, h in enumerate(self.rng.sample(range(8), 5), 1):
                runners.append({"horse_id": f"h{h}", "horse": f"H{h}", "position": str(pos), "ovr_btn": str(pos * 4),
                                "or": str(100 + h), "sp_dec": str(2 + pos), "trainer_id": "t2" if h == 3 else tid})
            races.append({"race_id": f"{tid}-{year}-{k}", "date": f"{year}-0{1 + k % 9}-{10 + k % 18}",
                          "course": "Newbury", "type": "Hurdle", "race_name": "Handicap Hurdle", "going": "Soft",
                          "dist_f": "16f", "region": "GB", "class": "Class 4", "runners": runners})
        return {"results": races[p["skip"]:p["skip"] + 100], "total": len(races)}


def test_old_download_and_fair_sp(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    h.db.execute("CREATE TABLE runs (trainer_id TEXT)")
    h.db.execute("INSERT INTO runs VALUES ('t1')")
    h.db.commit()
    n = oldraces.download(h, Api(), first=2022, last=2023)
    assert n == 2 * 30 * 2  # t1 and snowballed t2, both years
    assert oldraces.download(h, Api(), first=2022, last=2023) == 0  # resumable
    h.db.execute("DROP TABLE runs")
    build_index(h)
    txt = factor_test(h, min_n=5, era=("2016-01-01", "2023-12-31"))
    assert "OLD SEASONS 2016-2023 · 0% at real Betfair BSP" in txt and "A/E" in txt
