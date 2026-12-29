"""Lesson 11 | BTC/USD forward forecasts. Python 3.10+ standard library.
Put this in CryptoBotV2 beside v2.py and lessons 7 to 10.
    python lesson11.py           Offline analysis of Lesson 10
    python lesson11.py --watch   Check Kraken now and each hour. Stop with Ctrl+C.
    python lesson11.py --review  Inspect the local forecast log offline
    python lesson11.py --once    Run a single public check and exit
Only --watch and --once can write output/lesson11/forecasts.sqlite3.
They use public candles only. No paper account access, credentials or orders.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from decimal import Decimal
from http.client import HTTPException
import math
from pathlib import Path
import sqlite3
import sys
import time

sys.dont_write_bytecode = True
try:
    import lesson7
    import lesson10 as lab
    from strategy import HOUR, local
except ImportError as exc:
    raise SystemExit("Place lesson11.py beside v2.py and lessons 7 to 10. " + str(exc)) from exc

FILE = Path(__file__).resolve().parent / "output" / "lesson11" / "forecasts.sqlite3"
TRAIN_END = lab.stamp("28 19:00:00")  # The very last fit from Lesson 10
STUDY_END = lab.stamp("29 12:00:00")
WINDOW = 180  # seconds after the close. A choice for this exercise.
VERSION = "BTCUSD-H1-L10-807-20261228T1900EAT-w180-v1"
RECOVERABLE = (OSError, HTTPException, ArithmeticError, ValueError, KeyError,
               TypeError, IndexError, AttributeError, sqlite3.OperationalError)

# Frozen copy of the last Lesson 10 fit. The 17 later outcomes are never training data.
MODEL = lab.Model(
    center=(-0.00022643613802575017, -0.0013680091444368842, -0.002515167785609904,
            1.036708213692747, 1.0783020252439381),
    scale=(0.008020819635753107, 0.020371354578189733, 0.019162204943547315,
           0.6667231425470936, 1.0207676855584387),
    weights=(-0.01739549232208461, 0.004411230018454079, -0.03815092824750766,
             0.06633985824545373, 0.007377869380484894, 0.018603842237892517),
    base=400 / 807,
)


def clock(t):
    return local(t, "%d %b %Y %H:%M:%S")


def metrics(rows):
    """Each row is (anchor time, binary outcome, model probability, baseline)."""
    if not rows:
        print("No scored forecasts yet. A result needs the next completed candle.")
        return
    print(f"{len(rows)} scored hours | Higher {sum(r[1] for r in rows)}")
    print("Estimate              Hits       Accuracy    Brier loss")
    for name, col in (("Model", 2), ("Training up-rate", 3)):
        hits, loss = lab.scores(rows, col)
        print(f"{name:<20}{hits:>3}/{len(rows):<6}   {hits/len(rows):>7.2%}       {loss:.6f}")
    print("Constant 50%           No direction call       0.250000")
    print("Lower Brier is better. This measures probability error, not returns.")


def offline():
    blocks, later, examples = lab.experiment()
    week = [r for day in blocks for r in day]
    # Reproduce the held-out examples before showing the lesson.
    match = {r.when: MODEL.predict(r.x) for r in examples if r.when >= TRAIN_END}
    if len(match) != 17 or any(abs(match[t]-p) > 1e-10 or base != MODEL.base
                               for t, _, p, base in later):
        raise ValueError("The installed Lesson 10 differs from this frozen model.")
    print("\nLESSON 11  |  Historical exercise  |  BTC/USD  |  EAT")
    print("\nA. Seven days in Lesson 10")
    metrics(week)
    print("\nWhat the model called    Actual higher    Actual flat or lower")
    for call in (True, False):
        group = [r for r in week if (r[2] >= .5) == call]
        up = sum(r[1] for r in group)
        label = "Higher" if call else "Flat or lower"
        print(f"{label:<22} {up:>9} {len(group)-up:>20}")
    different = [r for r in week if (r[2]>=.5) != (r[3]>=.5)]
    wins = sum((r[2]>=.5) == r[1] for r in different)
    print(f"\nThey disagreed {len(different)} times. The model gained {wins} correct calls")
    print(f"and gave up {len(different)-wins}, a difference of {2*wins-len(different):+d}.")
    print("The training up-rate stayed below 50% for all seven daily fits.")
    print("\nB. The next 17 hours with one frozen model")
    metrics(later)
    t, y, p, _ = next(r for r in later if r[0] == lab.stamp("29 05:00:00"))
    print(f"\nReplay at {local(t)} EAT | probability of a higher close {p:.4%}")
    print(f"Actual label {y} | squared error ({p:.6f} - {y})^2 = {(p-y)**2:.6f}")
    print("A correct direction at nearly 50% earns little improvement over 0.25.")
    print("\nThe neutral estimate had lower loss in both historical windows.")
    print("No forward records created. To start a separate log, run python lesson11.py --watch")


def state(db):
    row = db.execute("SELECT version, first_due, last_check FROM study WHERE id=1").fetchone()
    if row is None or row[0] != VERSION:
        raise RuntimeError("Unrecognised forecast study. This version cannot use that log.")
    return row[1], row[2]


def setup(db, now):
    db.execute("""CREATE TABLE IF NOT EXISTS study (
        id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL,
        first_due INTEGER NOT NULL, last_check INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS forecasts (
        anchor INTEGER PRIMARY KEY CHECK(anchor % 3600=0),
        issued INTEGER NOT NULL CHECK(issued>=anchor AND issued<anchor+180),
        ref_close TEXT NOT NULL, prob REAL NOT NULL CHECK(prob BETWEEN 0 AND 1),
        base REAL NOT NULL CHECK(base BETWEEN 0 AND 1),
        outcome_close TEXT, checked INTEGER,
        CHECK((checked IS NULL AND outcome_close IS NULL) OR
              (checked IS NOT NULL AND checked>=anchor+3600 AND outcome_close IS NOT NULL)))""")
    anchor = now // HOUR * HOUR
    first_due = anchor if now-anchor < WINDOW else anchor+HOUR
    db.execute("INSERT OR IGNORE INTO study VALUES(1,?,?,?)", (VERSION, first_due, now))
    _, prior = state(db)
    if now < prior:
        raise ValueError("The computer clock is earlier than the last check. Check Windows time.")


def score_pending(db, candles, now):
    """Only existing forecasts can acquire labels. Never infer a price across a gap."""
    closes = {b.end: b.c for b in candles}
    waiting = db.execute("SELECT anchor FROM forecasts WHERE checked IS NULL").fetchall()
    count = 0
    for (anchor,) in waiting:
        end = anchor + HOUR
        if end <= now and end in closes:
            db.execute("""UPDATE forecasts SET outcome_close=?, checked=?
                          WHERE anchor=? AND checked IS NULL""", (str(closes[end]), now, anchor))
            count += 1
    return count


def record(db, candles):
    """One transaction. The public fetch is complete before a database lock is taken."""
    db.execute("BEGIN IMMEDIATE")
    now = int(time.time())
    anchor = candles[-1].end
    if anchor != now // HOUR * HOUR or anchor < STUDY_END:
        raise ValueError("Stale or unexpected hourly close. Retry with the correct clock.")
    setup(db, now)
    settled = score_pending(db, candles, now)
    old = db.execute("SELECT issued FROM forecasts WHERE anchor=?", (anchor,)).fetchone()
    issued = now
    if old:
        result = "ALREADY SAVED at " + clock(old[0]) + ". Kept the original probability."
    elif now-anchor >= WINDOW:
        result = "WAIT. The opening three minutes have passed. No late forecast."
    else:
        p = MODEL.predict(lab.features(candles[-30:]))
        if not math.isfinite(p) or not 0 <= p <= 1:
            raise ValueError("Invalid probability.")
        issued = int(time.time())
        if not now <= issued < anchor + WINDOW:
            raise ValueError("Forecast window changed. Retry to recheck the clock.")
        db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,NULL,NULL)",
                   (anchor, issued, str(candles[-1].c), p, MODEL.base))
        result = (f"SAVED at {clock(issued)}. P(higher) {p:.2%} | baseline {MODEL.base:.2%}\n"
                  f"Target {local(anchor+HOUR)} EAT compared with USD {candles[-1].c:,.2f}.")
    last = int(time.time())
    if last < issued or last//HOUR != anchor//HOUR or (not old and now-anchor < WINDOW
                                                      and last-anchor >= WINDOW):
        raise ValueError("Hour or issue window changed during the write. Retry.")
    db.execute("UPDATE study SET last_check=? WHERE id=1", (last,))
    return result, settled, anchor


def review():
    print("\nLESSON 11  |  Forward log  |  BTC/USD  |  EAT  |  Offline review")
    if not FILE.is_file():
        print("No log yet. Start python lesson11.py --watch in a separate window.")
        return
    with closing(sqlite3.connect(FILE.as_uri()+"?mode=ro", uri=True, timeout=4)) as db:
        db.execute("BEGIN")
        first, last = state(db)
        history = db.execute("""SELECT anchor, issued, ref_close, prob, base,
                                outcome_close FROM forecasts ORDER BY anchor""").fetchall()
    due = max(0, (last-first)//HOUR + 1)
    scored = [(t, int(Decimal(end) > Decimal(ref)), p, base)
              for t, _, ref, p, base, end in history if end is not None]
    unresolved = sum(end is None and t + HOUR <= last for t, _, _, _, _, end in history)
    print("Through", clock(last), "EAT | first eligible start", local(first))
    print(f"Eligible starts {due} | saved {len(history)} | no forecast {due-len(history)}")
    print(f"Scored {len(scored)} | pending {len(history)-len(scored)-unresolved}"
          f" | outcome unavailable {unresolved}")
    if history:
        print("\nLatest forecasts. Times in EAT. P is the chance of a higher close.")
        print("Issued              Target         P      Reference      Outcome     Result")
        for t, issued, ref, p, _, end in history[-6:]:
            status = "MISSING" if t+HOUR <= last else "PENDING"
            actual = "-"
            if end is not None:
                status = "HIGHER" if Decimal(end) > Decimal(ref) else "FLAT/LOWER"
                actual = f"{Decimal(end):,.2f}"
            print(f"{local(issued,'%d %b %H:%M:%S')}   {local(t+HOUR,'%d %H:%M')}  "
                  f"{p:7.2%}   {Decimal(ref):>11,.2f}  {actual:>11}     {status}")
    print()
    metrics(scored)
    print("Only a public check updates this log. Unrecorded hours are never predicted later.")


def check():
    candles = lesson7.latest()  # Kraken public BTC/USD. Active candle discarded by lesson 7.
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(FILE, timeout=4)) as db, db:
        message, count, anchor = record(db, candles)
    print("\n" + message)
    print(f"Scored {count} previous forecast(s). Next window opens {clock(anchor+HOUR)} EAT.",
          flush=True)
    return anchor


def watch():
    print("LESSON 11  |  Forward forecasts only  |  BTC/USD  |  EAT")
    print("Running until Ctrl+C. Keep this window open. Public checks only.")
    print("I check now and about 8 seconds after each hour. A quiet window is normal.")
    print("Log:", FILE, flush=True)
    due = 0
    retry = 30
    while True:
        now = int(time.time())
        if now < due:
            # Short sleeps let Windows resume promptly after sleep.
            time.sleep(min(5, due-now))
            continue
        try:
            anchor = check()
        except RECOVERABLE as exc:
            now = int(time.time())
            due = min(now+retry, (now//HOUR+1)*HOUR+8)
            print("No successful check.", exc, "| Retry", clock(due), "EAT", flush=True)
            retry = min(300, retry*2)
        else:
            due = anchor + HOUR + 8
            retry = 30


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--watch", action="store_true", help="Check now and every hour.")
    modes.add_argument("--review", action="store_true", help="Read the forecast log offline.")
    modes.add_argument("--once", action="store_true", help="One Kraken check and log update.")
    args = parser.parse_args()
    if args.watch:
        watch()
    elif args.review:
        review()
    elif args.once:
        check()
        print("One check completed. This process stops here.")
        review()
    else:
        offline()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nLesson 11 stopped. Any committed records are preserved.")
    except RECOVERABLE + (RuntimeError, sqlite3.Error) as exc:
        sys.exit("Could not complete Lesson 11. " + str(exc))
