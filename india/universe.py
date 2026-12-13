"""Default NSE universe: the NIFTY 50 plus the two benchmark indices.

The constituent list changes twice a year (NSE reviews it in March and September).
This list was last checked in December 2026; pass --symbols or --universe-file to
override it. A symbol Yahoo or Kite no longer knows is reported as failed, never guessed.
"""
from __future__ import annotations

NIFTY50 = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO",
    "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL", "CIPLA", "COALINDIA", "DRREDDY",
    "EICHERMOT", "ETERNAL", "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HINDALCO",
    "HINDUNILVR", "ICICIBANK", "INDIGO", "INFY", "ITC", "JIOFIN", "JSWSTEEL",
    "KOTAKBANK", "LT", "M&M", "MARUTI", "MAXHEALTH", "NESTLEIND", "NTPC", "ONGC",
    "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN", "SUNPHARMA", "TATACONSUM",
    "TATASTEEL", "TCS", "TECHM", "TITAN", "TMPV", "TRENT", "ULTRACEMCO", "WIPRO",
]

# Display name -> (Yahoo symbol, Kite tradingsymbol on NSE)
INDICES = {
    "NIFTY 50": ("^NSEI", "NIFTY 50"),
    "NIFTY BANK": ("^NSEBANK", "NIFTY BANK"),
}


def load_symbols(symbols: str | None = None, universe_file: str | None = None) -> list[str]:
    """Comma list, a file with one symbol a line (# comments allowed), or the NIFTY 50."""
    if symbols:
        items = symbols.split(",")
    elif universe_file:
        with open(universe_file, encoding="utf-8") as fh:
            items = [line.split("#", 1)[0] for line in fh]
    else:
        return list(NIFTY50)
    out: list[str] = []
    for item in items:
        sym = item.strip().upper()
        if sym.endswith(".NS"):
            sym = sym[:-3]
        if sym and sym not in out:
            out.append(sym)
    if not out:
        raise ValueError("No symbols given")
    return out


# Broad sector for the money-flow view (NSE industry classification, simplified).
SECTORS = {
    "Banks": ["AXISBANK", "HDFCBANK", "ICICIBANK", "KOTAKBANK", "SBIN"],
    "Finance": ["BAJFINANCE", "BAJAJFINSV", "HDFCLIFE", "JIOFIN", "SBILIFE", "SHRIRAMFIN"],
    "IT": ["HCLTECH", "INFY", "TCS", "TECHM", "WIPRO"],
    "Auto": ["BAJAJ-AUTO", "EICHERMOT", "M&M", "MARUTI", "TMPV"],
    "Energy & Power": ["COALINDIA", "NTPC", "ONGC", "POWERGRID", "RELIANCE"],
    "Metals & Materials": ["GRASIM", "HINDALCO", "JSWSTEEL", "TATASTEEL", "ULTRACEMCO"],
    "Consumer": ["ASIANPAINT", "HINDUNILVR", "ITC", "NESTLEIND", "TATACONSUM", "TITAN", "TRENT", "ETERNAL"],
    "Pharma & Health": ["APOLLOHOSP", "CIPLA", "DRREDDY", "MAXHEALTH", "SUNPHARMA"],
    "Industrials & Infra": ["ADANIENT", "ADANIPORTS", "BEL", "BHARTIARTL", "INDIGO", "LT"],
}
SECTOR_OF = {sym: sector for sector, syms in SECTORS.items() for sym in syms}
