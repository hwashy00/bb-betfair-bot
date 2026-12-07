from datetime import datetime, timedelta, timezone

from bbbot.pace import _find_runner_comments, style_of_comment, style_of_runs
from bbbot.racing import PlaceAlert, Race


def test_comment_styles():
    assert style_of_comment("Made all, kept on well") == "F"
    assert style_of_comment("Led until headed 2 out, weakened") == "F"
    assert style_of_comment("Tracked leaders, ridden 2f out, one pace") == "P"
    assert style_of_comment("Held up in rear, stayed on final furlong") == "H"
    assert style_of_comment("Midfield, never on terms") == "M"
    assert style_of_comment("Fell 4 out") is None


def test_runs_average():
    assert style_of_runs(["Made all", "Led to 3f out", "Prominent, led 2f out"]) == ("F", 3)
    assert style_of_runs(["Held up", "In rear", "Tracked leaders"])[0] == "H"
    assert style_of_runs(["Fell"]) == (None, 0)


def test_find_comments_any_shape():
    data = {"results": [{"runners": [{"horse_id": "hrs_1", "comment": "Made all"},
                                     {"horse_id": "hrs_2", "comment": "Held up"}]},
                        {"runners": [{"horse_id": "hrs_1", "comment": "Led briefly"}]}]}
    out = []
    _find_runner_comments(data, "hrs_1", out)
    assert out == ["Made all", "Led briefly"]


def test_alert_shows_style():
    r = Race("Kempton", datetime.now(timezone.utc) + timedelta(minutes=9), "1", "2", 3, {}, 50000)
    a = PlaceAlert(r, 1, "Captain Ted", 4.6, 4.3, 0.23, 0.05, 30, 1.85, 4.55, 13, style="H")
    assert "hold-up" in a.text()
