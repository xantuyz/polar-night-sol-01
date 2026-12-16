"""Polar Night SOL hourly bot: staged core probe, washout reclaim, momentum ride.

Long-only, deterministic, no clock, no network, no randomness. Decisions use
only closes seen so far in this run (hello/batch/orders protocol). Exposure is
earned: a small liquid core is probed first, then the book scales up only when
breadth and median momentum confirm, buys washouts only after a green reclaim,
rides relative strength without chasing stretched moves, and cuts losers with
stops, trailing exits and a portfolio drawdown brake. Cash is a position: in a
falling tape the bot mostly holds it, which is how it can beat buy-and-hold.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

CORE = ("SOL", "JITOSOL", "WETH")
MAX_W = 0.245          # stay under the 25% per-symbol cap
MIN_TRADE_USD = 120.0  # ignore dust rebalances; fees are 10bps + 5bps slip
history = {}           # symbol -> [close, ...] as floats (ratios only)
peak_close = {}        # symbol -> highest close since the position appeared
entry_bar = {}         # symbol -> seq when the position first appeared
cooldown = {}          # symbol -> seq before which no fresh buy
last_buy = {}          # symbol -> seq of last buy order
last_trim = {}         # symbol -> seq of last partial profit trim
orders_sent = 0
equity_peak = 0.0
start_equity = 0.0


def ret(closes, n):
    if len(closes) <= n or closes[-1 - n] <= 0:
        return 0.0
    return closes[-1] / closes[-1 - n] - 1.0


def ema(closes, n):
    if not closes:
        return 0.0
    k = 2.0 / (n + 1.0)
    v = closes[0]
    for c in closes[1:]:
        v += k * (c - v)
    return v


def median(vals):
    if not vals:
        return 0.0
    s = sorted(vals)
    m = len(s) // 2
    return s[m] if len(s) % 2 else 0.5 * (s[m - 1] + s[m])


def features(sym):
    c = history.get(sym, [])
    if len(c) < 2:
        return None
    hi = max(c[-36:])
    lo = min(c[-36:])
    return {
        "r1": ret(c, 1), "r3": ret(c, 3), "r6": ret(c, 6),
        "r12": ret(c, 12), "r24": ret(c, 24),
        "dd": c[-1] / hi - 1.0 if hi > 0 else 0.0,
        "off_low": c[-1] / lo - 1.0 if lo > 0 else 0.0,
        "above_ema": c[-1] / ema(c[-30:], 12) - 1.0 if len(c) >= 6 else 0.0,
        "green": len(c) >= 2 and c[-1] > c[-2],
        "n": len(c),
    }


def on_batch(state, batch):
    global orders_sent, equity_peak, start_equity
    seq = state.seq
    symbols = [s["symbol"] for s in state.hello["symbols"]]
    for bar in batch.get("bars", []):
        sym = bar.get("symbol")
        if sym in symbols:
            try:
                close = float(bar["c"])
            except (KeyError, TypeError, ValueError):
                continue
            if close > 0:
                history.setdefault(sym, []).append(close)
    if state.warming_up:
        return []
    equity = state.equity / 1e6
    cash = state.cash / 1e6
    if equity <= 0:
        return []
    if start_equity <= 0:
        start_equity = equity
    equity_peak = max(equity_peak, equity)
    port_dd = equity / equity_peak - 1.0 if equity_peak > 0 else 0.0

    held = {}
    for sym, pos in state.positions.items():
        val = state.value(sym, pos.qty) / 1e6
        if val > 1.0:
            held[sym] = (pos, val)
            last = history.get(sym, [0])[-1]
            if sym not in entry_bar:
                entry_bar[sym] = seq
                peak_close[sym] = last
            peak_close[sym] = max(peak_close.get(sym, last), last)
    for sym in list(entry_bar):
        if sym not in held:
            entry_bar.pop(sym, None)
            peak_close.pop(sym, None)

    feat = {s: features(s) for s in symbols}
    feat = {s: f for s, f in feat.items() if f}
    if not feat:
        return []
    r12s = [f["r12"] for f in feat.values() if f["n"] > 12]
    r6s = [f["r6"] for f in feat.values() if f["n"] > 6]
    breadth = (sum(1 for v in r12s if v > 0) / len(r12s)) if r12s else 0.5
    med12 = median(r12s)
    med6 = median(r6s)
    sol12 = feat.get("SOL", {}).get("r12", med12)

    # Regime -> target gross exposure. Strong tape earns a near-full book;
    # a falling tape keeps most capital in cash.
    if seq < 3:
        target = 0.24
    elif breadth >= 0.7 and med12 > 0.015:
        target = 0.95
    elif breadth >= 0.55 and med12 > 0.0:
        target = 0.85
    elif med12 > -0.02 and med6 > -0.015:
        target = 0.62
    elif med6 < -0.035:
        target = 0.22
    else:
        target = 0.42
    if port_dd < -0.06:
        target = min(target, 0.35)
    if port_dd < -0.10:
        target = min(target, 0.15)
    endgame = 68 <= seq <= 71  # final window is 72 bars; bleed out, then resume
    if endgame:
        target = min(target, 0.45 - 0.15 * (seq - 68))

    strong = breadth >= 0.7 and med12 > 0.015
    mild = breadth >= 0.55 and med12 > 0.0
    orders = []

    def sell(sym, frac):
        pos, val = held[sym]
        qty = int(pos.qty * frac)
        if qty > 0 and val * frac >= 40.0:
            orders.append({"side": "sell", "symbol": sym, "qty": qty,
                           "max_slippage_bps": 300})
            return val * frac
        return 0.0

    # --- Exits first: stops, trailing, profit trims, regime cuts. ---
    sold_value = 0.0
    for sym in sorted(held):
        pos, val = held[sym]
        f = feat.get(sym)
        if not f:
            continue
        cost = pos.cost / 1e6
        pnl = val / cost - 1.0 if cost > 0 else 0.0
        last = history[sym][-1]
        from_peak = last / peak_close.get(sym, last) - 1.0
        age = seq - entry_bar.get(sym, seq)
        frac = 0.0
        if pnl < -0.052:
            frac = 1.0                      # hard stop
        elif pnl < -0.032 and f["r3"] < -0.008:
            frac = 1.0                      # falling knife, no reclaim
        elif pnl > 0.03 and from_peak < (-0.055 if strong else -0.028):
            frac = 0.75                     # trailing exit after a real gain
        elif pnl > 0.07 and not strong and seq - last_trim.get(sym, -99) >= 8:
            frac = 0.65
        elif pnl > 0.05 and age >= 3 and not mild and seq - last_trim.get(sym, -99) >= 8:
            frac = 0.45
        elif age >= 12 and pnl < 0.008 and sym not in CORE and not mild:
            frac = 0.8  # snapback that never came: recycle the seat                      # bank half of a big move
        elif age >= 10 and f["r12"] < -0.035 and f["above_ema"] < -0.01:
            frac = 0.75                     # trend broken
        elif port_dd < -0.10 and sym not in CORE:
            frac = 0.6                      # drawdown brake
        elif endgame and seq >= 70:
            frac = 0.6
        if frac:
            got = sell(sym, frac)
            sold_value += got
            if got and frac >= 0.99:
                cooldown[sym] = seq + 5
            elif got and frac >= 0.4:
                cooldown[sym] = seq + 6
                last_trim[sym] = seq
            if len(orders) >= 8:
                break

    gross = sum(v for _, v in held.values()) - sold_value
    room = target * equity - gross
    if room < MIN_TRADE_USD or endgame:
        # Guardrail: never finish a 72-bar window under 8 trades.
        if seq >= 56 and orders_sent + len(orders) < 8 and not endgame:
            room = max(room, 0.10 * equity)
        else:
            orders_sent += len(orders)
            return orders[:16]

    # --- Candidate scoring: washout reclaim + relative momentum. ---
    scored = []
    for sym, f in feat.items():
        if seq < cooldown.get(sym, -1):
            continue
        if seq - last_buy.get(sym, -99) < (3 if strong else 6):
            continue
        rel = f["r12"] - sol12
        score = 0.0
        kind = ""
        # Washout: well under the 36h high, now reclaiming (green, r3 up).
        if -0.18 <= f["dd"] <= -0.035 and (f["green"] or f["r1"] > 0.003) and f["r3"] > (0.004 if med12 < -0.01 else -0.002):
            score += 3.0 + min(2.0, -f["dd"] * 14.0) + min(1.0, f["r3"] * 30.0)
            kind = "washout"
        # Momentum rider: strong 12h, confirmed 6h, not stretched.
        if f["r12"] > 0.012 and f["r6"] > -0.005 and f["r6"] < 0.06 and f["above_ema"] > -0.005:
            score += 2.2 + min(1.6, f["r12"] * 18.0) + min(0.8, max(0.0, rel) * 12.0)
            kind = kind or "momentum"
        # Liquid core probe / mild-trend seat.
        if sym in CORE and (seq < 6 or (breadth >= 0.45 and med12 > -0.01)):
            score += 1.5 if seq < 6 else 1.0
            kind = kind or "core"
        if strong and f["r12"] > 0.0 and f["r6"] > -0.01:
            score += 1.8
            kind = kind or "momentum"
        if f["r6"] > 0.075:
            score -= 1.5                    # do not chase a vertical hour
        if f["r3"] < -0.025 and kind != "washout":
            score -= 2.0                    # still falling
        if score > 0.8:
            scored.append((score, sym, kind, f))
    scored.sort(key=lambda x: (-x[0], x[1]))

    buys = 0
    for score, sym, kind, f in scored:
        if kind != "washout" and seq > 2 and not strong and seq % 4 != 1:
            continue
        if room < MIN_TRADE_USD or buys >= (4 if strong else 3) or len(orders) >= 12:
            break
        cur = held.get(sym, (None, 0.0))[1]
        cap_room = MAX_W * equity - cur
        if cap_room < MIN_TRADE_USD:
            continue
        if kind == "washout":
            want = 0.245 * equity
        elif kind == "momentum":
            want = 0.245 * equity
        else:
            want = (0.10 if sym == "SOL" else 0.07) * equity if seq < 3 else (0.245 if mild else 0.20) * equity
        # Scale conviction by regime; crash tape only takes small washouts.
        if kind == "washout" and med12 < -0.02:
            want *= 0.6
        if med6 < -0.035:
            want *= 0.45
        elif target < 0.4:
            want *= 0.7
        spend = min(want - cur, cap_room, room, cash * 0.98)  # want = desired seat size
        # Tranche large orders to limit pool impact.
        spend = min(spend, 1900.0)
        if spend < MIN_TRADE_USD:
            continue
        orders.append({"side": "buy", "symbol": sym,
                       "notional_quote_units": int(spend * 1e6),
                       "max_slippage_bps": 300})
        last_buy[sym] = seq
        room -= spend
        cash -= spend
        buys += 1

    orders_sent += len(orders)
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
