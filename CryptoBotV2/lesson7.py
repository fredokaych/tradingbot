"""Lesson 7 | BTC/USD candlesticks and trading volume, in East Africa Time.

Save beside v2.py in CryptoBotV2. Python 3.10+ and the standard library.
    python lesson7.py
    python lesson7.py --examples
    python lesson7.py --at "2026-12-28 04:00"
    python lesson7.py --latest
The first three modes are offline. The last uses the public feed from V2.
The script reads no paper accounts. It places no orders and saves no state.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, InvalidOperation
from http.client import HTTPException
import sys
import time

sys.dont_write_bytecode = True
HOUR = 3600
EAT = timezone(timedelta(hours=3))
LOOKBACK = 20
VOLUME_FLAG = D("1.5")
EXAMPLES = ("2026-12-28 18:00", "2026-12-28 04:00", "2026-12-28 10:00",
            "2026-12-27 21:00", "2026-12-28 14:00")


@dataclass(frozen=True)
class Candle:
    start: int
    o: D
    h: D
    low: D
    c: D
    volume: D

    @property
    def end(self):
        return self.start + HOUR

    @property
    def body(self):
        return abs(self.c - self.o)

    @property
    def span(self):
        return self.h - self.low

    @property
    def lower(self):
        return min(self.o, self.c) - self.low

    @property
    def upper(self):
        return self.h - max(self.o, self.c)

    @property
    def doji(self):
        return self.span > 0 and self.body * 10 <= self.span


def stamp(t):
    return datetime.fromtimestamp(t, EAT).strftime("%Y-%m-%d %H:%M")


def parse_rows(rows):
    out = []
    for t, o, h, low, c, volume in rows:
        b = Candle(int(t), *(D(str(x)) for x in (o, h, low, c, volume)))
        values = (b.o, b.h, b.low, b.c, b.volume)
        if not all(v.is_finite() for v in values):
            raise ValueError("Invalid price or volume.")
        if (b.start <= 0 or b.start % HOUR or (out and b.start != out[-1].end)
                or b.volume < 0 or not 0 < b.low <= min(b.o, b.c) <= max(b.o, b.c) <= b.h):
            raise ValueError("Missing hour or invalid OHLCV data.")
        out.append(b)
    if len(out) < 31:
        raise ValueError("Need at least 31 completed hours.")
    return out


def saved():
    return parse_rows(line.split(",") for line in SAMPLE.strip().splitlines())


def latest():
    try:
        import feed  # Original V2 module. Requests only the public hourly endpoint.
    except ImportError as exc:
        raise ValueError("For --latest, put lesson7.py beside v2.py and feed.py.") from exc
    payload = feed.public(feed.RESOURCE)
    now = int(time.time())
    feed.completed(payload, HOUR, now, 31)  # Check market, clock, final hour and continuity.
    # Kraken returns a final candle still in progress. Never use it in the study.
    rows = feed.payload(payload)[:-1]
    result = parse_rows((r[0], r[1], r[2], r[3], r[4], r[6]) for r in rows)
    if result[-1].end != int(time.time()) // HOUR * HOUR:
        raise ValueError("Hour changed while checking the feed. Retry after the close.")
    return result


def ending_at(bars, when):
    target = int(datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=EAT).timestamp())
    if target % HOUR or not bars[30].end <= target <= bars[-1].end:
        raise ValueError(f"Choose a whole-hour close from {stamp(bars[30].end)} "
                         f"to {stamp(bars[-1].end)} EAT.")
    return [b for b in bars if b.end <= target]


def patterns(bars):
    """Classroom definitions. A shape alone is not a forecast."""
    b, p = bars[-1], bars[-2]
    if b.span == 0:
        return ["Flat candle"]
    if b.doji:
        return ["Doji"]
    labels = []
    if b.lower >= 2*b.body and 10*b.upper <= b.span:
        decline = bars[-4].c > bars[-3].c > p.c
        labels.append("Hammer candidate" if decline else "Hammer shape without prior decline")
    # At least one edge must extend beyond the previous body. Ignore wicks.
    opposite = (b.c - b.o) * (p.c - p.o) < 0
    covers = min(b.o, b.c) <= min(p.o, p.c) and max(b.o, b.c) >= max(p.o, p.c)
    if opposite and covers and b.body > p.body and not p.doji:
        labels.append("Bullish engulfing shape" if b.c > b.o else "Bearish engulfing shape")
    return labels or ["No named pattern"]


def study(bars):
    if len(bars) < 31:
        raise ValueError("Need 31 hours to compare two SMA readings.")
    b = bars[-1]
    # The hour under study must not contribute to its own comparison average.
    mean = sum(x.volume for x in bars[-LOOKBACK-1:-1]) / LOOKBACK
    ratio = b.volume / mean if mean > 0 else None
    closes = [bar.c for bar in bars]
    def average(data, n):
        return sum(data[-n:]) / n
    fast, slow = average(closes, 10), average(closes, 30)
    crossed = average(closes[:-1], 10) <= average(closes[:-1], 30) and fast > slow
    return dict(bar=b, mean=mean, ratio=ratio, names=patterns(bars),
                fast=fast, slow=slow, crossed=crossed)


def show(summary, origin, brief=False):
    b = summary["bar"]
    names = " + ".join(summary["names"])
    ratio = summary["ratio"]
    ratio_text = "undefined" if ratio is None else f"{ratio:.3f}x"
    if brief:
        print(f"{stamp(b.end)}  {names:<32} {ratio_text:>12}")
        return
    direction = "Down" if b.c < b.o else "Up" if b.c > b.o else "Unchanged"
    print(f"\nLESSON 7  |  BTC/USD  |  {origin}  |  Ended {stamp(b.end)} EAT")
    print(f"Open {b.o:,.2f}   High {b.h:,.2f}   Low {b.low:,.2f}   Close {b.c:,.2f}")
    print(f"{direction}   Change {b.c-b.o:+,.2f} USD   Range {b.span:,.2f} USD")
    for title, val in (("Upper wick", b.upper), ("Body", b.body), ("Lower wick", b.lower)):
        pct = f"{100 * val / b.span:5.1f}%" if b.span else "n/a"
        print(f"{title:<12} {val:9,.2f} USD   {pct} of range")
    print("Pattern    |", names)
    if b.body:
        print(f"Lower wick / body   {b.lower/b.body:.2f}x")
    if b.lower >= 2*b.body and not b.doji and 10*b.upper > b.span:
        print("Hammer test | Upper wick exceeds 10% of the range.")
    print(f"\nKraken volume    {b.volume:,.2f} BTC")
    print(f"Prior 20h mean   {summary['mean']:,.2f} BTC per hour")
    print("Relative volume ", ratio_text)
    if ratio is None:
        print("No volume comparison available because the average is zero.")
    else:
        status = "met" if ratio >= VOLUME_FLAG else "not met"
        print(f"Activity flag   {VOLUME_FLAG}x threshold {status}")
    print(f"\nHourly SMA 10 / 30    {summary['fast']:,.2f} / {summary['slow']:,.2f}")
    print("Fresh upward cross   ", "YES" if summary["crossed"] else "NO")
    print("Observation only. V2 keeps its existing rules. No accounts or orders.")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--latest", action="store_true", help="Fetch the latest completed hour once.")
    group.add_argument("--at", metavar="YYYY-MM-DD HH:00", help="Use a saved EAT closing time.")
    group.add_argument("--examples", action="store_true", help="Compare the five guide examples.")
    args = parser.parse_args()
    bars = latest() if args.latest else saved()
    if args.examples:
        print("Close in EAT      Pattern                           Volume / mean")
        for date in EXAMPLES:
            show(study(ending_at(bars, date)), "Saved", True)
        return
    if args.at:
        bars = ending_at(bars, args.at)
    show(study(bars), "Kraken public feed" if args.latest else "Saved exercise")


# Saved public BTC/USD hourly rows. UTC start, open, high, low, close, BTC volume.
# https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=60
SAMPLE = """
1798210800,49446.7,49499.8,49105.0,49432.0,309.59990468
1798214400,49432.0,49568.2,49312.3,49518.3,102.43740128
1798218000,49518.3,49529.8,49260.0,49367.8,114.67522534
1798221600,49367.8,49507.1,49313.6,49463.9,142.06277976
1798225200,49463.9,49499.2,49338.3,49420.9,213.23189082
1798228800,49421.0,49463.2,49245.3,49362.2,99.52017235
1798232400,49362.2,50023.8,49362.2,49790.3,427.50341252
1798236000,49790.2,51340.0,49623.1,49911.3,709.87961458
1798239600,49896.5,50064.3,49808.1,49864.7,124.50079958
1798243200,49864.8,50007.2,49674.7,49872.6,145.23466373
1798246800,49876.3,50044.1,49755.0,49968.8,98.75716878
1798250400,49968.9,50085.4,49430.1,49499.5,388.69431973
1798254000,49494.7,49570.0,48735.8,48981.0,472.20086278
1798257600,48981.0,49065.2,48709.4,49052.6,213.27999899
1798261200,49052.6,49088.8,48869.5,48967.7,84.44932354
1798264800,48967.8,49022.4,48883.5,48927.3,137.49554481
1798268400,48927.6,49236.6,48885.7,49193.9,209.35991049
1798272000,49194.0,49275.5,49043.4,49095.5,96.40093557
1798275600,49095.6,49153.7,48750.0,48800.5,90.90572223
1798279200,48800.5,49399.0,48627.7,49337.3,249.42379182
1798282800,49337.4,49395.5,49182.3,49240.1,47.71828051
1798286400,49240.1,49314.0,49140.6,49209.2,58.52595014
1798290000,49209.4,49489.7,49209.4,49407.8,80.98064978
1798293600,49407.8,49500.0,49260.8,49289.3,66.85984605
1798297200,49289.4,49415.9,49256.8,49334.9,79.23184143
1798300800,49335.0,49392.1,49228.8,49317.4,114.86480831
1798304400,49317.5,49407.5,49310.2,49338.6,240.98578012
1798308000,49338.6,49687.3,49338.6,49587.7,137.15578608
1798311600,49587.7,49587.7,49348.7,49457.6,60.60534087
1798315200,49457.6,49457.6,49280.3,49402.8,60.96680160
1798318800,49402.8,49403.6,49081.9,49187.7,93.30363802
1798322400,49187.7,49378.1,48908.4,49222.5,142.42083204
1798326000,49222.5,49319.6,49198.2,49298.1,82.57690413
1798329600,49298.1,49419.7,49188.5,49191.5,72.73643262
1798333200,49191.6,49313.3,49130.3,49245.3,124.31681701
1798336800,49245.3,49380.0,49100.5,49177.3,164.65854530
1798340400,49177.3,49296.6,49104.3,49258.2,105.89353053
1798344000,49258.3,49379.8,49135.3,49153.6,132.73314481
1798347600,49153.6,49263.8,49141.3,49210.6,41.08882493
1798351200,49210.7,49322.1,49175.8,49288.0,26.18318331
1798354800,49287.3,49627.0,49287.3,49566.6,102.36312789
1798358400,49567.7,49849.9,49506.2,49722.6,79.36737917
1798362000,49722.6,49898.7,49635.3,49638.6,87.91918013
1798365600,49638.6,49833.9,49533.2,49748.3,74.38166358
1798369200,49748.3,50162.3,49689.3,49979.3,185.65336348
1798372800,49978.3,49986.7,49633.6,49760.3,128.70669743
1798376400,49760.3,49866.6,49246.0,49561.5,343.74260242
1798380000,49561.5,50100.2,49544.4,49804.1,128.18276533
1798383600,49804.1,49953.3,49735.3,49894.6,102.59625988
1798387200,49894.7,50000.0,49811.2,49856.5,76.54256010
1798390800,49856.5,50355.5,49833.0,50151.9,251.94590735
1798394400,50151.9,50287.1,50047.6,50172.2,183.02377318
1798398000,50172.2,50264.7,50091.3,50156.4,65.48139648
1798401600,50156.4,50275.5,49645.2,49742.9,283.02997370
1798405200,49725.9,49843.2,49431.7,49624.0,220.73654785
1798408800,49624.1,49888.0,49321.7,49536.7,110.39959190
1798412400,49536.7,49621.7,48900.8,49244.1,669.36664251
1798416000,49244.1,49263.7,49004.3,49181.3,152.41937847
1798419600,49181.4,49425.5,48718.2,48771.4,338.73832289
1798423200,48771.5,48825.0,48410.2,48481.0,242.23577083
1798426800,48481.1,48600.9,48404.4,48556.3,78.02145252
1798430400,48556.3,48564.3,48195.6,48300.0,140.65405501
1798434000,48300.0,48397.8,48175.2,48366.8,41.85081996
1798437600,48366.8,48423.5,48068.8,48351.0,120.28428366
1798441200,48351.0,48450.7,47647.3,47972.8,358.50370142
1798444800,47972.9,48323.0,47872.8,48176.4,282.09971526
1798448400,48176.5,48381.1,48109.5,48284.7,78.51268330
1798452000,48284.7,48318.0,48105.3,48155.6,84.63571260
1798455600,48154.9,48419.3,48057.2,48105.0,131.43537325
1798459200,48105.0,48326.2,48066.6,48280.1,55.52355747
1798462800,48283.6,48934.6,48239.5,48587.2,309.23045693
1798466400,48582.5,48620.2,48263.8,48482.2,275.79181681
"""

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, IndexError, HTTPException,
            InvalidOperation, OverflowError) as err:
        sys.exit(f"Could not finish the observation. {err}\n"
                 "Run python lesson7.py to use the offline example.")
