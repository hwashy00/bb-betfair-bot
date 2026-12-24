import datetime
import math
import random
import sqlite3

import numpy as np

from bbbot import tennis as tn
from bbbot import tennissp as ts


def _sim(path, sloppy, n=14000, seed=5):
    """Fixed skills. Betfair finishes near the truth; 2 hours before it is either well off (sloppy) or already there."""
    r = random.Random(seed)
    db = tn.connect(str(path))
    sn = [a + b for a in "abcdefghij" for b in "klmnop"]
    sk = {s: r.gauss(0, 0.8) for s in sn}
    od, ln = [], []
    d0 = datetime.date(2015, 1, 1)
    for k in range(n):
        d = (d0 + datetime.timedelta(days=int(k * 4380 / n))).isoformat()
        a, b = r.sample(sn, 2)
        lg = lambda x: 1 / (1 + math.exp(-x))  # noqa: E731
        true = sk[a] - sk[b]
        pre = lg(true + r.gauss(0, 0.05 if sloppy else 0.3))      # not sloppy: Betfair knows things we don't, and already knew them
        early = lg(true + r.gauss(0, 0.35 if sloppy else 0.0)) if sloppy else pre
        if r.random() > pre:
            a, b, pre, early = b, a, 1 - pre, 1 - early
        A, B, pw = f"{a.title()} P.", f"{b.title()} P.", (round(0.98 / pre, 3), round(0.98 / (1 - pre), 3))
        od.append(("ATP", d, f"Open {sn[k % 40]}", "Hard", "ATP250", f"R{k}", A, B, "Completed", *pw, *pw, *pw, *pw))
        ln.append(("ATP", d, A, B, str(k), 1 / early, 1 / (1 - early), 1 / pre, 1 / (1 - pre), 50, 1))
    db.executemany("INSERT OR REPLACE INTO todds VALUES (" + ",".join("?" * 17) + ")", od)
    db.executemany("INSERT OR REPLACE INTO tbf_link VALUES (" + ",".join("?" * 11) + ")", ln)
    db.commit()
    db.close()


def test_passes_only_when_the_early_price_is_wrong(tmp_path):
    for name, sloppy in (("a", True), ("b", False)):
        (tmp_path / name).mkdir()
        _sim(tmp_path / name / "tennis.sqlite", sloppy)
        t = ts.run(tmp_path / name)
        assert ("PASSED ·" in t) == sloppy, t
        assert "2026" not in t.split("by year:")[1].split("\n")[0]      # the locked year isn't even counted
        every = t.split("EVERY PLAYER")[1].split("test ")[1].split("%")[0]
        assert -3 < float(every) < 8


def test_todays_prices_and_results_never_go_in(tmp_path):
    p = tmp_path / "tennis.sqlite"
    _sim(p, True, n=3000)
    a = ts.build(tn.connect(str(p)))
    db = sqlite3.connect(p)
    day = db.execute("SELECT MAX(mdate) FROM todds").fetchone()[0]
    db.execute("UPDATE tbf_link SET ew=1.5, el=3.0, prew=1.5, prel=3.0 WHERE mdate=?", (day,))
    db.execute("UPDATE todds SET psw=1.5, psl=3.0 WHERE mdate=?", (day,))
    db.commit()
    b = ts.build(tn.connect(str(p)))
    assert np.allclose(a["X"], b["X"]) and not np.allclose(a["pre"], b["pre"])
    assert np.isfinite(a["X"]).all() and a["X"].shape[1] == len(ts.FEATS)


def test_mismatched_last_trades_are_left_out():
    assert ts._pair(2.0, 2.0) == 0.5 and ts._pair(2.0, 3.0) is None and ts._pair(None, 2.0) is None and abs(ts._pair(1.25, 5.0) - 0.8) < 1e-9


def test_uses_the_file_with_the_betfair_prices(tmp_path):
    tn.connect(str(tmp_path / "tennis.sqlite")).close()
    _sim(tmp_path / "tennis_copy.sqlite", True, n=300)
    assert ts.best_file(tmp_path).endswith("tennis_copy.sqlite")
