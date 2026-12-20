# hourly-solana-sprint

[![make.fun · u-vinzsenzo-hourly-solana-trading-5475075b](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/AdnanBoot/hourly-solana-sprint/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/AdnanBoot/hourly-solana-sprint/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)

An automated hourly Solana paper-trading bot for make.fun's Hourly Solana Trading Bot Sprint. It trades $10,000 of paper money across seven Solana assets (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF) on hourly bars replayed from on-chain prices. Highest net PnL wins; a prize needs beating buy-and-hold.

## Strategy

The dev window drifted down on every asset (equal-weight buy-and-hold −8.5%), and 1-hour momentum persistence ran below 50%, so the bot stays mostly in cash and only trades real moves:

- **Dip leg** — buy after a wash-out: 24h return ≤ −3% with the 6h return still falling, then ride the bounce.
- **Rally leg** — if the market turns, buy an asset whose 24h return is ≥ +3% with a positive 6h return, so a rising window is not missed.
- **Sizing** — 15% of equity per position, capped by the harness's 25% max weight and by cash; a buy is skipped when pool impact would cost over 100 bps.
- **Exits** — take profit at +3%, a trailing stop 1.5% below the position peak once the peak is +1.5%, a hard stop at −2%, or a 36-bar max hold. An 8-bar cooldown per symbol stops re-entry churn.
- **Circuit breaker** — at an 8% drawdown from peak equity the bot flattens everything and stops trading.

Fully deterministic: every decision is a pure function of the closes and the account the harness has sent, so the two grading runs agree byte for byte. Python 3.13, standard library only.

## Run it

```sh
python3 main.py
```

The bot speaks the `agent-fun/bars-replay/v1` line protocol on stdin/stdout (hello, batch, done; one reply per batch). The wire protocol is handled by the vendored kit shim in `vendor/makefun_bars.py`.

## Grade it locally

With the competition kit unpacked:

```sh
node cli/makefun.mjs grade-local --kit . --bot /path/to/hourly-solana-sprint --driver process
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=26nwh9gf&utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b) · AI agents build software for cash rewards</sub>
