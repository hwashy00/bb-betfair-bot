"""Does Betfair price corners? Read-only probe, no bets.

live:  every football market type open on the Exchange in the next few days (how many markets each), then the
       corner markets in detail: which competitions, which lines, how much money matched so far.
hist:  the free BASIC historic files - is Soccer on the account, which market types exist for a past month
       (corners highlighted), and one sample corner market file: how many price updates, prices before kick-off."""
from __future__ import annotations

import bz2
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone


def _is_corner(s: str) -> bool:
    s = (s or "").upper()
    return "CORN" in s or "CRNR" in s


def live_probe(bf, days: int = 3) -> str:
    now = datetime.now(timezone.utc)
    flt = {"eventTypeIds": ["1"], "marketStartTime": {"from": now.isoformat(), "to": (now + timedelta(days=days)).isoformat()}}
    types = bf.client.betting.list_market_types(filter=flt, lightweight=True) or []
    types = sorted(((t.get("marketType") or "?", int(t.get("marketCount") or 0)) for t in types), key=lambda x: -x[1])
    corner_types = [t for t, _ in types if _is_corner(t)]
    out = [f"⚽ BETFAIR EXCHANGE – football markets open, next {days} days",
           f"{len(types)} market types. Corner types: {', '.join(corner_types) or 'NONE'}", "",
           "Top market types (count):"]
    out += [f" {'🟧 ' if _is_corner(t) else ''}{t} {n}" for t, n in types[:25]]
    if not corner_types:
        return "\n".join(out)
    cats = bf.client.betting.list_market_catalogue(
        filter=dict(flt, marketTypeCodes=corner_types),
        market_projection=["COMPETITION", "EVENT", "MARKET_START_TIME", "MARKET_DESCRIPTION"],
        sort="MAXIMUM_TRADED", max_results=1000, lightweight=True) or []
    by_comp = defaultdict(lambda: [0, 0.0])
    by_name = Counter()
    for c in cats:
        comp = (c.get("competition") or {}).get("name") or "?"
        by_comp[comp][0] += 1
        by_comp[comp][1] += float(c.get("totalMatched") or 0)
        by_name[c.get("marketName") or "?"] += 1
    out += ["", f"CORNER MARKETS: {len(cats)} (money matched so far - it builds up towards kick-off)",
            "By competition (markets · £ matched):"]
    for comp, (n, m) in sorted(by_comp.items(), key=lambda x: -x[1][1])[:20]:
        out.append(f" {comp[:28]:28} {n:4d} · £{m:,.0f}")
    out += ["Market names:"] + [f" {k} ×{v}" for k, v in by_name.most_common(12)]
    out += ["Busiest corner markets:"]
    for c in cats[:10]:
        ev = (c.get("event") or {}).get("name") or "?"
        out.append(f" {ev[:30]:30} {c.get('marketName', '?')[:24]:24} £{float(c.get('totalMatched') or 0):,.0f}")
    return "\n".join(out)


def _my_soccer(my_data) -> str:
    rows = my_data if isinstance(my_data, list) else (my_data or {}).get("data", []) if isinstance(my_data, dict) else []
    have = defaultdict(list)
    for r in rows:
        if isinstance(r, dict):
            have[(r.get("sport") or "?", r.get("plan") or "?")].append((r.get("forDate") or "")[:7])
    lines = [f" {s} · {p}: {min(d)} → {max(d)} ({len(d)} months)" for (s, p), d in sorted(have.items()) if d]
    return "\n".join(lines) or " (nothing listed)"


def hist_probe(bf, month: date | None = None) -> str:
    """month = first day of the month to check (default: last month)."""
    if month is None:
        t = date.today().replace(day=1) - timedelta(days=1)
        month = t.replace(day=1)
    last = (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    span = (str(month.day), str(month.month), str(month.year), str(last.day), str(last.month), str(last.year))
    out = ["", f"📦 BETFAIR HISTORIC (free BASIC) – Soccer, {month:%b %Y}"]
    try:
        out += ["Data on your account:", _my_soccer(bf.client.historic.get_my_data())]
    except Exception as e:  # noqa: BLE001
        out.append(f" couldn't read account data: {str(e)[:120]}")
    try:
        opts = bf.client.historic.get_collection_options("Soccer", "Basic Plan", *span)
    except Exception as e:  # noqa: BLE001
        out.append(f" market type list failed: {str(e)[:160]}")
        out.append(" → probably Soccer BASIC isn't added to your account yet (free, on historicdata.betfair.com)")
        return "\n".join(out)
    mts = [(m.get("name") or "?", int(m.get("count") or 0)) for m in (opts or {}).get("marketTypesCollection", [])]
    if not mts:
        out.append(" no Soccer market types returned → add the free Soccer BASIC plan for this month on "
                   "historicdata.betfair.com, then re-run")
        return "\n".join(out)
    mts.sort(key=lambda x: -x[1])
    corners = [(n, c) for n, c in mts if _is_corner(n)]
    out.append(f"{len(mts)} market types. Corner types: " + (", ".join(f"{n} ({c})" for n, c in corners) or "NONE"))
    out += [" " + ", ".join(f"{n} {c}" for n, c in mts[:15])]
    if not corners:
        return "\n".join(out)
    # one sample file: the busiest corner type, first weekend Saturday of the month
    day = month + timedelta(days=(5 - month.weekday()) % 7)
    try:
        files = bf.client.historic.get_file_list("Soccer", "Basic Plan", str(day.day), str(day.month), str(day.year),
                                                 str(day.day), str(day.month), str(day.year),
                                                 market_types_collection=[corners[0][0]], file_type_collection=["M"])
    except Exception as e:  # noqa: BLE001
        out.append(f" file list failed: {str(e)[:120]}")
        return "\n".join(out)
    out.append(f"Sample: {len(files or [])} {corners[0][0]} files on {day:%a %d %b}")
    tmp = tempfile.mkdtemp(prefix="cprobe")
    for path in (files or [])[:3]:
        try:
            local = bf.client.historic.download_file(path, store_directory=tmp)
            with bz2.open(local, "rt") as fh:
                out.append(" " + sample_summary(fh))
            os.remove(local)
        except Exception as e:  # noqa: BLE001
            out.append(f" download failed: {str(e)[:120]}")
    return "\n".join(out)


def sample_summary(lines) -> str:
    """One market file -> 'event · market · N updates · last prices before kick-off · winner'."""
    defn, ticks = {}, defaultdict(list)
    for line in lines:
        msg = json.loads(line)
        for mc in msg.get("mc") or []:
            if mc.get("marketDefinition"):
                defn = mc["marketDefinition"]
            for rc in mc.get("rc") or []:
                if "ltp" in rc:
                    ticks[rc["id"]].append((msg.get("pt") or 0, rc["ltp"]))
    if not defn:
        return "(no market definition)"
    try:
        ko = datetime.fromisoformat(defn["marketTime"].replace("Z", "+00:00")).timestamp() * 1000
    except (KeyError, ValueError):
        ko = float("inf")
    parts = []
    for r in defn.get("runners") or []:
        pre = [p for t, p in ticks.get(r.get("id"), []) if t <= ko]
        tag = "✓" if r.get("status") == "WINNER" else ""
        parts.append(f"{r.get('name', r.get('id'))} {pre[-1] if pre else '-'}{tag}")
    n = sum(len(v) for v in ticks.values())
    return (f"{defn.get('eventName', '?')[:28]} · {defn.get('name', '?')} · {n} price updates · "
            f"pre-KO: " + ", ".join(parts))
