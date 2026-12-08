import json

from bbbot.bfhist import parse


def test_parse_snapshots():
    off = "2025-11-01T14:00:00.000Z"
    t0 = 1761991200000  # 2025-11-01T10:00:00Z
    lines = [
        json.dumps({"op": "mcm", "pt": t0 - 600000, "mc": [{"id": "1.1", "marketDefinition": {
            "marketType": "WIN", "marketTime": off, "venue": "Ascot",
            "runners": [{"id": 7, "name": "Horse A", "status": "ACTIVE"}]}}]}),
        json.dumps({"op": "mcm", "pt": t0 - 60000, "mc": [{"id": "1.1", "rc": [{"id": 7, "ltp": 8.0}]}]}),
        json.dumps({"op": "mcm", "pt": t0 + 3 * 3600000 + 45 * 60000, "mc": [{"id": "1.1", "rc": [{"id": 7, "ltp": 6.0}]}]}),
        json.dumps({"op": "mcm", "pt": t0 + 4 * 3600000, "mc": [{"id": "1.1", "marketDefinition": {
            "marketType": "WIN", "marketTime": off, "venue": "Ascot",
            "runners": [{"id": 7, "name": "Horse A", "status": "WINNER", "bsp": 5.5}]}}]}),
    ]
    rows = parse(lines)
    assert len(rows) == 1
    mid, sel, day, venue, _off, name, bsp, won, p10, a10am, p60, a60, p30, a30, p10m, a10 = rows[0]
    assert (venue, name, bsp, won, day) == ("Ascot", "Horse A", 5.5, 1, "2025-11-01")
    assert p10 == 8.0 and a10am == 1.0      # 10:00 UK = 10:00Z in November, last trade 1 min before
    assert p60 == 8.0 and p30 == 8.0 and p10m == 6.0 and a10 == 5.0
