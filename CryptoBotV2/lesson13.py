"""Lesson 13 | Decision trees, random forests and gradient boosting for BTC/USD.
Python 3.10+ standard library. Keep beside v2.py and lessons 7 through 12.
    python lesson13.py              Offline model comparison
    python lesson13.py --explain    Replay the 14:00 example and inspect the tree
    python lesson13.py --overfit    Compare training and later performance
    python lesson13.py --review     Replay scored Lesson 11 hours, read only
Only --review can request public candles, and only for newer scored hours.
No orders, account access, forecast recording or changes to the watcher.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal
from math import fsum, isclose, log
from random import Random
import sqlite3
from statistics import fmean
import sys

sys.dont_write_bytecode = True
try:
    import lesson7 as data
    import lesson10 as lab
    import lesson11 as watcher
    import lesson12 as regimes
    from strategy import HOUR, local
except ImportError as exc:
    raise SystemExit("Put lesson13.py beside v2.py and lessons 7 to 12. " + str(exc)) from exc

# Fixed exercise choices, identical across all chronological tests.
FOREST_SIZE = 31
SEED = 13029
ROUNDS = 24
RATE = 0.2
NAMES = ("Logistic", "Decision tree", "Random forest", "Gradient boost", "Training up-rate")
ANCHOR = lab.stamp("29 14:00:00")
# Completed Kraken XBTUSD candles. Start time, open, high, low, close, BTC volume.
EXTRA = (
    (1798534800, "48640.5", "48778.9", "48585.5", "48608.3", "45.43274790"),
    (1798538400, "48607.5", "48640.7", "48191.0", "48275.8", "91.77619142"),
)
# The screenshot supplies the observed result. It never enters model fitting.
END_CLOSE = Decimal("48235.40")


@dataclass(frozen=True)
class Node:
    n: int
    total: float
    value: float
    feature: int = -1
    cut: float = 0.0
    left: Node | None = None
    right: Node | None = None

    def predict(self, x):
        node = self
        while node.feature >= 0:
            node = node.left if x[node.feature] <= node.cut else node.right
        return node.value


def grow(X, y, depth, minimum, rng=None, regression=False):
    """CART-style squared-error splits. For 0/1 labels this also minimises Gini.
    A forest tree samples training rows with replacement and tries two features
    per split. Boosting uses regression trees on the negative loss gradient.
    """
    def build(ids, levels):
        n = len(ids)
        total = fsum(y[i] for i in ids)
        # One pseudo-observation of each class softens an extreme leaf estimate.
        value = total/n if regression else (total+1)/(n+2)
        leaf = Node(n, total, value)
        if levels == 0 or n < minimum*2 or (not regression and total in (0,n)):
            return leaf
        if rng is None:
            columns = range(len(X[0]))
        else:
            # Use random() and a fixed seed so the sample order is reproducible.
            pool = list(range(len(X[0])))
            columns = [pool.pop(int(rng.random()*len(pool))) for _ in range(2)]
        best_gain = 1e-12
        best = None
        for j in columns:
            order = sorted(ids, key=lambda i: X[i][j])
            left_sum = 0.0
            for size in range(1, n-minimum+1):
                i = order[size-1]
                left_sum += y[i]
                if size < minimum or X[i][j] == X[order[size]][j]:
                    continue
                gain = left_sum**2/size + (total-left_sum)**2/(n-size) - total**2/n
                if gain > best_gain + 1e-12:
                    best_gain = gain
                    low, high = X[i][j], X[order[size]][j]
                    cut = (low+high)/2
                    best = (j, cut if low <= cut < high else low, order, size)
        if best is None:
            return leaf
        feature, cut, order, size = best
        return Node(n, total, value, feature, cut,
                    build(order[:size], levels-1), build(order[size:], levels-1))

    if not X or len(X) != len(y) or minimum < 1 or depth < 0:
        raise ValueError("Invalid training set or tree settings.")
    ids = list(range(len(y)))
    if rng is not None:
        ids = [int(rng.random()*len(y)) for _ in ids]
    return build(ids, depth)


@dataclass(frozen=True)
class Fit:
    logistic: lab.Model
    tree: Node
    forest: tuple
    steps: tuple
    start: float

    def boosted(self, x, rounds=ROUNDS):
        return lab.sigmoid(self.start + RATE*fsum(tree.predict(x) for tree in self.steps[:rounds]))

    def probabilities(self, x):
        return (self.logistic.predict(x), self.tree.predict(x),
                fmean(tree.predict(x) for tree in self.forest),
                self.boosted(x), self.logistic.base)


def train(rows):
    """Fit all models on one common prefix of the saved time series."""
    logistic = lab.fit(rows)
    X = [r.x for r in rows]
    y = [r.y for r in rows]
    tree = grow(X, y, depth=3, minimum=40)
    rng = Random(SEED)
    forest = tuple(grow(X, y, 4, 24, rng) for _ in range(FOREST_SIZE))
    # Binary log loss has negative gradient y - sigmoid(raw score).
    start = log(logistic.base/(1-logistic.base))
    raw = [start]*len(X)
    steps = []
    for _ in range(ROUNDS):
        residuals = [label-lab.sigmoid(z) for label,z in zip(y,raw)]
        stage = grow(X, residuals, 2, 40, regression=True)
        raw = [z + RATE*stage.predict(x) for z,x in zip(raw,X)]
        steps.append(stage)
    return Fit(logistic, tree, forest, tuple(steps), start)


def saved():
    _, candles = lab.saved()
    rows = lab.examples(candles)
    if (len(rows) != 824 or rows[807].when != watcher.TRAIN_END or
            rows[-1].when + HOUR != watcher.STUDY_END or
            any(a.when+HOUR != b.when for a,b in zip(rows,rows[1:]))):
        raise ValueError("The installed sample differs from the original Lesson 10 study.")
    return rows, candles


def example_candles(candles):
    old = [(q.start,q.o,q.h,q.low,q.c,q.volume) for q in candles]
    result = data.parse_rows(old + list(EXTRA))
    if result[-1].end != ANCHOR or result[-1].c != Decimal("48275.80"):
        raise ValueError("The replay is missing the 14:00 anchor.")
    return result


def frozen(rows):
    fit = train(rows[:807])
    x = rows[807].x
    if not isclose(fit.logistic.predict(x), watcher.MODEL.predict(x), abs_tol=1e-10):
        raise ValueError("This fit does not reproduce the Lesson 11 model.")
    return fit


def folds(rows):
    for first in range(639, 808, 24):
        stop = first + (17 if first == 807 else 24)
        past, test = rows[:first], rows[first:stop]
        if past[-1].when+HOUR != test[0].when:
            raise ValueError("The training and test windows do not align.")
        yield past, test


def compare(rows):
    blocks = []
    for past, test in folds(rows):
        model = train(past)
        blocks.append([(r.when,r.y,model.probabilities(r.x)) for r in test])
    return blocks


def metric(scored, j):
    hits = sum((p[j] >= 0.5) == y for t,y,p in scored)
    loss = fmean((p[j]-y)**2 for t,y,p in scored)
    return hits, loss


def table(scored, title):
    print("\n"+title)
    print("Method                  Hits      Accuracy      Brier")
    for j,name in enumerate(NAMES):
        hits, loss = metric(scored, j)
        print(f"{name:<19} {hits:>4}/{len(scored):<4}   {hits/len(scored):>8.2%}    {loss:.6f}")
    print("Constant 50%              -           -       0.250000")


def comparison():
    rows, _ = saved()
    print("\nLESSON 13  |  Historical comparison  |  BTC/USD  |  EAT")
    print("Fitting four models on the same eight training windows...", flush=True)
    blocks = compare(rows)
    week = sum(blocks[:-1], [])
    table(week, "Seven daily tests  |  168 hours  |  expanding training set")
    table(blocks[-1], "Separate 17 hours  |  models held fixed after 807 examples")
    print("\nLower Brier means smaller probability errors. Direction cutoff is 50%.")
    print("Previously studied history. No forward forecasts, trading costs or profits.")


def complexity(rows):
    """Compare two fixed trees using exactly the seven earlier daily splits."""
    output = []
    for name,depth,minimum in [("Shallow",3,40),("Deep",12,2)]:
        training = []
        subsequent = []
        for past, test in list(folds(rows))[:-1]:
            tree = grow([r.x for r in past], [r.y for r in past], depth, minimum)
            for group, results in [(past, training), (test, subsequent)]:
                results.extend((r.when,r.y,(tree.predict(r.x),)) for r in group)
        output.append((name,depth,minimum,metric(training,0)[0]/len(training),
                       metric(training,0)[1],metric(subsequent,0)[0]/len(subsequent),
                       metric(subsequent,0)[1]))
    return output


def overfit():
    rows, _ = saved()
    print("\nLESSON 13  |  Does fitting the past better help?  |  Seven daily tests")
    print("Tree      Depth  Min leaf   Train hits   Later hits   Train loss   Later loss")
    for name,depth,minimum,a,b,c,d in complexity(rows):
        print(f"{name:<9} {depth:>4} {minimum:>8} {a:>12.2%} {c:>12.2%} {b:>12.6f} {d:>12.6f}")
    print("Training results pool seven overlapping fits and repeat earlier hours.")
    print("Later results use 168 unique hours. Lower Brier loss is better.")


def formatted(j, number):
    return f"{number:+.4%}" if j < 3 else f"{number:.4f}x"


def trace(tree, x):
    decisions = []
    while tree.feature >= 0:
        j = tree.feature
        left = x[j] <= tree.cut
        decisions.append((j, x[j], "<=" if left else ">", tree.cut, tree.n))
        tree = tree.left if left else tree.right
    return decisions, tree


def explain():
    rows, candles = saved()
    model = frozen(rows)
    bars = example_candles(candles)
    x = lab.features(bars)
    p = model.probabilities(x)
    if f"{p[0]:.2%}" != "50.72%":
        raise ValueError("The 14:00 logistic forecast did not reproduce.")
    print("\nLESSON 13  |  First scored forecast  |  29 Dec 2026 14:00 EAT")
    print("Only the Lesson 11 logistic estimate and its baseline were recorded in advance.")
    print("The three tree methods below are retrospective.")
    for j, v in enumerate(x):
        print(f"  {lab.NAMES[j]:<20} {formatted(j,v)}")
    path, leaf = trace(model.tree,x)
    print("\nDECISION TREE  |  Follow the branches for 14:00")
    for j, v, op, cut, count in path:
        print(f"  {count:>3} rows | {lab.NAMES[j]} {formatted(j,v)} {op} {formatted(j,cut)}")
    print(f"  Final leaf: {int(leaf.total)} higher out of {leaf.n}.")
    print(f"  Smoothed estimate: ({int(leaf.total)} + 1) / ({leaf.n} + 2) = {leaf.value:.2%}")
    print(f"\nFOREST  |  Mean of {FOREST_SIZE} tree probabilities = {p[2]:.2%}")
    print("BOOSTING  |  Probability as corrections are added")
    for k in (0,1,6,12,ROUNDS):
        print(f"  {k:2} trees    {model.boosted(x,k):.2%}")
    print(f"\nOutcome at 15:00 EAT | USD {bars[-1].c:,.2f} to {END_CLOSE:,.2f}")
    print(f"Change USD {END_CLOSE-bars[-1].c:+,.2f} per BTC. This is a price move, not account P/L.")
    y = int(END_CLOSE > bars[-1].c)
    print("Method                P(higher)    Call          Squared error")
    for name, prob in zip(NAMES,p):
        call = "Higher" if prob >= .5 else "Flat/lower"
        print(f"{name:<20} {prob:>9.2%}    {call:<12}  {(prob-y)**2:.6f}")
    print("One example cannot select a trading model.")


def replay_log(model, records, last, candles):
    """Only replay saved, settled forecasts. The outcome is never a feature."""
    estimates = []
    by_end = {q.end:q for q in candles}
    skipped = {"pending":0, "missing outcome":0, "missing candles":0, "mismatch":0}
    for t,issued,ref,p,base,final,checked in records:
        if final is None:
            skipped["pending" if t+HOUR > last else "missing outcome"] += 1
            continue
        if (checked is None or not t+HOUR <= checked <= last or t%HOUR or
                not t <= issued < t+watcher.WINDOW or t < watcher.STUDY_END):
            skipped["mismatch"] += 1
            continue
        try:
            bars = [by_end[t-i*HOUR] for i in range(29,-1,-1)]
        except KeyError:
            skipped["missing candles"] += 1
            continue
        ref, final = Decimal(ref), Decimal(final)
        if (not ref.is_finite() or not final.is_finite() or final <= 0 or
                ref != bars[-1].c or (t+HOUR in by_end and by_end[t+HOUR].c != final)):
            skipped["mismatch"] += 1
            continue
        replay = model.probabilities(lab.features(bars))
        if not (isclose(p,replay[0],abs_tol=1e-9) and isclose(base,replay[4],abs_tol=1e-9)):
            skipped["mismatch"] += 1
            continue
        # Keep the original log values for the two predictions actually recorded.
        estimates.append((t, int(final>ref), (p,*replay[1:4],base)))
    return estimates, skipped


def review():
    first, last, records = regimes.read_log()
    print("\nLESSON 13  |  Read-only replay  |  through", watcher.clock(last), "EAT")
    due = max(0,(last-first)//HOUR + 1)
    print(f"Saved {len(records)}  |  no forecast {due-len(records)}")
    if not any(row[5] is not None for row in records):
        print("No scored forecasts yet. Keep the original watcher running.")
        return
    rows, candles = saved()
    bars = example_candles(candles)
    if any(r[0] > ANCHOR and r[5] is not None for r in records):
        try:
            fresh = data.latest()
        except regimes.FEED_ERRORS as exc:
            print("Public candles unavailable. Checking the saved window only.",exc)
        else:
            # A later window may be discontinuous. replay_log requires every input hour.
            # Preserve the archived segment. Exclude any overlapping revised candles.
            old = {q.end:q for q in bars}
            for q in fresh:
                if q.end in old and old[q.end] != q:
                    del old[q.end]
                else:
                    old[q.end] = q
            bars = list(old.values())
    matched, skipped = replay_log(frozen(rows), records, last, bars)
    print("Matched", len(matched), "|", " | ".join(f"{k} {v}" for k,v in skipped.items()))
    print("Only logistic and training up-rate were saved before the outcomes.")
    print("Tree methods are later reconstructions. This is not a forward test for them.")
    if matched:
        table(matched, "Matched scored hours only  |  pending and unmatched rows excluded")
        print("\nRecent matched starts. Each number is the probability of a higher close.")
        print("Start EAT        Logistic   Tree    Forest    Boost    Actual")
        for t,y,p in matched[-5:]:
            print(f"{local(t,'%d %b %H:%M')}  {p[0]:>8.2%}  {p[1]:>7.2%}  {p[2]:>7.2%}"
                  f"  {p[3]:>7.2%}    {'Higher' if y else 'Flat/lower'}")
    print("Read only. Unmatched hours are excluded from every method.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--explain",action="store_true",help="Trace a decision on saved prices.")
    modes.add_argument("--overfit",action="store_true",help="Check two depths on past and later rows.")
    modes.add_argument("--review",action="store_true",help="Replay scored Lesson 11 starts, read only.")
    args = parser.parse_args()
    if args.explain:
        explain()
    elif args.overfit:
        overfit()
    elif args.review:
        review()
    else:
        comparison()


if __name__ == "__main__":
    try:
        main()
    except regimes.FEED_ERRORS + (RuntimeError,sqlite3.Error) as exc:
        sys.exit("Could not complete Lesson 13. " + str(exc))
