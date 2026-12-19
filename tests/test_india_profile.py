"""Stock profiles and groups. Offline, synthetic daily bars."""
import math
import os
import sys
import unittest
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india.candles import Candle  # noqa: E402
from india.market_calendar import IST  # noqa: E402
from india import profile as P  # noqa: E402

START = datetime(2020, 1, 1, 9, 15, tzinfo=IST)


def bars_from(closes, volumes=None):
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append(Candle(START + timedelta(days=i), o, max(o, c) * 1.002, min(o, c) * 0.998, c,
                          (volumes or [1000] * len(closes))[i], True))
    return out


def trending(n=600):
    px, out = 100.0, []
    for i in range(n):          # persistent drift that switches every 40 days: moves continue
        px *= 1 + (0.006 if (i // 40) % 2 == 0 else -0.004) + 0.002 * math.sin(i * 1.7)
        out.append(px)
    return out


def reverting(n=600):
    return [100 * (1 + 0.03 * (1 if i % 2 else -1) + 0.0001 * i) for i in range(n)]   # zig-zag


class Character(unittest.TestCase):
    def test_variance_ratio_tells_trenders_from_reverters(self):
        self.assertEqual(P.character(bars_from(trending()))["style"], "trending")
        self.assertEqual(P.character(bars_from(reverting()))["style"], "reverting")
        self.assertIsNone(P.character(bars_from(trending(100))))

    def test_beta_against_the_index(self):
        idx = bars_from(reverting())
        double = bars_from([100 * (1 + 2 * (c / 100 - 1)) for c in reverting()])
        self.assertAlmostEqual(P.character(double, idx)["beta"], 2.0, delta=0.15)


class Shocks(unittest.TestCase):
    def test_shock_needs_a_big_move_on_heavy_volume(self):
        closes = [100.0 + 0.1 * math.sin(i) for i in range(60)]
        vols = [1000] * 60
        closes[30:] = [c * 1.06 for c in closes[30:]]          # +6% on day 30, and it holds
        vols[30] = 5000
        sh = P.shocks(bars_from(closes, vols))
        self.assertEqual(sh["count"], 1)
        self.assertEqual(sh["events"][0]["day"], (START + timedelta(days=30)).date().isoformat())
        quiet = list(vols)
        quiet[30] = 1000                                       # same move, normal volume: not a shock
        self.assertEqual(P.shocks(bars_from(closes, quiet))["count"], 0)


class Groups(unittest.TestCase):
    def test_groups_follow_character_and_carry_the_group_rule(self):
        hist = {"T": bars_from(trending()), "R": bars_from(reverting())}
        g = P.build_groups(hist, None, date(2020, 1, 1), date(2021, 8, 20))
        self.assertEqual(g["groups"], {"trending": ["T"], "reverting": ["R"]})
        self.assertEqual(g["stocks"]["T"]["family"], "breakout_up")
        self.assertEqual(g["stocks"]["R"]["family"], "trend")       # NIFTY 500 evidence: no reversion rule
        self.assertIn("hold_ret_pct", g["stocks"]["R"])

    def test_signal_now_reports_a_fresh_event_only_on_the_last_bar(self):
        closes = [100.0] * 250 + [101.0 + i for i in range(5)]          # breaks out above the 200-day band
        s = P.signal_now(bars_from(closes), "trend", {"n": 200, "band": 0.02})
        self.assertTrue(s["in"])
        self.assertIsNone(s["event"])                                   # bought earlier, nothing new today
        fresh = P.signal_now(bars_from(closes[:-2]), "trend", {"n": 200, "band": 0.02})   # 103: first close 2% above
        self.assertEqual(fresh["event"], "buy")

    def test_fit_groups_compares_picks_with_holding_on_unseen_years(self):
        hist = {"T": bars_from(trending(900)), "R": bars_from(reverting(900))}
        g = P.fit_groups(hist, (date(2020, 1, 1), date(2021, 6, 30)), (date(2021, 7, 1), date(2022, 6, 18)), min_bars=400)
        self.assertEqual(g["n"], 2)
        self.assertIn(g["one_family"]["family"], [f for f, _ in P.FAMILIES])
        self.assertEqual(set(g["stocks"]), {"T", "R"})


if __name__ == "__main__":
    unittest.main()
