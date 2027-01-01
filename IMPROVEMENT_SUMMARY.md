# Can LORAS be improved honestly?

Educational research only. Not investment advice.

## Short answer

No change is worth switching to.

The earlier rules were locked in `PREREGISTRATION.md` before any of these tests were run. The last 18 months, from 1 July 2025 through 30 December 2026, were held back and opened only once.

On the earlier development years, the weekly trading rule looked best. On the held-back months it did clearly worse than the current corrected rules. That is the opposite of a reliable improvement.

One other change, volatility targeting, did better on the held-back months. It did worse on the development years, so it was not the locked pick. Choosing it now, after seeing the held-back results, would break the test. It is reported below and not adopted.

The audit's corrected baseline numbers stay as they were: 22.0% yearly growth, 48.1% volatility, Sharpe 0.59, worst drop -51.6%. This study does not replace those figures.

## What was tested

The starting point is the corrected LORAS version: decide on yesterday's close, trade the next day, and pay trading costs.

Five changes were tried one at a time, then one combined version:

1. Trade less often: check the signal once a week, and require price to clear the 50-day average by 2% before switching.
2. Pay the Treasury bill rate on cash, using the public FRED DTB3 series.
3. Aim for about 40% yearly volatility, and never use more than 1x exposure.
4. Require agreement from 20, 50, 100, and 200-day averages, instead of one trend switch.
5. Cut exposure in half when Bitcoin perpetual funding is extremely high. Deribit history covered the full sample, so this test was run. Binance and Bybit were unavailable from this environment.

Sharpe here is measured after subtracting the Treasury bill rate, so cash interest does not look like trading skill.

## Results

Development is 10 April 2021 through 30 June 2025. Holdout is 1 July 2025 through 30 December 2026. Yahoo had no 31 December 2026 bar, so the sample ends on 30 December 2026.

| Version | Period | Yearly growth | Volatility | Sharpe | Sortino | Worst drop | Yearly turnover | Sharpe range | Deflated Sharpe |
|---|---|---:|---:|---:|---:|---:|---:|---|---:|
| Current corrected rules | Development | 21.5% | 53.3% | 0.58 | 0.47 | -51.6% | 48.6x | -0.36 to 1.69 | 0.84 |
| Current corrected rules | Holdout | 23.2% | 28.9% | 0.73 | 0.55 | -18.5% | 29.2x | -0.73 to 2.14 | 0.71 |
| 1. Trade less often | Development | 31.5% | 55.1% | 0.71 | 0.62 | -64.3% | 28.9x | -0.28 to 1.78 | 0.90 |
| 1. Trade less often | Holdout | 6.5% | 29.4% | 0.23 | 0.15 | -31.3% | 19.3x | -1.43 to 1.64 | 0.47 |
| 2. T-bill cash | Development | 21.4% | 53.3% | 0.58 | 0.44 | -51.6% | 48.6x | -0.36 to 1.69 | 0.84 |
| 2. T-bill cash | Holdout | 23.1% | 28.9% | 0.73 | 0.54 | -18.5% | 29.2x | -0.73 to 2.13 | 0.71 |
| 3. Volatility target | Development | 18.9% | 41.3% | 0.55 | 0.45 | -42.1% | 22.6x | -0.44 to 1.70 | 0.83 |
| 3. Volatility target | Holdout | 22.1% | 23.7% | 0.80 | 0.61 | -14.6% | 15.1x | -0.79 to 2.23 | 0.74 |
| 4. Four-average trend | Development | 22.5% | 55.0% | 0.59 | 0.53 | -56.8% | 57.9x | -0.37 to 1.71 | 0.85 |
| 4. Four-average trend | Holdout | 13.8% | 30.4% | 0.45 | 0.37 | -20.5% | 38.1x | -1.13 to 1.84 | 0.58 |
| 5. Funding filter | Development | 22.4% | 52.6% | 0.59 | 0.48 | -51.6% | 49.3x | -0.37 to 1.73 | 0.85 |
| 5. Funding filter | Holdout | 23.2% | 28.9% | 0.73 | 0.55 | -18.5% | 29.2x | -0.73 to 2.14 | 0.71 |
| All changes together | Development | 17.6% | 41.4% | 0.52 | 0.41 | -47.5% | 20.4x | -0.42 to 1.59 | 0.81 |
| All changes together | Holdout | 14.0% | 22.7% | 0.52 | 0.37 | -15.6% | 13.3x | -1.10 to 1.83 | 0.61 |

The Sharpe range is a 95% bootstrap interval. The deflated Sharpe is the chance the result is still positive after allowing for the seven versions tried. The first published column was wrong: it used the yearly Sharpe in a formula that needs the daily Sharpe, which pushed almost every value to 1.00. The column above is the corrected calculation. A keep decision needed both a better holdout Sharpe than the current rules and a deflated Sharpe above 0.95. No version clears 0.95 on either period.

## Which changes helped on the holdout

- Trade less often: no. Holdout Sharpe fell from 0.73 to 0.23, and the deflated Sharpe fell to 0.47.
- T-bill cash: no. Results stayed essentially the same. The current rules already paid a T-bill rate on cash.
- Volatility target: its holdout Sharpe was higher, 0.80 versus 0.73, and the worst drop was smaller. It still does not count as a keep. It did not beat the current rules on the development years, and its holdout deflated Sharpe is 0.74, below the 0.95 bar.
- Four-average trend: no. Holdout Sharpe fell to 0.45.
- Funding filter: no. It never fired in the holdout, because funding stayed below the locked extreme line after July 2025. Holdout results match the current rules.
- All changes together: no. Holdout Sharpe fell to 0.52.

## Recommendation

Keep the current corrected rules.

Do not adopt the weekly 2% rule. It won the development comparison and then failed the holdout.

Do not adopt volatility targeting on this evidence. It is the only change that beat the current rules on the holdout, but the locked rule chose on development first, and there it lost. A later test would need a new holdout, not a second look at these same 18 months.

The live signal stays with the current corrected rules. As of 30 December 2026 the regime is bearish and the book is in cash.

![Equity and drawdown](reports/improvement_equity_drawdown.png)
