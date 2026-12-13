"""The backend's read-only /data endpoints and the kite-remote feed. Offline: Kite is faked."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    from fastapi.testclient import TestClient
    import backend.kite_auth as ka
except ImportError:  # backend deps are optional for the skill tests
    ka = None

IST = timezone(timedelta(hours=5, minutes=30))
KEY = "k" * 32


class FakeKite:
    def __init__(self, api_key=None):
        pass

    def set_access_token(self, token):
        self.token = token

    def instruments(self, exchange):
        return [{"tradingsymbol": "RELIANCE", "instrument_token": 738561, "instrument_type": "EQ"}]

    def historical_data(self, token, frm, to, interval):
        assert token == 738561 and interval == "5minute"
        return [{"date": datetime(2026, 12, 11, 9, 15), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 10}]


@unittest.skipIf(ka is None, "backend dependencies not installed")
class DataEndpoints(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"TOKEN_DB_PATH": os.path.join(self.tmp.name, "s.sqlite3"), "DATA_API_KEY": KEY,
                    "KITE_API_KEY": "dummy", "PAPER_MODE": "true", "LIVE_ORDERS_ENABLED": "false"}
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.real_kite = ka.KiteConnect
        ka.KiteConnect = FakeKite
        ka._instrument_cache.update(day=None, tokens={})
        self.client = TestClient(ka.app)
        self.auth = {"Authorization": "Bearer " + KEY}

    def tearDown(self):
        ka.KiteConnect = self.real_kite
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_key_is_required(self):
        self.assertEqual(self.client.get("/data/status").status_code, 401)
        self.assertEqual(self.client.get("/data/status", headers={"Authorization": "Bearer nope"}).status_code, 401)
        os.environ["DATA_API_KEY"] = "short"
        self.assertEqual(self.client.get("/data/status", headers=self.auth).status_code, 503)

    def test_needs_todays_login(self):
        self.assertEqual(self.client.get("/data/status", headers=self.auth).json()["logged_in_today"], False)
        self.assertEqual(self.client.get("/data/candles?symbol=RELIANCE", headers=self.auth).status_code, 409)
        ka._store_session({"access_token": "t", "login_time": (datetime.now(IST) - timedelta(days=2)).isoformat()})
        self.assertEqual(self.client.get("/data/candles?symbol=RELIANCE", headers=self.auth).status_code, 409)

    def test_candles_with_a_fresh_login(self):
        ka._store_session({"access_token": "t", "login_time": datetime.now(IST).isoformat()})
        self.assertTrue(self.client.get("/data/status", headers=self.auth).json()["logged_in_today"])
        r = self.client.get("/data/candles?symbol=reliance&interval=5m&days=5", headers=self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["candles"][0][0], "2026-12-11T09:15:00+05:30")
        self.assertNotIn("t", [str(x) for row in r.json()["candles"] for x in row])  # token never echoed
        self.assertEqual(self.client.get("/data/candles?symbol=NOPE", headers=self.auth).status_code, 404)

    def test_freshness_rolls_at_six_am(self):
        now = datetime(2026, 12, 14, 7, 0, tzinfo=IST)
        self.assertTrue(ka._session_is_fresh("2026-12-14T06:30:00+05:30", now))
        self.assertFalse(ka._session_is_fresh("2026-12-13T22:00:00+05:30", now))
        self.assertTrue(ka._session_is_fresh("2026-12-13T22:00:00+05:30", datetime(2026, 12, 14, 5, 0, tzinfo=IST)))

    def test_no_order_routes(self):
        paths = " ".join(r.path for r in ka.app.routes).lower()
        for word in ("order", "place", "modify", "cancel", "gtt"):
            self.assertNotIn(word, paths)


class RemoteFeed(unittest.TestCase):
    def test_parses_backend_candles(self):
        from india.feeds import FeedError, RemoteKiteFeed
        with self.assertRaises(FeedError):
            RemoteKiteFeed({"INDIA_DATA_URL": "http://insecure.example"})
        feed = RemoteKiteFeed({"INDIA_DATA_URL": "https://backend.example/"})
        feed._get = lambda path: {"candles": [["2026-12-11T09:15:00+05:30", 100, 101, 99, 100.5, 10]]}
        bars = feed.bars("RELIANCE", "5m", 5)
        self.assertEqual((len(bars), bars[0].close, bars[0].complete), (1, 100.5, True))


if __name__ == "__main__":
    unittest.main()


class AutoFeed(unittest.TestCase):
    def test_falls_back_to_yahoo(self):
        from india import feeds
        old = os.environ.pop("INDIA_DATA_URL", None)
        try:
            self.assertEqual(feeds.get_feed("auto").name, "yahoo")
            os.environ["INDIA_DATA_URL"] = "https://backend.example"
            real = feeds.RemoteKiteFeed.status
            feeds.RemoteKiteFeed.status = lambda self: {"logged_in_today": False}
            self.assertEqual(feeds.get_feed("auto").name, "yahoo")
            feeds.RemoteKiteFeed.status = lambda self: {"logged_in_today": True}
            self.assertEqual(feeds.get_feed("auto").name, "kite-remote")
            feeds.RemoteKiteFeed.status = real
        finally:
            os.environ.pop("INDIA_DATA_URL", None)
            if old is not None:
                os.environ["INDIA_DATA_URL"] = old
