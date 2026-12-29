"""Lesson 8. Test fixed rules on two chronological samples, then check the paper log.

Put this file beside v2.py and lesson7.py. No network calls, log writes or orders.
    python lesson8.py             # historical study and local paper check
    python lesson8.py --details   # include individual decisions
    python lesson8.py --review    # read just the local paper log
    python lesson8.py --study     # replay only, without opening the log
"""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import replace
import math
import re
import sqlite3
import sys
from pathlib import Path

sys.dont_write_bytecode = True
try:
    import strategy
    import lesson7
    from strategy import HOUR, RULES, DATA, local, context
    from paper_engine import Bar, Wallet, signal, validate, load_csv, backtest
except ImportError as exc:
    raise SystemExit("Save lesson8.py in CryptoBotV2 beside v2.py, strategy.py, "
                     "paper_engine.py and lesson7.py. " + str(exc)) from exc

ROOT = Path(__file__).resolve().parent
TARGET = 1798473600  # 28 Dec 2026 19:00 EAT, candle END
TEST_HOURS = 7 * 24
BASES = ("Original", "Trend only", "Range only", "V2")
EXTRAS = ("V2 + volume", "V2 skip doji")
RULE_NAMES = BASES + EXTRAS
# Extend the V2 file in memory. Kraken BTC/USD, timestamps at candle OPEN.
APPEND = (
    Bar(1798466400, 48582.5, 48620.2, 48263.8, 48482.2),
    Bar(1798470000, 48482.2, 48894.7, 48395.8, 48498.3),
)


def prices():
    bars = load_csv(DATA / "hourly.csv", HOUR)
    if len(bars) != 835 or bars[0].t != 1795460400 or bars[-1].t + HOUR != APPEND[0].t:
        raise ValueError("This frozen study requires the original V2 data/hourly.csv.")
    bars.extend(APPEND)
    validate(bars, HOUR, 837)
    vol = VOLUME.split()
    if len(vol) != len(bars):
        raise ValueError("Volume and candle counts differ.")
    candles = lesson7.parse_rows((b.t, b.o, b.h, b.l, b.c, v) for b, v in zip(bars, vol))
    if candles[-1].end != TARGET or candles[-73:-1] != lesson7.saved():
        raise ValueError("The closing hours differ from the original Lesson 7 history.")
    if (RULES.capital, RULES.fast, RULES.slow, RULES.fee, RULES.slip,
        strategy.MAX_SPIKE, lesson7.LOOKBACK, float(lesson7.VOLUME_FLAG)) != (
        1000, 10, 30, .008, .0005, 2, 20, 1.5):
        raise ValueError("The installed parameters differ from the published lessons.")
    return bars, candles


def replay(bars, candles, start, name, rules):
    """Simulate from start in cash, using the earlier bars only for indicators."""
    if name not in RULE_NAMES or len(bars) != len(candles) or not 0 < start < len(bars):
        raise ValueError("Invalid experiment.")
    w = Wallet.fresh(rules)
    events, choices, curve = [], [], []
    for i in range(start, len(bars)):
        b = bars[i]
        # Only closes before the next simulated open may drive its entry.
        sig = signal(bars[i-rules.warm:i], rules)
        if w.pos:
            reason = ("Drawdown halt" if w.halted else "Gap below stop" if b.o <= w.pos.stop
                      else "Cross down" if sig.down else None)
            if reason:
                events.append(w.sell(b.t, b.t, HOUR, b.o, reason, rules))
        elif sig.up and not w.halted and b.t >= w.eligible:
            ctx = context(bars, HOUR, i)
            info = lesson7.study(candles[i-31:i])
            if not info["crossed"] or info["bar"].end != b.t:
                raise ValueError("Signal timing differs between V2 and Lesson 7.")
            block = ctx.reason("V2" if name in EXTRAS else name)
            ratio = info["ratio"]
            if not block and name == "V2 + volume" and (
                    ratio is None or ratio < lesson7.VOLUME_FLAG):
                block = "volume"
            if not block and name == "V2 skip doji" and info["bar"].doji:
                block = "doji"
            if not block:
                fill = w.buy(b.t, b.t, b.o, sig, rules)
                if fill:
                    events.append(fill)
                else:
                    block = "size or stop"
            choices.append((b.t, block, ratio, info["bar"].doji))
        # Evaluate an existing stop before using the completed bar to trail it.
        if w.pos and b.l <= w.pos.stop:
            events.append(w.sell(b.t, b.t, HOUR, w.pos.stop, "Stop", rules))
        w.trail(b.c, signal(bars[i+1-rules.warm:i+1], rules), rules)
        if i == len(bars)-1 and w.pos:
            events.append(w.sell(b.t, b.t, HOUR, b.c, "End of test", rules))
        value, dd = w.mark(b.c, rules)
        curve.append((b.t, value, dd))
    trades = [ev for ev in events if ev["side"] == "SELL"]
    pnl = sum(t["pnl"] for t in trades)
    if not math.isclose(rules.capital + pnl, w.cash, rel_tol=0, abs_tol=1e-7):
        raise ValueError("Paper ledger did not reconcile.")
    # All four established rules must reproduce the published engine at every bar.
    if name in BASES:
        ref = strategy.run(bars, HOUR, name, rules, start)
        if ref["events"] != events or ref["history"] != curve:
            raise ValueError(f"{name} disagrees with V2. Discard this comparison.")
    if name == "Original":
        if backtest(bars, HOUR, rules, start=start)["events"] != events:
            raise ValueError("Original trades differ from the Lesson 1 engine.")
    return dict(name=name, pnl=pnl, fees=w.fees, dd=w.max_dd, count=len(trades),
                wins=sum(t["pnl"] > 0 for t in trades), curve=curve, choices=choices,
                trades=trades, events=events)


def evaluate(bars, candles, start):
    """Use identical candles and starting balances at every cost setting."""
    outputs = {}
    for multiplier in (1, 0, 2):
        rules = replace(RULES, fee=RULES.fee*multiplier, slip=RULES.slip*multiplier)
        outputs[multiplier] = {n: replay(bars, candles, start, n, rules) for n in RULE_NAMES}
    return outputs


def select(earlier):
    # Predefined four-rule shortlist. Ties at full precision go to the
    # first rule in BASES. Never use later returns to replace that choice.
    return max(BASES, key=lambda n: earlier[1][n]["pnl"])


def experiment():
    bars, candles = prices()
    cut = len(bars) - TEST_HOURS
    start = next(i for i in range(31, cut) if context(bars, HOUR, i) is not None)
    # Pass only the older sample to the selection step. No later candles exist here.
    older = evaluate(bars[:cut], candles[:cut], start)
    chosen = select(older)
    # Freeze that name. Start every later account flat with the same prior history.
    later = evaluate(bars, candles, cut)
    return older, later, chosen


def print_study(older, later, chosen, details=False):
    a = older[1]["Original"]["curve"]
    b = later[1]["Original"]["curve"]
    print("\nLESSON 8  |  BTC/USD  |  Historical replay in EAT  |  1,000 virtual USD per run")
    print(f"Earlier    {local(a[0][0])} to {local(a[-1][0]+HOUR)}   ({len(a)} hours)")
    print(f"Last week  {local(b[0][0])} to {local(b[-1][0]+HOUR)}   ({len(b)} hours)")
    print("Both periods start flat. Fees and slippage included in net USD.")
    print(f"\n{'Rule':<18}  {'Early net':>9} {'Trades':>6}  {'Week net':>9} {'Trades':>6} {'Week drop':>10}")
    for n in RULE_NAMES:
        first, second = older[1][n], later[1][n]
        print(f"{n:<18}  {first['pnl']:>+9.2f} {first['count']:>6}  "
              f"{second['pnl']:>+9.2f} {second['count']:>6} {second['dd']:>10.2%}")
    ties = [k for k in BASES if older[1][k]["pnl"] == older[1][chosen]["pnl"]]
    if len(ties) > 1:
        print("\nTop earlier tie among the four base rules  | ", " and ".join(ties))
    print("Earlier selection by net, then fixed order  | ", chosen)
    print(f"Final week for that choice  |  USD {later[1][chosen]['pnl']:+.2f}")
    print("Staying in cash returned 0.00 in each period. Zero trades give no win-rate evidence.")
    print("This history was used before. Treat it as practice and keep the paper settings fixed.")
    if not details:
        return
    print("\nFINAL WEEK  |  Replayed net USD at each cost setting")
    print(f"{'Rule':<18} {'No costs':>10} {'Default':>10} {'Double':>10} {'Default fees':>14}")
    for name in RULE_NAMES:
        print(f"{name:<18} " + " ".join(
            f"{later[k][name]['pnl']:>+10.2f}" for k in (0, 1, 2)) +
            f" {later[1][name]['fees']:>14.2f}")
    print("\nFINAL WEEK  |  Entry decisions by rule  |  EAT")
    print("Net is per completed trade in its own account. A dash means no eligible event.")
    rows = later[1]
    times = sorted({t for r in rows.values() for t, *_ in r["choices"]})
    for t in times:
        print(local(t))
        for name, result in rows.items():
            decisions = {d[0]: d for d in result["choices"]}
            fills = {e["opened"]: e["pnl"] for e in result["trades"]}
            if t not in decisions:
                text = "-"
            elif t in fills:
                text = f"Trade  {fills[t]:+.2f} USD"
            else:
                text = "Skip   " + decisions[t][1]
            print(f"  {name:<18} {text}")


def inspect(path):
    """Read the paired V2 accounts in one short, read-only SQLite snapshot."""
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        # Only the first accepted observation within the target hour can see its change.
        prev = db.execute("SELECT max(t) FROM observations WHERE t < ?", (TARGET,)).fetchone()[0]
        first = db.execute("SELECT min(t) FROM observations WHERE t>=? AND t<?",
                           (TARGET, TARGET+HOUR)).fetchone()[0]
        pair = [dict(r) for r in db.execute(
            "SELECT * FROM observations WHERE t=? ORDER BY account", (first,))]
        last = db.execute("SELECT max(t) FROM observations").fetchone()[0]
        latest = [dict(r) for r in db.execute(
            "SELECT * FROM observations WHERE t=? ORDER BY account", (last,))]
        counts = db.execute("""WITH steps AS (
            SELECT t, lag(t) OVER (ORDER BY t) prev FROM observations WHERE account='Original')
            SELECT count(*), count(CASE WHEN t-prev<=180 AND t/3600>prev/3600 THEN 1 END),
            count(CASE WHEN t-prev>180 THEN 1 END) FROM steps""").fetchone()
        records = dict(previous=prev, first=first, pair=pair, last=last,
                       latest=latest, counts=tuple(counts))
    for group in (pair, latest):
        if group and ([r["account"] for r in group] != ["Original", "V2"] or
                      any(group[0][k] != group[1][k] for k in
                          ("bid", "ask", "hourly_fast", "hourly_slow", "higher_close"))):
            raise ValueError("Missing or inconsistent account rows. Check the V2 run name.")
    return records


def print_review(path):
    print("\nPAPER LOG  |  Local V2 observations, read only  |  EAT")
    data = inspect(path)
    if not data or data["last"] is None:
        print("No paired observations found at", path)
        print("Check the V2 folder and the --session and --run names.")
        return
    n, closes, gaps = data["counts"]
    fmt = "%d %b %Y %H:%M:%S"
    print(f"Last saved quote {local(data['last'],fmt)}  |  {n} quotes, {closes} checked closes, {gaps} gaps over 3 min")
    print("Last saved equity  |  " + "  |  ".join(
        f"{r['account']} USD {r['equity']:,.2f}" for r in data["latest"]))
    t, prev = data["first"], data["previous"]
    print("Checkpoint", local(TARGET))
    if t is None:
        print("No accepted observation in the 19:00-20:00 hour. That close is unverified.")
        return
    if prev is None:
        print("The run started after the boundary. Its first quote cannot check a cross.")
    elif t-prev > 180:
        print(f"Gap of {t-prev} seconds across the boundary. This was not a continuous check.")
    elif any(r["higher_close"] != TARGET for r in data["pair"]):
        print("Logged four-hour timestamp differs from the expected close. Check this run.")
    else:
        print("Continuous close confirmed. Four-hour data updated through 19:00 EAT.")
    print("First quote in that hour", local(t, fmt))
    for row in data["pair"]:
        print(f"  {row['account']:<10} {row['action']:<6} {row['reason']}")


def safe_name(s):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", s):
        raise argparse.ArgumentTypeError("Use a valid local V2 name.")
    return s


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--review", action="store_true", help="Only check the saved V2 log.")
    mode.add_argument("--study", action="store_true", help="Only run the frozen study.")
    parser.add_argument("--details", action="store_true", help="Show costs and final-week decisions.")
    parser.add_argument("--session", default="first", type=safe_name, help="Lesson 3 session name.")
    parser.add_argument("--run", default="first", type=safe_name, help="V2 run name.")
    args = parser.parse_args()
    if args.review and args.details:
        parser.error("--details requires the historical study.")
    if not args.review:
        print_study(*experiment(), details=args.details)
    if not args.study:
        print_review(ROOT / "output" / args.session / args.run / "paper.sqlite3")

# Hourly BTC volume ordered by UTC start time, aligned with the 837 OHLC rows.
# Kraken public OHLC, BTC/USD, 60 minutes. The forming candle was discarded.
VOLUME = """
531.57939863 269.33673224 150.21399678 89.97953600 90.12256274 89.02335927 184.35854503 267.81103117
350.04089626 153.47176596 122.06302722 61.14628983 43.35497763 138.99738214 137.88208748 136.94597386
135.27997673 105.43256967 169.49594525 299.15097372 265.19997595 405.71213605 349.28457481 214.38263882
172.27835251 434.95250083 102.70265892 69.25217147 66.57999376 303.09363905 269.25976094 179.17175763
61.18594236 69.28554840 64.07993766 46.21427801 181.63311241 139.89522985 118.28588431 442.95127187
228.59814862 139.21845053 460.79484615 742.47453764 661.66199940 414.13854251 733.53173312 214.10765322
278.07907376 248.59503125 145.43707324 485.17275601 343.50893101 482.31581119 226.29434818 148.50946677
63.56028228 105.00585704 48.23299641 150.18173864 83.63055270 101.55426758 65.18997272 75.14187038
62.55136207 92.78988090 46.89653476 110.80525111 286.53254556 64.23637333 50.96550485 72.55109265
44.19565590 56.86221972 86.36018970 69.13429046 82.09383483 45.32158943 66.79115001 312.32026777
161.43171777 70.23689449 108.65716534 80.94024267 80.28836933 137.18823770 78.68196037 51.12796195
59.25327008 42.99131386 76.89666760 740.66216473 883.24186556 830.04800673 378.22871563 131.39583935
102.27600881 99.09746147 74.24774780 135.10352913 213.54908228 152.17816406 134.53429244 53.46280874
33.81644469 20.50177800 303.65489721 48.10176300 405.99359390 63.13676702 32.60080663 103.58150166
96.34080718 124.53757694 135.04215203 68.83308834 100.03218987 118.57973169 108.79001540 47.64541625
88.85183746 51.14815803 34.48948676 30.53558851 49.19216524 60.94891755 128.35826136 58.07124682
25.94253900 46.33616434 87.83552664 54.22314681 23.44191638 266.30308300 101.03054312 170.62881527
135.91240653 115.27155645 319.10076856 245.27746070 156.15457775 81.86696984 199.74882461 437.60789690
97.42656054 47.70642787 534.39868743 241.38868213 333.50490809 344.24490480 111.42588147 168.18693633
168.95374594 38.82545952 209.09307014 86.08094112 130.46786784 403.44391288 171.32356187 121.16301866
117.94689580 284.17834973 193.18235814 352.18729445 329.45463079 252.83368483 261.68310787 366.55054083
332.86420039 768.89946878 445.08134888 578.77945055 349.34867624 253.09042078 122.58466890 542.74033809
234.23520558 197.99044634 139.52414827 111.37488742 95.04342186 141.93764835 167.33782264 175.90706964
148.04049698 154.93889493 254.10233365 545.73740773 301.19352049 202.79530506 109.86194600 304.12263861
195.32967611 146.68816159 192.01110247 246.55660615 113.37676951 108.13878063 56.03206860 91.40677667
165.76692546 125.34184050 65.48561411 49.21094848 52.12951136 232.62304461 137.79264783 93.11035124
96.57368105 163.95393959 97.67073959 322.41557585 166.49792261 207.32654585 259.10405423 102.12449392
109.54926364 132.99701046 116.04783299 105.32520053 525.05967345 422.30113423 118.01202843 76.18905637
76.07636857 225.87455431 1045.80032360 1232.93991859 669.19676057 612.90019062 2191.91128460 960.12960504
919.58140248 1849.08506050 1459.71696713 1773.63732338 1610.33322876 816.02903934 648.44341611 901.58814827
652.17300282 1166.50342180 1400.97712757 399.20915752 486.13918594 336.17191667 356.19174993 441.64046668
373.65591743 347.02292350 284.66787552 445.20297893 960.08155969 808.28235930 376.54485718 597.06370312
242.73331467 572.28756176 476.48630742 553.32531164 510.26035511 594.96344728 560.40098107 1891.68024805
1173.25253833 2985.05876536 1202.09865976 2287.89649633 2860.21035313 1442.90982337 1344.54771458 1562.18909569
671.68215056 522.31378739 634.50471630 380.40961490 571.52064884 407.79915268 477.66268067 1741.71605795
940.42778724 1381.18310414 1638.57357947 1026.16302610 1084.21638167 1006.13607595 1899.45640984 547.93728538
1094.39434119 450.77378662 474.35987844 305.19825019 975.13791365 330.11736998 316.08110223 281.57406294
784.48403370 308.10689757 362.84167696 307.07339836 764.39662249 149.27726505 337.48911739 404.01433743
403.45421067 1404.69508590 736.68155441 394.35045723 655.28804735 436.51355904 477.88956613 670.39731001
247.89083080 303.91654412 230.03630731 525.74049117 298.59086082 202.49278877 264.53487832 450.23276530
208.45558088 215.45242950 439.48687787 684.60249300 379.61101794 387.02384449 549.56582618 348.62566751
309.45861100 441.80774251 431.53677636 1127.34914912 967.80397273 740.39735324 602.71068216 670.80421444
284.56731600 371.17906532 221.61197170 304.03397913 611.22713647 296.48812408 272.86241777 219.13974884
235.47099626 257.30418031 716.68236598 128.36401222 84.86978119 214.46961021 183.62880043 131.32892741
133.13617738 184.90070770 172.64312754 433.59139305 532.41761082 646.74273653 500.22120447 620.67282969
326.09776185 286.91643225 159.67478629 111.57472823 263.90618880 58.32119521 105.67625808 173.64314048
169.86926444 69.94705962 100.26225675 80.83888392 376.03840227 167.04741049 108.66426064 350.02847175
121.86964386 401.88618045 353.80539339 1023.86281343 703.37992650 441.28987815 534.19514044 232.30607366
1445.95668240 761.82792674 443.32475278 192.37110779 157.53081673 189.62265344 367.94585202 212.49286223
109.30265427 136.88130537 151.70419497 83.67346637 108.59508034 394.08722940 206.63379441 105.88778949
165.15395405 85.29775319 430.89258494 310.45186375 616.50280692 455.39929275 243.44530910 271.32250296
194.21042108 231.76040563 178.62855552 267.80554664 341.66621619 268.39783301 101.68743257 236.32891431
579.76189690 176.94027802 105.04171175 129.47253261 188.53508490 175.37496045 110.31302611 108.59355549
73.74037355 65.72069311 169.84074948 591.96730642 660.46363724 317.72779721 294.40539287 221.39492856
162.36089243 211.87597911 120.14712169 172.25171139 135.07491505 423.24442761 224.86284750 165.89948558
278.49790656 376.52714021 80.82274610 57.65734105 58.31553408 70.91846321 114.66074797 38.61735996
84.74256685 117.99388159 274.66323034 141.02109640 105.57402582 159.18931815 179.25670786 153.78429957
109.68660538 89.26964717 113.37484563 117.21895578 214.78003168 67.19478586 72.35406077 45.19177913
44.84975836 27.10706178 479.37291923 89.03814113 110.62806635 50.28656837 53.05783818 131.78699935
68.36922466 73.12173417 94.94331488 103.08721201 117.11256787 117.26684202 108.13766953 159.07938752
85.62413655 60.61004832 49.44547853 89.80283238 117.71868383 102.60860967 213.51397631 155.18465936
113.70314602 52.23090922 51.12580756 107.43383268 72.98398990 118.63109389 368.01974236 48.64481534
107.06187161 143.09965583 146.39646790 276.87166007 280.07636188 352.72805217 312.49868615 290.87375833
147.57409358 239.06696492 496.42831091 815.88733422 580.14930119 299.18965984 160.15832003 155.87417867
194.06568044 746.43122722 466.58441476 630.78931965 528.61243191 192.49492952 179.04949789 295.39772923
146.28747252 251.08357362 201.47937205 583.48690588 405.44574722 247.12999946 228.69562313 515.59422491
351.20071637 321.09941429 379.64983913 420.33239332 567.95818532 279.88064799 137.89224992 127.05707142
61.46985584 164.61287489 133.97435794 177.59289157 285.00395390 85.62902568 443.41914191 131.38433839
123.18269648 150.09554898 222.76057595 395.64373781 634.85389280 538.21243379 341.95243301 632.68949888
320.57828041 262.21096786 272.85726006 388.84853935 134.33150170 291.30754612 475.36873161 147.66711662
233.97869089 110.10762347 115.01350171 163.35964998 119.14481208 132.06832866 142.32962827 303.26672710
180.77998919 190.25914878 185.62596051 499.99860105 419.14788578 196.60776098 582.04320558 298.12066588
221.41715099 193.17115642 194.10687497 272.29959299 591.53879960 324.58804928 142.63886299 490.49543351
231.92575069 111.45033551 127.43479934 100.99307640 73.46948325 102.55824978 120.95974227 211.92055251
206.18966971 141.79399614 370.73234339 581.10352042 429.18432885 318.37423340 277.67542400 272.51856861
253.34517032 144.91252331 290.33425868 194.67417357 81.76578122 244.45772224 812.69855406 176.26736315
156.89105791 60.82197509 109.40867300 105.45871077 127.44797189 166.43366285 25.73068859 43.66643628
72.65494302 95.66445829 67.06171922 47.01633048 135.87567758 284.08799167 282.79147102 130.38157937
109.43909773 43.36142876 155.75031979 118.14608741 46.03834757 92.29944683 24.49277536 73.63260461
192.44597608 37.86470403 95.69932730 51.78387401 44.68165485 38.57634232 97.03280038 54.59722461
41.46871923 63.57781443 409.56097915 519.62893389 112.59666405 144.84496317 146.27125081 122.51429282
101.87526730 98.10860304 206.22136857 308.04429882 241.61178846 118.88582626 117.18470280 170.41612860
129.09651818 231.72584378 68.45371148 95.08863629 55.81800675 202.62877775 262.96486242 150.26866684
195.44200532 106.89758905 146.33817921 572.41455852 365.59003091 324.49077419 219.28983892 197.73713489
130.47907241 260.65985418 137.15337111 192.12354632 107.97563174 198.66872827 166.23069662 189.04710509
289.82750299 192.99879648 275.94861393 199.64075249 146.29766083 297.22839984 219.00665845 113.83675512
93.32308679 151.46257264 102.96026488 204.47926981 289.51483998 183.25021466 331.14564053 165.00410818
220.83849847 876.37294036 1070.13885129 1749.06688157 637.11042959 271.05352118 224.87719620 467.46711963
123.20617855 83.16939523 145.14367919 58.96154780 67.57831940 51.50225383 76.26765130 111.02783261
61.90574321 55.13878601 137.64858211 544.93988321 354.95442055 135.54376764 253.69046982 107.08327622
115.26630801 485.74760185 158.49796225 114.45053396 59.34320796 76.79182659 74.05244778 66.67121361
51.06744601 59.35521222 222.07334592 167.01118288 94.60894764 130.82090131 106.52760666 89.09307608
119.77591965 114.88558670 242.90812850 426.07166365 1624.89524545 414.27404353 375.00667564 506.44322616
228.40623217 181.92974551 167.27998599 455.88003502 121.04486881 76.80164943 275.40949800 175.21631877
149.68172501 79.55370223 117.85580322 110.06401844 463.18301596 367.24793531 1251.64775771 877.32302659
510.26836502 166.72696130 448.34452242 241.31434232 309.59990468 102.43740128 114.67522534 142.06277976
213.23189082 99.52017235 427.50341252 709.87961458 124.50079958 145.23466373 98.75716878 388.69431973
472.20086278 213.27999899 84.44932354 137.49554481 209.35991049 96.40093557 90.90572223 249.42379182
47.71828051 58.52595014 80.98064978 66.85984605 79.23184143 114.86480831 240.98578012 137.15578608
60.60534087 60.96680160 93.30363802 142.42083204 82.57690413 72.73643262 124.31681701 164.65854530
105.89353053 132.73314481 41.08882493 26.18318331 102.36312789 79.36737917 87.91918013 74.38166358
185.65336348 128.70669743 343.74260242 128.18276533 102.59625988 76.54256010 251.94590735 183.02377318
65.48139648 283.02997370 220.73654785 110.39959190 669.36664251 152.41937847 338.73832289 242.23577083
78.02145252 140.65405501 41.85081996 120.28428366 358.50370142 282.09971526 78.51268330 84.63571260
131.43537325 55.52355747 309.23045693 275.79181681 240.54410589
"""

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sqlite3.Error, ArithmeticError, IndexError, KeyError) as exc:
        sys.exit(f"Lesson 8 could not complete this check. {exc}")
