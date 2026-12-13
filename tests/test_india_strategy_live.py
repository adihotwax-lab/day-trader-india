"""The strategy lab's winner running as a live paper book. Offline."""
import os
import sys
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india.candles import Candle  # noqa: E402
from india.market_calendar import IST  # noqa: E402
from india import lab as L  # noqa: E402
from india import swing as S  # noqa: E402


def daily(closes, opens=None):
    start = datetime(2025, 1, 1, 9, 15, tzinfo=IST)
    return [Candle(start + timedelta(days=i), (opens or closes)[i], c * 1.01, c * 0.99, c, 1000, True)
            for i, c in enumerate(closes)]


def fam(name, params, train_pnl, test_pnl, trades=4):
    row = lambda pnl: {"pnl": pnl, "ret_pct": pnl / 1000, "trades": trades, "max_dd_pct": 5.0}
    return {"strategy": name, "params": params, "rule": L.describe(name, params) if name != "hold" else "hold",
            "train": row(train_pnl), "test": row(test_pnl)}


LAB = {"train": ["2021-01-01", "2023-12-31"], "test": ["2024-01-01", "2025-12-31"],
       "hold": {"test": {"pnl": 9000}, "per_symbol": {"AAA": {}, "BBB": {}}},
       "families": [fam("breakout", {"entry": 20, "exit": 10}, 15000, 30000, trades=0),
                    fam("trend", {"n": 50}, 8000, 12000),
                    fam("dip", {"th": 5}, -2000, 20000),
                    fam("cross", {"f": 20, "s": 50}, 3000, 5000)]}


class Pick(unittest.TestCase):
    def test_best_out_of_sample_that_also_made_money_in_train(self):
        p = S.pick_strategy(LAB)
        # breakout has no test trades, dip lost money in train: trend wins
        self.assertEqual((p["strategy"], p["params"]), ("trend", {"n": 50}))
        self.assertTrue(p["beats_hold"])
        self.assertEqual(p["symbols"], ["AAA", "BBB"])

    def test_nothing_qualifies(self):
        lab = dict(LAB, families=[fam("trend", {"n": 50}, -1, 5)])
        self.assertIsNone(S.pick_strategy(lab))


class LiveBook(unittest.TestCase):
    def test_decide_at_close_fill_at_next_open_then_exit(self):
        strat = S.pick_strategy(LAB)
        book = S.new_strategy_book(strat, ["AAA"], 100_000)
        self.assertEqual(book["slice"], 100_000)
        closes = [100.0] * 60 + [103.0]  # closes above its 50-day average
        book["sessions"].append("d1")
        self.assertEqual(S.strategy_decide(book, {"AAA": daily(closes)}, "d1"), [["AAA", "BUY"]])
        self.assertEqual(S.strategy_fill(book, {"AAA": 104.0}, "d1"), [])  # never on the deciding day
        log = S.strategy_fill(book, {"AAA": 104.0}, "d2")
        self.assertTrue(log[0].startswith("BUY  AAA"))
        pos = book["open"][0]
        self.assertAlmostEqual(pos["entry"], round(104 * (1 + L.SLIP), 2))
        self.assertIsNone(book["pending"])
        # close drops under the average: sell at the following open, delivery charges paid
        closes2 = closes + [104.0, 95.0]
        self.assertEqual(S.strategy_decide(book, {"AAA": daily(closes2)}, "d3"), [["AAA", "SELL"]])
        S.strategy_fill(book, {"AAA": 96.0}, "d4")
        self.assertEqual(book["open"], [])
        t = book["closed"][0]
        self.assertGreater(t["costs"], 0)
        self.assertLess(t["net"], 0)
        self.assertAlmostEqual(book["cash"], 100_000 + t["net"], places=0)

    def test_missing_open_waits_for_next_session(self):
        book = S.new_strategy_book(S.pick_strategy(LAB), ["AAA", "BBB"], 100_000)
        book["pending"] = {"decided": "d1", "orders": [["AAA", "BUY"], ["BBB", "BUY"]]}
        S.strategy_fill(book, {"AAA": 50.0}, "d2")
        self.assertEqual([p["symbol"] for p in book["open"]], ["AAA"])
        self.assertEqual(book["pending"]["orders"], [["BBB", "BUY"]])
        self.assertLessEqual(book["open"][0]["qty"] * 50.0, 50_000)  # one equal slice

    def test_trail_tracks_peak_and_matches_lab_rule(self):
        lab = dict(LAB, families=[fam("trail", {"pct": 10}, 1, 1)])
        book = S.new_strategy_book(S.pick_strategy(lab), ["AAA"], 100_000)
        closes = [100.0] * 60
        self.assertEqual(S.strategy_decide(book, {"AAA": daily(closes)}, "d1"), [["AAA", "BUY"]])  # never held: buy
        S.strategy_fill(book, {"AAA": 100.0}, "d2")
        S.strategy_decide(book, {"AAA": daily(closes + [120.0])}, "d2")
        self.assertEqual(book["open"][0]["peak"], 120.0)
        self.assertEqual(S.strategy_decide(book, {"AAA": daily(closes + [120.0, 107.0])}, "d3"), [["AAA", "SELL"]])

    def test_rotation_rebalances_every_n_sessions(self):
        lab = dict(LAB, families=[fam("rotation", {"k": 1, "lb": 63, "every": 21}, 1, 1)])
        book = S.new_strategy_book(S.pick_strategy(lab), ["AAA", "BBB"], 100_000)
        up = [100 + i * 0.5 for i in range(260)]
        flat = [100.0] * 260
        book["sessions"] = ["d1"]
        self.assertEqual(S.strategy_decide(book, {"AAA": daily(up), "BBB": daily(flat)}, "d1"), [["AAA", "BUY"]])
        book["pending"] = None
        book["sessions"].append("d2")
        self.assertEqual(S.strategy_decide(book, {"AAA": daily(up), "BBB": daily(flat)}, "d2"), [])


    def test_seed_starts_in_the_strategys_current_positions(self):
        lab = dict(LAB, families=[fam("breakout", {"entry": 20, "exit": 10}, 1, 1)])
        book = S.new_strategy_book(S.pick_strategy(lab), ["AAA", "BBB"], 100_000)
        broke_out = [100.0] * 40 + [110.0] * 5        # broke above its 20-day high, not yet below the 10-day low
        broke_down = [100.0] * 30 + [110.0] * 5 + [90.0] * 10  # bought, then sold
        self.assertEqual(S.strategy_seed(book, {"AAA": daily(broke_out), "BBB": daily(broke_down)}, "d1"),
                         [["AAA", "BUY"]])
        self.assertEqual(book["pending"], {"decided": "d1", "orders": [["AAA", "BUY"]]})


if __name__ == "__main__":
    unittest.main()
