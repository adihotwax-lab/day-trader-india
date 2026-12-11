"""Offline tests for the trader-india pipeline: costs, feed parsing, the ORB replay, the CLI guard."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india.backtest import ORBRules, simulate_day, summarize  # noqa: E402
from india.candles import Candle  # noqa: E402
from india.costs import ZERODHA_INTRADAY  # noqa: E402
from india.feeds import parse_yahoo_chart, yahoo_symbol  # noqa: E402
from india.market_calendar import IST  # noqa: E402
from india.universe import NIFTY50, load_symbols  # noqa: E402


def day(bars):
    """bars: list of (HH:MM, o, h, l, c) on 2026-12-11."""
    out = []
    for hm, o, h, l, c in bars:
        hh, mm = map(int, hm.split(":"))
        out.append(Candle(datetime(2026, 12, 11, hh, mm, tzinfo=IST), o, h, l, c, 1000))
    return out


OPENING = [("09:15", 100, 101, 99, 100), ("09:20", 100, 101.5, 99.5, 101), ("09:25", 101, 102, 99, 100)]


class Costs(unittest.TestCase):
    def test_round_trip_on_one_lakh_each_side(self):
        # brokerage 40, exchange 5.94, SEBI 0.20, GST 8.31, STT 25, stamp 3
        self.assertAlmostEqual(ZERODHA_INTRADAY.round_trip(100_000, 100_000), 82.45, places=2)

    def test_small_trade_pays_percentage_brokerage(self):
        self.assertLess(ZERODHA_INTRADAY.round_trip(10_000, 10_000), 82.45 / 5)


class Feed(unittest.TestCase):
    def test_parse_yahoo_marks_forming_bar_and_drops_nulls(self):
        t0 = int(datetime(2026, 12, 11, 9, 15, tzinfo=IST).timestamp())
        res = {"timestamp": [t0, t0 + 300, t0 + 600],
               "indicators": {"quote": [{"open": [100, None, 102], "high": [101, 1, 103],
                                         "low": [99, 1, 101], "close": [100.5, 1, 102.5],
                                         "volume": [10, 0, 5]}]}}
        now = datetime(2026, 12, 11, 9, 27, tzinfo=IST).astimezone(timezone.utc)
        bars = parse_yahoo_chart(res, "5m", now)
        self.assertEqual(len(bars), 2)
        self.assertTrue(bars[0].complete)
        self.assertFalse(bars[1].complete)  # 09:25 bar ends 09:30, still forming at 09:27
        self.assertEqual(bars[0].local_timestamp().strftime("%H:%M"), "09:15")

    def test_symbols(self):
        self.assertEqual(yahoo_symbol("M&M"), "M&M.NS")
        self.assertEqual(yahoo_symbol("NIFTY 50"), "^NSEI")
        self.assertEqual(load_symbols("reliance.ns, tcs,TCS"), ["RELIANCE", "TCS"])
        self.assertEqual(len(load_symbols()), 50)
        self.assertEqual(len(set(NIFTY50)), 50)


class Replay(unittest.TestCase):
    def test_long_breakout_hits_target(self):
        bars = day(OPENING + [("09:30", 101, 102.6, 100.8, 102.5), ("09:35", 102.5, 104.5, 102.4, 104)])
        t = simulate_day("TEST", bars, ORBRules(slippage_bps=0))
        self.assertEqual((t.side, t.entry_time, t.outcome), ("LONG", "09:35", "target"))
        self.assertEqual(t.stop, 100.5)        # range midpoint
        self.assertEqual(t.target, 104.5)      # 1R above 102.5
        self.assertAlmostEqual(t.r_gross, 1.0, places=3)
        self.assertLess(t.r_net, t.r_gross)    # charges always cost something

    def test_stop_assumed_when_one_bar_touches_both(self):
        bars = day(OPENING + [("09:30", 101, 102.6, 100.8, 102.5), ("09:35", 102.5, 105, 100, 103)])
        self.assertEqual(simulate_day("TEST", bars, ORBRules(slippage_bps=0)).outcome, "stop")

    def test_flat_by_and_no_entries_after(self):
        bars = day(OPENING + [("09:30", 101, 102.6, 100.8, 102.5), ("15:10", 102.5, 103, 102, 102.8),
                              ("15:15", 102.8, 110, 102.8, 109)])
        t = simulate_day("TEST", bars, ORBRules(slippage_bps=0))
        self.assertEqual((t.outcome, t.exit_time, t.exit), ("flat", "15:15", 102.8))
        late = day(OPENING + [("09:30", 100, 101, 99.5, 100), ("14:30", 101, 103, 101, 102.9)])
        self.assertIsNone(simulate_day("TEST", late, ORBRules()))

    def test_short_side_and_long_only(self):
        bars = day(OPENING + [("09:30", 99.5, 99.6, 98, 98.5), ("09:35", 98.5, 98.6, 96, 96.5)])
        self.assertEqual(simulate_day("TEST", bars, ORBRules(slippage_bps=0)).outcome, "target")
        self.assertIsNone(simulate_day("TEST", bars, ORBRules(allow_short=False)))

    def test_summary(self):
        bars = day(OPENING + [("09:30", 101, 102.6, 100.8, 102.5), ("09:35", 102.5, 104.5, 102.4, 104)])
        s = summarize([simulate_day("TEST", bars, ORBRules(slippage_bps=0))])
        self.assertEqual((s["trades"], s["targets"], s["win_rate"]), (1, 1, 100.0))
        self.assertEqual(summarize([]), {"trades": 0})


class CliGuard(unittest.TestCase):
    def test_refuses_live_orders_config(self):
        sys.path.insert(0, os.path.join(ROOT, "trader-india"))
        import nse
        old = os.environ.get("LIVE_ORDERS_ENABLED")
        os.environ["LIVE_ORDERS_ENABLED"] = "true"
        try:
            with open(os.devnull, "w") as null:
                err, sys.stderr = sys.stderr, null
                try:
                    self.assertEqual(nse.main(["orb", "--symbols", "RELIANCE", "--no-write"]), 1)
                finally:
                    sys.stderr = err
        finally:
            if old is None:
                os.environ.pop("LIVE_ORDERS_ENABLED")
            else:
                os.environ["LIVE_ORDERS_ENABLED"] = old


if __name__ == "__main__":
    unittest.main()
