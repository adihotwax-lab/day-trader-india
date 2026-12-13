"""Strategy lab for a long-term portfolio: daily-bar strategies, walk-forward scored.

Every strategy decides at a day's close with only what was known then and trades at
the next day's open (plus slippage), long only, delivery charges, no leverage.
Capital is split equally across the symbols (one slice each), except rotation, which
moves the whole book between the strongest few. Settings are chosen on the older
part of the history (train) and judged on the newer part it never saw (test).
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date

from .costs import ZERODHA_DELIVERY

SLIP = 5 / 10_000


def sma(xs, n, i):
    return sum(xs[i - n + 1: i + 1]) / n if i + 1 >= n else None


def rsi_at(closes, n, i):
    if i < n:
        return None
    gains = losses = 0.0
    for k in range(i - n + 1, i + 1):
        d = closes[k] - closes[k - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    return 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)


def clean(bars: list) -> list:
    """Drop bad prints: an open (or wick) far from both the previous and the same day's close.

    Thinly traded ETFs sometimes print an opening trade 15-20% away that nobody could act on."""
    from dataclasses import replace
    out = []
    for i, x in enumerate(bars):
        if i:
            pc = out[-1].close
            if abs(x.close / pc - 1) < 0.08:
                lo, hi = min(pc, x.close) * 0.92, max(pc, x.close) * 1.08
                o = x.open if lo <= x.open <= hi else x.close
                x = replace(x, open=o, high=min(x.high, hi) if x.high > hi else x.high,
                            low=max(x.low, lo) if x.low < lo else x.low)
                x = replace(x, high=max(x.high, x.open, x.close), low=min(x.low, x.open, x.close))
        out.append(x)
    return out


# ---------------------------------------------------------------- rules
# Each rule: f(state, bars, i, p) -> "buy" | "sell" | None, decided at the close of bar i.

def r_trend(st, b, i, p):
    m = sma(st["c"], p["n"], i)
    if m is None:
        return None
    if not st["in"] and b[i].close > m * (1 + p.get("band", 0)):
        return "buy"
    if st["in"] and b[i].close < m * (1 - p.get("band", 0)):
        return "sell"
    return None


def r_cross(st, b, i, p):
    f, s = sma(st["c"], p["f"], i), sma(st["c"], p["s"], i)
    if f is None or s is None:
        return None
    if not st["in"] and f > s:
        return "buy"
    if st["in"] and f < s:
        return "sell"
    return None


def r_donchian(st, b, i, p):
    if i < p["entry"]:
        return None
    hi = max(x.high for x in b[i - p["entry"]: i])
    lo = min(x.low for x in b[i - p["exit"]: i])
    if not st["in"] and b[i].close > hi:
        return "buy"
    if st["in"] and b[i].close < lo:
        return "sell"
    return None


def r_breakout_up(st, b, i, p):
    """Donchian breakout, but only buy while the 50-day average is above the 200-day."""
    if not st["in"]:
        f, s = sma(st["c"], 50, i), sma(st["c"], 200, i)
        if f is None or s is None or f <= s:
            return None
    return r_donchian(st, b, i, p)


def r_dip(st, b, i, p):
    m200, m5 = sma(st["c"], 200, i), sma(st["c"], 5, i)
    r = rsi_at(st["c"], 2, i)
    if m200 is None or r is None:
        return None
    if not st["in"] and b[i].close > m200 and r < p["th"]:
        return "buy"
    if st["in"] and (b[i].close > m5 or b[i].close < m200 * 0.95):
        return "sell"
    return None


def r_trail(st, b, i, p):
    """Hold with a trailing stop; after a stop, re-enter on a close above the 50-day average."""
    m50 = sma(st["c"], 50, i)
    if st["in"]:
        st["peak"] = max(st.get("peak", 0), b[i].close)
        if b[i].close < st["peak"] * (1 - p["pct"] / 100):
            return "sell"
        return None
    if st.get("never_in", True) or (m50 and b[i].close > m50):
        return "buy"
    return None


RULES = {
    "trend": (r_trend, [{"n": 50}, {"n": 100}, {"n": 200}, {"n": 50, "band": 0.02}, {"n": 200, "band": 0.02}]),
    "cross": (r_cross, [{"f": 20, "s": 50}, {"f": 50, "s": 200}]),
    "breakout": (r_donchian, [{"entry": 20, "exit": 10}, {"entry": 55, "exit": 20}]),
    "breakout_up": (r_breakout_up, [{"entry": 20, "exit": 10}, {"entry": 55, "exit": 20}]),
    "dip": (r_dip, [{"th": 5}, {"th": 10}]),
    "trail": (r_trail, [{"pct": 10}, {"pct": 15}, {"pct": 20}]),
}

DESCRIBE = {
    "trend": "own it only while the close is above its {n}-day average{band}",
    "cross": "own it while the {f}-day average is above the {s}-day average",
    "breakout": "buy a close above the {entry}-day high, sell a close below the {exit}-day low",
    "breakout_up": "while the 50-day average is above the 200-day, buy a close above the {entry}-day high; sell a close below the {exit}-day low",
    "dip": "in an uptrend (above the 200-day average), buy when 2-day RSI drops under {th}; sell on a close above the 5-day average",
    "trail": "hold, sell after a {pct}% fall from the peak, buy back on a close above the 50-day average",
    "rotation": "every {every} sessions, hold the {k} strongest by {lb}-day return (only those above their 200-day average)",
    "hold": "buy at the start and hold",
}


def describe(name, p):
    p = dict(p)
    if name == "trend":
        p["band"] = " (2% band to avoid whipsaws)" if p.get("band") else ""
    return DESCRIBE[name].format(**p)


@dataclass
class Result:
    name: str
    params: dict
    start: str
    end: str
    pnl: float
    ret_pct: float
    max_dd_pct: float
    trades: int
    wins: int
    costs: float
    exposure_pct: float
    marks: list  # (symbol, date, "BUY"/"SELL", price)
    trade_pcts: list = None  # net % per closed trade, after charges

    def row(self):
        return {"strategy": self.name, "params": self.params, "rule": describe(self.name, self.params),
                "start": self.start, "end": self.end, "pnl": round(self.pnl, 2), "ret_pct": round(self.ret_pct, 2),
                "max_dd_pct": round(self.max_dd_pct, 2), "trades": self.trades, "wins": self.wins,
                "win_pct": round(100 * self.wins / self.trades, 1) if self.trades else None,
                "costs": round(self.costs, 2), "exposure_pct": round(self.exposure_pct, 1),
                "avg_trade_pct": round(sum(self.trade_pcts) / len(self.trade_pcts), 2) if self.trade_pcts else None}


def run_slices(name, hist: dict, d0: date, d1: date, capital: float, params: dict) -> Result:
    """Equal slice per symbol; trade signals from bar i at the open of bar i+1."""
    syms = [s for s, b in hist.items() if any(d0 <= x.local_timestamp().date() <= d1 for x in b)]
    slice_ = capital / max(1, len(syms))
    total_pnl = costs = 0.0
    trades = wins = 0
    exposure_days = all_days = 0
    marks, pcts = [], []
    daily_equity: dict = {}
    for s in syms:
        b = hist[s]
        c = [x.close for x in b]
        st = {"in": False, "c": c, "never_in": True}
        cash, qty, entry_v = slice_, 0, 0.0
        idx = [i for i, x in enumerate(b) if d0 <= x.local_timestamp().date() <= d1]
        if not idx:
            continue
        first, last = idx[0], idx[-1]
        for i in range(first, last + 1):
            day = b[i].local_timestamp().date()
            all_days += 1
            if qty:
                exposure_days += 1
            if name == "hold":
                sig = "buy" if not st["in"] and i == first else None
            else:
                sig = RULES[name][0](st, b, i, params)
            if sig and i + 1 <= last:
                px_open = b[i + 1].open
                if sig == "buy" and not st["in"]:
                    px = px_open * (1 + SLIP)
                    q = int(cash // px)
                    if q > 0:
                        qty, entry_v = q, q * px
                        cash -= entry_v
                        st.update({"in": True, "peak": px, "never_in": False})
                        marks.append((s, b[i + 1].local_timestamp().date().isoformat(), "BUY", round(px, 2)))
                elif sig == "sell" and st["in"]:
                    px = px_open * (1 - SLIP)
                    sell_v = qty * px
                    cost = ZERODHA_DELIVERY.round_trip(entry_v, sell_v)
                    cash += sell_v - cost
                    costs += cost
                    trades += 1
                    wins += (sell_v - entry_v - cost) > 0
                    pcts.append((sell_v - entry_v - cost) / entry_v * 100)
                    marks.append((s, b[i + 1].local_timestamp().date().isoformat(), "SELL", round(px, 2)))
                    qty = 0
                    st["in"] = False
                    st.pop("peak", None)
            daily_equity[day] = daily_equity.get(day, 0.0) + cash + qty * b[i].close
        # value what is still held at the window's last close (no sale charges assumed)
        end_value = cash + qty * b[last].close  # open positions at market; charges counted when sold
        total_pnl += end_value - slice_
    curve = [daily_equity[d] for d in sorted(daily_equity)]
    peak, dd = 0.0, 0.0
    for v in curve:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak if peak else 0)
    return Result(name, params, d0.isoformat(), d1.isoformat(), total_pnl, total_pnl / capital * 100, dd * 100,
                  trades, wins, costs, 100 * exposure_days / max(1, all_days), marks, pcts)


def run_rotation(hist: dict, d0: date, d1: date, capital: float, params: dict) -> Result:
    k, lb, every = params["k"], params["lb"], params["every"]
    dates = sorted({x.local_timestamp().date() for b in hist.values() for x in b if d0 <= x.local_timestamp().date() <= d1})
    pos = {s: {x.local_timestamp().date(): i for i, x in enumerate(b)} for s, b in hist.items()}
    cash, held = capital, {}  # sym -> (qty, entry_value)
    costs = 0.0
    trades = wins = 0
    marks, curve, pcts = [], [], []
    exposure = 0
    pending = None
    for n, d in enumerate(dates):
        # execute yesterday's decision at today's open
        if pending is not None:
            want = pending
            for s in list(held):
                if s not in want and d in pos[s]:
                    i = pos[s][d]
                    px = hist[s][i].open * (1 - SLIP)
                    q, ev = held.pop(s)
                    cost = ZERODHA_DELIVERY.round_trip(ev, q * px)
                    cash += q * px - cost
                    costs += cost
                    trades += 1
                    wins += (q * px - ev - cost) > 0
                    pcts.append((q * px - ev - cost) / ev * 100)
                    marks.append((s, d.isoformat(), "SELL", round(px, 2)))
            buys = [s for s in want if s not in held and d in pos[s]]
            if buys:
                per = cash / len(buys)
                for s in buys:
                    px = hist[s][pos[s][d]].open * (1 + SLIP)
                    q = int(per // px)
                    if q > 0:
                        held[s] = (q, q * px)
                        cash -= q * px
                        marks.append((s, d.isoformat(), "BUY", round(px, 2)))
            pending = None
        if n % every == 0:
            scores = []
            for s, b in hist.items():
                i = pos[s].get(d)
                if i is None or i < max(lb, 200):
                    continue
                c = [x.close for x in b]
                if c[i] > sma(c, 200, i):
                    scores.append((c[i] / c[i - lb] - 1, s))
            scores.sort(reverse=True)
            pending = [s for r, s in scores[:k] if r > 0]
        value = cash
        for s, (q, ev) in held.items():
            i = pos[s].get(d)
            if i is None:  # no bar today: carry the last known close
                i = max(j for dd, j in pos[s].items() if dd <= d)
            value += q * hist[s][i].close
        exposure += bool(held)
        curve.append(value)
    peak, dd = 0.0, 0.0
    for v in curve:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak if peak else 0)
    pnl = (curve[-1] if curve else capital) - capital
    return Result("rotation", params, d0.isoformat(), d1.isoformat(), pnl, pnl / capital * 100, dd * 100,
                  trades, wins, costs, 100 * exposure / max(1, len(curve)), marks, pcts)


ROTATION_GRID = [{"k": k, "lb": lb, "every": e} for k in (3, 5) for lb in (63, 126) for e in (21,)]


def evaluate(name, hist, d0, d1, capital, params):
    if name == "rotation":
        return run_rotation(hist, d0, d1, capital, params)
    return run_slices(name, hist, d0, d1, capital, params)


def walk_forward(hist: dict, train: tuple, test: tuple, capital: float = 100_000.0) -> dict:
    """Pick each family's best settings on train; report those settings on test."""
    families = dict(RULES)
    out = {"train": [train[0].isoformat(), train[1].isoformat()], "test": [test[0].isoformat(), test[1].isoformat()],
           "families": []}
    base_train = evaluate("hold", hist, *train, capital, {})
    base_test = evaluate("hold", hist, *test, capital, {})
    out["hold"] = {"train": base_train.row(), "test": base_test.row()}
    grids = {k: v[1] for k, v in families.items()}
    grids["rotation"] = ROTATION_GRID
    for name, grid in grids.items():
        scored = [(evaluate(name, hist, *train, capital, p), p) for p in grid]
        best_train, p = max(scored, key=lambda x: x[0].pnl - 0.5 * x[0].max_dd_pct * capital / 100)
        tested = evaluate(name, hist, *test, capital, p)
        out["families"].append({"strategy": name, "params": p, "rule": describe(name, p),
                                "train": best_train.row(), "test": tested.row(),
                                "all_train": [r.row() for r, _ in scored]})
    out["families"].sort(key=lambda f: -f["test"]["pnl"])
    return out


CANDIDATES = [("hold", {}), ("cross", {"f": 50, "s": 200}), ("trend", {"n": 200, "band": 0.02}),
              ("breakout", {"entry": 55, "exit": 20}), ("breakout_up", {"entry": 55, "exit": 20}),
              ("trail", {"pct": 20}), ("rotation", {"k": 5, "lb": 126, "every": 21}), ("dip", {"th": 5})]


def yearly(hist: dict, years: list, capital: float = 100_000.0, candidates=CANDIDATES) -> list[dict]:
    """Each candidate scored calendar year by calendar year (each year starts from fresh cash)."""
    out = []
    for name, p in candidates:
        rs = [evaluate(name, hist, a, b, capital, p) for a, b in years]
        pcts = [x for r in rs for x in (r.trade_pcts or [])]
        out.append({"strategy": name, "params": p, "rule": describe(name, p),
                    "years": {str(a.year): {"ret_pct": round(r.ret_pct, 2), "max_dd_pct": round(r.max_dd_pct, 2),
                                            "trades": r.trades} for (a, b), r in zip(years, rs)},
                    "total_pct": round(sum(r.ret_pct for r in rs), 2),
                    "worst_dd_pct": round(max(r.max_dd_pct for r in rs), 2),
                    "years_positive": sum(r.ret_pct > 0 for r in rs),
                    "trades": len(pcts), "avg_trade_pct": round(sum(pcts) / len(pcts), 2) if pcts else None,
                    "marks": [m for r in rs for m in r.marks]})
    return out


def rolling_pick(hist: dict, first: date, years: list, capital: float = 100_000.0) -> list[dict]:
    """Honest walk-forward: for each year, pick the variant with the best (return - half drawdown) on
    every earlier year, then score that pick on the year it never saw."""
    grids = {k: v[1] for k, v in RULES.items()}
    grids["rotation"] = ROTATION_GRID
    variants = [(n, p) for n, g in grids.items() for p in g]
    out = []
    for a, b in years:
        tr = (first, date(a.year - 1, 12, 31))
        best = max(variants, key=lambda v: (lambda r: r.ret_pct - 0.5 * r.max_dd_pct)(evaluate(v[0], hist, *tr, capital, v[1])))
        t = evaluate(best[0], hist, a, b, capital, best[1])
        h = evaluate("hold", hist, a, b, capital, {})
        out.append({"year": a.year, "picked": best[0], "params": best[1], "ret_pct": round(t.ret_pct, 2),
                    "max_dd_pct": round(t.max_dd_pct, 2), "hold_pct": round(h.ret_pct, 2), "hold_dd_pct": round(h.max_dd_pct, 2)})
    return out
