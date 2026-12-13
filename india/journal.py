"""Paper forward-test journal: mark setups when they fire, settle them after the close.

Nothing here places an order. A "mark" is a note that says: at this time, this stock
gave the setup, we would have bought (or sold short) here, with this stop and target.
After the session, `resolve` replays the bars that came next and settles the mark at
its stop, its target, or the flat-by time, net of Zerodha intraday charges.

mode "live"    marked by a run during the session, before the outcome was knowable
mode "replay"  marked afterwards from past bars, for a quick look; not a forward test
"""
from __future__ import annotations
import json
import os
from datetime import date, datetime, time

from .backtest import BAR, ORBRules, first_signal, plan_trade, play_out, settle
from .market_calendar import IST
from .universe import SECTOR_OF

JOURNAL_PATH = os.path.join("journal", "india-paper-journal.json")

PRESETS = {
    # the rule chosen by walk-forward on 2026-09-15..11-12 (see trader-india/SKILL.md)
    "aplus": dict(filters=("index",), stop="far", target_r=2.0, no_entries_after=time(10, 0)),
    "plain": dict(filters=(), stop="mid", target_r=1.0, no_entries_after=time(14, 30)),
}


def load(path: str = JOURNAL_PATH) -> dict:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return {"marks": []}


def save(doc: dict, path: str = JOURNAL_PATH) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, default=str)
    os.replace(tmp, path)


def mark_day(doc: dict, hist, day: date, rules: ORBRules, preset: str, mode: str, now: datetime,
             max_per_day: int, feed: str = "yahoo") -> list[dict]:
    """Add a mark for every symbol whose setup fired on `day` using bars complete by `now`."""
    known = {m["id"] for m in doc["marks"]}
    found = []
    for sym, by_day in hist.days.items():
        bars = [b for b in by_day.get(day, []) if b.complete and b.local_timestamp() + BAR <= now]
        hit = first_signal(sym, bars, rules, hist.ctx(sym, day))
        if not hit:
            continue
        sig, i = hit
        planned = plan_trade(sig, rules)
        if not planned:
            continue
        entry, stop, target, qty = planned
        side = 1 if sig.side == "LONG" else -1
        strength = side * (sig.entry_reference / bars[0].open - 1)
        found.append((sig, entry, stop, target, qty, strength))
    # the account's limit: the earliest signals, the strongest first within the same bar
    found.sort(key=lambda f: (f[0].timestamp, -f[5], f[0].symbol))
    added = []
    for rank, (sig, entry, stop, target, qty, strength) in enumerate(found, 1):
        mid = "%s:%s:%s" % (preset, day.isoformat(), sig.symbol)
        if mid in known:
            continue
        m = {
            "id": mid, "preset": preset, "mode": mode, "day": day.isoformat(), "symbol": sig.symbol,
            "sector": SECTOR_OF.get(sig.symbol, "Other"), "side": sig.side,
            "action": "BUY" if sig.side == "LONG" else "SELL SHORT",
            "signal_bar_close": (sig.timestamp + BAR).strftime("%H:%M"),
            "marked_at": now.strftime("%Y-%m-%d %H:%M") if mode == "live" else None,
            "entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2), "qty": qty,
            "range_high": sig.opening_range_high, "range_low": sig.opening_range_low,
            "rank": rank, "within_limit": rank <= max_per_day, "status": "open", "feed": feed,
        }
        doc["marks"].append(m)
        added.append(m)
    return added


def resolve(doc: dict, hist, rules_for, now: datetime) -> list[dict]:
    """Settle open marks whose session has reached its flat-by time."""
    settled = []
    for m in doc["marks"]:
        if m["status"] != "open":
            continue
        rules = rules_for(m["preset"])
        day = date.fromisoformat(m["day"])
        if now < datetime.combine(day, rules.flat_by, tzinfo=IST) + BAR:
            continue
        bars = hist.days.get(m["symbol"], {}).get(day)
        if not bars:
            continue
        hh, mm = map(int, m["signal_bar_close"].split(":"))
        entered = datetime.combine(day, time(hh, mm), tzinfo=IST)
        after = [b for b in bars if b.local_timestamp() >= entered]
        exit_px, outcome, exit_bar = play_out(m["side"], m["entry"], m["stop"], m["target"], after, rules)
        exit_time = (exit_bar.local_timestamp() + BAR).strftime("%H:%M") if exit_bar else m["signal_bar_close"]
        t = settle(m["symbol"], m["day"], m["side"], m["signal_bar_close"], m["entry"], m["stop"], m["target"],
                   m["range_high"], m["range_low"], m["qty"], exit_px, outcome, exit_time)
        m.update({"status": "closed", "exit": t.exit, "exit_time": t.exit_time, "outcome": t.outcome,
                  "gross_inr": t.gross_inr, "costs_inr": t.costs_inr, "net_inr": t.net_inr,
                  "r_gross": t.r_gross, "r_net": t.r_net,
                  "settled_at": now.strftime("%Y-%m-%d %H:%M")})
        settled.append(m)
    return settled


def rules_for_preset(preset: str, base: ORBRules) -> ORBRules:
    from dataclasses import replace
    return replace(base, **PRESETS[preset])


def scoreboard(marks: list[dict]) -> dict:
    closed = [m for m in marks if m["status"] == "closed"]
    out = {}
    for label, group in (("all marked", closed), ("within account limit", [m for m in closed if m["within_limit"]]),
                         ("live only", [m for m in closed if m["mode"] == "live"])):
        if not group:
            out[label] = {"trades": 0}
            continue
        wins = [m for m in group if m["net_inr"] > 0]
        out[label] = {
            "trades": len(group), "wins": len(wins), "win_rate": round(100 * len(wins) / len(group), 1),
            "targets": sum(m["outcome"] == "target" for m in group),
            "stops": sum(m["outcome"] == "stop" for m in group),
            "flats": sum(m["outcome"] == "flat" for m in group),
            "net_inr": round(sum(m["net_inr"] for m in group), 2),
            "costs_inr": round(sum(m["costs_inr"] for m in group), 2),
            "avg_r_net": round(sum(m["r_net"] for m in group) / len(group), 3),
            "days": len({m["day"] for m in group}),
        }
    return out
