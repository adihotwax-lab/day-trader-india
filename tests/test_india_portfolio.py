"""Holdings alerts, the virtual swing book, delivery charges and the confidence gate. Offline."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india.candles import Candle  # noqa: E402
from india.costs import ZERODHA_DELIVERY  # noqa: E402
from india.market_calendar import IST  # noqa: E402
from india import portfolio as P  # noqa: E402
from india import swing as S  # noqa: E402

H = {"name": "Test Co", "symbol": "TEST", "kind": "stock", "qty": 10, "avg": 90.0}


def daily(closes, vols=None):
    start = datetime(2026, 1, 1, 9, 15, tzinfo=IST)
    out = []
    for i, c in enumerate(closes):
        v = (vols or [1000] * len(closes))[i]
        out.append(Candle(start + timedelta(days=i), c, c * 1.01, c * 0.99, c, v, True))
    return out


class Alerts(unittest.TestCase):
    def test_value_pnl_and_move(self):
        a = P.analyse(H, daily([100] * 60 + [104]))
        self.assertEqual((a["value"], a["pnl"], a["chg_pct"]), (1040, 140, 4.0))
        self.assertIn("move", [k for k, _ in a["alerts"]])
        self.assertIn("52w_high", [k for k, _ in a["alerts"]])

    def test_cross_above_50_day_average(self):
        closes = [100] * 50 + [95] * 10 + [101]
        keys = [k for k, _ in P.analyse(H, daily(closes))["alerts"]]
        self.assertIn("above50", keys)

    def test_alerts_sent_once_a_day(self):
        a = P.analyse(H, daily([100] * 60 + [104]))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sent.json")
            day = datetime(2026, 3, 2).date()
            first = P.new_alerts([a], P.summarize([a]), day, path)
            self.assertTrue(first)
            self.assertEqual(P.new_alerts([a], P.summarize([a]), day, path), [])
            self.assertTrue(P.new_alerts([a], P.summarize([a]), day + timedelta(days=1), path))


class Book(unittest.TestCase):
    def a(self, price, alerts=(), lo=None, hi=None):
        return {"symbol": "TEST", "name": "Test Co", "kind": "stock", "price": price,
                "alerts": [(k, k) for k in alerts], "day_open": price, "day_low": lo or price, "day_high": hi or price}

    def test_buy_then_target(self):
        rules = S.SwingRules(slippage_bps=0)
        book = S.new_book(rules)
        S.step(book, {"TEST": self.a(100, ["above50"])}, "2026-03-02", rules, True)
        self.assertEqual((len(book["open"]), book["open"][0]["qty"], book["open"][0]["target"]), (1, 200, 106.0))
        S.step(book, {"TEST": self.a(104, hi=107)}, "2026-03-03", rules, True)
        t = book["closed"][0]
        self.assertEqual((t["exit_reason"], t["exit"]), ("target", 106.0))
        self.assertAlmostEqual(t["net"], 1200 - t["costs"], places=2)

    def test_stop_wins_a_two_sided_day_and_time_exit(self):
        rules = S.SwingRules(slippage_bps=0)
        book = S.new_book(rules)
        S.step(book, {"TEST": self.a(100, ["rsi_low"])}, "2026-03-02", rules, True)
        S.step(book, {"TEST": self.a(100, lo=95, hi=107)}, "2026-03-03", rules, True)
        self.assertEqual(book["closed"][0]["exit_reason"], "stop")
        book = S.new_book(rules)
        S.step(book, {"TEST": self.a(100, ["rsi_low"])}, "2026-03-02", rules, True)
        for d in ("2026-03-03", "2026-03-04"):
            S.step(book, {"TEST": self.a(101)}, d, rules, True)
        self.assertEqual(len(book["closed"]), 0)
        S.step(book, {"TEST": self.a(101)}, "2026-03-05", rules, True)
        self.assertEqual(book["closed"][0]["exit_reason"], "time")

    def test_debt_never_traded(self):
        rules = S.SwingRules()
        book = S.new_book(rules)
        a = self.a(100, ["above50"])
        a["kind"] = "debt"
        S.step(book, {"TEST": a}, "2026-03-02", rules, True)
        self.assertEqual(book["open"], [])

    def test_delivery_charges(self):
        # STT 40, stamp 3, exchange 1.19, SEBI 0.04, GST 0.22, DP 15.34
        self.assertAlmostEqual(ZERODHA_DELIVERY.round_trip(20_000, 20_000), 59.79, places=2)

    def test_confidence_gate(self):
        replay = {"above200": {"trades": 40, "avg_pct": 0.8, "net": 5000}}
        live = {"sessions": ["d%d" % i for i in range(10)],
                "closed": [{"why": "above200", "net": 300.0, "net_pct": 1.5}]}
        self.assertEqual(S.confident_rules(replay, live), ["above200"])
        self.assertEqual(S.confident_rules(replay, dict(live, sessions=["d1"])), [])
        self.assertEqual(S.confident_rules({"above200": dict(replay["above200"], trades=11)}, live), [])


if __name__ == "__main__":
    unittest.main()
