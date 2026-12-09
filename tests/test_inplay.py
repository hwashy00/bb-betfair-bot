import json
import random
import zlib

from bbbot import bffb
from bbbot import football as fb
from bbbot import inplay as ip


def _path(goal_min=None, scorer=0, red_min=None, n=110):
    """Fake in-play path: home 3.0 / draw 3.3 / away 2.4 until a goal moves the scorer short and the draw out."""
    p, out = [3.0, 3.3, 2.4], []
    for t in range(n):
        if goal_min is not None and t == goal_min:
            p = [1.6, 4.0, 6.0] if scorer == 0 else [7.0, 4.5, 1.45]
        if red_min is not None and t == red_min:  # red card to the away favourite: home in, DRAW IN too
            p = [2.6, 3.0, 3.1]
        out.append(list(p))
    return out


def test_goal_detection():
    assert ip.first_goal(_path(goal_min=23, scorer=0)) == (23, 0)
    assert ip.first_goal(_path(goal_min=70, scorer=2)) == (70, 2)
    assert ip.first_goal(_path()) is None
    assert ip.first_goal(_path(red_min=30)) is None  # red card isn't a goal
    assert ip.match_minute(70) == 55 and ip.match_minute(30) == 30


def test_scan_finds_a_planted_overreaction(tmp_path):
    """Underdog (home, 3.0 pre-match) scores; its price says ~55% but in this world it only wins 35% of the time."""
    rnd = random.Random(1)
    db = fb.connect(str(tmp_path / "f.sqlite"))
    bffb._ensure(db)
    mo, ips = [], []
    for k in range(400):
        mid = f"1.{k}"
        dog_scores = k % 2 == 0
        path = _path(goal_min=20 + k % 40, scorer=0 if dog_scores else 2)
        if dog_scores:
            winner = 0 if rnd.random() < 0.35 else (1 if rnd.random() < 0.5 else 2)
        else:
            winner = 2 if rnd.random() < 0.80 else 1
        day = f"20{17 + k % 4}-0{1 + k % 9}-10"
        mo.append((mid, day, day + "T15:00", "A v B", "A", "B", "GB", winner, 3.1, 3.3, 2.45, 3.0, 3.3, 2.4,
                   3.0, 3.3, 2.4))
        ips.append((mid, day + "T15:00", len(path), zlib.compress(json.dumps(path).encode())))
    bffb._flush(db, mo, [], ips)
    txt = ip.run(db)
    assert "first goal found in 400 (100%" in txt
    line = next(x for x in txt.split("\n") if x.strip().startswith("2.5-4 31-60'"))
    assert "priced 60%" in line and "actual 3" in line and "gap -" in line   # planted: ~35% actual vs 60% priced
    assert "UNDERDOG SCORED" in txt and "lay dog" in txt
