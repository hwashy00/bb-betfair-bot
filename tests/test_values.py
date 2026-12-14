

def test_past_day_uses_logged_price_and_results(tmp_path, monkeypatch):
    import re
    from bbbot import values
    from bbbot.history import History
    h = History(str(tmp_path / "h.sqlite"))
    values.log(h, [{"race_id": "c1", "horse_id": "a", "horse": "Alba", "race": "Plumpton 13:00", "ours": 0.12,
                    "price": 11.0, "bookie": "PP"}], "2026-12-14")

    class Api:
        def _get(self, path, **kw):
            return {"racecards": [{"race_id": "c1", "region": "GB", "type": "Chase", "course": "Plumpton",
                                   "off_time": "1:00", "race_name": "X Handicap Chase", "race_class": "Class 4",
                                   "runners": []}]}
    monkeypatch.setattr(h, "races", lambda: iter([("2026-12-14", {"runners": [
        {"horse": "Alba", "position": "1", "sp_dec": "6.0"}, {"horse": "Bob", "position": "PU"}]})]))
    monkeypatch.setattr(values, "price_race", lambda *a, **k: [
        {"horse": "Alba", "price": 6.0, "bookie": "SB", "form": 0.105, "ours": 0.2, "toks": []},
        {"horse": "Bob", "price": 9.0, "bookie": "SB", "form": 0.13, "ours": 0.13, "toks": []}])
    out = re.sub(r" +", " ", values.past_day(h, Api(), {"blend": [0.0, 0.0, 1.0], "fitted": "x"}, "2026-12-14"))
    assert "Alba 11.00 (logged)" in out and "→ 1 SP 6.0" in out
    assert "Bob 9.00 (card)" in out and "→ PU" in out
    assert "Would-bet: 2 · 1 won · +9.0pt" in out
