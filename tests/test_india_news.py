"""News factor: headline scoring, stock summaries, the forward test. Offline."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india import news as N  # noqa: E402
from india.market_calendar import IST  # noqa: E402

NOW = datetime(2026, 12, 21, 10, 0, tzinfo=IST)


class Scoring(unittest.TestCase):
    def test_clear_good_and_bad_headlines(self):
        self.assertGreater(N.score_headline("Infosys shares surge after Q3 profit beats estimates"), 0.5)
        self.assertLess(N.score_headline("SBI falls 3% as SEBI probe widens"), -0.5)
        self.assertLess(N.score_headline("IndiGo cancels flights; DGCA penalty"), -0.5)

    def test_whole_words_only(self):
        self.assertEqual(N.score_headline("Finest quarter for Trent"), 0.0)        # not "fine"
        self.assertEqual(N.score_headline("Bandhan board meets"), 0.0)             # not "ban"

    def test_scores_are_clipped(self):
        self.assertEqual(N.score_headline("fraud scam raid probe default crash"), -1.0)

    def test_summary_weights_the_last_day_double(self):
        items = [{"time": "2026-12-21 08:00", "score": -0.6, "title": "a"},
                 {"time": "2026-12-19 08:00", "score": 0.6, "title": "b"},
                 {"time": "2026-12-20 12:00", "score": 0.0, "title": "c"}]
        s = N.summarize(items, NOW)
        self.assertAlmostEqual(s["score"], round((2 * -0.6 + 0.6) / 3, 2))
        self.assertEqual((s["headlines"], s["scored"], s["top"]["title"]), (3, 2, "a"))
        self.assertEqual(N.summarize([], NOW)["score"], 0.0)

    def test_against_means_news_points_the_other_way(self):
        self.assertTrue(N.against("LONG", -0.5))
        self.assertTrue(N.against("SELL SHORT", 0.4))
        self.assertFalse(N.against("LONG", 0.5))
        self.assertFalse(N.against("SHORT", -0.1))
        self.assertEqual(N.label(-0.4), "bad news")


class Relevance(unittest.TestCase):
    def test_headline_must_name_the_company(self):
        self.assertTrue(N.relevant("Airtel hikes tariffs", "BHARTIARTL", "Bharti Airtel"))
        self.assertTrue(N.relevant("Suzlon bags order from NTPC", "SUZLON", "Suzlon Energy"))
        self.assertFalse(N.relevant("OYO shares hit 20% upper circuit", "M&M", "Mahindra & Mahindra"))

    def test_foreign_namesakes_roundups_and_price_recaps_are_not_news(self):
        self.assertFalse(N.relevant("TD Securities Downgrades Tecsys (TCS:CA) to a Sell Rating", "TCS", "TCS"))
        self.assertFalse(N.relevant("Sensex crashes 900 points; Infosys, HCLTech drag", "INFY", "Infosys"))
        self.assertFalse(N.relevant("Axis Bank slides Thursday, underperforms competitors", "AXISBANK", "Axis Bank"))
        self.assertTrue(N.recap("Trent Share Price Falls 2.03%: Price Action Review"))
        self.assertFalse(N.recap("Bharti Airtel pays DoT penalty"))

    def test_irrelevant_items_do_not_move_the_score(self):
        items = [{"time": "2026-12-21 08:00", "score": 0.0, "title": "x", "relevant": False},
                 {"time": "2026-12-21 08:00", "score": 0.6, "title": "y", "relevant": True}]
        s = N.summarize(items, NOW)
        self.assertEqual((s["score"], s["headlines"]), (0.6, 1))


class ForwardTest(unittest.TestCase):
    def test_effect_splits_settled_marks_by_the_news_at_marking(self):
        marks = [{"status": "closed", "side": "LONG", "news": 0.5, "net_inr": 300, "r_net": 0.6},
                 {"status": "closed", "side": "SHORT", "news": 0.5, "net_inr": -400, "r_net": -0.8},
                 {"status": "closed", "side": "SHORT", "news": 0.0, "net_inr": 100, "r_net": 0.2},
                 {"status": "open", "side": "LONG", "news": 0.9},
                 {"status": "closed", "side": "LONG", "net_inr": 5, "r_net": 0.01}]          # marked before news existed
        e = N.effect(marks)
        self.assertEqual(e["with the news"]["trades"], 1)
        self.assertEqual(e["against the news"]["net_inr"], -400)
        self.assertEqual(e["no news"]["avg_r"], 0.2)

    def test_log_keeps_only_stocks_with_headlines(self):
        scores = {"A": {"score": -0.4, "headlines": 2, "top": {"title": "A falls"}},
                  "B": {"score": 0.0, "headlines": 0, "top": None}}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "log.json")
            N.log_day(scores, "2026-12-21", path)
            with open(path) as fh:
                doc = json.load(fh)
        self.assertEqual(doc, {"2026-12-21": {"A": {"score": -0.4, "n": 2, "top": "A falls"}}})


if __name__ == "__main__":
    unittest.main()
