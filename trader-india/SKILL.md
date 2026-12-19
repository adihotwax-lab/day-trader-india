---
name: trader-india
description: >-
  India NSE day-trading research desk, paper only. Scans the NIFTY 50 (or any
  NSE list) for daily setups (20-day high breakouts and breakdowns, 20DMA
  reclaims, RSI oversold and overbought, breadth), finds today's 15-minute
  opening-range breakouts on 5-minute bars in IST, replays that rule over about
  60 sessions with Zerodha intraday charges and slippage, reads Yahoo headlines
  for NSE stocks, and logs simulated fills to a SQLite paper ledger. Data from
  Yahoo Finance (free) or Zerodha Kite Connect (market data only). Use when the
  user says "scan NSE", "Indian market", "NIFTY", "Bank Nifty", "Zerodha",
  "Kite", "opening range breakout India", "backtest on NSE", "how did my
  strategy do today", "insights on the Indian market", or names NSE symbols
  like RELIANCE, TCS, HDFCBANK.
argument-hint: "[daily | orb | backtest | news] [--symbols A,B] [--feed yahoo|kite]"
---

# trader-india

The India desk for the Day Trader pack. It reads NSE charts, applies a rule,
replays the rule honestly with Indian costs, and reports. It never places,
modifies or cancels an order: there is no order code anywhere in it, and it
refuses to run unless `PAPER_MODE=true` and `LIVE_ORDERS_ENABLED=false`
(the defaults). Not financial advice. Most intraday traders in India lose
money; SEBI's own study found about 7 in 10 individual intraday equity traders
lost money in FY22. Before anything moves real money, the user says yes in the
chat, and that is out of this skill's scope.

`${CLAUDE_SKILL_DIR}` below is this skill's folder. Run it from the repo root
(it imports the `india/` and `paper/` packages next to it).

```bash
python3 "${CLAUDE_SKILL_DIR}/nse.py" daily                          # trend, breadth, setups for the NIFTY 50
python3 "${CLAUDE_SKILL_DIR}/nse.py" orb                            # latest session's opening-range breakouts
python3 "${CLAUDE_SKILL_DIR}/nse.py" orb --date 2026-12-11 --at 10:00
python3 "${CLAUDE_SKILL_DIR}/nse.py" backtest --days 60             # the same rule over ~60 sessions
python3 "${CLAUDE_SKILL_DIR}/nse.py" backtest --stop far --target-r 2 --no-entries-after 10:00
python3 "${CLAUDE_SKILL_DIR}/nse.py" news --hours 48 --log             # headlines scored good/bad, logged daily
python3 "${CLAUDE_SKILL_DIR}/nse.py" groups --with-news --universe-file universe/nifty500.txt   # group the NIFTY 500 by character and news
python3 "${CLAUDE_SKILL_DIR}/nse.py" orb --record                   # simulated fills -> data/paper_ledger.sqlite3
python3 "${CLAUDE_SKILL_DIR}/nse.py" research                       # walk-forward: pick on old days, score on new ones
python3 "${CLAUDE_SKILL_DIR}/nse.py" journal mark                   # during the session (10:05 IST): mark today's setups
python3 "${CLAUDE_SKILL_DIR}/nse.py" journal resolve                # after 15:30: settle them, rebuild the report
python3 "${CLAUDE_SKILL_DIR}/nse.py" journal replay --sessions 5    # mark past sessions afterwards (a preview, not a test)
python3 "${CLAUDE_SKILL_DIR}/nse.py" strategies --feed auto --days 400  # intraday strategy lab: every setup family, walk-forward
python3 "${CLAUDE_SKILL_DIR}/nse.py" journal mark --preset lab      # paper-mark the lab's current pick
```

## The paper forward test (journal)

The journal answers "if we had taken these, would it have worked?" without
trading. `journal mark` runs during the session and writes a mark for every
setup that has fired so far: stock, BUY or SELL SHORT, the time, entry,
stop, target and quantity, stamped with the real time it was marked, so the
outcome cannot leak in. `journal resolve` runs after the close and settles
each open mark at its stop, its target or the flat-by time, net of charges.
`replay` marks past sessions afterwards; those are labelled `replay` and
are never counted as forward-test evidence.

The default preset `aplus` is the rule the walk-forward picked on older
sessions: NIFTY 50 on the trade's side of its own open at the signal bar,
entries by 10:00, stop at the far side of the range, target 2R. `plain` is
the unfiltered rule. Marks beyond `MAX_TRADES_PER_DAY` (earliest first, then
the strongest move from the open) are kept but flagged as over the limit, so
the report shows both "every mark" and "what a capped account took".

| file | what |
| --- | --- |
| `journal/india-paper-journal.json` | every mark and its settlement; commit it so it survives a new session |
| `journal/india-research.json` | the last walk-forward |
| `journal/india-report.html` | the report: market flow (NIFTY path, sector moves), each mark on a candle chart with entry, stop, target, exit and VWAP, the running P&L, every trade |

Publish the report as an artifact page when the user wants to see it, and
republish the same artifact each day rather than making a new one.

Flags: `--feed yahoo|kite` (default yahoo, or `INDIA_FEED`), `--symbols` or
`--universe-file` (one symbol a line), `--stop mid|far`, `--target-r 1.0`,
`--slippage-bps 2`, `--no-entries-after 14:30`, `--flat-by 15:15`,
`--long-only`, `--json`, `--no-write`, `--show N`. Exit code 0 when it found
something, 1 when it found nothing or could not run (one plain line says why).

## The rule

All times IST, 5-minute bars, completed bars only (a forming bar never makes a
signal).

- **Opening range**: high and low of the 09:15, 09:20 and 09:25 bars.
- **Entry**: close of the first bar after 09:30 that closes outside the range,
  no later than `--no-entries-after`. Long above, short below (intraday MIS
  shorts are allowed on NSE cash; `--long-only` turns them off).
- **Stop**: the range midpoint (`mid`) or the far side (`far`).
- **Target**: `--target-r` times the risk.
- **Exit**: the first bar that touches stop or target. If one bar touches both,
  the stop is assumed. Otherwise flat at the close of the last bar that ends
  by `--flat-by` (15:15 by default; Zerodha squares off MIS from about 15:20).
- **Size**: `paper.risk.position_size`: `STARTING_CAPITAL_INR` (1,00,000) times
  `RISK_PER_TRADE_PCT` (0.5 %) divided by the per-share risk, never more than
  the capital buys (no leverage).
- **Costs**: `india/costs.py`, Zerodha's intraday schedule (brokerage capped at
  INR 20 an order, STT 0.025 % on the sell side, NSE transaction charge, SEBI
  fee, 18 % GST, stamp duty 0.003 % on the buy side) plus slippage on entry
  and on stop or flat exits. Check the user's contract note for exact rates.

## Intraday strategy lab (champion and challenger)

`strategies` tests the well-known intraday setups on NIFTY 50 5-minute bars,
244 settings in all (`india/setups.py`, `india/intraday_lab.py`):

- opening-range breakout, 15 or 30 minutes, with filters: NIFTY agrees,
  relative strength, after a narrow-range or inside day, 20-day trend, VWAP;
- break of yesterday's high or low;
- gap fade, and gap-and-go;
- VWAP stretch reversion, and VWAP pullback on a trend day;
- afternoon momentum into the close;
- opening drive;
- "stocks in play" 5-minute ORB (Zarattini & Aziz 2023): only stocks trading at 2x+ their
  normal volume pace, ranked by relative volume;
- intraday momentum (Gao et al. 2018): the move by 09:45 from yesterday's close, entered its
  way at 14:45, out at 15:15.

Every trade pays MIS charges plus 2 bps slippage. The account is capped at
5 trades a day, each risking INR 500 of INR 1 lakh.

How the champion is judged:

- Anchored walk-forward: pick the best setting on the earlier blocks of
  sessions, then score it on the next block, which it never saw.
- The champion is **promoted** only if the pick-the-best process made money on
  60+ unseen trades AND its latest unseen block (20+ trades) was profitable.
- Otherwise it stays a paper challenger. `journal mark/resolve --preset lab`
  marks it anyway, so it builds a forward record, but alerts call it
  unproven.
- Writes `journal/india-strategy-lab.json`. Re-run weekly (Friday after the
  close). Same code for the lab and the marks, so what is tested is what is
  marked.
- History: Yahoo serves 60 days of 5-minute bars. The Railway backend pages
  Kite in 90-day windows for up to 400 days, once the backend on `main` has
  that change (deployed 19 Dec 2026). It falls back to 60 days if the backend refuses.

Findings, Dec 2026 (60 sessions, Kite and Yahoo agree):

- No family survives walk-forward. The unseen record was -0.20R a trade.
- Gross edge is about 0R. Charges cost about 0.1R a trade at INR 500 risk.
- In-sample, gap fades (1.5%+ gaps) and trend-filtered ORB were the least bad.
  VWAP reversion and yesterday's high/low breaks were the worst.
- Treat any single month's winner as noise until it passes the gate.
- Stocks-in-play ORB with NIFTY agreeing was the first family positive *before*
  charges (+0.07 to +0.10R gross); about break-even after them. Tight 0.1-ATR stops
  lose to charges. Waiting on 13 months of data to judge it.

The learning loop: each `strategies` run appends to `journal/india-lab-history.json`
what it picked and how the previous run's pick then did in the live paper marks
(after the run, within the 5-a-day limit). That forward record is the real test of
the selection process; in-sample tables are not.

Daily-bar families added to `portfolio lab` in the same upgrade: Supertrend,
MACD, Bollinger reversion, 52-week-high breakout, NR7 breakout, Minervini trend
template, and risk-adjusted momentum rotation. On holdings and NIFTY 50
(2022-26), none beat buy-and-hold. The walk-forward pick tied hold on holdings
and lost to it on NIFTY 50. MACD and Bollinger lost after charges.

Momentum rotation, 10 years of NIFTY 50 daily bars (Yahoo, 2018-26): reset each year
to INR 1 lakh, every diversified 12-1 momentum setting (10-15 stocks, skip the latest
month, keep a holding while it ranks in the top 2k) beat equal-weight holding. But as
one continuous portfolio, holding made +240% and only 7 of 39 momentum settings beat
it, with deeper drawdowns. Picking the best rule each year made +122% against +179%
for holding. Not promoted. Both use today's NIFTY 50 members, which flatters
momentum and holding alike (survivorship).

## Stock groups (character and news activity)

`groups` (`india/profile.py`) profiles each stock over the last 4 years:

- **Character:** yearly volatility, beta to NIFTY 50, and the 10-day variance ratio.
  Above 1.1 the stock is *trending* (moves continue); below 0.9 it is *reverting*.
- **Shock days:** a 3%+ move on 2x volume, as a stand-in for news days.

Each stock goes into a group with a paper "watch" rule:

| group | watch rule |
| --- | --- |
| trending | buy a close above the 55-day high in an uptrend, sell a close below the 20-day low |
| reverting | hold while above the 200-day average (2% band); no reversion rule, see below |
| neutral | hold while above the 200-day average (2% band) |

News-active stocks are the top ~10%: 7.5+ shock days a year, or 20+ headlines a week with `--with-news`.

Writes `journal/india-groups.json` (universe) and `portfolio/groups.json` (holdings,
never committed). The `portfolio check --final` run adds `GROUP` lines when a holding's
group rule fires. Those are virtual trades; the user's own holding is their call.

Why groups are built on character and not on "each stock's best strategy" (Dec 2026,
61 stocks, chosen on 2018-22 and checked on 2023-26):

- Each stock's best family on the train years ranked 4.8 of 10 on the test years. Random
  would rank about 5.5. Per-stock picks made +56% against +89% for holding.
- Character carried over: correlation 0.46 between the two periods. Trend rules beat
  reversion rules by 85 points on trenders against 52 on reverters.
- How a stock reacted to past shocks did not carry over (17 of 34, a coin flip).
- On 2023-26 holding beat every group's rule on return. The rules mostly cut the
  drawdown. Treat groups as a way to watch, not as an edge.
- Re-checked on the NIFTY 500 (`universe/nifty500.txt`, 371 stocks with history):
  - per-stock picks ranked 5.36 of 10 (random 5.5);
  - character carry-over was 0.23;
  - shock reaction carried over in 99 of 201, a coin flip;
  - trend rules beat reversion rules in every group, reverters included (+273% vs +12%),
    so reverters get the trend guard;
  - holding beat every rule. These are today's members, so survivorship flatters holding.

## News factor

`india/news.py` scores headlines per stock with a finance word list. Good words include
"beats estimates", "upgrade" and "order win"; bad ones include "probe", "downgrade" and
"misses estimates". Each headline is clipped to -1..+1, and the last 24 hours count double.
Sources: Yahoo's RSS feed always, and Google News RSS when the environment allows
news.google.com (much better coverage of Indian stocks).

- `news --log` scores the NIFTY 50 and keeps the day in `journal/india-news-log.json`.
  `--news-active` adds the news-active NIFTY 500 stocks from the last `groups` run.
- `journal mark` stamps each new mark with its stock's news score. It flags
  `NEWS AGAINST` when the news points the other way (bad news on a buy, good news on
  a short). `journal report` shows the forward test: settled live marks with the
  news, against it, and with none.
- `portfolio check` adds `NEWS good/bad on <holding>` alerts for strong headlines (once
  each), and warns on a Groww idea if the stock has bad news.
- Only headlines that name the company count (aliases such as Airtel, HUL, SBI, L&T).
  Market roundups ("Sensex crashes"), foreign namesakes ("Tecsys (TCS:CA)") and price
  recaps ("Axis Bank slides Thursday") are kept but not scored: a recap restates the
  chart, it is not news. Google News allows few requests a second: 2 workers, with backoff.
- The word list cannot judge size: a INR 2 lakh penalty scores like a big one.
- There is no free archive of past Indian headlines, so news cannot be backtested.
  It stays a warning, never a trade trigger or veto, until the forward record shows
  trades with the news beating trades against it.

## Holdings: strategy lab and trend guard

The user's holdings live in `portfolio/holdings.json` (personal: gitignored,
never commit anything under `portfolio/`).

- `portfolio lab` scores daily-bar strategy families on about five years of the
  holdings (and NIFTY 50 as a check), calendar year by calendar year, with
  delivery charges, deciding at the close and filling at the next open
  (`india/lab.py`). It also runs an honest rolling walk-forward: pick on the
  earlier years, score on the next. Writes `portfolio/lab.json`.
  As of Dec 2026, buy-and-hold beat every timing rule on total return on both
  universes. Trend rules (50/200 cross, 200-day band) gave up upside but lost
  less in down years. Rotation looked best in-sample but lost to holding once
  picked walk-forward. Dip-buying lost every year after charges.
- `portfolio check` (each scheduled run) applies the lab's choice for live paper
  use (`india/guard.py`):
  - **trend guard**: two shadow books at the user's real quantities, *do nothing*
    and *the 50/200 rule* (step aside while the 50-day average is under the
    200-day, buy back above). Debt funds and gold bonds stay held. It's a risk
    signal, not a profit promise.
  - **breakout book**: INR 1 lakh of virtual cash; while 50 > 200, buy a close
    above the 55-day high, sell a close below the 20-day low.
  - **TREND alerts**: only when a 50/200 cross happens or a 55-day breakout
    prints in an uptrend.
  - Decisions are taken only on the `--final` (after-close) run and fill at the
    next session's open.
- Real-money ("consider on Groww") alerts still need the confidence gate: 30+
  backtest trades averaging 0.3 %+ after charges AND a profitable 10-session
  paper record. Never place orders; the user decides.

## What it writes

| file | what |
| --- | --- |
| `trader/india-daily.json` | indices, breadth, every stock's 1/5/20-day change, DMA distance, RSI, volume multiple, tags |
| `trader/india-orb.json` | the day's signals, and how each played out once the session is over |
| `trader/india-backtest.json` | summary by group (all, capped account, long, short, entry time), by symbol, every trade |
| `trader/india-news.json` | headlines |
| `data/paper_ledger.sqlite3` | `--record`: simulated entry and exit fills, idempotent per symbol per day |

## Feeds

- **yahoo**: free, no key, `SYMBOL.NS`, `^NSEI`, `^NSEBANK`. Unofficial: it can
  lag or rate-limit. 5-minute bars reach back about 60 days.
- **kite**: Zerodha Kite Connect, market data only (`instruments`,
  `historical_data`). Needs `KITE_API_KEY` in `.env` and a same-day access
  token. Kite tokens expire every morning around 06:00 IST. The user logs in
  once a day through `backend/kite_auth.py` (`/kite/login`), which stores the
  token in `TOKEN_DB_PATH`. Never ask for the API key, secret or token in chat.
  In a cloud session, ask for the token through the session's secure credential
  form for `api.kite.trade` instead (header `Authorization`, prefix `token`, value
  `api_key:access_token`).

## How to report

Lead with the answer, then the evidence:

1. The market: NIFTY 50 and NIFTY BANK from the open and against their 20 and
   50 DMAs, breadth.
2. Today's signals and, after 15:30, how they played out in R and INR net of
   costs.
3. The replay: win rate, average R gross and net, costs, profit factor, max
   drawdown. Say plainly when the rule loses money after costs. Gross edge
   near zero with costs of about 0.1 to 0.2R a trade means the rule loses.
4. What changes the picture (stop width, target, entry window, side) and how
   many trades that rests on. Sixty sessions are a single market regime. A
   variant picked because it did best on the same 60 days is overfit until it
   holds on days it was not chosen on.

A replay is a simulation built from 5-minute bars, not a prediction. Stops can
fill past their price in a fast market or at a gap. Not financial advice.
