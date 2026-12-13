"""Self-contained HTML report: market flow, the marked trades on candle charts, the scoreboard.

No external scripts or fonts: inline SVG plus a few lines of JS for hover tooltips.
"""
from __future__ import annotations
import html
from datetime import date, datetime, time

from .backtest import BAR, vwap
from .market_calendar import IST
from .universe import SECTOR_OF, SECTORS

CSS = """
/* VOICE: a newspaper markets desk, plain and exact. IDEA: a trading journal page with the tape beside it.
   PICTURE: candle charts with the entry and exit marked. COLOUR: white or ink ground, blue up, red down.
   TYPE: Sofia Sans Condensed for headlines and figures, Instrument Sans for text. LAYOUT: finding, tiles, flow, trades, ledger. */
.viz-root{color-scheme:light;--surface-1:#ffffff;--surface-2:#f6f6f4;--border:#e3e3e0;--grid:#ececea;
--text-primary:#191919;--text-secondary:#666666;--up:#257de0;--down:#ec4647;--vwap:#f47230;--band:#e9e9e6;
--good:#0aac23;--critical:#dc3c3d;--ink-good:#006c10;--ink-bad:#b42324;--line:#257de0}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;
--surface-1:#191919;--surface-2:#222221;--border:#333331;--grid:#2a2a29;--text-primary:#efefef;--text-secondary:#9c9c9c;
--up:#338ced;--down:#eb6263;--vwap:#e76624;--band:#2c2c2b;--good:#0aac23;--critical:#dc3c3d;--ink-good:#3fcf55;
--ink-bad:#f07474;--line:#338ced}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-1:#191919;--surface-2:#222221;--border:#333331;
--grid:#2a2a29;--text-primary:#efefef;--text-secondary:#9c9c9c;--up:#338ced;--down:#eb6263;--vwap:#e76624;
--band:#2c2c2b;--good:#0aac23;--critical:#dc3c3d;--ink-good:#3fcf55;--ink-bad:#f07474;--line:#338ced}
*{box-sizing:border-box}
body{margin:0}
.viz-root{background:var(--surface-1);color:var(--text-primary);font:15px/1.5 "Instrument Sans",system-ui,-apple-system,"Segoe UI",sans-serif;
min-height:100vh;padding:28px 20px 60px}
.wrap{max-width:1120px;margin:0 auto}
h1{font:800 clamp(28px,4.4vw,44px)/1.05 "Sofia Sans Condensed",system-ui,sans-serif;margin:0 0 8px;text-wrap:balance}
h2{font:700 22px/1.2 "Sofia Sans Condensed",system-ui,sans-serif;margin:40px 0 6px}
h3{font-size:15px;margin:0}
.sub{color:var(--text-secondary);margin:0 0 14px}
.note{color:var(--text-secondary);font-size:12.5px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:18px 0}
.tile{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.tile .k{color:var(--text-secondary);font-size:12.5px}
.tile .v{font:700 28px/1.15 "Sofia Sans Condensed",system-ui,sans-serif;font-variant-numeric:tabular-nums;white-space:nowrap}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(480px,100%),1fr));gap:16px}
.wrap,.card,.tile{min-width:0}
.card{background:var(--surface-2);border:1px solid var(--border);border-radius:10px;padding:14px}
.card .meta{color:var(--text-secondary);font-size:12.5px;margin:2px 0 6px}
.pos{color:var(--ink-good)} .neg{color:var(--ink-bad)}
.badge{display:inline-block;border:1px solid var(--border);border-radius:999px;padding:0 8px;font-size:12px;
color:var(--text-secondary);margin-left:6px}
svg{display:block;width:100%;height:auto;overflow:visible}
svg text{fill:var(--text-secondary);font-size:11px;font-family:inherit}
svg .lbl{fill:var(--text-primary);font-weight:600}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:13px}
th,td{text-align:right;padding:6px 8px;border-bottom:1px solid var(--border);white-space:nowrap}
th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){text-align:left}
th{color:var(--text-secondary);font-weight:500}
.scroll{overflow-x:auto}
.legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12.5px;color:var(--text-secondary);margin:6px 0 2px}
.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;margin-right:5px}
#tip{position:fixed;pointer-events:none;background:var(--text-primary);color:var(--surface-1);font-size:12px;
padding:6px 8px;border-radius:6px;white-space:pre;opacity:0;transition:opacity .08s;z-index:10;max-width:320px}
.hit{fill:transparent;cursor:crosshair}
.card{overflow-x:auto}
.card svg{min-width:540px}
.div .row{display:grid;grid-template-columns:minmax(90px,160px) 1fr 1fr;align-items:center;gap:0;padding:3px 0}
.div .name{font-weight:600;font-size:13px}
.div .half{display:flex;align-items:center;gap:6px;min-width:0}
.div .l{justify-content:flex-end;border-right:1px solid var(--text-secondary)}
.div .bar{height:16px;border-radius:4px;display:block}
.div .l .bar{border-radius:4px 0 0 4px}.div .r .bar{border-radius:0 4px 4px 0}
.div .up{background:var(--up)}.div .dn{background:var(--down)}
.div .val{font-size:12px;color:var(--text-secondary);white-space:nowrap;font-variant-numeric:tabular-nums}
.nw{white-space:nowrap}
"""

JS = """
(function(){var tip=document.getElementById('tip');
document.addEventListener('mousemove',function(e){var t=e.target.closest('[data-tip]');
if(!t){tip.style.opacity=0;return}tip.textContent=t.getAttribute('data-tip');tip.style.opacity=1;
var x=e.clientX+14,y=e.clientY+14,w=tip.offsetWidth,h=tip.offsetHeight;
if(x+w>innerWidth-8)x=e.clientX-w-14;if(y+h>innerHeight-8)y=e.clientY-h-14;
tip.style.left=x+'px';tip.style.top=y+'px'});})();
"""


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def inr(x: float, sign: bool = True) -> str:
    return ("+" if sign and x > 0 else "−" if x < 0 else "") + "₹" + "{:,.0f}".format(abs(x))


def tone(x: float) -> str:
    return "pos" if x > 0 else "neg" if x < 0 else ""


class Scale:
    def __init__(self, d0, d1, r0, r1):
        self.d0, self.d1, self.r0, self.r1 = d0, d1, r0, r1

    def __call__(self, v):
        if self.d1 == self.d0:
            return (self.r0 + self.r1) / 2
        return self.r0 + (v - self.d0) / (self.d1 - self.d0) * (self.r1 - self.r0)


def nice_ticks(lo, hi, n=4):
    import math
    span = hi - lo or abs(hi) or 1
    step = 10 ** math.floor(math.log10(span / n))
    for m in (1, 2, 2.5, 5, 10):
        if span / (step * m) <= n:
            step *= m
            break
    t = math.ceil(lo / step) * step
    out = []
    while t <= hi + 1e-9:
        out.append(round(t, 6))
        t += step
    return out


def fmt_px(v):
    return "{:,.2f}".format(v) if v < 1000 else "{:,.1f}".format(v)


# ----------------------------------------------------------------- charts

def candle_chart(bars, mark=None, width=520, height=270) -> str:
    """Candles with the opening range, VWAP, and (for a mark) entry, stop, target, exit."""
    bars = [b for b in bars if b.complete]
    if not bars:
        return "<p class='note'>No bars.</p>"
    left, right, top, bottom = 8, 58, 14, 22
    pw, ph = width - left - right, height - top - bottom
    lows = [b.low for b in bars]
    highs = [b.high for b in bars]
    if mark:
        lows += [mark["stop"], mark["target"]]
        highs += [mark["stop"], mark["target"]]
    lo, hi = min(lows), max(highs)
    pad = (hi - lo) * 0.06 or hi * 0.002
    y = Scale(lo - pad, hi + pad, top + ph, top)
    n = len(bars)
    step = pw / max(n, 1)
    x = lambda i: left + step * (i + 0.5)
    bw = max(1.5, min(7.0, step * 0.62))
    out = ['<svg viewBox="0 0 %d %d" role="img" aria-label="5-minute candles">' % (width, height)]
    for t in nice_ticks(lo - pad, hi + pad, 4):
        yy = y(t)
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--grid)"/>' % (left, left + pw, yy, yy))
        out.append('<text x="%d" y="%.1f" dy="4">%s</text>' % (left + pw + 6, yy, fmt_px(t)))
    # opening range band
    or_bars = [i for i, b in enumerate(bars) if b.local_timestamp().time() < time(9, 30)]
    if or_bars:
        rh = mark["range_high"] if mark else max(bars[i].high for i in or_bars)
        rl = mark["range_low"] if mark else min(bars[i].low for i in or_bars)
        out.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="var(--band)" data-tip="%s"/>' % (
            left, y(rh), pw, max(1, y(rl) - y(rh)),
            esc("Opening range 09:15-09:30\nhigh %s  low %s" % (fmt_px(rh), fmt_px(rl)))))
        out.append('<rect x="%d" y="%d" width="%.1f" height="%d" fill="var(--band)" opacity=".6"/>' % (
            left, top, step * len(or_bars), ph))
    # time axis
    for i, b in enumerate(bars):
        t = b.local_timestamp()
        if t.minute == 15 and t.hour in (10, 12, 14) or (t.hour, t.minute) == (9, 15):
            out.append('<text x="%.1f" y="%d" text-anchor="middle">%s</text>' % (x(i), height - 6, t.strftime("%H:%M")))
    # candles
    for i, b in enumerate(bars):
        up = b.close >= b.open
        col = "var(--up)" if up else "var(--down)"
        xx = x(i)
        out.append('<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke="%s" stroke-width="1"/>' % (
            xx, xx, y(b.high), y(b.low), col))
        y0, y1 = y(max(b.open, b.close)), y(min(b.open, b.close))
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="1" fill="%s"/>' % (
            xx - bw / 2, y0, bw, max(1.0, y1 - y0), col))
    # VWAP
    pts = []
    for i in range(n):
        pts.append("%.1f,%.1f" % (x(i), y(vwap(bars[: i + 1]))))
    out.append('<polyline points="%s" fill="none" stroke="var(--vwap)" stroke-width="2"/>' % " ".join(pts))
    if mark:
        def hline(v, colr, text):
            yy = y(v)
            out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="%s" stroke-width="1.5" stroke-dasharray="5 4"/>'
                       % (left, left + pw, yy, yy, colr))
            out.append('<text class="lbl" x="%d" y="%.1f" dy="%d">%s</text>' % (
                left + 4, yy, -4 if text.startswith("Target") else 13, esc(text)))
        hline(mark["target"], "var(--good)", "Target %s" % fmt_px(mark["target"]))
        hline(mark["stop"], "var(--critical)", "Stop %s" % fmt_px(mark["stop"]))
        idx = {b.local_timestamp().strftime("%H:%M"): i for i, b in enumerate(bars)}
        # the signal bar is the one that closed at signal_bar_close
        hh, mm = map(int, mark["signal_bar_close"].split(":"))
        start = (datetime(2000, 1, 1, hh, mm) - BAR).strftime("%H:%M")
        if start in idx:
            i = idx[start]
            xx, yy = x(i), y(mark["entry"])
            long = mark["side"] == "LONG"
            tri = ("%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (xx, yy + 3, xx - 6, yy + 13, xx + 6, yy + 13) if long else
                   "%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (xx, yy - 3, xx - 6, yy - 13, xx + 6, yy - 13))
            out.append('<polygon points="%s" fill="var(--text-primary)" stroke="var(--surface-2)" stroke-width="2"/>' % tri)
            out.append('<text class="lbl" x="%.1f" y="%.1f">%s</text>' % (
                xx + 10, yy + (12 if long else -6), esc("%s %s" % ("BUY" if long else "SHORT", fmt_px(mark["entry"])))))
        if mark.get("status") == "closed" and mark.get("exit_time"):
            hh, mm = map(int, mark["exit_time"].split(":"))
            start = (datetime(2000, 1, 1, hh, mm) - BAR).strftime("%H:%M")
            if start in idx:
                i = idx[start]
                xx, yy = x(i), y(mark["exit"])
                out.append('<circle cx="%.1f" cy="%.1f" r="6" fill="var(--text-primary)" stroke="var(--surface-2)" stroke-width="2"/>'
                           % (xx, yy))
                long = mark["side"] == "LONG"
                out.append('<text class="lbl" x="%.1f" y="%.1f" text-anchor="end">%s</text>' % (
                    xx - 10, yy + 18, esc("%s %s" % ("SELL" if long else "COVER", fmt_px(mark["exit"])))))
    # hover targets, one per bar, full height
    v_running = []
    for i, b in enumerate(bars):
        v_running.append(b)
        tip = "%s  O %s  H %s  L %s  C %s\nVWAP %s  vol %s" % (
            b.local_timestamp().strftime("%H:%M"), fmt_px(b.open), fmt_px(b.high), fmt_px(b.low), fmt_px(b.close),
            fmt_px(vwap(v_running)), "{:,.0f}".format(b.volume))
        out.append('<rect class="hit" x="%.1f" y="%d" width="%.1f" height="%d" data-tip="%s"/>' % (
            left + step * i, top, step, ph, esc(tip)))
    out.append("</svg>")
    return "".join(out)


def line_chart(series, width=900, height=230, ref=None, ref_label="", fmt=fmt_px, band=None) -> str:
    """series: [(label, value)] in order. One line, crosshair-style hover per point."""
    if not series:
        return "<p class='note'>No data.</p>"
    left, right, top, bottom = 8, 70, 14, 22
    pw, ph = width - left - right, height - top - bottom
    vals = [v for _, v in series] + ([ref] if ref is not None else [])
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.08 or abs(hi) * 0.002 or 1
    y = Scale(lo - pad, hi + pad, top + ph, top)
    n = len(series)
    x = lambda i: left + (pw * i / (n - 1) if n > 1 else pw / 2)
    out = ['<svg viewBox="0 0 %d %d" role="img">' % (width, height)]
    for t in nice_ticks(lo - pad, hi + pad, 4):
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--grid)"/>' % (left, left + pw, y(t), y(t)))
        out.append('<text x="%d" y="%.1f" dy="4">%s</text>' % (left + pw + 6, y(t), fmt(t)))
    if band:
        out.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="var(--band)"/>' % (
            left, y(band[1]), pw, max(1, y(band[0]) - y(band[1]))))
    if ref is not None:
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--text-secondary)" stroke-dasharray="3 4"/>'
                   % (left, left + pw, y(ref), y(ref)))
        out.append('<text x="%d" y="%.1f" dy="-4">%s</text>' % (left + 2, y(ref), esc(ref_label)))
    every = max(1, n // 6)
    for i, (lab, _) in enumerate(series):
        if i % every == 0:
            out.append('<text x="%.1f" y="%d" text-anchor="middle">%s</text>' % (x(i), height - 6, esc(lab)))
    pts = " ".join("%.1f,%.1f" % (x(i), y(v)) for i, (_, v) in enumerate(series))
    out.append('<polyline points="%s" fill="none" stroke="var(--line)" stroke-width="2" stroke-linejoin="round"/>' % pts)
    lx, (llab, lv) = x(n - 1), series[-1]
    out.append('<circle cx="%.1f" cy="%.1f" r="4" fill="var(--line)" stroke="var(--surface-1)" stroke-width="2"/>' % (lx, y(lv)))
    seg = pw / max(n - 1, 1)
    for i, (lab, v) in enumerate(series):
        out.append('<rect class="hit" x="%.1f" y="%d" width="%.1f" height="%d" data-tip="%s"/>' % (
            x(i) - seg / 2, top, seg, ph, esc("%s  %s" % (lab, fmt(v)))))
    out.append("</svg>")
    return "".join(out)


def diverging_bars(rows) -> str:
    """rows: [(label, pct, tip)]. HTML rows: blue to the right for gains, red to the left for losses."""
    if not rows:
        return ""
    m = max(abs(v) for _, v, _ in rows) or 1
    out = ["<div class='div'>"]
    for lab, v, tip in rows:
        w = abs(v) / m * 100
        bar = "<span class='bar %s' style='width:%.1f%%'></span>" % ("up" if v >= 0 else "dn", max(w, 0.8))
        val = "<span class='val'>%+.2f%%</span>" % v
        neg = (val + bar) if v < 0 else ""
        pos = (bar + val) if v >= 0 else ""
        out.append("<div class='row' data-tip='%s'><span class='name'>%s</span><span class='half l'>%s</span>"
                   "<span class='half r'>%s</span></div>" % (esc(tip), esc(lab), neg, pos))
    out.append("</div>")
    return "".join(out)


# ----------------------------------------------------------------- page

def market_flow(hist, day: date):
    """Sector moves for `day` (last close vs the previous session's close) and NIFTY's path."""
    sessions = hist.sessions
    if day not in sessions:
        return None
    prev = sessions[sessions.index(day) - 1] if sessions.index(day) > 0 else None
    moves = {}
    for sym, by_day in hist.days.items():
        bars = [b for b in by_day.get(day, []) if b.complete]
        pbars = by_day.get(prev, []) if prev else []
        if bars and pbars:
            moves[sym] = (bars[-1].close / pbars[-1].close - 1) * 100
    sectors = []
    for sec, syms in SECTORS.items():
        got = [(s, moves[s]) for s in syms if s in moves]
        if got:
            avg = sum(v for _, v in got) / len(got)
            detail = ", ".join("%s %+.1f%%" % (s, v) for s, v in sorted(got, key=lambda kv: -kv[1]))
            sectors.append((sec, avg, "%s  %+.2f%% average\n%s" % (sec, avg, detail)))
    sectors.sort(key=lambda r: -r[1])
    idx = [b for b in hist.index_days.get(day, []) if b.complete]
    pidx = hist.index_days.get(prev, []) if prev else []
    return {"moves": moves, "sectors": sectors, "index": idx, "index_prev_close": pidx[-1].close if pidx else None}


def build(doc: dict, hist, generated: datetime, research: dict | None = None, preset: str = "aplus",
          feed: str = "yahoo") -> str:
    marks = [m for m in doc["marks"] if m["preset"] == preset]
    days = sorted({m["day"] for m in marks})
    latest = date.fromisoformat(days[-1]) if days else (hist.sessions[-1] if hist.sessions else None)
    from .journal import scoreboard
    board = scoreboard(marks)
    allm = board["all marked"]
    lim = board["within account limit"]
    live = board["live only"]
    h = []
    if allm.get("trades"):
        verdict = "it worked" if allm["net_inr"] > 0 else "it did not work"
        headline = "Filtered NSE breakouts: %s, <span class='nw'>%s</span> on %d marked trades over %d sessions" % (
            verdict, esc(inr(allm["net_inr"])), allm["trades"], allm["days"])
    else:
        headline = "Filtered NSE breakouts: no settled marks yet"
    h.append("<h1>%s</h1>" % headline)
    h.append("<p class='sub'>Paper forward test of the 15-minute opening-range breakout on the NIFTY 50. Marked, never traded. "
             "Generated %s IST from %s 5-minute bars.</p>" % (esc(generated.strftime("%a %d %b %Y, %H:%M")),
                                                                esc({"kite-remote": "Zerodha Kite", "kite": "Zerodha Kite"}.get(feed, "Yahoo"))))
    # tiles
    def tile(k, v, cls=""):
        return "<div class='tile'><div class='k'>%s</div><div class='v %s'>%s</div></div>" % (esc(k), cls, v)
    h.append("<div class='tiles'>")
    h.append(tile("Marked trades settled", "%d" % allm.get("trades", 0)))
    h.append(tile("Sessions", "%d" % allm.get("days", 0)))
    h.append(tile("Win rate", "%.1f%%" % allm.get("win_rate", 0) if allm.get("trades") else "-"))
    h.append(tile("Net after charges (all)", inr(allm.get("net_inr", 0)), tone(allm.get("net_inr", 0))))
    h.append(tile("Avg per trade", "%+.2fR" % allm.get("avg_r_net", 0) if allm.get("trades") else "-",
                  tone(allm.get("avg_r_net", 0))))
    h.append(tile("First 5 a day only", inr(lim.get("net_inr", 0)), tone(lim.get("net_inr", 0))))
    h.append("</div>")
    h.append("<p class='note'>R is the amount risked on a trade: ₹500 here (0.5%% of ₹1,00,000). "
             "%d of the settled marks were made live during the session; the rest are replays of past sessions, "
             "marked afterwards from the bars, which shows the rule but is not a forward test.</p>" % live.get("trades", 0))

    if latest:
        flow = market_flow(hist, latest)
        if flow:
            h.append("<h2>Where money flowed on %s</h2>" % esc(latest.strftime("%a %d %b")))
            idx = flow["index"]
            if idx:
                ref = flow["index_prev_close"]
                chg = (idx[-1].close / ref - 1) * 100 if ref else 0
                h.append("<p class='sub'>NIFTY 50 through the day: %s, %+.2f%% on the previous close. "
                         "Shaded: the 09:15-09:30 opening range.</p>" % (fmt_px(idx[-1].close), chg))
                orb = [b for b in idx if b.local_timestamp().time() < time(9, 30)]
                band = (min(b.low for b in orb), max(b.high for b in orb)) if orb else None
                h.append("<div class='card'>%s</div>" % line_chart(
                    [(b.local_timestamp().strftime("%H:%M"), b.close) for b in idx], ref=ref,
                    ref_label="previous close %s" % fmt_px(ref) if ref else "", band=band))
            h.append("<p class='sub' style='margin-top:14px'>NIFTY 50 sectors, average close-to-close move of their stocks. "
                     "Hover a bar for the stocks.</p>")
            h.append("<div class='card'>%s</div>" % diverging_bars(flow["sectors"]))

    if latest:
        todays = [m for m in marks if m["day"] == latest.isoformat()]
        todays.sort(key=lambda m: m["rank"])
        h.append("<h2>Marked on %s: where to take it and where to sell</h2>" % esc(latest.strftime("%a %d %b")))
        h.append("<div class='legend'><span><i style='background:var(--up)'></i>rising candle</span>"
                 "<span><i style='background:var(--down)'></i>falling candle</span>"
                 "<span><i style='background:var(--vwap)'></i>VWAP</span>"
                 "<span><i style='background:var(--band);height:10px'></i>opening range</span>"
                 "<span>▲ entry &nbsp; ● exit &nbsp; dashed: target and stop</span></div>")
        h.append("<div class='grid2'>")
        for m in todays:
            bars = hist.days.get(m["symbol"], {}).get(latest, [])
            res = ""
            if m["status"] == "closed":
                res = "<span class='%s'>%s at %s, %s (%+.2fR)</span>" % (
                    tone(m["net_inr"]), esc(m["outcome"].upper()), esc(m["exit_time"]), inr(m["net_inr"]), m["r_net"])
            else:
                res = "open"
            h.append("<div class='card'><h3>%s<span class='badge'>%s</span><span class='badge'>%s</span>%s</h3>"
                     "<div class='meta'>%s at %s after the %s close &middot; %d shares &middot; stop %s &middot; target %s &middot; %s</div>%s</div>"
                     % (esc(m["symbol"]), esc(m["sector"]), esc(m["mode"]),
                        "" if m["within_limit"] else "<span class='badge'>over 5-a-day limit</span>",
                        esc(m["action"]), fmt_px(m["entry"]), esc(m["signal_bar_close"]), m["qty"],
                        fmt_px(m["stop"]), fmt_px(m["target"]), res, candle_chart(bars, m)))
        if not todays:
            h.append("<p class='note'>No setup passed the filters that day.</p>")
        h.append("</div>")

    closed = sorted((m for m in marks if m["status"] == "closed"), key=lambda m: (m["day"], m["signal_bar_close"], m["rank"]))
    if closed:
        eq, series = 0.0, []
        for m in closed:
            eq += m["net_inr"]
            series.append(("%s %s" % (m["day"][5:], m["symbol"]), round(eq, 2)))
        h.append("<h2>Did it work? Running total of every settled mark</h2>")
        h.append("<p class='sub'>Net of Zerodha intraday charges and 2 bps slippage a side. Hover for each trade.</p>")
        h.append("<div class='card'>%s</div>" % line_chart(series, ref=0, ref_label="break-even",
                                                           fmt=lambda v: inr(v)))
        h.append("<h2>Every mark</h2><div class='card scroll'><table><thead><tr><th>day</th><th>stock</th><th>mode</th>"
                 "<th>action</th><th>at</th><th>entry</th><th>stop</th><th>target</th><th>qty</th><th>exit</th>"
                 "<th>outcome</th><th>charges</th><th>net</th><th>R</th></tr></thead><tbody>")
        for m in reversed(closed):
            h.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                     "<td>%d</td><td>%s %s</td><td>%s</td><td>%s</td><td class='%s'>%s</td><td class='%s'>%+.2f</td></tr>" % (
                         esc(m["day"]), esc(m["symbol"]), esc(m["mode"]), esc(m["action"]), esc(m["signal_bar_close"]),
                         fmt_px(m["entry"]), fmt_px(m["stop"]), fmt_px(m["target"]), m["qty"], fmt_px(m["exit"]),
                         esc(m["exit_time"]), esc(m["outcome"]), inr(m["costs_inr"], False), tone(m["net_inr"]),
                         inr(m["net_inr"]), tone(m["r_net"]), m["r_net"]))
        h.append("</tbody></table></div>")
        by_day = {}
        for m in closed:
            by_day.setdefault(m["day"], []).append(m)
        h.append("<h2>Day by day</h2><div class='card scroll'><table><thead><tr><th>day</th><th>mode</th><th>marks</th>"
                 "<th>targets</th><th>stops</th><th>flat</th><th>net (all)</th><th>net (first 5)</th></tr></thead><tbody>")
        for d in sorted(by_day, reverse=True):
            ms = by_day[d]
            net = sum(m["net_inr"] for m in ms)
            net5 = sum(m["net_inr"] for m in ms if m["within_limit"])
            h.append("<tr><td>%s</td><td>%s</td><td>%d</td><td>%d</td><td>%d</td><td>%d</td><td class='%s'>%s</td><td class='%s'>%s</td></tr>" % (
                esc(d), esc("/".join(sorted({m["mode"] for m in ms}))), len(ms), sum(m["outcome"] == "target" for m in ms),
                sum(m["outcome"] == "stop" for m in ms), sum(m["outcome"] == "flat" for m in ms),
                tone(net), inr(net), tone(net5), inr(net5)))
        h.append("</tbody></table></div>")

    if research:
        h.append("<h2>Why these points: the walk-forward check</h2>")
        h.append("<p class='sub'>%d rule variants were scored on %d older sessions (%s to %s). The best were then scored on "
                 "%d newer sessions they never saw (%s to %s). Only the right-hand numbers say anything about new days.</p>"
                 % (research["variants_tried"], research["train"][2], research["train"][0], research["train"][1],
                    research["test"][2], research["test"][0], research["test"][1]))
        h.append("<div class='card scroll'><table><thead><tr><th>rule</th><th></th><th>older: trades</th><th>R net</th>"
                 "<th>newer: trades</th><th>win %</th><th>R net</th><th>net</th></tr></thead><tbody>")
        for i, row in enumerate([research["baseline"]] + research["top"]):
            tr, te = row["train"], row["test"]
            h.append("<tr><td>%s</td><td>%s</td><td>%d</td><td class='%s'>%+.3f</td><td>%d</td><td>%.1f</td>"
                     "<td class='%s'>%+.3f</td><td class='%s'>%s</td></tr>" % (
                         esc(row["rule"]), "plain rule" if i == 0 else "", tr.get("trades", 0), tone(tr.get("avg_r_net", 0)),
                         tr.get("avg_r_net", 0), te.get("trades", 0), te.get("win_rate", 0), tone(te.get("avg_r_net", 0)),
                         te.get("avg_r_net", 0), tone(te.get("net_inr", 0)), inr(te.get("net_inr", 0))))
        h.append("</tbody></table></div>")

    h.append("<h2>The rule</h2><p>Opening range = high and low of 09:15-09:30. <b>Take it</b> when a 5-minute candle "
             "closes above the range (buy) or below it (short), by 10:00, and only if NIFTY 50 is on the same side of its "
             "own open at that moment. <b>Stop</b> at the far side of the range. <b>Sell</b> at 2× the risk (target), "
             "at the stop, or at 15:15, whichever comes first. If one candle touches both, the stop is assumed. Size: "
             "₹500 risk a trade on ₹1,00,000, no leverage.</p>")
    h.append("<p class='note'>Paper only: nothing here places an order. Simulated from 5-minute bars; real fills, "
             "gaps and fast markets differ. Past results, even honest ones, do not promise future ones. Not financial advice.</p>")
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>NSE paper forward test</title>"
            "<meta name='claude:search' content='A daily paper-trading journal for NSE stocks: candlestick charts mark where an "
            "opening-range breakout would be bought or shorted and where it would be sold, with stop and target lines, a sector "
            "money-flow chart, a running profit and loss line and a table of every simulated trade. Like a trading journal or backtest report.'>"
            "<link rel='preconnect' href='https://fonts.googleapis.com'><link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
            "<link href='https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;600&family=Sofia+Sans+Condensed:wght@700;800&display=swap' rel='stylesheet'>"
            "<style>%s</style></head><body><div class='viz-root'><div class='wrap'>%s</div>"
            "<div id='tip' role='tooltip'></div></div><script>%s</script></body></html>" % (CSS, "".join(h), JS))
