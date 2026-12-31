#!/usr/bin/env python3
"""Independent audit runner: original vs corrected, benchmarks, sensitivity, bootstrap."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from loras_strategy import (
    StrategyConfig,
    block_bootstrap_sharpe,
    buy_and_hold,
    equal_weight_portfolio,
    fetch_market_data,
    live_orders,
    original_display_metrics,
    parameter_sensitivity,
    performance_metrics,
    run_backtest_corrected,
    run_backtest_original,
    turnover_stats,
)


ART = Path("/opt/cursor/artifacts")
OUT = Path("/workspace/output")


def _fmt_pct(x: float) -> str:
    return "n/a" if x is None or not np.isfinite(x) else f"{x:.1%}"


def _fmt_num(x: float) -> str:
    return "n/a" if x is None or not np.isfinite(x) else f"{x:.2f}"


def pack(name: str, rets: pd.Series, rf: pd.Series, year_bars: int, positions=None, subtract_rf: bool = True) -> dict:
    m = performance_metrics(rets, rf=rf if subtract_rf else None, year_bars=year_bars)
    t = turnover_stats(positions) if positions is not None else {}
    row = {"name": name, **m, **t}
    return row


def save_comparison_chart(series_map: dict, path: Path) -> None:
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), sharex=True, gridspec_kw={"height_ratios": [2, 1]})
    fig.patch.set_facecolor("white")
    colors = {
        "Original (refreshed data)": "#e67e22",
        "Corrected": "#27ae60",
        "BTC buy-and-hold": "#7f8c8d",
        "Equal-weight BTC/ETH/SOL": "#2980b9",
    }
    for name, rets in series_map.items():
        eq = (1 + rets.fillna(0.0)).cumprod()
        axes[0].plot(eq, label=name, color=colors.get(name, None), linewidth=2 if "Corrected" in name else 1.4)
        dd = eq / eq.cummax() - 1
        axes[1].plot(dd, label=name, color=colors.get(name, None), linewidth=1.2)
    axes[0].set_yscale("log")
    axes[0].set_title("Original vs corrected vs benchmarks (log equity)")
    axes[0].legend(loc="upper left", fontsize=8)
    axes[0].grid(True, alpha=0.3)
    axes[1].set_title("Drawdowns")
    axes[1].grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=140, facecolor="white")
    plt.close(fig)


def save_sensitivity_chart(sens: pd.DataFrame, path: Path) -> None:
    pivot = sens.pivot(index="sma", columns="donchian", values="sharpe")
    fig, ax = plt.subplots(figsize=(7.5, 4.8))
    fig.patch.set_facecolor("white")
    im = ax.imshow(pivot.values, cmap="RdYlGn", aspect="auto")
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels([str(c) for c in pivot.columns])
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels([str(i) for i in pivot.index])
    ax.set_xlabel("Donchian window (days)")
    ax.set_ylabel("SMA window (days)")
    ax.set_title("Corrected-mode Sharpe by SMA and Donchian")
    for i in range(pivot.shape[0]):
        for j in range(pivot.shape[1]):
            ax.text(j, i, f"{pivot.values[i, j]:.2f}", ha="center", va="center", color="black", fontsize=10)
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    fig.tight_layout()
    fig.savefig(path, dpi=140, facecolor="white")
    plt.close(fig)


def main() -> None:
    ART.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    print("=== 1. Reproduce published original snapshot ===")
    cfg_orig = StrategyConfig(mode="original")
    published = fetch_market_data(cfg_orig, published_snapshot=True)
    pub_bt = run_backtest_original(
        published["prices"], published["highs"], published["lows"], published["returns"], published["rf"], cfg_orig
    )
    pub_metrics = original_display_metrics(pub_bt["returns"])
    print("published window", published["prices"].index.min().date(), "→", published["prices"].index.max().date())
    print("published display metrics", pub_metrics)
    pub_desk = live_orders(published["prices"], published["highs"], published["lows"], cfg_orig, corrected=False)
    print(pub_desk.to_string(index=False))

    print("\n=== 2. Refresh data through latest completed close ===")
    cfg_corr = StrategyConfig(mode="corrected")
    fresh_orig = fetch_market_data(cfg_orig, published_snapshot=False)
    fresh = fetch_market_data(cfg_corr, published_snapshot=False)
    print("original-mode refreshed", fresh_orig["prices"].index.min().date(), "→", fresh_orig["prices"].index.max().date())
    print("corrected-mode refreshed", fresh["prices"].index.min().date(), "→", fresh["prices"].index.max().date())

    orig_bt = run_backtest_original(
        fresh_orig["prices"], fresh_orig["highs"], fresh_orig["lows"], fresh_orig["returns"], fresh_orig["rf"], cfg_orig
    )
    corr_bt = run_backtest_corrected(
        fresh["prices"], fresh["opens"], fresh["highs"], fresh["lows"], fresh["returns"], fresh["rf"], cfg_corr
    )

    # Ablations on the corrected data path, isolating one fix at a time.
    print("\n=== 3. Ablations ===")
    abl_next = run_backtest_corrected(
        fresh["prices"], fresh["opens"], fresh["highs"], fresh["lows"], fresh["returns"], fresh["rf"],
        cfg_corr, apply_costs=False, apply_stops=False, next_bar=True,
    )
    abl_samebar = run_backtest_corrected(
        fresh["prices"], fresh["opens"], fresh["highs"], fresh["lows"], fresh["returns"], fresh["rf"],
        cfg_corr, apply_costs=False, apply_stops=False, next_bar=False,
    )
    abl_costs = run_backtest_corrected(
        fresh["prices"], fresh["opens"], fresh["highs"], fresh["lows"], fresh["returns"], fresh["rf"],
        cfg_corr, apply_costs=True, apply_stops=False, next_bar=True,
    )
    abl_stops = run_backtest_corrected(
        fresh["prices"], fresh["opens"], fresh["highs"], fresh["lows"], fresh["returns"], fresh["rf"],
        cfg_corr, apply_costs=False, apply_stops=True, next_bar=True,
    )

    # Align every refreshed series to the corrected sample so the comparison is fair.
    idx = corr_bt["returns"].index
    btc = buy_and_hold(fresh["returns"]["BTC-USD"], idx)
    ew = equal_weight_portfolio(
        fresh["returns"][["BTC-USD", "ETH-USD", "SOL-USD"]].loc[idx[0] :],
        fresh["rf"],
        cost_bps_per_side=10.0,
    )
    ew = ew.reindex(idx).fillna(0.0)
    orig_aligned = orig_bt["returns"].reindex(idx)
    orig_pos_aligned = orig_bt["positions"].reindex(idx)

    rows = []
    rows.append({"name": "Published original (fact-sheet formulas)", **pub_metrics, "note": "252-day arithmetic display"})
    rows.append(pack("Original logic, refreshed data, full original window", orig_bt["returns"].fillna(0.0), fresh_orig["rf"], 365, orig_bt["positions"]))
    rows.append(pack("Original logic, same window as corrected", orig_aligned.fillna(0.0), fresh["rf"], 365, orig_pos_aligned))
    rows.append(pack("Corrected, no costs/stops, same-bar decisions", abl_samebar["returns"], fresh["rf"], 365, abl_samebar["positions"]))
    rows.append(pack("Corrected, next-bar only", abl_next["returns"], fresh["rf"], 365, abl_next["positions"]))
    rows.append(pack("Corrected, next-bar + costs/borrow", abl_costs["returns"], fresh["rf"], 365, abl_costs["positions"]))
    rows.append(pack("Corrected, next-bar + stops", abl_stops["returns"], fresh["rf"], 365, abl_stops["positions"]))
    rows.append(pack("Corrected full", corr_bt["returns"], fresh["rf"], 365, corr_bt["positions"]))
    rows.append(pack("BTC buy-and-hold", btc, fresh["rf"], 365))
    rows.append(pack("Equal-weight BTC/ETH/SOL", ew, fresh["rf"], 365))

    table = pd.DataFrame(rows)
    print(table[["name", "geo_cagr", "cagr", "vol", "sharpe", "max_dd", "ann_turnover"]].to_string(index=False))

    print("\n=== 4. Parameter sensitivity ===")
    sens = parameter_sensitivity(fresh, cfg_corr)
    print(sens.to_string(index=False))

    print("\n=== 4b. Original 21-bar rebalance-clock offsets ===")
    offset_rows = []
    dates = fresh["prices"].index
    base = int(cfg_corr.train_window_years * cfg_corr.crypto_year_bars)
    from loras_strategy import calc_indicators_original

    sig_map = {t: calc_indicators_original(fresh["prices"][t], fresh["highs"][t], fresh["lows"][t], cfg_orig) for t in cfg_orig.tickers}
    btc_sma = fresh["prices"]["BTC-USD"].rolling(cfg_orig.sma_window).mean()

    def _orig_clock(start_idx: int) -> pd.Series:
        oos = []
        for i in range(start_idx, len(dates), 21):
            asof = dates[i - 1]
            scores = {t: max(0.0, float(sig_map[t].loc[asof, "Mom_Score"])) for t in cfg_orig.tickers}
            total = sum(scores.values())
            weights = {t: (scores[t] / total if total > 0 else 0.0) for t in cfg_orig.tickers}
            if fresh["prices"]["BTC-USD"].loc[asof] < btc_sma.loc[asof]:
                weights["ETH-USD"] = 0.0
                weights["SOL-USD"] = 0.0
            for day in dates[i : min(i + 21, len(dates))]:
                day_ret = 0.0
                exp = 0.0
                for t in cfg_orig.tickers:
                    sig = sig_map[t].loc[:day].iloc[-2]
                    lev = 2.0 if sig["Trend"] > 0 and sig["Breakout"] > 0 else (1.0 if sig["Trend"] > 0 else 0.0)
                    pos = weights[t] * lev
                    exp += pos
                    day_ret += pos * fresh["returns"].loc[day, t]
                rf_val = fresh["rf"].loc[day] if pd.notna(fresh["rf"].loc[day]) else 0.0
                day_ret += (1 - exp) * rf_val
                oos.append(day_ret)
        return pd.Series(oos, index=dates[start_idx:])

    for k in range(21):
        s = _orig_clock(base - k).loc[dates[base] :]
        m = performance_metrics(s, fresh["rf"], 365)
        offset_rows.append({"offset": k, "cagr": m["geo_cagr"], "sharpe": m["sharpe"], "max_dd": m["max_dd"]})
    offset_df = pd.DataFrame(offset_rows)
    print(offset_df.to_string(index=False))
    print(
        "offset CAGR min/median/max",
        offset_df["cagr"].min(),
        offset_df["cagr"].median(),
        offset_df["cagr"].max(),
    )

    print("\n=== 5. Block bootstrap ===")
    boot_corr = block_bootstrap_sharpe(corr_bt["returns"], fresh["rf"], year_bars=365, block=21, n_boot=2000)
    boot_btc = block_bootstrap_sharpe(btc, fresh["rf"], year_bars=365, block=21, n_boot=2000)
    boot_orig = block_bootstrap_sharpe(orig_bt["returns"].dropna(), fresh_orig["rf"], year_bars=365, block=21, n_boot=2000)
    print("corrected", boot_corr)
    print("btc", boot_btc)
    print("original refreshed", boot_orig)

    print("\n=== 6. Live orders, latest completed bar ===")
    desk_orig = live_orders(fresh_orig["prices"], fresh_orig["highs"], fresh_orig["lows"], cfg_orig, corrected=False)
    desk_corr = live_orders(fresh["prices"], fresh["highs"], fresh["lows"], cfg_corr, corrected=True)
    print("ORIGINAL DESK", desk_orig.attrs)
    print(desk_orig.to_string(index=False))
    print("CORRECTED DESK", desk_corr.attrs)
    print(desk_corr.to_string(index=False))

    # Cash-flat diagnostic on original refreshed positions
    exp = orig_bt["positions"]["exposure"]
    cash_share = float((exp.abs() < 1e-12).mean())
    print(f"\nOriginal refreshed cash-day share: {cash_share:.1%}")

    # Charts
    save_comparison_chart(
        {
            "Original (refreshed data)": orig_aligned.fillna(0.0),
            "Corrected": corr_bt["returns"],
            "BTC buy-and-hold": btc,
            "Equal-weight BTC/ETH/SOL": ew,
        },
        ART / "audit_comparison.png",
    )
    save_sensitivity_chart(sens, ART / "parameter_sensitivity.png")
    # also copy into output
    save_comparison_chart(
        {
            "Original (refreshed data)": orig_aligned.fillna(0.0),
            "Corrected": corr_bt["returns"],
            "BTC buy-and-hold": btc,
            "Equal-weight BTC/ETH/SOL": ew,
        },
        OUT / "audit_comparison.png",
    )
    save_sensitivity_chart(sens, OUT / "parameter_sensitivity.png")

    summary = {
        "published_window": [str(published["prices"].index.min().date()), str(published["prices"].index.max().date())],
        "published_metrics": pub_metrics,
        "published_desk": pub_desk.to_dict(orient="records"),
        "fresh_window": [str(fresh["prices"].index.min().date()), str(fresh["prices"].index.max().date())],
        "metrics_table": table.to_dict(orient="records"),
        "sensitivity": sens.to_dict(orient="records"),
        "bootstrap": {"corrected": boot_corr, "btc": boot_btc, "original_refreshed": boot_orig},
        "live_original": {"attrs": {k: str(v) for k, v in desk_orig.attrs.items()}, "rows": desk_orig.to_dict(orient="records")},
        "live_corrected": {"attrs": {k: str(v) for k, v in desk_corr.attrs.items()}, "rows": desk_corr.to_dict(orient="records")},
        "original_cash_day_share": cash_share,
        "rebalance_offset": offset_df.to_dict(orient="records"),
        "common_window": [str(idx.min().date()), str(idx.max().date())],
        "latest_prices": {t: float(fresh["prices"][t].iloc[-1]) for t in fresh["prices"].columns},
    }
    (OUT / "audit_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    (ART / "audit_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    table.to_csv(OUT / "audit_metrics.csv", index=False)
    sens.to_csv(OUT / "parameter_sensitivity.csv", index=False)
    print("\nWrote", OUT / "audit_summary.json")


if __name__ == "__main__":
    main()
