"""Shared simulation engine. No network calls or private exchange operations."""
from __future__ import annotations
import csv
import math
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import fmean

@dataclass(frozen=True)
class Rules:
    capital: float = 1000.0
    fast: int = 10
    slow: int = 30
    ranges: int = 14
    multiple: float = 2.0
    fee: float = 0.008      # An illustrative 0.80% of fill value, each side
    slip: float = 0.0005    # 0.05% adverse price adjustment, each side
    risk: float = 0.005     # Target loss at the initial stop, including costs
    cap: float = 0.20       # Cash committed at entry including fee
    dd_limit: float = 0.05
    cooldown: int = 3

    def __post_init__(self):
        if not (1 <= self.fast < self.slow <= 500 and 1 <= self.ranges <= 500
                and 0 < self.multiple <= 20 and 0 < self.cap <= 1
                and 0 < self.risk <= 0.1 and 0 < self.dd_limit <= 1
                and 0 <= self.cooldown <= 1000 and 0 <= self.fee <= 0.1
                and 0 <= self.slip <= 0.1 and 0 < self.capital <= 1e9):
            raise ValueError("Check the strategy parameters and costs.")

    @property
    def warm(self):
        return max(self.slow, self.ranges) + 1

@dataclass(frozen=True)
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float

def utc(t: int):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M")

def valid_price(x):
    return math.isfinite(x) and 0.000001 <= x <= 1e10

def validate(bars: list[Bar], step: int, minimum=1):
    if len(bars) < minimum:
        raise ValueError(f"Need at least {minimum} complete candles.")
    previous = None
    for i, b in enumerate(bars, 1):
        if (not all(valid_price(x) for x in (b.o, b.h, b.l, b.c)) or
                not (b.l <= min(b.o, b.c) <= max(b.o, b.c) <= b.h) or
                not 0 < b.t < 10**10 or b.t % step or
                (previous is not None and b.t != previous + step)):
            raise ValueError(f"Invalid, duplicate, unsorted or missing candle at data row {i}.")
        previous = b.t

def load_csv(path: Path, step: int) -> list[Bar]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f)
        if next(rows, []) != ["time","open","high","low","close"]:
            raise ValueError("Expected time,open,high,low,close with Unix seconds in UTC.")
        bars = [Bar(int(t), float(o), float(h), float(l), float(c)) for t,o,h,l,c in rows]
    validate(bars, step)
    return bars

@dataclass(frozen=True)
class Signal:
    fast: float
    slow: float
    span: float
    up: bool
    down: bool

def signal(bars: list[Bar], rules: Rules) -> Signal:
    """Only pass completed candles. Current and previous simple moving averages."""
    if len(bars) < rules.warm:
        raise ValueError("Not enough completed bars for both moving averages.")
    closes = [b.c for b in bars[-rules.warm:]]
    a = fmean(closes[-rules.fast:])
    b = fmean(closes[-rules.slow:])
    old_a = fmean(closes[-rules.fast-1:-1])
    old_b = fmean(closes[-rules.slow-1:-1])
    # Simple mean of 14 true ranges, not Wilder's recursive smoothing.
    span = fmean(max(x.h, y.c) - min(x.l, y.c)
                 for x, y in zip(bars[-rules.ranges:], bars[-rules.ranges-1:-1]))
    return Signal(a, b, span, old_a <= old_b and a > b, old_a >= old_b and a < b)

@dataclass
class Position:
    opened: int
    qty: float
    entry: float
    paid: float
    initial: float
    stop: float
    risk_usd: float
    entry_fee: float

@dataclass
class Wallet:
    cash: float
    peak: float
    pos: Position | None = None
    fees: float = 0.0
    slip_cost: float = 0.0
    max_dd: float = 0.0
    halted: bool = False
    eligible: int = 0

    @classmethod
    def fresh(cls, rules):
        return cls(rules.capital, rules.capital)

    @classmethod
    def restore(cls, data):
        fields = dict(data)
        if fields["pos"] is not None:
            fields["pos"] = Position(**fields["pos"])
        return cls(**fields)

    def value(self, bid, r):
        """Hypothetical cash if sold at this reference price, net of exit costs."""
        return self.cash + (self.pos.qty * proceeds(bid, r) if self.pos else 0)

    def mark(self, bid, r):
        value = self.value(bid, r)
        self.peak = max(self.peak, value)
        dd = 1 - value / self.peak
        self.max_dd = max(self.max_dd, dd)
        if dd >= r.dd_limit:
            self.halted = True
        return value, dd

    def buy(self, t, bucket, ask, sig, r):
        if self.pos or self.halted or bucket < self.eligible or not sig.up or sig.span <= 0:
            return None
        price = ask * (1 + r.slip)
        stop = price - r.multiple * sig.span
        if stop <= 0 or not valid_price(ask):
            return None
        unit = price * (1 + r.fee)
        unit_risk = unit - proceeds(stop, r)
        qty = math.floor(1e8 * min(self.cash * r.cap / unit, self.cash * r.risk / unit_risk)) / 1e8
        if qty <= 0:
            return None
        paid = qty * unit
        fee = price * qty * r.fee
        self.cash -= paid
        self.fees += fee
        self.slip_cost += (price - ask) * qty
        p = Position(t, qty, price, paid, stop, stop, qty * unit_risk, fee)
        self.pos = p
        return event(p, t, "BUY", "Cross up", price, fee, None, self.cash)

    def sell(self, t, bucket, step, bid, reason, r):
        p = self.pos
        if not p or not valid_price(bid):
            raise ValueError("No position or invalid exit quote.")
        price = bid * (1 - r.slip)
        fee = p.qty * price * r.fee
        net = p.qty * proceeds(bid, r)
        self.cash += net
        self.fees += fee
        self.slip_cost += (bid - price) * p.qty
        self.pos = None
        # Ignore the rest of this candle and the next N entire candles.
        self.eligible = bucket + (r.cooldown + 1) * step
        return event(p, t, "SELL", reason, price, fee, net - p.paid, self.cash)

    def trail(self, close, sig, r):
        if self.pos and sig.span > 0:
            self.pos.stop = max(self.pos.stop, close - r.multiple * sig.span)

def proceeds(ref, r):
    return ref * (1 - r.slip) * (1 - r.fee)

def event(p, t, side, reason, price, fee, pnl, cash):
    return dict(t=t, side=side, reason=reason, price=price, fee=fee, pnl=pnl, cash=cash, **asdict(p))

def backtest(bars: list[Bar], step: int, r: Rules, start=None, end=None):
    """[start,end) indices. Earlier bars provide warm-up but never carry positions."""
    validate(bars, step, r.warm + 1)
    start = r.warm if start is None else start
    end = len(bars) if end is None else end
    if not (r.warm <= start < end <= len(bars)):
        raise ValueError("Invalid test range.")
    w = Wallet.fresh(r)
    events, curve = [], []
    # Both buy-and-hold comparisons start at the first tradable open, with costs.
    unit = bars[start].o * (1 + r.slip) * (1 + r.fee)
    active = 0
    sig = signal(bars[start-r.warm:start], r)
    for i in range(start, end):
        bar = bars[i]
        t = bar.t
        # Stage 1. Only the previous signal, pre-existing stop and new open are known.
        if w.pos:
            reason = ("Drawdown halt" if w.halted else "Gap below stop" if bar.o <= w.pos.stop
                      else "Cross down" if sig.down else None)
            if reason:
                events.append(w.sell(t, t, step, bar.o, reason, r))
        elif sig.up:
            fill = w.buy(t, t, bar.o, sig, r)
            if fill:
                events.append(fill)
        # Stage 2. A stop can be hit on the entry bar. Never raise it using a
        # close or a high that had not happened when the intrabar low occurred.
        if w.pos:
            active += 1
            if bar.l <= w.pos.stop:
                events.append(w.sell(t, t, step, w.pos.stop, "Stop", r))
        # Stage 3. At the close, prepare next bar's signal and trailing stop.
        sig = signal(bars[i-r.warm+1:i+1], r)
        w.trail(bar.c, sig, r)
        if i == end - 1 and w.pos:
            events.append(w.sell(t, t, step, bar.c, "End of test", r))
        equity, dd = w.mark(bar.c, r)
        hold = r.capital * proceeds(bar.c, r) / unit
        partial = r.capital * (1 - r.cap) + r.cap * hold
        curve.append([t, equity, partial, hold, dd, w.pos.stop if w.pos else None])
    closed = [e for e in events if e["side"] == "SELL"]
    wins = [e["pnl"] for e in closed if e["pnl"] > 0]
    losses = [e["pnl"] for e in closed if e["pnl"] < 0]
    return dict(start=bars[start].t, end=bars[end-1].t, bars=len(curve), step=step,
                equity=w.cash, ret=w.cash / r.capital - 1, maxdd=w.max_dd, fees=w.fees,
                slip=w.slip_cost, halted=w.halted, count=len(closed), wins=len(wins),
                losses=len(losses), avgwin=fmean(wins) if wins else None,
                avgloss=fmean(losses) if losses else None,
                expectancy=fmean(e["pnl"] for e in closed) if closed else None,
                hold=hold/r.capital-1, partial=partial/r.capital-1, active=active,
                events=events, curve=curve, rules=asdict(r))
