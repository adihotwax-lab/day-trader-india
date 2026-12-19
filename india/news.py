"""News as a factor: headlines per stock, scored positive or negative, logged, and judged later.

There is no free archive of past Indian stock headlines, so the news factor cannot be
backtested. Instead it is measured going forward:
  * every scheduled run scores the latest headlines for each stock (`stock_scores`);
  * the score is logged daily (journal/india-news-log.json) and stamped on every paper mark;
  * `effect` compares paper trades taken with the news, against it, and with no news.
Only once that forward record shows news-aligned trades doing better does it become a rule.
Until then it is a warning on alerts ("news against this trade"), never a reason to trade.

Scoring is a plain finance word list (in the spirit of Loughran-McDonald): each headline gets
the weights of the phrases it contains, clipped to -1..+1. Crude, but transparent and testable.
"""
from __future__ import annotations
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

from .market_calendar import IST

LOG_PATH = os.path.join("journal", "india-news-log.json")
UA = "Mozilla/5.0 (compatible; paper-research/1.0)"

POSITIVE = {
    "surge": .6, "surges": .6, "soar": .6, "soars": .6, "jump": .5, "jumps": .5, "rally": .5, "rallies": .5, "zooms": .5, "gains": .3,
    "record high": .5, "52-week high": .4, "all-time high": .5, "upper circuit": .6,
    "beats estimates": .7, "beat estimates": .7, "profit rises": .6, "profit jumps": .7, "profit surges": .7,
    "net profit up": .6, "revenue rises": .4, "strong results": .6, "margin expands": .5,
    "upgrade": .6, "upgrades": .6, "raises target": .5, "target price hike": .5, "outperform": .4, "buy rating": .4,
    "order win": .6, "bags order": .6, "wins order": .6, "wins contract": .6, "bags contract": .6, "secures order": .6,
    "approval": .3, "usfda nod": .5, "nod for": .3, "buyback": .5, "bonus issue": .4, "dividend": .2,
    "stake hike": .4, "raises stake": .4, "expansion": .2, "award": .1, "honoree": .1, "honorees": .1,
}
NEGATIVE = {
    "plunge": -.7, "plunges": -.7, "slump": -.6, "slumps": -.6, "crash": -.8, "crashes": -.8, "tanks": -.6, "tumbles": -.6,
    "falls": -.4, "drops": -.4, "cancels": -.3, "cancelled": -.3, "disruption": -.4, "slides": -.4, "declines": -.3, "lower circuit": -.7, "52-week low": -.4,
    "misses estimates": -.7, "miss estimates": -.7, "profit falls": -.6, "profit drops": -.6, "loss widens": -.7,
    "net loss": -.5, "weak results": -.6, "margin contracts": -.5, "guidance cut": -.7, "cuts guidance": -.7,
    "downgrade": -.6, "downgrades": -.6, "cuts target": -.5, "target price cut": -.5, "underperform": -.4,
    "sell rating": -.4, "probe": -.6, "raid": -.7, "fraud": -.9, "scam": -.9, "penalty": -.5, "fine": -.3,
    "sebi order": -.5, "sebi bans": -.8, "ban": -.4, "default": -.8, "insolvency": -.8, "pledge": -.3,
    "resigns": -.4, "resignation": -.4, "strike": -.3, "recall": -.4, "fire at": -.5, "warning letter": -.6,
    "import alert": -.6, "block deal": -.1, "stake sale": -.3, "offloads": -.3, "ofs": -.2,
}


# How headlines name NIFTY 50 companies, beyond the full name and the NSE symbol
ALIASES = {
    "BHARTIARTL": ["airtel"], "HINDUNILVR": ["hul", "hindustan unilever"], "RELIANCE": ["ril", "reliance"],
    "SBIN": ["sbi"], "LT": ["l&t", "larsen"], "M&M": ["mahindra"], "ETERNAL": ["zomato", "eternal"],
    "TCS": ["tata consultancy"], "INFY": ["infosys"], "INDIGO": ["indigo", "interglobe"], "KOTAKBANK": ["kotak"],
    "BAJAJ-AUTO": ["bajaj auto"], "DRREDDY": ["dr reddy", "dr. reddy"], "ULTRACEMCO": ["ultratech"],
    "TMPV": ["tata motors"], "POWERGRID": ["power grid", "powergrid"], "COALINDIA": ["coal india"],
    "ADANIPORTS": ["adani ports"], "ADANIENT": ["adani enterprises"], "APOLLOHOSP": ["apollo hospital"],
    "EICHERMOT": ["eicher", "royal enfield"], "HCLTECH": ["hcl tech", "hcltech"], "TECHM": ["tech mahindra"],
    "JIOFIN": ["jio financial"], "SUNPHARMA": ["sun pharma"], "TATACONSUM": ["tata consumer"],
    "MAXHEALTH": ["max healthcare"], "NESTLEIND": ["nestle"], "BEL": ["bharat electronics", "bel"],
}
# market-wide or roundup headlines: they say little about one stock
MARKET_WIDE = ("sensex", "nifty", "stocks today", "stocks to watch", "stocks to buy", "top gainers", "top losers",
               "market live", "markets live", "stock market today", "share market today", "buzzing stocks")
_GENERIC = {"the", "india", "indian", "ltd", "limited", "bank", "industries", "tata", "adani", "bajaj", "hdfc",
            "state", "power", "max", "sun", "coal", "bharat", "asian", "nippon", "city", "union", "national"}


def aliases(sym: str, name: str | None) -> list[str]:
    out = {sym.lower()} | set(ALIASES.get(sym, []))
    if name:
        out.add(name.lower())
        first = re.split(r"[\s&]+", name.lower())[0]
        if len(first) > 3 and first not in _GENERIC:
            out.add(first)
    return sorted(out)


_RECAP = re.compile(r"\b(falls|slides|drops|declines|rises|gains|rallies|advances|climbs|sinks|outperforms|underperforms)"
                    r" (monday|tuesday|wednesday|thursday|friday)\b|price action review|share price (today|live)|"
                    r"stock price (today|live)|shares? (up|down) \d|\d+(\.\d+)?% (up|down|higher|lower)\b")


def recap(title: str) -> bool:
    """A price recap ("Axis Bank slides Thursday") restates a move already in the chart: not news."""
    return bool(_RECAP.search(title.lower()))


def relevant(title: str, sym: str, name: str | None) -> bool:
    """The headline names this company, is not about a foreign-listed namesake, and is not a market roundup."""
    t = title.lower()
    if re.search(r"\([a-z]+:(?!ns|nse|bse)[a-z]+\)", t):     # e.g. "(TCS:CA)": another exchange's ticker
        return False
    if any(w in t for w in MARKET_WIDE) or recap(title):
        return False
    return any(re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", t) for a in aliases(sym, name))


def score_headline(title: str) -> float:
    t = " " + re.sub(r"\s+", " ", title.lower()) + " "
    s = 0.0
    for book in (POSITIVE, NEGATIVE):
        for phrase, w in book.items():
            if re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", t):
                s += w
    return max(-1.0, min(1.0, s))


def _rss(url: str, timeout: int = 15, tries: int = 3) -> list[tuple[datetime | None, str, str]]:
    import time as _time
    import urllib.error
    for k in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                root = ET.fromstring(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code != 429 or k == tries - 1:
                raise
            _time.sleep(3 * (k + 1))           # Google News rate limit: back off and retry
    out = []
    for it in root.iter("item"):
        stamp = it.findtext("pubDate") or ""
        try:
            when = datetime.strptime(stamp, "%a, %d %b %Y %H:%M:%S %z").astimezone(IST)
        except ValueError:
            when = None
        out.append((when, (it.findtext("title") or "").strip(), it.findtext("link") or ""))
    return out


def yahoo_url(sym: str) -> str:
    from .feeds import yahoo_symbol
    return "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%s&region=IN&lang=en-IN" % urllib.parse.quote(yahoo_symbol(sym))


def google_url(name: str) -> str:
    q = '"%s" share OR stock when:3d' % name
    return "https://news.google.com/rss/search?q=%s&hl=en-IN&gl=IN&ceid=IN:en" % urllib.parse.quote(q)


def headlines(sym: str, name: str | None, hours: int, now: datetime, sources=("yahoo", "google")) -> tuple[list, list]:
    """Recent headlines for one stock from each source that answers. Returns (items, errors)."""
    items, errors, seen = [], [], set()
    for src in sources:
        if src == "google" and not name:
            continue
        try:
            rows = _rss(yahoo_url(sym) if src == "yahoo" else google_url(name))
        except Exception as e:  # network, proxy refusal or XML
            errors.append("%s: %s" % (src, str(e)[:80]))
            continue
        for when, title, link in rows:
            if when and when < now - timedelta(hours=hours):
                continue
            key = title.lower()[:70]
            if not title or key in seen:
                continue
            seen.add(key)
            rel = relevant(title, sym, name) if src == "google" else not (any(w in title.lower() for w in MARKET_WIDE)
                                                                             or recap(title))
            items.append({"time": when.strftime("%Y-%m-%d %H:%M") if when else None, "title": title, "link": link,
                          "source": src, "relevant": rel, "score": round(score_headline(title), 2) if rel else 0.0})
    return items, errors


def summarize(items: list, now: datetime) -> dict:
    """A stock's news score: recency-weighted mean of its scored headlines (last 24h count double)."""
    items = [i for i in items if i.get("relevant", True)]
    scored = [i for i in items if i["score"]]
    if not scored:
        return {"score": 0.0, "headlines": len(items), "scored": 0, "top": None}
    def w(i):
        if not i["time"]:
            return 1.0
        age = now - datetime.strptime(i["time"], "%Y-%m-%d %H:%M").replace(tzinfo=IST)
        return 2.0 if age <= timedelta(hours=24) else 1.0
    tot = sum(w(i) for i in scored)
    s = sum(w(i) * i["score"] for i in scored) / tot
    top = max(scored, key=lambda i: abs(i["score"]))
    return {"score": round(s, 2), "headlines": len(items), "scored": len(scored),
            "top": {"title": top["title"], "score": top["score"], "time": top["time"]}}


def stock_scores(symbols: list, names: dict, hours: int = 48, now: datetime | None = None, workers: int = 2,
                 sources=("yahoo", "google")) -> dict:
    """{symbol: summary + items} for every symbol; errors are kept, never raised."""
    from concurrent.futures import ThreadPoolExecutor
    now = now or datetime.now(IST)
    def one(sym):
        items, errors = headlines(sym, names.get(sym), hours, now, sources)
        return sym, dict(summarize(items, now), items=items, errors=errors)
    with ThreadPoolExecutor(workers) as pool:
        return dict(pool.map(one, symbols))


def label(score: float) -> str:
    return "good news" if score >= 0.3 else "bad news" if score <= -0.3 else "neutral"


def against(side: str, score: float) -> bool:
    """News pointing the other way from the trade: bad news on a buy, good news on a short."""
    return (side in ("LONG", "BUY") and score <= -0.3) or (side in ("SHORT", "SELL SHORT") and score >= 0.3)


def log_day(scores: dict, day: str, path: str = LOG_PATH) -> None:
    doc = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    doc[day] = {s: {"score": v["score"], "n": v["headlines"], "top": (v["top"] or {}).get("title")}
                for s, v in scores.items() if v["headlines"]}
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
    os.replace(path + ".tmp", path)


def effect(marks: list) -> dict:
    """Settled paper marks split by how the news stood when they were marked. The forward test
    of the news factor: if 'with the news' does not beat 'against the news', it is not a factor."""
    groups = {"with the news": [], "against the news": [], "no news": []}
    for m in marks:
        if m.get("status") != "closed" or "news" not in m:
            continue
        sc = m["news"]
        side = 1 if m["side"] == "LONG" else -1
        key = "no news" if abs(sc) < 0.3 else "with the news" if sc * side > 0 else "against the news"
        groups[key].append(m)
    return {k: {"trades": len(v), "net_inr": round(sum(m["net_inr"] for m in v), 2),
                "avg_r": round(sum(m["r_net"] for m in v) / len(v), 3) if v else None}
            for k, v in groups.items()}
