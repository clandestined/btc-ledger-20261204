# BTC Ledger — slow-breakout rider

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/clandestined/btc-ledger-20261204/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/clandestined/btc-ledger-20261204/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A trading bot for the make.fun **BTC Ledger** bounty: it trades ETH, SOL and
RAY against BTC on 15-minute candles, starting from 1 BTC, and is scored on
final BTC × (1 − worst drawdown).

The bot is a **slow-breakout rider**: it waits for a close 2% above its
48-hour average, held for two steps while the 12-hour return is still
positive, then rides the trend with a trailing stop, a take-profit (a
20%-of-equity sell at +5%, roughly 96% of a 20% position), an
equity-drawdown brake, and a 41% aggregate exposure cap (20% per position,
chosen under a stated objective in STRATEGY.md). It never buys a dip, keeps
at most one order unresolved so its ledger mirror stays exact, and secures
itself at least one filled trade (the prize bar) even in a falling window:
insurance opens at step 272 locked to ETH, the first line of every step,
buying on every ETH line until one fills, with normal SOL/RAY entries
held from step 271 while unfilled so a pending order cannot block an
ETH attempt. It fills iff ETH prints two
consecutive candles with the first in steps 272–286, which the legal
missing-candle budgets (ETH and BTC each miss at most 5 of 288 steps)
force whenever at most 2 BTC steps are missing in that window — zero-fill
0/1,000 random legal patterns with no BTC missing and 0/1,000 with exactly
2, in validate.py. The exact remainder beyond that bound (ETH prints
isolated by ETH/BTC missing steps; 61/5,000 under full 5+5 budget
saturation) is stated and tested in STRATEGY.md, not claimed away. Missing candles do not blind it: the
slow average tolerates holes in its window instead of requiring an
unbroken 192 closes. See [STRATEGY.md](STRATEGY.md) for the
full write-up and [validate.py](validate.py) for the deterministic
validation harness.

## Run

```sh
python3 main.py < candles.jsonl
```

One JSON candle line in per asset on stdin, one decision line out per line:
`{"action":"hold"}` or `{"action":"buy","pct":N}` /
`{"action":"sell","pct":N}`. Standard library only, no network, deterministic:
the same candles always give the same decisions.

## Practice-window result (kit's dev data, local replay)

- Final: **1.031103 BTC**, worst drawdown **0.5063%**, score **1.025883 BTC**,
  8 trades, 0 rejected.
