"""Kite Connect login and callback service, plus a read-only candle endpoint.

Secrets and access tokens are read from environment variables and never returned
by HTTP endpoints. This service intentionally exposes no order-placement routes.

/data/* lets the trader-india tools read historical candles through the stored
daily session, so the token never has to be copied anywhere. Every /data call
needs `Authorization: Bearer <DATA_API_KEY>`; without DATA_API_KEY set, /data is off.
"""
from __future__ import annotations

import hmac
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from kiteconnect import KiteConnect

from paper.config import load_risk_config

# Load a developer's local .env without overriding variables supplied by the
# shell or hosting platform. The .env file is ignored by Git.
load_dotenv(override=False)

APP_TITLE = "India Paper Trader - Kite Auth"
app = FastAPI(title=APP_TITLE, docs_url=None, redoc_url=None)


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _db_path() -> Path:
    path = Path(os.getenv("TOKEN_DB_PATH", "./data/kite_session.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path())
    try:
        os.chmod(_db_path(), 0o600)
    except OSError:
        pass
    conn.execute("CREATE TABLE IF NOT EXISTS kite_session (id INTEGER PRIMARY KEY CHECK (id = 1), access_token TEXT NOT NULL, user_id TEXT, login_time TEXT)")
    conn.commit()
    return conn


def _kite() -> KiteConnect:
    return KiteConnect(api_key=_required_env("KITE_API_KEY"))


def _store_session(data: dict[str, Any]) -> None:
    conn = _connect_db()
    try:
        conn.execute(
            "INSERT INTO kite_session (id, access_token, user_id, login_time) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET access_token=excluded.access_token, user_id=excluded.user_id, login_time=excluded.login_time",
            (data["access_token"], data.get("user_id"), data.get("login_time")),
        )
        conn.commit()
    finally:
        conn.close()


def _session_exists() -> bool:
    conn = _connect_db()
    try:
        return conn.execute("SELECT 1 FROM kite_session WHERE id=1").fetchone() is not None
    finally:
        conn.close()


@app.get("/health")
def health() -> dict[str, str | bool]:
    try:
        config = load_risk_config()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Unsafe paper-trading configuration") from exc
    return {
        "status": "ok",
        "service": "kite-auth",
        "paper_mode": config.paper_mode,
        "live_orders_enabled": config.live_orders_enabled,
    }


@app.get("/kite/login")
def login() -> RedirectResponse:
    """Send the user to Zerodha's official Kite login page."""
    try:
        login_url = _kite().login_url()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Kite login is not configured") from exc
    return RedirectResponse(login_url, status_code=302)


@app.get("/kite/callback", response_class=HTMLResponse)
def callback(
    request_token: str | None = Query(default=None),
    status: str | None = Query(default=None),
    action: str | None = Query(default=None),
) -> HTMLResponse:
    """Exchange the short-lived request token and store the access token server-side."""
    if status != "success" or action not in (None, "login") or not request_token:
        raise HTTPException(status_code=400, detail="Kite login was not completed. Start again at /kite/login.")
    try:
        kite = _kite()
        session = kite.generate_session(request_token, api_secret=_required_env("KITE_API_SECRET"))
        _store_session(session)
    except Exception as exc:
        # Never include request_token, API secret, access token, or provider response in the page/log.
        raise HTTPException(status_code=400, detail="Kite authentication failed. Start a fresh login and try again.") from exc
    return HTMLResponse("""<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'></head><body><h2>Kite login successful</h2><p>Your session is stored securely on the backend. Claude's daily NSE tasks will use it until about 6 AM tomorrow. You can close this page.</p></body></html>""")


@app.get("/kite/session-status")
def session_status() -> dict[str, bool | str]:
    """Expose only whether a token exists; never return the token itself."""
    return {"authenticated": _session_exists(), "paper_mode": True}


# ---------------------------------------------------------------- read-only data

IST = timezone(timedelta(hours=5, minutes=30))
INTERVALS = {"5m": "5minute", "15m": "15minute", "1d": "day"}
INDEX_SYMBOLS = {"NIFTY 50", "NIFTY BANK"}
_instrument_cache: dict[str, Any] = {"day": None, "tokens": {}}


def _require_data_key(authorization: str | None) -> None:
    expected = os.getenv("DATA_API_KEY", "").strip()
    if len(expected) < 24:
        raise HTTPException(status_code=503, detail="Data access is off: set DATA_API_KEY (24+ characters).")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Wrong or missing data key.")


def _stored_session() -> tuple[str, str | None]:
    conn = _connect_db()
    try:
        row = conn.execute("SELECT access_token, login_time FROM kite_session WHERE id=1").fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=409, detail="No Kite session yet. Log in at /kite/login.")
    return row[0], row[1]


def _session_is_fresh(login_time: str | None, now: datetime | None = None) -> bool:
    """Kite access tokens expire around 06:00 IST the next morning."""
    if not login_time:
        return False
    try:
        login = datetime.fromisoformat(str(login_time))
    except ValueError:
        return False
    login = login.replace(tzinfo=IST) if login.tzinfo is None else login.astimezone(IST)
    now = (now or datetime.now(IST)).astimezone(IST)
    six = now.replace(hour=6, minute=0, second=0, microsecond=0)
    last_expiry = six if now >= six else six - timedelta(days=1)
    return login >= last_expiry


def _data_kite() -> KiteConnect:
    token, login_time = _stored_session()
    if not _session_is_fresh(login_time):
        raise HTTPException(status_code=409, detail="Today's Kite login is missing or expired. Log in at /kite/login.")
    kite = _kite()
    kite.set_access_token(token)
    return kite


def _instrument_token(kite: KiteConnect, symbol: str) -> int:
    today = date.today().isoformat()
    if _instrument_cache["day"] != today:
        tokens = {}
        for row in kite.instruments("NSE"):
            kind = str(row.get("instrument_type", "")).upper()
            if kind in ("EQ", "INDEX") or str(row.get("segment", "")).upper() == "INDICES":
                tokens[str(row["tradingsymbol"]).upper()] = int(row["instrument_token"])
        _instrument_cache.update(day=today, tokens=tokens)
    token = _instrument_cache["tokens"].get(symbol.upper())
    if token is None:
        raise HTTPException(status_code=404, detail=f"NSE has no instrument {symbol!r}.")
    return token


@app.get("/data/status")
def data_status(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Whether today's login is in place. Never returns the token."""
    _require_data_key(authorization)
    try:
        _, login_time = _stored_session()
    except HTTPException:
        return {"logged_in_today": False, "login_time": None}
    return {"logged_in_today": _session_is_fresh(login_time), "login_time": login_time}


INTRADAY_MAX_DAYS = 400


@app.get("/data/candles")
def data_candles(
    symbol: str = Query(..., min_length=1, max_length=40),
    interval: str = Query("5m"),
    days: int = Query(5, ge=1, le=2000),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Historical NSE candles through today's Kite session. Read-only."""
    _require_data_key(authorization)
    if interval not in INTERVALS:
        raise HTTPException(status_code=400, detail="interval must be 5m, 15m or 1d")
    if interval != "1d" and days > INTRADAY_MAX_DAYS:
        raise HTTPException(status_code=400, detail="intraday history is limited to %d days here" % INTRADAY_MAX_DAYS)
    kite = _data_kite()
    to = datetime.now(IST)
    frm = to - timedelta(days=days)
    try:
        token = _instrument_token(kite, symbol)
        # Kite serves at most 100 days of intraday candles per request: page through in 90-day windows.
        step = timedelta(days=2000 if interval == "1d" else 90)
        rows, start = [], frm
        while start < to:
            end = min(start + step, to)
            rows.extend(kite.historical_data(token, start.replace(tzinfo=None), end.replace(tzinfo=None),
                                             INTERVALS[interval]))
            start = end + timedelta(seconds=1)
    except HTTPException:
        raise
    except Exception as exc:
        name = type(exc).__name__
        if "Token" in name or "Permission" in name:
            raise HTTPException(status_code=409, detail="Kite refused the session. Log in again at /kite/login.") from exc
        raise HTTPException(status_code=502, detail="Kite could not return candles right now.") from exc
    out, seen = [], set()
    for r in rows:
        ts = r["date"]
        ts = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
        ts = ts.replace(tzinfo=IST) if ts.tzinfo is None else ts.astimezone(IST)
        if ts in seen:          # windows touch at their edges
            continue
        seen.add(ts)
        out.append([ts.isoformat(), r["open"], r["high"], r["low"], r["close"], r.get("volume") or 0])
    return {"symbol": symbol.upper(), "interval": interval, "candles": out}
