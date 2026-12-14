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


def core_split(hist) -> str:
    """LIVE results split by Harry's core angle: the night-before list (1pt at the logged price) and the paper
    bot's bets (1pt at BSP). Each pick's result row is found in the index by date + name and run through the
    backtest's factors, so the 🎯 test is exactly the one the backtest used."""
    from .history import is_exchange
    from .values import _ensure
    db = hist.db
    _ensure(db)
    cache: dict = {}

    def lookup(day, horse):
        key = (day, _norm(horse))
        if key not in cache:
            cache[key] = None
            rid = None
            for r_id, hn in db.execute("SELECT r.race_id, r.horse FROM runs r JOIN races2 ra USING(race_id)"
                                       " WHERE ra.date=?", (day,)):
                if _norm(hn) == key[1]:
                    rid = r_id
                    break
            if rid:
                for r in _race_rows(db, rid):
                    if _norm(r["horse"]) == key[1]:
                        cache[key] = (r, _core_group(_backtest_tokens(db, r)))
                        break
        return cache[key]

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
