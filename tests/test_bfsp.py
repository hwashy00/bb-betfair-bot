from bbbot import bfsp

CSV = """EVENT_ID,MENU_HINT,EVENT_NAME,EVENT_DT,SELECTION_ID,SELECTION_NAME,WIN_LOSE,BSP,PPWAP,MORNINGWAP,PPMAX,PPMIN,IPMAX,IPMIN,MORNINGTRADEDVOL,PPTRADEDVOL,IPTRADEDVOL
123,Ayr 16th Dec,2m4f Hcap Hrd,16-12-2026 13:17,11,Front Man,0,8.2,8.0,9.5,10,7.6,1000,3.1,120.5,5000,800
123,Ayr 16th Dec,2m4f Hcap Hrd,16-12-2026 13:17,12,Sitter,1,4.0,4.1,4.4,4.6,3.8,5.0,1.01,50,9000,3000
"""


def test_parse():
    rows = bfsp.parse(CSV, "uk", "2026-12-16")
    assert rows[0][0] == "2026-12-16"  # the race's own day, not the file's
    assert len(rows) == 2 and rows[0][7] == "Front Man" and rows[0][9] == 8.2 and rows[0][15] == 3.1
    assert rows[1][8] == 1 and rows[0][11] == 9.5


def test_trade_locks_profit_when_lay_matched():
    rows = [{"bsp": 8.0, "ipmin": 3.1, "win": 0}, {"bsp": 8.0, "ipmin": 6.0, "win": 0}]
    n, hit, pl, plain = bfsp._trade(rows, 0.5)
    assert (n, hit) == (2, 1) and abs(pl - ((8 / 4 - 1) * 0.98 - 1)) < 1e-9 and plain == -2.0


def test_existing_rows_moved_to_race_day():
    import sqlite3
    db = sqlite3.connect(":memory:")
    bfsp.ensure(db)
    db.execute("INSERT INTO bfsp (date, event_id, sel_id, event_dt, name, bsp) VALUES"
               " ('2026-12-13', 'e', 's', '12-12-2026 15:10', 'X', 5.0)")
    bfsp.ensure(db)
    assert db.execute("SELECT date FROM bfsp").fetchone() == ("2026-12-12",)
