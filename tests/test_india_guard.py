"""Strategy lab, trend guard and breakout book. Offline, synthetic bars."""
import os
import sys
import unittest
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india.candles import Candle  # noqa: E402
from india.market_calendar import IST  # noqa: E402
from india import guard as G  # noqa: E402
from india import lab as L  # noqa: E402


def daily(closes, start=datetime(2025, 1, 1, 9, 15, tzinfo=IST), opens=None):
    out = []
    for i, c in enumerate(closes):
        o = (opens or closes)[i]
        out.append(Candle(start + timedelta(days=i), o, max(o, c) * 1.005, min(o, c) * 0.995, c, 1000, True))
    return out


def describe_ok(name, params):
    return bool(L.describe(name, params))


def day(bars, i):
    return bars[i].local_timestamp().date().isoformat()


class Lab(unittest.TestCase):
    def test_clean_drops_a_bad_opening_print(self):
        bars = daily([100, 100, 100], opens=[100, 118, 100])
        fixed = L.clean(bars)
        self.assertEqual(fixed[1].open, 100)
        self.assertLessEqual(fixed[1].high, 108.0)

    def test_clean_keeps_a_real_gap(self):
        bars = daily([100, 120], opens=[100, 119])
        self.assertEqual(L.clean(bars)[1].open, 119)

    def test_trend_rule_trades_next_open_and_pays_charges(self):
        closes = [100.0] * 210 + [100 + i for i in range(1, 31)] + [130 - 3 * i for i in range(1, 30)]
        opens = [closes[0]] + closes[:-1]
        bars = daily(closes, opens=opens)
        d0, d1 = bars[205].local_timestamp().date(), bars[-1].local_timestamp().date()
        r = L.evaluate("trend", {"X": bars}, d0, d1, 100_000, {"n": 200})
        self.assertEqual(r.trades, 1)
        buy = [m for m in r.marks if m[2] == "BUY"][0]
        self.assertEqual(buy[1], day(bars, 211))   # signal on bar 210's close, filled at 211's open
        self.assertGreater(r.costs, 0)

    def test_hold_matches_price_change_less_rounding(self):
        bars = daily([100.0] * 10 + [110.0])
        r = L.evaluate("hold", {"X": bars}, bars[0].local_timestamp().date(), bars[-1].local_timestamp().date(), 10_000, {})
        self.assertAlmostEqual(r.ret_pct, 10.0, delta=0.2)

    def test_yearly_and_rolling_shapes(self):
        closes = [100 + (i % 40) for i in range(800)]
        bars = daily(closes, start=datetime(2023, 1, 1, 9, 15, tzinfo=IST))
        years = [(date(2024, 1, 1), date(2024, 12, 31)), (date(2025, 1, 1), date(2025, 3, 10))]
        rows = L.yearly({"X": bars}, years, candidates=[("hold", {}), ("cross", {"f": 50, "s": 200})])
        self.assertEqual([r["strategy"] for r in rows], ["hold", "cross"])
        self.assertEqual(set(rows[0]["years"]), {"2024", "2025"})
        picks = L.rolling_pick({"X": bars}, date(2023, 9, 1), years)
        self.assertEqual([p["year"] for p in picks], [2024, 2025])


    def test_every_daily_family_runs(self):
        import math
        closes = [100 + 10 * math.sin(i / 15) + i * 0.05 for i in range(400)]
        bars = daily(closes, opens=[closes[0]] + closes[:-1])
        d0, d1 = bars[260].local_timestamp().date(), bars[-1].local_timestamp().date()
        for name, (_, grid) in L.RULES.items():
            for params in grid:
                r = L.evaluate(name, {"X": bars, "Y": bars}, d0, d1, 100_000, params)
                self.assertGreater(r.ret_pct, -100, (name, params))
                self.assertTrue(describe_ok(name, params))
        for params in L.ROTATION_GRID:
            self.assertGreater(L.evaluate("rotation", {"X": bars, "Y": bars}, d0, d1, 100_000, params).ret_pct, -100)


class Guard(unittest.TestCase):
    HOLD = [{"symbol": "X", "kind": "stock", "qty": 10, "avg": 50.0},
            {"symbol": "B", "kind": "debt", "qty": 5, "avg": 50.0}]

    def test_state_needs_history(self):
        self.assertIsNone(G.trend_state(daily([100.0] * 150)))

    def test_death_cross_sells_at_next_open_and_shadow_books_differ(self):
        closes = [100.0 + i * 0.2 for i in range(230)] + [146 - 2 * i for i in range(1, 40)]
        bars = daily(closes)
        book = G.new_book(self.HOLD, day(bars, 0))
        debt = daily([50.0] * len(bars))
        crossed = None
        for i in range(230, len(bars)):
            hist = {"X": bars[:i + 1], "B": debt[:i + 1]}
            log, evs = G.step(book, self.HOLD, hist, day(bars, i), final=True)
            if any(k == "death_cross" for k, _ in evs):
                crossed = i
                self.assertTrue(any("GUARD decides SELL X" in x for x in log))
                break
        self.assertIsNotNone(crossed, "no death cross in the synthetic fall")
        i = crossed + 1
        log, _ = G.step(book, self.HOLD, {"X": bars[:i + 1], "B": debt[:i + 1]}, day(bars, i), final=False)
        self.assertTrue(any(x.startswith("GUARD SELL X 10") for x in log))
        self.assertEqual(book["guard"]["qty"]["X"], 0)
        self.assertEqual(book["guard"]["qty"]["B"], 5)          # debt never guarded
        self.assertGreater(book["guard"]["cash"], 0)
        m = G.mark(book, {"X": bars[-1].close, "B": 50.0})
        self.assertGreater(m["guard_minus_hold"], 0)             # it stepped aside before the rest of the fall

    def test_no_decisions_before_the_close(self):
        closes = [100.0 + i * 0.2 for i in range(230)] + [146 - 2 * i for i in range(1, 40)]
        bars = daily(closes)
        book = G.new_book(self.HOLD, day(bars, 0))
        log, evs = G.step(book, self.HOLD, {"X": bars}, day(bars, len(bars) - 1), final=False)
        self.assertEqual((log, evs, book["guard"]["pending"]), ([], [], []))

    def test_breakout_book_buys_in_uptrend_only(self):
        closes = [100.0 + i * 0.3 for i in range(260)] + [190.0]
        bars = daily(closes)
        book = G.new_book(self.HOLD, day(bars, 0))
        log, evs = G.step(book, self.HOLD, {"X": bars}, day(bars, len(bars) - 1), final=True)
        self.assertTrue(any(x.startswith("BREAKOUT decides BUY X") for x in log))
        self.assertIn("breakout55", [k for k, _ in evs])
        down = daily([200.0 - i * 0.3 for i in range(260)] + [250.0])
        book = G.new_book(self.HOLD, day(down, 0))
        log, _ = G.step(book, self.HOLD, {"X": down}, day(down, len(down) - 1), final=True)
        self.assertFalse(any("BREAKOUT decides BUY" in x for x in log))

    def test_mark_before_any_session_is_zero(self):
        book = G.new_book(self.HOLD, "2026-12-14")
        m = G.mark(book, {"X": 120.0, "B": 50.0})
        self.assertEqual((m["hold_pnl"], m["guard_pnl"]), (0, 0))


if __name__ == "__main__":
    unittest.main()


class HoldingsReport(unittest.TestCase):
    def test_builds_with_finding_and_charts(self):
        from india import holdings_report as HR
        start = datetime(2023, 1, 1, 9, 15, tzinfo=IST)
        up = daily([100 + i * 0.2 for i in range(900)], start=start)
        down = daily([300 - i * 0.2 for i in range(900)], start=start)
        hist = {"UP": up, "DN": down}
        holdings = [{"symbol": "UP", "kind": "stock", "qty": 5, "avg": 90.0},
                    {"symbol": "DN", "kind": "stock", "qty": 5, "avg": 250.0}]
        last = up[-1].local_timestamp().date()
        years = [(date(2024, 1, 1), date(2024, 12, 31)), (date(2025, 1, 1), last)]
        doc = {"symbols": ["DN", "UP"], "from": "2024-01-01", "to": last.isoformat(), "feed": "test",
               "years": [2024, 2025], "holdings": L.yearly(hist, years), "nifty50": L.yearly(hist, years),
               "rolling": L.rolling_pick(hist, date(2023, 11, 1), years[1:])}
        page = HR.build(doc, hist, holdings, datetime(2025, 6, 10, 16, 0, tzinfo=IST))
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn("<h1>", page)
        self.assertEqual(page.count("<svg"), 2)
        self.assertIn("guard steps aside", page)
