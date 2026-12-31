"""
LORAS crypto rotation backtest.

Two modes:
  - original:  faithful port of the published notebook logic
  - corrected: next-bar execution, trading costs, borrow on leverage,
               simulated ATR trailing stops, and honest performance math

Educational research only. Not investment advice.
"""

from __future__ import annotations

import time
import warnings
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

TICKERS = ["BTC-USD", "ETH-USD", "SOL-USD"]
ALTS = ["ETH-USD", "SOL-USD"]
BENCHMARK = "BTC-USD"


@dataclass
class StrategyConfig:
    tickers: List[str] = field(default_factory=lambda: list(TICKERS))
    start_date: str = "2020-01-01"
    max_leverage: float = 2.0
    atr_period: int = 14
    atr_multiplier: float = 2.5
    sma_window: int = 50
    rsi_period: int = 14
    ema_fast: int = 10
    ema_slow: int = 40
    donchian_window: int = 20
    rebalance_bars: int = 21
    rebalance_rule: str = "calendar_month"  # corrected mode; original stays on 21-bar clock
    train_window_years: float = 1.0
    # original notebook constants
    original_year_bars: int = 252
    original_cost_drag: float = 0.0001
    # corrected-mode assumptions
    cost_bps_per_side: float = 10.0
    borrow_rate_annual: float = 0.10
    crypto_year_bars: int = 365
    mode: str = "corrected"


def _utc_today() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def latest_completed_session(now: Optional[datetime] = None) -> pd.Timestamp:
    """Crypto daily bars on Yahoo are UTC days. Today's bar is incomplete until 00:00 UTC."""
    now = now or _utc_today()
    return pd.Timestamp(now.date()) - pd.Timedelta(days=1)


def _download_yahoo(tickers: List[str], start: str, end: str, retries: int = 4) -> pd.DataFrame:
    import yfinance as yf

    last_err = None
    for attempt in range(retries):
        try:
            raw = yf.download(
                tickers,
                start=start,
                end=end,
                progress=False,
                auto_adjust=False,
                threads=False,
            )
            if raw is None or raw.empty:
                raise RuntimeError("empty Yahoo download")
            close = raw["Adj Close"] if isinstance(raw.columns, pd.MultiIndex) else raw.get("Adj Close", raw.get("Close"))
            if isinstance(close, pd.DataFrame) and close.isna().all().any():
                raise RuntimeError("Yahoo returned all-NaN prices for one or more tickers")
            return raw
        except Exception as exc:  # pragma: no cover - network flake
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Yahoo download failed: {last_err}")


def _extract_ohlc(raw: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    if isinstance(raw.columns, pd.MultiIndex):
        level0 = raw.columns.get_level_values(0)
        price_field = "Adj Close" if "Adj Close" in level0 else "Close"
        prices = raw[price_field].copy()
        opens = raw["Open"].copy() if "Open" in level0 else prices.copy()
        highs = raw["High"].copy() if "High" in level0 else prices.copy()
        lows = raw["Low"].copy() if "Low" in level0 else prices.copy()
    else:
        prices = (raw["Adj Close"] if "Adj Close" in raw.columns else raw["Close"]).to_frame()
        opens = raw["Open"].to_frame() if "Open" in raw.columns else prices.copy()
        highs = raw["High"].to_frame() if "High" in raw.columns else prices.copy()
        lows = raw["Low"].to_frame() if "Low" in raw.columns else prices.copy()
    return prices, opens, highs, lows


def fetch_risk_free(start: str, end: str, index: pd.DatetimeIndex, day_count: int) -> pd.Series:
    """3-month T-bill, forward-filled onto the crypto calendar. day_count is 252 or 365."""
    try:
        import pandas_datareader as pdr

        rf = pdr.get_data_fred("DGS3MO", start=start, end=end)
        series = rf.iloc[:, 0].astype(float)
        series = series.reindex(pd.date_range(series.index.min(), max(series.index.max(), index.max()), freq="D"))
        series = series.ffill().bfill()
        daily = (series / 100.0) / float(day_count)
        daily = daily.reindex(index).ffill().bfill()
        daily.name = "RiskFree"
        return daily
    except Exception:
        fallback = pd.Series(0.04 / float(day_count), index=index, name="RiskFree")
        return fallback


def fetch_market_data(
    cfg: StrategyConfig,
    published_snapshot: bool = False,
) -> Dict[str, pd.DataFrame]:
    """
    published_snapshot=True reproduces the original notebook fetch:
    yfinance end=today (exclusive), dropna, inner-join to FRED after a
    resample that does not fill holiday NaNs. That path currently ends
    on 2026-12-29.

    Otherwise fetch through the latest completed daily close and keep
    every crypto session.
    """
    today = _utc_today()
    if published_snapshot:
        end = today.strftime("%Y-%m-%d")
    else:
        # yfinance end is exclusive; ask for tomorrow so today's bar can arrive,
        # then drop the incomplete UTC day.
        end = (today + timedelta(days=1)).strftime("%Y-%m-%d")

    # Always download live prices. This project does not read a local price cache.
    print(
        f"Fresh Yahoo download {cfg.start_date} -> {end} "
        f"(exclusive end; incomplete UTC day is dropped unless published_snapshot=True)"
    )
    raw = _download_yahoo(cfg.tickers, cfg.start_date, end)
    prices, opens, highs, lows = _extract_ohlc(raw)

    if published_snapshot:
        prices = prices.dropna()
        highs = highs.dropna()
        lows = lows.dropna()
        opens = opens.reindex(prices.index)
        try:
            import pandas_datareader as pdr

            rf = pdr.get_data_fred("DGS3MO", start=cfg.start_date, end=end)
            rf = rf.resample("D").ffill() / 100 / 252
            rf.columns = ["RiskFree"]
        except Exception:
            rf = pd.DataFrame({"RiskFree": 0.04 / 252}, index=prices.index)
        common = prices.index.intersection(rf.index)
        prices = prices.loc[common]
        highs = highs.loc[common]
        lows = lows.loc[common]
        opens = opens.loc[common]
        rf = rf.loc[common]
        rf_series = rf["RiskFree"]
    else:
        last_complete = latest_completed_session(today)
        prices = prices.loc[prices.index <= last_complete]
        opens = opens.loc[opens.index <= last_complete]
        highs = highs.loc[highs.index <= last_complete]
        lows = lows.loc[lows.index <= last_complete]
        # Keep a session only when every asset has OHLC.
        valid = prices.notna().all(axis=1) & highs.notna().all(axis=1) & lows.notna().all(axis=1)
        prices, opens, highs, lows = prices.loc[valid], opens.loc[valid], highs.loc[valid], lows.loc[valid]
        day_count = cfg.original_year_bars if cfg.mode == "original" else cfg.crypto_year_bars
        rf_series = fetch_risk_free(cfg.start_date, end, prices.index, day_count)

    returns = prices.pct_change()
    return {
        "prices": prices,
        "opens": opens,
        "highs": highs,
        "lows": lows,
        "returns": returns,
        "rf": rf_series,
        "raw": raw,
    }


def calc_indicators_original(prices: pd.Series, highs: pd.Series, lows: pd.Series, cfg: StrategyConfig) -> pd.DataFrame:
    """Exact indicator math from the published notebook."""
    signals = pd.DataFrame(index=prices.index)
    fast_ma = prices.ewm(span=cfg.ema_fast).mean()
    slow_ma = prices.ewm(span=cfg.ema_slow).mean()
    signals["Trend"] = np.where(fast_ma > slow_ma, 1.0, 0.0)

    prev_high_20 = prices.shift(1).rolling(cfg.donchian_window).max()
    signals["Breakout"] = np.where(prices > prev_high_20, 1.0, 0.0)

    sma = prices.rolling(cfg.sma_window).mean()
    delta = prices.diff()
    gain = (delta.where(delta > 0, 0)).rolling(cfg.rsi_period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(cfg.rsi_period).mean().replace(0, 0.001)
    rsi = 100 - (100 / (1 + gain / loss))
    signals["Mom_Score"] = (prices / sma) * (rsi / 50)
    signals["SMA"] = sma
    signals["RSI"] = rsi

    tr = pd.concat(
        [highs - lows, (highs - prices.shift(1)).abs(), (lows - prices.shift(1)).abs()],
        axis=1,
    ).max(axis=1)
    atr = tr.rolling(cfg.atr_period).mean()
    signals["ATR"] = atr
    signals["Stop_Price"] = prices - (atr * cfg.atr_multiplier)
    return signals


def calc_indicators_corrected(prices: pd.Series, highs: pd.Series, lows: pd.Series, cfg: StrategyConfig) -> pd.DataFrame:
    """Same building blocks, but Donchian uses prior highs rather than prior closes."""
    signals = pd.DataFrame(index=prices.index)
    fast_ma = prices.ewm(span=cfg.ema_fast, adjust=False).mean()
    slow_ma = prices.ewm(span=cfg.ema_slow, adjust=False).mean()
    signals["Trend"] = np.where(fast_ma > slow_ma, 1.0, 0.0)

    prev_donchian = highs.shift(1).rolling(cfg.donchian_window).max()
    signals["Breakout"] = np.where(prices > prev_donchian, 1.0, 0.0)
    signals["Donchian"] = prev_donchian

    sma = prices.rolling(cfg.sma_window).mean()
    delta = prices.diff()
    gain = (delta.where(delta > 0, 0.0)).rolling(cfg.rsi_period).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(cfg.rsi_period).mean().replace(0, 0.001)
    rsi = 100.0 - (100.0 / (1.0 + gain / loss))
    signals["Mom_Score"] = (prices / sma) * (rsi / 50.0)
    signals["SMA"] = sma
    signals["RSI"] = rsi

    tr = pd.concat(
        [highs - lows, (highs - prices.shift(1)).abs(), (lows - prices.shift(1)).abs()],
        axis=1,
    ).max(axis=1)
    atr = tr.rolling(cfg.atr_period).mean()
    signals["ATR"] = atr
    signals["Stop_Price"] = prices - (atr * cfg.atr_multiplier)
    return signals


def _momentum_weights(sig_map: Dict[str, pd.DataFrame], prices: pd.DataFrame, asof: pd.Timestamp, cfg: StrategyConfig, btc_sma: pd.Series) -> Dict[str, float]:
    scores = {}
    for t in cfg.tickers:
        s = sig_map[t].loc[:asof, "Mom_Score"].iloc[-1]
        scores[t] = max(0.0, float(s)) if pd.notna(s) else 0.0
    total = sum(scores.values())
    weights = {t: (scores[t] / total if total > 0 else 0.0) for t in cfg.tickers}
    if float(prices["BTC-USD"].loc[asof]) < float(btc_sma.loc[asof]):
        for alt in ALTS:
            weights[alt] = 0.0
    return weights


def run_backtest_original(
    prices: pd.DataFrame,
    highs: pd.DataFrame,
    lows: pd.DataFrame,
    returns: pd.DataFrame,
    rf: pd.Series,
    cfg: StrategyConfig,
) -> Dict[str, pd.DataFrame]:
    """Faithful port of the published notebook simulation."""
    dates = prices.index
    start_idx = int(cfg.train_window_years * cfg.original_year_bars)
    step_idx = cfg.rebalance_bars

    oos_rets: List[float] = []
    w_hist: List[dict] = []
    pos_hist: List[dict] = []
    sig_map = {t: calc_indicators_original(prices[t], highs[t], lows[t], cfg) for t in cfg.tickers}
    btc_sma = prices["BTC-USD"].rolling(cfg.sma_window).mean()

    for i in range(start_idx, len(dates), step_idx):
        train_end = dates[i]
        test_end_idx = min(i + step_idx, len(dates))
        if i >= test_end_idx:
            break
        test_range = dates[i:test_end_idx]

        scores = {}
        for t in cfg.tickers:
            try:
                s = sig_map[t].loc[:train_end].iloc[-1]["Mom_Score"]
                scores[t] = max(0, s)
            except Exception:
                scores[t] = 0
        total = sum(scores.values())
        weights = {t: (scores[t] / total if total > 0 else 0) for t in cfg.tickers}

        if prices["BTC-USD"].loc[train_end] < btc_sma.loc[train_end]:
            weights["ETH-USD"] = 0.0
            weights["SOL-USD"] = 0.0

        w_hist.append({"Date": dates[i], **weights})

        for day in test_range:
            day_ret = 0.0
            total_exp = 0.0
            pos_row = {"Date": day}
            for t in cfg.tickers:
                sig = sig_map[t].loc[:day].iloc[-2]
                lev = 0.0
                if sig["Trend"] > 0:
                    lev = cfg.max_leverage if sig["Breakout"] > 0 else 1.0
                pos = weights[t] * lev
                total_exp += pos
                r = returns.loc[day, t]
                cost = abs(pos) * cfg.original_cost_drag
                day_ret += (pos * r) - cost
                pos_row[t] = pos
            rf_val = rf.loc[day] if day in rf.index else np.nan
            day_ret += (1 - total_exp) * rf_val
            oos_rets.append(day_ret)
            pos_row["exposure"] = total_exp
            pos_hist.append(pos_row)

    idx = dates[-len(oos_rets) :]
    results = pd.Series(oos_rets, index=idx, name="strategy")
    weights = pd.DataFrame(w_hist).set_index("Date")
    positions = pd.DataFrame(pos_hist).set_index("Date")
    return {
        "returns": results,
        "weights": weights,
        "positions": positions,
        "signals": sig_map,
        "btc_sma": btc_sma,
    }


def run_backtest_corrected(
    prices: pd.DataFrame,
    opens: pd.DataFrame,
    highs: pd.DataFrame,
    lows: pd.DataFrame,
    returns: pd.DataFrame,
    rf: pd.Series,
    cfg: StrategyConfig,
    apply_costs: bool = True,
    apply_stops: bool = True,
    next_bar: bool = True,
) -> Dict[str, pd.DataFrame]:
    """
    Corrected simulation.

    Decision time is the prior close. The position then earns the next
    session's return. Monthly weights also use the prior close. Stops are
    set from information available at the prior close and fill if the next
    session trades through the stop.
    """
    dates = prices.index
    warmup = int(cfg.train_window_years * cfg.crypto_year_bars)
    warmup = max(warmup, cfg.sma_window + 5, cfg.donchian_window + 5, cfg.ema_slow + 5, cfg.atr_period + 5)

    sig_map = {t: calc_indicators_corrected(prices[t], highs[t], lows[t], cfg) for t in cfg.tickers}
    btc_sma = prices["BTC-USD"].rolling(cfg.sma_window).mean()

    cost_rate = (cfg.cost_bps_per_side / 10000.0) if apply_costs else 0.0
    borrow_daily = (cfg.borrow_rate_annual / float(cfg.crypto_year_bars)) if apply_costs else 0.0

    positions = {t: 0.0 for t in cfg.tickers}
    stop_level = {t: np.nan for t in cfg.tickers}
    trail_high = {t: np.nan for t in cfg.tickers}

    oos_rets = []
    pos_hist = []
    w_hist = []
    turnover_hist = []

    # First tradable day is the day AFTER the warmup bar, so every decision
    # uses a completed prior close.
    start_i = warmup if next_bar else max(warmup - 1, 1)

    current_weights = {t: 0.0 for t in cfg.tickers}
    last_rebalance_i = None

    for i in range(start_i, len(dates)):
        day = dates[i]
        asof = dates[i - 1] if next_bar else day

        # Calendar-month rebalance: decide on the prior close, which is the
        # last completed session of the previous month. This avoids the
        # arbitrary 21-bar clock used by the original notebook.
        month_turn = last_rebalance_i is None or (day.month != asof.month or day.year != asof.year)
        bar_turn = last_rebalance_i is None or (i - start_i) % cfg.rebalance_bars == 0
        do_reb = month_turn if cfg.rebalance_rule == "calendar_month" else bar_turn
        if do_reb:
            current_weights = _momentum_weights(sig_map, prices, asof, cfg, btc_sma)
            w_hist.append({"Date": day, **current_weights})
            last_rebalance_i = i

        target = {}
        for t in cfg.tickers:
            sig = sig_map[t].loc[asof]
            lev = 0.0
            if pd.notna(sig["Trend"]) and sig["Trend"] > 0:
                lev = cfg.max_leverage if float(sig["Breakout"]) > 0 else 1.0
            target[t] = float(current_weights[t]) * float(lev)

        # Rebalance at the prior close, then hold through this session.
        turnover = 0.0
        for t in cfg.tickers:
            turnover += abs(target[t] - positions[t])
            positions[t] = target[t]
            if positions[t] <= 0:
                stop_level[t] = np.nan
                trail_high[t] = np.nan
            elif pd.isna(stop_level[t]):
                # New entry: stop is set from the decision close, not today's bar.
                atr_asof = sig_map[t].loc[asof, "ATR"]
                px_asof = float(prices[t].loc[asof])
                if pd.notna(atr_asof):
                    trail_high[t] = px_asof
                    stop_level[t] = px_asof - cfg.atr_multiplier * float(atr_asof)

        day_ret = 0.0
        held_exposure = 0.0
        for t in cfg.tickers:
            pos = positions[t]
            if pos == 0:
                continue
            prev_close = float(prices[t].loc[asof])
            stopped = False
            if apply_stops and pd.notna(stop_level[t]):
                day_low = float(lows[t].loc[day])
                day_open = float(opens[t].loc[day]) if pd.notna(opens[t].loc[day]) else prev_close
                if day_low <= float(stop_level[t]):
                    fill = day_open if day_open < float(stop_level[t]) else float(stop_level[t])
                    day_ret += pos * (fill / prev_close - 1.0)
                    turnover += abs(pos)
                    positions[t] = 0.0
                    stop_level[t] = np.nan
                    trail_high[t] = np.nan
                    stopped = True
            if not stopped:
                r = float(returns.loc[day, t]) if pd.notna(returns.loc[day, t]) else 0.0
                day_ret += pos * r
                held_exposure += pos

        cash = 1.0 - held_exposure
        rf_val = float(rf.loc[day]) if day in rf.index and pd.notna(rf.loc[day]) else 0.0
        if cash >= 0:
            day_ret += cash * rf_val
        else:
            day_ret += cash * (rf_val + borrow_daily)

        trade_cost = turnover * cost_rate
        day_ret -= trade_cost

        # Trail the stop using today's completed close, for use next session.
        for t in cfg.tickers:
            if positions[t] > 0:
                px = float(prices[t].loc[day])
                atr = float(sig_map[t].loc[day, "ATR"]) if pd.notna(sig_map[t].loc[day, "ATR"]) else np.nan
                trail_high[t] = px if pd.isna(trail_high[t]) else max(float(trail_high[t]), px)
                if pd.notna(atr):
                    candidate = float(trail_high[t]) - cfg.atr_multiplier * atr
                    stop_level[t] = candidate if pd.isna(stop_level[t]) else max(float(stop_level[t]), candidate)

        new_pos = dict(positions)
        exposure = sum(new_pos.values())

        oos_rets.append(day_ret)
        turnover_hist.append(turnover)
        pos_hist.append({"Date": day, **new_pos, "exposure": exposure, "turnover": turnover, "cost": trade_cost})

    idx = dates[start_i:]
    return {
        "returns": pd.Series(oos_rets, index=idx, name="strategy"),
        "weights": pd.DataFrame(w_hist).set_index("Date") if w_hist else pd.DataFrame(),
        "positions": pd.DataFrame(pos_hist).set_index("Date"),
        "signals": sig_map,
        "btc_sma": btc_sma,
        "turnover": pd.Series(turnover_hist, index=idx, name="turnover"),
    }


def performance_metrics(
    rets: pd.Series,
    rf: Optional[pd.Series] = None,
    year_bars: int = 365,
    arithmetic_display: bool = False,
) -> Dict[str, float]:
    r = rets.dropna().astype(float)
    if r.empty:
        return {k: np.nan for k in ["cagr", "vol", "sharpe", "max_dd", "total_return", "n_days", "hit_rate"]}

    equity = (1.0 + r).cumprod()
    n = len(r)
    years = n / float(year_bars)
    total_return = float(equity.iloc[-1] - 1.0)
    geo_cagr = float(equity.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 and equity.iloc[-1] > 0 else np.nan
    arith_cagr = float(r.mean() * year_bars)
    vol = float(r.std(ddof=1) * np.sqrt(year_bars))
    if rf is not None:
        excess = r - rf.reindex(r.index).fillna(0.0)
        sharpe = float(excess.mean() / r.std(ddof=1) * np.sqrt(year_bars)) if r.std(ddof=1) > 0 else np.nan
    else:
        sharpe = float(r.mean() / r.std(ddof=1) * np.sqrt(year_bars)) if r.std(ddof=1) > 0 else np.nan
    dd = equity / equity.cummax() - 1.0
    return {
        "cagr": arith_cagr if arithmetic_display else geo_cagr,
        "arith_ann": arith_cagr,
        "geo_cagr": geo_cagr,
        "vol": vol,
        "sharpe": sharpe,
        "max_dd": float(dd.min()),
        "total_return": total_return,
        "n_days": int(n),
        "hit_rate": float((r > 0).mean()),
        "end_equity": float(equity.iloc[-1]),
    }


def original_display_metrics(rets: pd.Series) -> Dict[str, float]:
    """The fact-sheet formulas: mean*252, std*sqrt(252), no RF, skip NaNs."""
    r = rets.copy()
    cagr = float(r.mean() * 252)
    vol = float(r.std() * np.sqrt(252))
    sharpe = cagr / vol if vol else np.nan
    equity = (1.0 + r).cumprod()
    dd = equity / equity.cummax() - 1.0
    return {
        "cagr": cagr,
        "vol": vol,
        "sharpe": float(sharpe),
        "max_dd": float(dd.min()),
        "n_days": int(r.notna().sum()),
        "n_nan": int(r.isna().sum()),
    }


def turnover_stats(positions: pd.DataFrame, tickers: Iterable[str] = TICKERS) -> Dict[str, float]:
    cols = [c for c in tickers if c in positions.columns]
    if not cols or positions.empty:
        return {"avg_daily_turnover": np.nan, "ann_turnover": np.nan, "avg_exposure": np.nan}
    if "turnover" in positions.columns:
        daily = positions["turnover"].astype(float)
    else:
        daily = positions[cols].diff().abs().sum(axis=1).fillna(positions[cols].abs().sum(axis=1))
    exposure = positions["exposure"] if "exposure" in positions.columns else positions[cols].sum(axis=1)
    return {
        "avg_daily_turnover": float(daily.mean()),
        "ann_turnover": float(daily.mean() * 365),
        "avg_exposure": float(exposure.mean()),
        "pct_cash_days": float((exposure.abs() < 1e-12).mean()),
        "pct_levered_days": float((exposure > 1.0 + 1e-12).mean()),
    }


def buy_and_hold(returns: pd.Series, index: pd.DatetimeIndex) -> pd.Series:
    return returns.reindex(index).fillna(0.0).rename("btc")


def equal_weight_portfolio(
    returns: pd.DataFrame,
    rf: pd.Series,
    rebalance_bars: int = 21,
    cost_bps_per_side: float = 10.0,
    year_bars: int = 365,
) -> pd.Series:
    """Monthly equal-weight BTC/ETH/SOL, next-bar, with the same trading cost."""
    idx = returns.dropna().index
    tickers = list(returns.columns)
    n = len(tickers)
    target = 1.0 / n
    pos = {t: 0.0 for t in tickers}
    out = []
    cost_rate = cost_bps_per_side / 10000.0
    start = 1
    for i, day in enumerate(idx):
        if i < start:
            continue
        if (i - start) % rebalance_bars == 0:
            desired = {t: target for t in tickers}
        else:
            desired = pos
        turnover = sum(abs(desired[t] - pos[t]) for t in tickers)
        day_ret = sum(desired[t] * float(returns.loc[day, t]) for t in tickers)
        day_ret -= turnover * cost_rate
        # fully invested, no cash sleeve
        pos = desired
        # drift weights with returns
        grown = {t: pos[t] * (1.0 + float(returns.loc[day, t])) for t in tickers}
        total = sum(grown.values())
        if total > 0:
            pos = {t: grown[t] / total for t in tickers}
        out.append(day_ret)
    return pd.Series(out, index=idx[start:], name="equal_weight")


def live_orders(
    prices: pd.DataFrame,
    highs: pd.DataFrame,
    lows: pd.DataFrame,
    cfg: StrategyConfig,
    corrected: bool,
) -> pd.DataFrame:
    calc = calc_indicators_corrected if corrected else calc_indicators_original
    last = prices.index[-1]
    btc_sma = prices["BTC-USD"].rolling(cfg.sma_window).mean().iloc[-1]
    is_bull = float(prices["BTC-USD"].iloc[-1]) > float(btc_sma)

    mom = {}
    frames = {}
    for t in cfg.tickers:
        frames[t] = calc(prices[t], highs[t], lows[t], cfg)
        s = frames[t]["Mom_Score"].iloc[-1]
        mom[t] = max(0.0, float(s)) if pd.notna(s) else 0.0
    total = sum(mom.values())

    rows = []
    for t in cfg.tickers:
        curr = frames[t].iloc[-1]
        w = mom[t] / total if total > 0 else 0.0
        blocked = t != "BTC-USD" and not is_bull
        if blocked:
            w = 0.0
        lev = 0.0
        status = "CASH"
        if curr["Trend"] > 0:
            if curr["Breakout"] > 0:
                lev = cfg.max_leverage
                status = "BREAKOUT (2x)"
            else:
                lev = 1.0
                status = "TRENDING (1x)"
        if blocked:
            lev = 0.0
            status = "BLOCKED (BTC Weak)"
        target_w = w
        effective = target_w * lev
        if corrected:
            # Honest desk: allocation shown is the exposure that would actually be held.
            display_alloc = effective
            if not blocked and lev == 0:
                status = "CASH"
            stop = float(curr["Stop_Price"]) if effective > 0 else np.nan
        else:
            display_alloc = target_w
            stop = float(curr["Stop_Price"])
        rows.append(
            {
                "Asset": t,
                "Price": float(prices[t].iloc[-1]),
                "TargetWeight": target_w,
                "Alloc": display_alloc,
                "Lev": lev,
                "Effective": effective,
                "Stop": stop,
                "Status": status,
                "Trend": float(curr["Trend"]),
                "Breakout": float(curr["Breakout"]),
                "Mom": mom[t],
            }
        )
    desk = pd.DataFrame(rows)
    desk.attrs["date"] = last
    desk.attrs["regime"] = "BULLISH" if is_bull else "BEARISH"
    desk.attrs["btc_sma"] = float(btc_sma)
    desk.attrs["btc_price"] = float(prices["BTC-USD"].iloc[-1])
    return desk


def block_bootstrap_sharpe(
    rets: pd.Series,
    rf: Optional[pd.Series] = None,
    year_bars: int = 365,
    block: int = 21,
    n_boot: int = 2000,
    seed: int = 7,
) -> Dict[str, float]:
    r = rets.dropna().astype(float)
    if rf is not None:
        x = (r - rf.reindex(r.index).fillna(0.0)).to_numpy()
    else:
        x = r.to_numpy()
    n = len(x)
    if n < block * 3:
        return {"sharpe": np.nan, "ci_low": np.nan, "ci_high": np.nan, "p_leq_zero": np.nan}

    rng = np.random.default_rng(seed)
    n_blocks = int(np.ceil(n / block))
    stats = np.empty(n_boot)
    for b in range(n_boot):
        starts = rng.integers(0, n, size=n_blocks)
        sample = np.concatenate([np.take(x, range(s, s + block), mode="wrap") for s in starts])[:n]
        sd = sample.std(ddof=1)
        stats[b] = (sample.mean() / sd * np.sqrt(year_bars)) if sd > 0 else np.nan
    stats = stats[np.isfinite(stats)]
    point = float(x.mean() / x.std(ddof=1) * np.sqrt(year_bars)) if x.std(ddof=1) > 0 else np.nan
    return {
        "sharpe": point,
        "ci_low": float(np.quantile(stats, 0.025)),
        "ci_high": float(np.quantile(stats, 0.975)),
        "p_leq_zero": float((stats <= 0).mean()),
        "n_boot": int(len(stats)),
        "block": block,
    }


def parameter_sensitivity(
    data: Dict[str, pd.DataFrame],
    base_cfg: StrategyConfig,
    sma_values: Iterable[int] = (30, 50, 100),
    donchian_values: Iterable[int] = (10, 20, 55),
) -> pd.DataFrame:
    rows = []
    for sma in sma_values:
        for don in donchian_values:
            cfg = replace(base_cfg, sma_window=int(sma), donchian_window=int(don), mode="corrected")
            bt = run_backtest_corrected(
                data["prices"], data["opens"], data["highs"], data["lows"], data["returns"], data["rf"], cfg
            )
            m = performance_metrics(bt["returns"], data["rf"], year_bars=cfg.crypto_year_bars)
            t = turnover_stats(bt["positions"])
            rows.append(
                {
                    "sma": sma,
                    "donchian": don,
                    "cagr": m["geo_cagr"],
                    "vol": m["vol"],
                    "sharpe": m["sharpe"],
                    "max_dd": m["max_dd"],
                    "ann_turnover": t["ann_turnover"],
                }
            )
    return pd.DataFrame(rows)
