import sqlite3
from datetime import date
from unittest import mock

from bbbot import dartsmc as mc

SVG = '<svg xmlns="x" class="mr-1 w-4 h-4" viewBox="0 0 20 20"><path d="M10 18a8"/></svg>'


def _player(slug, name, avg):
    a = f'<div class="text-base">{avg}</div>' if avg is not None else ""
    return (f'<div class="flex-1 order-1"><a href="https://mastercaller.com/players/{slug}" class="flex">'
            f'<img class="border w-5" alt=""><span class="font-medium tracking-tight truncate">{name}</span></a> {a}</div>')


def _box(n, colour):
    return f'<div class="grid flex-shrink-0 place-items-center w-7 h-7 text-base font-semibold text-white {colour} rounded-md"> {n} </div>'


def _match(t, p1, s1, c1, p2, s2, c2):
    return (f'<span class="flex md:hidden">{SVG} {t} </span><span class="hidden md:flex">{SVG} {t} </span>'
            + _player(*p1) + SVG + _box(s1, c1) + _box(s2, c2) + SVG + _player(*p2))


PAGE = ('<h3 class="text-lg font-semibold text-yellow-500"> International Darts Open 2019 </h3>'
        '<div class="relative ml-auto"><a href="https://mastercaller.com/tournaments/international-darts-open/2019/results"'
        ' class="font-semibold">See All Results</a></div>'
        '<div class="md:pr-3 text-lg font-semibold bg-[#181818]"> Last 32 </div>'
        + _match("13:00", ("nathan-aspinall", "Nathan Aspinall", "99.26"), 6, "bg-green-500",
                 ("justin-pipe", "Justin Pipe", "96.79"), 3, "bg-red-500")
        + _match("13:20", ("joe-cullen", "Joe Cullen", "91.00"), 2, "bg-red-500",
                 ("dimitri-van-den-bergh", "Dimitri Van den Bergh", "94.10"), 6, "bg-green-500")
        + '<h3 class="x"> Ukraine Open Men 2019 </h3>'
        '<a href="https://mastercaller.com/tournaments/ukraine-open/2019-men/results">See All Results</a>'
        '<div class="md:pr-3 text-lg font-semibold bg-[#181818]"> Final </div>'
        + _match("18:00", ("a-b", "A B", None), 5, "bg-green-500", ("c-d", "C D", None), 1, "bg-red-500")
        + _match("20:00", ("e-f", "E F", "88.0"), "", "", ("g-h", "G H", "90.0"), "", "").replace(
            '<div class="grid flex-shrink-0 place-items-center w-7 h-7 text-base font-semibold text-white  rounded-md">  </div>', ""))


def test_parse_page():
    rows = mc.parse(PAGE, "2019-09-14")
    assert len(rows) == 4
    a = rows[0]
    assert (a["tournament"], a["round"], a["time"]) == ("International Darts Open 2019", "Last 32", "13:00")
    assert (a["p1"], a["p1_avg"], a["p1_score"], a["p2"], a["p2_avg"], a["p2_score"], a["winner"]) == \
        ("nathan-aspinall", 99.26, 6, "justin-pipe", 96.79, 3, 1)
    assert rows[1]["winner"] == 2 and rows[1]["p2_name"] == "Dimitri Van den Bergh" and rows[1]["time"] == "13:20"
    c = rows[2]
    assert c["tournament"] == "Ukraine Open Men 2019" and c["round"] == "Final" and c["p1_avg"] is None
    assert c["winner"] == 1 and c["p1_score"] == 5
    d = rows[3]
    assert d["p1_score"] is None and d["winner"] == 0 and d["p2_avg"] == 90.0


def test_download_resumes_and_stops_on_errors(monkeypatch):
    db = sqlite3.connect(":memory:")
    calls = []

    class R:
        status_code, text = 200, PAGE

    def get(url):
        calls.append(url)
        return R()

    days, n, errors = mc.download(db, date(2019, 9, 14), date(2019, 9, 15), get=get, pause=0)
    assert days == 2 and n == 8 and not errors
    assert calls[0].endswith("/matchcenter/2019/09/14")
    assert mc.download(db, date(2019, 9, 14), date(2019, 9, 15), get=get, pause=0)[0] == 0  # resumable
    assert "days fetched 2, with matches 2" in mc.summary(db)

    def bad(url):
        raise OSError("blocked")

    days, n, errors = mc.download(db, date(2020, 1, 1), date(2020, 3, 1), get=bad, pause=0)
    assert errors[-1] == "stopped: 20 errors in a row" and days == 20


def test_cli_day(capsys):
    import bbbot.__main__ as m
    with mock.patch.object(m, "Config"), mock.patch.object(mc, "fetch_day", lambda d: mc.parse(PAGE, d.isoformat())), \
            mock.patch.object(m.sys, "argv", ["bbbot", "dartsmcdl", "--day=2019-09-14"]):
        m.main(["dartsmcdl", "--day=2019-09-14"])
    out = capsys.readouterr().out
    assert "Nathan Aspinall 99.26 6-3 Justin Pipe 96.79  winner 1" in out


def test_result_links_and_events_table():
    links = mc.result_links(PAGE)
    assert links == [("International Darts Open 2019",
                      "https://mastercaller.com/tournaments/international-darts-open/2019/results"),
                     ("Ukraine Open Men 2019", "https://mastercaller.com/tournaments/ukraine-open/2019-men/results")]
    db = sqlite3.connect(":memory:")
    mc.ensure(db)
    mc.save_links(db, links[:1], "2019-09-14")
    mc.save_links(db, links[:1], "2019-09-13")
    mc.save_links(db, links[:1], "2019-09-15")
    assert db.execute("SELECT first_day, last_day FROM mc_events").fetchall() == [("2019-09-13", "2019-09-15")]


def test_download_saves_links():
    db = sqlite3.connect(":memory:")

    class R:
        status_code, text = 200, PAGE

    mc.download(db, date(2019, 9, 14), date(2019, 9, 14), get=lambda u: R(), pause=0)
    assert db.execute("SELECT COUNT(*) FROM mc_events").fetchone()[0] == 2
    assert "tournaments with a results page: 2 (fetched 0)" in mc.summary(db)


def _datehdr(label):
    return f'<div class="md:pr-3 text-base font-semibold bg-[#181818]"> {label} </div>'


def _p2(slug, name, avg):
    # second player on results pages: span before the flag image
    return (f'<div class="flex-1 order-2"><a href="https://mastercaller.com/players/{slug}" class="flex">'
            f'<span class="order-2 font-medium tracking-tight md:order-none truncate">{name}</span>'
            f'<img class="border w-5" alt=""> </a> <div class="text-base">{avg}</div></div>')


EVENT = ('<h3 class="x"> Results </h3>'
         '<div class="md:pr-3 text-lg font-semibold bg-[#181818]"> Final </div>' + _datehdr("Mon 12 Feb")
         + _player("luke-littler", "Luke Littler", "109.64") + _box(8, "bg-green-500") + _box(7, "bg-red-500")
         + _p2("ryan-searle", "Ryan Searle", "111.71")
         + '<div class="md:pr-3 text-lg font-semibold bg-[#181818]"> Last 128 </div>' + _datehdr("Mon 12 Feb")
         + _player("michele-turetta", "Michele Turetta", "93.73") + SVG + _box(6, "bg-green-500")
         + _box(5, "bg-red-500") + SVG + _p2("paul-krohne", "Paul Krohne", "94.94"))


def test_parse_results_page():
    rows = mc.parse(EVENT, "2024-02-12", tournament="Players Championships 2024 PC 01 Wigan")
    assert len(rows) == 2
    assert all(r["tournament"] == "Players Championships 2024 PC 01 Wigan" and r["day"] == "2024-02-12" for r in rows)
    k = rows[1]
    assert (k["round"], k["p1_name"], k["p1_avg"], k["p1_score"], k["p2_name"], k["p2_avg"], k["p2_score"],
            k["winner"]) == ("Last 128", "Michele Turetta", 93.73, 6, "Paul Krohne", 94.94, 5, 1)


def test_date_of_rolls_into_new_year():
    assert mc._date_of("Mon 12 Feb", "2024-02-10") == "2024-02-12"
    assert mc._date_of("Fri 3 Jan", "2025-12-11") == "2026-01-03"  # World Championship over New Year
    assert mc._date_of("Thu 13 Dec", "2019-01-01") == "2018-12-13"  # first seen on our first day, began in 2018
    assert mc._date_of("Thu 29 Feb", "2024-02-27") == "2024-02-29"


def test_download_events():
    db = sqlite3.connect(":memory:")
    mc.ensure(db)
    mc.save_links(db, [("Players Championships 2024 PC 01 Wigan", "https://mastercaller.com/tournaments/pc/results")],
                  "2024-02-12")

    class R:
        status_code, text = 200, EVENT

    pages, n, errors = mc.download_events(db, get=lambda u: R(), pause=0)
    assert (pages, n, errors) == (1, 2, [])
    assert mc.download_events(db, get=lambda u: R(), pause=0)[0] == 0  # already fetched
    assert "tournaments with a results page: 1 (fetched 1)" in mc.summary(db)
