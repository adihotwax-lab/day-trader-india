"""Replay the 15-minute opening-range breakout on completed 5-minute NSE bars.

Rules (all in IST):
  entry   close of the first completed 5-minute bar after 09:30 that closes outside
          the 09:15-09:30 range (india.strategies.opening_range_breakout), no later
          than no_entries_after; filled at that close plus slippage
  stop    range midpoint ("mid") or the far side of the range ("far")
  target  target_r times the risk
  exit    first bar that touches stop or target; if one bar touches both, the stop
          is assumed (conservative); otherwise flat at the close of the last bar
          that ends by flat_by
Sizing uses paper.risk.position_size on INR capital, no leverage. Costs use
india.costs (Zerodha intraday estimate). Results are simulated, not a prediction.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import date, datetime, time, timedelta

from paper.risk import position_size
from .candles import Candle
from .costs import ZERODHA_INTRADAY, IntradayCharges
from .strategies import Signal, opening_range_breakout

BAR = timedelta(minutes=5)


@dataclass(frozen=True)
class ORBRules:
    stop: str = "mid"                 # mid | far
    target_r: float = 1.0
    no_entries_after: time = time(14, 30)
    flat_by: time = time(15, 15)      # Zerodha squares off MIS from about 15:20
    slippage_bps: float = 2.0         # each side
    allow_short: bool = True
    capital_inr: float = 100_000.0
    risk_pct: float = 0.5
    filters: tuple = ()               # any of FILTERS; all must agree at the signal bar


FILTERS = {
    "vwap": "signal close on the trade's side of the session VWAP",
    "trend": "previous daily close on the trade's side of its 20-day average",
    "index": "NIFTY 50 on the trade's side of its own open at the signal bar",
    "volume": "signal bar volume at least 1.2x the day's average bar so far",
}


@dataclass
class DayContext:
    """What was knowable at the signal bar besides the stock's own bars."""
    index_bars: list = None           # NIFTY 50 5-minute bars for the day
    prior_closes: list = None         # the stock's daily closes before this day


def vwap(bars: list[Candle]) -> float:
    pv = sum((b.high + b.low + b.close) / 3 * b.volume for b in bars)
    v = sum(b.volume for b in bars)
    return pv / v if v else bars[-1].close


def passes(sig: Signal, bars_so_far: list[Candle], rules: "ORBRules", ctx: DayContext | None) -> bool:
    long = sig.side == "LONG"
    side = 1 if long else -1
    for f in rules.filters:
        if f == "vwap":
            if side * (sig.entry_reference - vwap(bars_so_far)) <= 0:
                return False
        elif f == "trend":
            closes = (ctx.prior_closes if ctx else None) or []
            if len(closes) < 20 or side * (closes[-1] - sum(closes[-20:]) / 20) <= 0:
                return False
        elif f == "index":
            idx = [b for b in ((ctx.index_bars if ctx else None) or [])
                   if b.complete and b.local_timestamp() <= sig.timestamp]
            if not idx or side * (idx[-1].close - idx[0].open) <= 0:
                return False
        elif f == "volume":
            vols = [b.volume for b in bars_so_far]
            if not vols or vols[-1] < 1.2 * sum(vols) / len(vols):
                return False
        else:
            raise ValueError("Unknown filter %r (%s)" % (f, ", ".join(FILTERS)))
    return True


@dataclass
class Trade:
    symbol: str
    day: str
    side: str
    entry_time: str
    entry: float
    stop: float
    target: float
    range_high: float
    range_low: float
    exit_time: str
    exit: float
    outcome: str        # target | stop | flat
    qty: int
    gross_inr: float
    costs_inr: float
    net_inr: float
    r_gross: float
    r_net: float

    def to_dict(self) -> dict:
        return asdict(self)


def first_signal(symbol: str, day_bars: list[Candle], rules: ORBRules,
                 ctx: DayContext | None = None) -> tuple[Signal, int] | None:
    """The first breakout bar of the day that passes the rule's filters, or None.
    Only completed bars are considered, and only what was known at that bar."""
    bars = sorted((c for c in day_bars if c.complete), key=lambda c: c.local_timestamp())
    if not bars:
        return None
    first = bars[0].local_timestamp()
    or_start = first.replace(hour=9, minute=15, second=0, microsecond=0)
    or_end = first.replace(hour=9, minute=30, second=0, microsecond=0)
    opening = [c for c in bars if or_start <= c.local_timestamp() < or_end]
    if len(opening) < 3:
        return None
    hi, lo = max(c.high for c in opening), min(c.low for c in opening)
    for i, bar in enumerate(bars):
        t = bar.local_timestamp()
        if t < or_end:
            continue
        if (t + BAR).time() > rules.no_entries_after:
            return None
        if lo <= bar.close <= hi:
            continue  # cheap pre-check; the tested strategy function decides below
        sig = opening_range_breakout(symbol, bars[: i + 1])
        if sig is None:
            continue
        if sig.side == "SHORT" and not rules.allow_short:
            continue
        if passes(sig, bars[: i + 1], rules, ctx):
            return sig, i
    return None


def plan_trade(sig: Signal, rules: ORBRules) -> tuple[float, float, float, int] | None:
    """Entry (with slippage), stop, target and INR-sized quantity for a signal, or None."""
    long = sig.side == "LONG"
    slip = rules.slippage_bps / 10_000
    entry = sig.entry_reference * (1 + slip if long else 1 - slip)
    if rules.stop == "far":
        stop = sig.opening_range_low if long else sig.opening_range_high
    else:
        stop = (sig.opening_range_high + sig.opening_range_low) / 2
    risk = abs(entry - stop)
    if risk <= 0 or (long and stop >= entry) or (not long and stop <= entry):
        return None
    target = entry + rules.target_r * risk if long else entry - rules.target_r * risk
    qty = position_size(rules.capital_inr, entry, stop, rules.risk_pct)
    return (entry, stop, target, qty) if qty > 0 else None


def play_out(side: str, entry: float, stop: float, target: float, bars_after: list[Candle],
             rules: ORBRules) -> tuple[float, str, Candle | None]:
    """Walk the bars after the entry bar -> (exit price incl. slippage, outcome, exit bar).
    Stop wins a bar that touches both; a gap through the stop fills at the open."""
    long = side == "LONG"
    slip = rules.slippage_bps / 10_000
    exit_px, outcome, exit_bar = None, "flat", None
    for bar in bars_after:
        if not bar.complete or (bar.local_timestamp() + BAR).time() > rules.flat_by:
            break
        exit_bar = bar
        hit_stop = bar.low <= stop if long else bar.high >= stop
        hit_target = bar.high >= target if long else bar.low <= target
        if hit_stop:
            exit_px = min(stop, bar.open) if long else max(stop, bar.open)
            outcome = "stop"
            break
        if hit_target:
            exit_px, outcome = target, "target"
            break
    if exit_px is None:
        if exit_bar is None:
            return entry, "flat", None
        exit_px = exit_bar.close
    if outcome != "target":
        exit_px = exit_px * (1 - slip if long else 1 + slip)
    return exit_px, outcome, exit_bar


def settle(symbol: str, day: str, side: str, entry_time: str, entry: float, stop: float, target: float,
           range_high: float, range_low: float, qty: int, exit_px: float, outcome: str, exit_time: str,
           charges: IntradayCharges = ZERODHA_INTRADAY) -> Trade:
    long = side == "LONG"
    gross = ((exit_px - entry) if long else (entry - exit_px)) * qty
    buy_value, sell_value = (entry * qty, exit_px * qty) if long else (exit_px * qty, entry * qty)
    costs = charges.round_trip(buy_value, sell_value)
    risk_inr = abs(entry - stop) * qty
    return Trade(symbol, day, side, entry_time, round(entry, 2), round(stop, 2), round(target, 2),
                 range_high, range_low, exit_time, round(exit_px, 2), outcome, qty, round(gross, 2), costs,
                 round(gross - costs, 2), round(gross / risk_inr, 3), round((gross - costs) / risk_inr, 3))


def simulate_day(symbol: str, day_bars: list[Candle], rules: ORBRules = ORBRules(),
                 charges: IntradayCharges = ZERODHA_INTRADAY, ctx: DayContext | None = None) -> Trade | None:
    bars = sorted((c for c in day_bars if c.complete), key=lambda c: c.local_timestamp())
    found = first_signal(symbol, bars, rules, ctx)
    if not found:
        return None
    sig, i = found
    planned = plan_trade(sig, rules)
    if not planned:
        return None
    entry, stop, target, qty = planned
    exit_px, outcome, exit_bar = play_out(sig.side, entry, stop, target, bars[i + 1:], rules)
    exit_bar = exit_bar or bars[i]
    t = sig.timestamp
    return settle(symbol, t.date().isoformat(), sig.side, (t + BAR).strftime("%H:%M"), entry, stop, target,
                  sig.opening_range_high, sig.opening_range_low, qty, exit_px, outcome,
                  (exit_bar.local_timestamp() + BAR).strftime("%H:%M"), charges)


def summarize(trades: list[Trade]) -> dict:
    n = len(trades)
    if not n:
        return {"trades": 0}
    wins = [t for t in trades if t.net_inr > 0]
    gross_win = sum(t.net_inr for t in wins)
    gross_loss = -sum(t.net_inr for t in trades if t.net_inr <= 0)
    equity, peak, max_dd = 0.0, 0.0, 0.0
    for t in sorted(trades, key=lambda t: (t.day, t.entry_time)):
        equity += t.net_inr
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    return {
        "trades": n,
        "win_rate": round(100 * len(wins) / n, 1),
        "targets": sum(t.outcome == "target" for t in trades),
        "stops": sum(t.outcome == "stop" for t in trades),
        "flats": sum(t.outcome == "flat" for t in trades),
        "avg_r_gross": round(sum(t.r_gross for t in trades) / n, 3),
        "avg_r_net": round(sum(t.r_net for t in trades) / n, 3),
        "net_inr": round(sum(t.net_inr for t in trades), 2),
        "costs_inr": round(sum(t.costs_inr for t in trades), 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
        "max_drawdown_inr": round(max_dd, 2),
    }


def portfolio(trades: list[Trade], max_trades_per_day: int = 5) -> list[Trade]:
    """What a capped account would actually have taken: the earliest signals each day."""
    by_day: dict[str, list[Trade]] = {}
    for t in trades:
        by_day.setdefault(t.day, []).append(t)
    taken: list[Trade] = []
    for day in sorted(by_day):
        taken.extend(sorted(by_day[day], key=lambda t: (t.entry_time, t.symbol))[:max_trades_per_day])
    return taken
