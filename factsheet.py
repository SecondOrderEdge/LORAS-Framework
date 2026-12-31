"""Fact-sheet renderer for the LORAS crypto rotation study."""

from __future__ import annotations

from typing import Optional

import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
import numpy as np
import pandas as pd

from loras_strategy import StrategyConfig, live_orders, original_display_metrics, performance_metrics


def generate_fact_sheet(
    prices: pd.DataFrame,
    highs: pd.DataFrame,
    lows: pd.DataFrame,
    results: pd.Series,
    weights: pd.DataFrame,
    benchmark_rets: pd.Series,
    cfg: StrategyConfig,
    mode: str,
    save_path: Optional[str] = None,
    rf: Optional[pd.Series] = None,
    show: bool = False,
) -> str:
    fig = plt.figure(figsize=(11, 17))
    fig.patch.set_facecolor("white")
    gs = gridspec.GridSpec(5, 1, height_ratios=[0.45, 1.2, 0.8, 0.8, 0.85], hspace=0.32)

    ax_head = fig.add_subplot(gs[0])
    ax_head.axis("off")

    corrected = mode == "corrected"
    title = "LORAS 'HOME RUN' STRATEGY"
    subtitle = (
        "CORRECTED MODE — next-bar fills, costs, borrow, simulated stops"
        if corrected
        else "ORIGINAL MODE — published notebook logic"
    )
    if corrected:
        methodology = (
            "STRATEGY LOGIC (CORRECTED):\n"
            "• ROTATION: Monthly weights from prior-close momentum (Price/SMA × RSI). No same-bar fill.\n"
            "• SAFETY: If BTC closed below its SMA, alts stay in cash. Unallocated capital earns T-bills.\n"
            "• LEVERAGE: 1.0x when EMA10>EMA40; 2.0x only after a prior 20-day HIGH breakout. 10% borrow on leverage.\n"
            "• RISK: ATR trailing stop is simulated. 10 bps per side on every trade. Metrics use 365-day crypto years."
        )
    else:
        methodology = (
            "STRATEGY LOGIC (ORIGINAL NOTEBOOK):\n"
            "• ROTATION: Monthly capital allocation based on Momentum Score (Price vs SMA50 * RSI).\n"
            "• SAFETY: 'King's Guard' Protocol. If BTC < 50-Day SMA, sell all Altcoins (ETH/SOL).\n"
            "• LEVERAGE: Dynamic. 1.0x Base. Increases to 2.0x on Donchian Breakouts (20-Day Highs).\n"
            "• RISK: Hard Stop Loss based on ATR (Volatility) Trailing Stop.  [display only — not simulated]"
        )

    ax_head.text(0.5, 0.88, title, ha="center", fontsize=22, weight="bold", color="#2c3e50")
    ax_head.text(0.5, 0.74, subtitle, ha="center", fontsize=11, weight="bold", color="#7f8c8d")
    ax_head.text(
        0.5,
        0.32,
        methodology,
        ha="center",
        fontsize=9.5,
        color="#34495e",
        bbox=dict(boxstyle="round,pad=0.8", fc="#ecf0f1", ec="#bdc3c7"),
    )

    ax_perf = fig.add_subplot(gs[1])
    clean = results.dropna()
    cum_strat = (1 + clean).cumprod()
    bench = benchmark_rets.reindex(clean.index).fillna(0.0)
    cum_bench = (1 + bench).cumprod()

    ax_perf.plot(cum_strat, color="#27ae60", linewidth=2.5, label="Strategy")
    ax_perf.plot(cum_bench, color="#95a5a6", linewidth=1.5, linestyle="--", label="BTC Benchmark")
    ax_perf.set_yscale("log")
    ax_perf.set_title("Historical Performance (Log Scale)", fontsize=12, weight="bold", loc="left")
    ax_perf.grid(True, which="major", color="#bdc3c7", linestyle="-", alpha=0.5)
    ax_perf.legend(loc="upper left", frameon=True)

    if corrected:
        m = performance_metrics(clean, rf=rf, year_bars=cfg.crypto_year_bars)
        kpis = (
            f"CAGR: {m['geo_cagr']:.1%}\n"
            f"Vol: {m['vol']:.1%}\n"
            f"Sharpe: {m['sharpe']:.2f}\n"
            f"Max DD: {m['max_dd']:.1%}"
        )
    else:
        m = original_display_metrics(results)
        kpis = (
            f"CAGR: {m['cagr']:.1%}\n"
            f"Vol: {m['vol']:.1%}\n"
            f"Sharpe: {m['sharpe']:.2f}\n"
            f"Max DD: {m['max_dd']:.1%}"
        )
    ax_perf.text(
        0.02,
        0.55,
        kpis,
        transform=ax_perf.transAxes,
        fontsize=10,
        bbox=dict(boxstyle="square,pad=0.5", fc="white", ec="black", alpha=0.8),
    )

    ax_dd = fig.add_subplot(gs[2])
    dd = cum_strat / cum_strat.cummax() - 1
    ax_dd.plot(dd, color="#c0392b", linewidth=1)
    ax_dd.fill_between(dd.index, dd, 0, color="#c0392b", alpha=0.1)
    ax_dd.set_title("Drawdown Profile", fontsize=12, weight="bold", loc="left")
    ax_dd.grid(True, alpha=0.3)
    ax_dd.set_ylabel("Drawdown")

    ax_alloc = fig.add_subplot(gs[3])
    if weights is not None and not weights.empty:
        w_plot = weights.reindex(clean.index, method="ffill").fillna(0.0)
        ax_alloc.stackplot(
            w_plot.index,
            w_plot.get("BTC-USD", 0),
            w_plot.get("ETH-USD", 0),
            w_plot.get("SOL-USD", 0),
            labels=["BTC", "ETH", "SOL"],
            colors=["#f39c12", "#3498db", "#9b59b6"],
            alpha=0.8,
        )
    ax_alloc.set_title("Historical Allocation (Rotational target weights)", fontsize=12, weight="bold", loc="left")
    ax_alloc.legend(loc="upper left", fontsize=8)
    ax_alloc.set_ylabel("Weight")
    ax_alloc.set_ylim(0, 1.05)

    ax_table = fig.add_subplot(gs[4])
    ax_table.axis("off")
    desk = live_orders(prices, highs, lows, cfg, corrected=corrected)
    last_date = pd.Timestamp(desk.attrs["date"]).strftime("%Y-%m-%d")
    regime = desk.attrs["regime"]

    rows = []
    cell_colors = []
    for _, row in desk.iterrows():
        stop_txt = "—" if pd.isna(row["Stop"]) else f"${row['Stop']:,.2f}"
        if corrected:
            rows.append(
                [
                    row["Asset"],
                    f"${row['Price']:,.2f}",
                    f"{row['Alloc']:.1%}",
                    f"{row['Lev']:.1f}x",
                    stop_txt,
                    row["Status"],
                ]
            )
        else:
            rows.append(
                [
                    row["Asset"],
                    f"${row['Price']:,.2f}",
                    f"{row['Alloc']:.1%}",
                    f"{row['Lev']:.1f}x",
                    stop_txt,
                    row["Status"],
                ]
            )
        status = row["Status"]
        if "BREAKOUT" in status:
            color = ["#e8f8f5"] * 6
        elif "BLOCKED" in status:
            color = ["#fdedec"] * 6
        else:
            color = ["white"] * 6
        cell_colors.append(color)

    cols = ["Asset", "Price", "Alloc %", "Lev", "Stop Loss", "Status"]
    table = ax_table.table(cellText=rows, colLabels=cols, cellColours=cell_colors, loc="center", cellLoc="center")
    table.auto_set_font_size(False)
    table.set_fontsize(11)
    table.scale(1, 2)
    for (r, c), cell in table.get_celld().items():
        if r == 0:
            cell.set_text_props(weight="bold", color="white")
            cell.set_facecolor("#2c3e50")
            cell.set_edgecolor("white")

    note = ""
    if corrected:
        note = "  |  Alloc % is actual exposure (weight × leverage)"
    ax_table.set_title(
        f"LIVE TRADE ORDERS ({last_date}) | REGIME: {regime}{note}",
        fontsize=12,
        weight="bold",
        color="#27ae60" if regime == "BULLISH" else "#c0392b",
    )

    fig.text(
        0.5,
        0.01,
        "Educational research only. Not investment advice. Backtests are not live results.",
        ha="center",
        fontsize=8,
        color="#7f8c8d",
    )
    plt.tight_layout(rect=[0, 0.02, 1, 1])
    if save_path:
        fig.savefig(save_path, dpi=140, facecolor="white")
    if show:
        plt.show()
    plt.close(fig)
    return save_path or ""
