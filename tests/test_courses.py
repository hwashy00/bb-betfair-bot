from bbbot.courses import detail, group


def test_groups():
    assert group("Newbury", "Hurdle") == "galloping"
    assert group("Sandown", "Chase") == "stiff"
    assert group("Ascot", "Flat") == "stiff"  # galloping with an uphill finish
    assert group("Fontwell", "Hurdle") == "sharp"
    assert group("Kempton (AW)", "Flat") == "sharp"
    assert group("Galway (IRE)", "Chase") == "sharp"
    assert group("Punchestown (IRE)", "NH Flat") == "galloping"
    assert group("Nowhere Downs", "Flat") == "?"
    assert detail("Cheltenham", "Chase") == "galloping-very undulating"
