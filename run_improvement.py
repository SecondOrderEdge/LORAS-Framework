#!/usr/bin/env python3
"""Run the preregistered LORAS improvement study.

Development results are written and the recommendation is locked before
holdout metrics are computed.
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from improve_loras import (
    VARIANTS,
    block_bootstrap_sharpe,
    deflated_sharpe,
    fetch_deribit_funding,
    fetch_dtb3,
    holdout_bounds,
    period_metrics,
    run_variant,
)
from loras_strategy import StrategyConfig, fetch_market_data, latest_completed_session

OUT = Path("/workspace/output")
ART = Path("/opt/cursor/artifacts")


def _slice(series: pd.Series, start, end) -> pd.Series:
    return series.loc[(series.index >= start) & (series.index <= end)]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ART.mkdir(parents=True, exist_ok=True)

    cfg = StrategyConfig(mode="corrected")
    data = fetch_market_data(cfg, published_snapshot=False)
    prices = data["prices"]
    sample_end = prices.index.max()
    expected = latest_completed_session()
    holdout_start, holdout_end = holdout_bounds(sample_end)
    dev_end = holdout_start - pd.Timedelta(days=1)

    print(f"Sample {prices.index.min().date()} -> {sample_end.date()}")
    print(f"Expected completed session {expected.date()}")
    print(f"Development through {dev_end.date()}")
    print(f"Holdout sealed: {holdout_start.date()} -> {holdout_end.date()}")

    dtb3 = fetch_dtb3(prices.index)
    funding = fetch_deribit_funding(prices.index.min(), sample_end)
    study_index = prices.index[prices.index >= prices.index[365]]
    coverage = float(funding.reindex(study_index).notna().mean()) if len(funding) else 0.0
    use_funding = coverage >= 0.80
    print(f"Deribit funding coverage on study sessions: {coverage:.1%}")
    if not use_funding:
        print("Change 5 skipped: funding history does not cover enough of the sample.")

    names = ["baseline", "change1_turnover", "change2_tbill_cash", "change3_vol_target", "change4_trend_blend"]
    if use_funding:
        names.append("change5_funding")
    names.append("combined")

    paths = {}
    for name in names:
        variant = VARIANTS[name]
        if name == "combined" and not use_funding:
            variant = VARIANTS["combined"]
            variant = type(variant)(**{**variant.__dict__, "funding_filter": False})
        print("Running", name)
        paths[name] = run_variant(
            prices,
            data["opens"],
            data["highs"],
            data["lows"],
            data["returns"],
            data["rf"],
            dtb3,
            funding,
            variant,
            cfg,
        )

    # Development only. Holdout metrics are not computed yet.
    dev_rows = []
    for name in names:
        rets = _slice(paths[name]["returns"], paths[name]["returns"].index.min(), dev_end)
        turn = _slice(paths[name]["turnover"], rets.index.min(), dev_end)
        m = period_metrics(rets, dtb3, turn)
        boot = block_bootstrap_sharpe(rets, dtb3)
        dev_rows.append({"variant": name, "period": "development", **m, "sharpe_ci_low": boot["ci_low"], "sharpe_ci_high": boot["ci_high"]})
    dev = pd.DataFrame(dev_rows)
    n_trials = len(names)
    dev_sharpes = dev["sharpe"].tolist()
    dev["deflated_sharpe"] = [
        deflated_sharpe(
            _slice(paths[row.variant]["returns"], paths[row.variant]["returns"].index.min(), dev_end),
            dtb3,
            dev_sharpes,
            n_trials,
        )
        for row in dev.itertuples()
    ]
    dev.to_csv(OUT / "improvement_development.csv", index=False)
    print("\nDEVELOPMENT RESULTS")
    print(dev.to_string(index=False))

    base_dev_sharpe = float(dev.loc[dev["variant"] == "baseline", "sharpe"].iloc[0])
    eligible = dev[(dev["variant"] != "baseline") & (dev["sharpe"] > base_dev_sharpe)].copy()
    if eligible.empty:
        recommended = "baseline"
    else:
        eligible["simpler"] = eligible["variant"].ne("combined").astype(int)
        eligible = eligible.sort_values(["sharpe", "simpler"], ascending=[False, False])
        recommended = str(eligible.iloc[0]["variant"])

    lock = {
        "sample_end": str(sample_end.date()),
        "development_end": str(dev_end.date()),
        "holdout_start": str(holdout_start.date()),
        "holdout_end": str(holdout_end.date()),
        "funding_coverage": coverage,
        "funding_used": use_funding,
        "n_trials": n_trials,
        "baseline_development_sharpe": base_dev_sharpe,
        "recommended_from_development": recommended,
        "preregistration_commit": "a19693296aaaa41e1643e0bca84b856bf4eca1a2",
    }
    (OUT / "improvement_selection_lock.json").write_text(json.dumps(lock, indent=2))
    print("\nLOCKED RECOMMENDATION FROM DEVELOPMENT:", recommended)
    print("Opening holdout once.")

    rows = []
    for period, start, end in (
        ("development", paths["baseline"]["returns"].index.min(), dev_end),
        ("holdout", holdout_start, holdout_end),
    ):
        period_sharpes = []
        period_metrics_map = {}
        for name in names:
            rets = _slice(paths[name]["returns"], start, end)
            turn = _slice(paths[name]["turnover"], start, end)
            m = period_metrics(rets, dtb3, turn)
            boot = block_bootstrap_sharpe(rets, dtb3)
            period_metrics_map[name] = (rets, m, boot)
            period_sharpes.append(m["sharpe"])
        for name in names:
            rets, m, boot = period_metrics_map[name]
            dsr = deflated_sharpe(rets, dtb3, period_sharpes, n_trials)
            rows.append(
                {
                    "variant": name,
                    "period": period,
                    **m,
                    "sharpe_ci_low": boot["ci_low"],
                    "sharpe_ci_high": boot["ci_high"],
                    "deflated_sharpe": dsr,
                }
            )

    results = pd.DataFrame(rows)
    results.to_csv(OUT / "improvement_results.csv", index=False)
    print("\nFULL RESULTS")
    print(results.to_string(index=False))

    # Chart: baseline vs recommended vs combined, full path, with holdout marked.
    fig, axes = plt.subplots(2, 1, figsize=(11, 8), sharex=True, gridspec_kw={"height_ratios": [2, 1]})
    fig.patch.set_facecolor("white")
    plot_names = ["baseline"]
    if recommended != "baseline":
        plot_names.append(recommended)
    if "combined" not in plot_names:
        plot_names.append("combined")
    colors = {"baseline": "#7f8c8d", "combined": "#2980b9"}
    for name in plot_names:
        eq = (1 + paths[name]["returns"]).cumprod()
        axes[0].plot(eq, label=name, color=colors.get(name, "#27ae60"), linewidth=2)
        dd = eq / eq.cummax() - 1
        axes[1].plot(dd, label=name, color=colors.get(name, "#27ae60"), linewidth=1.3)
    for ax in axes:
        ax.axvline(holdout_start, color="#c0392b", linestyle="--", linewidth=1, label="Holdout start" if ax is axes[0] else None)
        ax.grid(True, alpha=0.3)
    axes[0].set_yscale("log")
    axes[0].set_title("Baseline vs recommended path (holdout starts at the dashed line)")
    axes[0].legend(loc="upper left", fontsize=8)
    axes[1].set_title("Drawdowns")
    fig.tight_layout()
    chart = OUT / "improvement_equity_drawdown.png"
    fig.savefig(chart, dpi=140, facecolor="white")
    fig.savefig(ART / "improvement_equity_drawdown.png", dpi=140, facecolor="white")
    plt.close(fig)

    payload = {
        "lock": lock,
        "results": results.to_dict(orient="records"),
    }
    (OUT / "improvement_results.json").write_text(json.dumps(payload, indent=2, default=str))
    print("Wrote", OUT / "improvement_results.csv")
    print("Wrote", chart)


if __name__ == "__main__":
    main()
