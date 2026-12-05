# BTC Ledger — slow-breakout rider

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/clandestined/btc-ledger-20261204/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/clandestined/btc-ledger-20261204/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A trading bot for the make.fun **BTC Ledger** bounty: it trades ETH, SOL and
RAY against BTC on 15-minute candles, starting from 1 BTC, and is scored on
final BTC × (1 − worst drawdown).

The bot is a **slow-breakout rider**: it waits for a close 2% above its
48-hour average, held for two steps while the 12-hour return is still
positive, then rides the trend with a trailing stop, a take-profit, and a hard
equity-drawdown brake. It never buys a dip. See
[STRATEGY.md](STRATEGY.md) for the full write-up, the practice-window
measurements, and the multi-window validation.

## Run

```sh
python3 main.py < candles.jsonl
```

One JSON candle line in per asset on stdin, one decision line out per line:
`{"action":"hold"}` or `{"action":"buy","pct":N}` /
`{"action":"sell","pct":N}`. Standard library only, no network, deterministic:
the same candles always give the same decisions.

## Practice-window result (kit's dev data, local replay)

- Final: **1.0487 BTC**, worst drawdown **1.42%**, score **1.0338 BTC**,
  8 trades, 0 rejected.
