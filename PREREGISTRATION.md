# Preregistration: honest LORAS improvement tests

Written and committed before any variant backtest was run.

Educational research only. Not investment advice.

## Question

Can the audited corrected LORAS rules produce a higher holdout Sharpe, after costs and next-day fills, without look-ahead?

The published audit baseline is left unchanged: corrected mode, common window, 22.0% CAGR, 48.1% vol, Sharpe 0.59, max drawdown -51.6%, about 44x turnover. This study does not rewrite those audit figures.

## Sample and holdout

- Prices: Yahoo daily BTC-USD, ETH-USD, SOL-USD, same cleaning rules as corrected mode.
- Sample end: the latest Yahoo daily bar whose UTC date is strictly before the run date. If a completed day is missing from Yahoo, the sample ends on the last available completed bar.
- Holdout: the final 18 calendar months of that sample. If the sample ends on date `E`, the holdout starts on the day after `E` minus 18 months. Example locked here: if `E` is 2026-12-30, development ends 2025-06-30 and the holdout is 2025-07-01 through 2026-12-30.
- Development: every corrected-mode trading day before the holdout start, after the same 365-bar warmup used by the corrected baseline.
- The holdout stays sealed until every development result is written and the recommended variant is chosen. The holdout is then opened once and reported whether it is good or bad.

## Shared honesty rules

These apply to the baseline and every variant:

- Decisions use the prior completed close. The position earns the next session.
- Cost: 10 basis points per side on turnover.
- If exposure exceeds 1.0, borrow cost is 10% a year on the borrowed amount, plus the T-bill rate.
- ATR trailing stops stay on, using only information available before the session, with the same gap fill as corrected mode.
- No parameter is chosen after seeing holdout results.
- Sharpe and Sortino use excess returns over the T-bill rate, so cash interest is not counted as skill.
- T-bill rate for excess-return scoring: FRED DTB3, lagged one calendar day, forward-filled, divided by 365.

## Baseline

The study baseline is the current corrected engine, unchanged:

- Monthly momentum weights from the prior close.
- BTC below its 50-day average blocks ETH and SOL.
- Daily EMA(10) vs EMA(40) sets 0x or 1x.
- A prior 20-day high breakout sets 2x.
- Cash earns the corrected-mode T-bill proxy already in that engine.
- Stops, costs, and next-day fills as above.

## Variants

Each change is tested alone against the baseline. Then one combined version applies every change that has real data. No other combinations are tried.

### Change 1 — lower turnover

Two fixed rules, used together, because daily on/off flips are the turnover source:

- Weekly decisions: trend, breakout, and hysteresis update only on the Friday close, or on the last session of the week if Friday is missing. The new position is held from the next session until the next weekly decision. Stops still work every day.
- 2% hysteresis around each coin's own 50-day average: a coin that is out may enter only if its close is more than 2% above that average; a coin that is in stays in until its close is more than 2% below that average.

Reason for 2%: about one ordinary daily crypto move, large enough to ignore small crosses and small enough not to wait for a new regime. Reason for Friday: one decision a week, using a completed week.

No other band or weekday is tried.

### Change 2 — T-bill interest on cash

Idle cash earns FRED DTB3, the 3-month Treasury bill secondary-market rate.

- Download the public FRED CSV `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3`. A `FRED_API_KEY` is not required for that file.
- Use the latest DTB3 value dated strictly before the session.
- Daily cash rate = `(DTB3 / 100) / 365`.
- Missing holiday values are forward-filled after the lag.

This change does not alter signals. Sharpe still subtracts the same T-bill rate.

### Change 3 — volatility targeting, 1x cap

- First apply the baseline signal, except leverage cannot exceed 1.0. The 2x breakout sleeve is off.
- Then scale the whole book by `min(1.0, 0.40 / realized_vol)`.
- `realized_vol` is the standard deviation of the unscaled strategy's daily returns over the previous 60 sessions, times `sqrt(365)`, using only returns through yesterday.
- If fewer than 60 prior returns exist, the scale is 1.0, and the 1x cap still applies.
- Gross exposure after scaling cannot exceed 1.0.

Reason for 40%: close to the baseline's audited volatility, so the test is about smoother sizing rather than a quieter target chosen after the fact. Reason for 60 days: about one quarter, long enough to estimate volatility and short enough to react. Reason for 1x: the request's leverage cap.

No other target or lookback is tried.

### Change 4 — multi-horizon trend blend

Replace the EMA(10)/EMA(40) trend switch with four moving averages: 20, 50, 100, and 200 days.

- For each coin, the blend is the share of those four averages that the prior close is above.
- The coin may be held only if the blend is at least 0.50, meaning at least two of the four.
- If held, leverage is 1.0, or 2.0 if the baseline Donchian breakout is on.
- The 365-bar warmup already covers the 200-day average.

Reason: 20/50/100/200 are standard horizons, and a majority vote stops one average from flipping the book. No other vote threshold is tried.

### Change 5 — crowding filter from perpetual funding

Use Deribit `BTC-PERPETUAL` public funding history, `interest_8h`, because Binance and Bybit funding endpoints are blocked from this environment and OKX history is too short.

- For each session, crowding is the average `interest_8h` over the previous UTC day.
- If that average is above 0.0005, multiply target exposure by 0.5.
- If funding is missing for that day, do not cut exposure and do not invent a rate.
- If Deribit history covers less than 80% of development plus holdout sessions, skip this change and say so.

Reason for 0.0005: 0.05% per 8 hours is about 55% a year, well above ordinary funding, and is a round crowded-long line. No other threshold is tried.

### Combined version

Apply changes 1, 2, 3, 4, and 5 together, with the same fixed values. Order:

1. Weekly hysteresis and multi-horizon blend decide whether each coin is eligible.
2. Breakout can raise leverage only up to the change-3 cap of 1.0.
3. Funding can halve exposure.
4. Volatility targeting scales the book, still capped at 1.0.
5. Cash earns DTB3.

If change 5 is skipped for missing data, the combined version omits only that filter.

## What will be reported

For the baseline, each change, and the combined version, on development and on holdout:

- CAGR, volatility, Sharpe, Sortino, max drawdown, annual turnover
- 95% block-bootstrap Sharpe interval, 21-day blocks, 2,000 draws, seed 7
- Deflated Sharpe ratio using 7 trials: baseline plus five changes plus the combined version. If change 5 is skipped, trials = 6.

Sortino uses excess returns and downside deviation of those excess returns, annualized with `sqrt(365)`.

## Decision rule

1. Choose on development only. A challenger is eligible only if its development Sharpe is higher than the baseline development Sharpe.
2. If none are eligible, recommend the baseline.
3. If several are eligible, recommend the eligible challenger with the highest development Sharpe. Ties go to the simpler single change over the combined version.
4. Open the holdout once.
5. An improvement counts only if the recommended version beats the baseline holdout Sharpe and its holdout deflated Sharpe ratio is above 0.95.
6. A single change is worth keeping only if that same change, tested alone, beats the baseline holdout Sharpe and its own holdout deflated Sharpe exceeds 0.95. Otherwise it is not kept, even if it looked better in development.

## What will not be done

- No search over extra bands, lookbacks, funding cuts, or blend thresholds.
- No change to the audit's published corrected baseline numbers.
- No use of holdout results to revise a rule.
