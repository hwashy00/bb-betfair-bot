import json

from bbbot import football as fb
from bbbot import gapmodel as gm
from bbbot import xg


def test_names_match_across_sites():
    assert xg.sim("Man United", "Manchester United") == 1.0
    assert xg.sim("Wolves", "Wolverhampton Wanderers") == 1.0
    assert xg.sim("Nott'm Forest", "Nottingham Forest") > 0.9
    assert xg.sim("Ath Madrid", "Atletico Madrid") == 1.0
    assert xg.sim("Paris SG", "Paris Saint Germain") == 1.0
    assert xg.sim("Arsenal", "Aston Villa") < 0.6


def _teams():
    def hist(h_a, d, x, xa, sc, mi):
        return {"h_a": h_a, "date": d + " 15:00:00", "xG": str(x), "xGA": str(xa), "npxG": str(x), "npxGA": str(xa),
                "ppda": {"att": 300, "def": 30}, "ppda_allowed": {"att": 200, "def": 25}, "deep": 7,
                "deep_allowed": 3, "scored": sc, "missed": mi}
    return {"1": {"title": "Manchester United", "history": [hist("h", "2019-08-11", 2.1, 0.7, 4, 0)]},
            "2": {"title": "Chelsea", "history": [hist("a", "2019-08-11", 0.7, 2.1, 0, 4)]}}


def test_parse_embedded_page_json():
    raw = json.dumps(_teams()).replace('"', "\\x22")
    page = "<script>var teamsData = JSON.parse('" + raw + "');</script>"
    d = xg.parse_page(page)
    assert d["teams"]["1"]["title"] == "Manchester United"


def test_link_and_gap_inputs(tmp_path):
    path = str(tmp_path / "f.sqlite")
    db = fb.connect(path)
    xg._ensure(db)
    rows = xg.team_rows("EPL", "1920", _teams())
    assert rows[0][10] == 10.0  # ppda = 300/30
    db.executemany("INSERT INTO us_team VALUES (" + ",".join("?" * 16) + ")", rows)
    row = dict.fromkeys(fb.FIELDS)
    row.update(season="1920", div="E0", date="2019-08-11", home="Man United", away="Chelsea", fthg=4, ftag=0)
    db.execute(f"INSERT INTO fb VALUES ({','.join('?' * len(fb.FIELDS))})", tuple(row[f] for f in fb.FIELDS))
    db.commit()
    summary = xg.link(db)
    assert "linked 1 of 1" in summary
    x = db.execute("SELECT xgh, xga, ppdah, deepa FROM xg").fetchone()
    assert x == (2.1, 0.7, 10.0, 7.0)


def test_gapmodel_uses_xg_top5(tmp_path, monkeypatch):
    from tests.test_gapmodel import _sim
    monkeypatch.setattr(gm, "MIN_FIT", 300)
    monkeypatch.setattr(gm, "SHUFFLES", 50)
    path = str(tmp_path / "f.sqlite")
    _sim(path, soft_noise=0.05)
    db = fb.connect(path)
    xg._ensure(db)
    db.execute("INSERT INTO xg SELECT div, date, home, away, hst * 0.35, ast * 0.35, hst * 0.3, ast * 0.3, "
               "10, 10, 5, 5 FROM fb")
    db.commit()
    out = gm.run(path, top5=True)["summary"]
    assert out.startswith("TOP 5 LEAGUES ONLY")
    block = out.split("\nXG\n")[1].split("\nNPXG")[0]
    assert "Pinnacle open  n" in block and "best open      n" in block
