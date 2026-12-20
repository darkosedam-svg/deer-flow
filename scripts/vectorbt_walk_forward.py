# -*- coding: utf-8 -*-
"""Walk-forward test of MA crossover selection on real BTC-USD data.

Fetches ~6 years of daily candles from Coinbase's public API, then rolls
21 folds: on each fold the best fast/slow pair out of 140 candidates
(70 SMA + 70 EMA crossovers) is picked on the prior 365 days (in-sample)
and traded blind for the next 90 days (out-of-sample). Only out-of-sample
returns are chained, and the result is compared against holding a fixed
pair and against buy-and-hold over the same span.

Crossover signals at time t use only past prices, so slicing per-pair
daily returns from one full-history vectorized run has no lookahead.

Uses the same venv as vectorbt_btc_demo.py:

    .venv-vbt/bin/python scripts/vectorbt_walk_forward.py
"""

import numpy as np
import pandas as pd
import vectorbt as vbt

from vectorbt_btc_demo import fetch_btc_daily

IS_DAYS = 365   # in-sample window per fold
OOS_DAYS = 90   # out-of-sample window per fold
HISTORY_DAYS = 2190  # ~6 years
WARMUP = 200    # longest MA window, so every candidate is defined
FAST_WINDOWS = [5, 8, 10, 15, 20, 25, 30, 40, 50]
SLOW_WINDOWS = [20, 30, 40, 50, 75, 100, 125, 150, 200]


def candidate_returns(price: pd.Series) -> pd.DataFrame:
    """Daily returns of every SMA and EMA crossover pair, full history."""
    pairs = [(f, s) for f in FAST_WINDOWS for s in SLOW_WINDOWS if f < s]
    fasts, slows = zip(*pairs)
    frames = []
    for ewm, tag in [(False, "SMA"), (True, "EMA")]:
        fast_ma = vbt.MA.run(price, window=list(fasts), ewm=ewm, short_name="fast")
        slow_ma = vbt.MA.run(price, window=list(slows), ewm=ewm, short_name="slow")
        pf = vbt.Portfolio.from_signals(
            price,
            fast_ma.ma_crossed_above(slow_ma),
            fast_ma.ma_crossed_below(slow_ma),
            init_cash=10_000, fees=0.001,
        )
        rets = pf.returns()
        rets.columns = [f"{tag} {f}/{s}" for f, s in pairs]
        frames.append(rets)
    return pd.concat(frames, axis=1)


def summarize(rets: pd.Series, name: str) -> None:
    eq = (1 + rets).cumprod()
    total = eq.iloc[-1] - 1
    years = len(rets) / 365
    ann = (1 + total) ** (1 / years) - 1
    max_dd = (eq / eq.cummax() - 1).min()
    sharpe = rets.mean() / rets.std() * np.sqrt(365) if rets.std() > 0 else float("nan")
    print(f"{name:<28} total {total:+8.1%}   ann {ann:+7.1%}   maxDD {max_dd:6.1%}   Sharpe {sharpe:5.2f}")


def main() -> None:
    price = fetch_btc_daily(days=HISTORY_DAYS)
    print(f"Fetched {len(price)} candles: {price.index[0].date()} -> {price.index[-1].date()}")

    all_rets = candidate_returns(price)
    hold_rets = price.pct_change().fillna(0.0)

    n = len(price)
    folds = []
    i = max(IS_DAYS, WARMUP)
    while i + 1 < n:
        oos_end = min(i + OOS_DAYS, n)
        folds.append((i - IS_DAYS, i, oos_end))
        i = oos_end

    wf_rets, rows = [], []
    for is_start, is_end, oos_end in folds:
        is_perf = (1 + all_rets.iloc[is_start:is_end]).prod() - 1
        best = is_perf.idxmax()
        oos_r = all_rets[best].iloc[is_end:oos_end]
        wf_rets.append(oos_r)
        rows.append({
            "OOS start": price.index[is_end].date(),
            "OOS end": price.index[oos_end - 1].date(),
            "picked": best,
            "IS return": is_perf.max(),
            "OOS return": (1 + oos_r).prod() - 1,
            "hold OOS": (1 + hold_rets.iloc[is_end:oos_end]).prod() - 1,
        })

    wf = pd.concat(wf_rets)
    table = pd.DataFrame(rows)
    print(f"\n=== Walk-forward: IS={IS_DAYS}d, OOS={OOS_DAYS}d, {len(folds)} folds ===")
    print(table.to_string(index=False, formatters={
        "IS return": "{:+.1%}".format,
        "OOS return": "{:+.1%}".format,
        "hold OOS": "{:+.1%}".format,
    }))

    span = wf.index
    print(f"\n=== Out-of-sample period: {span[0].date()} -> {span[-1].date()} ({len(span)} days) ===")
    summarize(wf, "Walk-forward (re-picked)")
    summarize(all_rets["SMA 5/40"].loc[span], "Fixed SMA 5/40")
    summarize(all_rets["SMA 10/50"].loc[span], "Fixed SMA 10/50")
    summarize(hold_rets.loc[span], "Buy & hold")

    beat_hold = (table["OOS return"] > table["hold OOS"]).sum()
    print(f"\nFolds where picked strategy beat holding: {beat_hold}/{len(table)}")
    print(f"Folds with positive OOS return: {(table['OOS return'] > 0).sum()}/{len(table)}")


if __name__ == "__main__":
    main()
