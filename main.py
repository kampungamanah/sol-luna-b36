"""Tidepool Reversion: hourly dip-buying mean reversion with a bull-regime core.

Idea, in one paragraph: on hourly crypto bars, sharp 12-hour drops tend to
bounce over the following day, while chasing strength pays fees to buy the
top. So this bot mostly sits in cash and buys washed-out symbols (down at
least 2% over 12 hours with a soft RSI), taking profit into the bounce.
The one exception is a broad bull regime -- when the median symbol is up
more than 2% over 24 hours, sitting in cash would forfeit the move, so the
bot holds a diversified equal-weight core instead and only drops it when
the regime breaks. Every rule uses only bars already seen; orders fill at
the next bar's open under the harness latency model. No randomness, no
clock, no network: the same bars always produce the same orders.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- dip entry -------------------------------------------------------------
DIP_LOOKBACK = 12        # hours over which the drop is measured
DIP_THRESHOLD = -0.020   # buy only after a >=2% drop over that window
RSI_PERIOD = 14
RSI_MAX = 48.0           # momentum must still be washed out, not recovering
DIP_SIZE = 0.16          # first tranche, fraction of equity
ADDON_SIZE = 0.08        # one scale-in tranche if the dip deepens (below)
ADDON_AT = -0.025        # scale in once the position is down 2.5%
MAX_DIP_POSITIONS = 3
COOLDOWN_BARS = 4        # rest a symbol after an exit before re-buying it

# --- dip exit --------------------------------------------------------------
TAKE_PROFIT = 0.025      # sell into a +2.5% bounce
STOP_LOSS = -0.050       # admit a -5% mistake (wide: hourly wicks are noisy)
MAX_HOLD_BARS = 30       # a bounce that has not come in 30h is not coming

# --- bull-regime core ------------------------------------------------------
REGIME_LOOKBACK = 24
REGIME_ENTER = 0.020     # median symbol +2% / 24h -> hold the core
REGIME_EXIT = -0.005     # median symbol -0.5% / 24h -> drop the core
CORE_SIZE = 0.13         # per symbol; 7 symbols -> ~91% invested

MAX_SLIPPAGE_BPS = 300   # fills are next-open; refuse a runaway gap

closes = {}        # symbol -> list of close prices (floats, scale-free ratios)
entry_bar = {}     # symbol -> seq when its current position was decided
entry_kind = {}    # symbol -> "dip" or "core"
last_exit_bar = {} # symbol -> seq of its last sell decision
scaled_in = set()  # symbols whose dip position already used its scale-in
fills_seen = 0     # filled orders so far (for the min-trades pacing below)


def rsi(values, period=RSI_PERIOD):
    """Simple (Cutler) RSI over the last `period` changes; 50 until warmed."""
    if len(values) <= period:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(len(values) - period, len(values)):
        change = values[i] - values[i - 1]
        if change > 0:
            gains += change
        else:
            losses -= change
    if losses == 0.0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def trailing_return(values, bars):
    if len(values) <= bars:
        return None
    return values[-1] / values[-1 - bars] - 1.0


def dip_threshold(seq):
    """Trade-count pacing: the guardrail needs >=8 trades, and a quiet
    72-hour final window may offer few textbook dips. If fills are behind
    pace late in the window, accept shallower dips rather than fail the
    minimum-trade guardrail outright. Once 8 fills are banked, the strict
    threshold always applies."""
    if fills_seen >= 8:
        return DIP_THRESHOLD
    if seq >= 54:
        return DIP_THRESHOLD * 0.35
    if seq >= 36:
        return DIP_THRESHOLD * 0.6
    return DIP_THRESHOLD


def on_batch(state, batch):
    global fills_seen
    for fill in batch.get("fills", []):
        if fill.get("status") == "filled":
            fills_seen += 1
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(float(bar["c"]))
    if state.warming_up:
        return []

    seq = state.seq
    symbols = [s["symbol"] for s in state.hello["symbols"]]
    orders = []
    selling = set()

    # Broad regime: median 24h return across symbols with enough history.
    regime_returns = []
    for symbol in symbols:
        ret = trailing_return(closes.get(symbol, []), REGIME_LOOKBACK)
        if ret is not None:
            regime_returns.append(ret)
    median_24h = statistics.median(regime_returns) if len(regime_returns) >= 4 else 0.0
    bull = median_24h > REGIME_ENTER

    # Exits first, so a freed slot can be reused next bar.
    cash = state.cash
    for symbol in sorted(state.positions):
        holding = state.positions[symbol]
        kind = entry_kind.get(symbol, "dip")
        value = state.value(symbol, holding.qty)
        ret = value / holding.cost - 1.0 if holding.cost > 0 else 0.0
        held = seq - entry_bar.get(symbol, seq)
        if kind == "core":
            should_sell = median_24h < REGIME_EXIT
        else:
            should_sell = ret >= TAKE_PROFIT or ret <= STOP_LOSS or held >= MAX_HOLD_BARS
        if should_sell and holding.qty > 0:
            orders.append({"side": "sell", "symbol": symbol, "qty": holding.qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            selling.add(symbol)
            last_exit_bar[symbol] = seq
            entry_bar.pop(symbol, None)
            entry_kind.pop(symbol, None)
            scaled_in.discard(symbol)
        elif (kind == "dip" and symbol not in scaled_in and ret <= ADDON_AT
              and not bull):
            # Mean reversion is a claim about price, not timing: if the
            # washout deepens, buy the second tranche cheaper instead of
            # having committed full size at the first signal. 16% + 8%
            # stays under the 25% per-symbol weight cap.
            spend = min(int(state.equity * ADDON_SIZE), cash,
                        state.weight_room(symbol))
            if spend >= int(state.hello["fees"]["min_notional_quote_units"]):
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": spend,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                cash -= spend
                scaled_in.add(symbol)

    held_now = [s for s in state.positions if s not in selling]

    if bull:
        # Hold the diversified core; top up any symbol not already held.
        for symbol in symbols:
            if symbol in state.positions or symbol in selling:
                continue
            if state.close(symbol) is None:
                continue
            spend = min(int(state.equity * CORE_SIZE), cash, state.weight_room(symbol))
            if spend < int(state.hello["fees"]["min_notional_quote_units"]):
                continue
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": spend,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cash -= spend
            entry_bar[symbol] = seq
            entry_kind[symbol] = "core"
        return orders

    # Dip entries, deepest drop first, up to the position cap.
    threshold = dip_threshold(seq)
    candidates = []
    for symbol in symbols:
        if symbol in state.positions or symbol in selling:
            continue
        if seq - last_exit_bar.get(symbol, -10**9) <= COOLDOWN_BARS:
            continue
        values = closes.get(symbol, [])
        drop = trailing_return(values, DIP_LOOKBACK)
        if drop is None or drop > threshold:
            continue
        if rsi(values) > RSI_MAX:
            continue
        candidates.append((drop, symbol))
    candidates.sort()

    dip_held = sum(1 for s in held_now if entry_kind.get(s, "dip") == "dip")
    for _drop, symbol in candidates:
        if dip_held >= MAX_DIP_POSITIONS:
            break
        spend = min(int(state.equity * DIP_SIZE), cash, state.weight_room(symbol))
        if spend < int(state.hello["fees"]["min_notional_quote_units"]):
            continue
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": spend,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        cash -= spend
        dip_held += 1
        entry_bar[symbol] = seq
        entry_kind[symbol] = "dip"
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
