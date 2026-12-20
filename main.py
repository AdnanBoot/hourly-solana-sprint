"""Hourly Solana Trading Bot Sprint — make.fun entry.

An automated hourly SOL/USDC paper-trading bot for the bars-replay/v1 harness.
It trades $10,000 of paper money across seven Solana assets (FARTCOIN, JITOSOL,
POPCAT, RAY, SOL, WETH, WIF) on hourly bars, replayed from on-chain prices.

Strategy (from the dev window's own numbers: every asset drifted down about
-3% to -14% over 136 bars, equal-weight buy-and-hold -8.5%, and 1h momentum
persistence ran below 50%, so trend-chasing loses after fees):
  * Stay mostly in cash. Cash alone beats buy-and-hold whenever the market
    falls or goes sideways, and it caps the drawdown far below the 25%
    guardrail.
  * Dip leg: buy an asset only after a real wash-out — its 24h return at or
    below -3% and its 6h return still falling — then ride the bounce.
  * Rally leg: if the market turns and an asset's 24h return is at or above
    +3% with a positive 6h return, buy and ride the rally instead of sitting
    it out, so a rising final window is not missed.
  * Every position is 15% of equity, capped by the harness's 25% max weight
    and by cash, and skipped when pool impact would cost more than 100 bps.
  * Exits: take profit at +3%, a trailing stop 1.5% below the position's peak
    once the peak is at least +1.5%, a hard stop at -2%, or a 36-bar max hold.
  * A per-symbol 8-bar cooldown after an exit stops re-entry churn.
  * Circuit breaker: if equity ever falls 8% below its peak, flatten every
    position and stop trading for the rest of the run.

The bot is fully deterministic: every decision is a pure function of the
closes and the account the harness has sent so far. It never reads the clock,
the environment, or an unseeded random, so its two grading runs agree byte
for byte. Python 3.13, standard library only; the wire protocol is spoken by
the vendored kit shim (vendor/makefun_bars.py, the kit's own sdk file).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants (all fractions of price / equity) ---
LOOKBACK_LONG = 24      # bars for the 24h return
LOOKBACK_SHORT = 6      # bars for the 6h return
HISTORY_NEEDED = LOOKBACK_LONG + 1
DIP_LONG = -0.03        # dip leg: 24h return at or below this
DIP_SHORT = -0.005      # dip leg: 6h return at or below this
RALLY_LONG = 0.03       # rally leg: 24h return at or above this
SIZE_FRAC_NUM = 15      # buy size: 15% of equity
SIZE_FRAC_DEN = 100
TAKE_PROFIT = 0.03      # exit at +3% over cost
TRAIL_TRIGGER = 0.015   # trailing stop arms once peak is +1.5%
TRAIL_GIVEBACK = 0.015  # trailing stop: 1.5% below the peak
STOP_LOSS = -0.02       # hard stop at -2% over cost
MAX_HOLD_BARS = 36      # max bars to hold a position
COOLDOWN_BARS = 8       # bars to wait before re-entering a symbol
MAX_IMPACT_BPS = 100    # skip a buy whose pool impact exceeds this
MAX_SLIPPAGE_BPS = 100  # per-order slippage bound sent to the harness
MIN_NOTIONAL = 1_000_000  # $1 in quote units (the harness minimum)
CASH_RESERVE = 10_000_000  # keep $10 of cash unspent
CIRCUIT_DRAWDOWN = 0.08  # halt trading at an 8% drawdown from peak equity


class Bot:
    """Per-run state. All of it derives from the harness messages only."""

    def __init__(self):
        self.history = {}       # symbol -> list of closes (float USDC)
        self.entry_seq = {}     # symbol -> batch seq the position opened
        self.peak_value = {}    # symbol -> highest position value seen (quote units)
        self.last_exit_seq = {}  # symbol -> batch seq of the last exit
        self.was_held = set()   # symbols held on the previous batch
        self.equity_peak = 0    # highest equity seen (quote units)
        self.halted = False     # circuit breaker tripped

    def on_batch(self, state, batch):
        # Fold this batch's closes into history first: warm-up bars build the
        # history the strategy needs, even though no order may be decided on
        # one (the harness rejects warm-up orders).
        for symbol in state.symbols:
            close = state.close(symbol)
            if close is None:
                continue
            self.history.setdefault(symbol, []).append(close)
        if state.warming_up:
            return []

        # Circuit breaker: track the equity peak; halt on an 8% drawdown.
        if state.equity > self.equity_peak:
            self.equity_peak = state.equity
        if self.equity_peak > 0:
            drawdown = (self.equity_peak - state.equity) / self.equity_peak
            if drawdown >= CIRCUIT_DRAWDOWN:
                self.halted = True
        if self.halted:
            orders = []
            for symbol in list(state.positions):
                orders.append(self._sell_all(state, symbol))
            self._remember_exits(state)
            return [o for o in orders if o is not None]

        orders = []
        held_now = set(state.positions)
        for symbol in state.symbols:
            closes = self.history.get(symbol, [])
            if len(closes) < HISTORY_NEEDED:
                continue
            holding = state.positions.get(symbol)
            if holding is not None:
                order = self._maybe_exit(state, symbol, closes)
                if order is not None:
                    orders.append(order)
        # Entries share one cash pool: seven 15%-of-equity buys would total
        # 105% of equity, so the harness would reject the last one for
        # insufficient cash. Rank the candidates by signal strength (deepest
        # dip, or strongest rally, first) and spend the cash in that order,
        # so the best setups get filled and nothing is decided that cannot
        # pay. A sell's proceeds never fund a buy of the same reply, so the
        # budget is the cash on hand, not cash plus this reply's sells.
        candidates = []
        for symbol in state.symbols:
            closes = self.history.get(symbol, [])
            if len(closes) < HISTORY_NEEDED:
                continue
            if symbol in state.positions:
                continue
            score = self._entry_score(closes)
            if score is not None:
                candidates.append((score, symbol, closes))
        candidates.sort(key=lambda item: -item[0])
        remaining = state.cash - CASH_RESERVE
        for _score, symbol, closes in candidates:
            order = self._maybe_enter(state, symbol, closes, remaining)
            if order is not None:
                orders.append(order)
                remaining -= order["notional_quote_units"]
        self._remember_exits(state)
        self.was_held = held_now
        return orders

    def _remember_exits(self, state):
        """Note symbols that stopped being held, for the re-entry cooldown."""
        for symbol in self.was_held - set(state.positions):
            self.last_exit_seq[symbol] = state.seq
            self.entry_seq.pop(symbol, None)
            self.peak_value.pop(symbol, None)

    def _sell_all(self, state, symbol):
        holding = state.positions.get(symbol)
        if holding is None or holding.qty <= 0:
            return None
        return {"side": "sell", "symbol": symbol, "qty": holding.qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _maybe_exit(self, state, symbol, closes):
        holding = state.positions[symbol]
        value = state.value(symbol, holding.qty)
        if value <= 0 or holding.cost <= 0:
            return None
        pnl = value / holding.cost - 1.0
        peak = self.peak_value.get(symbol, value)
        if value > peak:
            peak = value
            self.peak_value[symbol] = value
        peak_pnl = peak / holding.cost - 1.0
        age = state.seq - self.entry_seq.get(symbol, state.seq)
        take_profit = pnl >= TAKE_PROFIT
        trailing = peak_pnl >= TRAIL_TRIGGER and pnl <= peak_pnl - TRAIL_GIVEBACK
        stop = pnl <= STOP_LOSS
        too_old = age >= MAX_HOLD_BARS
        if take_profit or trailing or stop or too_old:
            return self._sell_all(state, symbol)
        return None

    def _entry_score(self, closes):
        """Signal strength for ranking entry candidates, or None for no setup.

        A dip scores by how deep it is (-r_long, positive when oversold); a
        rally scores by how strong it is (r_long). The deeper/stronger the
        move, the earlier the candidate spends the reply's cash.
        """
        r_long = closes[-1] / closes[-1 - LOOKBACK_LONG] - 1.0
        r_short = closes[-1] / closes[-1 - LOOKBACK_SHORT] - 1.0
        if r_long <= DIP_LONG and r_short <= DIP_SHORT:
            return -r_long
        if r_long >= RALLY_LONG and r_short > 0:
            return r_long
        return None

    def _maybe_enter(self, state, symbol, closes, remaining):
        # A position opens only once the fill lands; record the entry then.
        if symbol in self.entry_seq:
            return None
        last_exit = self.last_exit_seq.get(symbol)
        if last_exit is not None and state.seq - last_exit < COOLDOWN_BARS:
            return None
        if self._entry_score(closes) is None:
            return None
        spend = state.equity * SIZE_FRAC_NUM // SIZE_FRAC_DEN
        spend = min(spend, state.weight_room(symbol))
        spend = min(spend, remaining)
        if spend < MIN_NOTIONAL:
            return None
        impact = state.impact_bps(symbol, spend)
        if impact is not None and impact > MAX_IMPACT_BPS:
            return None
        return {"side": "buy", "symbol": symbol,
                "notional_quote_units": spend,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def on_hello(self, state):
        self.equity_peak = state.equity


def main():
    bot = Bot()

    def on_batch(state, batch):
        # Mark a symbol's entry the first batch it shows up held.
        for symbol in state.positions:
            if symbol not in bot.was_held and symbol not in bot.entry_seq:
                bot.entry_seq[symbol] = state.seq
                bot.peak_value[symbol] = state.value(
                    symbol, state.positions[symbol].qty)
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=bot.on_hello)


if __name__ == "__main__":
    main()
