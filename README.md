# stocks-race-24h-bot

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/fishit1070/stocks-race-24h-bot/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/fishit1070/stocks-race-24h-bot/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Breakout Rider — 60-bar breakout core + dip-scalp sleeve. A deterministic, stdlib-only bars-replay/v1 trading bot for the Stocks Race 24h: long-only paper trading on NVDAX, QQQX, SPYX and TSLAX from $1,000. The core sleeve rides 5-bar momentum confirmed by a 60-bar breakout, sized to 50% of equity with a 100 bps trailing stop; the scalp sleeve buys fixed $20 dips when flat and exits on ±60 bps or 30 bars. A global 18% drawdown latch sells everything and stops trading.

## Run it

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=3vtcy5az&utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
