# Independent audit: LORAS crypto rotation backtest

Educational research only. Not investment advice.

This note records an independent review of the published BTC/ETH/SOL rotation notebook, a rerun of the original rules, and a corrected rerun. The original logic is still in the repo. Fixes live only in **corrected mode**.

## Verdict

The published fact sheet is **not a reliable measure of a tradable strategy**.

The rules are simple enough to write down, and the notebook does try to lag some daily signals. That is not the same as a methodical, out-of-sample test. The headline 76.5% “CAGR”, 1.60 Sharpe, and -41.6% max drawdown come from a short Yahoo sample, a lucky rebalance calendar, incomplete cost and stop modeling, and performance math that does not match the equity curve.

After next-bar execution, 10 bps per side, borrow on leverage, simulated stops, and 365-day crypto accounting, the same idea is much weaker: about **22% CAGR**, **Sharpe 0.59**, **max drawdown -52%** on the common window from April 2021 to 30 December 2026. That still beat buy-and-hold BTC in this sample, but a block bootstrap of the corrected Sharpe includes zero. The result is not statistically convincing.

## What Stephen’s sheet actually showed

A faithful rerun of the published notebook reproduces the attached sheet:

| Item | Published sheet | Independent rerun |
|---|---|---|
| Last bar | 2026-12-29 | 2026-12-29 |
| BTC price | $48,033.08 | $48,033.08 |
| Displayed CAGR / vol / Sharpe / max DD | 76.5% / 47.9% / 1.60 / -41.6% | 76.5% / 47.9% / 1.60 / -41.6% |
| Regime | BEARISH | BEARISH |
| BTC row | Alloc 32.0%, Lev 0.0x, CASH | Same |
| ETH / SOL | BLOCKED | Same |

So the sheet is a real output of this code. The problem is what the code is measuring.

## Issues, ranked by impact

### 1. Same-bar decisions manufacture most of the edge

Daily trend and breakout flags in the original notebook are lagged by one bar. That part is fine.

The monthly allocation is not. On each rebalance bar the notebook reads that day’s close, sets weights, and then books that same day’s close-to-close return. A close-based breakout or a strong up day is therefore allowed to “trade” the move that already happened.

A same-bar version of the corrected engine, with no costs and no stops, prints a CAGR above 500% on the common window. The same engine with next-bar decisions falls to about 34% before costs. Almost all of the spectacular curve is timing, not a durable forecast.

The published daily loop also uses `iloc[-2]` after `loc[:day]`, which is easy to get wrong and hard to audit. Corrected mode makes the decision date explicit: yesterday’s close decides, today’s session is the fill.

### 2. The “walk-forward” is not out of sample, and the rebalance clock is fragile

`TRAIN_WINDOW_YEARS = 1` does not train anything. No parameter is fit on a rolling window. SMA 50, EMA 10/40, RSI 14, Donchian 20, ATR 14×2.5, 2x leverage, and the 21-bar rebalance step are fixed constants. The README already admits there is no out-of-sample validation. Calling the loop walk-forward overstates the test.

The 21-bar clock is worse than a fixed parameter. It starts after 252 crypto bars, which is not even one crypto year. Shifting that start by a few days, with otherwise identical next-bar rules and no costs, moves CAGR on the April 2021–December 2026 window from about **32% to 96%**. The published start date sits toward the lucky end of that range.

Corrected mode rebalances on calendar month-end, using the prior close, and does not search for a better clock.

### 3. Costs, leverage, and stops are not what the fact sheet claims

The sheet says “Hard Stop Loss based on ATR Trailing Stop.” The notebook only draws a stop under the live table. The backtest never exits when price trades through it. The drawn level is also not a trailing stop: it is today’s close minus 2.5×ATR, so it falls when price falls.

Trading cost is `abs(position) × 0.0001` every day, whether or not anything traded. That is a holding tax, not a fill model. There is no 10 bp bid/ask, no slippage, and no realistic borrow or perpetual funding on the 2x sleeve. When exposure exceeds 1, the notebook charges only the T-bill rate on the borrowed amount.

Turnover is high because leverage flips every day with the EMA and breakout flags. Corrected-mode annual turnover is about **44×** capital. At 10 bps per side that is a real drag, and 2x days also pay a 10% annual borrow charge in the corrected run.

### 4. The printed CAGR, Sharpe, and vol do not match the chart

The KPI box uses:

- average daily return × 252, labeled CAGR
- daily vol × √252
- that ratio as Sharpe, with no cash rate subtracted

Crypto trades 365 days a year. Compound growth on the published path is far above 76.5%. On refreshed original logic through 2026-12-30, the equity curve finishes near **536×**, which is a geometric CAGR near **183%**, while the old formula still prints a much smaller “CAGR”. The log chart and the KPI box are telling two different stories.

Corrected mode reports geometric CAGR, √365 volatility, and Sharpe on excess return over the T-bill rate.

### 5. Data alignment quietly froze the sheet on 2026-12-29

Two fetch bugs kept the live date stale:

- Yahoo’s `end` date is exclusive, so `end=today` drops the current day.
- FRED holiday rows are NaN. `resample('D').ffill()` does not fill those existing NaNs. The inner join of prices to that series then drops later crypto bars. On 31 December 2026 the original fetch still ended on 29 December, even though 30 December closes were available.

Holiday NaNs also punched 89 holes in the published return series. Pandas skipped those days in the average and in the equity curve, so those sessions’ gains and losses never landed in the track record.

The 31 December 2026 bar was still open during this audit, so the refreshed sheets stop at the last completed close: **2026-12-30**.

### 6. Live-orders table contradicts itself

On the published sheet BTC shows **Alloc 32.0%**, **Lev 0.0x**, and **CASH**. That is not a data error. The table prints the momentum target weight even when the trend filter has already set leverage to zero. Actual exposure was 0%. ETH and SOL were correctly blocked because BTC was below its 50-day average, but the BTC weight was not renormalized, so 68% of the target book was silently cash even before the trend filter.

Corrected mode prints actual exposure: weight × leverage. Stops are shown only when a position is actually on.

### 7. Universe, Donchian definition, and benchmark caveats

BTC, ETH, and SOL are survivors. SOL’s Yahoo history starts on 2020-04-10, and the notebook drops every earlier BTC/ETH day. Picking SOL after its 2020–21 run is hindsight. A three-coin momentum book will look better than a rule that had to choose among coins that later died.

The sheet says Donchian “20-day highs.” The code uses 20-day closing prices. Close breakouts fire more often than high breakouts, so the 2x sleeve is easier to trigger than the write-up says.

The BTC benchmark is a fair buy-and-hold on the same dates, but it is fully invested while the strategy sits in cash about 45% of the time. That flat cash is why the equity curve has long horizontal stretches: EMA10 below EMA40 sets leverage to 0, and the BTC guard can also zero the alts. Cash is a real part of the rule, but it also flatters drawdown versus a fully invested coin.

Yahoo daily crypto bars are usable for a research sketch and weak as an execution record. They are not exchange prints, and they can arrive late or blank, as the first download in this audit did.

## Before / after on a common window

Published original metrics use the old 252-day display formulas and the 2020-12-18 to 2026-12-29 window. Every other row below uses 2021-04-10 to 2026-12-30, geometric CAGR, 365-day volatility, and Sharpe versus T-bills.

| Book | CAGR | Vol | Sharpe | Max DD | Annual turnover |
|---|---:|---:|---:|---:|---:|
| Published original, fact-sheet formulas | 76.5%* | 47.9%* | 1.60* | -41.6% | n/a |
| Original logic, same later window | 101.6% | 50.5% | 1.56 | -39.0% | 41× |
| Corrected, same-bar, no costs or stops | 502.2% | 69.5% | 2.86 | -41.8% | 35× |
| Corrected, next-bar only | 33.7% | 49.5% | 0.78 | -56.6% | 30× |
| Corrected, next-bar + costs and borrow | 29.2% | 49.5% | 0.71 | -56.6% | 30× |
| Corrected, next-bar + stops | 27.9% | 48.0% | 0.68 | -51.3% | 44× |
| **Corrected full** | **22.0%** | **48.1%** | **0.59** | **-51.6%** | **44×** |
| BTC buy-and-hold | -2.7% | 55.1% | 0.16 | -76.6% | n/a |
| Equal-weight BTC/ETH/SOL, monthly, 10 bp | 12.8% | 70.1% | 0.47 | -84.7% | n/a |

\*Arithmetic 252-day display, not geometric CAGR.

Corrected full still beat BTC and the equal-weight basket in this sample, mostly by sitting in cash during weak tapes. It did **not** keep the published risk-adjusted profile.

## Parameter sensitivity

Corrected mode, SMA 30/50/100 and Donchian 10/20/55. No variant was selected after the fact.

| SMA | Donchian | CAGR | Sharpe | Max DD |
|---:|---:|---:|---:|---:|
| 30 | 10 | 26.4% | 0.66 | -50.8% |
| 30 | 20 | 25.7% | 0.65 | -49.9% |
| 30 | 55 | 24.7% | 0.64 | -49.9% |
| 50 | 10 | 22.6% | 0.60 | -51.6% |
| **50** | **20** | **22.0%** | **0.59** | **-51.6%** |
| 50 | 55 | 21.2% | 0.57 | -51.6% |
| 100 | 10 | 19.0% | 0.53 | -54.1% |
| 100 | 20 | 18.4% | 0.53 | -54.1% |
| 100 | 55 | 16.2% | 0.49 | -54.1% |

The published 50/20 pair is not a lone spike, but every honest variant lives in a modest Sharpe band around 0.5–0.7. None recover the advertised 1.60.

## Statistical check

A 21-day block bootstrap, 2,000 draws, on corrected excess returns:

- Corrected Sharpe 0.59, 95% interval **-0.26 to 1.49**, share of draws ≤ 0: **10%**
- BTC Sharpe 0.16, 95% interval -0.62 to 1.03

The corrected Sharpe is not distinguishable from zero at a conventional 5% cutoff. The original refreshed Sharpe looks “significant” only because the return series still contains the biases above.

## Live signal on the newest completed bar

As of **2026-12-30**:

- BTC $49,938.20, 50-day average about $54,014 → regime **BEARISH**
- ETH $1,594.56, SOL $60.37
- Trend filter is off, so leverage is 0x
- Corrected desk: BTC 0% CASH, ETH and SOL BLOCKED. No position, so no live stop.

The 2026-12-31 bar was incomplete during this run and was not used.

## What changed in the repo

- `loras_strategy.py` keeps the original engine and adds a clearly labeled corrected engine.
- Data fetch now runs through the latest completed daily close and no longer lets the T-bill calendar truncate crypto prices.
- `run_factsheet.py` and `run_audit.py` regenerate the sheets and the comparison numbers.
- The notebook defaults to corrected mode and can still run original mode.
- Original published logic is unchanged when `published_snapshot=True` is used for reproduction.

## How to rerun

```bash
pip install -r requirements.txt
python run_factsheet.py --mode both
python run_audit.py
```

## Limits of this audit

This is still a daily Yahoo study. It does not model exchange outages, liquidation, taxes, or live perpetual funding prints. The 10 bp and 10% borrow assumptions are deliberately plain, not a broker quote. A better historical tape could move the corrected numbers. It would not restore the published 76.5% / 1.60 sheet as a fair result.
