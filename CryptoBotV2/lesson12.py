"""Lesson 12 | BTC/USD market regimes. Python 3.10+, standard library.
Place beside v2.py and lessons 7 through 11. Every command runs once.
    python lesson12.py                 Saved 14:00 EAT forecast example
    python lesson12.py --history       Group the two Lesson 10 tests offline
    python lesson12.py --review        Read the Lesson 11 forecast log
    python lesson12.py --latest        Inspect the latest completed public hour
    python lesson12.py --at "2026-12-29 05:00"   Another saved close in EAT
--review requests public prices only if there are newer anchors than the sample.
This script never opens a paper account, records an outcome or places an order.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D
from http.client import HTTPException
import sqlite3
import sys

sys.dont_write_bytecode = True
try:
    import lesson7 as data
    import lesson10 as lab
    import lesson11 as watcher
    from strategy import EAT, HOUR, local
except ImportError as exc:
    raise SystemExit("Place lesson12.py beside v2.py and lessons 7 through 11. "
                     + str(exc)) from exc

# Fixed classroom definitions. No tuning or changes to the strategy.
DIRECTION_LIMIT = D("0.30")
ACTIVITY_LIMIT = D("1.50")
EXAMPLE = lab.stamp("29 14:00:00")
FEED_ERRORS = (OSError, HTTPException, ValueError, ArithmeticError, TypeError,
               KeyError, IndexError, AttributeError)


def saved():
    """Completed closes keyed by END time, not the candle's opening timestamp."""
    _, candles = lab.saved()
    prices = {q.end: q.c for q in candles}
    if max(prices) != EXAMPLE - 2*HOUR:
        raise ValueError("The ending hour of the installed Lesson 10 data has changed.")
    # 13:00 EAT, completed Kraken XBTUSD hourly candle starting at Unix 1798534800.
    prices[EXAMPLE-HOUR] = D("48608.3")
    # 14:00 EAT, reference price shown in the Lesson 11 screenshot.
    prices[EXAMPLE] = D("48275.80")
    return prices


def public_closes():
    # Lesson 7 validates the feed's timestamps and drops its last, active candle.
    return {b.end: b.c for b in data.latest()}


@dataclass(frozen=True)
class Conditions:
    direction: str
    activity: str
    net: D
    distance: D
    efficiency: D
    recent: D
    prior: D
    multiple: D | None

    @property
    def label(self):
        return self.direction + " / " + self.activity


def window(prices, end):
    """Get exactly 31 hourly closes through end. A missing close invalidates it."""
    if end % HOUR:
        raise ValueError("Use a whole-hour closing time.")
    try:
        x = tuple(prices[end-j*HOUR] for j in range(30, -1, -1))
    except KeyError:
        return None
    if any(not p.is_finite() or p <= 0 for p in x):
        raise ValueError("Invalid price.")
    return x


def describe(x):
    """Classify a completed 30-hour window without using the following outcome."""
    if len(x) != 31:
        raise ValueError("Need 31 consecutive closes.")
    steps = [abs(b-a) for a,b in zip(x, x[1:])]
    net = x[-1]-x[-25]
    distance = sum(steps[-24:])
    efficiency = abs(net)/distance if distance else D(0)
    # A flat path has no direction. Threshold equality is directional.
    direction = "Mixed"
    if distance and abs(net) >= DIRECTION_LIMIT*distance:
        direction = "Rising" if net > 0 else "Falling"
    absolute_returns = [s/p for s,p in zip(steps,x)]
    recent = sum(absolute_returns[-6:])/6
    prior = sum(absolute_returns[:24])/24
    multiple = recent/prior if prior else None
    if multiple is None:
        activity = "Unrated"
    else:
        activity = "Elevated" if multiple >= ACTIVITY_LIMIT else "Normal"
    return Conditions(direction, activity, net, distance, efficiency, recent, prior, multiple)


def profile(prices, end, title):
    x = window(prices, end)
    if x is None:
        first = local(min(prices)+30*HOUR)
        raise ValueError(f"Need 31 consecutive closes. Select an hour from {first} "
                         f"through {local(max(prices))} EAT.")
    c = describe(x)
    mult = "unrated" if c.multiple is None else f"{c.multiple:.3f}x"
    print(f"\nLESSON 12  |  BTC/USD  |  {title}  |  {local(end)} EAT")
    print("Regime:", c.label)
    print(f"24h close to close    USD {x[-25]:,.2f} to {x[-1]:,.2f}")
    print(f"Net change            USD {c.net:+,.2f} ({c.net/x[-25]:+.3%})")
    print(f"Sum of absolute moves USD {c.distance:,.2f}  |  24 hourly steps")
    print(f"Directional efficiency   {c.efficiency:.2%}  |  threshold {DIRECTION_LIMIT:.0%}")
    print(f"Last 6h net change    USD {x[-1]-x[-7]:+,.2f}")
    print("\nAverage absolute hourly return")
    print(f"Prior 24 hours {c.prior:.3%}  |  recent 6 hours {c.recent:.3%}")
    print(f"Activity {mult}  |  elevated from {ACTIVITY_LIMIT:.2f}x")
    if end == EXAMPLE and title == "Saved exercise":
        print("\nFirst forecast in the screenshot, issued 14:00:09 EAT")
        print("P(higher) 50.72%  |  baseline 49.57%  |  target 15:00 EAT")
        print("Higher means strictly above USD 48,275.80. Equal counts as 0.")
        print("The screenshot was pending. Use --review for the local record.")
    print("These labels describe the preceding hours. They never change V2 or the model.")


def subsets(items):
    """Items pair a Conditions object with a Lesson 10 score tuple."""
    yield "All", [row for c,row in items]
    for key in ("Rising", "Mixed", "Falling"):
        yield key, [row for c,row in items if c.direction == key]
    for key in ("Elevated", "Normal", "Unrated"):
        if key != "Unrated" or any(c.activity == key for c,row in items):
            yield key, [row for c,row in items if c.activity == key]
    yield "Mixed & elevated", [row for c,row in items
                               if c.direction == "Mixed" and c.activity == "Elevated"]


def table(items, title):
    print("\n" + title)
    print("Group                N    Hits   Baseline    Brier    Base loss")
    for name, rows in subsets(items):
        if not rows:
            print(f"{name:<18}   0       -          -        -            -")
            continue
        mh, ml = lab.scores(rows, 2)
        bh, bl = lab.scores(rows, 3)
        print(f"{name:<17}{len(rows):>5} {mh:>7} {bh:>10} {ml:>8.4f} {bl:>12.4f}")
    print("Hits are correct directions for model and baseline. Lower loss is better.")
    print("Each direction group also belongs to an activity group. Do not add the sets.")
    print("Constant 50% loss = 0.2500. A dash means no scored examples.")


def historical_group(prices, rows):
    results = []
    for row in rows:
        x = window(prices, row[0])
        if x is None:
            raise ValueError("Missing historical input.")
        results.append((describe(x), row))
    return results


def historical():
    prices = saved()
    days, extra, _ = lab.experiment()
    week = [r for day in days for r in day]
    print("\nLESSON 12  |  Lesson 10 forecasts by conditions at issue time  |  EAT")
    table(historical_group(prices, week), "Seven daily tests  |  168 historical hours")
    table(historical_group(prices, extra), "Separate check  |  17 historical hours")
    print("Exploratory only. Nearby windows overlap. No trades or earnings measured.")


def read_log():
    """Use one brief read-only transaction. Release it before any network call."""
    path = watcher.FILE
    if not path.is_file():
        raise ValueError("No Lesson 11 log yet. Use the saved exercise or check the watcher.")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=4)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        first, last = watcher.state(db)
        rows = db.execute("""SELECT anchor, issued, ref_close, prob, base,
                                    outcome_close, checked
                             FROM forecasts ORDER BY anchor""").fetchall()
    return first, last, rows


def classify_log(rows, last, saved_prices, fresh):
    """Use the original stored probabilities and outcomes. Never score a pending row."""
    results = []
    for t, issued, ref, p, base, final, checked in rows:
        ref = D(ref)
        if (not t <= issued < t+watcher.WINDOW or issued > last or not ref.is_finite()
                or ref <= 0 or not 0 <= p <= 1 or not 0 <= base <= 1
                or (final is None) != (checked is None)):
            raise ValueError("A saved forecast has inconsistent fields.")
        x = window(saved_prices, t)
        if x is None:
            x = window(fresh, t)
        # Never use a different reference price to label a recorded forecast.
        c = None
        if x is None:
            label = "Missing history"
        elif x[-1] != ref:
            label = "Price mismatch"
        else:
            c = describe(x)
            label = c.label
        score = None
        if final is None:
            status = "Pending" if t+HOUR > last else "Missing outcome"
        else:
            final = D(final)
            if not final.is_finite() or final <= 0 or not t+HOUR <= checked <= last:
                raise ValueError("A saved outcome has inconsistent fields.")
            score = (t, int(final > ref), p, base)
            status = "Higher" if score[1] else "Flat/lower"
        results.append((t, p, label, status, c, score))
    return results


def review():
    first, last, rows = read_log()
    print("\nLESSON 12  |  Lesson 11 log, read only  |  through", watcher.clock(last), "EAT")
    due = max(0, (last-first)//HOUR + 1)
    print(f"Eligible starts {due}  |  saved {len(rows)}  |  no forecast {due-len(rows)}")
    if not rows:
        print("No saved forecasts yet. Leave your existing watcher running.")
        return
    prices = saved()
    fresh = {}
    if rows[-1][0] > max(prices):
        try:
            fresh = public_closes()
        except FEED_ERRORS as exc:
            print("Public history unavailable. Showing known conditions only.", exc)
    records = classify_log(rows, last, prices, fresh)
    print("\nLast six forecast starts, EAT. Conditions are reconstructed at the start.")
    print("Start           P(higher)    Direction / activity      Saved outcome")
    for t, p, label, status, _, _ in records[-6:]:
        print(f"{local(t,'%d %b %H:%M')}   {p:>8.2%}    {label:<25} {status}")
    pairs = [(c,score) for _,_,_,_,c,score in records if c and score]
    scored = sum(row[5] is not None for row in records)
    pending = sum(row[3] == "Pending" for row in records)
    missing = sum(row[4] is None for row in records)
    print(f"\nScored {scored} | pending {pending} | missing outcome {len(rows)-scored-pending}")
    print(f"Unclassified {missing} | scored with known conditions {len(pairs)}")
    if pairs:
        table(pairs, "Forward results only  |  scored forecasts with verified reference prices")
    else:
        print("No scored forecast with known conditions yet.")
    print("Only Lesson 11 updates the log. Missing inputs stay unclassified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--history", action="store_true", help="Compare historical groups.")
    modes.add_argument("--review", action="store_true", help="Inspect existing forward forecasts.")
    modes.add_argument("--latest", action="store_true", help="Get current completed candles once.")
    modes.add_argument("--at", metavar="YYYY-MM-DD HH:00", help="Choose a saved close in EAT.")
    args = parser.parse_args()
    if args.history:
        historical()
    elif args.review:
        review()
    elif args.latest:
        current = public_closes()
        profile(current, max(current), "Latest completed Kraken hour")
    else:
        end = EXAMPLE
        if args.at is not None:
            dt = datetime.strptime(args.at, "%Y-%m-%d %H:%M").replace(tzinfo=EAT)
            end = int(dt.timestamp())
        profile(saved(), end, "Saved exercise")


if __name__ == "__main__":
    try:
        main()
    except FEED_ERRORS + (sqlite3.Error, RuntimeError) as exc:
        sys.exit("Could not complete Lesson 12. " + str(exc))
