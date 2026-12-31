#!/usr/bin/env python3
"""Regenerate the LORAS fact sheet.

Usage:
  python run_factsheet.py --mode original
  python run_factsheet.py --mode corrected
  python run_factsheet.py --mode both
"""

from __future__ import annotations

import argparse
from pathlib import Path

from factsheet import generate_fact_sheet
from loras_strategy import (
    StrategyConfig,
    fetch_market_data,
    run_backtest_corrected,
    run_backtest_original,
)


def run_mode(mode: str, out_path: Path) -> None:
    cfg = StrategyConfig(mode=mode)
    data = fetch_market_data(cfg, published_snapshot=False)
    prices, highs, lows = data["prices"], data["highs"], data["lows"]
    print(f"[{mode}] data {prices.index.min().date()} → {prices.index.max().date()}  ({len(prices)} sessions)")

    if mode == "original":
        bt = run_backtest_original(prices, highs, lows, data["returns"], data["rf"], cfg)
    else:
        bt = run_backtest_corrected(
            prices, data["opens"], highs, lows, data["returns"], data["rf"], cfg
        )

    generate_fact_sheet(
        prices,
        highs,
        lows,
        bt["returns"],
        bt["weights"],
        data["returns"]["BTC-USD"],
        cfg,
        mode=mode,
        save_path=str(out_path),
        rf=data["rf"],
        show=False,
    )
    print(f"[{mode}] wrote {out_path}")
    desk_date = prices.index.max().date()
    print(f"[{mode}] live orders as of {desk_date}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["original", "corrected", "both"], default="corrected")
    parser.add_argument("--outdir", default="output")
    args = parser.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    modes = ["original", "corrected"] if args.mode == "both" else [args.mode]
    for mode in modes:
        run_mode(mode, outdir / f"factsheet_{mode}.png")


if __name__ == "__main__":
    main()
