from bbbot.fences import fence_report


class H:
    def races(self):
        for i in range(200):
            yield "d", {"type": "Chase", "course": "Kelso", "race_name": "Hcap Chase", "runners": [
                {"position": "F" if i % 5 == 0 else "2", "comment": "made a mistake 4 out" if i % 3 == 0 else "ran on"}]}
            yield "d", {"type": "Chase", "course": "Huntingdon", "race_name": "Hcap Chase", "runners": [
                {"position": "1", "comment": "jumped well"}]}
            yield "d", {"type": "Chase", "course": "Kelso", "race_name": "Hunters' Chase", "runners": [
                {"position": "UR", "comment": ""}]}


def test_report_orders_hardest_first():
    txt = fence_report(H())
    assert txt.index("Kelso") < txt.index("Huntingdon")
    assert "n200" in txt
