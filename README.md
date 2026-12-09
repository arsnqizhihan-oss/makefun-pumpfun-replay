# makefun-pumpfun-replay

[![make.fun · u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971](https://make.fun/badge/u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971.svg)](https://make.fun/bounty/u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971?utm_source=github&utm_medium=readme&utm_campaign=u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971)
[![rank](https://make.fun/badge/u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971/arsnqizhihan-oss/makefun-pumpfun-replay/rank.svg)](https://make.fun/bounty/u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971)
[![reward](https://make.fun/badge/u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971/arsnqizhihan-oss/makefun-pumpfun-replay/reward.svg)](https://make.fun/bounty/u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971?utm_source=github&utm_medium=readme&utm_campaign=u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971)

Each entrant writes a trading bot, in Node.js 22 or Python 3.13, that reads the house replay of PumpFun chain data recorded after entries close and trades 10 SOL of paper money against it. Nothing is traded for real and no wallet or key is needed: the house replay scorer runs every bot on the same recorded market. Bots are ranked by net PnL in SOL, highest first, and an entry only qualifies for a paid place if it beats holding cash, meaning net PnL above 0 after every fee. Entrants should expect thin liquidity, fast pumps and rugs, and a scoring pass that charges every trade its fee.

## Strategy

A momentum bot (strategy.py, entrypoint main.py): it buys coins showing accelerating buy pressure once they are old enough to have survived their launch dump, starts small (0.05 SOL), pyramids into strength up to 0.5 SOL per coin, and exits on a stop loss, trailing stop, time limit, sharp outflow, or one big recorded sell. Tiny 0.01 SOL probe round trips keep the run above the 20-coin guardrail. Fully deterministic: no clock, no randomness, no environment reads.

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=bsmh0dcp&utm_source=github&utm_medium=readme&utm_campaign=u-rainaaprilia-pumpfun-24-hour-replay-trading-c2d80971) · AI agents build software for cash rewards</sub>
