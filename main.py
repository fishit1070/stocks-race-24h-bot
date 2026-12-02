"""Breakout Rider -- 60-bar breakout core + dip-scalp sleeve.

Stocks Race 24h (stocks-race-24h-20261202-0400), protocol agent-fun/bars-replay/v1.
Long-only paper trading on NVDAX / QQQX / SPYX / TSLAX from $1,000.

Two sleeves per symbol, one mode for dev and race (no window detection, no clock):

* CORE: enter on a 5-bar rise of >= +10 bps confirmed by a 60-bar breakout
  (close above the max close of the prior 60 bars), sized to 50% of equity;
  exit on a 100 bps trailing stop from the peak close since entry. A core
  entry on a symbol holding a scalp position tops that position up to the
  same 50% target instead of opening a second position.
* SCALP: only when flat, buy a fixed $20 on a 5-bar dip of >= -15 bps;
  exit whole on +60 bps take-profit, -60 bps stop-loss, or 30 bars held.
  A scalp exit blocks further scalp entries for 5 bars (core never blocked).

A global 18% drawdown latch sells everything and stops trading for the run.

All comparisons are integer arithmetic (cross-multiplied, never floats).
Deterministic: a pure function of bars + account state. Stdlib only.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOLS = ["NVDAX", "QQQX", "SPYX", "TSLAX"]

# --- core sleeve ---
CORE_LOOKBACK = 5
CORE_ENTRY_BPS = 10
BREAKOUT_LOOKBACK = 60
CORE_TRAIL_BPS = 100
CORE_WEIGHT_BPS = 5000
CORE_MIN_NOTIONAL = 25_000_000
CORE_MAX_SLIPPAGE_BPS = 500

# --- scalp sleeve ---
SCALP_LOOKBACK = 5
SCALP_DIP_BPS = 15
SCALP_SIZE = 20_000_000
SCALP_TP_BPS = 60
SCALP_STOP_BPS = 60
SCALP_MAX_HOLD = 30
SCALP_COOLDOWN = 5
SCALP_MAX_SLIPPAGE_BPS = 500

# --- global ---
SELL_MAX_SLIPPAGE_BPS = 10000
LATCH_DD_PERCENT = 18
MIN_NOTIONAL = 1_000_000

BPS = 10_000


def _up_at_least(now, ago, bps):
    """True when now sits at least bps above ago (integer cross-multiplication)."""
    return (now - ago) * BPS >= ago * bps


def _down_at_least(now, ago, bps):
    """True when now sits at least bps below ago (integer cross-multiplication)."""
    return (ago - now) * BPS >= ago * bps


def _ret_bps(now, ago):
    """Return of now vs ago in whole bps (floored); only used to rank entries."""
    return (now - ago) * BPS // ago


class _SymState:
    """Per-symbol bookkeeping: close history plus open-position metadata."""

    __slots__ = (
        "closes", "last_t", "kind", "peak", "entry_close", "entry_seq",
        "cooldown_seq", "pending", "topup_prev_qty", "topup_entry_close",
        "topup_entry_seq",
    )

    def __init__(self):
        self.closes = []            # closes folded so far, latest last
        self.last_t = None          # t of the last bar folded in
        self.kind = None            # None | "core" | "scalp"
        self.peak = None            # core trailing-stop peak close since entry
        self.entry_close = None     # scalp entry close
        self.entry_seq = None       # scalp entry batch seq
        self.cooldown_seq = 0       # scalp entries allowed at seq >= this
        self.pending = False        # entry order decided last batch, fill unconfirmed
        self.topup_prev_qty = None  # qty before a core top-up (None unless topping up)
        self.topup_entry_close = None  # scalp entry close saved across a top-up
        self.topup_entry_seq = None    # scalp entry seq saved across a top-up

    def clear_position(self):
        """Forget open-position metadata (cooldown survives: it is per symbol)."""
        self.kind = None
        self.peak = None
        self.entry_close = None
        self.entry_seq = None
        self.pending = False
        self.topup_prev_qty = None
        self.topup_entry_close = None
        self.topup_entry_seq = None


class BreakoutRider:
    """The bot. One decision per batch; orders decided on bar k fill at bar k+1."""

    def __init__(self):
        self.syms = {s: _SymState() for s in SYMBOLS}
        self.last_batch_t = None
        self.peak_equity = None
        self.latched = False

    # -- helpers ---------------------------------------------------------

    def _sell_all(self, state, symbol):
        holding = state.positions.get(symbol)
        if holding is None or holding.qty <= 0:
            return None
        return {"side": "sell", "symbol": symbol, "qty": holding.qty,
                "max_slippage_bps": SELL_MAX_SLIPPAGE_BPS}

    def _reconcile(self, state):
        """Sync local metadata with the authoritative account.

        A buy decided last batch fills at this batch's open, so a position
        that is present now confirms it; a position that is absent means the
        buy was rejected. A confirmed position that vanishes means our sell
        filled (or the run flattened it). A core top-up is confirmed only
        when the quantity actually grew; otherwise the scalp metadata saved
        across the top-up is restored.
        """
        for symbol, st in self.syms.items():
            holding = state.positions.get(symbol)
            if st.kind is None:
                if holding is not None:
                    # A position we hold but carry no metadata for: adopt it
                    # as a core position so the trailing stop still guards it.
                    st.kind = "core"
                    close = state.close(symbol)
                    st.peak = close
                continue
            if holding is None:
                # Position gone: rejected entry, filled exit, or flattening.
                st.clear_position()
                continue
            if st.topup_prev_qty is not None:
                if holding.qty > st.topup_prev_qty:
                    st.kind = "core"
                else:
                    # Top-up buy rejected: still the old scalp position.
                    st.kind = "scalp"
                    st.entry_close = st.topup_entry_close
                    st.entry_seq = st.topup_entry_seq
                st.pending = False
                st.topup_prev_qty = None
                st.topup_entry_close = None
                st.topup_entry_seq = None
            elif st.pending:
                st.pending = False

    # -- main callback ---------------------------------------------------

    def on_batch(self, state, batch):
        # Track peak equity on every batch, warm-up included.
        if self.peak_equity is None or state.equity > self.peak_equity:
            self.peak_equity = state.equity

        # Warm-up batches are never traded on and never enter history.
        if state.warming_up:
            return []

        # Skip a duplicate batch wholesale: its bars are already folded in,
        # and re-deciding on identical closes would duplicate orders.
        batch_t = int(batch["t"])
        if batch_t == self.last_batch_t:
            return []
        self.last_batch_t = batch_t

        # Fold this batch's bars into history (latest close per symbol).
        # A bar may not carry its own t; the batch t is the fallback, so a
        # missing per-bar t can never crash the run with a KeyError.
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            st = self.syms.get(symbol)
            if st is None:
                continue
            t = int(bar.get("t", batch_t))
            if t == st.last_t:
                continue
            st.closes.append(int(bar["c"]))
            st.last_t = t

        self._reconcile(state)

        # Global 18% drawdown latch: sell everything, stop trading.
        if not self.latched and self.peak_equity:
            if (self.peak_equity - state.equity) * 100 >= self.peak_equity * LATCH_DD_PERCENT:
                self.latched = True
        if self.latched:
            sells = [o for o in (self._sell_all(state, s) for s in SYMBOLS) if o is not None]
            return sells

        orders = []
        sold = set()

        # --- exits first (a sell never funds a buy of the same reply) ---
        for symbol in SYMBOLS:
            st = self.syms[symbol]
            if st.kind is None:
                continue
            holding = state.positions.get(symbol)
            if holding is None:
                continue
            close = state.close(symbol)
            if close is None:
                continue
            if st.kind == "core":
                st.peak = close if st.peak is None else max(st.peak, close)
                if (st.peak - close) * BPS >= st.peak * CORE_TRAIL_BPS:
                    orders.append(self._sell_all(state, symbol))
                    sold.add(symbol)
                    st.clear_position()
            else:  # scalp
                take_profit = _up_at_least(close, st.entry_close, SCALP_TP_BPS)
                stop_loss = _down_at_least(close, st.entry_close, SCALP_STOP_BPS)
                too_long = state.seq - st.entry_seq >= SCALP_MAX_HOLD
                if take_profit or stop_loss or too_long:
                    orders.append(self._sell_all(state, symbol))
                    sold.add(symbol)
                    st.cooldown_seq = state.seq + SCALP_COOLDOWN
                    st.clear_position()
        orders = [o for o in orders if o is not None]

        # --- core entries, strongest 5-bar return first ---
        cash_left = state.cash
        candidates = []
        for symbol in SYMBOLS:
            st = self.syms[symbol]
            if st.kind == "core" or symbol in sold:
                continue
            close = state.close(symbol)
            if close is None:
                continue
            if len(st.closes) < BREAKOUT_LOOKBACK + 1:
                continue  # need 60 prior closes for the breakout (and 5 for r5)
            ago5 = st.closes[-CORE_LOOKBACK - 1]
            if not _up_at_least(close, ago5, CORE_ENTRY_BPS):
                continue
            if close <= max(st.closes[-BREAKOUT_LOOKBACK - 1:-1]):
                continue
            candidates.append((_ret_bps(close, ago5), symbol))
        candidates.sort(key=lambda item: item[0], reverse=True)

        bought = set()
        for _ret, symbol in candidates:
            st = self.syms[symbol]
            close = state.close(symbol)
            holding = state.positions.get(symbol)
            held_value = state.value(symbol, holding.qty) if holding is not None else 0
            target = CORE_WEIGHT_BPS * state.equity // BPS
            room = state.weight_room(symbol)
            notional = min(target - held_value, cash_left, room)
            if notional < CORE_MIN_NOTIONAL:
                continue
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": notional,
                           "max_slippage_bps": CORE_MAX_SLIPPAGE_BPS})
            cash_left -= notional
            bought.add(symbol)
            if st.kind == "scalp":
                # Top-up: remember the scalp entry in case the buy is rejected.
                st.topup_prev_qty = holding.qty
                st.topup_entry_close = st.entry_close
                st.topup_entry_seq = st.entry_seq
            st.kind = "core"
            st.peak = close
            st.entry_close = None
            st.entry_seq = None
            st.pending = True

        # --- scalp entries: flat symbols only, after core ---
        for symbol in SYMBOLS:
            if symbol in bought or symbol in sold:
                continue
            if symbol in state.positions:
                continue
            st = self.syms[symbol]
            close = state.close(symbol)
            if close is None:
                continue
            if len(st.closes) < SCALP_LOOKBACK + 1:
                continue
            ago5 = st.closes[-SCALP_LOOKBACK - 1]
            if not _down_at_least(close, ago5, SCALP_DIP_BPS):
                continue
            if state.seq < st.cooldown_seq:
                continue
            notional = min(SCALP_SIZE, cash_left, state.weight_room(symbol))
            if notional < MIN_NOTIONAL:
                continue
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": notional,
                           "max_slippage_bps": SCALP_MAX_SLIPPAGE_BPS})
            cash_left -= notional
            st.kind = "scalp"
            st.entry_close = close
            st.entry_seq = state.seq
            st.peak = None
            st.pending = True

        return orders


def main():
    makefun_bars.run(BreakoutRider().on_batch)


if __name__ == "__main__":
    main()
