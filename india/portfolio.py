"""Holdings monitor: value, P&L and alerts for a long-term portfolio. Read-only.

Each holding is priced from daily candles (Kite through the backend, or Yahoo for
BSE-only names). During the session the last daily candle is still forming; its
close is the latest price. Alerts fire once per holding, rule and day; the state of
what was already sent lives in portfolio/alerts-sent.json.
"""
from __future__ import annotations
import json
import os
from datetime import date, datetime

from .market_calendar import IST

HOLDINGS_PATH = os.path.join("portfolio", "holdings.json")
SENT_PATH = os.path.join("portfolio", "alerts-sent.json")

# a day's move worth an alert, by kind of holding (percent)
MOVE_PCT = {"stock": 3.0, "etf": 1.5, "gold": 1.5, "debt": 0.5}
VOLUME_X = 2.5
PORTFOLIO_DAY_PCT = 1.5


def load_holdings(path: str = HOLDINGS_PATH) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        rows = json.load(fh)["holdings"]
    for r in rows:
        if r["qty"] <= 0 or r["avg"] < 0:
            raise ValueError("Bad holding row for %s" % r.get("name"))
    return rows


def _sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def _rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def analyse(h: dict, bars: list) -> dict:
    """bars: daily candles, oldest first; the last one may still be forming (today)."""
    bars = sorted(bars, key=lambda b: b.local_timestamp())
    closes = [b.close for b in bars]
    if len(closes) < 2:
        raise ValueError("not enough history")
    last, prev = closes[-1], closes[-2]
    year = closes[-250:]
    hist = closes[:-1]  # everything before the latest candle, for "crossed today" checks
    out = {
        "name": h["name"], "symbol": h["symbol"], "kind": h["kind"], "qty": h["qty"], "avg": h["avg"],
        "price": round(last, 2), "prev_close": round(prev, 2), "as_of": bars[-1].local_timestamp().date().isoformat(),
        "forming": not bars[-1].complete,
        "chg_pct": round((last / prev - 1) * 100, 2),
        "day_pnl": round((last - prev) * h["qty"], 2),
        "value": round(last * h["qty"], 2), "invested": round(h["avg"] * h["qty"], 2),
        "high_52w": round(max(year), 2), "low_52w": round(min(year), 2),
        "sma50": _sma(closes, 50), "sma200": _sma(closes, 200), "rsi": _rsi(closes),
        "prev_sma50": _sma(hist, 50), "prev_sma200": _sma(hist, 200), "prev_rsi": _rsi(hist),
    }
    out["pnl"] = round(out["value"] - out["invested"], 2)
    out["pnl_pct"] = round(out["pnl"] / out["invested"] * 100, 2) if out["invested"] else None
    vols = [b.volume for b in bars]
    avg_vol = sum(vols[-21:-1]) / 20 if len(vols) > 21 else 0
    out["vol_x"] = round(vols[-1] / avg_vol, 2) if avg_vol else None
    out["alerts"] = rules(out, year)
    for k in ("sma50", "sma200", "rsi", "prev_sma50", "prev_sma200", "prev_rsi"):
        if out[k] is not None:
            out[k] = round(out[k], 2)
    return out


def rules(a: dict, year: list) -> list[tuple[str, str]]:
    """(rule key, plain message) for every alert condition met now."""
    found = []
    move = MOVE_PCT.get(a["kind"], 3.0)
    if abs(a["chg_pct"]) >= move:
        found.append(("move", "%s %s %+.2f%% today to %s (INR %+.0f on your %d)" % (
            a["name"], "up" if a["chg_pct"] > 0 else "down", a["chg_pct"], a["price"], a["day_pnl"], a["qty"])))
    prior = year[:-1]
    if prior and a["price"] > max(prior):
        found.append(("52w_high", "%s at a new 52-week high, %s" % (a["name"], a["price"])))
    if prior and a["price"] < min(prior):
        found.append(("52w_low", "%s at a new 52-week low, %s" % (a["name"], a["price"])))
    for n in (50, 200):
        now_ma, was_ma = a["sma%d" % n], a["prev_sma%d" % n]
        if now_ma and was_ma:
            if a["prev_close"] < was_ma and a["price"] >= now_ma:
                found.append(("above%d" % n, "%s crossed above its %d-day average (%.2f)" % (a["name"], n, now_ma)))
            if a["prev_close"] > was_ma and a["price"] <= now_ma:
                found.append(("below%d" % n, "%s fell below its %d-day average (%.2f)" % (a["name"], n, now_ma)))
    r, pr = a["rsi"], a["prev_rsi"]
    if r is not None and pr is not None:
        if r <= 30 < pr:
            found.append(("rsi_low", "%s oversold: RSI %.0f" % (a["name"], r)))
        if r >= 70 > pr:
            found.append(("rsi_high", "%s overbought: RSI %.0f" % (a["name"], r)))
    if a["kind"] == "stock" and a["vol_x"] and a["vol_x"] >= VOLUME_X:
        found.append(("volume", "%s trading at %.1fx its usual volume" % (a["name"], a["vol_x"])))
    return found


def summarize(rows: list[dict]) -> dict:
    value = sum(r["value"] for r in rows)
    invested = sum(r["invested"] for r in rows)
    day = sum(r["day_pnl"] for r in rows)
    prev_value = value - day
    return {"value": round(value, 2), "invested": round(invested, 2), "pnl": round(value - invested, 2),
            "pnl_pct": round((value / invested - 1) * 100, 2) if invested else None,
            "day_pnl": round(day, 2), "day_pct": round(day / prev_value * 100, 2) if prev_value else 0.0}


def new_alerts(rows: list[dict], summary: dict, today: date, path: str = SENT_PATH) -> list[str]:
    """Alerts not yet sent today; records them as sent."""
    sent = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            sent = json.load(fh)
    key_day = today.isoformat()
    sent = {k: v for k, v in sent.items() if v >= key_day}  # keep only today's
    fresh = []
    candidates = [("%s:%s" % (r["symbol"], rule), msg) for r in rows for rule, msg in r["alerts"]]
    if abs(summary["day_pct"]) >= PORTFOLIO_DAY_PCT:
        candidates.append(("PORTFOLIO:day", "Portfolio %s %+.2f%% today (INR %+.0f)" % (
            "up" if summary["day_pct"] > 0 else "down", summary["day_pct"], summary["day_pnl"])))
    for key, msg in candidates:
        k = "%s:%s" % (key_day, key)
        if k not in sent:
            sent[k] = key_day
            fresh.append(msg)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(sent, fh, indent=1, sort_keys=True)
    return fresh


def now_ist() -> datetime:
    return datetime.now(IST)
