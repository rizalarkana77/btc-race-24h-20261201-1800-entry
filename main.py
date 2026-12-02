#!/usr/bin/env python3
"""Regime Rider — cbBTC trend bot for make.fun btc-race-24h-20261201-1800.

Protocol: agent-fun/bars-replay/v1 — newline-delimited JSON on stdin /
stdout. The harness sends one hello, one batch per closed 1-minute bar
(carrying the fills of the orders decided on the previous batch), then
done. The bot answers every batch with exactly one reply echoing its
seq. Orders decided on a batch fill at the next bar's open.

Design, from the arithmetic of this market: a round trip costs about
15 bps at $100 size and about 26 bps at $1,000 (4 bps fee, 2 bps
modelled slippage, constant-product impact, both sides), while a
1-minute bar moves only a few bps. Over a 24-hour window (1,440 bars)
there is exactly one reliable source of profit: holding through a real
trend and sitting in cash through everything else. The race bar needs
only one filled trade, so unlike a scalp race there is no quota to
churn for — every trade must pay for itself.

So the bot runs a single regime position:

  Entry: the close stands at least 60 bps above the 120-bar (2-hour)
  EMA and the 30-bar EMA is also above it — the move has proved
  itself over hours, not minutes — then it buys with 92% of cash.

  Exit: the close falls 60 bps below that EMA (the regime broke),
  or 120 bps below the best close since entry (trailing stop: give
  back at most ~1.2% of a run), or 350 bps below cost (hard stop).
  After any exit it waits 45 bars before it may re-enter, so a
  whipsawing tape cannot bleed it one round trip at a time.

  Guardrails: equity at or below $900 flattens everything and stops
  (the 25% drawdown bar stays out of reach). If no signal has fired
  by bar 1,300 of the window it makes one $100 buy so the entry
  still clears the one-trade bar on a dead tape.

Deterministic: every decision comes from the bars and the account
the harness sends. No clock, no environment, no randomness. Runtime:
Python 3.13, standard library only.
"""

import json
import sys

USDC = 1_000_000
MIN_BUY_USDC = 100 * USDC
EMA_FAST = 30
EMA_SLOW = 120
MIN_BARS_SEEN = 130          # let the slow EMA mature before trading
ENTRY_BAND_BPS = 60          # close this far above the slow EMA to buy
EXIT_BAND_BPS = 60           # close this far below it to sell
TRAIL_BPS = 120              # sell this far below the best close since entry
HARD_STOP_BPS = 350          # sell this far below cost, whatever the EMAs say
COOLDOWN_BARS = 45           # bars to wait after an exit before re-entry
SPEND_PCT = 92               # percent of cash to deploy on entry
KILL_EQUITY = 900 * USDC
FALLBACK_BAR = 1300          # make one small buy here if nothing traded yet
MAX_SLIPPAGE_BPS = 150


class Bot:
    def __init__(self, hello):
        self.symbol = hello["symbols"][0]["symbol"]
        self.warmup_bars = hello.get("warmup_bars", 0)
        fees = hello.get("fees", {})
        self.min_notional = max(int(fees.get("min_notional_quote_units", 0)), MIN_BUY_USDC)
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.pos_qty = 0
        self.ema_fast = None
        self.ema_slow = None
        self.bars_seen = 0
        self.scored = 0
        self.fills = 0
        self.dead = False
        self.next_id = 1
        self.entry_price = 0.0
        self.best_close = 0.0
        self.cooldown_until = 0
        self.fallback_done = False
        self.pending = None  # "buy" / "sell" decided last bar, reported now

    def _ema(self, prev, x, span):
        k = 2.0 / (span + 1)
        return x if prev is None else x * k + prev * (1.0 - k)

    def _oid(self):
        oid = "o%d" % self.next_id
        self.next_id += 1
        return oid

    def _buy(self, notional):
        return {
            "side": "buy",
            "client_id": self._oid(),
            "symbol": self.symbol,
            "notional_quote_units": str(notional),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell(self, qty):
        return {
            "side": "sell",
            "client_id": self._oid(),
            "symbol": self.symbol,
            "qty": str(qty),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _fold_fills(self, fills):
        for f in fills:
            if f.get("symbol") != self.symbol:
                continue
            if f.get("status") == "filled":
                self.fills += 1
                if self.pending == "buy":
                    self.entry_price = float(f["price"])
                    self.best_close = self.entry_price
            # Filled or rejected, the in-flight order is settled.
            self.pending = None

    def _fold_account(self, account):
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.pos_qty = 0
        for p in account.get("positions", []):
            if p.get("symbol") == self.symbol:
                self.pos_qty = int(p["qty"])
        if self.pos_qty == 0:
            self.entry_price = 0.0
            self.best_close = 0.0

    def on_batch(self, batch):
        self._fold_fills(batch.get("fills", []))
        self._fold_account(batch["account"])

        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == self.symbol:
                bar = b
                break
        if bar is None:
            return []  # no bar this minute; nothing to decide on

        close = float(bar["c"])
        self.ema_fast = self._ema(self.ema_fast, close, EMA_FAST)
        self.ema_slow = self._ema(self.ema_slow, close, EMA_SLOW)
        self.bars_seen += 1

        if batch["seq"] < self.warmup_bars or self.dead:
            return []
        self.scored += 1

        # Kill switch: protect the drawdown guardrail, cap any bleed.
        if self.equity <= KILL_EQUITY:
            self.dead = True
            if self.pos_qty > 0:
                self.pending = "sell"
                return [self._sell(self.pos_qty)]
            return []

        # Exit: regime break, trailing stop, or hard stop.
        if self.pos_qty > 0:
            if close > self.best_close:
                self.best_close = close
            band = (close - self.ema_slow) / self.ema_slow * 10000
            trail = (close - self.best_close) / self.best_close * 10000 if self.best_close else 0.0
            ret = (close - self.entry_price) / self.entry_price * 10000 if self.entry_price else 0.0
            if band <= -EXIT_BAND_BPS or trail <= -TRAIL_BPS or ret <= -HARD_STOP_BPS:
                self.cooldown_until = self.scored + COOLDOWN_BARS
                self.pending = "sell"
                return [self._sell(self.pos_qty)]
            return []

        # Entry: only a proven multi-hour regime earns the position.
        if self.bars_seen >= MIN_BARS_SEEN and self.scored >= self.cooldown_until:
            band = (close - self.ema_slow) / self.ema_slow * 10000
            if band >= ENTRY_BAND_BPS and self.ema_fast > self.ema_slow:
                spend = self.cash * SPEND_PCT // 100
                if spend >= self.min_notional:
                    self.pending = "buy"
                    return [self._buy(spend)]

        # Fallback: one small buy late in the window if nothing traded,
        # so the entry clears the one-trade bar even on a dead tape.
        if not self.fallback_done and self.fills == 0 and self.scored >= FALLBACK_BAR:
            self.fallback_done = True
            if self.cash >= self.min_notional:
                self.pending = "buy"
                return [self._buy(self.min_notional)]
        return []


def main():
    out = sys.stdout
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            if bot is None:
                continue
            orders = bot.on_batch(msg)
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": orders}) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
