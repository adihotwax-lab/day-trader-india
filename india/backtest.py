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


def first_signal(symbol: str, day_bars: list[Candle], rules: ORBRules) -> tuple[Signal, int] | None:
    """The first breakout bar of the day, or None. Only completed bars are considered."""
    bars = [c for c in day_bars if c.complete]
    for i in range(len(bars)):
        t = bars[i].local_timestamp()
        if (t + BAR).time() > rules.no_entries_after:
            return None
        sig = opening_range_breakout(symbol, bars[: i + 1])
        if sig is not None:
            if sig.side == "SHORT" and not rules.allow_short:
                return None
            return sig, i
    return None


def simulate_day(symbol: str, day_bars: list[Candle], rules: ORBRules = ORBRules(),
                 charges: IntradayCharges = ZERODHA_INTRADAY) -> Trade | None:
    bars = sorted((c for c in day_bars if c.complete), key=lambda c: c.local_timestamp())
    found = first_signal(symbol, bars, rules)
    if not found:
        return None
    sig, i = found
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
    if qty <= 0:
        return None

    exit_px, outcome, exit_bar = None, "flat", bars[i]
    for bar in bars[i + 1:]:
        end = (bar.local_timestamp() + BAR).time()
        if end > rules.flat_by:
            break
        exit_bar = bar
        hit_stop = bar.low <= stop if long else bar.high >= stop
        hit_target = bar.high >= target if long else bar.low <= target
        if hit_stop:
            # a gap through the stop fills at the bar's open, not the stop
            exit_px = min(stop, bar.open) if long else max(stop, bar.open)
            outcome = "stop"
            break
        if hit_target:
            exit_px, outcome = target, "target"
            break
    if exit_px is None:
        exit_px = exit_bar.close
    exit_px = exit_px * (1 - slip if long else 1 + slip) if outcome != "target" else exit_px

    per_share = (exit_px - entry) if long else (entry - exit_px)
    gross = per_share * qty
    buy_value, sell_value = (entry * qty, exit_px * qty) if long else (exit_px * qty, entry * qty)
    costs = charges.round_trip(buy_value, sell_value)
    risk_inr = risk * qty
    t = sig.timestamp
    return Trade(symbol, t.date().isoformat(), sig.side, (t + BAR).strftime("%H:%M"), round(entry, 2),
                 round(stop, 2), round(target, 2), sig.opening_range_high, sig.opening_range_low,
                 (exit_bar.local_timestamp() + BAR).strftime("%H:%M"), round(exit_px, 2), outcome, qty,
                 round(gross, 2), costs, round(gross - costs, 2), round(gross / risk_inr, 3),
                 round((gross - costs) / risk_inr, 3))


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
