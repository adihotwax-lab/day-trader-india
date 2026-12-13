"""Virtual swing trading on the holdings' alerts. Paper only: no broker, no orders.

Rules (one rulebook, used both for the one-year replay and for the live paper book):
  buy    when a bullish alert fires on a holding you trade (not the gilt fund):
         crossed above its 50-day or 200-day average, a new 52-week high, or RSI
         dropping into oversold (a dip buy). Fixed slice of virtual cash per trade.
  sell   at the stop (stop_pct below entry), at the target (target_pct above), when
         a bearish alert fires (fell below the 50-day or 200-day average, RSI
         overbought), or at the close of the max_hold_days-th session, whichever first.
         If one day's range touches both stop and target, the stop is assumed.
Long only, delivery (CNC) charges, no leverage. Results are simulated.
"""
from __future__ import annotations
import json
import os
from dataclasses import asdict, dataclass
from datetime import date

from .costs import ZERODHA_DELIVERY
from .portfolio import analyse

BUY_RULES = ("above50", "above200", "52w_high", "rsi_low")
SELL_RULES = ("below50", "below200", "rsi_high")
BOOK_PATH = os.path.join("portfolio", "virtual-book.json")


@dataclass(frozen=True)
class SwingRules:
    capital: float = 100_000.0
    per_trade: float = 20_000.0
    max_open: int = 5
    stop_pct: float = 4.0
    target_pct: float = 6.0
    max_hold_days: int = 3
    slippage_bps: float = 5.0
    buy_rules: tuple = BUY_RULES


def buy_signal(a: dict, rules: SwingRules) -> str | None:
    if a["kind"] == "debt":
        return None
    for key, _ in a["alerts"]:
        if key in rules.buy_rules:
            return key
    return None


def sell_signal(a: dict) -> str | None:
    for key, _ in a["alerts"]:
        if key in SELL_RULES:
            return key
    return None


def _close_trade(pos: dict, price: float, why: str, day: str, rules: SwingRules) -> dict:
    px = price * (1 - rules.slippage_bps / 10_000) if why not in ("target",) else price
    buy_v, sell_v = pos["entry"] * pos["qty"], px * pos["qty"]
    costs = ZERODHA_DELIVERY.round_trip(buy_v, sell_v)
    net = sell_v - buy_v - costs
    return dict(pos, exit=round(px, 2), exit_day=day, exit_reason=why, costs=costs,
                net=round(net, 2), net_pct=round(net / buy_v * 100, 2))


def step(book: dict, analyses: dict, day: str, rules: SwingRules, final: bool) -> list[str]:
    """Advance the book with today's analyses {symbol: analyse() output incl. today's
    'day_high'/'day_low'}. final=True at the close (time exits apply). Returns log lines."""
    log = []
    still = []
    for pos in book["open"]:
        a = analyses.get(pos["symbol"])
        if not a:
            still.append(pos)
            continue
        if day > pos["entry_day"]:
            if day not in pos.setdefault("days_held", []):
                pos["days_held"].append(day)
        why, px = None, None
        if day > pos["entry_day"] or a.get("intraday_after_entry"):
            lo, hi = a.get("day_low", a["price"]), a.get("day_high", a["price"])
            if lo <= pos["stop"]:
                why, px = "stop", min(pos["stop"], a.get("day_open", pos["stop"]))
            elif hi >= pos["target"]:
                why, px = "target", pos["target"]
        if not why:
            s = sell_signal(a)
            if s and day > pos["entry_day"]:
                why, px = "alert:" + s, a["price"]
        if not why and final and len(pos.get("days_held", [])) >= rules.max_hold_days:
            why, px = "time", a["price"]
        if why:
            t = _close_trade(pos, px, why, day, rules)
            book["cash"] = round(book["cash"] + t["exit"] * t["qty"] - t["costs"], 2)
            book["closed"].append(t)
            log.append("SELL %s %d @ %.2f (%s): %s INR %+.0f" % (t["symbol"], t["qty"], t["exit"], why,
                                                                "profit" if t["net"] > 0 else "loss", t["net"]))
        else:
            still.append(pos)
    book["open"] = still
    held = {p["symbol"] for p in book["open"]}
    for sym, a in sorted(analyses.items()):
        if len(book["open"]) >= rules.max_open:
            break
        if sym in held:
            continue
        sig = buy_signal(a, rules)
        if not sig:
            continue
        px = a["price"] * (1 + rules.slippage_bps / 10_000)
        qty = int(min(rules.per_trade, book["cash"]) // px)
        if qty <= 0:
            continue
        pos = {"symbol": sym, "name": a["name"], "qty": qty, "entry": round(px, 2), "entry_day": day,
               "why": sig, "stop": round(px * (1 - rules.stop_pct / 100), 2),
               "target": round(px * (1 + rules.target_pct / 100), 2), "days_held": []}
        book["cash"] = round(book["cash"] - px * qty, 2)
        book["open"].append(pos)
        held.add(sym)
        log.append("BUY  %s %d @ %.2f (%s), stop %.2f, target %.2f" % (sym, qty, px, sig, pos["stop"], pos["target"]))
    return log


def new_book(rules: SwingRules) -> dict:
    return {"capital": rules.capital, "cash": rules.capital, "open": [], "closed": [], "rules": asdict(rules)}


def mark_to_market(book: dict, prices: dict) -> dict:
    open_value = sum(prices.get(p["symbol"], p["entry"]) * p["qty"] for p in book["open"])
    equity = book["cash"] + open_value
    closed = book["closed"]
    wins = [t for t in closed if t["net"] > 0]
    return {"equity": round(equity, 2), "pnl": round(equity - book["capital"], 2),
            "pnl_pct": round((equity / book["capital"] - 1) * 100, 2), "cash": book["cash"],
            "open": len(book["open"]), "closed": len(closed), "wins": len(wins),
            "realized": round(sum(t["net"] for t in closed), 2), "costs": round(sum(t["costs"] for t in closed), 2)}


def replay(holdings: list[dict], history: dict, rules: SwingRules, start: date | None = None) -> tuple[dict, list]:
    """Walk the daily bars, deciding each day at the close with only what was known then.
    history: {symbol: [daily candles oldest first]} (complete candles only)."""
    days = sorted({b.local_timestamp().date() for bars in history.values() for b in bars})
    days = [d for d in days if start is None or d >= start]
    book = new_book(rules)
    by_sym = {h["symbol"]: h for h in holdings}
    index = {s: {b.local_timestamp().date(): i for i, b in enumerate(bars)} for s, bars in history.items()}
    log = []
    for d in days:
        analyses = {}
        for sym, bars in history.items():
            i = index[sym].get(d)
            if i is None or i < 60:
                continue
            a = analyse(by_sym[sym], bars[: i + 1])
            b = bars[i]
            a.update(day_open=b.open, day_high=b.high, day_low=b.low)
            analyses[sym] = a
        for line in step(book, analyses, d.isoformat(), rules, final=True):
            log.append("%s %s" % (d, line))
    return book, log


def buy_and_hold(history: dict, capital: float, start_index: int = 60) -> float:
    """Equal money in every tradable holding at the replay's first day, held to the end."""
    usable = [bars for bars in history.values() if len(bars) > start_index + 1]
    if not usable:
        return 0.0
    slice_ = capital / len(usable)
    end = sum(slice_ / bars[start_index].close * bars[-1].close for bars in usable)
    return round(end - capital, 2)


# A rule earns a "consider it on Groww" alert only after it clears both bars:
CONFIDENCE = {"min_replay_trades": 30, "min_replay_avg_pct": 0.3, "min_live_sessions": 10, "min_live_pnl": 0.0}


def rule_stats(closed: list[dict]) -> dict:
    out = {}
    for t in closed:
        r = out.setdefault(t["why"], {"trades": 0, "net": 0.0, "sum_pct": 0.0})
        r["trades"] += 1
        r["net"] += t["net"]
        r["sum_pct"] += t["net_pct"]
    for r in out.values():
        r["avg_pct"] = round(r["sum_pct"] / r["trades"], 2)
        r["net"] = round(r["net"], 2)
        del r["sum_pct"]
    return out


def confident_rules(replay_stats: dict, live_book: dict | None) -> list[str]:
    """Rules that have earned real-money alerts: enough replay trades with a big enough
    average after charges, AND a positive live paper record over enough sessions."""
    if not live_book:
        return []
    sessions = len(live_book.get("sessions", []))
    live = rule_stats(live_book["closed"])
    ok = []
    for rule, r in replay_stats.items():
        lv = live.get(rule)
        if (r["trades"] >= CONFIDENCE["min_replay_trades"] and r["avg_pct"] >= CONFIDENCE["min_replay_avg_pct"]
                and sessions >= CONFIDENCE["min_live_sessions"] and lv and lv["net"] > CONFIDENCE["min_live_pnl"]):
            ok.append(rule)
    return ok


def load_book(path: str = BOOK_PATH) -> dict | None:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def save_book(book: dict, path: str = BOOK_PATH) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(book, fh, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------- lab strategy, live
# The strategy lab (india/lab.py) scores whole-position strategies on daily bars with a
# walk-forward split. The one that held up best on the years it was not tuned on runs
# here as a second virtual book, with the lab's own execution: decide at a session's
# close on complete bars, fill at the next session's open (plus slippage), delivery
# charges, long only. Its decisions are the week's strategy alerts. Paper only.

# walk-forward results (lab.walk_forward's output). portfolio/lab.json is the yearly lab's
# own file (portfolio lab), a different shape, so this one has its own name.
LAB_PATH = os.path.join("portfolio", "walk-forward.json")
STRATEGY_BOOK_PATH = os.path.join("portfolio", "strategy-book.json")


def pick_strategy(lab: dict) -> dict | None:
    """Best family by test-period P&L among those that made money in both train and
    test, with at least one closed trade in test (buy-and-hold is not a signal)."""
    if not isinstance(lab.get("families"), list):
        return None  # not walk-forward output (e.g. the yearly lab's portfolio/lab.json)
    hold_test = lab.get("hold", {}).get("test", {}).get("pnl")
    ok = [f for f in lab.get("families", [])
          if f["test"]["pnl"] > 0 and f["train"]["pnl"] > 0 and f["test"]["trades"] > 0]
    if not ok:
        return None
    best = max(ok, key=lambda f: f["test"]["pnl"])
    symbols = sorted((lab.get("hold") or {}).get("per_symbol") or {})
    return {"strategy": best["strategy"], "params": best["params"], "rule": best["rule"], "symbols": symbols,
            "test": best["test"], "train": best["train"], "lab_window": {"train": lab.get("train"), "test": lab.get("test")},
            "hold_test_pnl": hold_test, "beats_hold": hold_test is None or best["test"]["pnl"] > hold_test}


def load_strategy(path: str = LAB_PATH) -> dict | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return pick_strategy(json.load(fh))


def new_strategy_book(strategy: dict, symbols: list[str], capital: float) -> dict:
    return {"strategy": strategy["strategy"], "params": strategy["params"], "rule": strategy["rule"],
            "capital": capital, "cash": capital, "slice": round(capital / max(1, len(symbols)), 2),
            "open": [], "closed": [], "pending": None, "sessions": [], "ever_held": []}


def strategy_fill(book: dict, opens: dict, day: str) -> list[str]:
    """Fill the orders decided at an earlier close at today's open. opens: {symbol: open}."""
    from .lab import SLIP
    pend = book.get("pending")
    if not pend or pend["decided"] >= day:
        return []
    log, left = [], []
    for sym, side in pend["orders"]:
        px0 = opens.get(sym)
        if px0 is None:
            left.append([sym, side])  # no bar for it today; try again next session
            continue
        if side == "SELL":
            pos = next((p for p in book["open"] if p["symbol"] == sym), None)
            if not pos:
                continue
            px = round(px0 * (1 - SLIP), 2)
            buy_v, sell_v = pos["entry"] * pos["qty"], px * pos["qty"]
            costs = ZERODHA_DELIVERY.round_trip(buy_v, sell_v)
            net = sell_v - buy_v - costs
            book["open"].remove(pos)
            book["cash"] = round(book["cash"] + sell_v - costs, 2)
            book["closed"].append(dict(pos, exit=round(px, 2), exit_day=day, exit_reason=book["strategy"],
                                       costs=costs, net=round(net, 2), net_pct=round(net / buy_v * 100, 2)))
            log.append("SELL %s %d @ %.2f: %s INR %+.0f" % (sym, pos["qty"], px, "profit" if net > 0 else "loss", net))
    buys = [s for s, side in pend["orders"] if side == "BUY" and s in opens
            and not any(p["symbol"] == s for p in book["open"])]
    for sym in buys:
        px = round(opens[sym] * (1 + SLIP), 2)
        budget = book["slice"] if book["strategy"] != "rotation" else book["cash"] / max(1, len(buys) - buys.index(sym))
        qty = int(min(budget, book["cash"]) // px)
        if qty <= 0:
            continue
        book["cash"] = round(book["cash"] - px * qty, 2)
        book["open"].append({"symbol": sym, "qty": qty, "entry": round(px, 2), "entry_day": day,
                             "why": book["strategy"], "peak": round(px, 2)})
        if sym not in book["ever_held"]:
            book["ever_held"].append(sym)
        log.append("BUY  %s %d @ %.2f" % (sym, qty, px))
    book["pending"] = {"decided": pend["decided"], "orders": left} if left else None
    return log


def strategy_decide(book: dict, hist: dict, day: str) -> list[list[str]]:
    """At the close of `day`, decide tomorrow's orders from complete daily bars.
    hist: {symbol: [complete daily candles oldest first, ending with `day`]}."""
    from .lab import RULES, sma
    name, p = book["strategy"], book["params"]
    held = {pos["symbol"]: pos for pos in book["open"]}
    orders = []
    if name == "rotation":
        n = len(book["sessions"]) - 1  # sessions counted from the book's first, like the lab's dates
        if n % p["every"]:
            return []
        scores = []
        for s, b in hist.items():
            c = [x.close for x in b]
            i = len(c) - 1
            if i < max(p["lb"], 200):
                continue
            if c[i] > sma(c, 200, i):
                scores.append((c[i] / c[i - p["lb"]] - 1, s))
        want = [s for r, s in sorted(scores, reverse=True)[:p["k"]] if r > 0]
        orders += [[s, "SELL"] for s in held if s not in want]
        orders += [[s, "BUY"] for s in want if s not in held]
    else:
        fn = RULES[name][0]
        for s, b in sorted(hist.items()):
            if not b:
                continue
            c = [x.close for x in b]
            pos = held.get(s)
            st = {"in": pos is not None, "c": c, "never_in": s not in book["ever_held"]}
            if pos:
                st["peak"] = pos.get("peak", pos["entry"])
            sig = fn(st, b, len(b) - 1, p)
            if pos and "peak" in st:
                pos["peak"] = round(st["peak"], 2)
            if sig == "buy" and not pos:
                orders.append([s, "BUY"])
            elif sig == "sell" and pos:
                orders.append([s, "SELL"])
    book["pending"] = {"decided": day, "orders": orders} if orders else None
    return orders


def strategy_seed(book: dict, hist: dict, day: str) -> list[list[str]]:
    """For a new book: walk the rule over the history it has, and queue a buy at the next
    open for every holding the strategy would be in now, so the paper book starts where the
    backtested strategy stands instead of waiting weeks for fresh signals. Rotation decides
    its first basket on its own at the first close, so it needs no seeding."""
    from .lab import RULES
    if book["strategy"] == "rotation":
        return []
    fn = RULES[book["strategy"]][0]
    orders = []
    for s, b in sorted(hist.items()):
        c = [x.close for x in b]
        st = {"in": False, "c": c, "never_in": True}
        for i in range(len(b)):
            sig = fn(st, b, i, book["params"])
            if sig == "buy" and not st["in"]:
                st.update({"in": True, "never_in": False, "peak": c[i]})
            elif sig == "sell" and st["in"]:
                st["in"] = False
                st.pop("peak", None)
        if st["in"]:
            orders.append([s, "BUY"])
    book["pending"] = {"decided": day, "orders": orders} if orders else None
    book["seeded"] = day
    return orders
