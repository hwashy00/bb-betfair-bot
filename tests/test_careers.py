import sqlite3

from bbbot import careers


class Hist:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")

    def races(self):
        yield "2026-01-01", {"runners": [{"horse_id": "a"}, {"horse_id": "b"}]}
        yield "2026-02-01", {"runners": [{"horse_id": "b"}]}


class Api:
    def __init__(self):
        self.calls = []

    def _get(self, path, **p):
        self.calls.append((path, p))
        if path.endswith("/a/results"):
            raise RuntimeError("HTTP 404 nope")
        rows = [{"race_id": i} for i in range(50 if p["skip"] == 0 else 3)]
        return {"results": rows}


def test_order_paging_and_resume():
    h, api = Hist(), Api()
    assert careers.horse_ids(h) == ["b", "a"]
    got, err = careers.download(h, api)
    assert (got, err) == (1, 1)
    assert len(careers.career(h, "b")) == 53
    api.calls.clear()
    careers.download(h, api)
    assert all("/b/" not in c[0] for c in api.calls)  # resumed: b not fetched again
