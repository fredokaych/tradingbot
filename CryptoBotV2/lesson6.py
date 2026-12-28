"""Lesson 6. Observe one BTC/USD hour without changing any bot, file or account.

Save next to v2.py in the extracted CryptoBotV2 folder. Python 3.10+.
    python -B lesson6.py
    python -B lesson6.py --at "2026-12-28 11:00"
    python -B lesson6.py --latest
Times are candle END times in East Africa Time. The default exercise is offline.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from http.client import HTTPException
import sys
import time

# Avoid creating bytecode files when running this optional exercise.
sys.dont_write_bytecode = True
try:
    from paper_engine import Bar, load_csv, signal, validate
    from strategy import DATA, EAT, HOUR, RULES, context, local
except ImportError as exc:
    raise SystemExit("Save lesson6.py beside v2.py in the extracted V2 folder. "
                     "Keep paper_engine.py and strategy.py there too.") from exc

# The V2 history stops at 17:00 EAT. Twelve complete Kraken five-minute
# candles make the next hour, from 17:00 up to 18:00 EAT on 28 Dec 2026.
# https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=5
# Each tuple gives start time in UTC seconds, open, high, low and close.
FIVE_MINUTE_ROWS = (
    (1798466400, 48582.5, 48582.5, 48533.7, 48560.4),
    (1798466700, 48560.5, 48570.8, 48518.6, 48570.0),
    (1798467000, 48570.7, 48620.2, 48555.8, 48573.1),
    (1798467300, 48573.1, 48581.7, 48421.9, 48439.7),
    (1798467600, 48439.7, 48458.4, 48351.0, 48388.9),
    (1798467900, 48388.8, 48412.2, 48366.1, 48389.0),
    (1798468200, 48389.0, 48582.5, 48388.8, 48533.7),
    (1798468500, 48533.7, 48535.0, 48263.8, 48337.0),
    (1798468800, 48337.0, 48514.2, 48337.0, 48514.1),
    (1798469100, 48514.0, 48535.0, 48368.0, 48455.0),
    (1798469400, 48450.3, 48533.5, 48414.6, 48423.1),
    (1798469700, 48423.0, 48510.3, 48389.2, 48482.2),
)
WINDOW = 24


def example_bars():
    bars = load_csv(DATA / "hourly.csv", HOUR)
    tail = [Bar(*r) for r in FIVE_MINUTE_ROWS]
    validate(tail, 300, 12)
    start = tail[0].t
    if len(tail) != 12 or start % HOUR or bars[-1].t + HOUR != start:
        raise ValueError("This exercise uses the original V2 data/hourly.csv ending at "
                         "17:00 EAT on 28 Dec 2026. Use --latest for a fresh observation.")
    hour = Bar(start, tail[0].o, max(b.h for b in tail), min(b.l for b in tail), tail[-1].c)
    bars.append(hour)  # Only in memory. The original CSV is untouched.
    validate(bars, HOUR, 124)
    return bars


def classify(bar, low, high):
    """Use a strict closing-price test. A touch alone stays inside."""
    if bar.c > high:
        return "Close above resistance"
    if bar.c < low:
        return "Close below support"
    if bar.h > high and bar.l < low:
        return "Both edges crossed, close inside"
    if bar.h > high:
        return "Traded above, closed inside"
    if bar.l < low:
        return "Traded below, closed inside"
    return "Inside the range"


def levels(rows):
    return min(b.l for b in rows), max(b.h for b in rows)


def describe(bars):
    """Supply completed bars through the hour being studied and no later."""
    validate(bars, HOUR, 124)
    bar = bars[-1]
    # The latest candle must not set the boundary it is being tested against.
    prior = bars[-WINDOW-1:-1]
    low, high = levels(prior)
    early_low, early_high = levels(prior[:12])
    late_low, late_high = levels(prior[12:])
    if late_low > early_low and late_high > early_high:
        blocks = "Higher high and higher low"
    elif late_low < early_low and late_high < early_high:
        blocks = "Lower high and lower low"
    else:
        blocks = "Mixed or equal extremes"
    s = signal(bars, RULES)
    ctx = context(bars, HOUR)
    if ctx is None:
        raise ValueError("Need 30 full four-hour intervals.")
    if not s.up:
        entry = "WAIT. No new upward cross."
    elif ctx.reason("V2"):
        entry = "SKIP. Blocked by " + ctx.reason("V2") + "."
    else:
        entry = "Entry checks pass. Execution and account checks still apply."
    return {
        "end": bar.t + HOUR, "start": prior[0].t, "bar": bar,
        "low": low, "high": high, "status": classify(bar, low, high),
        "percent": 100 * (bar.c-low)/(high-low) if high > low else None,
        "older": (early_low, early_high), "newer": (late_low, late_high),
        "blocks": blocks, "signal": s, "context": ctx, "entry": entry,
    }


def show(bars, source):
    d = describe(bars)
    b, s, ctx = d["bar"], d["signal"], d["context"]
    print(f"\nLESSON 6  |  BTC/USD  |  {source}  |  EAT")
    print("Candle ended", local(d["end"]))
    print(f"Open {b.o:,.2f}   High {b.h:,.2f}   Low {b.l:,.2f}   Close {b.c:,.2f}")
    print("\nPREVIOUS 24 HOURS  | ", local(d["start"]), "to", local(b.t))
    print(f"Candidate support    USD {d['low']:,.2f}")
    print(f"Candidate resistance USD {d['high']:,.2f}")
    print("Result  | ", d["status"])
    if d["percent"] is not None:
        print(f"Close position {d['percent']:.1f}%  |  0% at support, 100% at resistance")
    else:
        print("Flat prior range. No percentage is defined.")
    for label, key in (("Earlier 12 h", "older"), ("Later   12 h", "newer")):
        lo, hi = d[key]
        print(f"{label}     Low {lo:,.2f}     High {hi:,.2f}")
    print(d["blocks"])
    ratio = f"{ctx.ratio:.3f}x" if ctx.ratio is not None else "unknown"
    print("\nV2 ENTRY RULE  |  Independent of the 24-hour levels")
    print(f"Hourly SMA 10 / 30    {s.fast:,.2f} / {s.slow:,.2f}")
    print(f"4-hour SMA 10 / 30    {ctx.fast:,.2f} / {ctx.slow:,.2f}  "
          f"through {local(ctx.through)}")
    print("True range multiple  ", ratio)
    print("If flat  | ", d["entry"])
    print("Study only. No account is read or changed. No order is placed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument("--latest", action="store_true",
                      help="Fetch completed BTC/USD candles once via V2's public Kraken feed.")
    opts.add_argument("--at", metavar="YYYY-MM-DD HH:00",
                      help="Select an earlier close in the saved sample, using EAT.")
    args = parser.parse_args()
    if args.latest:
        import feed
        bars = feed.fetch()
        if bars[-1].t + HOUR != int(time.time()) // HOUR * HOUR:
            raise ValueError("The hourly boundary changed during the request. Retry shortly.")
        source = "Latest completed hour from Kraken"
    else:
        bars = example_bars()
        source = "Saved exercise"
        if args.at:
            target = int(datetime.strptime(args.at, "%Y-%m-%d %H:%M").replace(tzinfo=EAT).timestamp())
            if target % HOUR or not bars[123].t + HOUR <= target <= bars[-1].t + HOUR:
                raise ValueError("Choose a whole-hour EAT close between "
                                 f"{local(bars[123].t + HOUR)} and {local(bars[-1].t + HOUR)}.")
            bars = [b for b in bars if b.t + HOUR <= target]
    show(bars, source)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, HTTPException, OverflowError) as exc:
        sys.exit(f"Could not complete the observation. {exc}\n"
                 "Check the folder or connection. The default command works offline.")
