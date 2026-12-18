"""Market-data feeds for NSE. Read-only: neither feed can place, modify or cancel orders.

yahoo  Free, no key. Yahoo Finance's unofficial chart endpoint (SYMBOL.NS). Can lag
       or rate-limit; 5-minute bars go back about 60 days.
kite   Zerodha Kite Connect historical candles. Needs KITE_API_KEY in the environment
       and a same-day access token, which backend/kite_auth.py stores after you log in
       (TOKEN_DB_PATH). Only instruments(), historical_data() and ltp-style reads are used.
"""
from __future__ import annotations
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from .candles import Candle
from .market_calendar import IST
from .universe import INDICES

YAHOO_HOSTS = ("https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com")
UA = "Mozilla/5.0 (day-trader-india; paper trading research)"
BAR_MINUTES = {"5m": 5, "15m": 15, "1d": 24 * 60}


class FeedError(RuntimeError):
    pass


def yahoo_symbol(sym: str) -> str:
    for name, (ysym, _) in INDICES.items():
        if sym.upper() in (name, ysym):
            return ysym
    return sym.upper() + ".NS"


def _http_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _yahoo_chart(ysym: str, rng: str, interval: str) -> dict:
    path = "/v8/finance/chart/%s?range=%s&interval=%s" % (urllib.parse.quote(ysym, safe=""), rng, interval)
    last = "no answer"
    for attempt in range(3):
        for host in YAHOO_HOSTS:
            try:
                doc = _http_json(host + path)
                res = ((doc.get("chart") or {}).get("result") or [None])[0]
                if not res:
                    err = (doc.get("chart") or {}).get("error") or {}
                    raise FeedError("Yahoo has no data for %s: %s" % (ysym, err.get("description", "empty answer")))
                return res
            except urllib.error.HTTPError as e:
                last = "HTTP %d" % e.code
                if e.code == 404:
                    raise FeedError("Yahoo does not know %s" % ysym)
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = str(getattr(e, "reason", e))
        time.sleep(1.5 * (attempt + 1))
    raise FeedError("Yahoo answered %s for %s" % (last, ysym))


def parse_yahoo_chart(res: dict, interval: str, now: datetime | None = None) -> list[Candle]:
    """A Yahoo chart result -> completed and still-forming candles in IST, nulls dropped."""
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    stamps = res.get("timestamp") or []
    step = timedelta(minutes=BAR_MINUTES[interval])
    now = (now or datetime.now(timezone.utc)).astimezone(IST)
    out: list[Candle] = []
    for i, ts in enumerate(stamps):
        try:
            o, h, l, c = (q[k][i] for k in ("open", "high", "low", "close"))
            v = (q.get("volume") or [0] * len(stamps))[i] or 0
        except (KeyError, IndexError, TypeError):
            continue
        if None in (o, h, l, c) or min(o, h, l, c) <= 0:
            continue
        start = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(IST)
        if interval == "1d":
            start = start.replace(hour=9, minute=15, second=0, microsecond=0)
            complete = start.date() < now.date() or now.time() >= datetime.strptime("15:30", "%H:%M").time()
        else:
            complete = start + step <= now
        # Yahoo rounds OHLC separately; widen high/low so the bar is self-consistent.
        h, l = max(h, o, c), min(l, o, c)
        out.append(Candle(start, float(o), float(h), float(l), float(c), float(v), complete))
    # Yahoo sometimes repeats the live bar; keep the last copy of each timestamp.
    dedup = {c.timestamp: c for c in out}
    return [dedup[k] for k in sorted(dedup)]


class YahooFeed:
    name = "yahoo"

    def bars(self, sym: str, interval: str = "5m", days: int = 5) -> list[Candle]:
        if interval not in ("5m", "15m", "1d"):
            raise FeedError("Unsupported interval %s" % interval)
        if interval == "1d":
            # days counts sessions here (about 248 a year)
            rng = ("10y" if days > 1240 else "5y" if days > 490 else "2y" if days > 240
                   else "1y" if days > 120 else "6mo" if days > 60 else "3mo")
        else:
            rng = "%dd" % min(max(days, 1), 60)
        return parse_yahoo_chart(_yahoo_chart(yahoo_symbol(sym), rng, interval), interval)


class KiteFeed:
    """Kite Connect historical candles. Market data only."""
    name = "kite"
    INTERVALS = {"5m": "5minute", "15m": "15minute", "1d": "day"}

    def __init__(self, env: dict | None = None):
        env = os.environ if env is None else env
        api_key = env.get("KITE_API_KEY", "").strip()
        if not api_key:
            raise FeedError("KITE_API_KEY is not set (put it in .env, never in chat)")
        token = env.get("KITE_ACCESS_TOKEN_OVERRIDE", "").strip() or self._stored_token(
            env.get("TOKEN_DB_PATH", "./data/kite_session.sqlite3"))
        try:
            from kiteconnect import KiteConnect
        except ImportError as exc:
            raise FeedError("pip install -r requirements-india.txt to use the kite feed") from exc
        self._kite = KiteConnect(api_key=api_key)
        self._kite.set_access_token(token)
        self._tokens: dict[str, int] | None = None

    @staticmethod
    def _stored_token(db_path: str) -> str:
        if not os.path.exists(db_path):
            raise FeedError("No Kite session. Start backend/kite_auth.py and open /kite/login first.")
        with sqlite3.connect(db_path) as db:
            row = db.execute("SELECT access_token, login_time FROM kite_session WHERE id = 1").fetchone()
        if not row:
            raise FeedError("No Kite session stored. Log in through /kite/login.")
        # Kite access tokens expire around 6 AM IST the next day.
        try:
            login = datetime.fromisoformat(str(row[1])).astimezone(IST) if row[1] else None
        except ValueError:
            login = None
        now = datetime.now(IST)
        cutoff = now.replace(hour=6, minute=0, second=0, microsecond=0)
        if login is not None and login < (cutoff if now >= cutoff else cutoff - timedelta(days=1)):
            raise FeedError("The stored Kite session is from %s and has expired. Log in again." % login.date())
        return row[0]

    def _token(self, sym: str) -> int:
        from .instruments import resolve_instrument
        if self._tokens is None:
            self._rows = self._kite.instruments("NSE")
            self._tokens = {}
        if sym not in self._tokens:
            kite_sym = INDICES[sym][1] if sym in INDICES else sym
            self._tokens[sym] = resolve_instrument(self._rows, "NSE", kite_sym,
                                                   "INDEX" if sym in INDICES else "EQ").instrument_token
        return self._tokens[sym]

    def bars(self, sym: str, interval: str = "5m", days: int = 5) -> list[Candle]:
        to = datetime.now(IST)
        frm = to - timedelta(days=days if interval != "1d" else int(days * 1.5) + 10)
        try:
            rows = self._kite.historical_data(self._token(sym), frm, to, self.INTERVALS[interval])
        except Exception as exc:  # kiteconnect raises its own exception tree
            raise FeedError("Kite: %s" % exc) from exc
        step = timedelta(minutes=BAR_MINUTES[interval])
        out = []
        for r in rows:
            ts = r["date"] if isinstance(r["date"], datetime) else datetime.fromisoformat(str(r["date"]))
            ts = ts.astimezone(IST) if ts.tzinfo else ts.replace(tzinfo=IST)
            complete = (ts.date() < to.date()) if interval == "1d" else ts + step <= to
            out.append(Candle(ts, float(r["open"]), float(r["high"]), float(r["low"]),
                              float(r["close"]), float(r.get("volume") or 0), complete))
        return out


class RemoteKiteFeed:
    """Kite candles through your own hosted backend (backend/kite_auth.py, /data/candles).

    The daily login happens in a browser on any device at <INDIA_DATA_URL>/kite/login;
    nobody copies the token. Set INDIA_DATA_URL to the backend's https address. The
    data key is DATA_API_KEY locally; in a Claude cloud session it is saved once as a
    network secret for that host, and the session's proxy adds it to each request.
    """
    name = "kite-remote"

    def __init__(self, env: dict | None = None):
        env = os.environ if env is None else env
        self.base = env.get("INDIA_DATA_URL", "").strip().rstrip("/")
        if not self.base.startswith("https://"):
            raise FeedError("INDIA_DATA_URL must be the https address of your hosted backend")
        self.key = env.get("DATA_API_KEY", "").strip() or "set-by-proxy"

    def _get(self, path: str) -> dict:
        req = urllib.request.Request(self.base + path, headers={
            "User-Agent": UA, "Accept": "application/json", "Authorization": "Bearer " + self.key})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail", "")
            except Exception:
                detail = ""
            raise FeedError("Backend answered HTTP %d%s" % (e.code, ": " + detail if detail else ""))
        except (urllib.error.URLError, OSError) as e:
            raise FeedError("Backend unreachable: %s" % getattr(e, "reason", e))

    def status(self) -> dict:
        return self._get("/data/status")

    def bars(self, sym: str, interval: str = "5m", days: int = 5) -> list[Candle]:
        if interval == "1d":
            days = int(days * 1.5) + 10
        doc = self._get("/data/candles?symbol=%s&interval=%s&days=%d" % (
            urllib.parse.quote(sym.upper()), interval, min(days, 2000 if interval == "1d" else 400)))
        step = timedelta(minutes=BAR_MINUTES[interval])
        now = datetime.now(IST)
        out = []
        for ts, o, h, l, c, v in doc.get("candles", []):
            t = datetime.fromisoformat(ts).astimezone(IST)
            complete = (t.date() < now.date() or now.time() >= datetime.strptime("15:30", "%H:%M").time()) \
                if interval == "1d" else t + step <= now
            out.append(Candle(t, float(o), max(h, o, c), min(l, o, c), float(c), float(v or 0), complete))
        return out


def get_feed(name: str):
    if name == "yahoo":
        return YahooFeed()
    if name == "kite":
        return KiteFeed()
    if name == "kite-remote":
        return RemoteKiteFeed()
    if name == "auto":
        # Kite through the hosted backend when today's login is in place, otherwise Yahoo.
        if os.environ.get("INDIA_DATA_URL", "").strip():
            try:
                remote = RemoteKiteFeed()
                if remote.status().get("logged_in_today"):
                    return remote
            except FeedError:
                pass
        return YahooFeed()
    raise FeedError("Unknown feed %r (auto, yahoo, kite or kite-remote)" % name)


def group_by_day(candles: list[Candle]) -> dict[date, list[Candle]]:
    days: dict[date, list[Candle]] = {}
    for c in candles:
        days.setdefault(c.local_timestamp().date(), []).append(c)
    return days
