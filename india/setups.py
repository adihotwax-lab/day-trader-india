"""Intraday setup library: the well-known ways traders take NSE stocks intraday, one interface.

Every setup reads one stock's 5-minute bars for one session plus what was known before it
(previous sessions' daily bars, NIFTY 50's bars so far) and returns at most one entry:
(side, bar index whose close triggers it, stop, target). The same code drives the strategy
lab (india/intraday_lab.py) and the live paper marks (journal preset "champion"), so what is
tested is what is marked. Entries fill at the trigger bar's close plus slippage; exits use
backtest.play_out (stop wins a bar that touches both; flat at 15:15). MIS charges apply.

Families (params in each spec):
  orb            opening-range breakout (15 or 30 min range) with optional filters
  pdhl           break of the previous session's high or low
  gap_fade       a big opening gap that starts to fill: trade back toward yesterday's close
  gap_go         a big gap that keeps going: opening-range breakout in the gap's direction only
  vwap_revert    a stretch far from VWAP (k standard deviations): fade back to VWAP
  vwap_pullback  a trend day: price held above (below) VWAP, dips to it and bounces
  late_momentum  afternoon continuation: strong move since yesterday's close by 14:30/14:45,
                 ride it to 15:15 (intraday momentum, documented on index futures and stocks)
  opening_drive  a wide, decisive first 5-minute candle: go with it
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, time
from math import sqrt

from paper.risk import position_size

STOP_BUFFER = 0.0005  # 0.05% beyond a level


@dataclass
class Session:
    """One stock-day, precomputed for speed. Only complete bars, in time order."""
    symbol: str
    day: date
    t: list          # minutes since midnight at each bar's open
    o: list
    h: list
    l: list
    c: list
    v: list
    vwap: list       # session VWAP through each bar
    vsd: list        # standard deviation of typical price around VWAP through each bar
    prev: dict       # previous session: open, high, low, close; atr14; sma20, sma50; nr7; inside
    idx_open: float | None
    idx_close_at: dict   # minute -> NIFTY close of the bar starting then
    idx_prev_close: float | None


def minutes(tm: time) -> int:
    return tm.hour * 60 + tm.minute


def daily_context(daily: list) -> dict | None:
    """daily: (date, open, high, low, close[, volume]) tuples before the session, oldest first."""
    if len(daily) < 21:
        return None
    o, h, l, c = zip(*[(x[1], x[2], x[3], x[4]) for x in daily])
    trs = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(len(c) - 14, len(c))]
    ranges = [h[i] - l[i] for i in range(len(c) - 7, len(c))]
    return {"open": o[-1], "high": h[-1], "low": l[-1], "close": c[-1], "atr14": sum(trs) / 14,
            "sma20": sum(c[-20:]) / 20, "sma50": sum(c[-50:]) / 50 if len(c) >= 50 else None,
            "nr7": ranges[-1] <= min(ranges), "inside": h[-1] <= h[-2] and l[-1] >= l[-2],
            "avgvol20": (sum(x[5] for x in daily[-20:]) / 20) if len(daily[-1]) > 5 else None}


def build_session(symbol: str, day: date, bars: list, daily_before: list, index_bars: list | None,
                  index_prev_close: float | None) -> Session | None:
    bars = sorted((b for b in bars if b.complete), key=lambda b: b.local_timestamp())
    prev = daily_context(daily_before)
    if len(bars) < 6 or prev is None:
        return None
    t, o, h, l, c, v, vw, sd = [], [], [], [], [], [], [], []
    pv = vv = pv2 = 0.0
    for b in bars:
        lt = b.local_timestamp()
        tp = (b.high + b.low + b.close) / 3
        vol = b.volume or 1.0
        pv += tp * vol
        vv += vol
        pv2 += tp * tp * vol
        m = pv / vv
        t.append(lt.hour * 60 + lt.minute)
        o.append(b.open); h.append(b.high); l.append(b.low); c.append(b.close); v.append(vol)
        vw.append(m)
        sd.append(sqrt(max(pv2 / vv - m * m, 0.0)))
    idx_close, idx_open = {}, None
    for b in sorted(index_bars or [], key=lambda b: b.local_timestamp()):
        if not b.complete:
            continue
        lt = b.local_timestamp()
        if idx_open is None:
            idx_open = b.open
        idx_close[lt.hour * 60 + lt.minute] = b.close
    return Session(symbol, day, t, o, h, l, c, v, vw, sd, prev, idx_open, idx_close, index_prev_close)


# ------------------------------------------------------------------ helpers

def _range(s: Session, start: int, end: int):
    idx = [i for i, m in enumerate(s.t) if start <= m < end]
    if len(idx) < max(1, (end - start) // 5 - 1):
        return None
    return max(s.h[i] for i in idx), min(s.l[i] for i in idx), idx[-1]


def _index_side(s: Session, i: int) -> int:
    """+1 if NIFTY is above its open at bar i's close, -1 below, 0 unknown."""
    if s.idx_open is None:
        return 0
    px = s.idx_close_at.get(s.t[i])
    if px is None:
        return 0
    return 1 if px > s.idx_open else -1 if px < s.idx_open else 0


def _index_ret(s: Session, i: int) -> float | None:
    px = s.idx_close_at.get(s.t[i])
    if px is None or s.idx_open is None:
        return None
    return px / s.idx_open - 1


def _filters_ok(s: Session, i: int, side: int, filt: str) -> bool:
    if filt in ("", "none"):
        return True
    for f in filt.split("+"):
        if f == "index" and _index_side(s, i) != side:
            return False
        if f == "vwap" and (s.c[i] - s.vwap[i]) * side <= 0:
            return False
        if f == "trend" and (s.prev["close"] - s.prev["sma20"]) * side <= 0:
            return False
        if f == "nr7" and not (s.prev["nr7"] or s.prev["inside"]):
            return False
        if f == "rs":          # stronger than NIFTY for longs, weaker for shorts, since the open
            ir = _index_ret(s, i)
            if ir is None or ((s.c[i] / s.o[0] - 1) - ir) * side <= 0:
                return False
        if f == "volume" and s.v[i] < 1.5 * (sum(s.v[:i + 1]) / (i + 1)):
            return False
        if f.startswith("inplay"):     # "stocks in play": trading at 2x (inplay3: 3x) its normal daily pace
            rv = rvol(s, i)
            if rv is None or rv < (float(f[6:]) if len(f) > 6 else 2.0):
                return False
    return True


def rvol(s: Session, i: int) -> float | None:
    """Volume so far today against the pace of an average day (20-day average volume)."""
    avg = s.prev.get("avgvol20")
    elapsed = s.t[i] + 5 - 555
    if not avg or elapsed <= 0:
        return None
    return sum(s.v[:i + 1]) / (avg * elapsed / 375)


def _target(entry: float, stop: float, side: int, r: float) -> float:
    if not r:                       # no target: ride to the stop or the 15:15 flat
        return entry * (1 + side * 0.5)
    return entry + side * r * abs(entry - stop)


# ------------------------------------------------------------------ families

def orb(s, p):
    rng = _range(s, 555, 555 + p["or_min"])
    if not rng:
        return None
    hi, lo, last = rng
    stop_mode = p.get("stop", "far")
    for i in range(last + 1, len(s.t)):
        if s.t[i] + 5 > minutes(p["last_entry"]):
            return None
        side = 1 if s.c[i] > hi else -1 if s.c[i] < lo else 0
        if not side or (side < 0 and p.get("long_only")):
            continue
        if not _filters_ok(s, i, side, p.get("filter", "")):
            continue
        if stop_mode == "far":
            stop = lo * (1 - STOP_BUFFER) if side > 0 else hi * (1 + STOP_BUFFER)
        elif stop_mode == "atr":        # a fixed slice of the daily ATR (Zarattini & Aziz use 10%)
            stop = s.c[i] - side * p["atr_stop"] * s.prev["atr14"]
        else:
            stop = (hi + lo) / 2
        if "inplay" in p.get("filter", ""):
            return side, i, stop, None, rvol(s, i)      # rank the day's candidates by relative volume
        return side, i, stop, None
    return None


def pdhl(s, p):
    ph, pl = s.prev["high"], s.prev["low"]
    if s.o[0] > ph or s.o[0] < pl:      # opened beyond the level: that is a gap, not a break
        return None
    for i in range(len(s.t)):
        if s.t[i] < 570:
            continue
        if s.t[i] + 5 > minutes(p["last_entry"]):
            return None
        side = 1 if s.c[i] > ph else -1 if s.c[i] < pl else 0
        if not side or not _filters_ok(s, i, side, p.get("filter", "")):
            continue
        stop = s.c[i] - side * p["atr_stop"] * s.prev["atr14"]
        return side, i, stop, None
    return None


def gap_fade(s, p):
    gap = s.o[0] / s.prev["close"] - 1
    if abs(gap) < p["gap"]:
        return None
    side = -1 if gap > 0 else 1
    rng = _range(s, 555, 570)
    if not rng:
        return None
    hi, lo, last = rng
    mid = (hi + lo) / 2
    for i in range(last, len(s.t)):
        if s.t[i] + 5 > minutes(p["last_entry"]):
            return None
        if (s.c[i] - mid) * side > 0:            # started to fill: back through the first 15 minutes' middle
            stop = hi * (1 + STOP_BUFFER) if side < 0 else lo * (1 - STOP_BUFFER)
            tgt = s.prev["close"] if p["target"] == "fill" else None
            if tgt is not None and (tgt - s.c[i]) * side <= 0:
                return None
            return side, i, stop, tgt
    return None


def gap_go(s, p):
    gap = s.o[0] / s.prev["close"] - 1
    if abs(gap) < p["gap"]:
        return None
    side = 1 if gap > 0 else -1
    rng = _range(s, 555, 570)
    if not rng:
        return None
    hi, lo, last = rng
    for i in range(last + 1, len(s.t)):
        if s.t[i] + 5 > minutes(p["last_entry"]):
            return None
        if (side > 0 and s.c[i] > hi) or (side < 0 and s.c[i] < lo):
            stop = lo * (1 - STOP_BUFFER) if side > 0 else hi * (1 + STOP_BUFFER)
            return side, i, stop, None
    return None


def vwap_revert(s, p):
    k = p["k"]
    for i in range(len(s.t)):
        if s.t[i] < 600:
            continue
        if s.t[i] + 5 > minutes(p["last_entry"]):
            return None
        sd = s.vsd[i]
        if sd <= 0 or sd / s.vwap[i] < 0.0015:   # too quiet to measure a stretch
            continue
        dev = (s.c[i] - s.vwap[i]) / sd
        if abs(dev) < k:
            continue
        side = -1 if dev > 0 else 1
        if p.get("filter") == "counter_index" and _index_side(s, i) == -side:
            continue                       # do not fade a stock that moves with a trending index
        stop = s.c[i] - side * p["stop_sd"] * sd
        return side, i, stop, s.vwap[i]
    return None


def vwap_pullback(s, p):
    hold = p.get("hold_bars", 6)
    for i in range(hold, len(s.t)):
        if s.t[i] < 630:
            continue
        if s.t[i] + 5 > minutes(p["last_entry"]):
            return None
        for side in (1, -1):
            held = all((s.c[j] - s.vwap[j]) * side > 0 for j in range(i - hold, i))
            touched = (s.l[i] <= s.vwap[i]) if side > 0 else (s.h[i] >= s.vwap[i])
            bounced = (s.c[i] - s.vwap[i]) * side > 0
            if held and touched and bounced and _filters_ok(s, i, side, p.get("filter", "")):
                stop = (min(s.l[i], s.vwap[i]) * (1 - STOP_BUFFER * 4)) if side > 0 else \
                       (max(s.h[i], s.vwap[i]) * (1 + STOP_BUFFER * 4))
                return side, i, stop, None
    return None


def late_momentum(s, p):
    at = minutes(p["at"])
    i = next((j for j, m in enumerate(s.t) if m + 5 == at), None)
    if i is None:
        return None
    r = s.c[i] / s.prev["close"] - 1
    if abs(r) < p["move"]:
        return None
    side = 1 if r > 0 else -1
    if p.get("filter") == "index":
        ip = s.idx_close_at.get(s.t[i])
        if ip is None or s.idx_prev_close is None or (ip / s.idx_prev_close - 1) * side <= 0:
            return None
    stop = s.c[i] - side * p["atr_stop"] * s.prev["atr14"]
    return side, i, stop, None


def opening_drive(s, p):
    if s.t[0] != 555:
        return None
    rng = s.h[0] - s.l[0]
    if rng < p["min_range_atr"] * s.prev["atr14"] or rng <= 0:
        return None
    pos = (s.c[0] - s.l[0]) / rng
    side = 1 if pos >= 0.75 else -1 if pos <= 0.25 else 0
    if not side or not _filters_ok(s, 0, side, p.get("filter", "")):
        return None
    stop = s.l[0] * (1 - STOP_BUFFER) if side > 0 else s.h[0] * (1 + STOP_BUFFER)
    return side, 0, stop, None


def first_last(s, p):
    """Intraday momentum (Gao, Han, Li & Zhou 2018): the first half hour's move, counted from
    yesterday's close, predicts the session's last stretch. Enter at `at`, out at 15:15."""
    i0 = next((j for j, m in enumerate(s.t) if m + 5 == 585), None)          # the bar closing 09:45
    i = next((j for j, m in enumerate(s.t) if m + 5 == minutes(p["at"])), None)
    if i0 is None or i is None:
        return None
    r = s.c[i0] / s.prev["close"] - 1
    if abs(r) < p["th"]:
        return None
    side = 1 if r > 0 else -1
    if p.get("confirm"):                       # the half hour before entry agrees
        j = next((j for j, m in enumerate(s.t) if m + 5 == minutes(p["at"]) - 30), None)
        if j is None or (s.c[i] - s.c[j]) * side <= 0:
            return None
    stop = s.c[i] - side * p["atr_stop"] * s.prev["atr14"]
    return side, i, stop, None, abs(r)


FAMILIES = {"orb": orb, "pdhl": pdhl, "gap_fade": gap_fade, "gap_go": gap_go, "vwap_revert": vwap_revert,
            "vwap_pullback": vwap_pullback, "late_momentum": late_momentum, "opening_drive": opening_drive,
            "first_last": first_last}


def entry_for(spec: dict, s: Session, capital: float = 100_000.0, risk_pct: float = 0.5,
              slippage_bps: float = 2.0) -> dict | None:
    """The spec's entry on this session, sized and with slippage, or None."""
    hit = FAMILIES[spec["family"]](s, spec)
    if not hit:
        return None
    side, i, stop, target = hit[:4]
    slip = slippage_bps / 10_000
    entry = s.c[i] * (1 + slip * side)
    if (entry - stop) * side <= 0:
        return None
    if target is None:
        target = _target(entry, stop, side, spec.get("target_r", 0))
    elif (target - entry) * side <= 0:
        return None
    qty = position_size(capital, entry, stop, risk_pct)
    if qty <= 0:
        return None
    return {"side": "LONG" if side > 0 else "SHORT", "i": i, "entry": entry, "stop": stop, "target": target,
            "qty": qty, "strength": hit[4] if len(hit) > 4 and hit[4] is not None else side * (s.c[i] / s.o[0] - 1)}


def describe(spec: dict) -> str:
    f = spec["family"]
    p = spec
    filt = {"": "", "none": "", "index": ", NIFTY on the same side of its open", "rs": ", stronger (weaker) than NIFTY",
            "nr7": ", only after a narrow-range or inside day", "trend": ", with the 20-day trend",
            "vwap": ", on the right side of VWAP", "index+vwap": ", NIFTY agrees and on the right side of VWAP",
            "inplay": ", only stocks in play (2x normal volume)", "inplay3": ", only stocks in play (3x normal volume)",
            "inplay+index": ", stocks in play with NIFTY agreeing", "inplay+trend": ", stocks in play with the 20-day trend",
            "volume": ", on a volume surge", "counter_index": ", not against a trending NIFTY"}.get(p.get("filter", ""), ", " + p.get("filter", ""))
    tgt = ("target %sR" % p["target_r"]) if p.get("target_r") else "no target, out at 15:15"
    if f == "orb":
        return "%d-minute opening-range breakout%s%s, by %s, stop %s, %s" % (
            p["or_min"], " (long only)" if p.get("long_only") else "", filt, p["last_entry"].strftime("%H:%M"),
            {"far": "far side", "mid": "middle", "atr": "%g daily ATR" % p.get("atr_stop", 0)}[p.get("stop", "far")], tgt)
    if f == "pdhl":
        return "break of yesterday's high or low%s, by %s, stop %.1f daily ATR, %s" % (
            filt, p["last_entry"].strftime("%H:%M"), p["atr_stop"], tgt)
    if f == "gap_fade":
        return "fade a %.2f%%+ opening gap once it starts filling, by %s, target %s" % (
            p["gap"] * 100, p["last_entry"].strftime("%H:%M"), "yesterday's close" if p["target"] == "fill" else "none (15:15)")
    if f == "gap_go":
        return "%.2f%%+ gap: 15-minute range breakout in the gap's direction, by %s, %s" % (
            p["gap"] * 100, p["last_entry"].strftime("%H:%M"), tgt)
    if f == "vwap_revert":
        return "fade a %.1f-SD stretch from VWAP back to VWAP%s, 10:00-%s, stop %.1f SD further" % (
            p["k"], filt, p["last_entry"].strftime("%H:%M"), p["stop_sd"])
    if f == "vwap_pullback":
        return "trend day: held one side of VWAP for %d bars, dips to it and bounces%s, by %s, %s" % (
            p.get("hold_bars", 6), filt, p["last_entry"].strftime("%H:%M"), tgt)
    if f == "late_momentum":
        return "up (down) %.1f%%+ from yesterday's close at %s: ride it to 15:15%s, stop %.1f daily ATR" % (
            p["move"] * 100, p["at"].strftime("%H:%M"), ", NIFTY agrees" if p.get("filter") == "index" else "", p["atr_stop"])
    if f == "opening_drive":
        return "first 5-minute candle %g+ daily ATR wide, closing near its end: go with it%s, %s" % (
            p["min_range_atr"], filt, tgt)
    if f == "first_last":
        return "intraday momentum: %.1f%%+ move by 09:45 from yesterday's close, enter its way at %s%s, out at 15:15, stop %g daily ATR" % (
            p["th"] * 100, p["at"].strftime("%H:%M"), " if the last half hour agrees" if p.get("confirm") else "", p["atr_stop"])
    return f


def to_json(spec: dict) -> dict:
    return {k: (v.strftime("%H:%M") if isinstance(v, time) else v) for k, v in spec.items()}


def from_json(doc: dict) -> dict:
    out = dict(doc)
    for k in ("last_entry", "at"):
        if isinstance(out.get(k), str):
            hh, mm = map(int, out[k].split(":"))
            out[k] = time(hh, mm)
    return out
