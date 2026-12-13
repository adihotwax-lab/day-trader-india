"""Trend guard and breakout book on the holdings: what the strategy lab chose for live paper use.

Paper only: no broker, no orders. Decisions are taken at the close (the 15:43 run) with that
day's bars, and fill at the next session's open, exactly as india/lab.py backtests them.

Two shadow books mirror the holdings at their real quantities:
  hold   never trades (what you actually do today)
  guard  the 50/200 trend rule: step aside while the 50-day average is below the 200-day,
         buy back when it crosses above. In the lab this lost less in down years
         (2026: -3.9% vs -7.6% equal-weight) but gave up upside in good years, so it is a
         risk signal, not a profit promise. Debt funds, gold bonds and anything with under
         200 sessions of history stay held.
One virtual cash book (breakout):
  breakout  while the 50-day average is above the 200-day, buy a close above the 55-day
            high; sell a close below the 20-day low. Fixed slice per trade, delivery charges.
"""
from __future__ import annotations
import json
import os
from datetime import date

from . import lab
from .costs import ZERODHA_DELIVERY

GUARD_PATH = os.path.join("portfolio", "guard-book.json")
NO_GUARD_KINDS = ("debt", "gold")   # gold bonds: tax-free if held to maturity, illiquid on exchange
SLIP = lab.SLIP
PER_TRADE = 20_000.0
MAX_OPEN = 5


def trend_state(bars: list) -> dict | None:
    """50/200 state at the last bar and at the one before; None with under 201 bars."""
    c = [b.close for b in bars]
    n = len(c) - 1
    if n < 201:
        return None
    f, s = lab.sma(c, 50, n), lab.sma(c, 200, n)
    pf, ps = lab.sma(c, 50, n - 1), lab.sma(c, 200, n - 1)
    hi55 = max(b.high for b in bars[n - 55:n])
    lo20 = min(b.low for b in bars[n - 20:n])
    return {"close": c[n], "sma50": round(f, 2), "sma200": round(s, 2), "up": f > s, "was_up": pf > ps,
            "above200": c[n] > s, "hi55": hi55, "lo20": lo20,
            "breakout": f > s and c[n] > hi55, "breakdown": c[n] < lo20}


def events(sym: str, st: dict) -> list[tuple[str, str]]:
    out = []
    if st["up"] and not st["was_up"]:
        out.append(("golden_cross", "%s: 50-day average crossed ABOVE the 200-day (%.2f > %.2f): uptrend resumed"
                    % (sym, st["sma50"], st["sma200"])))
    if st["was_up"] and not st["up"]:
        out.append(("death_cross", "%s: 50-day average crossed BELOW the 200-day (%.2f < %.2f): trend guard steps aside"
                    % (sym, st["sma50"], st["sma200"])))
    if st["breakout"]:
        out.append(("breakout55", "%s: closed %.2f above its 55-day high %.2f in an uptrend" % (sym, st["close"], st["hi55"])))
    return out


def new_book(holdings: list[dict], start: str) -> dict:
    qty = {h["symbol"]: h["qty"] for h in holdings}
    return {"start": start, "sessions": [], "start_prices": {},
            "hold": {"qty": dict(qty)},
            "guard": {"qty": dict(qty), "cash": 0.0, "costs": 0.0, "out": {}, "pending": [], "trades": []},
            "breakout": {"capital": 100_000.0, "cash": 100_000.0, "open": {}, "pending": [], "closed": [], "costs": 0.0},
            "states": {}}


def load(path: str = GUARD_PATH) -> dict | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save(book: dict, path: str = GUARD_PATH) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(book, fh, indent=1, default=str)


def _fill_pending(book: dict, today: str, opens: dict, log: list) -> None:
    """Orders decided on an earlier close fill at today's open."""
    g = book["guard"]
    keep = []
    for o in g["pending"]:
        sym = o["symbol"]
        if o["decided"] >= today or sym not in opens:
            keep.append(o)
            continue
        if o["side"] == "SELL" and g["qty"].get(sym, 0) > 0:
            q = g["qty"][sym]
            px = opens[sym] * (1 - SLIP)
            cost = ZERODHA_DELIVERY.round_trip(0, px * q) - 0  # sell-side charges (+DP); buy side was paid at purchase
            g["cash"] += px * q - cost
            g["costs"] += cost
            g["out"][sym] = {"qty": q, "sold": round(px, 2), "day": today}
            g["qty"][sym] = 0
            g["trades"].append({"day": today, "side": "SELL", "symbol": sym, "qty": q, "px": round(px, 2), "why": o["why"]})
            log.append("GUARD SELL %s %d @ %.2f (%s)" % (sym, q, px, o["why"]))
        elif o["side"] == "BUY" and sym in g["out"]:
            px = opens[sym] * (1 + SLIP)
            q = int(g["cash"] // px) if g["cash"] < g["out"][sym]["qty"] * px else g["out"][sym]["qty"]
            if q > 0:
                cost = ZERODHA_DELIVERY.round_trip(px * q, 0) - ZERODHA_DELIVERY.dp_per_sell
                g["cash"] -= px * q + cost
                g["costs"] += cost
                g["qty"][sym] = q
                g["out"].pop(sym)
                g["trades"].append({"day": today, "side": "BUY", "symbol": sym, "qty": q, "px": round(px, 2), "why": o["why"]})
                log.append("GUARD BUY  %s %d @ %.2f (%s)" % (sym, q, px, o["why"]))
    g["pending"] = keep

    b = book["breakout"]
    keep = []
    for o in b["pending"]:
        sym = o["symbol"]
        if o["decided"] >= today or sym not in opens:
            keep.append(o)
            continue
        if o["side"] == "BUY" and sym not in b["open"] and len(b["open"]) < MAX_OPEN:
            px = opens[sym] * (1 + SLIP)
            q = int(min(PER_TRADE, b["cash"]) // px)
            if q > 0:
                b["cash"] -= px * q
                b["open"][sym] = {"qty": q, "entry": round(px, 2), "day": today}
                log.append("BREAKOUT BUY  %s %d @ %.2f (closed above 55-day high on %s)" % (sym, q, px, o["decided"]))
        elif o["side"] == "SELL" and sym in b["open"]:
            p = b["open"].pop(sym)
            px = opens[sym] * (1 - SLIP)
            cost = ZERODHA_DELIVERY.round_trip(p["entry"] * p["qty"], px * p["qty"])
            net = (px - p["entry"]) * p["qty"] - cost
            b["cash"] += px * p["qty"] - cost
            b["costs"] += cost
            b["closed"].append(dict(p, symbol=sym, exit=round(px, 2), exit_day=today, costs=cost, net=round(net, 2)))
            log.append("BREAKOUT SELL %s %d @ %.2f (closed below 20-day low): INR %+.0f" % (sym, p["qty"], px, net))
    b["pending"] = keep


def step(book: dict, holdings: list[dict], history: dict, today: str, final: bool) -> tuple[list, list]:
    """history: {symbol: daily bars oldest first, today's included if it traded}.
    Returns (log lines of virtual fills/decisions, trend events)."""
    log, evs = [], []
    kinds = {h["symbol"]: h["kind"] for h in holdings}
    opens = {s: b[-1].open for s, b in history.items()
             if b and b[-1].local_timestamp().date().isoformat() == today}
    if not book["start_prices"]:
        book["start_prices"] = {s: b[-1].close for s, b in history.items() if b}
    _fill_pending(book, today, opens, log)
    if not final or not opens:
        return log, evs
    if today not in book["sessions"]:
        book["sessions"].append(today)
    g, bk = book["guard"], book["breakout"]
    for sym, bars in sorted(history.items()):
        if sym not in opens:
            continue
        st = trend_state(bars)
        if st is None:
            continue
        prev = book["states"].get(sym)
        book["states"][sym] = {"up": st["up"], "sma50": st["sma50"], "sma200": st["sma200"], "close": st["close"]}
        if prev is not None:          # report changes only, never the standing state
            evs.extend(e for e in events(sym, st) if e[0] != "breakout55")
        if st["breakout"]:
            evs.append(events(sym, st)[-1])
        guarded = kinds.get(sym) not in NO_GUARD_KINDS
        if guarded and not st["up"] and g["qty"].get(sym, 0) > 0 and not any(o["symbol"] == sym for o in g["pending"]):
            g["pending"].append({"symbol": sym, "side": "SELL", "why": "50-day under 200-day", "decided": today})
            log.append("GUARD decides SELL %s at the next open (50-day %.2f under 200-day %.2f)" % (sym, st["sma50"], st["sma200"]))
        if guarded and st["up"] and sym in g["out"] and not any(o["symbol"] == sym for o in g["pending"]):
            g["pending"].append({"symbol": sym, "side": "BUY", "why": "50-day back above 200-day", "decided": today})
            log.append("GUARD decides BUY back %s at the next open" % sym)
        if kinds.get(sym) in NO_GUARD_KINDS:
            continue
        if sym in bk["open"] and st["breakdown"]:
            bk["pending"].append({"symbol": sym, "side": "SELL", "decided": today})
            log.append("BREAKOUT decides SELL %s at the next open (close %.2f under 20-day low %.2f)" % (sym, st["close"], st["lo20"]))
        elif sym not in bk["open"] and st["breakout"] and len(bk["open"]) + len(bk["pending"]) < MAX_OPEN:
            bk["pending"].append({"symbol": sym, "side": "BUY", "decided": today})
            log.append("BREAKOUT decides BUY %s at the next open (close %.2f over 55-day high %.2f)" % (sym, st["close"], st["hi55"]))
    return log, evs


def mark(book: dict, prices: dict) -> dict:
    """Shadow-book values now, and the change since the book started."""
    sp = book["start_prices"] or prices      # not started yet: nothing has moved
    def value(qty):
        return sum(q * prices.get(s, sp.get(s, 0)) for s, q in qty.items())
    start = value_at(book["hold"]["qty"], sp)
    hold_now = value(book["hold"]["qty"])
    g = book["guard"]
    guard_now = value(g["qty"]) + g["cash"]
    b = book["breakout"]
    b_now = b["cash"] + sum(p["qty"] * prices.get(s, p["entry"]) for s, p in b["open"].items())
    return {"since": book["start"], "sessions": len(book["sessions"]),
            "hold_pnl": round(hold_now - start, 2), "guard_pnl": round(guard_now - start, 2),
            "guard_minus_hold": round(guard_now - hold_now, 2), "guard_out": sorted(g["out"]),
            "guard_pending": [o["side"] + " " + o["symbol"] for o in g["pending"]], "guard_costs": round(g["costs"], 2),
            "breakout_pnl": round(b_now - b["capital"], 2), "breakout_open": sorted(b["open"]),
            "breakout_closed": len(b["closed"]), "breakout_pending": [o["side"] + " " + o["symbol"] for o in b["pending"]]}


def value_at(qty: dict, prices: dict) -> float:
    return sum(q * prices.get(s, 0) for s, q in qty.items())


def standing(history: dict, holdings: list[dict]) -> list[dict]:
    """Every holding's trend now, for the report and the brief."""
    out = []
    for h in holdings:
        bars = history.get(h["symbol"])
        st = trend_state(bars) if bars else None
        out.append({"symbol": h["symbol"], "kind": h["kind"],
                    "trend": None if st is None else ("up" if st["up"] else "down"),
                    "above200": None if st is None else st["above200"],
                    "sma50": st and st["sma50"], "sma200": st and st["sma200"], "close": st and round(st["close"], 2),
                    "guarded": h["kind"] not in NO_GUARD_KINDS and st is not None})
    return out
