# -*- coding: utf-8 -*-
"""MA crossover backtests across multiple assets (Coinbase daily data).

Generalizes the BTC/ETH demos: for each product it fetches ~2 years of
daily candles from Coinbase's public Exchange API (no API key needed),
backtests the SMA 10/50 and 5/40 crossovers against buy-and-hold, and
sweeps the full 70-pair SMA and EMA window grids, reporting each asset's
best pair and how many pairs beat holding.

Usage (same venv as the other vectorbt scripts):

    .venv-vbt/bin/python scripts/vectorbt_multi_asset.py
    .venv-vbt/bin/python scripts/vectorbt_multi_asset.py BTC-USD ETH-USD SOL-USD
    .venv-vbt/bin/python scripts/vectorbt_multi_asset.py --days 365 BTC-USD
"""

import argparse
import datetime as dt

import pandas as pd
import requests
import vectorbt as vbt

API = "https://api.exchange.coinbase.com/products/{product}/candles"
GRANULARITY = 86400  # daily candles
BATCH = 300  # Coinbase's max candles per request

FAST_WINDOWS = [5, 8, 10, 15, 20, 25, 30, 40, 50]
SLOW_WINDOWS = [20, 30, 40, 50, 75, 100, 125, 150, 200]


def fetch_daily(product: str, days: int) -> pd.Series:
    """Fetch daily closes for one Coinbase product, paginated in 300-day chunks."""
    end = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - dt.timedelta(days=days)
    rows, chunk_start = [], start
    while chunk_start < end:
        chunk_end = min(chunk_start + dt.timedelta(days=BATCH), end)
        resp = requests.get(
            API.format(product=product),
            params={
                "granularity": GRANULARITY,
                "start": chunk_start.isoformat(),
                "end": chunk_end.isoformat(),
            },
            timeout=30,
        )
        resp.raise_for_status()
        rows.extend(resp.json())  # [time, low, high, open, close, volume]
        chunk_start = chunk_end
    df = pd.DataFrame(rows, columns=["time", "low", "high", "open", "close", "volume"])
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.drop_duplicates("time").sort_values("time").set_index("time")
    return df["close"].astype(float).rename(product)


def crossover_pf(price: pd.Series, fast_w, slow_w, ewm=False) -> vbt.Portfolio:
    fast = vbt.MA.run(price, window=fast_w, ewm=ewm, short_name="fast")
    slow = vbt.MA.run(price, window=slow_w, ewm=ewm, short_name="slow")
    return vbt.Portfolio.from_signals(
        price,
        fast.ma_crossed_above(slow),
        fast.ma_crossed_below(slow),
        init_cash=10_000,
        fees=0.001,
    )


def analyze(product: str, days: int) -> dict:
    price = fetch_daily(product, days)
    print(
        f"\n=== {product}: {len(price)} candles, "
        f"{price.index[0].date()} -> {price.index[-1].date()}, "
        f"latest close ${price.iloc[-1]:,.2f} ==="
    )

    hold = vbt.Portfolio.from_holding(price, init_cash=10_000)
    pf_1050 = crossover_pf(price, 10, 50)
    pf_540 = crossover_pf(price, 5, 40)
    for name, pf in [("SMA 10/50", pf_1050), ("SMA 5/40", pf_540)]:
        print(
            f"{name:<10} total {pf.total_return():+8.2%}   "
            f"maxDD {pf.max_drawdown():6.1%}   trades {pf.trades.count():>2}   "
            f"Sharpe {pf.sharpe_ratio():5.2f}"
        )
    print(f"{'Buy & hold':<10} total {hold.total_return():+8.2%}   maxDD {hold.max_drawdown():6.1%}")

    pairs = [(f, s) for f in FAST_WINDOWS for s in SLOW_WINDOWS if f < s]
    fasts, slows = zip(*pairs)
    result = {"product": product, "hold": hold.total_return()}
    for ewm, tag in [(False, "SMA"), (True, "EMA")]:
        pf = crossover_pf(price, list(fasts), list(slows), ewm=ewm)
        tr = pd.Series(pf.total_return().values, index=pd.MultiIndex.from_tuples(pairs))
        best_pair = tr.idxmax()
        beat = int((tr > result["hold"]).sum())
        print(
            f"{tag} sweep: best {best_pair[0]}/{best_pair[1]} at {tr.max():+.1%}, "
            f"median {tr.median():+.1%}, beat hold {beat}/{len(tr)}"
        )
        result[tag] = {"best": best_pair, "best_return": tr.max(), "beat_hold": beat}
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="MA crossover backtests across assets")
    parser.add_argument("products", nargs="*", default=["BTC-USD", "ETH-USD"],
                        help="Coinbase product ids (default: BTC-USD ETH-USD)")
    parser.add_argument("--days", type=int, default=730, help="history length in days")
    args = parser.parse_args()

    print(f"vectorbt version: {vbt.__version__}")
    results = [analyze(p, args.days) for p in args.products]

    print("\n=== Cross-asset summary ===")
    for r in results:
        print(
            f"{r['product']:<10} hold {r['hold']:+8.1%}   "
            f"best SMA {r['SMA']['best'][0]}/{r['SMA']['best'][1]} {r['SMA']['best_return']:+8.1%}   "
            f"best EMA {r['EMA']['best'][0]}/{r['EMA']['best'][1]} {r['EMA']['best_return']:+8.1%}"
        )


if __name__ == "__main__":
    main()
