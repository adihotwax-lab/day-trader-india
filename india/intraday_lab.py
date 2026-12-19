"""Intraday strategy lab: every setup family in india/setups.py, many settings, honest scoring.

How a variant is judged:
  * trades are simulated on 5-minute bars with Zerodha MIS charges and slippage;
  * the account takes at most 5 trades a day (the earliest; strongest first within a bar),
    risking 0.5 % of INR 1 lakh each; that capped book is what counts;
  * anchored walk-forward: the sessions are cut into blocks in time order; for each later
    block the variant with the best record on all the blocks before it is picked, then scored
    on that block, which it has never seen. The joined out-of-sample record is the honest
    result of "pick the best strategy and trade it". In-sample winners are not believed.
A champion is promoted to the live paper marks only if the selection process itself made
money out of sample, and the champion made money on the latest unseen block.
"""
from __future__ import annotations
import json
from datetime import date, time
from multiprocessing import get_context

from .costs import ZERODHA_INTRADAY
from . import setups as SU

FLAT_MIN = 15 * 60 + 15
SLIP = 2 / 10_000
MAX_PER_DAY = 5
PROMOTE = {"min_oos_trades": 60, "min_last_block_trades": 20}


def grid() -> list[dict]:
    g = []
    for or_min in (15, 30):
        for stop in ("far", "mid"):
            for tr in (1.0, 2.0, 0):
                for last in (time(10, 0), time(11, 30)):
                    for filt in ("", "index", "rs", "nr7", "trend", "index+vwap"):
                        g.append({"family": "orb", "or_min": or_min, "stop": stop, "target_r": tr,
                                  "last_entry": last, "filter": filt})
    for last in (time(11, 0), time(14, 0)):
        for atr in (0.3, 0.6):
            for tr in (1.5, 0):
                for filt in ("", "index"):
                    g.append({"family": "pdhl", "last_entry": last, "atr_stop": atr, "target_r": tr, "filter": filt})
    for gap in (0.0075, 0.015):
        for tgt in ("fill", "none"):
            g.append({"family": "gap_fade", "gap": gap, "target": tgt, "last_entry": time(11, 0)})
        for tr in (2.0, 0):
            g.append({"family": "gap_go", "gap": gap, "target_r": tr, "last_entry": time(10, 30)})
    for k in (2.0, 2.5, 3.0):
        for stop_sd in (1.0, 2.0):
            for filt in ("", "counter_index"):
                g.append({"family": "vwap_revert", "k": k, "stop_sd": stop_sd, "last_entry": time(14, 0), "filter": filt})
    for hold in (6, 12):
        for tr in (1.5, 0):
            for filt in ("", "index"):
                g.append({"family": "vwap_pullback", "hold_bars": hold, "target_r": tr, "last_entry": time(13, 30),
                          "filter": filt})
    for at in (time(14, 30), time(14, 45)):
        for move in (0.01, 0.02):
            for filt in ("", "index"):
                for atr in (0.3, 0.6):
                    g.append({"family": "late_momentum", "at": at, "move": move, "filter": filt, "atr_stop": atr})
    # "stocks in play" 5-minute ORB (Zarattini & Aziz 2023), ranked by relative volume
    for stop, atr in (("far", 0), ("atr", 0.1), ("atr", 0.25)):
        for tr in (2.0, 0):
            for filt in ("inplay", "inplay3", "inplay+index", "inplay+trend"):
                sp = {"family": "orb", "or_min": 5, "stop": stop, "target_r": tr, "last_entry": time(10, 30),
                      "filter": filt}
                if atr:
                    sp["atr_stop"] = atr
                g.append(sp)
    for th in (0.005, 0.01):
        for confirm in (0, 1):
            for atr in (0.3, 0.6):
                g.append({"family": "first_last", "th": th, "confirm": confirm, "atr_stop": atr, "at": time(14, 45)})
    for mr in (0.15, 0.3):
        for tr in (2.0, 0):
            for filt in ("", "index"):
                g.append({"family": "opening_drive", "min_range_atr": mr, "target_r": tr, "filter": filt})
    return g


def key(spec: dict) -> str:
    return json.dumps(SU.to_json(spec), sort_keys=True)


def play(s: SU.Session, e: dict) -> dict:
    """Exit for an entry: stop wins a bar that touches both, a gap through the stop fills at the
    open, flat at the last bar ending by 15:15. Same rules as backtest.play_out."""
    long = e["side"] == "LONG"
    stop, target = e["stop"], e["target"]
    px, outcome, last = None, "flat", e["i"]
    for j in range(e["i"] + 1, len(s.t)):
        if s.t[j] + 5 > FLAT_MIN:
            break
        last = j
        if (s.l[j] <= stop) if long else (s.h[j] >= stop):
            px, outcome = (min(stop, s.o[j]) if long else max(stop, s.o[j])), "stop"
            break
        if (s.h[j] >= target) if long else (s.l[j] <= target):
            px, outcome = target, "target"
            break
    if px is None:
        px = s.c[last]
    if outcome != "target":
        px *= (1 - SLIP) if long else (1 + SLIP)
    q, entry = e["qty"], e["entry"]
    gross = (px - entry) * q if long else (entry - px) * q
    buy, sell = (entry * q, px * q) if long else (px * q, entry * q)
    cost = ZERODHA_INTRADAY.round_trip(buy, sell)
    risk = abs(entry - stop) * q
    return {"symbol": s.symbol, "day": s.day.isoformat(), "t": s.t[e["i"]] + 5, "side": e["side"],
            "strength": e["strength"], "outcome": outcome, "net": gross - cost, "cost": cost,
            "r_net": (gross - cost) / risk, "r_gross": gross / risk}


_SESSIONS: list = []


def _run_spec(spec: dict) -> list[dict]:
    out = []
    for s in _SESSIONS:
        e = SU.entry_for(spec, s)
        if e:
            out.append(play(s, e))
    return out


def run_all(sessions: list, specs: list[dict], workers: int = 4) -> dict:
    """{spec key: all trades}. Forked workers share the sessions without copying them."""
    global _SESSIONS
    _SESSIONS = sessions
    if workers <= 1:
        return {key(sp): _run_spec(sp) for sp in specs}
    with get_context("fork").Pool(workers) as pool:
        res = pool.map(_run_spec, specs, chunksize=4)
    return {key(sp): r for sp, r in zip(specs, res)}


def capped(trades: list[dict], per_day: int = MAX_PER_DAY) -> list[dict]:
    by = {}
    for t in trades:
        by.setdefault(t["day"], []).append(t)
    out = []
    for d in sorted(by):
        out += sorted(by[d], key=lambda t: (t["t"], -t["strength"], t["symbol"]))[:per_day]
    return out


def stats(trades: list[dict]) -> dict:
    n = len(trades)
    if not n:
        return {"trades": 0, "net": 0.0, "avg_r": None, "win_pct": None, "days": 0}
    eq = peak = dd = 0.0
    for t in sorted(trades, key=lambda t: (t["day"], t["t"])):
        eq += t["net"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    wins = sum(t["net"] > 0 for t in trades)
    pos = sum(t["net"] for t in trades if t["net"] > 0)
    neg = -sum(t["net"] for t in trades if t["net"] <= 0)
    return {"trades": n, "days": len({t["day"] for t in trades}), "net": round(sum(t["net"] for t in trades), 2),
            "avg_r": round(sum(t["r_net"] for t in trades) / n, 3),
            "avg_r_gross": round(sum(t["r_gross"] for t in trades) / n, 3),
            "win_pct": round(100 * wins / n, 1), "costs": round(sum(t["cost"] for t in trades), 2),
            "profit_factor": round(pos / neg, 2) if neg else None, "max_dd": round(dd, 2)}


def blocks(sessions_days: list, n: int = 4) -> list[list]:
    days = sorted(set(sessions_days))
    size = len(days) // n
    return [days[i * size:(i + 1) * size] if i < n - 1 else days[i * size:] for i in range(n)]


def score(st: dict, min_trades: int) -> float:
    if st["trades"] < min_trades or st["avg_r"] is None:
        return float("-inf")
    return st["avg_r"]


def walk_forward(results: dict, specs: list[dict], session_days: list, n_blocks: int = 4) -> dict:
    """Anchored walk-forward on the capped book of every variant."""
    bl = blocks(session_days, n_blocks)
    cap = {k: capped(v) for k, v in results.items()}
    by_spec = {key(s): s for s in specs}
    folds, oos = [], []
    for k in range(1, len(bl)):
        train_days = {d.isoformat() for b in bl[:k] for d in b}
        test_days = {d.isoformat() for d in bl[k]}
        min_tr = max(20, len(train_days) // 3)
        tr = {kk: stats([t for t in v if t["day"] in train_days]) for kk, v in cap.items()}
        best = max(tr, key=lambda kk: score(tr[kk], min_tr))
        te_trades = [t for t in cap[best] if t["day"] in test_days]
        te = stats(te_trades)
        oos += te_trades
        folds.append({"train": [min(train_days), max(train_days)], "test": [min(test_days), max(test_days)],
                      "picked": SU.to_json(by_spec[best]), "rule": SU.describe(by_spec[best]),
                      "train_stats": tr[best], "test_stats": te})
    # every variant on every block, for the family table and the champion choice
    table = []
    for kk, v in cap.items():
        per = [stats([t for t in v if t["day"] in {d.isoformat() for d in b}]) for b in bl]
        table.append({"spec": SU.to_json(by_spec[kk]), "family": by_spec[kk]["family"], "rule": SU.describe(by_spec[kk]),
                      "all": stats(v), "uncapped": stats(results[kk]), "blocks": per,
                      "blocks_positive": sum(1 for p in per if p["trades"] and p["net"] > 0)})
    return {"blocks": [[b[0].isoformat(), b[-1].isoformat(), len(b)] for b in bl], "folds": folds,
            "oos": stats(oos), "table": table}


def choose_champion(wf: dict) -> dict:
    """Promotion gate: the selection process made money out of sample over enough trades, and the
    variant it picks today (best on every block so far) made money on the latest unseen block."""
    oos = wf["oos"]
    last = wf["folds"][-1]
    ok = (oos["trades"] >= PROMOTE["min_oos_trades"] and oos["net"] > 0 and (oos["avg_r"] or 0) > 0
          and last["test_stats"]["trades"] >= PROMOTE["min_last_block_trades"] and last["test_stats"]["net"] > 0)
    # today's pick: best on all blocks (what the next unseen month would trade)
    n_days = sum(b[2] for b in wf["blocks"])
    pick = max(wf["table"], key=lambda r: score(r["all"], max(30, n_days // 3)))
    by_family = {}
    for r in wf["table"]:
        f = r["family"]
        if f not in by_family or score(r["all"], 30) > score(by_family[f]["all"], 30):
            by_family[f] = r
    return {"promoted": ok, "spec": pick["spec"], "rule": pick["rule"], "record": pick["all"],
            "blocks": pick["blocks"], "reason": (
                "the pick-the-best process made INR %+.0f (%+.3fR a trade) on %d unseen trades, and the "
                "latest unseen block was INR %+.0f" % (oos["net"], oos["avg_r"] or 0, oos["trades"],
                                                        last["test_stats"]["net"])),
            "best_by_family": sorted(({"family": f, "rule": r["rule"], "spec": r["spec"], "all": r["all"],
                                       "blocks_positive": r["blocks_positive"], "blocks": len(r["blocks"])}
                                      for f, r in by_family.items()), key=lambda x: -(x["all"]["avg_r"] or -9))}


def build_sessions(intraday: dict, daily: dict, index_intraday: list, index_daily: list) -> list:
    """intraday/daily: {symbol: candles}. Each session sees only daily bars before its own day."""
    from .feeds import group_by_day
    idx_days = group_by_day(index_intraday or [])
    idx_close = sorted((c.local_timestamp().date(), c.close) for c in index_daily or [] if c.complete)
    out = []
    for sym, bars in intraday.items():
        d = sorted(((c.local_timestamp().date(), c.open, c.high, c.low, c.close, c.volume or 0)
                    for c in daily.get(sym, []) if c.complete))
        dates = [x[0] for x in d]
        import bisect
        for day, day_bars in group_by_day(bars).items():
            k = bisect.bisect_left(dates, day)
            j = bisect.bisect_left([x[0] for x in idx_close], day)
            s = SU.build_session(sym, day, day_bars, d[max(0, k - 60):k], idx_days.get(day),
                                 idx_close[j - 1][1] if j > 0 else None)
            if s:
                out.append(s)
    return sorted(out, key=lambda s: (s.day, s.symbol))


LAB_PATH = "journal/india-strategy-lab.json"


def run_lab(intraday: dict, daily: dict, index_intraday: list, index_daily: list, n_blocks: int = 4,
            workers: int = 4, feed: str = "", generated: str = "") -> dict:
    """The whole lab in one call: sessions, every variant, walk-forward, the champion. JSON-ready."""
    sessions = build_sessions(intraday, daily, index_intraday, index_daily)
    if not sessions:
        raise ValueError("no sessions to test: the intraday or daily history came back empty")
    specs = grid()
    results = run_all(sessions, specs, workers)
    days = [s.day for s in sessions]
    wf = walk_forward(results, specs, days, n_blocks)
    champ = choose_champion(wf)
    top = sorted(wf["table"], key=lambda r: -(r["all"]["avg_r"] if r["all"]["trades"] >= 40 else -9))[:15]
    return {"generated": generated, "feed": feed, "symbols": len(intraday), "sessions": len(sessions),
            "days": len(set(days)), "from": min(days).isoformat(), "to": max(days).isoformat(),
            "variants": len(specs), "blocks": wf["blocks"], "folds": wf["folds"], "oos": wf["oos"],
            "champion": champ, "top": [{k: r[k] for k in ("rule", "spec", "family", "all", "blocks_positive")}
                                       for r in top],
            "rules": {"risk_per_trade_inr": 500, "max_per_day": MAX_PER_DAY, "slippage_bps": SLIP * 10_000,
                      "flat_by": "15:15", "charges": "Zerodha MIS", "promotion": PROMOTE}}


def save_lab(doc: dict, path: str = LAB_PATH) -> None:
    import os
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, default=str)
    os.replace(path + ".tmp", path)


def load_champion(path: str = LAB_PATH) -> dict | None:
    """{spec, rule, promoted, generated} from the last lab run, or None if it never ran."""
    import os
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    ch = doc.get("champion") or {}
    if not ch.get("spec"):
        return None
    return {"spec": SU.from_json(ch["spec"]), "rule": ch["rule"], "promoted": bool(ch.get("promoted")),
            "generated": doc.get("generated"), "reason": ch.get("reason")}


HISTORY_PATH = "journal/india-lab-history.json"


def record_run(lab: dict, journal_doc: dict, path: str = HISTORY_PATH) -> dict:
    """Append this run to the lab's history, with how the previous run's pick then did in the live
    paper marks (the only record that is truly forward). Returns the new entry."""
    import os
    hist = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            hist = json.load(fh)
    since = hist[-1]["run"][:10] if hist else None
    fwd = None
    if since:
        marks = [m for m in journal_doc.get("marks", []) if m["preset"] == "lab" and m["status"] == "closed"
                 and m["day"] > since and m.get("within_limit")]   # runs happen after the close
        fwd = {"since": since, "pick": hist[-1]["champion"], "trades": len(marks),
               "net_inr": round(sum(m["net_inr"] for m in marks), 2),
               "avg_r": round(sum(m["r_net"] for m in marks) / len(marks), 3) if marks else None}
    ch = lab["champion"]
    entry = {"run": lab["generated"], "feed": lab["feed"], "sessions": lab["days"], "span": [lab["from"], lab["to"]],
             "variants": lab["variants"], "oos": {k: lab["oos"].get(k) for k in ("trades", "net", "avg_r", "avg_r_gross")},
             "champion": ch["rule"], "spec": ch["spec"], "promoted": ch["promoted"],
             "families": {r["family"]: r["all"]["avg_r"] for r in ch["best_by_family"]},
             "forward_of_previous_pick": fwd}
    hist.append(entry)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(hist, fh, indent=1, default=str)
    os.replace(path + ".tmp", path)
    return entry
