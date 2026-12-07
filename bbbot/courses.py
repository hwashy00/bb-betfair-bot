"""Track types for 'form at similar tracks'.

Source: geegeez.co.uk course tables (UK by code, Ireland by course): shape (galloping / sharp / stiff)
and profile (flat / uphill / undulating). Harry's three groups are galloping, sharp and stiff;
the detailed key (shape+profile) is kept too so the backtest can tell which split matters.
"""
from __future__ import annotations

import re

# (course, code) -> (shape, profile). code: NH / Flat / AW
UK = {
    ("Aintree", "NH"): ("Galloping", "Flat"), ("Ascot", "NH"): ("Galloping", "Uphill"),
    ("Ascot", "Flat"): ("Galloping", "Uphill"), ("Ayr", "NH"): ("Galloping", "Flat"),
    ("Ayr", "Flat"): ("Galloping", "Flat"), ("Bangor", "NH"): ("V Sharp", "Flat"),
    ("Bath", "Flat"): ("Galloping", "Uphill"), ("Beverley", "Flat"): ("Stiff", "Uphill"),
    ("Brighton", "Flat"): ("Stiff", "Undulating"), ("Carlisle", "NH"): ("Stiff", "Uphill"),
    ("Carlisle", "Flat"): ("Stiff", "Uphill"), ("Cartmel", "NH"): ("V Sharp", "Flat"),
    ("Catterick", "NH"): ("Tight", "Undulating"), ("Catterick", "Flat"): ("Tight", "Undulating"),
    ("Chelmsford", "AW"): ("Galloping", "Flat"), ("Cheltenham", "NH"): ("Galloping", "V Undulating"),
    ("Chepstow", "NH"): ("Stiff", "Undulating"), ("Chepstow", "Flat"): ("Stiff", "Undulating"),
    ("Chester", "Flat"): ("Tight", "Flat"), ("Doncaster", "NH"): ("Galloping", "Flat"),
    ("Doncaster", "Flat"): ("Galloping", "Flat"), ("Epsom", "Flat"): ("Stiff", "Undulating"),
    ("Exeter", "NH"): ("Galloping", "Undulating"), ("Fakenham", "NH"): ("Tight", "Undulating"),
    ("Ffos Las", "NH"): ("Galloping", "Flat"), ("Ffos Las", "Flat"): ("Galloping", "Flat"),
    ("Fontwell", "NH"): ("V Sharp", "Undulating"), ("Goodwood", "Flat"): ("Stiff", "Undulating"),
    ("Hamilton", "Flat"): ("Stiff", "Uphill"), ("Haydock", "NH"): ("Galloping", "Flat"),
    ("Haydock", "Flat"): ("Galloping", "Flat"), ("Hereford", "NH"): ("Sharp", "Flat"),
    ("Hexham", "NH"): ("Galloping", "V Undulating"), ("Huntingdon", "NH"): ("Galloping", "Flat"),
    ("Kelso", "NH"): ("V Sharp", "Undulating"), ("Kempton", "NH"): ("Sharp", "Flat"),
    ("Kempton", "AW"): ("Tight", "Flat"), ("Leicester", "NH"): ("Galloping", "Undulating"),
    ("Leicester", "Flat"): ("Galloping", "Undulating"), ("Lingfield", "NH"): ("Galloping", "Undulating"),
    ("Lingfield", "Flat"): ("Galloping", "Undulating"), ("Lingfield", "AW"): ("Galloping", "Undulating"),
    ("Ludlow", "NH"): ("V Sharp", "Flat"), ("Market Rasen", "NH"): ("Sharp", "Undulating"),
    ("Musselburgh", "NH"): ("Sharp", "Flat"), ("Musselburgh", "Flat"): ("Stiff", "Flat"),
    ("Newbury", "NH"): ("Galloping", "Flat"), ("Newbury", "Flat"): ("Galloping", "Flat"),
    ("Newcastle", "NH"): ("Galloping", "Flat"), ("Newcastle", "AW"): ("Galloping", "Flat"),
    ("Newmarket", "Flat"): ("Galloping", "Undulating"), ("Newton Abbot", "NH"): ("V Sharp", "Flat"),
    ("Nottingham", "Flat"): ("Galloping", "Flat"), ("Perth", "NH"): ("V Sharp", "Flat"),
    ("Plumpton", "NH"): ("Sharp", "Undulating"), ("Pontefract", "Flat"): ("Stiff", "Uphill"),
    ("Redcar", "Flat"): ("Galloping", "Flat"), ("Ripon", "Flat"): ("Tight", "Undulating"),
    ("Salisbury", "Flat"): ("Galloping", "Uphill"), ("Sandown", "NH"): ("Stiff", "Uphill"),
    ("Sandown", "Flat"): ("Stiff", "Uphill"), ("Sedgefield", "NH"): ("Sharp", "Undulating"),
    ("Southwell", "NH"): ("Sharp", "Flat"), ("Southwell", "AW"): ("Stiff", "Flat"),
    ("Stratford", "NH"): ("Sharp", "Flat"), ("Taunton", "NH"): ("Sharp", "Flat"),
    ("Thirsk", "Flat"): ("Galloping", "Undulating"), ("Towcester", "NH"): ("Galloping", "V Undulating"),
    ("Uttoxeter", "NH"): ("Galloping", "Flat"), ("Warwick", "NH"): ("Stiff", "Flat"),
    ("Wetherby", "NH"): ("Galloping", "Flat"), ("Wetherby", "Flat"): ("Galloping", "Flat"),
    ("Wincanton", "NH"): ("Galloping", "Flat"), ("Windsor", "Flat"): ("Galloping", "Flat"),
    ("Wolverhampton", "AW"): ("Tight", "Flat"), ("Worcester", "NH"): ("Galloping", "Flat"),
    ("Yarmouth", "Flat"): ("Galloping", "Flat"), ("York", "Flat"): ("Galloping", "Flat"),
}
# Ireland: same for both codes
IRE = {
    "Ballinrobe": ("Sharp", "Undulating"), "Bellewstown": ("Sharp", "Undulating"),
    "Clonmel": ("Galloping", "Undulating"), "Cork": ("Sharp", "Flat"), "Curragh": ("Galloping", "Flat"),
    "Down Royal": ("Galloping", "Undulating"), "Downpatrick": ("Sharp", "Undulating"), "Dundalk": ("Sharp", "Flat"),
    "Fairyhouse": ("Galloping", "Flat"), "Galway": ("Sharp", "Undulating"), "Gowran Park": ("Galloping", "Undulating"),
    "Kilbeggan": ("Sharp", "Undulating"), "Killarney": ("Sharp", "Flat"), "Laytown": ("Galloping", "Flat"),
    "Leopardstown": ("Galloping", "Flat"), "Limerick": ("Galloping", "Undulating"), "Listowel": ("Sharp", "Flat"),
    "Naas": ("Galloping", "Undulating"), "Navan": ("Galloping", "Undulating"), "Punchestown": ("Galloping", "Undulating"),
    "Roscommon": ("Sharp", "Flat"), "Sligo": ("Sharp", "Undulating"), "Thurles": ("Galloping", "Undulating"),
    "Tipperary": ("Sharp", "Flat"), "Tramore": ("Sharp", "Undulating"), "Wexford": ("Sharp", "Flat"),
}


def _clean(course: str) -> str:
    c = re.sub(r"\s*\((AW|IRE|GB)\)", "", course or "").strip()
    return {"Chelmsford City": "Chelmsford", "Bangor-on-Dee": "Bangor", "Great Yarmouth": "Yarmouth",
            "Epsom Downs": "Epsom", "Haydock Park": "Haydock", "Kempton Park": "Kempton",
            "Sandown Park": "Sandown", "Lingfield Park": "Lingfield", "Fontwell Park": "Fontwell"}.get(c, c)


def code_of(course: str, race_type: str) -> str:
    if "(AW)" in (course or ""):
        return "AW"
    t = (race_type or "").lower()
    return "NH" if any(w in t for w in ("hurdle", "chase", "nh flat", "bumper")) else "Flat"


def track(course: str, race_type: str = "") -> tuple[str, str] | None:
    """(shape, profile) or None if unknown."""
    name, code = _clean(course), code_of(course, race_type)
    if name in IRE:
        return IRE[name]
    hit = UK.get((name, code))
    if hit:
        return hit
    for c in ("NH", "Flat", "AW"):  # fall back to the course's other code
        if (name, c) in UK:
            return UK[(name, c)]
    return None


def group(course: str, race_type: str = "") -> str:
    """Harry's three groups: galloping / sharp / stiff (stiff = stiff track or uphill finish)."""
    t = track(course, race_type)
    if not t:
        return "?"
    shape, profile = t
    # Harry: Cheltenham is stiff. Its "very undulating" group (Cheltenham, Hexham, Towcester) all
    # finish uphill and test stamina, so all three go in with stiff.
    if shape == "Stiff" or profile in ("Uphill", "V Undulating"):
        return "stiff"
    if shape in ("Sharp", "V Sharp", "Tight"):
        return "sharp"
    return "galloping"


def detail(course: str, race_type: str = "") -> str:
    """Finer key for testing: e.g. 'galloping-undulating', 'sharp-flat'."""
    t = track(course, race_type)
    if not t:
        return "?"
    return f"{group(course, race_type)}-{t[1].lower().replace('v ', 'very ')}"
