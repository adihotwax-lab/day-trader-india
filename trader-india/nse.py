#!/usr/bin/env python3
"""NSE day-trading research, paper only. Never places an order.

    python3 trader-india/nse.py daily                        # trend, momentum, RSI for the NIFTY 50
    python3 trader-india/nse.py orb                          # today's 15-minute opening-range breakouts
    python3 trader-india/nse.py orb --date 2026-12-11 --at 10:00
    python3 trader-india/nse.py backtest --days 60           # replay the ORB rule over ~60 sessions
    python3 trader-india/nse.py news --symbols RELIANCE,TCS  # Yahoo headlines
    python3 trader-india/nse.py orb --record                 # log signals to the paper ledger

Common flags: --feed yahoo|kite, --symbols A,B or --universe-file F, --json,
--no-write (results go to trader/india-*.json otherwise).
"""
from __future__ import annotations
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from india.backtest import ORBRules, first_signal, portfolio, simulate_day, summarize  # noqa: E402
from india.feeds import FeedError, UA, get_feed, group_by_day, yahoo_symbol  # noqa: E402
from india.market_calendar import IST  # noqa: E402
from india.universe import INDICES, load_symbols  # noqa: E402
from paper.config import load_risk_config  # noqa: E402

OUT_DIR = "trader"
WORKERS = 6


def fetch_all(feed, symbols, interval, days):
    def one(sym):
        try:
            return sym, feed.bars(sym, interval, days), None
        except (FeedError, ValueError) as e:
            return sym, None, str(e)
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, symbols))
    data = {s: b for s, b, e in results if b}
    failed = {s: e for s, b, e in results if e or not b}
    return data, failed


def write_out(name, payload, args):
    if args.no_write:
        return
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, "india-%s.json" % name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str)
    if not args.json:
        print("\nWrote %s" % path)


def pct(a, b):
    return (a / b - 1) * 100 if b else 0.0


def rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


# ------------------------------------------------------------------ daily

def daily_row(sym, bars):
    bars = [b for b in bars if b.complete] or bars
    closes = [b.close for b in bars]
    vols = [b.volume for b in bars]
    if len(closes) < 21:
        return None
    last = closes[-1]
    s20, s50 = sma(closes, 20), sma(closes, 50)
    r = rsi(closes)
    tags = []
    if last >= max(closes[-21:-1]):
        tags.append("20d-high breakout")
    if last <= min(closes[-21:-1]):
        tags.append("20d-low breakdown")
    if s20 and closes[-2] < sma(closes[:-1], 20) <= last:
        tags.append("reclaimed 20DMA")
    if r is not None and r < 30:
        tags.append("oversold")
    if r is not None and r > 70:
        tags.append("overbought")
    avg_vol = sum(vols[-21:-1]) / 20 if len(vols) > 21 else 0
    return {
        "symbol": sym, "date": bars[-1].local_timestamp().date().isoformat(), "close": round(last, 2),
        "chg_1d": round(pct(last, closes[-2]), 2), "chg_5d": round(pct(last, closes[-6]), 2),
        "chg_20d": round(pct(last, closes[-21]), 2),
        "vs_20dma": round(pct(last, s20), 2) if s20 else None,
        "vs_50dma": round(pct(last, s50), 2) if s50 else None,
        "rsi14": round(r, 1) if r is not None else None,
        "vol_x": round(vols[-1] / avg_vol, 2) if avg_vol else None,
        "tags": tags,
    }


def cmd_daily(args, feed):
    symbols = load_symbols(args.symbols, args.universe_file)
    data, failed = fetch_all(feed, list(INDICES) + symbols, "1d", 120)
    rows = [r for r in (daily_row(s, data[s]) for s in data) if r]
    idx = [r for r in rows if r["symbol"] in INDICES]
    stocks = sorted((r for r in rows if r["symbol"] not in INDICES), key=lambda r: -r["chg_1d"])
    breadth = {
        "advancers": sum(r["chg_1d"] > 0 for r in stocks), "decliners": sum(r["chg_1d"] < 0 for r in stocks),
        "above_20dma": sum((r["vs_20dma"] or 0) > 0 for r in stocks),
        "above_50dma": sum((r["vs_50dma"] or 0) > 0 for r in stocks), "stocks": len(stocks),
    }
    payload = {"mode": "daily", "feed": feed.name, "generated": datetime.now(IST).isoformat(),
               "indices": idx, "breadth": breadth, "stocks": stocks, "failed": failed}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print("Daily scan (%s feed), closes through %s" % (feed.name, stocks[0]["date"] if stocks else "?"))
        for r in idx:
            print("  %-10s %10.2f  1d %+6.2f%%  5d %+6.2f%%  20d %+6.2f%%  vs20DMA %+5.2f%%  vs50DMA %+5.2f%%  RSI %s"
                  % (r["symbol"], r["close"], r["chg_1d"], r["chg_5d"], r["chg_20d"], r["vs_20dma"] or 0,
                     r["vs_50dma"] or 0, r["rsi14"]))
        b = breadth
        print("  Breadth: %d up / %d down, %d of %d above 20DMA, %d above 50DMA"
              % (b["advancers"], b["decliners"], b["above_20dma"], b["stocks"], b["above_50dma"]))
        print("\n  %-11s %9s %7s %7s %7s %7s %6s %5s  %s" % ("symbol", "close", "1d%", "5d%", "20d%", "v20DMA", "RSI", "volx", "tags"))
        for r in stocks[: args.show] + (stocks[-args.show:] if len(stocks) > 2 * args.show else stocks[args.show:]):
            print("  %-11s %9.2f %+7.2f %+7.2f %+7.2f %+7.2f %6s %5s  %s" % (
                r["symbol"], r["close"], r["chg_1d"], r["chg_5d"], r["chg_20d"], r["vs_20dma"] or 0,
                r["rsi14"], r["vol_x"], ", ".join(r["tags"])))
        tagged = [r for r in stocks if r["tags"]]
        if tagged:
            print("\n  Setups:")
            for r in tagged:
                print("    %-11s %s" % (r["symbol"], ", ".join(r["tags"])))
        if failed:
            print("\n  Failed: %s" % ", ".join("%s (%s)" % kv for kv in failed.items()))
    write_out("daily", payload, args)
    return 0 if stocks else 1


# ------------------------------------------------------------------ orb

def rules_from(args):
    cfg = load_risk_config()  # fails closed unless PAPER_MODE=true and LIVE_ORDERS_ENABLED=false
    return ORBRules(stop=args.stop, target_r=args.target_r, slippage_bps=args.slippage_bps,
                    allow_short=not args.long_only, capital_inr=cfg.starting_capital_inr,
                    risk_pct=cfg.risk_per_trade_pct,
                    no_entries_after=datetime.strptime(args.no_entries_after, "%H:%M").time(),
                    flat_by=datetime.strptime(args.flat_by, "%H:%M").time()), cfg


def cmd_orb(args, feed):
    rules, cfg = rules_from(args)
    symbols = load_symbols(args.symbols, args.universe_file)
    data, failed = fetch_all(feed, list(INDICES) + symbols, "5m", 5)
    now = datetime.now(IST)
    days = sorted({d for bars in data.values() for d in group_by_day(bars)})
    if not days:
        print("No 5-minute bars came back.", file=sys.stderr)
        return 1
    day = date.fromisoformat(args.date) if args.date else days[-1]
    at = datetime.strptime(args.at, "%H:%M").time() if args.at else None
    cutoff = datetime.combine(day, at or time(15, 30), tzinfo=IST)
    if cutoff > now:
        cutoff = now
    session_over = now >= datetime.combine(day, time(15, 30), tzinfo=IST)

    index_move = {}
    hits, quiet = [], 0
    for sym, bars in data.items():
        day_bars = group_by_day(bars).get(day, [])
        seen = [b for b in day_bars if b.complete and b.local_timestamp() + timedelta(minutes=5) <= cutoff]
        if sym in INDICES:
            if seen:
                index_move[sym] = round(pct(seen[-1].close, day_bars[0].open), 2)
            continue
        if len(seen) < 4:
            continue
        found = first_signal(sym, seen, rules)
        if not found:
            quiet += 1
            continue
        sig, _ = found
        trade = simulate_day(sym, day_bars, rules) if session_over and not at else None
        hits.append({
            "symbol": sym, "side": sig.side, "signal_bar_close": (sig.timestamp + timedelta(minutes=5)).strftime("%H:%M"),
            "close": round(sig.entry_reference, 2), "range_high": sig.opening_range_high,
            "range_low": sig.opening_range_low,
            "beyond_pct": round(pct(sig.entry_reference, sig.opening_range_high) if sig.side == "LONG"
                                else pct(sig.opening_range_low, sig.entry_reference), 2),
            "range_pct": round(pct(sig.opening_range_high, sig.opening_range_low), 2),
            "day_chg_pct": round(pct(seen[-1].close, day_bars[0].open), 2),
            "outcome": trade.to_dict() if trade else None,
        })
    hits.sort(key=lambda h: (h["signal_bar_close"], h["symbol"]))
    payload = {"mode": "orb", "feed": feed.name, "day": day.isoformat(), "cut_at": cutoff.strftime("%H:%M"),
               "session_over": session_over, "indices": index_move, "rules": {k: str(v) for k, v in vars(rules).items()},
               "hits": hits, "no_signal": quiet, "failed": failed}

    if args.record:
        from paper.ledger import PaperLedger
        ledger = PaperLedger(os.getenv("PAPER_LEDGER_PATH", "data/paper_ledger.sqlite3"))
        recorded = 0
        for h in hits[: cfg.max_trades_per_day]:
            o = h["outcome"]
            side = "BUY" if h["side"] == "LONG" else "SELL"
            qty = o["qty"] if o else 1
            recorded += ledger.record_fill("orb:%s:%s:entry" % (day, h["symbol"]), h["symbol"], side, qty, h["close"])
            if o:
                ledger.record_fill("orb:%s:%s:exit" % (day, h["symbol"]), h["symbol"],
                                   "SELL" if side == "BUY" else "BUY", qty, o["exit"])
        payload["paper_recorded"] = recorded

    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print("Opening-range breakouts, %s up to %s IST (%s feed). Range 09:15-09:30, 5-minute closes."
              % (day, cutoff.strftime("%H:%M"), feed.name))
        print("  Indices from the open: " + ", ".join("%s %+.2f%%" % kv for kv in index_move.items()))
        print("  %d breakouts, %d without one, %d failed\n" % (len(hits), quiet, len(failed)))
        print("  %-11s %-5s %5s %9s %9s %9s %6s %6s  %s" % ("symbol", "side", "bar", "close", "OR high", "OR low",
                                                         "past%", "day%", "how it played out" if hits and hits[0]["outcome"] else ""))
        for h in hits:
            o = h["outcome"]
            how = ("%s at %s %.2f, %+.2fR net, INR %+.0f on %d sh" % (o["outcome"], o["exit_time"], o["exit"],
                                                                       o["r_net"], o["net_inr"], o["qty"])) if o else ""
            print("  %-11s %-5s %5s %9.2f %9.2f %9.2f %6.2f %+6.2f  %s" % (
                h["symbol"], h["side"], h["signal_bar_close"], h["close"], h["range_high"], h["range_low"],
                h["beyond_pct"], h["day_chg_pct"], how))
        done = [h["outcome"] for h in hits if h["outcome"]]
        if done:
            from india.backtest import Trade
            s = summarize([Trade(**o) for o in done])
            print("\n  If every signal was taken: %d trades, win %.1f%%, avg %+.2fR net, INR %+.0f after INR %.0f costs"
                  % (s["trades"], s["win_rate"], s["avg_r_net"], s["net_inr"], s["costs_inr"]))
        if "paper_recorded" in payload:
            print("  Paper ledger: %d new simulated entries recorded" % payload["paper_recorded"])
    write_out("orb", payload, args)
    return 0 if hits else 1


# ------------------------------------------------------------------ backtest

def cmd_backtest(args, feed):
    rules, cfg = rules_from(args)
    symbols = load_symbols(args.symbols, args.universe_file)
    data, failed = fetch_all(feed, symbols, "5m", args.days)
    trades = []
    sessions = set()
    for sym, bars in data.items():
        for day, day_bars in group_by_day(bars).items():
            sessions.add(day)
            t = simulate_day(sym, day_bars, rules)
            if t:
                trades.append(t)
    trades.sort(key=lambda t: (t.day, t.entry_time, t.symbol))
    taken = portfolio(trades, cfg.max_trades_per_day)

    def bucket(t):
        h, m = map(int, t.entry_time.split(":"))
        return "09:35-10:00" if h * 60 + m <= 600 else "10:05-11:00" if h * 60 + m <= 660 else "after 11:00"
    groups = {
        "all signals": trades, "capped account (first %d a day)" % cfg.max_trades_per_day: taken,
        "long": [t for t in trades if t.side == "LONG"], "short": [t for t in trades if t.side == "SHORT"],
    }
    for b in ("09:35-10:00", "10:05-11:00", "after 11:00"):
        groups["entry " + b] = [t for t in trades if bucket(t) == b]
    by_symbol = {}
    for t in trades:
        by_symbol.setdefault(t.symbol, []).append(t)
    sym_stats = sorted(((s, summarize(ts)) for s, ts in by_symbol.items()), key=lambda kv: -kv[1]["net_inr"])
    payload = {"mode": "backtest", "feed": feed.name, "sessions": len(sessions),
               "from": min(sessions).isoformat() if sessions else None,
               "to": max(sessions).isoformat() if sessions else None,
               "rules": {k: str(v) for k, v in vars(rules).items()},
               "groups": {k: summarize(v) for k, v in groups.items()},
               "by_symbol": dict(sym_stats), "trades": [t.to_dict() for t in trades], "failed": failed}
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print("ORB replay, %d sessions %s to %s, %d symbols (%s feed)" % (
            len(sessions), payload["from"], payload["to"], len(data), feed.name))
        print("  stop %s, target %.1fR, entries until %s, flat by %s, slippage %.1f bps a side, %s"
              % (rules.stop, rules.target_r, rules.no_entries_after.strftime("%H:%M"), rules.flat_by.strftime("%H:%M"),
                 rules.slippage_bps, "long and short" if rules.allow_short else "long only"))
        print("  INR %.0f capital, %.2f%% risk a trade, Zerodha intraday charges\n" % (rules.capital_inr, rules.risk_pct))
        print("  %-30s %6s %6s %5s %5s %5s %7s %7s %10s %9s %5s %9s" % (
            "group", "trades", "win%", "tgt", "stop", "flat", "R gross", "R net", "net INR", "costs", "PF", "max DD"))
        for k, v in payload["groups"].items():
            if not v.get("trades"):
                continue
            print("  %-30s %6d %6.1f %5d %5d %5d %+7.3f %+7.3f %10.0f %9.0f %5s %9.0f" % (
                k, v["trades"], v["win_rate"], v["targets"], v["stops"], v["flats"], v["avg_r_gross"],
                v["avg_r_net"], v["net_inr"], v["costs_inr"], v["profit_factor"], v["max_drawdown_inr"]))
        if sym_stats:
            print("\n  Best symbols:  " + ", ".join("%s %+.0f (%d)" % (s, v["net_inr"], v["trades"]) for s, v in sym_stats[:6]))
            print("  Worst symbols: " + ", ".join("%s %+.0f (%d)" % (s, v["net_inr"], v["trades"]) for s, v in sym_stats[-6:]))
        if failed:
            print("  Failed: %s" % ", ".join(failed))
    write_out("backtest", payload, args)
    return 0 if trades else 1


# ------------------------------------------------------------------ research

def cmd_research(args, feed):
    from india.research import load_history, walk_forward
    base, _ = rules_from(args)
    hist, failed = load_history(feed, fetch_all, load_symbols(args.symbols, args.universe_file), args.days)
    wf = walk_forward(hist, base)
    payload = {k: v for k, v in wf.items()}
    for row in [payload["baseline"]] + payload["top"]:
        row["rules"] = {k: str(v) for k, v in vars(row["rules"]).items()}
    payload.update({"mode": "research", "feed": feed.name, "failed": failed})
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print("Walk-forward: %d variants scored on %d older sessions (%s to %s), %d had 30+ trades."
              % (wf["variants_tried"], wf["train"][2], wf["train"][0], wf["train"][1], wf["qualified"]))
        print("The best five are then scored on %d newer sessions they never saw (%s to %s).\n"
              % (wf["test"][2], wf["test"][0], wf["test"][1]))
        print("  %-58s | %-27s | %-27s" % ("rule", "train: n  win%  R net", "test: n  win%  R net   INR"))
        for row in [wf["baseline"]] + wf["top"]:
            tr, te = row["train"], row["test"]
            print("  %-58s | %5d %5.1f %+7.3f        | %5d %5.1f %+7.3f %7.0f" % (
                row["rule"], tr.get("trades", 0), tr.get("win_rate", 0), tr.get("avg_r_net", 0),
                te.get("trades", 0), te.get("win_rate", 0), te.get("avg_r_net", 0), te.get("net_inr", 0)))
        print("\n  First row is the plain rule you asked for, for comparison.")
    write_out("research", payload, args)
    os.makedirs("journal", exist_ok=True)
    with open(os.path.join("journal", "india-research.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1, default=str)
    return 0


# ------------------------------------------------------------------ journal

RESEARCH_PATH = os.path.join("journal", "india-research.json")


def _stamp_news(marks, now):
    """Stamp each new mark with its stock's news score at marking time (the forward test of news)."""
    from india import news as N
    from india.universe import NAMES
    syms = sorted({m["symbol"] for m in marks})
    scores = N.stock_scores(syms, NAMES, hours=48, now=now)
    for m in marks:
        v = scores.get(m["symbol"], {})
        m["news"] = v.get("score", 0.0)
        m["news_top"] = (v.get("top") or {}).get("title")
        m["news_against"] = N.against(m["side"], m["news"])


def cmd_journal(args, feed):
    """mark | resolve | replay | report: the paper forward test."""
    from dataclasses import replace
    from india import journal as J
    from india.report import build
    from india.research import load_history
    action = args.action or "report"
    if action not in ("mark", "resolve", "replay", "report"):
        raise ValueError("journal wants mark, resolve, replay or report")
    base, cfg = rules_from(args)
    rules = J.rules_for_preset(args.preset, base)
    path = args.journal or J.JOURNAL_PATH
    doc = J.load(path)
    champ = None
    if args.preset == "lab":
        from india.intraday_lab import load_champion
        champ = load_champion()
        if champ is None:
            raise ValueError("the lab preset needs a strategy lab run first: nse.py strategies")
        from india.setups import to_json
        doc.setdefault("rules", {})["lab"] = {"spec": to_json(champ["spec"]), "rule": champ["rule"],
                                              "promoted": champ["promoted"], "lab_run": champ["generated"]}
    else:
        doc.setdefault("rules", {})[args.preset] = {k: str(v) for k, v in vars(rules).items()}
    symbols = load_symbols(args.symbols, args.universe_file)
    days_needed = 5
    if action == "replay":
        days_needed = args.sessions + 3
    elif action == "report":
        open_days = [m["day"] for m in doc["marks"] if m["preset"] == args.preset]
        if open_days:
            days_needed = min(60, (date.today() - date.fromisoformat(min(open_days))).days + 3)
    hist, failed = load_history(feed, fetch_all, symbols, days_needed)
    now = datetime.now(IST)
    rules_of = lambda preset: J.rules_for_preset(preset, base)
    lines = []
    if action == "mark":
        today = now.date()
        if today not in hist.sessions:
            print("No NSE session today (%s): nothing to mark." % today)
            return 1
        if champ:
            added = J.mark_day_spec(doc, hist, today, champ["spec"], "lab", "live", now, cfg.max_trades_per_day,
                                    feed.name, champ["promoted"])
            lines.append("Lab pick (%s): %s" % ("PROMOTED" if champ["promoted"] else "challenger, not promoted",
                                                 champ["rule"]))
        else:
            added = J.mark_day(doc, hist, today, rules, args.preset, "live", now, cfg.max_trades_per_day, feed.name)
        if added and not args.no_news:
            _stamp_news(added, now)
        lines.append("Marked %d new setups at %s IST:" % (len(added), now.strftime("%H:%M")))
        for m in added:
            lines.append("  %-11s %-10s at %s  entry %s  stop %s  target %s  %d sh%s%s" % (
                m["symbol"], m["action"], m["signal_bar_close"], m["entry"], m["stop"], m["target"], m["qty"],
                "" if m["within_limit"] else "  (over the 5-a-day limit)",
                "  NEWS AGAINST: " + (m.get("news_top") or "") if m.get("news_against") else ""))
    elif action == "replay":
        days = hist.sessions[-args.sessions:]
        for d in days:
            close = datetime.combine(d, time(15, 30), tzinfo=IST)
            if close > now:
                continue
            if champ:
                added = J.mark_day_spec(doc, hist, d, champ["spec"], "lab", "replay", close, cfg.max_trades_per_day,
                                        feed.name, champ["promoted"])
            else:
                added = J.mark_day(doc, hist, d, rules, args.preset, "replay", close, cfg.max_trades_per_day, feed.name)
            lines.append("Replayed %s: %d marks" % (d, len(added)))
    if action in ("resolve", "replay", "report"):
        settled = J.resolve(doc, hist, rules_of, now)
        if settled:
            lines.append("Settled %d marks:" % len(settled))
            for m in settled:
                lines.append("  %s %-11s %-10s %s -> %s at %s %s  net INR %+.0f (%+.2fR)" % (
                    m["day"], m["symbol"], m["action"], m["entry"], m["outcome"], m["exit_time"], m["exit"],
                    m["net_inr"], m["r_net"]))
    J.save(doc, path)
    board = J.scoreboard([m for m in doc["marks"] if m["preset"] == args.preset])
    from india.news import effect
    ne = effect([m for m in doc["marks"] if m["preset"] == args.preset and m["mode"] == "live"])
    if any(v["trades"] for v in ne.values()):
        lines.append("News factor so far (live marks): " + "; ".join(
            "%s %d trades INR %+.0f%s" % (k, v["trades"], v["net_inr"], " (%+.3fR)" % v["avg_r"] if v["avg_r"] is not None else "")
            for k, v in ne.items()))
    research = None
    if os.path.exists(RESEARCH_PATH):
        with open(RESEARCH_PATH, encoding="utf-8") as fh:
            research = json.load(fh)
    report_path = None
    if args.preset != "lab":          # the HTML report is written for the ORB presets
        page = build(doc, hist, now, research, args.preset, feed.name)
        report_path = args.report or os.path.join("journal", "india-report.html")
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(page)
    if args.json:
        print(json.dumps({"scoreboard": board, "report": report_path, "failed": failed}, indent=2))
    else:
        print("\n".join(lines))
        for k, v in board.items():
            if v.get("trades"):
                print("  %-22s %3d trades over %d days, win %.1f%%, %d targets / %d stops / %d flat, net INR %+.0f, %+.3fR avg"
                      % (k, v["trades"], v["days"], v["win_rate"], v["targets"], v["stops"], v["flats"],
                         v["net_inr"], v["avg_r_net"]))
        print("Journal %s%s" % (path, ", report %s" % report_path if report_path else ""))
    return 0


# ------------------------------------------------------------------ stock groups

def cmd_groups(args, feed):
    """Profile the universe and your holdings by character and news activity; group them; watch rules."""
    from datetime import date as _date
    from india import lab as L
    from india import profile as PR
    from india import portfolio as P
    from india.research import INDEX
    from india.universe import NAMES
    symbols = load_symbols(args.symbols, args.universe_file)
    prep = lambda b: L.clean(sorted([x for x in b if x.complete], key=lambda x: x.local_timestamp()))
    data, failed = fetch_all(feed, symbols + [INDEX], "1d", 1500)
    idx = prep(data.pop(INDEX, []))
    hist = {s_: prep(b) for s_, b in data.items()}
    holdings, hold_hist = [], {}
    if os.path.exists(args.holdings or P.HOLDINGS_PATH):
        holdings = [h for h in P.load_holdings(args.holdings or P.HOLDINGS_PATH) if h["kind"] == "stock"]
        hold_hist = {h["symbol"]: prep(b) for h, b, e in _holding_history(feed, holdings, days=1500) if b}
    until = max(b[-1].local_timestamp().date() for b in list(hist.values()) + list(hold_hist.values()) if b)
    since = _date(until.year - 4, until.month, min(until.day, 28))
    counts = None
    if args.with_news:
        from india import news as N
        from india.universe import names_from_file
        file_names = names_from_file(args.universe_file) if args.universe_file else {}
        names = {**file_names, **NAMES, **{h["symbol"]: h["name"] for h in holdings}}
        sc = N.stock_scores(sorted(set(hist) | set(hold_hist)), names, hours=168)
        counts = {s_: v["headlines"] for s_, v in sc.items()}
    uni = PR.build_groups(hist, idx, since, until, counts)
    uni.update(generated=datetime.now(IST).isoformat(timespec="minutes"), feed=feed.name, failed=failed)
    mine = PR.build_groups(hold_hist, idx, since, until, counts) if hold_hist else None
    if not args.no_write:
        with open(os.path.join("journal", "india-groups.json"), "w", encoding="utf-8") as fh:
            json.dump(uni, fh, indent=1, default=str)
        if mine:
            with open(os.path.join("portfolio", "groups.json"), "w", encoding="utf-8") as fh:
                json.dump(mine, fh, indent=1, default=str)
    if args.json:
        print(json.dumps({"universe": uni, "holdings": mine}, indent=1, default=str))
        return 0
    print("Stock groups by character, %s to %s (%s feed). Rules are paper watches, not advice." % (since, until, feed.name))
    for label, doc, names in (("Your holdings", mine, {h["symbol"]: h["name"] for h in holdings}), ("Universe", uni, NAMES)):
        if not doc:
            continue
        print("%s:" % label)
        for grp in ("trending", "neutral", "reverting"):
            syms = doc["groups"].get(grp, [])
            if not syms:
                continue
            fam = PR.GROUP_RULE[grp][2]
            st = doc["stocks"]
            beat = sum(1 for x in syms if st[x]["rule_ret_pct"] > st[x]["hold_ret_pct"])
            print("  %-9s %2d stocks (rule beat holding on %d; cut the drawdown on %d). Watch: %s" % (
                grp, len(syms), beat, sum(1 for x in syms if st[x]["rule_dd_pct"] < st[x]["hold_dd_pct"]), fam))
            print("            " + ", ".join(x + ("*" if st[x]["news_active"] else "") for x in syms))
        print("  * news-active (7.5+ shock days a year%s): %s" % (
            " or 20+ headlines a week" if counts else "", ", ".join(doc["news_active"]) or "none"))
    if mine:
        alerts = PR.watch_alerts(mine, hold_hist, {h["symbol"]: h["name"] for h in holdings})
        print("Group watch signals on the latest close:" if alerts else "No group watch signals on the latest close.")
        for a_ in alerts:
            print("  - " + a_)
    return 0


# ------------------------------------------------------------------ intraday strategy lab

def cmd_strategies(args, feed):
    """Run every intraday setup family on NIFTY 50 history, walk-forward, pick the champion."""
    from india import intraday_lab as IL
    from india.research import INDEX
    symbols = load_symbols(args.symbols, args.universe_file)
    days = args.days
    if feed.name == "yahoo" and days > 60:
        days = 60
    intraday, failed = fetch_all(feed, symbols + [INDEX], "5m", days)
    if feed.name != "yahoo" and len(intraday) < len(symbols) // 2 and days > 60:
        # an older backend serves 60 days only: fall back rather than fail
        days = 60
        intraday, failed = fetch_all(feed, symbols + [INDEX], "5m", days)
    daily, failed_d = fetch_all(feed, symbols + [INDEX], "1d", days + 120)
    failed.update(failed_d)
    idx_i, idx_d = intraday.pop(INDEX, []), daily.pop(INDEX, [])
    now = datetime.now(IST)
    blocks = args.blocks or (4 if days > 120 else 3)
    doc = IL.run_lab(intraday, daily, idx_i, idx_d, blocks, workers=4, feed=feed.name,
                     generated=now.isoformat(timespec="minutes"))
    doc["failed"] = failed
    doc["days_requested"] = days
    entry = None
    if not args.no_write:
        IL.save_lab(doc)
        from india import journal as J
        entry = IL.record_run(doc, J.load())
    if args.json:
        print(json.dumps(doc, indent=1, default=str))
        return 0
    ch = doc["champion"]
    print("Intraday strategy lab: %d variants of %d setup families, %d stocks, %d sessions (%s to %s), %s feed" % (
        doc["variants"], len(ch["best_by_family"]), doc["symbols"], doc["days"], doc["from"], doc["to"], feed.name))
    print("Walk-forward (pick the best on earlier blocks, score it on the next one it never saw):")
    for f in doc["folds"]:
        te = f["test_stats"]
        print("  test %s..%s: picked %s -> %d trades, INR %+.0f, %+.3fR" % (
            f["test"][0], f["test"][1], f["rule"], te["trades"], te["net"], te["avg_r"] or 0))
    o = doc["oos"]
    print("  joined unseen record: %d trades, INR %+.0f, %+.3fR a trade (gross %+.3fR), costs INR %.0f" % (
        o["trades"], o["net"], o["avg_r"] or 0, o.get("avg_r_gross") or 0, o.get("costs") or 0))
    print("Champion: %s" % ch["rule"])
    print("  %s: %s" % ("PROMOTED to the lab paper marks" if ch["promoted"] else "NOT promoted (paper challenger only)",
                         ch["reason"]))
    print("Best of each family on all sessions (in-sample, for learning, not for belief):")
    for r in ch["best_by_family"]:
        a = r["all"]
        print("  %-14s %+.3fR %4d trades INR %+7.0f  up in %d/%d blocks  %s" % (
            r["family"], a["avg_r"] or 0, a["trades"], a["net"], r["blocks_positive"], r["blocks"], r["rule"]))
    fwd = (entry or {}).get("forward_of_previous_pick")
    if fwd:
        print("Last run's pick, traded forward in the live paper marks since %s: %d trades, INR %+.0f%s" % (
            fwd["since"], fwd["trades"], fwd["net_inr"], ", %+.3fR a trade" % fwd["avg_r"] if fwd["avg_r"] is not None else ""))
    if not args.no_write:
        print("Saved %s and %s" % (IL.LAB_PATH, IL.HISTORY_PATH))
    return 0


# ------------------------------------------------------------------ news

def _holding_history(feed, holdings, days=260):
    from india.feeds import parse_yahoo_chart, _yahoo_chart
    yrange = "10y" if days > 1240 else "5y" if days > 490 else "2y"
    def one(h):
        try:
            if h.get("yahoo"):
                return h, parse_yahoo_chart(_yahoo_chart(h["yahoo"], yrange, "1d"), "1d")[-(days + 11):], None
            return h, feed.bars(h["symbol"], "1d", days), None
        except (FeedError, ValueError) as e:
            return h, None, str(e)
    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(one, holdings))


def _lab_gate_stats(lab_doc):
    """The confidence gate reads the breakout rule's backtest (portfolio lab). Your holdings are partly
    survivors of a big run, so the rule must also hold up on NIFTY 50: the weaker of the two counts."""
    rows = [r for key in ("holdings", "nifty50") for r in (lab_doc or {}).get(key, [])
            if r["strategy"] == "breakout_up" and r["trades"]]
    if len(rows) < 2:
        return {}
    return {"breakout_up": {"trades": min(r["trades"] for r in rows),
                            "avg_pct": min(r["avg_trade_pct"] for r in rows), "net": None}}


def _portfolio_lab(args, feed, holdings):
    """Score the strategy families on ~5 years of your holdings' daily bars (and NIFTY 50 as a check)."""
    from datetime import date as _date
    from india import lab as L
    from india.universe import load_symbols
    tradable = [h for h in holdings if h["kind"] not in ("debt", "gold")]
    rows = _holding_history(feed, tradable, days=2000)
    hist = {h["symbol"]: L.clean(sorted([b for b in bars if b.complete], key=lambda b: b.local_timestamp()))
            for h, bars, e in rows if bars}
    hist = {s: b for s, b in hist.items() if len(b) >= 600}
    last = max(b[-1].local_timestamp().date() for b in hist.values())
    ready = sorted(b[200].local_timestamp().date() for b in hist.values())   # 200 sessions of warmup
    start = ready[int(len(ready) * 0.8)]                                    # when most holdings are ready
    years = [(max(start, _date(y, 1, 1)), min(_date(y, 12, 31), last)) for y in range(start.year, last.year + 1)]
    doc = {"generated": datetime.now(IST).isoformat(timespec="minutes"), "feed": feed.name,
           "symbols": sorted(hist), "years": [y[0].year for y in years], "from": years[0][0].isoformat(), "to": last.isoformat(),
           "holdings": L.yearly(hist, years), "rolling": L.rolling_pick(hist, years[0][0], years[1:])}
    if not args.no_write:
        n50 = [(s, b) for s, b, e in [(s,) + _safe_bars(feed, s) for s in load_symbols(None)] if b]
        nh = {s: L.clean(sorted([x for x in b if x.complete], key=lambda x: x.local_timestamp())) for s, b in n50}
        doc["nifty50"] = [dict(r, marks=[]) for r in L.yearly({s: b for s, b in nh.items() if len(b) >= 600}, years)]
        os.makedirs("portfolio", exist_ok=True)
        with open(os.path.join("portfolio", "lab.json"), "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, default=str)
        from india import holdings_report as HR
        full = {h["symbol"]: L.clean(sorted([b for b in bars if b.complete], key=lambda b: b.local_timestamp()))
                for h, bars, e in _holding_history(feed, holdings, days=2000) if bars}
        report = args.report or os.path.join("portfolio", "holdings-report.html")
        with open(report, "w", encoding="utf-8") as fh:
            fh.write(HR.build(doc, full, holdings, datetime.now(IST)))
        doc["report"] = report
    if args.json:
        print(json.dumps({k: v for k, v in doc.items()}, indent=2, default=str))
        return 0
    print("Strategy lab on %d holdings, %s feed, %s to %s, years %s (each year from fresh INR 100000, delivery charges)" % (
        len(hist), feed.name, doc["from"], doc["to"], ", ".join(str(y) for y in doc["years"])))
    for label in ("holdings", "nifty50"):
        if label not in doc:
            continue
        print("  %s:" % label)
        for r in doc[label]:
            print("    %-36s %s | total %+6.1f%%, worst drawdown %4.1f%%, %d/%d years up" % (
                r["strategy"] + " " + json.dumps(r["params"]),
                " ".join("%+6.1f" % v["ret_pct"] for v in r["years"].values()),
                r["total_pct"], r["worst_dd_pct"], r["years_positive"], len(r["years"])))
    if doc.get("report"):
        print("  report: " + doc["report"])
    print("  honest walk-forward (pick on earlier years, score on the next):")
    for r in doc["rolling"]:
        print("    %d: picked %s %s -> %+.1f%% (drawdown %.1f%%); holding: %+.1f%% (%.1f%%)" % (
            r["year"], r["picked"], json.dumps(r["params"]), r["ret_pct"], r["max_dd_pct"], r["hold_pct"], r["hold_dd_pct"]))
    return 0


def _safe_bars(feed, sym):
    try:
        return feed.bars(sym, "1d", 2000), None
    except (FeedError, ValueError) as e:
        return None, str(e)


def _holdings_news(holdings, now):
    """News scores for the equity holdings, and an alert for each strong headline not alerted before.
    Kept under portfolio/ (personal): which headlines were already sent."""
    from india import news as N
    eq = [h for h in holdings if h["kind"] not in ("debt", "gold")]
    names = {h["symbol"]: h["name"] for h in eq}
    scores = N.stock_scores([h["symbol"] for h in eq], names, hours=48, now=now)
    seen_path = os.path.join("portfolio", "news-seen.json")
    seen = []
    if os.path.exists(seen_path):
        with open(seen_path, encoding="utf-8") as fh:
            seen = json.load(fh)
    alerts, out = [], {}
    for sym, v in scores.items():
        if not v["headlines"]:
            continue
        out[sym] = dict(v, label=N.label(v["score"]))
        for it in v["items"]:
            key = it["title"].lower()[:70]
            if abs(it["score"]) >= 0.5 and key not in seen:
                seen.append(key)
                alerts.append("NEWS %s on %s (%+.1f): %s" % ("good" if it["score"] > 0 else "bad", names[sym],
                                                             it["score"], it["title"]))
    os.makedirs("portfolio", exist_ok=True)
    with open(seen_path, "w", encoding="utf-8") as fh:
        json.dump(seen[-500:], fh)
    return out, alerts


def cmd_portfolio(args, feed):
    """portfolio check | replay: your holdings, their alerts, and the virtual swing book."""
    from india import portfolio as P
    from india import swing as S
    from india import guard as G
    action = args.action or "check"
    if action not in ("check", "replay", "lab"):
        raise SystemExit("portfolio: use check | replay | lab")
    holdings = P.load_holdings(args.holdings or P.HOLDINGS_PATH)
    if action == "lab":
        return _portfolio_lab(args, feed, holdings)
    rows = _holding_history(feed, holdings)
    failed = {h["symbol"]: e for h, b, e in rows if e}
    rules = S.SwingRules(capital=args.virtual_capital)
    replay_path = os.path.join("portfolio", "replay.json")
    if action == "replay":
        hist = {h["symbol"]: [b for b in bars if b.complete] for h, bars, e in rows if bars and h["kind"] != "debt"}
        book, log = S.replay(holdings, hist, rules)
        last = {s: b[-1].close for s, b in hist.items()}
        m = S.mark_to_market(book, last)
        stats = S.rule_stats(book["closed"])
        bh = S.buy_and_hold(hist, rules.capital)
        first = min(b[60].local_timestamp().date() for b in hist.values() if len(b) > 61)
        payload = {"from": first.isoformat(), "to": max(b[-1].local_timestamp().date() for b in hist.values()).isoformat(),
                   "rules": vars(rules), "summary": m, "by_rule": stats, "buy_and_hold_pnl": bh, "failed": failed}
        with open(replay_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1, default=str)
        if args.json:
            print(json.dumps(payload, indent=2, default=str))
        else:
            print("Virtual swing replay on your holdings, %s to %s, INR %.0f virtual capital (%s feed)" % (
                payload["from"], payload["to"], rules.capital, feed.name))
            print("  %d trades, %d winners, realized INR %+.0f after INR %.0f charges; account INR %+.0f (%+.2f%%)" % (
                m["closed"], m["wins"], m["realized"], m["costs"], m["pnl"], m["pnl_pct"]))
            print("  Same money simply held in these holdings: INR %+.0f" % bh)
            for rule, r in sorted(stats.items(), key=lambda kv: -kv[1]["net"]):
                print("    buy on %-9s %3d trades, avg %+.2f%% a trade, INR %+.0f" % (rule, r["trades"], r["avg_pct"], r["net"]))
        return 0

    # check: today's prices, alerts, and one step of the live virtual book
    now = datetime.now(IST)
    analyses = {}
    for h, bars, e in rows:
        if not bars:
            continue
        a = P.analyse(h, bars)
        last = sorted(bars, key=lambda b: b.local_timestamp())[-1]
        a.update(day_open=last.open, day_high=last.high, day_low=last.low)
        analyses[h["symbol"]] = a
    summary = P.summarize(list(analyses.values()))
    alerts = P.new_alerts(list(analyses.values()), summary, now.date())
    today = now.date().isoformat()
    market_day = any(a["as_of"] == today for a in analyses.values())
    # the strategy lab's choice for live paper use: trend guard + uptrend breakout book (india/guard.py)
    hist = {h["symbol"]: sorted(bars, key=lambda b: b.local_timestamp()) for h, bars, e in rows if bars}
    gbook = G.load() or G.new_book(holdings, today)
    trades, trend_events = [], []
    if market_day:
        if not gbook["start_prices"]:   # start from the last close before today
            gbook["start_prices"] = {s: (b[-2] if b[-1].local_timestamp().date().isoformat() == today else b[-1]).close
                                     for s, b in hist.items() if len(b) > 1}
        trades, trend_events = G.step(gbook, holdings, hist, today, final=args.final)
        G.save(gbook)
    prices = {s: a["price"] for s, a in analyses.items()}
    m = G.mark(gbook, prices)
    alerts = alerts + ["TREND " + text for key, text in trend_events]
    groups_path = os.path.join("portfolio", "groups.json")
    if args.final and os.path.exists(groups_path):
        from india import profile as PR
        with open(groups_path, encoding="utf-8") as fh:
            alerts = alerts + PR.watch_alerts(json.load(fh), hist, {h["symbol"]: h["name"] for h in holdings})
    news = {}
    if not args.no_news:
        news, news_alerts = _holdings_news(holdings, now)
        alerts = alerts + news_alerts
    lab_path = os.path.join("portfolio", "lab.json")
    lab_doc = None
    if os.path.exists(lab_path):
        with open(lab_path, encoding="utf-8") as fh:
            lab_doc = json.load(fh)
    confident = S.confident_rules(_lab_gate_stats(lab_doc), {"closed": [dict(t, why="breakout_up", net_pct=t["net"] / (t["entry"] * t["qty"]) * 100) for t in gbook["breakout"]["closed"]],
                                                            "sessions": gbook["sessions"]}) if lab_doc else []
    groww = []
    from india.news import against
    for line in trades:
        if line.startswith("BREAKOUT BUY") and "breakout_up" in confident:
            sym = line.split()[2] if len(line.split()) > 2 else ""
            warn = ""
            if sym in news and against("BUY", news[sym]["score"]):
                warn = " WARNING: bad news on it: %s" % (news[sym]["top"] or {}).get("title", "")
            groww.append("CONSIDER ON GROWW (you place it, your decision): " + line + warn)
    payload = {"time": now.strftime("%Y-%m-%d %H:%M"), "feed": feed.name, "market_day": market_day,
               "portfolio": summary, "alerts": alerts, "virtual_trades": trades, "virtual_book": m,
               "trend": G.standing(hist, holdings),
               "open_positions": gbook["breakout"]["open"], "confident_rules": confident, "groww_alerts": groww, "failed": failed,
               "news": {s_: {"score": v["score"], "label": v["label"], "top": v["top"]} for s_, v in news.items()}}
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        s_ = summary
        print("Holdings %s IST (%s): value INR %.0f, today INR %+.0f (%+.2f%%), total INR %+.0f (%+.2f%%)" % (
            payload["time"], feed.name, s_["value"], s_["day_pnl"], s_["day_pct"], s_["pnl"], s_["pnl_pct"]))
        print("New alerts:" if alerts else "No new alerts.")
        for a in alerts:
            print("  - " + a)
        print("Shadow books on your real quantities since %s (%d sessions): do-nothing INR %+.0f, trend guard INR %+.0f "
              "(guard minus do-nothing INR %+.0f)" % (m["since"], m["sessions"], m["hold_pnl"], m["guard_pnl"], m["guard_minus_hold"]))
        if m["guard_out"] or m["guard_pending"]:
            print("  guard is out of: %s; next open: %s" % (", ".join(m["guard_out"]) or "-", ", ".join(m["guard_pending"]) or "-"))
        print("Breakout book (paper, INR 100000): INR %+.0f, open %s, %d closed, next open: %s" % (
            m["breakout_pnl"], ", ".join(m["breakout_open"]) or "-", m["breakout_closed"], ", ".join(m["breakout_pending"]) or "-"))
        for t in trades:
            print("  " + t)
        if groww:
            for g in groww:
                print("  >> " + g)
        else:
            print("  No rule has earned real-money alerts yet (needs %d+ backtest trades averaging %.1f%%+ after "
                  "charges and a profitable %d-session paper record)." % (S.CONFIDENCE["min_replay_trades"],
                  S.CONFIDENCE["min_replay_avg_pct"], S.CONFIDENCE["min_live_sessions"]))
        if failed:
            print("Failed: " + ", ".join("%s (%s)" % kv for kv in failed.items()))
    return 0


def cmd_kite_status(args, feed):
    """Is today's Kite login in place on the hosted backend? Prints the login link if not."""
    from india.feeds import RemoteKiteFeed
    remote = RemoteKiteFeed()
    st = remote.status()
    link = remote.base + "/kite/login"
    payload = {"logged_in_today": bool(st.get("logged_in_today")), "login_time": st.get("login_time"), "login_link": link}
    if args.json:
        print(json.dumps(payload, indent=2))
    elif payload["logged_in_today"]:
        print("Kite: logged in today (%s). Using Kite data." % payload["login_time"])
    else:
        print("Kite: not logged in today. Log in on any device: %s" % link)
    return 0 if payload["logged_in_today"] else 1


def cmd_news(args, feed):
    """Headlines per stock, scored good/bad (india/news.py); --log keeps the day's NIFTY 50 scores."""
    from india import news as N
    from india.universe import NAMES, names_from_file
    symbols = load_symbols(args.symbols, args.universe_file)
    names = dict(NAMES)
    if args.news_active:       # add the news-active stocks from the last `groups` run (NIFTY 500)
        gp = os.path.join("journal", "india-groups.json")
        if os.path.exists(gp):
            with open(gp, encoding="utf-8") as fh:
                symbols += [x for x in json.load(fh).get("news_active", []) if x not in symbols]
        if os.path.exists(os.path.join("universe", "nifty500.txt")):
            names = {**names_from_file(os.path.join("universe", "nifty500.txt")), **NAMES}
    now = datetime.now(IST)
    scores = N.stock_scores(symbols, names, hours=args.hours, now=now)
    if args.log and not args.no_write:
        N.log_day(scores, now.date().isoformat())
    items = [dict(i, symbol=s_) for s_, v in scores.items() for i in v["items"]]
    errors = sorted({e.split(":")[0] for v in scores.values() for e in v["errors"]})
    payload = {"mode": "news", "hours": args.hours, "items": items, "sources_failed": errors,
               "scores": {s_: {k: v[k] for k in ("score", "headlines", "scored", "top")} for s_, v in scores.items()}}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        with_news = {s_: v for s_, v in scores.items() if v["headlines"]}
        print("News, last %d hours: %d of %d stocks have headlines%s" % (
            args.hours, len(with_news), len(symbols), "; source unavailable: " + ", ".join(errors) if errors else ""))
        for s_, v in sorted(with_news.items(), key=lambda kv: kv[1]["score"]):
            top = v["top"] or {}
            print("  %-11s %+.2f %-10s %d headlines  %s" % (s_, v["score"], N.label(v["score"]), v["headlines"],
                                                        top.get("title", "")[:90]))
    write_out("news", payload, args)
    return 0

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["daily", "orb", "backtest", "research", "journal", "news", "kite-status", "portfolio",
                                       "strategies", "groups"])
    p.add_argument("action", nargs="?", help="journal: mark | resolve | replay | report; portfolio: check | replay | lab")
    p.add_argument("--holdings", help="portfolio: holdings file (default portfolio/holdings.json)")
    p.add_argument("--virtual-capital", type=float, default=100_000.0, help="portfolio: virtual book size in INR")
    p.add_argument("--final", action="store_true", help="portfolio check: end-of-day run (time exits apply)")
    p.add_argument("--preset", default="aplus", choices=["aplus", "plain", "lab"],
                   help="journal rule; lab = the intraday strategy lab's current pick (nse.py strategies)")
    p.add_argument("--blocks", type=int, help="strategies: walk-forward blocks (default 3 for 60 days, 4 longer)")
    p.add_argument("--sessions", type=int, default=5, help="journal replay: how many past sessions")
    p.add_argument("--journal", help="journal file (default journal/india-paper-journal.json)")
    p.add_argument("--report", help="report file (default journal/india-report.html; portfolio lab: portfolio/holdings-report.html)")
    p.add_argument("--feed", default=os.getenv("INDIA_FEED", "yahoo"), choices=["auto", "yahoo", "kite", "kite-remote"])
    p.add_argument("--symbols")
    p.add_argument("--universe-file")
    p.add_argument("--date", help="YYYY-MM-DD (orb), default the latest session")
    p.add_argument("--at", help="HH:MM IST, cut the clock (orb)")
    p.add_argument("--days", type=int, default=60, help="backtest lookback, Yahoo caps 5m at 60")
    p.add_argument("--stop", choices=["mid", "far"], default="mid")
    p.add_argument("--target-r", type=float, default=1.0)
    p.add_argument("--slippage-bps", type=float, default=2.0)
    p.add_argument("--no-entries-after", default="14:30")
    p.add_argument("--flat-by", default="15:15")
    p.add_argument("--long-only", action="store_true")
    p.add_argument("--hours", type=int, default=24, help="news lookback")
    p.add_argument("--news-active", action="store_true", help="news: also the news-active stocks from journal/india-groups.json")
    p.add_argument("--with-news", action="store_true", help="groups: count each stock's headlines this week (slow)")
    p.add_argument("--log", action="store_true", help="news: keep today's scores in journal/india-news-log.json")
    p.add_argument("--no-news", action="store_true", help="journal mark / portfolio check: skip the news lookup")
    p.add_argument("--show", type=int, default=10)
    p.add_argument("--record", action="store_true", help="orb: log simulated fills to the paper ledger")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-write", action="store_true")
    args = p.parse_args(argv)
    try:
        feed = get_feed(args.feed) if args.command not in ("news", "kite-status") else None
        return {"daily": cmd_daily, "orb": cmd_orb, "backtest": cmd_backtest, "research": cmd_research, "journal": cmd_journal, "news": cmd_news, "kite-status": cmd_kite_status, "portfolio": cmd_portfolio, "strategies": cmd_strategies, "groups": cmd_groups}[args.command](args, feed)
    except (FeedError, ValueError) as e:
        print("Could not run: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
