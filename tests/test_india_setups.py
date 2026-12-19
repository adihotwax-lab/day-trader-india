"""Intraday setup library, strategy lab and the journal's lab preset. Offline, synthetic bars."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india.candles import Candle  # noqa: E402
from india.market_calendar import IST  # noqa: E402
from india import intraday_lab as IL  # noqa: E402
from india import journal as J  # noqa: E402
from india import setups as SU  # noqa: E402
from india.research import History  # noqa: E402

DAY = date(2026, 12, 16)


def daily_before(n=30, close=100.0):
    start = DAY - timedelta(days=n + 1)
    return [(start + timedelta(days=i), close, close + 1, close - 1, close) for i in range(n)]


def intraday(path, day=DAY):
    """path: list of (open, high, low, close), one per 5-minute bar from 09:15."""
    t0 = datetime.combine(day, time(9, 15), tzinfo=IST)
    return [Candle(t0 + timedelta(minutes=5 * i), o, h, l, c, 1000, True) for i, (o, h, l, c) in enumerate(path)]


def flat_bars(n, px=100.0):
    return [(px, px + 0.2, px - 0.2, px)] * n


def breakout_day():
    """Quiet 09:15-09:30, a close above the range at 09:30, then a run up."""
    path = [(100, 100.5, 99.5, 100.1), (100.1, 100.4, 99.7, 100.0), (100.0, 100.5, 99.6, 100.2),
            (100.2, 101.2, 100.1, 101.0)]
    path += [(101 + 0.1 * i, 101.2 + 0.1 * i, 100.9 + 0.1 * i, 101.1 + 0.1 * i) for i in range(40)]
    return path


def session(path, prev=None, index=None, index_prev=None):
    return SU.build_session("X", DAY, intraday(path), prev or daily_before(), index, index_prev)


class Setups(unittest.TestCase):
    def test_orb_long_on_the_first_close_above_the_range(self):
        s = session(breakout_day())
        e = SU.entry_for({"family": "orb", "or_min": 15, "stop": "far", "target_r": 2.0,
                          "last_entry": time(10, 0), "filter": ""}, s)
        self.assertEqual(e["side"], "LONG")
        self.assertEqual(s.t[e["i"]], 9 * 60 + 30)                   # the 09:30 bar, closing 09:35
        self.assertAlmostEqual(e["stop"], 99.5 * (1 - SU.STOP_BUFFER))
        self.assertAlmostEqual(e["target"], e["entry"] + 2 * (e["entry"] - e["stop"]))
        self.assertLessEqual((e["entry"] - e["stop"]) * e["qty"], 500.0 + 1e-6)

    def test_orb_respects_the_last_entry_time(self):
        s = session(breakout_day())
        spec = {"family": "orb", "or_min": 15, "stop": "far", "target_r": 2.0, "last_entry": time(9, 30), "filter": ""}
        self.assertIsNone(SU.entry_for(spec, s))

    def test_index_filter_blocks_a_long_when_nifty_is_down(self):
        idx = intraday([(200, 200.1, 199, 199.5)] * 44)               # NIFTY below its open all day
        s = session(breakout_day(), index=idx, index_prev=200)
        spec = {"family": "orb", "or_min": 15, "stop": "far", "target_r": 2.0, "last_entry": time(10, 0),
                "filter": "index"}
        self.assertIsNone(SU.entry_for(spec, s))

    def test_gap_fade_shorts_a_gap_up_that_starts_filling(self):
        path = [(102, 102.4, 101.6, 102.2), (102.2, 102.5, 101.9, 102.1), (102.1, 102.3, 101.4, 101.5)]
        path += flat_bars(30, 101.0)
        s = session(path)                                             # yesterday closed at 100: a 2% gap up
        e = SU.entry_for({"family": "gap_fade", "gap": 0.015, "target": "fill", "last_entry": time(11, 0)}, s)
        self.assertEqual(e["side"], "SHORT")
        self.assertEqual(e["target"], 100.0)
        self.assertGreater(e["stop"], 102.5)

    def test_no_entry_without_enough_daily_history(self):
        self.assertIsNone(SU.build_session("X", DAY, intraday(breakout_day()), daily_before(10), None, None))

    def test_spec_json_round_trip_and_description(self):
        spec = {"family": "opening_drive", "min_range_atr": 0.15, "target_r": 2.0, "filter": ""}
        self.assertIn("0.15+", SU.describe(spec))
        orb = {"family": "orb", "or_min": 30, "stop": "mid", "target_r": 0, "last_entry": time(11, 30), "filter": "nr7"}
        back = SU.from_json(json.loads(json.dumps(SU.to_json(orb))))
        self.assertEqual(back, orb)

    def test_every_grid_variant_runs(self):
        s = session(breakout_day())
        for spec in IL.grid():
            SU.entry_for(spec, s)                                     # no exception, any family


class Lab(unittest.TestCase):
    def test_play_stop_wins_a_bar_that_touches_both(self):
        path = breakout_day()[:5] + [(101.1, 106.0, 98.0, 101.0)] + flat_bars(10, 101.0)
        s = session(path)
        e = {"side": "LONG", "i": 4, "entry": 101.1, "stop": 99.0, "target": 105.0, "qty": 100, "strength": 0.01}
        t = IL.play(s, e)
        self.assertEqual(t["outcome"], "stop")
        self.assertLess(t["net"], -(101.1 - 99.0) * 100)              # the loss plus charges

    def test_play_goes_flat_by_1515(self):
        s = session(flat_bars(75))                                    # 09:15 .. 15:25
        e = {"side": "LONG", "i": 3, "entry": 100.0, "stop": 90.0, "target": 150.0, "qty": 10, "strength": 0}
        t = IL.play(s, e)
        self.assertEqual(t["outcome"], "flat")

    def test_capped_keeps_the_earliest_then_strongest(self):
        trades = [{"day": "2026-12-16", "t": 600, "strength": s, "symbol": "S%d" % k}
                  for k, s in enumerate([0.01, 0.05, 0.03])] + \
                 [{"day": "2026-12-16", "t": 570, "strength": 0.0, "symbol": "EARLY"}]
        kept = IL.capped(trades, per_day=2)
        self.assertEqual([t["symbol"] for t in kept], ["EARLY", "S1"])

    def test_walk_forward_scores_only_unseen_blocks_and_gate_refuses_losers(self):
        days = [DAY + timedelta(days=i) for i in range(40)]
        def trades(edge):
            return [{"day": d.isoformat(), "t": 570, "strength": 0, "symbol": "X", "net": edge * 500,
                     "r_net": edge, "r_gross": edge + 0.1, "cost": 50} for d in days]
        good_then_bad = trades(0.5)[:30] + trades(-0.5)[30:]
        specs = [{"family": "pdhl", "last_entry": time(11, 0), "atr_stop": 0.3, "target_r": 0, "filter": ""},
                 {"family": "pdhl", "last_entry": time(14, 0), "atr_stop": 0.3, "target_r": 0, "filter": ""}]
        res = {IL.key(specs[0]): good_then_bad, IL.key(specs[1]): trades(-0.1)}
        wf = IL.walk_forward(res, specs, days, n_blocks=4)
        self.assertEqual(len(wf["folds"]), 3)
        self.assertEqual(wf["folds"][-1]["picked"]["last_entry"], "11:00")
        self.assertLess(wf["folds"][-1]["test_stats"]["net"], 0)       # the in-sample winner failed unseen
        self.assertFalse(IL.choose_champion(wf)["promoted"])

    def test_gate_promotes_a_steady_edge(self):
        days = [DAY + timedelta(days=i) for i in range(120)]
        tr = [{"day": d.isoformat(), "t": 570, "strength": 0, "symbol": "X", "net": 150, "r_net": 0.3,
               "r_gross": 0.4, "cost": 50} for d in days]
        spec = {"family": "pdhl", "last_entry": time(11, 0), "atr_stop": 0.3, "target_r": 0, "filter": ""}
        wf = IL.walk_forward({IL.key(spec): tr}, [spec], days, n_blocks=4)
        self.assertTrue(IL.choose_champion(wf)["promoted"])

    def test_champion_file_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "lab.json")
            self.assertIsNone(IL.load_champion(path))
            spec = {"family": "orb", "or_min": 15, "stop": "far", "target_r": 2.0, "last_entry": time(10, 0),
                    "filter": "index"}
            IL.save_lab({"generated": "x", "champion": {"spec": SU.to_json(spec), "rule": "r", "promoted": False}}, path)
            ch = IL.load_champion(path)
            self.assertEqual(ch["spec"], spec)
            self.assertFalse(ch["promoted"])


class JournalLabPreset(unittest.TestCase):
    def hist(self):
        bars = intraday(breakout_day())
        d = [Candle(datetime.combine(x[0], time(9, 15), tzinfo=IST), x[1], x[2], x[3], x[4], 1000, True)
             for x in daily_before()]
        return History({"X": bars}, {"X": d}, [])

    SPEC = {"family": "orb", "or_min": 15, "stop": "far", "target_r": 2.0, "last_entry": time(10, 0), "filter": ""}

    def test_a_live_run_cannot_see_bars_after_now(self):
        doc = {"marks": []}
        early = datetime.combine(DAY, time(9, 33), tzinfo=IST)          # the breakout bar closes at 09:35
        self.assertEqual(J.mark_day_spec(doc, self.hist(), DAY, self.SPEC, "lab", "live", early, 5), [])
        later = datetime.combine(DAY, time(10, 7), tzinfo=IST)
        added = J.mark_day_spec(doc, self.hist(), DAY, self.SPEC, "lab", "live", later, 5, promoted=False)
        self.assertEqual(len(added), 1)
        m = added[0]
        self.assertEqual((m["signal_bar_close"], m["action"], m["family"], m["promoted"]), ("09:35", "BUY", "orb", False))
        self.assertEqual(J.mark_day_spec(doc, self.hist(), DAY, self.SPEC, "lab", "live", later, 5), [])  # no repeats

    def test_lab_marks_settle_through_the_shared_exit_rules(self):
        from india.backtest import ORBRules
        doc = {"marks": []}
        J.mark_day_spec(doc, self.hist(), DAY, self.SPEC, "lab", "replay",
                        datetime.combine(DAY, time(15, 30), tzinfo=IST), 5)
        base = ORBRules()
        settled = J.resolve(doc, self.hist(), lambda p: J.rules_for_preset(p, base),
                            datetime.combine(DAY, time(15, 40), tzinfo=IST))
        self.assertEqual(len(settled), 1)
        self.assertIn(settled[0]["outcome"], ("target", "flat"))
        self.assertGreater(settled[0]["net_inr"], 0)


class NewFamilies(unittest.TestCase):
    def test_stocks_in_play_filter_reads_relative_volume(self):
        prev = [x + (2000.0,) for x in daily_before()]               # 2000 shares a normal day
        hot = session(breakout_day(), prev=prev)
        spec = {"family": "orb", "or_min": 5, "stop": "far", "target_r": 2.0, "last_entry": time(10, 30),
                "filter": "inplay"}
        self.assertIsNotNone(SU.entry_for(spec, hot))                # 1000 a bar is far above pace...
        self.assertGreater(SU.rvol(hot, 1), 2)
        busy = SU.build_session("X", DAY, intraday(breakout_day()), [x[:5] + (10_000_000.0,) for x in prev],
                                None, None)
        self.assertLess(SU.rvol(busy, 1), 1)                         # ...unless the stock is huge
        self.assertIsNone(SU.entry_for(spec, busy))

    def test_in_play_orb_ranks_by_relative_volume(self):
        prev = [x + (2000.0,) for x in daily_before()]
        path = [(100, 100.5, 99.5, 100.1)] + breakout_day()[3:]
        s = session(path, prev=prev)
        spec = {"family": "orb", "or_min": 5, "stop": "atr", "atr_stop": 0.1, "target_r": 0,
                "last_entry": time(10, 30), "filter": "inplay"}
        e = SU.entry_for(spec, s)
        self.assertEqual(e["side"], "LONG")
        self.assertAlmostEqual(e["strength"], SU.rvol(s, e["i"]))
        self.assertAlmostEqual(e["entry"] - e["stop"], 0.1 * s.prev["atr14"], delta=0.05)

    def test_first_last_follows_the_first_half_hour(self):
        path = [(101, 101.5, 100.8, 101.2)] * 6 + flat_bars(66, 101.5)   # up 1.2% by 09:45, holds
        s = session(path)
        e = SU.entry_for({"family": "first_last", "th": 0.005, "confirm": 0, "atr_stop": 0.3,
                          "at": time(14, 45)}, s)
        self.assertEqual((e["side"], s.t[e["i"]] + 5), ("LONG", 14 * 60 + 45))
        self.assertIsNone(SU.entry_for({"family": "first_last", "th": 0.02, "confirm": 0, "atr_stop": 0.3,
                                        "at": time(14, 45)}, s))


class LabHistory(unittest.TestCase):
    def test_history_scores_the_previous_pick_forward(self):
        lab = {"generated": "2026-12-18T15:44+05:30", "feed": "kite", "days": 42, "from": "a", "to": "b",
               "variants": 1, "oos": {"trades": 1, "net": 1.0, "avg_r": 0.1},
               "champion": {"rule": "R", "spec": {}, "promoted": False, "best_by_family": []}}
        marks = [{"preset": "lab", "status": "closed", "day": d, "within_limit": True, "net_inr": n, "r_net": n / 500}
                 for d, n in (("2026-12-18", 999), ("2026-12-21", 100), ("2026-12-22", -300))]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "h.json")
            self.assertIsNone(IL.record_run(lab, {"marks": marks}, path)["forward_of_previous_pick"])
            lab2 = dict(lab, generated="2026-12-25T15:44+05:30")
            fwd = IL.record_run(lab2, {"marks": marks}, path)["forward_of_previous_pick"]
            self.assertEqual((fwd["trades"], fwd["net_inr"], fwd["pick"]), (2, -200, "R"))   # the 18th was before the run


class RotationBuffer(unittest.TestCase):
    def test_buffer_keeps_a_holding_that_slips_a_little(self):
        from india import lab as L
        base = datetime(2024, 1, 1, 9, 15, tzinfo=IST)
        def bars(slope, late=None):
            px, out = 100.0, []
            for i in range(420):
                px *= 1 + (late if late is not None and i > 330 else slope)
                out.append(Candle(base + timedelta(days=i), px, px * 1.001, px * 0.999, px, 1000, True))
            return out
        hist = {"A": bars(0.004, late=0.0028), "B": bars(0.003), "C": bars(0.0025), "D": bars(-0.001)}
        d0, d1 = hist["A"][300].local_timestamp().date(), hist["A"][-1].local_timestamp().date()
        plain = L.evaluate("rotation", hist, d0, d1, 100_000, {"k": 1, "lb": 63, "every": 21})
        buffered = L.evaluate("rotation", hist, d0, d1, 100_000, {"k": 1, "lb": 63, "every": 21, "buffer": 2})
        self.assertGreater(plain.trades, buffered.trades)            # A slips to 2nd: plain swaps, buffered keeps
        self.assertIn("top 2", L.describe("rotation", {"k": 1, "lb": 63, "every": 21, "buffer": 2, "skip": 21}))


if __name__ == "__main__":
    unittest.main()
