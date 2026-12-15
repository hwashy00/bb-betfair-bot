import math
import random
import sqlite3
from datetime import date, timedelta
from unittest import mock

from bbbot import dartsbf, dartsstat, dartsmine as M


def _db(n=9000, seed=3, edge=0.6):
    """Players whose recent average is up on their long-run level win more than the price (which ignores form)."""
    rnd = random.Random(seed)
    names = [f"Player {chr(65 + i // 26)}{chr(97 + i % 26)}" for i in range(40)]  # letters only: norm() drops digits
    level = {p: rnd.uniform(88, 100) for p in names}
    form = {p: 0.0 for p in names}
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    for i in range(n):
        if i % 50 == 0:
            for p in names:
                form[p] = rnd.gauss(0, 3)  # form spells last a while
        a, b = rnd.sample(names, 2)
        day = (date(2019, 1, 1) + timedelta(days=i * 2900 // n)).isoformat()  # 2019 .. end of 2026
        x = (level[a] - level[b]) / 6
        p = 1 / (1 + math.exp(-x))
        tp = 1 / (1 + math.exp(-(x + edge * (form[a] - form[b]) / 3)))
        win_a = rnd.random() < tp
        db.execute("INSERT INTO st_match (match_id, league, season, day, home, away, score_h, score_a, avg_h, avg_a)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (i, "European Darts Open", day[:4], day, a, b, 6 if win_a else 3, 3 if win_a else 6,
                    level[a] + form[a] + rnd.gauss(0, 2), level[b] + form[b] + rnd.gauss(0, 2)))
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{i}", f"E{i}", "MATCH_ODDS", day, "", "",
                                                                      f"{a} v {b}", "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, a, int(win_a), round(1 / p, 2), round(1 / p, 2)),
                        (f"1.{i}", 2, b, int(not win_a), round(1 / (1 - p), 2), round(1 / (1 - p), 2))])
    return db


def test_miner_finds_form_and_luck_is_low():
    out = M.run(_db(), shuffles=3)
    assert "rules tested" in out and "by luck" in out
    both = int(out.split("pass LEARN + CHECK: ")[1].split()[0])
    luck = float(out.split("by luck: ")[1].split()[0])
    assert both > max(5, 3 * luck)
    assert "form_gap top" in out or "my_form top" in out
    assert "real best beats 100% of shuffled bests" in out and "VERDICT:" in out and "LOCKED 2026" in out


def test_no_edge_means_few_survivors():
    out = M.run(_db(n=6000, edge=0.0), shuffles=3)
    both = int(out.split("pass LEARN + CHECK: ")[1].split()[0])
    assert both <= 15  # pure noise: a handful at most, like the shuffled runs
    assert "no better than the best luck produces" in out or "beats 100%" not in out


def test_cli_writes_report(tmp_path):
    import bbbot.__main__ as m
    sent = []
    cfg = mock.Mock(telegram_token="", telegram_chat_id="")
    import sys
    with mock.patch.object(m, "Config", return_value=cfg), mock.patch.object(sys, "argv", ["x", "dartsmine",
                                                                                          "--shuffles=2"]), \
            mock.patch("bbbot.darts.db_file", return_value=str(tmp_path / "darts.sqlite")), \
            mock.patch("bbbot.dartsmine.run", return_value="⛏ report") as run, \
            mock.patch("bbbot.notify.Notifier.send", lambda self, t: sent.append(t)):
        m.main(["dartsmine", "--shuffles=2"])
    assert run.call_args.kwargs["shuffles"] == 2 and sent == ["⛏ report"]


def test_worlds_mode():
    import sys as _s
    _s.path.insert(0, "tests")
    from test_dartsworlds import _db as wdb
    out = M.run(wdb(), shuffles=2, worlds=True)
    assert "WORLD CHAMPIONSHIP ONLY" in out and "rules tested" in out
    assert "my_worlds" in out or "worlds_gap" in out or "No rule passed" in out


def test_cli_worlds_flag():
    import sys
    import bbbot.__main__ as m
    cfg = mock.Mock(telegram_token="", telegram_chat_id="")
    with mock.patch.object(m, "Config", return_value=cfg), mock.patch.object(sys, "argv", ["x", "dartsmine",
                                                                                          "--worlds"]), \
            mock.patch("bbbot.darts.db_file", return_value="/tmp/x/darts.sqlite"), mock.patch("bbbot.darts.connect"), \
            mock.patch("bbbot.dartsmine.run", return_value="⛏") as run, mock.patch("bbbot.notify.Notifier.send"):
        m.main(["dartsmine", "--worlds"])
    assert run.call_args.kwargs["worlds"] is True
    assert str(run.call_args.kwargs["out_path"]).endswith("darts_mine_worlds.txt")
