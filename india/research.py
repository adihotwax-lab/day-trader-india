"""History loading and walk-forward selection for the ORB rule.

Walk-forward: every rule variant is scored on the older sessions only (train);
the best one by average net R (with enough trades) is then scored on the newer
sessions it never saw (test). Only the test number says anything about the future.
"""
from __future__ import annotations
from dataclasses import replace
from datetime import date
from itertools import combinations

from .backtest import FILTERS, DayContext, ORBRules, Trade, simulate_day, summarize
from .feeds import group_by_day

INDEX = "NIFTY 50"


class History:
    def __init__(self, intraday: dict, daily: dict, index_bars: list):
        self.days = {s: group_by_day(b) for s, b in intraday.items()}
        self.index_days = group_by_day(index_bars or [])
        self.daily = {s: sorted((c.local_timestamp().date(), c.close) for c in b if c.complete)
                      for s, b in daily.items()}
        self.daily_ohlc = {s: sorted((c.local_timestamp().date(), c.open, c.high, c.low, c.close, c.volume or 0)
                                     for c in b if c.complete)
                           for s, b in daily.items()}
        self.sessions = sorted({d for by_day in self.days.values() for d in by_day})

    def ctx(self, sym: str, day: date) -> DayContext:
        closes = [c for d, c in self.daily.get(sym, []) if d < day]
        return DayContext(self.index_days.get(day, []), closes)

    def run(self, rules: ORBRules, sessions=None) -> list[Trade]:
        wanted = set(sessions) if sessions is not None else None
        out = []
        for sym, by_day in self.days.items():
            for day, bars in by_day.items():
                if wanted is not None and day not in wanted:
                    continue
                t = simulate_day(sym, bars, rules, ctx=self.ctx(sym, day))
                if t:
                    out.append(t)
        return sorted(out, key=lambda t: (t.day, t.entry_time, t.symbol))


def load_history(feed, fetch_all, symbols, days: int) -> tuple[History, dict]:
    intraday, failed = fetch_all(feed, symbols, "5m", days)
    daily, failed_d = fetch_all(feed, symbols, "1d", days + 60)
    index, failed_i = fetch_all(feed, [INDEX], "5m", days)
    failed.update(failed_d)
    failed.update(failed_i)
    return History(intraday, daily, index.get(INDEX, [])), failed


def variants(base: ORBRules):
    names = sorted(FILTERS)
    for k in range(len(names) + 1):
        for combo in combinations(names, k):
            for stop in ("mid", "far"):
                for target_r in (1.0, 1.5, 2.0):
                    for cutoff in (base.no_entries_after, base.no_entries_after.replace(hour=10, minute=0)):
                        yield replace(base, filters=combo, stop=stop, target_r=target_r, no_entries_after=cutoff)


def label(r: ORBRules) -> str:
    return "%s | stop %s | %.1fR | entries to %s" % ("+".join(r.filters) or "no filter", r.stop, r.target_r,
                                                      r.no_entries_after.strftime("%H:%M"))


def walk_forward(hist: History, base: ORBRules, train_frac: float = 2 / 3, min_trades: int = 30) -> dict:
    cut = int(len(hist.sessions) * train_frac)
    train, test = hist.sessions[:cut], hist.sessions[cut:]
    scored = []
    for r in variants(base):
        s = summarize(hist.run(r, train))
        if s.get("trades", 0) >= min_trades:
            scored.append((s["avg_r_net"], r, s))
    scored.sort(key=lambda x: -x[0])
    top = []
    for _, r, s in scored[:5]:
        top.append({"rule": label(r), "rules": r, "train": s, "test": summarize(hist.run(r, test))})
    baseline = {"rule": label(base), "rules": base, "train": summarize(hist.run(base, train)),
                "test": summarize(hist.run(base, test))}
    return {"train": [train[0].isoformat(), train[-1].isoformat(), len(train)],
            "test": [test[0].isoformat(), test[-1].isoformat(), len(test)],
            "variants_tried": sum(1 for _ in variants(base)), "qualified": len(scored),
            "baseline": baseline, "top": top}
