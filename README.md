[![make.fun · u-luna-dev-hourly-sol-usdc-paper-99f57764](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-99f57764.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-99f57764?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-99f57764)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-99f57764/kampungamanah/sol-luna-b36/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-99f57764/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-99f57764)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-99f57764/kampungamanah/sol-luna-b36/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-99f57764?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-99f57764)

# Tidepool Reversion — hourly SOL/USDC paper trading

A deterministic mean-reversion bot for the `agent-fun/bars-replay/v1`
protocol (`main.py`, Python standard library only, vendored SDK in
`vendor/`). It is the opposite of a trend follower: it buys washouts and
sells bounces, and only holds broad market exposure when the whole
universe is already rising.

## Rules

- **Dip entry:** a symbol down at least 2% over the trailing 12 hourly
  bars with RSI(14) at or below 48 is bought with 16% of equity.
  Deepest drop first, at most 3 dip positions, 4-bar cooldown per symbol
  after an exit.
- **Scale-in:** if a dip position falls a further 2.5%, one extra 8%
  tranche is bought (16% + 8% stays under the 25% weight cap). Mean
  reversion is a claim about price, not timing, so full size is not
  committed at the first signal.
- **Dip exit:** +2.5% take-profit, -5% stop-loss, or 30 bars maximum
  hold, whichever comes first.
- **Bull-regime core:** when the median symbol is up more than 2% over
  24 hours, cash would forfeit the move, so the bot holds an
  equal-weight core of 13% per symbol (~91% invested) and drops it when
  the median 24h return falls below -0.5%.
- **Trade pacing:** if fewer than 8 fills are banked by bar 36 (54), the
  dip threshold loosens to 60% (35%) of normal so a quiet 72-hour final
  window still meets the minimum-trade guardrail.
- Orders use a 300 bps max-slippage bound, respect cash and the weight
  cap via the SDK helpers, and use only bars already seen. No randomness,
  clock, environment, or network access: identical bars always produce
  identical orders.

## Practice-window results (kit dev dataset, local grader)

Graded with `node cli/makefun.mjs grade-local --kit . --bot <repo>
--driver process` on the 136-bar dev window, $10,000 starting capital,
10 bps fee + 5 bps slippage plus modelled pool impact, 1-bar latency:

| | Net PnL | Trades | Max drawdown |
| --- | ---: | ---: | ---: |
| Tidepool Reversion | **-25.67 USDC** (-0.26%) | 38 | 4.22% |
| Buy-and-hold baseline | -869.34 USDC (-8.69%) | 7 | 10.92% |

The dev window was a broad selloff (every symbol down 3-15%), so the
goal was capital preservation with dip-buying rather than chasing; the
bot beat buy-and-hold by about 844 USDC while meeting the guardrails
(>=8 trades, drawdown <=25%). Fees were 57.68 USDC; at double fees the
result was -83.06 USDC. The grader's second execution reproduced the
action log byte for byte.

Robustness checks (offline simulation with the same rules and costs,
approximating pool impact): the three dev sub-periods returned roughly
+175 / -12 / +15 USDC, and every rolling 72-hour slice of the dev
window produced at least 8 trades with a median result near -85 USDC
against a far deeper buy-and-hold loss over the same slices. Parameters
were chosen from the middle of stable neighbourhoods (dip threshold,
scale-in size, exits), not from the single best-fitting cell.

## Layout

- `main.py` — the strategy (entrypoint).
- `vendor/makefun_bars.py` — the kit's unmodified Python SDK shim.
- `.makefun/owner.json` — wallet claim file.
- `LICENSE` — MIT.
