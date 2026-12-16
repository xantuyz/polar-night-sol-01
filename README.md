# Polar Night SOL Hourly Sprint bot

[![make.fun · u-gentle-badger-68-polar-night-sol-c2a96242](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/xantuyz/polar-night-sol-01/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/xantuyz/polar-night-sol-01/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)

Long-only hourly Solana bars bot (paper trading): a staged liquid-core probe,
washout-reclaim seats bought only after a green reclaim, a relative-momentum
rider that refuses stretched moves, and stops, trailing exits, a time stop and
a portfolio drawdown brake. Exposure is earned by breadth and median momentum;
in a falling tape most capital stays in cash. Deterministic, standard library
only, no network, no clock, no randomness.

Run: `python3 main.py` speaks the agent-fun/bars-replay/v1 hello/batch/orders
protocol on stdin/stdout via the vendored `vendor/makefun_bars.py` shim.
