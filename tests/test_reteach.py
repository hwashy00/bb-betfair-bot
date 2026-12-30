import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import livecheck, ownlive, ownsp, reteach as rt
from tests.test_ownsp import _world as _figures


def _dated(races=2400):
    d, r = _figures(races=races)
    k = d["ids"]
    d["day"] = np.array([f"{2016 + int(i * 11 / races)}-{1 + i % 12:02d}-05" for i in k])
    return d, r


def test_nothing_it_prices_is_ever_in_what_it_learnt(monkeypatch):
    d, _r = _dated()
    seen = {}
    monkeypatch.setattr(ownsp, "fit", lambda e, *_a, **k: seen.update(day=e["day"], year=e["year"], ids=e["ids"], k=k) or {})
    rt.teach(d, "2026-09-01")
    assert max(seen["day"].tolist()) < "2026-09-01" and seen["k"] == {"last_too": True} and set(seen["year"]) == {2023, 2024}
    assert max(seen["day"][seen["year"] == 2023].tolist()) < "2025-09-01" <= min(seen["day"][seen["year"] == 2024].tolist()) and seen["ids"].max() + 1 == len(set(seen["ids"]))
    assert all(before <= a < z for before, a, z in rt.CUTS)


def test_it_learns_a_change_and_the_usual_fit_is_as_it_was():
    d, r = _dated()
    new = d["day"] >= "2023-01-01"                                              # from 2023 a figure starts to count that never did
    j = ownsp.BASE.index("claim") if "claim" in ownsp.BASE else len(ownsp.BASE) + 1 + ownsp.MORE.index("claim")
    d["X"][:, j] = r.normal(size=len(new))
    d["bsp"] = 1 / ownsp.share(np.log(1 / d["bsp"]) + np.where(new, 1.0, 0.0) * d["X"][:, j], d["ids"])
    late = rt.some(d, d["day"] >= "2026-01-01")
    old = ownsp.fit(rt.some(d, d["day"] < "2025-01-01") | dict(year=np.array([min(int(x[:4]), 2024) for x in d["day"][d["day"] < "2025-01-01"]])), 80)
    err = lambda m: np.abs(np.log(ownsp.apply(m, late) / late["bsp"])).mean()  # noqa: E731
    assert err(rt.teach(d, "2026-01-01", 80)) < err(old) - 0.03
    e, _ = _figures()
    assert ownsp.fit(e, 40) == ownsp.fit(e, 40, last_too=False) and ownsp.fit(e, 40)["trees"] != ownsp.fit(e, 40, last_too=True)["trees"]


def _x(old, new, n=6000):
    r = np.random.default_rng(3)
    k = np.arange(n) // 8
    best, gap = np.exp(r.uniform(1.2, 3, n)), r.normal(0, 0.4, n)
    day = np.array([("2025-04-01", "2025-10-05", "2026-02-02", "2026-10-03", "2026-11-20", "2026-12-28")[i % 6] for i in k], object)
    sp = best * np.exp(-0.6 * gap + r.normal(0, 0.2, n))
    return dict(day=day, race=k.astype(str).astype(object), best=best, sp=sp, old=best * np.exp(-gap * old - r.normal(0, 1 - old, n)), new=best * np.exp(-gap * new - r.normal(0, 1 - new, n)))


def _bets(w25, w26, seed=0):
    r = np.random.default_rng(seed)
    return [dict(race=f"r{k}", day=f"{2025 + k % 2}-11-01", paid=8 * (1 + (w26 if k % 2 else w25) + r.normal(0, 0.05)), bsp=8.0, won=k % 8 == 0) for k in range(400)]


def test_the_verdict():
    t = rt.report(_bets(0.2, 0.2), _bets(0.25, 0.25), _x(0.6, 0.9))
    assert "SWITCH TO THE NEWER BOT" in t and "nan" not in t and "the live days alone: 1000 horses" in t and "PASSED" not in t, t
    assert "KEEP THE ONE WE HAVE" in rt.report(_bets(0.2, 0.2), _bets(0.25, 0.15), _x(0.6, 0.9))
    assert "KEEP THE ONE WE HAVE" in rt.report(_bets(0.2, 0.2), _bets(0.25, 0.25), _x(0.8, 0.8))
    assert "  TOO FEW TO SAY" in rt.report(_bets(0.2, 0.2), _bets(0.25, 0.25), {k: v[:300] for k, v in _x(0.6, 0.9).items()})


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {"w": 1.0})
    monkeypatch.setattr(ownsp, "fit", lambda e, *_a, **_k: {"w": 0.98})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float) * mo["w"])
    _world(tmp_path, 10.0)
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("UPDATE features SET cls = 9")
    f.commit()
    f.close()
    monkeypatch.setattr(livecheck, "logged", lambda h: ([dict(day="2026-12-27", race="not there", hid="h1", region="GB", px={"Coral": 6.0}, sp=5.0)], {}))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--reteach"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "teaching it on everything before 2025-01-01" in t and "the bot we have: 433 bets" in t and "VERDICT" in t and t.rstrip().endswith("FINISHED"), t
    assert not list(tmp_path.glob("*.json")) and not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
