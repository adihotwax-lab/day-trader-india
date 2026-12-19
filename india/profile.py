"""Stock profiles and strategy groups: which kind of strategy suits which stock, checked honestly.

For each stock, on daily bars:
  * character: yearly volatility, beta to NIFTY 50, lag-1 autocorrelation and the 10-day
    variance ratio (above 1: moves tend to continue, a trender; below 1: they reverse);
  * shock days, a price-and-volume stand-in for news days (there is no free archive of
    past headlines): a move of at least 3 % and 2.5 daily standard deviations on 2x normal
    volume. How often they happen, and what the stock did over the next 5 sessions
    (continued the shock's way, or gave it back);
  * strategy fit: every daily family in india/lab.py on this stock alone, INR 1 lakh,
    delivery charges, decide at the close and fill at the next open.

Grouping is where backtests fool people: among many stocks and strategies something always
looks perfect by luck. So `fit_groups` picks each stock's best family on the train years
only, then scores those picks on the later test years and compares them with two plain
alternatives: hold every stock, and the one family that was best across all stocks. A
group earns trust only if per-stock picks beat both on the test years.
"""
from __future__ import annotations
from datetime import date
from math import sqrt

from . import lab as L

FAMILIES = [
    ("hold", {}), ("trend", {"n": 200, "band": 0.02}), ("cross", {"f": 50, "s": 200}),
    ("breakout", {"entry": 55, "exit": 20}), ("supertrend", {"n": 10, "mult": 3.0}), ("trail", {"pct": 20}),
    ("high52", {"exit": 50}), ("nr7", {"trend": 1}), ("boll", {"k": 2.0, "max_days": 10}), ("dip", {"th": 5}),
]
# what each family says about the stock, for the group names
KIND = {"hold": "steady compounder (hold)", "trend": "trender (200-day trend)", "cross": "trender (50/200 cross)",
        "breakout": "breakout runner (55-day high)", "supertrend": "swing trender (Supertrend)",
        "trail": "trender (20% trailing stop)", "high52": "breakout runner (52-week high)",
        "nr7": "squeeze breakout (NR7)", "boll": "mean reverter (Bollinger)", "dip": "mean reverter (dip buy)"}
SHOCK_MIN = 0.03


def _closes(bars, d0=None, d1=None):
    return [b for b in bars if (d0 is None or b.local_timestamp().date() >= d0)
            and (d1 is None or b.local_timestamp().date() <= d1)]


def character(bars: list, index_bars: list | None = None) -> dict | None:
    """Volatility, beta, autocorrelation, variance ratio. Needs a year of bars."""
    c = [b.close for b in bars]
    if len(c) < 260:
        return None
    r = [c[i] / c[i - 1] - 1 for i in range(1, len(c))]
    n = len(r)
    m = sum(r) / n
    var = sum((x - m) ** 2 for x in r) / n
    if var <= 0:
        return None
    ac1 = sum((r[i] - m) * (r[i - 1] - m) for i in range(1, n)) / (n * var)
    r10 = [c[i] / c[i - 10] - 1 for i in range(10, len(c))]
    m10 = sum(r10) / len(r10)
    vr10 = (sum((x - m10) ** 2 for x in r10) / len(r10)) / (10 * var)
    beta = None
    if index_bars:
        ic = {b.local_timestamp().date(): b.close for b in index_bars}
        pairs = []
        for i in range(1, len(bars)):
            d, p = bars[i].local_timestamp().date(), bars[i - 1].local_timestamp().date()
            if d in ic and p in ic:
                pairs.append((r[i - 1], ic[d] / ic[p] - 1))
        if len(pairs) > 100:
            mx = sum(x for x, _ in pairs) / len(pairs)
            my = sum(y for _, y in pairs) / len(pairs)
            vy = sum((y - my) ** 2 for _, y in pairs)
            beta = sum((x - mx) * (y - my) for x, y in pairs) / vy if vy else None
    return {"vol_pct": round(sqrt(var * 252) * 100, 1), "ac1": round(ac1, 3), "vr10": round(vr10, 2),
            "beta": round(beta, 2) if beta is not None else None,
            "style": "trending" if vr10 >= 1.1 else "reverting" if vr10 <= 0.9 else "neutral"}


def shocks(bars: list, horizon: int = 5) -> dict:
    """Shock days (a stand-in for news days) and what followed over `horizon` sessions:
    'continue' if the stock kept going the shock's way on average, 'fade' if it gave it back."""
    out = []
    for i in range(21, len(bars) - horizon):
        c0, c1 = bars[i - 1].close, bars[i].close
        move = c1 / c0 - 1
        rets = [bars[j].close / bars[j - 1].close - 1 for j in range(i - 20, i)]
        sd = sqrt(sum(x * x for x in rets) / len(rets))
        vol20 = sum((b.volume or 0) for b in bars[i - 20:i]) / 20
        if abs(move) < max(SHOCK_MIN, 2.5 * sd) or not vol20 or (bars[i].volume or 0) < 2 * vol20:
            continue
        side = 1 if move > 0 else -1
        after = bars[i + horizon].close / c1 - 1
        out.append({"day": bars[i].local_timestamp().date().isoformat(), "move_pct": round(move * 100, 2),
                    "after_pct": round(after * 100, 2), "with_pct": round(side * after * 100, 2)})
    years = max(1e-9, len(bars) / 248)
    if not out:
        return {"per_year": 0.0, "count": 0, "follow_pct": None, "reaction": "none", "events": []}
    follow = sum(e["with_pct"] for e in out) / len(out)
    agree = sum(1 for e in out if e["with_pct"] > 0) / len(out)
    reaction = "continue" if follow > 0.5 and agree > 0.5 else "fade" if follow < -0.5 and agree < 0.5 else "mixed"
    return {"per_year": round(len(out) / years, 1), "count": len(out), "follow_pct": round(follow, 2),
            "agree_pct": round(agree * 100, 1), "reaction": reaction, "events": out[-10:]}


def fit(bars: list, d0: date, d1: date, families=FAMILIES, capital: float = 100_000.0) -> list[dict]:
    """Every family on this one stock over [d0, d1]; score = return minus half the drawdown."""
    out = []
    for name, p in families:
        r = L.evaluate(name, {"X": bars}, d0, d1, capital, p)
        out.append({"family": name, "params": p, "ret_pct": round(r.ret_pct, 2), "max_dd_pct": round(r.max_dd_pct, 2),
                    "trades": r.trades, "score": round(r.ret_pct - 0.5 * r.max_dd_pct, 2)})
    return sorted(out, key=lambda x: -x["score"])


def fit_groups(hist: dict, train: tuple, test: tuple, families=FAMILIES, min_bars: int = 450) -> dict:
    """Pick each stock's family on train, score on test, against hold and the one best family for all."""
    rows = {}
    for sym, bars in hist.items():
        before = _closes(bars, None, train[1])
        if len(before) < min_bars or not _closes(bars, test[0], test[1]):
            continue
        tr = fit(bars, train[0], train[1], families)
        te = {x["family"]: x for x in fit(bars, test[0], test[1], families)}
        rows[sym] = {"train": tr, "test": te, "pick": tr[0]["family"]}
    if not rows:
        return {"stocks": {}, "verdict": "not enough history"}
    fam_names = [f for f, _ in families]
    avg_train = {f: sum(next(x["score"] for x in r["train"] if x["family"] == f) for r in rows.values()) / len(rows)
                 for f in fam_names}
    global_best = max(avg_train, key=avg_train.get)
    n = len(rows)
    def mean(key, fam_of):
        return round(sum(r["test"][fam_of(r)][key] for r in rows.values()) / n, 2)
    per_stock = {"ret_pct": mean("ret_pct", lambda r: r["pick"]), "max_dd_pct": mean("max_dd_pct", lambda r: r["pick"])}
    hold = {"ret_pct": mean("ret_pct", lambda r: "hold"), "max_dd_pct": mean("max_dd_pct", lambda r: "hold")}
    one = {"ret_pct": mean("ret_pct", lambda r: global_best), "max_dd_pct": mean("max_dd_pct", lambda r: global_best)}
    # did the pick stay good? its rank among the families on the test years
    ranks = []
    for r in rows.values():
        order = sorted(r["test"].values(), key=lambda x: -x["score"])
        ranks.append(next(i for i, x in enumerate(order) if x["family"] == r["pick"]) + 1)
    groups = {}
    for sym, r in rows.items():
        groups.setdefault(r["pick"], []).append(sym)
    group_test = {f: {"stocks": sorted(s),
                      "pick_ret_pct": round(sum(rows[x]["test"][f]["ret_pct"] for x in s) / len(s), 2),
                      "hold_ret_pct": round(sum(rows[x]["test"]["hold"]["ret_pct"] for x in s) / len(s), 2)}
                  for f, s in groups.items()}
    beats = per_stock["ret_pct"] > hold["ret_pct"] and per_stock["ret_pct"] > one["ret_pct"]
    return {"train": [train[0].isoformat(), train[1].isoformat()], "test": [test[0].isoformat(), test[1].isoformat()],
            "n": n, "per_stock_pick": per_stock, "hold": hold, "one_family": dict(one, family=global_best),
            "pick_rank_on_test": {"mean": round(sum(ranks) / n, 2), "top3_pct": round(100 * sum(x <= 3 for x in ranks) / n, 1),
                                  "of": len(families)},
            "groups": group_test, "per_stock_beats_both": beats,
            "stocks": {s: {"pick": r["pick"], "train_top3": [x["family"] for x in r["train"][:3]],
                           "test_pick": r["test"][r["pick"]], "test_hold": r["test"]["hold"]} for s, r in rows.items()}}


# What the evidence supports (see trader-india/SKILL.md, Dec 2026, 61 stocks, 2018-26):
#   * a stock's best strategy on past years says nothing about its next years (rank ~ random);
#   * its character does carry over (10-day variance ratio, correlation 0.46 between periods),
#     and trend rules did relatively better on trenders than on reverters; on the NIFTY 500 the
#     carry-over was weaker (0.23) and trend rules beat reversion rules in every group;
#   * how a stock reacted to past shocks did not carry over (17 of 34, a coin flip).
# So groups are built on character and news activity, and each group gets the family that
# suits that character, to be watched in paper, not a per-stock best-in-backtest rule.
GROUP_RULE = {
    "trending": ("breakout_up", {"entry": 55, "exit": 20}, "buy a close above the 55-day high in an uptrend, "
                 "sell a close below the 20-day low"),
    # On the NIFTY 500 (371 stocks, chosen on 2018-22, checked on 2023-26), trend rules beat
    # reversion rules even on "reverting" stocks (+273% vs +12%), so reverters get the trend guard.
    "reverting": ("trend", {"n": 200, "band": 0.02}, "hold while above the 200-day average (2% band), "
                  "step aside below it"),
    "neutral": ("trend", {"n": 200, "band": 0.02}, "hold while above the 200-day average (2% band), "
                "step aside below it"),
}
NEWS_ACTIVE_SHOCKS = 7.5      # shock days a year (top ~10% of the NIFTY 500)
NEWS_ACTIVE_HEADLINES = 20    # company headlines in the news window (top ~10%)


def build_groups(hist: dict, index_bars: list | None, since: date, until: date,
                 headline_counts: dict | None = None) -> dict:
    """Group stocks by character over [since, until] (the last few years) and news activity.
    Each stock also carries how its group's rule did against holding over the same years,
    in-sample: a description, not a promise."""
    out = {}
    for sym, bars in hist.items():
        b = _closes(bars, since, until)
        ch = character(b, index_bars)
        if not ch:
            continue
        sh = shocks(b)
        hl = (headline_counts or {}).get(sym)
        news_active = sh["per_year"] >= NEWS_ACTIVE_SHOCKS or (hl is not None and hl >= NEWS_ACTIVE_HEADLINES)
        fam, params, rule = GROUP_RULE[ch["style"]]
        warm = _closes(bars, None, until)
        r = L.evaluate(fam, {"X": warm}, since, until, 100_000.0, params)
        h = L.evaluate("hold", {"X": warm}, since, until, 100_000.0, {})
        out[sym] = {"group": ch["style"], "news_active": news_active, "character": ch,
                    "shocks_per_year": sh["per_year"], "shock_reaction": sh["reaction"], "headlines": hl,
                    "watch_rule": rule, "family": fam, "params": params,
                    "rule_ret_pct": round(r.ret_pct, 1), "rule_dd_pct": round(r.max_dd_pct, 1),
                    "hold_ret_pct": round(h.ret_pct, 1), "hold_dd_pct": round(h.max_dd_pct, 1)}
    groups = {}
    for sym, v in out.items():
        groups.setdefault(v["group"], []).append(sym)
    return {"since": since.isoformat(), "until": until.isoformat(), "stocks": out,
            "groups": {g: sorted(s) for g, s in groups.items()},
            "news_active": sorted(s for s, v in out.items() if v["news_active"])}


def signal_now(bars: list, family: str, params: dict) -> dict:
    """Replay a lab rule over a stock's bars; its state at the last close and whether that close
    gave a new buy or sell (which would fill at the next open)."""
    fn = L.RULES[family][0]
    c = [x.close for x in bars]
    st = {"in": False, "c": c, "never_in": True}
    event, since = None, None
    for i in range(len(bars)):
        sig = fn(st, bars, i, params)
        event = None
        if sig == "buy" and not st["in"]:
            st.update({"in": True, "peak": bars[i].close, "never_in": False})
            event, since = "buy", bars[i].local_timestamp().date().isoformat()
        elif sig == "sell" and st["in"]:
            st["in"] = False
            st.pop("peak", None)
            event, since = "sell", bars[i].local_timestamp().date().isoformat()
    return {"in": st["in"], "event": event, "since": since,
            "as_of": bars[-1].local_timestamp().date().isoformat() if bars else None}


def watch_alerts(groups: dict, hist: dict, names: dict | None = None) -> list[str]:
    """One line per stock whose group rule fired on the latest close (paper watch, not advice)."""
    out = []
    for sym, v in sorted(groups["stocks"].items()):
        bars = hist.get(sym)
        if not bars:
            continue
        s = signal_now(bars, v["family"], v["params"])
        if s["event"]:
            out.append("GROUP %s (%s%s): the group rule's paper trade would %s at the next open (signal at the %s "
                       "close, %.2f). Rule: %s. Virtual only; your own holding is your call" % (
                (names or {}).get(sym, sym), v["group"], ", news-active" if v["news_active"] else "",
                s["event"].upper(), s["as_of"], bars[-1].close, v["watch_rule"]))
    return out
