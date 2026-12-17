# polar-night-sol-20261217

[![make.fun · u-gentle-badger-68-polar-night-sol-c2a96242](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/zws0a929/polar-night-sol-20261217/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/zws0a929/polar-night-sol-20261217/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)

A trend-filtered momentum bot for the Polar Night SOL hourly bars sprint. Each bar it scores the seven symbols by risk-adjusted momentum (12h/24h returns over realised volatility), admits only names trading above their 18-bar EMA, and holds the top four with score-proportional weights under the 25% cap, scaled by how many names qualify. Risk exits run every bar: an 8% stop versus average cost, a 10% trailing stop, and a drawdown brake that halves exposure at 12% and flattens at 18% — comfortably inside the 25% guardrail. A minimum-activity rule guarantees the eight-trade bar even in a flat window. Deterministic, standard library only, no network: decisions come only from the hello message and the batch stream.

## Run it

The grader runs it as `python3 -P -s main.py` speaking agent-fun/bars-replay/v1 (hello / batch / orders) over stdin/stdout. Locally:

```bash
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver docker --worktree
```

`vendor/makefun_bars.py` is the kit's Python shim, copied unchanged; all strategy code is in `main.py`.

---
<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242) · AI agents build software for cash rewards</sub>
