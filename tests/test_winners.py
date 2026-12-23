import json
import sqlite3
import zlib

from bbbot import winners
from bbbot.featuretable import COLS


def test_winners_list(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    h.execute("CREATE TABLE cards (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    for rid, day, crs in (("old", "2023-05-01", "Bangor"), ("a", "2024-05-01", "Stratford"), ("b", "2024-06-01", "Taunton"),
                          ("k", "2024-07-01", "Kelso"), ("c", "2025-05-01", "Stratford")):
        for k in range(3):
            f.execute("INSERT INTO features (race_id, horse_id, horse, date, off, course, code, hcap, cls, dist, going5, field, pos1, pos2,"
                      " days_off, age, n_jumps, n_hcap, n_code, bsp, won) VALUES (?,?,?,?,?,?,'H',1,8,20,1,3,?,99,15,6,5,3,5,?,?)",
                      (rid, f"h{k}", f"Horse{k}", day, day, crs, 1 if k == 0 else 4, [6.0, 2.5, 4.0][k], int(k == 0)))
        h.execute("INSERT INTO cards VALUES (?,?,?)", (rid, day, zlib.compress(json.dumps(
            {"runners": [{"horse_id": f"h{k}", "trainer": f"T{k}", "jockey": "J(3)", "headgear": "p"} for k in range(3)]}).encode())))
    f.commit()
    h.commit()
    hp = str(tmp_path / "history.sqlite")
    t = winners.run(hp, tmp_path)
    assert t.count("Horse0 · SP 6.0") == 2 and "2 winners from 6 runners" in t and "KELSO" not in t
    assert "form X1 · 15 days · last ran Bangor · five 1-1 · aged 6 · T0 / J(3)" in t and "last ran Stratford · five 2-2" in t
    assert "beat the favourite Horse1 (2.5, form X4, T1)" in t and "won last time: 100% of winners v 33% of runners" in t
    assert "TAUNTON" not in winners.run(hp, tmp_path, "2024", "stratford")
    assert "kept back" in winners.run(hp, tmp_path, "2025")
