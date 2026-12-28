"""Lesson 4. Hourly decisions, EMA and MACD. Put this file next to bot.py.
Run python lesson4.py. Offline. Reads only the original local paper logs and data.
New outputs go into a separate dated directory under runs/lesson4.
"""
from __future__ import annotations
import csv
import math
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import fmean

try:
    from engine import Rules, Wallet, signal, backtest, load_csv, validate
except ImportError:
    sys.exit("Save lesson4.py in the extracted CryptoPracticeBot folder beside bot.py and engine.py.")

ROOT = Path(__file__).resolve().parent
EAT = timezone(timedelta(hours=3))
NAMES = ("SMA", "EMA", "MACD")
# MACD has a first valid signal after 26 + 9 - 1 = 34 closes.
# We need two successive pairs to identify a crossing, so trade from bar 36.
WARM = 35

# Additional BTC/USD hourly closes from the saved Lesson 2 Kraken CSV.
# They follow the final candle of the original hourly file, ending at 22:00 EAT
# on 23 December. Used only for the walk-through, never the performance tables.
EXTENSION = (
    47031.5, 47139.7, 46913.2, 47011.4, 47004.6, 46971.6, 47059.1,
    47114.7, 47112.2, 47140.4, 47687.5, 47573.8, 47757.9, 48029.3,
    48197.6, 48178.5, 48271.2, 48448.2, 48539.8, 48999.6, 49337.7
)

def stamp(t):
    return datetime.fromtimestamp(t, EAT).strftime("%Y-%m-%d %H:%M")

def ema(values, n):
    """Seed each EMA with the first n observations' mean. Use no future values."""
    if n < 1:
        raise ValueError("Period must be positive.")
    result = [None] * len(values)
    if len(values) < n:
        return result
    avg = fmean(values[:n])
    result[n-1] = avg
    for i in range(n, len(values)):
        avg += (2/(n+1))*(values[i] - avg)
        result[i] = avg
    return result

def sma(values, n):
    return [fmean(values[i+1-n:i+1]) if i+1 >= n else None for i in range(len(values))]

def pairs(c):
    short, long = ema(c, 12), ema(c, 26)
    macd = [x-y if y is not None else None for x,y in zip(short, long)]
    macd_signal = [None]*min(25,len(c)) + ema(macd[25:],9)
    return {"SMA": (sma(c,10),sma(c,30)), "EMA": (ema(c,10),ema(c,30)),
            "MACD": (macd,macd_signal)}

def crossed(a,b,i):
    if i < 1 or None in (a[i-1],b[i-1],a[i],b[i]):
        return False
    return a[i-1] <= b[i-1] and a[i] > b[i]

def explain_logs():
    """Only show decisions at fresh closes, not repeat quotes of the same candle."""
    print("\n1. ORIGINAL PAPER LOGS (read only, EAT)")
    paths = sorted((ROOT/"runs").glob("paper_*.sqlite3"))
    if not paths:
        print("No original logs found. The historical example below runs independently.")
    for p in paths:
        print(p.stem)
        try:
            with closing(sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True,timeout=4)) as db:
                db.execute("PRAGMA query_only=ON")
                # The stored candle is the start time of the last completed bar.
                step = int(p.stem.rsplit("_",1)[1])*60
                if step not in (3600,86400):
                    raise ValueError("Unexpected candle length")
                rows=db.execute("SELECT t,candle,fast,slow,action FROM log ORDER BY t")
                prev=None
                n=checks=gaps=ups=0
                latest=[]
                for t,candle,fast,slow,action in rows:
                    n+=1
                    if prev:
                        if t-prev[0]>180 or candle-prev[1]>step:
                            gaps+=1
                        elif candle-prev[1]==step:
                            checks+=1
                            up=prev[2]<=prev[3] and fast>slow
                            ups+=int(up)
                            latest.append(f"  {stamp(candle+step)} | SMA10 {prev[2]:.2f} -> {fast:.2f}"
                                          f" | SMA30 {prev[3]:.2f} -> {slow:.2f}"
                                          f" | {'New up cross' if up else 'No up cross'} | {action}")
                            latest=latest[-5:]
                    prev=(t,candle,fast,slow)
                print(f"  Quotes {n} | Uninterrupted closes {checks} | Up crosses {ups} | Gaps {gaps}")
                if not latest:
                    print("  No uninterrupted close to evaluate. The first quote only starts monitoring.")
                for line in latest:
                    print(line)
        except (sqlite3.Error,ValueError,TypeError) as ex:
            print("  Unable to read this log:",ex)

def lesson_example(bars):
    """Return each hourly close on the morning and afternoon of the case study."""
    if bars[-1].t!=1798048800 or not math.isclose(bars[-1].c,46866.1):
        raise ValueError("Use the original hourly data from the first ZIP for this example.")
    prices=[b.c for b in bars]+list(EXTENSION)
    curves=pairs(prices)
    rows=[]
    for i in range(len(bars),len(prices)):
        t=bars[-1].t+(i-len(bars)+2)*3600
        row=[stamp(t),prices[i]]
        for k in NAMES:
            a,b=curves[k]
            row += [round(a[i],5), round(b[i],5), "UP" if crossed(a,b,i) else "WAIT"]
        rows.append(row)
    return rows

def trial(bars, step, name, r, lines):
    """Only change the entry signal. All exits and risk checks use the v1 rules."""
    w=Wallet.fresh(r)
    events=[]
    equity=[]
    a,b=lines[name]
    for i in range(WARM,len(bars)):
        bar=bars[i]
        t=bar.t
        # The signal was known at the previous close. No look-ahead at this bar.
        original=signal(bars[i-r.warm:i],r)
        sig=replace(original,up=crossed(a,b,i-1))
        if w.pos:
            reason=("Drawdown halt" if w.halted else "Gap below stop" if bar.o<=w.pos.stop
                    else "Cross down" if original.down else None)
            if reason:
                events.append(w.sell(t,t,step,bar.o,reason,r))
        elif sig.up:
            order=w.buy(t,t,bar.o,sig,r)
            if order:
                events.append(order)
        if w.pos and bar.l<=w.pos.stop:
            events.append(w.sell(t,t,step,w.pos.stop,"Stop",r))
        at_close=signal(bars[i-r.warm+1:i+1],r)
        w.trail(bar.c,at_close,r)
        if i==len(bars)-1 and w.pos:
            events.append(w.sell(t,t,step,bar.c,"End of test",r))
        equity.append(w.mark(bar.c,r)[0])
    exits=[ev for ev in events if ev["side"]=="SELL"]
    pnl=sum(ev["pnl"] for ev in exits)
    if not math.isclose(w.cash,r.capital+pnl,abs_tol=1e-7):
        raise ValueError("Trade ledger failed to reconcile.")
    return dict(count=len(exits),wins=sum(ev["pnl"]>0 for ev in exits),pnl=pnl,
                fees=w.fees,dd=w.max_dd,cash=w.cash,events=events,equity=equity,halt=w.halted)

def compare(bars,step,r=Rules()):
    validate(bars,step,WARM+1)
    if r.fast!=10 or r.slow!=30:
        raise ValueError("This lesson expects the original 10 and 30 periods.")
    lines=pairs([bar.c for bar in bars])
    result={name:trial(bars,step,name,r,lines) for name in NAMES}
    ref=backtest(bars,step,r,start=WARM)
    if (result["SMA"]["events"]!=ref["events"] or
            result["SMA"]["equity"]!=[v[1] for v in ref["curve"]]):
        raise ValueError("The SMA control differs from your installed engine. Check your version.")
    return result

def save(path,header,rows):
    with path.open("x",encoding="utf-8-sig",newline="") as file:
        csv.writer(file).writerows([header,*rows])

def main():
    explain_logs()
    hourly=load_csv(ROOT/"data"/"btcusd_60.csv",3600)
    daily=load_csv(ROOT/"data"/"btcusd_1440.csv",86400)
    timeline=lesson_example(hourly)
    print("\n2. REPLAY FROM LESSON 2  |  BTC/USD, 24 Dec 2026, EAT")
    print("   These are historical prices, separate from your local session.")
    print("   Close     SMA10      SMA30     SMA     EMA    MACD")
    for row in timeline:
        if row[0][-5:] in ("08:00","09:00","18:00","19:00") or "UP" in row:
            print(f"   {row[0][-5:]}  {row[2]:9.2f}  {row[3]:9.2f}    {row[4]:5}   {row[7]:5}  {row[10]:5}")
    print("   UP = a fresh crossing on the close. WAIT = no new upward crossing.")
    print("\n3. BUY RULE COMPARISON  |  Original $1,000 per test, identical exit rules")
    print("   Sample  Entry  Trades    Net USD     Fees USD    Worst drop")
    summary=[]
    trades=[]
    costs=[]
    for name,bars,step in [("Hourly",hourly,3600),("Daily",daily,86400)]:
        results=compare(bars,step)
        double=compare(bars,step,Rules(fee=0.016,slip=0.001))
        for tag,v in results.items():
            closed=[e["pnl"] for e in v["events"] if e["side"]=="SELL"]
            largest=max(closed,default=0.0)
            costs.append([name,tag,round(v["pnl"],6),round(double[tag]["pnl"],6),
                          round(largest,6),round(v["pnl"]-largest,6)])
            print(f"   {name:7} {tag:5} {v['count']:7} {v['pnl']:+10.2f} {v['fees']:12.2f} {v['dd']:12.2%}")
            summary.append([name,tag,stamp(bars[WARM].t),stamp(bars[-1].t+step),v['count'],
                            v['wins'],round(v['pnl'],6),round(v['fees'],6),round(v['cash'],6),
                            round(100*v['dd'],6),v['halt']])
            for ev in v['events']:
                trades.append([name,tag,stamp(ev['t']),ev['side'],ev['reason'],ev['qty'],
                               round(ev['price'],6),round(ev['fee'],8),
                               "" if ev["pnl"] is None else round(ev["pnl"],8),round(ev["cash"],8)])
    out=ROOT/"runs"/"lesson4"/datetime.now(EAT).strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True,exist_ok=False)
    save(out/"timeline.csv",["Candle close EAT","BTC USD","SMA10","SMA30","SMA cross",
        "EMA10","EMA30","EMA cross","MACD","Signal9","MACD cross"],timeline)
    save(out/"comparison.csv",["Sample","Entry","Start EAT","End exclusive EAT","Trades",
        "Wins","Net USD","Fees USD","Ending USD","Worst drop percent","Halted"],summary)
    save(out/"trades.csv",["Sample","Entry","Candle start EAT","Side","Reason","BTC",
        "Fill USD","Fee USD","Net result USD","Cash USD"],trades)
    save(out/"sensitivity.csv",["Sample","Entry","Base net USD","Double cost net USD",
        "Best trade USD","Sum of other trades USD"],costs)
    print("   The original SMA account matched the installed engine at every tested close.")
    print("\n4. DAILY EMA CHECK  |  How much depended on one trade?")
    daily_ema=next(x for x in costs if x[:2]==["Daily","EMA"])
    print(f"   Best trade USD {daily_ema[4]:+.2f}. All the other trades sum to {daily_ema[5]:+.2f}.")
    print(f"   Replaying with twice the fees and slippage gives USD {daily_ema[3]:+.2f}.")
    print("   Fees are already deducted. These replays cannot predict future returns.")
    print("   Files:",out)
    print("   This offline lesson has ended. The command for the separate paired paper watcher")
    print("   is python lesson3.py watch")

if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,TypeError,IndexError) as err:
        sys.exit(f"Stopped. {err}")
