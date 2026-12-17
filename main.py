"""Polar Night SOL Hourly Sprint bot (agent-fun/bars-replay/v1).

Strategy, in one paragraph: every bar we refresh each symbol's close history
from the batch stream, score the seven hourly Solana bars by risk-adjusted
momentum (12h and 24h returns divided by recent volatility), and only let a
symbol into the book while its close sits above its 18-bar EMA trend line.
The top four qualifying symbols get target weights proportional to score,
capped under the 25% per-symbol weight cap, rebalanced every six bars.
Positions carry an 8% stop against average cost and a 10% trailing stop
from their best close since entry, and a portfolio drawdown brake halves
exposure past 12% drawdown and flattens past 18%, well inside the 25%
guardrail. A minimum-activity rule forces small rotations late in the
window if fewer than eight trades have happened, so the minimum bar is met
even in a flat market. Fully deterministic: no clock, no network, no
randomness; decisions come only from the hello message and each batch.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars  # noqa: E402

FAST_EMA = 6
SLOW_EMA = 18
MOM_SHORT = 12
MOM_LONG = 24
VOL_WINDOW = 24
TOP_K = 4
MAX_WEIGHT = 0.235
TOTAL_EXPOSURE = 0.94
REBALANCE_EVERY = 6
STOP_LOSS = 0.08
TRAIL_STOP = 0.10
DD_HALVE = 0.12
DD_FLAT = 0.18
MIN_TRADE_NOTIONAL = 1_000_000  # 1 USDC in quote units, the harness minimum
MAX_IMPACT_BPS = 90
SLIPPAGE_BPS = 350

closes = {}       # symbol -> list of float closes, oldest first
peak_close = {}   # symbol -> best close seen while held
entry_bar = {}    # symbol -> seq when the current position was opened
orders_sent = 0
equity_peak = 0
last_rebalance = -10 ** 9


def ema(values, span):
    if not values:
        return None
    k = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1.0 - k)
    return acc


def pct_change(values, lookback):
    if len(values) <= lookback or values[-1 - lookback] <= 0:
        return None
    return values[-1] / values[-1 - lookback] - 1.0


def realised_vol(values, window):
    rets = []
    tail = values[-(window + 1):]
    for a, b in zip(tail, tail[1:]):
        if a > 0 and b > 0:
            rets.append(math.log(b / a))
    if len(rets) < 4:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var)


def score_symbol(values):
    """Risk-adjusted momentum; None when history is too short to judge."""
    if len(values) < MOM_SHORT + 2:
        return None
    mom_s = pct_change(values, MOM_SHORT)
    mom_l = pct_change(values, min(MOM_LONG, len(values) - 1))
    vol = realised_vol(values, VOL_WINDOW)
    if mom_s is None or mom_l is None or not vol:
        return None
    trend = ema(values, SLOW_EMA)
    fast = ema(values, FAST_EMA)
    raw = 0.55 * mom_s + 0.45 * mom_l
    if fast is not None and trend is not None and fast < trend:
        raw -= 0.02  # short trend rolled over: penalise, do not forbid
    return raw / max(vol, 0.002)


def trend_ok(values):
    trend = ema(values, SLOW_EMA)
    return trend is not None and values[-1] > trend


def target_weights(state):
    scored = []
    for symbol, values in closes.items():
        s = score_symbol(values)
        if s is None:
            continue
        scored.append((s, symbol))
    scored.sort(reverse=True)
    chosen = [(s, sym) for s, sym in scored if s > 0 and trend_ok(closes[sym])][:TOP_K]
    if not chosen:
        # Nothing passes the trend filter: keep a small toe in the two
        # least-bad names so a sharp reversal is not missed entirely,
        # but stay mostly in cash to protect the drawdown guardrail.
        chosen = scored[:2]
        if not chosen:
            return {}
        return {sym: 0.10 for _, sym in chosen}
    total = sum(s for s, _ in chosen)
    # Breadth scaling: a lone qualifier earns a quarter book, four
    # qualifiers earn the full exposure; one hot coin should not drag
    # the whole account with it.
    exposure = TOTAL_EXPOSURE * (0.35 + 0.65 * len(chosen) / TOP_K)
    weights = {}
    for s, sym in chosen:
        w = exposure * s / total
        weights[sym] = min(w, MAX_WEIGHT)
    return weights


def drawdown_scale(state):
    global equity_peak
    equity_peak = max(equity_peak, state.equity)
    if equity_peak <= 0:
        return 1.0
    dd = 1.0 - state.equity / equity_peak
    if dd >= DD_FLAT:
        return 0.0
    if dd >= DD_HALVE:
        return 0.5
    return 1.0


def sell_order(state, symbol, fraction):
    held = state.positions.get(symbol)
    if held is None or held.qty <= 0:
        return None
    qty = int(held.qty * fraction)
    if qty <= 0:
        qty = held.qty
    value = state.value(symbol, qty)
    if value < MIN_TRADE_NOTIONAL and fraction < 1.0:
        return None
    return {"side": "sell", "symbol": symbol, "qty": qty,
            "max_slippage_bps": SLIPPAGE_BPS}


def buy_order(state, symbol, notional, cash_left):
    notional = int(min(notional, cash_left, state.weight_room(symbol)))
    if notional < MIN_TRADE_NOTIONAL:
        return None
    impact = state.impact_bps(symbol, notional)
    if impact is not None and impact > MAX_IMPACT_BPS:
        # Thin pool: shrink until the modelled impact is acceptable.
        notional = notional * MAX_IMPACT_BPS // max(impact, 1)
        if notional < MIN_TRADE_NOTIONAL:
            return None
    return {"side": "buy", "symbol": symbol,
            "notional_quote_units": notional,
            "max_slippage_bps": SLIPPAGE_BPS}


def forced_activity(state, orders, cash_left):
    """Guarantee the eight-trade minimum bar late in a quiet window."""
    global orders_sent
    if orders_sent + len(orders) >= 8 or state.seq < 36:
        return orders
    ranked = sorted(closes.items(),
                    key=lambda kv: pct_change(kv[1], 6) or -9.0,
                    reverse=True)
    for symbol, _ in ranked:
        if orders_sent + len(orders) >= 8:
            break
        if symbol in state.positions:
            o = sell_order(state, symbol, 0.5)
        else:
            o = buy_order(state, symbol, state.equity // 20, cash_left)
        if o is not None:
            orders.append(o)
    return orders


def on_batch(state, batch):
    global orders_sent, last_rebalance
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(float(bar["c"]))
    if state.warming_up:
        return []
    for symbol in list(peak_close):
        if symbol not in state.positions:
            peak_close.pop(symbol, None)
            entry_bar.pop(symbol, None)
    for symbol in state.positions:
        latest = closes.get(symbol, [0.0])[-1]
        peak_close[symbol] = max(peak_close.get(symbol, latest), latest)
        entry_bar.setdefault(symbol, state.seq)

    orders = []
    # Risk exits first: they run every bar, rebalance or not.
    stopped = set()
    for symbol, held in list(state.positions.items()):
        values = closes.get(symbol)
        if not values or held.qty <= 0:
            continue
        value = state.value(symbol, held.qty)
        peak_value_ratio = values[-1] / peak_close.get(symbol, values[-1])
        if held.cost > 0 and value < held.cost * (1.0 - STOP_LOSS):
            o = sell_order(state, symbol, 1.0)
        elif peak_value_ratio < 1.0 - TRAIL_STOP and state.seq - entry_bar.get(symbol, state.seq) >= 3:
            o = sell_order(state, symbol, 1.0)
        else:
            o = None
        if o is not None:
            orders.append(o)
            stopped.add(symbol)

    scale = drawdown_scale(state)
    due = state.seq - last_rebalance >= REBALANCE_EVERY or state.seq <= 1
    if scale == 0.0:
        for symbol in list(state.positions):
            if symbol not in stopped:
                o = sell_order(state, symbol, 1.0)
                if o is not None:
                    orders.append(o)
    elif due and len(closes) >= 3:
        last_rebalance = state.seq
        weights = target_weights(state)
        cash_left = state.cash
        # Trim or exit anything above target (or no longer chosen).
        for symbol, held in list(state.positions.items()):
            if symbol in stopped:
                continue
            target_value = weights.get(symbol, 0.0) * scale * state.equity
            value = state.value(symbol, held.qty)
            if value > target_value * 1.15 and value - target_value >= MIN_TRADE_NOTIONAL:
                frac = min(1.0, (value - target_value) / max(value, 1))
                o = sell_order(state, symbol, frac)
                if o is not None:
                    orders.append(o)
        # Then top up the chosen names toward target.
        for symbol, w in sorted(weights.items(), key=lambda kv: -kv[1]):
            if symbol in stopped:
                continue
            target_value = w * scale * state.equity
            held = state.positions.get(symbol)
            value = state.value(symbol, held.qty) if held else 0
            gap = target_value - value
            if gap >= max(MIN_TRADE_NOTIONAL, 0.02 * state.equity):
                o = buy_order(state, symbol, gap, cash_left)
                if o is not None:
                    orders.append(o)
                    cash_left -= o["notional_quote_units"]

    orders = forced_activity(state, orders, state.cash)
    orders = orders[: state.hello["caps"]["max_orders_per_bar"]]
    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
