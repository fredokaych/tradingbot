"""Lesson 10 | Reconstruct signals, then test a probability model on historical data.

Place beside v2.py and lessons 7, 8 and 9. Python 3.10+. No extra packages.
    python lesson10.py               Saved eight missing hourly checks
    python lesson10.py --model       Offline walk-forward exercise
    python lesson10.py --review      Read the current V2 log and public Kraken history
No orders, paper log changes or network requests except public data in --review.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
from http.client import HTTPException
from math import exp, fsum, log, sqrt
from pathlib import Path
from statistics import fmean
import sys
import sqlite3

sys.dont_write_bytecode = True
try:
    import lesson7
    import lesson8
    import lesson9
    from paper_engine import Bar, validate, signal
    from strategy import local, context, EAT, HOUR, RULES
except ImportError as exc:
    raise SystemExit("Place lesson10.py beside v2.py, lesson7.py, lesson8.py "
                     "and lesson9.py. " + str(exc)) from exc

ROOT = Path(__file__).resolve().parent
# Screenshot times are adjacent accepted V2 quotes in EAT, not measured outage times.
GAPS = [
    ("28 19:58:59", "28 20:02:06"),
    ("28 20:29:40", "28 20:33:12"),
    ("28 21:18:13", "28 21:21:43"),
    ("28 22:49:30", "28 22:52:58"),
    ("29 02:14:58", "29 07:02:59"),
    ("29 07:58:55", "29 08:02:04"),
    ("29 09:58:58", "29 10:02:04"),
]
# Kraken BTC/USD. Interval start in Unix seconds, OHLC, BTC volume.
# Only completed hours following Lesson 8 through 29 December 12:00 EAT.
# https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=60
TAIL = """
1798473600,48498.4,48590.6,48181.0,48590.6,266.03996545
1798477200,48596.1,48636.0,48500.1,48564.7,64.73321718
1798480800,48564.8,48597.4,48336.3,48418.4,90.67771875
1798484400,48418.4,48550.0,48371.8,48537.8,104.33867865
1798488000,48537.8,48742.0,48496.6,48623.2,143.85616458
1798491600,48609.5,48859.5,48561.5,48596.8,98.87582633
1798495200,48594.9,48760.0,48433.4,48667.9,157.62957010
1798498800,48667.9,49129.9,48530.2,48968.4,385.99044654
1798502400,48968.4,49101.1,48861.9,48888.1,88.87059028
1798506000,48888.2,49229.9,48783.4,48913.5,115.04017419
1798509600,48913.6,49053.4,48643.4,48841.8,123.66707915
1798513200,48833.9,49163.1,48783.7,49090.2,72.99452463
1798516800,49090.3,49247.9,49057.1,49138.7,64.05873562
1798520400,49138.8,49232.8,48950.0,48986.5,35.93220796
1798524000,48986.5,49008.4,48853.2,48887.7,47.05068595
1798527600,48887.8,48917.4,48405.8,48461.3,126.28253581
1798531200,48461.3,48800.9,48242.0,48645.7,246.54564859
"""


def stamp(short):
    date = datetime.strptime("2026-12-" + short, "%Y-%m-%d %H:%M:%S")
    return int(date.replace(tzinfo=EAT).timestamp())


def saved():
    bars, candles = lesson8.prices()
    extra = [line.split(",") for line in TAIL.strip().splitlines()]
    bars.extend(Bar(int(row[0]), *map(float, row[1:5])) for row in extra)
    validate(bars, HOUR, 854)
    # Recreate Decimal candles to preserve the exact volume precision.
    rows = [(q.start, q.o, q.h, q.low, q.c, q.volume) for q in candles]
    all_candles = lesson7.parse_rows(rows + extra)
    if (len(bars) != len(all_candles) or bars[-1].t + HOUR != stamp("29 12:00:00")
            or any(b.t != q.start for b, q in zip(bars, all_candles))):
        raise ValueError("Price and volume histories do not align.")
    return bars, all_candles


def boundaries(intervals):
    times = []
    for left, right in intervals:
        if right <= left:
            raise ValueError("Out-of-order log timestamps.")
        if right-left > lesson9.GAP:
            times.extend(range((left//HOUR + 1)*HOUR, right+1, HOUR))
    return times


def at_close(bars, t):
    """Test the signal known at time t. Never look at the bar opening at t."""
    n = (t-bars[0].t)//HOUR
    if n < RULES.warm or n > len(bars) or bars[n-1].t + HOUR != t:
        return None
    s = signal(bars[n-RULES.warm:n], RULES)
    ctx = context(bars, HOUR, n)
    return s, ctx


def check_gaps(bars, times, title):
    print("\nLESSON 10  |  BTC/USD  |  " + title + "  |  EAT")
    print(f"Missing hourly checks {len(times)}. Reconstructed signals only. No fills.")
    print("Close           SMA 10      SMA 30      Cross    V2 entry filters")
    found = []
    unknown = 0
    for t in times:
        result = at_close(bars, t)
        label = local(t, "%d %b %H:%M")
        if result is None:
            print(label, "  Insufficient completed price history")
            unknown += 1
            continue
        s, ctx = result
        cross = "UP" if s.up else "DOWN" if s.down else "-"
        state = "No up cross"
        if s.up:
            reason = ctx.reason("V2") if ctx else None
            state = ("Unknown 4h context" if reason is None else
                     "Blocked by " + reason if reason else "Filters pass")
            found.append((t, s, ctx))
        print(f"{label}  {s.fast:10,.2f}  {s.slow:10,.2f}   {cross:<7}  {state}")
    print(f"Up crosses {len(found)} in {len(times)-unknown} evaluable hours  |  unavailable {unknown}")
    for t, s, ctx in found:
        if ctx:
            ratio = "undefined" if ctx.ratio is None else f"{ctx.ratio:.3f}x"
            print(f"{local(t)}  |  4h data through {local(ctx.through)}")
            print(f"4h fast {ctx.fast:,.2f}  |  slow {ctx.slow:,.2f}  |  range {ratio}")
    print("Historical candles cannot recover the missed bid, ask or execution.")
    print("No missed signal is carried into the current hour.")
    return found


def local_review(args):
    import feed
    path = ROOT / "output" / args.session / args.run / "paper.sqlite3"
    pairs = lesson9.load_pairs(path)
    if not pairs:
        raise ValueError("No V2 observations in this run. Check --session and --run.")
    audit = lesson9.audit(pairs, {})
    times = boundaries((g["start"], g["end"]) for g in audit["gaps"])
    if len(times) != audit["missed"]:
        raise ValueError("The gap count does not reconcile.")
    print("V2 records through",local(pairs[-1][0]["t"],"%d %b %Y %H:%M:%S"),"EAT")
    if not times:
        print("No hourly closes to reconstruct. No price request needed.")
        return
    # The read-only database query has finished before the public request.
    # A rolling request may lose older bars, so preserve the frozen exercise.
    history, _ = saved()
    if times[-1] > history[-1].t + HOUR:
        try:
            recent = feed.fetch()
        except (OSError, ValueError, HTTPException, KeyError, IndexError, TypeError) as exc:
            print("Public feed unavailable. Checking only the frozen history.", exc)
        else:
            prior = {bar.t: bar for bar in history}
            if any(bar.t in prior and prior[bar.t] != bar for bar in recent):
                raise ValueError("Saved and public prices differ. No mixed replay was attempted.")
            if recent[0].t <= history[-1].t + HOUR:
                history = sorted({b.t:b for b in history+recent}.values(),key=lambda b:b.t)
            else:
                # Do not concatenate discontinuous windows or invent missing prices.
                check_gaps(history, [t for t in times if t <= history[-1].t+HOUR], "Saved range")
                history, times = recent, [t for t in times if t > history[-1].t+HOUR]
    validate(history,HOUR)
    check_gaps(history,times,"Local V2 gaps")


# The classifier is educational. Its output never reaches a trading rule.
NAMES = ("1h return", "6h return", "10 vs 30 SMA", "relative range", "relative volume")


def features(candles):
    """Only use completed candles up to the moment of the question."""
    if len(candles) < 30:
        raise ValueError("A 30-hour input window is required.")
    q = candles[-30:]
    closes = [float(b.c) for b in q]
    def tr(i):
        current, prev = q[i], q[i-1]
        return float(max(current.h, prev.c)-min(current.low, prev.c))
    mean_range = fmean(tr(i) for i in range(15,29))
    mean_vol = fmean(float(b.volume) for b in q[-21:-1])
    if min(mean_range,mean_vol) <= 0:
        raise ValueError("A comparison denominator is zero.")
    return (closes[-1]/closes[-2]-1, closes[-1]/closes[-7]-1,
            fmean(closes[-10:])/fmean(closes)-1, tr(29)/mean_range,
            float(q[-1].volume)/mean_vol)


@dataclass(frozen=True)
class Example:
    when: int
    x: tuple
    y: int


def examples(candles):
    # At time t compare the next hour's close to the close just seen.
    # The future value is used only for the label. The final candle has no next label.
    return [Example(candles[i-1].end, features(candles[i-30:i]),
                    int(candles[i].c > candles[i-1].c))
            for i in range(30,len(candles))]


def sigmoid(z):
    return 1.0 / (1.0 + exp(-max(-40.,min(40.,z))))


def dot(a, b):
    return fsum(x*y for x,y in zip(a,b))


@dataclass(frozen=True)
class Model:
    center: tuple
    scale: tuple
    weights: tuple
    base: float

    def predict(self, x):
        values = (1.0,) + tuple((v-m)/s for v,m,s in zip(x,self.center,self.scale))
        return sigmoid(dot(values,self.weights))


def fit(train):
    """Fixed logistic regression. All scaling and weights come from older rows."""
    if len(train) < 2:
        raise ValueError("Not enough earlier labels.")
    cols = list(zip(*(e.x for e in train)))
    center = tuple(fmean(c) for c in cols)
    scale = tuple(sqrt(fmean((v-m)**2 for v in c)) or 1.0 for c,m in zip(cols,center))
    matrix = [(1.0,)+tuple((v-m)/s for v,m,s in zip(e.x,center,scale)) for e in train]
    prior = fmean(e.y for e in train)
    if not 0 < prior < 1:
        raise ValueError("Training needs examples of both outcomes.")
    w = [log(prior/(1-prior))]+[0.0]*len(cols)
    transposed = list(zip(*matrix))
    # Average logistic loss, 0.10 L2 penalty on slopes only. Fixed 100 gradient steps.
    for _ in range(100):
        errors = [sigmoid(dot(row,w))-e.y for row,e in zip(matrix,train)]
        grad = [dot(col,errors)/len(train) + (0.1*w[j] if j else 0.)
                for j,col in enumerate(transposed)]
        w = [v-.5*g for v,g in zip(w,grad)]
    return Model(center,scale,tuple(w),prior)


def evaluate(rows, start, end):
    train, test = rows[:start], rows[start:end]
    if not test or not train or train[-1].when + HOUR != test[0].when:
        raise ValueError("Overlapping train and test outcomes.")
    model = fit(train)
    return [(e.when, e.y, model.predict(e.x), model.base) for e in test]


def scores(results, column):
    # Lower mean squared probability error is better. Direction threshold is 50%.
    brier = fmean((r[column]-r[1])**2 for r in results)
    hits = sum(int(r[column] >= .5)==r[1] for r in results)
    return hits, brier


def experiment():
    _, candles = saved()
    rows = examples(candles)
    cutoff = next(i for i,e in enumerate(rows) if e.when == lesson8.TARGET)
    if len(rows) != 824 or len(rows)-cutoff != 17:
        raise ValueError("Unexpected sample size in the saved exercise.")
    # Compare seven one-day tests in the earlier Lesson 8 data.
    blocks = [evaluate(rows,i,i+24) for i in range(cutoff-168,cutoff,24)]
    # Keep the fit unchanged for all 17 additional outcomes after that checkpoint.
    extension = evaluate(rows,cutoff,len(rows))
    return blocks, extension, rows


def show_model():
    blocks, after, rows = experiment()
    week = [item for block in blocks for item in block]
    print("\nLESSON 10  |  Offline probability exercise  |  BTC/USD  |  EAT")
    print("Question: Will the next hourly close exceed this one?")
    print("Inputs:",", ".join(NAMES))
    print(f"{len(rows)} labelled hours. Seven daily tests followed by a 17-hour check.")
    print("Baseline = fraction of earlier examples that closed higher.")
    print("Brier = average squared probability error. Lower is better.\n")
    print("Test start EAT     Hours    Model    Base    Direction hits model / base")
    for group in blocks+[week,after]:
        a,ma = scores(group,2)
        b,ba = scores(group,3)
        name = "7 days pooled" if group is week else local(group[0][0],"%d %b %H:%M")
        print(f"{name:<17} {len(group):>5d}   {ma:.4f}   {ba:.4f}     {a:3d} / {b:3d}")
    print("\nThe last row covers the separate 17 hourly outcomes, including gaps.")
    print("A constant 50% forecast has Brier loss 0.2500 on either test.")
    when = stamp("29 05:00:00")
    demo = next(row for row in rows if row.when == when)
    record = next(item for item in after if item[0] == when)
    print("\nRECONSTRUCTED EXAMPLE  |  29 Dec 2026 05:00 EAT")
    for name, value in zip(NAMES, demo.x):
        shown = f"{value:+.3%}" if name in NAMES[:3] else f"{value:.3f}x"
        print(f"  {name:<18} {shown}")
    print(f"Historical model estimate of a higher 06:00 close: {record[2]:.2%}")
    print("Actual 06:00 close was", "higher" if demo.y else "lower or unchanged")
    print("These are retrospective scores. No trade returns, costs or orders are inferred.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--model",action="store_true",help="Fit and test a small classifier offline.")
    mode.add_argument("--review",action="store_true",help="Check current local gaps. May fetch public candles.")
    parser.add_argument("--session",default="first",type=lesson9.valid_name)
    parser.add_argument("--run",default="first",type=lesson9.valid_name)
    args=parser.parse_args()
    if args.model:
        show_model()
    elif args.review:
        local_review(args)
    else:
        bars,_=saved()
        times=boundaries((stamp(a),stamp(b)) for a,b in GAPS)
        check_gaps(bars,times,"Saved Lesson 9 gap exercise")


if __name__=="__main__":
    try:
        main()
    except (ValueError, OSError, ArithmeticError, TypeError, IndexError, KeyError,
            HTTPException, sqlite3.Error) as exc:
        sys.exit(f"Could not finish Lesson 10. {exc}")
