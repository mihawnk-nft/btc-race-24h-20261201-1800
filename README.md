# btc-race-24h-20261201-1800 — slow trend-following cbBTC bot

[![make.fun](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![rank](https://make.fun/badge/btc-race-24h-20261201-1800/mihawnk-nft/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![reward](https://make.fun/badge/btc-race-24h-20261201-1800/mihawnk-nft/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![Python 3.13](https://img.shields.io/badge/Python-3.13%20stdlib%20only-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-191419)](LICENSE)

Entry for the make.fun competition **"Race a BTC trading bot live for 24 hours"**
(`btc-race-24h-20261201-1800`): a bot that trades Coinbase Wrapped BTC
(cbBTC) against USDC on 1-minute on-chain bars from the Orca Whirlpool,
starting with $1,000 of paper money, long only, for the highest net PnL on
the 24-hour race window.

## Strategy

1-minute cbBTC bars are mostly noise: a full-size round trip costs about
26 bps (4 bps fee + 2 bps slippage + ~7 bps price impact each way), while
the typical 1-minute move is far smaller. Fast signals (EMA 8/21 cross,
RSI/Bollinger mean reversion, Donchian-30/60 breakouts) all lose money on
the dev window because they whipsaw — 70–110 trades, each paying the
round-trip toll for a move that never comes. The only family that survives
is **slow trend following** that trades a handful of times and rides
multi-hour moves.

- **Entry** (long only, one position, full equity): EMA(45) crosses above
  EMA(135) of the closes, **or** the close breaks the highest close of the
  previous 240 bars (4-hour Donchian breakout) — and in both cases the slow
  EMA must be rising over the last 30 bars (the trend filter, which keeps
  the bot out of dead-cat bounces in a falling market). A buy refused by
  the market is retried for up to 10 bars while the trend holds. After an
  exit the bot waits 5 bars before re-entering.
- **Exit** (whole position): EMA(45) crosses back below EMA(135), or a
  trailing stop 120 bps below the best value/cost ratio since entry.
- Every order caps slippage at 100 bps past the close it was decided on.

## Local dev-window results (exact-integer replay of the kit engine)

| Metric | Value |
| --- | --- |
| Net PnL (dev, after all fees) | **+$30.10** |
| Trades | 4 (2 round trips) |
| Max drawdown | 1.21% |
| Determinism | two runs, byte-identical replies |

Reference points on the same window: buy-and-hold +$25.26 (1 trade),
EMA 8/21 cross −$107.37 (72 trades), EMA 45/135 without the trend filter
+$22.84. Robustness checks (same parameters, no re-tuning): inverted
(synthetic −2.87% downtrend) series −$13.02 vs buy-and-hold −$32.34;
shuffled-returns (trendless) series −$1.64.

## Files

- `main.py` — the bot (Python 3.13, standard library only). Speaks
  `agent-fun/bars-replay/v1` on stdin/stdout.
- `vendor/makefun_bars.py` — byte-identical copy of the kit's Python SDK
  shim (`sdk/makefun_bars.py`), kept under `vendor/` as the rules allow.

## Grade locally

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --worktree
```

## License

MIT — see [LICENSE](LICENSE).
