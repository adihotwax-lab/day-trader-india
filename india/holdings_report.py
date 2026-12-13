"""Holdings strategy report: what the lab found, where each holding's trend stands, and charts
with the trend guard's step-aside / buy-back points. Self-contained HTML (inline SVG + hover).

Personal data: write it under portfolio/ (gitignored), never into the repo.
"""
from __future__ import annotations
import bisect
from datetime import date, datetime

from . import guard as G
from . import lab as L
from .costs import ZERODHA_DELIVERY
from .report import CSS, JS, Scale, esc, fmt_px, inr, nice_ticks, tone

EXTRA_CSS = """
.small{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(520px,100%),1fr));gap:14px}
.legend .tri{width:0;height:0;border-left:6px solid transparent;border-right:6px solid transparent;background:none;border-radius:0}
.legend .tri.up{border-bottom:10px solid var(--good)}.legend .tri.dn{border-top:10px solid var(--critical)}
.legend .dot{width:9px;height:9px;border-radius:50%;border:2px solid var(--text-primary);background:none}
.legend .dash{background:none;border-top:2px dashed var(--text-secondary);height:0}
.chip{display:inline-block;border-radius:999px;padding:0 8px;font-size:12px;font-weight:600}
.chip.up{background:color-mix(in srgb,var(--good) 18%,transparent);color:var(--ink-good)}
.chip.dn{background:color-mix(in srgb,var(--critical) 16%,transparent);color:var(--ink-bad)}
.chip.na{border:1px solid var(--border);color:var(--text-secondary)}
td.l,th.l{text-align:left}
ol.rules li{margin:4px 0}
@media (max-width:640px){.rulecol{display:none}}
"""


def replay_guard(hist: dict, holdings: list[dict], d0: date) -> tuple[dict, dict, list]:
    """Run the live guard code (india/guard.py) day by day from d0 on the holdings' real quantities."""
    days = sorted({b.local_timestamp().date() for bars in hist.values() for b in bars if b.local_timestamp().date() >= d0})
    idx = {s: [b.local_timestamp().date() for b in bars] for s, bars in hist.items()}
    book = G.new_book(holdings, days[0].isoformat())
    log = []
    for d in days:
        hd = {s: bars[:bisect.bisect_right(idx[s], d)] for s, bars in hist.items()}
        hd = {s: b for s, b in hd.items() if b}
        if not book["start_prices"]:
            book["start_prices"] = {s: (b[-2] if b[-1].local_timestamp().date() == d and len(b) > 1 else b[-1]).close
                                    for s, b in hd.items()}
        lines, _ = G.step(book, holdings, hd, d.isoformat(), final=True)
        log += [(d.isoformat(), x) for x in lines if "decides" not in x]
    m = G.mark(book, {s: b[-1].close for s, b in hist.items()})
    return book, m, log


def first_exits(hist: dict, holdings: list[dict], d0: date) -> list[dict]:
    """For each guarded holding: when the 50/200 rule would first have stepped aside after d0, at what
    price, and what staying out since then would have saved (or cost) on the real quantity."""
    out = []
    for h in holdings:
        bars = hist.get(h["symbol"])
        if not bars or len(bars) < 260 or h["kind"] in G.NO_GUARD_KINDS:
            continue
        c = [b.close for b in bars]
        i0 = next((i for i, b in enumerate(bars) if b.local_timestamp().date() >= d0), None)
        if i0 is None:
            continue
        start, now, q = c[i0 - 1], c[-1], h["qty"]
        row = {"symbol": h["symbol"], "qty": q, "start": start, "now": now, "held": (now - start) * q, "exit": None}
        for i in range(i0, len(bars) - 1):
            f, s = L.sma(c, 50, i), L.sma(c, 200, i)
            if f and s and f < s:
                px = bars[i + 1].open * (1 - L.SLIP)
                row["exit"] = {"date": bars[i + 1].local_timestamp().date().isoformat(), "px": px,
                               "saved": (px - now) * q - ZERODHA_DELIVERY.round_trip(0, px * q)}
                break
        out.append(row)
    return sorted(out, key=lambda r: r["held"])


def price_chart(bars, marks, width=560, height=230) -> str:
    """Close with its 50- and 200-day averages; guard marks as triangles, breakout marks as rings."""
    c = [b.close for b in bars]
    n0 = max(0, len(bars) - 500)
    view = list(range(n0, len(bars)))
    s50 = {i: L.sma(c, 50, i) for i in view}
    s200 = {i: L.sma(c, 200, i) for i in view}
    vals = [c[i] for i in view] + [v for v in list(s50.values()) + list(s200.values()) if v]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.06 or 1
    left, right, top, bottom = 6, 58, 10, 20
    pw, ph = width - left - right, height - top - bottom
    y = Scale(lo - pad, hi + pad, top + ph, top)
    n = len(view)
    x = lambda k: left + pw * k / max(1, n - 1)
    out = ['<svg viewBox="0 0 %d %d" role="img">' % (width, height)]
    for t in nice_ticks(lo - pad, hi + pad, 4):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--grid)"/>' % (left, left + pw, y(t), y(t)))
        out.append('<text x="%d" y="%.1f" dy="4">%s</text>' % (left + pw + 5, y(t), fmt_px(t)))
    last_m = None
    for k, i in enumerate(view):
        d = bars[i].local_timestamp().date()
        if (d.year, (d.month - 1) // 6) != last_m:
            last_m = (d.year, (d.month - 1) // 6)
            if k > 15:
                out.append('<text x="%.1f" y="%d" text-anchor="middle">%s</text>' % (x(k), height - 4, d.strftime("%b %Y")))
    def path(series, style):
        pts = ["%.1f,%.1f" % (x(k), y(series[i])) for k, i in enumerate(view) if series[i]]
        return '<polyline points="%s" fill="none" %s stroke-linejoin="round"/>' % (" ".join(pts), style) if pts else ""
    out.append(path({i: s200[i] for i in view}, 'stroke="var(--text-secondary)" stroke-width="1.5" stroke-dasharray="4 3"'))
    out.append(path({i: s50[i] for i in view}, 'stroke="var(--vwap)" stroke-width="1.5"'))
    out.append(path({i: c[i] for i in view}, 'stroke="var(--line)" stroke-width="2"'))
    pos = {bars[i].local_timestamp().date().isoformat(): k for k, i in enumerate(view)}
    for day, side, px, kind, why in marks:
        k = pos.get(day)
        if k is None:
            continue
        cx, cy = x(k), y(px)
        tip = esc("%s %s %s @ %s (%s)" % (day, kind, side, fmt_px(px), why))
        if kind == "guard":
            if side == "SELL":
                pts = "%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (cx - 6, cy - 14, cx + 6, cy - 14, cx, cy - 4)
                out.append('<polygon points="%s" fill="var(--critical)" stroke="var(--surface-2)" data-tip="%s"/>' % (pts, tip))
            else:
                pts = "%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (cx - 6, cy + 14, cx + 6, cy + 14, cx, cy + 4)
                out.append('<polygon points="%s" fill="var(--good)" stroke="var(--surface-2)" data-tip="%s"/>' % (pts, tip))
        else:
            out.append('<circle cx="%.1f" cy="%.1f" r="4.5" fill="none" stroke="var(--%s)" stroke-width="2" data-tip="%s"/>'
                       % (cx, cy, "good" if side == "BUY" else "critical", tip))
    seg = pw / max(1, n - 1)
    step = max(1, n // 160)
    for k in range(0, n, step):
        i = view[k]
        tip = "%s  close %s\n50-day %s  200-day %s" % (bars[i].local_timestamp().date(), fmt_px(c[i]),
                                                     fmt_px(s50[i]) if s50[i] else "-", fmt_px(s200[i]) if s200[i] else "-")
        out.append('<rect class="hit" x="%.1f" y="%d" width="%.1f" height="%d" data-tip="%s"/>' % (
            x(k) - seg * step / 2, top, seg * step, ph, esc(tip)))
    out.append("</svg>")
    return "".join(out)


def _year_table(rows, years, title) -> str:
    h = ["<div class='card scroll'><h3>%s</h3><table><thead><tr><th class='l'>strategy</th><th class='l rulecol'>rule</th>" % esc(title)]
    h += ["<th>%s</th>" % y for y in years]
    h.append("<th>total</th><th>worst fall</th><th>years up</th></tr></thead><tbody>")
    for r in rows:
        h.append("<tr><td class='l' data-tip='%s'><b>%s</b></td><td class='l rulecol' style='white-space:normal;min-width:260px'>%s</td>" % (
            esc(r["rule"]), esc(r["strategy"]), esc(r["rule"])))
        h += ["<td class='%s'>%+.1f%%</td>" % (tone(v["ret_pct"]), v["ret_pct"]) for v in r["years"].values()]
        h.append("<td class='%s'><b>%+.1f%%</b></td><td>%.1f%%</td><td>%d/%d</td></tr>" % (
            tone(r["total_pct"]), r["total_pct"], r["worst_dd_pct"], r["years_positive"], len(r["years"])))
    h.append("</tbody></table></div>")
    return "".join(h)


def build(lab_doc: dict, hist: dict, holdings: list[dict], generated: datetime) -> str:
    this_year = date(generated.year, 1, 1)
    since = date(generated.year - 1, 1, 1)
    _, m_year, _ = replay_guard(hist, holdings, this_year)
    book2, m_two, log2 = replay_guard(hist, holdings, since)
    exits = first_exits(hist, holdings, this_year)
    stand = G.standing(hist, holdings)
    marks = {}
    for t in book2["guard"]["trades"]:
        marks.setdefault(t["symbol"], []).append((t["day"], t["side"], t["px"], "guard", t["why"]))
    for t in book2["breakout"]["closed"]:
        marks.setdefault(t["symbol"], []).append((t["day"], "BUY", t["entry"], "breakout", "close above 55-day high"))
        marks.setdefault(t["symbol"], []).append((t["exit_day"], "SELL", t["exit"], "breakout", "close below 20-day low"))
    for s, p in book2["breakout"]["open"].items():
        marks.setdefault(s, []).append((p["day"], "BUY", p["entry"], "breakout", "close above 55-day high, still open"))
    hold_rows = {r["strategy"]: r for r in lab_doc["holdings"]}
    n50 = {r["strategy"]: r for r in lab_doc.get("nifty50", [])}
    best_timing = max((r for r in lab_doc["holdings"] if r["strategy"] != "hold"), key=lambda r: r["total_pct"])
    down = [s for s in stand if s["trend"] == "down"]
    y = str(generated.year)

    h = []
    h.append("<h1>Simply holding beat every timing rule on your stocks; none would have made %s a profitable year</h1>" % y)
    h.append("<p class='sub'>%d holdings, daily bars %s to %s from %s. Each rule decides at a day's close and trades at the "
             "next open with Zerodha delivery charges. Rules were also checked on all NIFTY 50 stocks, because your holdings are "
             "partly the survivors of a big run. Generated %s IST. Paper only.</p>" % (
                 len(lab_doc["symbols"]), lab_doc["from"], lab_doc["to"], esc(lab_doc["feed"]), generated.strftime("%d %b %Y %H:%M")))
    hy, gy = m_year["hold_pnl"], m_year["guard_pnl"]
    h.append("<div class='tiles'>")
    for k, v, note in (
            ("Your holdings in %s, as held" % y, hy, "today's quantities, from 1 Jan"),
            ("Same, with the 50/200 trend guard", gy, inr(gy - hy) + " vs holding"),
            ("Since Jan %d, as held" % since.year, m_two["hold_pnl"], "today's quantities"),
            ("Since Jan %d, with the guard" % since.year, m_two["guard_pnl"], inr(m_two["guard_pnl"] - m_two["hold_pnl"]) + " vs holding"),
            ("Breakout book since Jan %d" % since.year, m_two["breakout_pnl"], "on ₹1,00,000 virtual cash"),
            ("Holdings in a downtrend now", None, "50-day under 200-day")):
        val = ("%d of %d" % (len(down), len([s for s in stand if s["trend"]]))) if v is None else inr(v)
        h.append("<div class='tile'><div class='k'>%s</div><div class='v %s'>%s</div><div class='note'>%s</div></div>" % (
            esc(k), "" if v is None else tone(v), val, esc(note)))
    h.append("</div>")

    h.append("<h2>What would have worked, year by year</h2>")
    h.append("<p class='sub'>Each year starts from a fresh ₹1,00,000 spread equally across the stocks (rotation moves it "
             "all into the strongest five). Over the whole period, holding made <b class='pos'>%+.0f%%</b>. The best timing "
             "rule, %s, made %+.0f%%, but it was not consistent: picked the honest way below, it lost to holding. Trend rules "
             "(cross, trend) gave up about a quarter of the gain in exchange for smaller falls. Dip-buying lost money after "
             "charges in almost every year.</p>" % (
                 hold_rows["hold"]["total_pct"], esc(best_timing["strategy"]), best_timing["total_pct"]))
    h.append(_year_table(lab_doc["holdings"], lab_doc["years"], "Your holdings"))
    if n50:
        h.append("<div style='height:12px'></div>" + _year_table(lab_doc["nifty50"], lab_doc["years"], "Check: all NIFTY 50 stocks"))
    h.append("<h2>The honest test: choose on the past, judge on the next year</h2>")
    h.append("<p class='sub'>For each year, the rule with the best record on every earlier year was picked, then scored on "
             "the year it never saw. This is how a rule would actually have been used.</p>")
    h.append("<div class='card scroll'><table><thead><tr><th class='l'>year</th><th class='l'>picked</th><th>picked rule</th>"
             "<th>its worst fall</th><th>holding</th><th>holding's worst fall</th></tr></thead><tbody>")
    for r in lab_doc["rolling"]:
        h.append("<tr><td class='l'>%d</td><td class='l'>%s %s</td><td class='%s'>%+.1f%%</td><td>%.1f%%</td>"
                 "<td class='%s'>%+.1f%%</td><td>%.1f%%</td></tr>" % (
                     r["year"], esc(r["picked"]), esc(", ".join("%s %s" % kv for kv in r["params"].items())),
                     tone(r["ret_pct"]), r["ret_pct"], r["max_dd_pct"], tone(r["hold_pct"]), r["hold_pct"], r["hold_dd_pct"]))
    h.append("</tbody></table></div>")

    h.append("<h2>What and when: the trend exit on each holding in %s</h2>" % y)
    h.append("<p class='sub'>The first day the 50/200 rule would have stepped aside after 1 Jan, and what staying out since "
             "then would have saved or cost on your quantity, after sale charges. It caught the long slides (AWL, TMPV, "
             "MAZDOCK), but it also sold names that came back. That is why, overall, it did not beat holding.</p>")
    h.append("<div class='card scroll'><table><thead><tr><th class='l'>holding</th><th class='l'>trend now</th><th>qty</th>"
             "<th>1 Jan</th><th>now</th><th>%s as held</th><th class='l'>rule steps aside</th><th>at</th><th>saved by staying out</th>"
             "</tr></thead><tbody>" % y)
    st_by = {s["symbol"]: s for s in stand}
    for r in exits:
        st = st_by.get(r["symbol"], {})
        chip = ("<span class='chip up'>up</span>" if st.get("trend") == "up" else
                "<span class='chip dn'>down</span>" if st.get("trend") == "down" else "<span class='chip na'>n/a</span>")
        e = r["exit"]
        h.append("<tr><td class='l'><b>%s</b></td><td class='l'>%s</td><td>%d</td><td>%s</td><td>%s</td><td class='%s'>%s</td>"
                 "<td class='l'>%s</td><td>%s</td><td class='%s'>%s</td></tr>" % (
                     esc(r["symbol"]), chip, r["qty"], fmt_px(r["start"]), fmt_px(r["now"]), tone(r["held"]), inr(r["held"]),
                     esc(e["date"]) if e else "never", fmt_px(e["px"]) if e else "", tone(e["saved"]) if e else "",
                     inr(e["saved"]) if e else ""))
    tot_saved = sum(r["exit"]["saved"] for r in exits if r["exit"])
    h.append("<tr><td class='l'><b>all</b></td><td></td><td></td><td></td><td></td><td class='%s'><b>%s</b></td><td></td><td></td>"
             "<td class='%s'><b>%s</b></td></tr>" % (tone(sum(r["held"] for r in exits)), inr(sum(r["held"] for r in exits)),
                                                     tone(tot_saved), inr(tot_saved)))
    h.append("</tbody></table></div><p class='note'>Gold bonds and the gilt fund are left out: the guard never sells them "
             "(gold bonds are tax-free if held to maturity).</p>")

    h.append("<h2>Each holding: trend and the marked points since Jan %d</h2>" % since.year)
    h.append("<div class='legend'><span><i style='background:var(--line)'></i>close</span>"
             "<span><i style='background:var(--vwap)'></i>50-day average</span>"
             "<span><i class='dash'></i>200-day average</span>"
             "<span><i class='tri dn'></i>guard steps aside (sell)</span><span><i class='tri up'></i>guard buys back</span>"
             "<span><i class='dot'></i>breakout book buy / sell</span></div>")
    h.append("<div class='small'>")
    order = sorted(holdings, key=lambda x: (st_by.get(x["symbol"], {}).get("trend") != "down", x["symbol"]))
    for hd in order:
        s = hd["symbol"]
        bars = hist.get(s)
        if not bars or len(bars) < 30:
            continue
        st = st_by.get(s, {})
        chip = ("<span class='chip up'>uptrend</span>" if st.get("trend") == "up" else
                "<span class='chip dn'>downtrend</span>" if st.get("trend") == "down" else "<span class='chip na'>too new</span>")
        meta = "close %s" % fmt_px(bars[-1].close)
        if st.get("sma50"):
            meta += " · 50-day %s · 200-day %s" % (fmt_px(st["sma50"]), fmt_px(st["sma200"]))
        h.append("<div class='card'><h3>%s %s</h3><div class='meta'>%s · you hold %s</div>%s</div>" % (
            esc(s), chip, meta, hd["qty"], price_chart(bars, marks.get(s, []))))
    h.append("</div>")

    h.append("<h2>What runs this week</h2><ol class='rules'>"
             "<li><b>Trend alerts</b> on your holdings: only when a 50-day average crosses its 200-day (up or down), or a "
             "holding in an uptrend closes above its 55-day high. No more 52-week-high or 50-day alerts as trade signals: "
             "the earlier swing replay lost ₹24,060 on them.</li>"
             "<li><b>Two shadow books at your real quantities</b>: <i>do nothing</i> and <i>the trend guard</i>. Decided after "
             "the close, filled at the next open. Reported at 15:43 every day.</li>"
             "<li><b>Breakout book</b>: ₹1,00,000 virtual cash, buys a close above the 55-day high while the 50-day is above the "
             "200-day, sells a close below the 20-day low.</li>"
             "<li><b>Groww alerts</b> only when the breakout rule passes the gate: 30+ backtest trades averaging 0.3%%+ after "
             "charges on <i>both</i> your holdings and NIFTY 50, plus a profitable 10-session paper record. Today it fails "
             "on NIFTY 50 (%s a trade), so expect no Groww alerts this week.</li></ol>" % (
                 ("%+.2f%%" % n50["breakout_up"]["avg_trade_pct"]) if n50.get("breakout_up") and n50["breakout_up"]["avg_trade_pct"] is not None else "n/a"))
    h.append("<p class='note'>Paper only: nothing here places an order. Simulated from daily bars; real fills, gaps and taxes "
             "differ (selling also triggers capital-gains tax, which is not included). Shadow books use today's quantities for "
             "the whole period. Past results do not promise future ones. Not financial advice; you decide.</p>")
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Holdings strategy lab</title>"
            "<meta name='claude:search' content='A strategy report on a personal stock portfolio: year-by-year results of trend, "
            "breakout, dip-buying, trailing-stop and rotation rules against buy-and-hold, a walk-forward test, when a trend exit "
            "would have sold each holding, and price charts with 50 and 200 day averages and marked buy and sell points.'>"
            "<link rel='preconnect' href='https://fonts.googleapis.com'><link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
            "<link href='https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;600&family=Sofia+Sans+Condensed:wght@700;800&display=swap' rel='stylesheet'>"
            "<style>%s%s</style></head><body><div class='viz-root'><div class='wrap'>%s</div>"
            "<div id='tip' role='tooltip'></div></div><script>%s</script></body></html>" % (CSS, EXTRA_CSS, "".join(h), JS))
