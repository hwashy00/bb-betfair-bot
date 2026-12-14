"""Replay check: does the LIVE value list price horses the way the BACKTEST does?

For each day already on the live list (valuepicks) whose results are in the history index, every runner in each
picked race is re-priced the backtest way (the result row from the index -> factors_for -> the live model's
weights -> form odds by race), then blended with the SAME logged bookie price. If the live 'ours' and the
backtest 'ours' agree, the two pipelines see the same horse and any live/backtest gap is luck or over-fitting.
If they disagree, something the backtest knows (official going, final field, racecard facts, index freshness)
isn't there the night before - a leak to fix.

From 14 Dec 2026 the nightly list also stores every pick's factor tokens (valuetokens), so the replay can name
exactly which factors differ.
"""
from __future__ import annotations

import json
import math

from .factors import RUN_SQL, code, factors_for, run_sql
from .miner import _ctx
from .valuetest import _market
from .tissue import _prev_runs


def _norm(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower().split("(")[0] if ch.isalnum())


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 0.98)
    return math.log(p / (1 - p))


def ensure_tokens(db) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS valuetokens (day TEXT, horse_id TEXT, horse TEXT, tokens TEXT,"
               " PRIMARY KEY (day, horse_id))")
    db.commit()


def log_tokens(db, picks: list[dict], day: str) -> None:
    """Store the factor tokens the live list used for each pick (first sighting wins, like the list)."""
    ensure_tokens(db)
    for p in picks:
        toks = [tok for _c, tok in p.get("contrib") or []]
        db.execute("INSERT OR IGNORE INTO valuetokens VALUES (?,?,?,?)", (day, p["horse_id"], p["horse"], json.dumps(toks)))
    db.commit()


def _race_rows(db, race_id: str) -> list[dict]:
    from .factors import COLS
    sql = run_sql(db, RUN_SQL.replace("WHERE r.horse_id IS NOT NULL", "WHERE r.horse_id IS NOT NULL AND r.race_id = ?"))
    return [dict(zip(COLS, row)) for row in db.execute(sql, (race_id,))]


def _backtest_tokens(db, r: dict) -> set[str]:
    """Exactly what collect() feeds the model for this run (market keys dropped)."""
    prev = _prev_runs(db, r["horse_id"], r["date"])
    f = factors_for(db, r, prev)
    f.update(_ctx(r, r.get("bsp") or 0.0, code(r["type"])))
    return {f"{k} = {v}" for k, v in f.items() if v is not None and not _market(k)}


def run(hist, model: dict, days: int = 7) -> str:
    db = hist.db
    from .values import _ensure
    _ensure(db)
    ensure_tokens(db)
    idx, w = model["idx"], model["w"]
    a, b, cc = model["blend"]
    want = [d for (d,) in db.execute("SELECT DISTINCT day FROM valuepicks ORDER BY day DESC LIMIT ?", (days,))]
    out = [f"REPLAY CHECK - live list vs the backtest's pricing of the same horses (model fitted {model.get('fitted')}; "
           "picks made before that date used an older weekly fit, so expect small differences anyway)", ""]
    tok_diff: dict = {}
    all_rows = []
    for day in sorted(want):
        picks = db.execute("SELECT race, horse, horse_id, ours, price, COALESCE(watch,0) FROM valuepicks WHERE day=?",
                           (day,)).fetchall()
        # result race for each pick, by date + horse name (card and result ids can differ)
        names = {}
        for rid, hn in db.execute("SELECT r.race_id, r.horse FROM runs r JOIN races2 ra USING(race_id) WHERE ra.date=?",
                                  (day,)):
            names[_norm(hn)] = rid
        live_toks = {h: set(json.loads(t)) for h, t in
                     db.execute("SELECT horse_id, tokens FROM valuetokens WHERE day=?", (day,))}
        races: dict = {}
        found = 0
        for race, horse, hid, ours, price, watch in picks:
            rid = names.get(_norm(horse))
            if not rid:
                continue
            found += 1
            races.setdefault(rid, []).append((race, horse, hid, ours, price, watch))
        if not found:
            out.append(f"{day}: {len(picks)} picks, results not in the index yet - run after the nightly rebuild")
            continue
        rows_day = []
        for rid, plist in races.items():
            rows = _race_rows(db, rid)
            if not rows:
                continue
            toks = [_backtest_tokens(db, r) for r in rows]
            s = [sum(w[idx[t]] for t in tk if t in idx) for tk in toks]
            mx = max(s)
            tot = sum(math.exp(x - mx) for x in s)
            form = {_norm(r["horse"]): (math.exp(x - mx) / tot, tk, r) for r, x, tk in zip(rows, s, toks)}
            for race, horse, hid, ours, price, watch in plist:
                hit = form.get(_norm(horse))
                if not hit or not price or not ours:
                    continue
                fp, tk, r = hit
                z = a + b * _logit(1 / price) + cc * _logit(fp)
                ours_bt = 1 / (1 + math.exp(-z))
                won = r.get("pos") == 1
                rows_day.append((race, horse, price, ours, ours_bt, watch, won))
                if hid in live_toks:
                    lt = {t for t in live_toks[hid] if t in idx}
                    bt = {t for t in tk if t in idx}
                    for t in lt - bt:
                        tok_diff[("live only", t)] = tok_diff.get(("live only", t), 0) + 1
                    for t in bt - lt:
                        tok_diff[("backtest only", t)] = tok_diff.get(("backtest only", t), 0) + 1
        all_rows += [(day, *x) for x in rows_day]
        if rows_day:
            e_live = [p * o - 1 for _r, _h, p, o, _ob, _w, _won in rows_day]
            e_bt = [p * ob - 1 for _r, _h, p, _o, ob, _w, _won in rows_day]
            agree = sum(1 for x in e_bt if x >= 0.10)
            out.append(f"{day}: {len(rows_day)} of {len(picks)} picks matched · average edge LIVE {sum(e_live) / len(e_live):+.0%}"
                       f" vs BACKTEST {sum(e_bt) / len(e_bt):+.0%} · backtest still calls {agree} of them value (10%+)")
    if not all_rows:
        return "\n".join(out)
    # biggest disagreements
    out += ["", "Biggest disagreements (edge LIVE -> BACKTEST):"]
    big = sorted(all_rows, key=lambda r: -abs(r[3] * r[4] - r[3] * r[5]))[:12]
    for day, race, horse, price, ours, ours_bt, watch, won in big:
        out.append(f"  {day} {race} {horse}: {price * ours - 1:+.0%} -> {price * ours_bt - 1:+.0%}"
                   f"{' (watch)' if watch else ''}{' 🏆' if won else ''}")
    # P/L at the logged price: picks the backtest agrees with vs not
    out.append("")
    for lab, keep in (("backtest AGREES (10%+)", lambda r: r[3] * r[5] >= 1.10),
                      ("backtest DISAGREES (<10%)", lambda r: r[3] * r[5] < 1.10)):
        rs = [r for r in all_rows if not r[6] and keep(r)]
        if rs:
            pl = sum((r[3] - 1) if r[7] else -1.0 for r in rs)
            out.append(f"  {lab:28} {len(rs)} bets · {sum(r[7] for r in rs)} won · {pl:+.1f}pt at the logged price")
    if tok_diff:
        out += ["", "Factors that differ (count of picks) - LIVE had it but the backtest row didn't, or the reverse:"]
        for (side, t), n in sorted(tok_diff.items(), key=lambda kv: -kv[1])[:15]:
            w_ = math.exp(w[idx[t]])
            out.append(f"  {n:>3}× {side:13} ×{w_:.2f}  {t}")
    else:
        out += ["", "(No stored live factors yet - from tomorrow's list the replay will name the factors that differ.)"]
    return "\n".join(out)


CORE_TOK = "CORE: on win mark, poor lately, conditions ok = yes"


def _core_group(toks: set[str]) -> str:
    if CORE_TOK not in toks:
        return "not 🎯"
    mark = next((t.split(" = ", 1)[1] for t in toks if t.startswith("mark vs last win = ")), "")
    return {"-0/+3": "🎯 on mark to +3lb", "1-6 below": "🎯 1-6lb below", "7+ below": "🎯 7lb+ below"}.get(mark, "🎯 other")


def _lookup(db):
    """(day, horse name) -> (result row from the index, the backtest's factor tokens) or None. Cached."""
    cache: dict = {}
    day_runs: dict = {}

    def look(day, horse):
        key = (day, _norm(horse))
        if key not in cache:
            cache[key] = None
            if day not in day_runs:
                day_runs[day] = {_norm(hn): rid for rid, hn in db.execute(
                    "SELECT r.race_id, r.horse FROM runs r JOIN races2 ra USING(race_id) WHERE ra.date=?", (day,))}
            rid = day_runs[day].get(key[1])
            if rid:
                for r in _race_rows(db, rid):
                    if _norm(r["horse"]) == key[1]:
                        cache[key] = (r, _backtest_tokens(db, r))
                        break
        return cache[key]
    return look


def core_split(hist) -> str:
    """LIVE results split by Harry's core angle: the night-before list (1pt at the logged price) and the paper
    bot's bets (1pt at BSP). Each pick's result row is found in the index by date + name and run through the
    backtest's factors, so the 🎯 test is exactly the one the backtest used."""
    from .history import is_exchange
    from .values import _ensure
    db = hist.db
    _ensure(db)
    look = _lookup(db)

    def lookup(day, horse):
        hit = look(day, horse)
        return (hit[0], _core_group(hit[1])) if hit else None

    def table(rows):  # rows: (group, won, pl)
        order = ["🎯 on mark to +3lb", "🎯 1-6lb below", "🎯 7lb+ below", "🎯 other", "not 🎯"]
        out = []
        for g in order + ["🎯 ALL"]:
            rs = [x for x in rows if (x[0].startswith("🎯") if g == "🎯 ALL" else x[0] == g)]
            if not rs:
                continue
            pl = sum(x[2] for x in rs)
            out.append(f"  {g:20} {len(rs):>4} bets · {sum(x[1] for x in rs):>3} won · {pl:+7.1f}pt · ROI {pl / len(rs):+.0%}")
        return out

    live, missing = [], 0
    for day, horse, price, bk in db.execute("SELECT day, horse, price, bookie FROM valuepicks WHERE COALESCE(watch,0)=0"):
        if is_exchange(bk) or not price:
            continue
        hit = lookup(day, horse)
        if not hit:
            missing += 1
            continue
        r, g = hit
        if r.get("pos") is None and not r.get("nf"):  # non-runner (pulled up/fell = nf, a loser)
            continue
        won = r.get("pos") == 1
        live.append((g, won, (price - 1) if won else -1.0))
    bot = []
    try:
        rows = db.execute("SELECT day, horse, bsp, p1 FROM bsppaper WHERE decision='bet'").fetchall()
    except Exception:  # noqa: BLE001 - table not there yet
        rows = []
    for day, horse, bsp, p1 in rows:
        hit = lookup(day, horse)
        if not hit:
            continue
        r, g = hit
        px = bsp or r.get("bsp") or p1
        if (r.get("pos") is None and not r.get("nf")) or not px or px <= 1:
            continue
        won = r.get("pos") == 1
        bot.append((g, won, (px - 1) * 0.98 if won else -1.0))
    out = ["LIVE RESULTS BY HARRY'S 🎯 ANGLE (same 🎯 test as the backtest)", "",
           "💷 Night-before list, 1pt at the price logged:"] + (table(live) or ["  nothing settled"])
    if missing:
        out.append(f"  ({missing} picks not in the results index yet)")
    out += ["", "🤖 Paper bot bets, 1pt at BSP (all days, old + new rules):"] + (table(bot) or ["  nothing settled"])
    return "\n".join(out)


def rules_replay(hist) -> str:
    """Every live pick re-judged under TODAY's bot rules (Class 1-2, edge 30%+, comeback flop, inexperienced
    claimer, over 30/1 at 1 min), flags rebuilt from the backtest's factors. Night-before list at the logged price;
    paper bot at BSP. Shows what the new rules would have kept and cut, and how each side did."""
    from .bspbot import decide, ensure
    from .history import is_exchange
    from .values import _ensure, flags
    db = hist.db
    _ensure(db)
    ensure(db)
    look = _lookup(db)
    bot_px = {(d, h): (p10, p1, bsp) for d, h, p10, p1, bsp in
              db.execute("SELECT day, horse_id, p10, p1, bsp FROM bsppaper")}
    lst, bot = {}, {}
    missing = 0
    rows = []  # for the proposed-rules comparison
    for day, hid, horse, price, ours, cls, bk, race in db.execute(
            "SELECT day, horse_id, horse, price, ours, cls, bookie, race FROM valuepicks WHERE COALESCE(watch,0)=0"):
        if is_exchange(bk) or not price or not ours:
            continue
        hit = look(day, horse)
        if not hit:
            missing += 1
            continue
        r, toks = hit
        if r.get("pos") is None and not r.get("nf"):
            continue  # non-runner
        won = r.get("pos") == 1
        edge = price * ours - 1
        flag = "|".join(flags({"toks": toks}))
        pre = decide(1.0, 2.0, edge, cls, flag)  # pre-race skips only (the 30/1 cap needs the 1-min price)
        lst.setdefault(pre if pre != "bet" else "keep", []).append((price - 1) if won else -1.0)
        p10, p1, bsp = bot_px.get((day, hid), (None, None, None))
        px = bsp or r.get("bsp") or p1
        bpl = None
        if p1 and px and px > 1:
            dec = decide(p10, p1, edge, cls, flag, price)
            bpl = (px - 1) * 0.98 if won else -1.0
            bot.setdefault(dec, []).append(bpl)
        rows.append({"race": (day, race), "edge": edge, "cls": cls, "flag": flag, "core": CORE_TOK in toks,
                     "p10": p10, "p1": p1, "night": price, "lpl": (price - 1) if won else -1.0, "bpl": bpl})
    names = {"keep": "KEPT under new rules", "bet": "KEPT under new rules", "c12": "cut: Class 1-2",
             "edge30": "cut: edge 30%+", "flop": "cut: comeback flop", "claimer": "cut: inexperienced claimer",
             "long": "cut: over 30/1 at 1 min", "drift": "cut: drifted 1.5x+ (bot)",
             "trip": "cut: big trip change", "fitflop": "cut: fit flop, poor run before", "notrav": "cut: never travelled"}

    def table(g):
        out = []
        for k in ("keep", "bet", "c12", "edge30", "flop", "claimer", "trip", "fitflop", "notrav", "drift", "long"):
            v = g.get(k)
            if v:
                out.append(f"  {names[k]:28} {len(v):>4} bets · {sum(1 for x in v if x > 0):>3} won · {sum(v):+7.1f}pt"
                           f" · ROI {sum(v) / len(v):+.0%}")
        allv = [x for v in g.values() for x in v]
        if allv:
            out.append(f"  {'everything (old rules)':28} {len(allv):>4} bets · {sum(1 for x in allv if x > 0):>3} won ·"
                       f" {sum(allv):+7.1f}pt · ROI {sum(allv) / len(allv):+.0%}")
        return out
    out = ["LIVE PICKS RE-JUDGED UNDER TODAY'S RULES (flags rebuilt from the backtest's factors)", "",
           "💷 Night-before list, 1pt at the price logged:"] + (table(lst) or ["  nothing settled"])
    if missing:
        out.append(f"  ({missing} picks not in the results index yet)")
    out += ["", "🤖 Bot: every live pick with a Betfair 1-min price, 1pt at BSP:"] + (table(bot) or ["  nothing settled"])
    return "\n".join(out + _proposed(rows))


def _proposed(rows: list[dict]) -> list[str]:
    """The 14 Dec evening proposals (found in the backtest only, so live picks are a fair test): no drifter skip,
    edge 30%+ skipped only when NOT core, skip Ireland, max 1 pick per race (biggest edge)."""
    from .bspbot import decide

    def keep(r, rule, which):
        edge = r["edge"]
        if "edge_core" in rule and r["core"]:
            edge = min(edge, 0.29)  # core horses keep their big edges
        if which == "lpl":  # the night-before list: pre-race skips only (no 1-min price yet)
            d = decide(1.0, 2.0, edge, r["cls"], r["flag"])
        else:
            d = decide(r["p10"], r["p1"], edge, r["cls"], r["flag"], r["night"] if "drift" in rule else None)
        if "ire" in rule and r["cls"] == "IRE":
            return False
        return d == "bet"

    def run(rule, which):
        kept = [r for r in rows if keep(r, rule, which) and (which == "lpl" or r["bpl"] is not None)]
        if "max1" in rule:
            best = {}
            for r in kept:
                if r["race"] not in best or r["edge"] > best[r["race"]]["edge"]:
                    best[r["race"]] = r
            kept = list(best.values())
        v = [r[which] for r in kept]
        if not v:
            return "none"
        return f"{len(v):>4} bets · {sum(1 for x in v if x > 0):>3} won · {sum(v):+7.1f}pt · ROI {sum(v) / len(v):+.0%}"
    rules = (("NOW (all today's skips)", {"drift"}),
             ("− drifter skip", set()),
             ("− drifter, edge 30%+ only if not 🎯", {"edge_core"}),
             ("  + skip Ireland", {"edge_core", "ire"}),
             ("  + max 1 per race", {"edge_core", "ire", "max1"}),
             ("ALL 4 PROPOSALS", {"edge_core", "ire", "max1"}))
    out = ["", "PROPOSED RULES on the live picks (found in the backtest only - live is a fair test):",
           "💷 Night-before list (logged price):"]
    out += [f"  {lab:38} {run(rule, 'lpl')}" for lab, rule in rules[:-1]]
    out += ["🤖 Bot (BSP):"] + [f"  {lab:38} {run(rule, 'bpl')}" for lab, rule in rules[:-1]]
    return out
