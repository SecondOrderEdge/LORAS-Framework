"""
Honest LORAS improvement engine.

Rules and parameters are locked in PREREGISTRATION.md.
Educational research only. Not investment advice.
"""

from __future__ import annotations

import io
import math
import time
from dataclasses import dataclass
from typing import Dict, Optional

import numpy as np
import pandas as pd
import requests

from loras_strategy import (
    ALTS,
    StrategyConfig,
    calc_indicators_corrected,
    latest_completed_session,
)

TRIAL_NAMES_FULL = [
    "baseline",
    "change1_turnover",
    "change2_tbill_cash",
    "change3_vol_target",
    "change4_trend_blend",
    "change5_funding",
    "combined",
]


@dataclass(frozen=True)
class Variant:
    name: str
    weekly_hysteresis: bool = False
    dtb3_cash: bool = False
    vol_target: bool = False
    trend_blend: bool = False
    funding_filter: bool = False


VARIANTS = {
    "baseline": Variant("baseline"),
    "change1_turnover": Variant("change1_turnover", weekly_hysteresis=True),
    "change2_tbill_cash": Variant("change2_tbill_cash", dtb3_cash=True),
    "change3_vol_target": Variant("change3_vol_target", vol_target=True),
    "change4_trend_blend": Variant("change4_trend_blend", trend_blend=True),
    "change5_funding": Variant("change5_funding", funding_filter=True),
    "combined": Variant(
        "combined",
        weekly_hysteresis=True,
        dtb3_cash=True,
        vol_target=True,
        trend_blend=True,
        funding_filter=True,
    ),
}


def fetch_dtb3(index: pd.DatetimeIndex) -> pd.Series:
    """Public FRED DTB3 CSV. Lag one calendar day, then forward-fill."""
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3"
    last_err = None
    for attempt in range(4):
        try:
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()
            raw = pd.read_csv(io.StringIO(resp.text))
            raw.columns = ["date", "DTB3"]
            raw["date"] = pd.to_datetime(raw["date"])
            series = pd.to_numeric(raw["DTB3"], errors="coerce")
            series.index = raw["date"]
            cal = pd.date_range(series.index.min(), max(series.index.max(), index.max()), freq="D")
            series = series.reindex(cal).ffill()
            # Lag one day so the session cannot use a same-day unpublished print.
            lagged = series.shift(1).reindex(index).ffill().bfill()
            daily = (lagged / 100.0) / 365.0
            daily.name = "DTB3"
            return daily
        except Exception as exc:
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"DTB3 download failed: {last_err}")


def fetch_deribit_funding(start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    """Daily mean Deribit BTC-PERPETUAL interest_8h. Empty series if the download fails."""
    url = "https://www.deribit.com/api/v2/public/get_funding_rate_history"
    rows = []
    cursor = pd.Timestamp(start).normalize()
    end = pd.Timestamp(end).normalize()
    while cursor <= end:
        chunk_end = min(cursor + pd.Timedelta(days=20), end + pd.Timedelta(days=1))
        params = {
            "instrument_name": "BTC-PERPETUAL",
            "start_timestamp": int(cursor.timestamp() * 1000),
            "end_timestamp": int(chunk_end.timestamp() * 1000),
        }
        ok = False
        for attempt in range(4):
            try:
                resp = requests.get(url, params=params, timeout=30)
                resp.raise_for_status()
                payload = resp.json()
                rows.extend(payload.get("result") or [])
                ok = True
                break
            except Exception:
                time.sleep(1.2 * (attempt + 1))
        if not ok:
            return pd.Series(dtype=float, name="funding")
        cursor = chunk_end
        time.sleep(0.05)
    if not rows:
        return pd.Series(dtype=float, name="funding")
    frame = pd.DataFrame(rows)
    frame["ts"] = pd.to_datetime(frame["timestamp"], unit="ms", utc=True).dt.tz_localize(None)
    frame["day"] = frame["ts"].dt.normalize()
    daily = frame.groupby("day")["interest_8h"].mean().sort_index()
    daily.name = "funding"
    return daily


def holdout_bounds(sample_end: pd.Timestamp) -> tuple[pd.Timestamp, pd.Timestamp]:
    holdout_start = (sample_end - pd.DateOffset(months=18)) + pd.Timedelta(days=1)
    return pd.Timestamp(holdout_start), pd.Timestamp(sample_end)


def _week_decision_date(dates: pd.DatetimeIndex, asof: pd.Timestamp) -> pd.Timestamp:
    """Latest Friday on or before asof; if none, the earliest date."""
    prior = dates[dates <= asof]
    fridays = prior[prior.dayofweek == 4]
    if len(fridays):
        return fridays[-1]
    return prior[-1]


def _trend_blend_ok(prices: pd.Series, asof: pd.Timestamp) -> bool:
    window = prices.loc[:asof]
    if len(window) < 200:
        return False
    close = float(window.iloc[-1])
    votes = 0
    for n in (20, 50, 100, 200):
        ma = float(window.iloc[-n:].mean())
        votes += int(close > ma)
    return (votes / 4.0) >= 0.50


def run_variant(
    prices: pd.DataFrame,
    opens: pd.DataFrame,
    highs: pd.DataFrame,
    lows: pd.DataFrame,
    returns: pd.DataFrame,
    rf_baseline: pd.Series,
    dtb3: pd.Series,
    funding: pd.Series,
    variant: Variant,
    cfg: Optional[StrategyConfig] = None,
) -> Dict[str, pd.Series]:
    cfg = cfg or StrategyConfig(mode="corrected")
    dates = prices.index
    warmup = int(cfg.train_window_years * cfg.crypto_year_bars)
    warmup = max(warmup, 205)

    sig_map = {t: calc_indicators_corrected(prices[t], highs[t], lows[t], cfg) for t in cfg.tickers}
    sma50 = {t: prices[t].rolling(50).mean() for t in cfg.tickers}
    btc_sma = prices["BTC-USD"].rolling(cfg.sma_window).mean()

    cost_rate = cfg.cost_bps_per_side / 10000.0
    borrow_daily = cfg.borrow_rate_annual / float(cfg.crypto_year_bars)
    max_lev = 1.0 if variant.vol_target else cfg.max_leverage

    positions = {t: 0.0 for t in cfg.tickers}
    stop_level = {t: np.nan for t in cfg.tickers}
    trail_high = {t: np.nan for t in cfg.tickers}
    hyst_in = {t: False for t in cfg.tickers}

    current_weights = {t: 0.0 for t in cfg.tickers}
    last_rebalance_month = None
    held_targets = {t: 0.0 for t in cfg.tickers}

    oos_rets = []
    unscaled_rets = []
    turnover_hist = []
    exposure_hist = []

    start_i = warmup
    for i in range(start_i, len(dates)):
        day = dates[i]
        asof = dates[i - 1]
        decision_asof = _week_decision_date(dates, asof) if variant.weekly_hysteresis else asof

        month_key = (day.year, day.month)
        if last_rebalance_month != month_key:
            scores = {}
            for t in cfg.tickers:
                s = sig_map[t].loc[asof, "Mom_Score"]
                scores[t] = max(0.0, float(s)) if pd.notna(s) else 0.0
            total = sum(scores.values())
            current_weights = {t: (scores[t] / total if total > 0 else 0.0) for t in cfg.tickers}
            if float(prices["BTC-USD"].loc[asof]) < float(btc_sma.loc[asof]):
                for alt in ALTS:
                    current_weights[alt] = 0.0
            last_rebalance_month = month_key

        # Refresh targets on the decision close. Weekly mode refreshes only
        # when the decision date itself is the prior close, i.e. the session
        # after Friday.
        refresh = (not variant.weekly_hysteresis) or (decision_asof == asof) or (i == start_i)
        if refresh:
            raw_targets = {}
            for t in cfg.tickers:
                eligible = True
                if variant.weekly_hysteresis:
                    px = float(prices[t].loc[decision_asof])
                    ma = float(sma50[t].loc[decision_asof]) if pd.notna(sma50[t].loc[decision_asof]) else np.nan
                    if pd.isna(ma):
                        eligible = False
                    elif hyst_in[t]:
                        hyst_in[t] = px >= ma * 0.98
                        eligible = hyst_in[t]
                    else:
                        hyst_in[t] = px > ma * 1.02
                        eligible = hyst_in[t]

                if variant.trend_blend:
                    trend_on = _trend_blend_ok(prices[t], decision_asof)
                else:
                    trend_flag = sig_map[t].loc[decision_asof, "Trend"]
                    trend_on = pd.notna(trend_flag) and float(trend_flag) > 0

                lev = 0.0
                if eligible and trend_on:
                    brk = sig_map[t].loc[decision_asof, "Breakout"]
                    lev = max_lev if (pd.notna(brk) and float(brk) > 0 and max_lev > 1.0) else 1.0
                    if max_lev <= 1.0:
                        lev = 1.0
                raw_targets[t] = float(current_weights[t]) * float(lev)

            if variant.funding_filter and len(funding):
                # Funding known for the decision day, which is already complete.
                fval = funding.reindex([decision_asof]).iloc[0] if decision_asof in funding.index else np.nan
                if pd.notna(fval) and float(fval) > 0.0005:
                    raw_targets = {t: v * 0.5 for t, v in raw_targets.items()}

            held_targets = raw_targets

        target = dict(held_targets)

        # Unscaled return path for the vol estimate uses these targets before scaling.
        scale = 1.0
        if variant.vol_target and len(unscaled_rets) >= 60:
            realized = float(np.std(unscaled_rets[-60:], ddof=1) * np.sqrt(365))
            if realized > 1e-8:
                scale = min(1.0, 0.40 / realized)
        scaled = {t: target[t] * scale for t in cfg.tickers}
        gross = sum(scaled.values())
        if variant.vol_target and gross > 1.0:
            scaled = {t: v / gross for t, v in scaled.items()}

        turnover = 0.0
        for t in cfg.tickers:
            turnover += abs(scaled[t] - positions[t])
            positions[t] = scaled[t]
            if positions[t] <= 0:
                stop_level[t] = np.nan
                trail_high[t] = np.nan
            elif pd.isna(stop_level[t]):
                atr_asof = sig_map[t].loc[asof, "ATR"]
                px_asof = float(prices[t].loc[asof])
                if pd.notna(atr_asof):
                    trail_high[t] = px_asof
                    stop_level[t] = px_asof - cfg.atr_multiplier * float(atr_asof)

        day_ret = 0.0
        unscaled_day = 0.0
        held_exposure = 0.0
        unscaled_exposure = 0.0
        for t in cfg.tickers:
            pos = positions[t]
            raw_pos = target[t]
            prev_close = float(prices[t].loc[asof])
            stopped = False
            fill_ret = None
            if pos > 0 and pd.notna(stop_level[t]):
                day_low = float(lows[t].loc[day])
                day_open = float(opens[t].loc[day]) if pd.notna(opens[t].loc[day]) else prev_close
                if day_low <= float(stop_level[t]):
                    fill = day_open if day_open < float(stop_level[t]) else float(stop_level[t])
                    fill_ret = fill / prev_close - 1.0
                    day_ret += pos * fill_ret
                    turnover += abs(pos)
                    positions[t] = 0.0
                    stop_level[t] = np.nan
                    trail_high[t] = np.nan
                    stopped = True
            r = float(returns.loc[day, t]) if pd.notna(returns.loc[day, t]) else 0.0
            if not stopped and pos != 0:
                day_ret += pos * r
                held_exposure += pos
            if raw_pos != 0:
                unscaled_day += raw_pos * (fill_ret if fill_ret is not None else r)
                if fill_ret is None:
                    unscaled_exposure += raw_pos

        cash_rate = float(dtb3.loc[day]) if variant.dtb3_cash and day in dtb3.index and pd.notna(dtb3.loc[day]) else (
            float(rf_baseline.loc[day]) if day in rf_baseline.index and pd.notna(rf_baseline.loc[day]) else 0.0
        )
        cash = 1.0 - held_exposure
        if cash >= 0:
            day_ret += cash * cash_rate
        else:
            day_ret += cash * (cash_rate + borrow_daily)
        day_ret -= turnover * cost_rate

        unscaled_cash = 1.0 - unscaled_exposure
        if unscaled_cash >= 0:
            unscaled_day += unscaled_cash * cash_rate
        unscaled_rets.append(unscaled_day)

        for t in cfg.tickers:
            if positions[t] > 0:
                px = float(prices[t].loc[day])
                atr = float(sig_map[t].loc[day, "ATR"]) if pd.notna(sig_map[t].loc[day, "ATR"]) else np.nan
                trail_high[t] = px if pd.isna(trail_high[t]) else max(float(trail_high[t]), px)
                if pd.notna(atr):
                    candidate = float(trail_high[t]) - cfg.atr_multiplier * atr
                    stop_level[t] = candidate if pd.isna(stop_level[t]) else max(float(stop_level[t]), candidate)

        oos_rets.append(day_ret)
        turnover_hist.append(turnover)
        exposure_hist.append(sum(positions.values()))

    idx = dates[start_i:]
    return {
        "returns": pd.Series(oos_rets, index=idx, name=variant.name),
        "turnover": pd.Series(turnover_hist, index=idx, name="turnover"),
        "exposure": pd.Series(exposure_hist, index=idx, name="exposure"),
    }


def _norm_ppf(p: float) -> float:
    # Acklam approximation, sufficient for the deflated Sharpe cutoff.
    if p <= 0.0 or p >= 1.0:
        raise ValueError("p must be in (0, 1)")
    a = [ -3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02, 1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00 ]
    b = [ -5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02, 6.680131188771972e01, -1.328068155288572e01 ]
    c = [ -7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00, -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00 ]
    d = [ 7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00 ]
    plow = 0.02425
    phigh = 1 - plow
    if p < plow:
        q = np.sqrt(-2 * np.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p > phigh:
        q = np.sqrt(-2 * np.log(1 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def deflated_sharpe(rets: pd.Series, rf: pd.Series, trial_sharpes: list[float], n_trials: int) -> float:
    """Bailey and Lopez de Prado deflated Sharpe.

    The test uses the per-period Sharpe, mean/std of daily excess returns.
    The annualized Sharpe reported elsewhere is sqrt(365) times larger and
    must not be plugged into this formula. trial_sharpes are the annualized
    Sharpes of the variants tried on the same sample; they are converted
    back to per-period units before the trial variance is measured.
    """
    excess = (rets - rf.reindex(rets.index).fillna(0.0)).dropna()
    n = len(excess)
    if n < 10 or excess.std(ddof=1) == 0:
        return np.nan
    sr = float(excess.mean() / excess.std(ddof=1))
    skew = float(excess.skew())
    kurt = float(excess.kurt()) + 3.0  # pandas kurt is excess; formula wants Pearson kurtosis
    trial_daily = [s / np.sqrt(365) for s in trial_sharpes]
    sr_std = float(np.std(trial_daily, ddof=1)) if len(trial_daily) > 1 else 0.0
    gamma = 0.5772156649
    if n_trials <= 1 or sr_std == 0:
        sr_star = 0.0
    else:
        sr_star = sr_std * (
            (1 - gamma) * _norm_ppf(1 - 1.0 / n_trials)
            + gamma * _norm_ppf(1 - 1.0 / (n_trials * np.e))
        )
    denom = np.sqrt(max(1e-12, 1 - skew * sr + ((kurt - 1) / 4.0) * sr * sr))
    z = (sr - sr_star) * np.sqrt(n - 1) / denom
    return float(_norm_cdf(z))


def period_metrics(rets: pd.Series, rf: pd.Series, turnover: pd.Series) -> dict:
    r = rets.dropna()
    excess = r - rf.reindex(r.index).fillna(0.0)
    equity = (1.0 + r).cumprod()
    years = len(r) / 365.0
    cagr = float(equity.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 and equity.iloc[-1] > 0 else np.nan
    vol = float(r.std(ddof=1) * np.sqrt(365))
    sharpe = float(excess.mean() / r.std(ddof=1) * np.sqrt(365)) if r.std(ddof=1) > 0 else np.nan
    downside = excess[excess < 0]
    down_dev = float(np.sqrt((downside ** 2).mean()) * np.sqrt(365)) if len(downside) else np.nan
    sortino = float(excess.mean() * 365 / down_dev) if down_dev and down_dev > 0 else np.nan
    dd = float((equity / equity.cummax() - 1.0).min())
    ann_to = float(turnover.reindex(r.index).fillna(0.0).mean() * 365)
    return {
        "cagr": cagr,
        "vol": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_dd": dd,
        "ann_turnover": ann_to,
        "n_days": int(len(r)),
    }


def block_bootstrap_sharpe(rets: pd.Series, rf: pd.Series, block: int = 21, n_boot: int = 2000, seed: int = 7) -> dict:
    excess = (rets - rf.reindex(rets.index).fillna(0.0)).dropna().to_numpy()
    n = len(excess)
    rng = np.random.default_rng(seed)
    n_blocks = int(np.ceil(n / block))
    stats = np.empty(n_boot)
    for b in range(n_boot):
        starts = rng.integers(0, n, size=n_blocks)
        sample = np.concatenate([np.take(excess, range(s, s + block), mode="wrap") for s in starts])[:n]
        sd = sample.std(ddof=1)
        stats[b] = sample.mean() / sd * np.sqrt(365) if sd > 0 else np.nan
    stats = stats[np.isfinite(stats)]
    point = float(excess.mean() / excess.std(ddof=1) * np.sqrt(365))
    return {
        "sharpe": point,
        "ci_low": float(np.quantile(stats, 0.025)),
        "ci_high": float(np.quantile(stats, 0.975)),
    }
