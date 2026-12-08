from bbbot.unders import _roi, report


def test_roi_and_report():
    rows = [{"season": "2324", "league": "Premier League", "goals": g,
             **{lab: (2.0, 1.9) for lab in ("Pinnacle close", "Best price close", "Bet365 close",
                                             "Betfair exch close", "Average close")}} for g in (1, 2, 3, 4)]
    assert _roi(rows, "Pinnacle close", "under")[0] == 0.0  # 2 wins at evens, 2 losses
    txt = report(rows)
    assert "Under +0.0%" in txt and "Premier League" in txt
