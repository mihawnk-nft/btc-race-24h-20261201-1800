"""btc-race-24h-20261201-1800: a slow trend-following cbBTC bot (long only, 1-minute bars).

Strategy, written from scratch for this competition (tested locally on the dev
window; see README for the numbers and the variants that were rejected):

  1-minute cbBTC bars are mostly noise: a full-size round trip costs about
  26 bps in fee + slippage + price impact, while the typical 1-minute move is
  far smaller. Fast signals (EMA 8/21 cross, RSI/Bollinger mean reversion,
  Donchian-30/60 breakouts) all lose money on the dev window because they
  whipsaw: 70-110 trades, each paying the round-trip toll for a move that
  never comes. The only family that survives is *slow* trend following that
  trades a handful of times and rides multi-hour moves.

  Entry (long only, one position, full equity):
    - A slow EMA crossover: EMA(45) crosses above EMA(135) of the closes, or
    - A 240-bar Donchian breakout: the close exceeds the highest close of the
      previous 240 bars (4 hours),
    and in both cases the slow EMA must be rising over the last 30 bars
    (the trend filter: it keeps the bot out of dead-cat bounces in a
    falling market, which is where the unfiltered breakout loses most).
    A signal stays valid only on its own bar, except after a refusal: if a
    buy the bot sent comes back rejected (price past the slippage cap at the
    next open, or no bar there), the entry is retried for 10 bars while the
    trend still holds, instead of being lost. After an exit the bot waits 5
    bars before re-entering, to avoid flip-flopping on one noisy bar.

  Exit (whole position):
    - The slow EMA crosses back down (EMA(45) below EMA(135)), or
    - A trailing stop: the position falls 120 bps below the best
      value/cost ratio it reached since entry.

  Sizing: one position at most, so each buy spends all the cash on hand
  (up to the 100% weight cap); each sell empties the position. Every order
  caps slippage at 100 bps past the close it was decided on.

  Determinism: only float64 arithmetic on the closes, no clock, no
  environment, no files, no network, no randomness. The same bars always
  give the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

FAST_SPAN = 45
SLOW_SPAN = 135
TREND_LOOKBACK = 30        # slow EMA must be higher than this many bars ago
DONCHIAN_BARS = 240        # breakout lookback in bars (4 hours)
TRAIL_BPS = 120            # trailing stop, in bps below the peak value/cost ratio
COOLDOWN_BARS = 5          # bars to wait after an exit before a new entry
RETRY_WINDOW = 10          # bars a refused buy stays retryable (trend still holding)
MAX_SLIPPAGE_BPS = 100     # 1% past the close the order was decided on


class Ema:
    """One exponential moving average over closes.

    Seeded as the mean of its first `span` closes, then moves 2 / (span + 1)
    of the way to each new close, exactly like the textbook definition.
    """

    def __init__(self, span):
        self.span = span
        self.alpha = 2.0 / (span + 1)
        self.warm = []
        self.value = None
        self.history = []

    def push(self, close):
        if self.value is None:
            self.warm.append(close)
            if len(self.warm) == self.span:
                self.value = sum(self.warm) / self.span
        else:
            self.value += self.alpha * (close - self.value)
        self.history.append(self.value)

    def rising_over(self, bars):
        """True once the EMA is set and higher than it was `bars` closes ago."""
        if self.value is None or len(self.history) <= bars:
            return False
        older = self.history[-1 - bars]
        return older is not None and self.value > older


class Series:
    """Per-symbol indicator state for one asset."""

    def __init__(self):
        self.fast = Ema(FAST_SPAN)
        self.slow = Ema(SLOW_SPAN)
        self.closes = []          # closes, oldest first, for the Donchian high
        self.prev_gap = None      # fast - slow after the previous bar
        self.gap_now = None       # fast - slow after this bar
        self.last_cross_up = -10 ** 9   # seq of the latest fast-over-slow cross
        self.last_breakout = -10 ** 9   # seq of the latest 240-bar breakout
        self.retry_until = -10 ** 9     # seq until which a refused buy may retry
        self.pending_buy_id = None      # client_id of the buy awaiting its fill
        self.peak_ratio = 1.0     # best value/cost since entry
        self.last_exit_seq = -10 ** 9

    def push(self, bar, seq):
        close = float(bar["c"])
        self.fast.push(close)
        self.slow.push(close)
        if self.fast.value is not None and self.slow.value is not None:
            gap = self.fast.value - self.slow.value
            self.prev_gap = self.gap_now
            self.gap_now = gap
            if self.prev_gap is not None and gap > 0.0 and self.prev_gap <= 0.0:
                self.last_cross_up = seq
        if len(self.closes) >= DONCHIAN_BARS and close > max(self.closes[-DONCHIAN_BARS:]):
            self.last_breakout = seq
        self.closes.append(close)


SERIES = {}


def on_batch(state, batch):
    if state.warming_up:
        # Warm-up bars seed the indicators; orders on them would be rejected.
        for bar in batch["bars"]:
            SERIES.setdefault(bar["symbol"], Series()).push(bar, state.seq)
        return []

    fresh = set()
    for bar in batch["bars"]:
        fresh.add(bar["symbol"])
        SERIES.setdefault(bar["symbol"], Series()).push(bar, state.seq)

    if SYMBOL not in fresh:
        return []  # no bar for our symbol this minute: decide on nothing new

    series = SERIES[SYMBOL]

    # A buy refused on the previous batch stays retryable for RETRY_WINDOW
    # bars; a fill means the retry is spent.
    if series.pending_buy_id is not None:
        for fill in batch.get("fills", []):
            if fill.get("client_id") == series.pending_buy_id:
                if fill.get("status") == "rejected":
                    series.retry_until = state.seq + RETRY_WINDOW
                series.pending_buy_id = None
                break
    held = state.positions.get(SYMBOL)
    orders = []

    if held is not None:
        value = state.value(SYMBOL, held.qty)
        ratio = value / held.cost if held.cost > 0 else 1.0
        if ratio > series.peak_ratio:
            series.peak_ratio = ratio
        cross_down = (
            series.prev_gap is not None
            and series.gap_now is not None
            and series.prev_gap >= 0.0
            and series.gap_now < 0.0
        )
        trailing = series.peak_ratio > 1.0 and ratio <= series.peak_ratio - TRAIL_BPS / 10000.0
        if cross_down or trailing:
            series.last_exit_seq = state.seq
            series.peak_ratio = 1.0
            orders.append(
                {
                    "side": "sell",
                    "symbol": SYMBOL,
                    "qty": held.qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
        return orders

    # Flat: look for an entry: a fresh signal on this bar, or a refused buy
    # still inside its retry window.
    if state.seq - series.last_exit_seq < COOLDOWN_BARS:
        return []
    fresh_signal = (
        state.seq == series.last_cross_up or state.seq == series.last_breakout
    )
    retrying = state.seq <= series.retry_until
    if not (fresh_signal or retrying):
        return []
    if not series.slow.rising_over(TREND_LOOKBACK):
        return []
    if series.fast.value is None or series.slow.value is None:
        return []
    if series.fast.value <= series.slow.value:
        return []

    notional = state.cash
    room = state.weight_room(SYMBOL)
    if room < notional:
        notional = room
    if notional < int(state.hello["fees"]["min_notional_quote_units"]):
        return []
    series.peak_ratio = 1.0
    series.retry_until = -10 ** 9
    # An explicit client_id, so the next batch's fills can be matched back
    # to this buy (the shim accepts a caller-supplied id).
    buy_id = "buy%d" % state.seq
    series.pending_buy_id = buy_id
    orders.append(
        {
            "side": "buy",
            "symbol": SYMBOL,
            "client_id": buy_id,
            "notional_quote_units": notional,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }
    )
    return orders


makefun_bars.run(on_batch)
