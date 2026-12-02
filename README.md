# Regime Rider — a cbBTC trend bot that only holds proven multi-hour moves

[![Regime Rider](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![Rank](https://make.fun/badge/btc-race-24h-20261201-1800/rizalarkana77/btc-race-24h-20261201-1800-entry/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![Reward](https://make.fun/badge/btc-race-24h-20261201-1800/rizalarkana77/btc-race-24h-20261201-1800-entry/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

A long-only bot for the 24-hour cbBTC race on 1-minute bars (make.fun).
It holds one regime position only while the price has proved a real
multi-hour trend, sits in cash through everything else, and carries a
kill switch that flattens the book long before the 25% drawdown
guardrail is in reach.

## Why this shape

- **Costs set the strategy.** A round trip costs ~15 bps at $100 size
  and ~26 bps at $1,000 (4 bps fee, 2 bps modelled slippage,
  constant-product impact, both sides), while a 1-minute bar moves
  only a few bps. Over 1,440 bars the only reliable profit is drift:
  being long through a real trend. This race needs only one filled
  trade to meet its bar, so there is no quota to churn for — every
  trade must pay for itself.
- **It trades proof, not noise.** The bot buys only when the close
  stands 60 bps clear of its 120-bar (2-hour) EMA with the 30-bar EMA
  also above it, and sells on a 60 bps regime break, a 120 bps
  trailing stop from the best close since entry, or a 350 bps hard
  stop. A 45-bar cooldown after every exit keeps a whipsawing tape
  from bleeding it one round trip at a time.
- **Local replay results** (exact fill model from the rules: next-bar
  open fills, 4 bps fee, 2 bps slippage, impact vs open depth):
  on this competition's published dev window the bot nets
  **+$28.81 after every fee** (2 fills, max drawdown 1.26%) — clear
  of the dev gate. On two older 1,440-bar windows it nets +$8.76
  and −$4.80, so the parameters sit on a plateau, not a knife-edge
  fit to one window. Two executions on the same data produce
  byte-identical replies (verified locally).

## Strategy

- Gauges: 30-bar and 120-bar EMAs of closes.
- Entry: buy with 92% of cash when the close is ≥ 60 bps above the
  120-bar EMA and the 30-bar EMA is above it (after 130 bars seen).
- Exit: sell all when the close is ≤ 60 bps below the 120-bar EMA,
  ≤ 120 bps below the best close since entry, or ≤ 350 bps below
  cost. Then wait 45 bars before any re-entry.
- Kill switch: equity ≤ $900 sells everything and stops trading.
- Fallback: if nothing has traded by bar 1,300, one $100 buy clears
  the one-trade bar on a dead tape.
- One order per bar, sizes capped by cash. Deterministic: every
  decision comes from the bars and the account the harness sends.
  No clock, no environment, no randomness. Standard library only.

## Files

- `main.py` — the bot (Python 3.13, standard library only, speaks
  agent-fun/bars-replay/v1 directly)
- `LICENSE` — MIT
