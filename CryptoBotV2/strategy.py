"""Paper V2. All entry tests use completed bars only, including the slow time frame."""
from __future__ import annotations
from dataclasses import dataclass, replace
from statistics import fmean
from datetime import datetime, timezone, timedelta
from pathlib import Path
import math
from paper_engine import Rules, Wallet, signal, validate, load_csv, backtest

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = ROOT / "output"
HOUR, DAY = 3600, 86400
EAT = timezone(timedelta(hours=3))
RULES = Rules()
MAX_SPIKE = 2.0
MODES = ("Original", "Trend only", "Range only", "V2")
WINDOWS = (("Hourly", HOUR, "hourly.csv"), ("Daily", DAY, "daily.csv"))

def local(t, fmt="%d %b %Y %H:%M"):
    return datetime.fromtimestamp(t, EAT).strftime(fmt)

@dataclass(frozen=True)
class Context:
    through: int
    fast: float
    slow: float
    latest_range: float
    usual_range: float

    @property
    def trend(self):
        return self.fast > self.slow

    @property
    def ratio(self):
        return self.latest_range/self.usual_range if self.usual_range > 0 else None

    @property
    def calm(self):
        return self.ratio is not None and self.ratio <= MAX_SPIKE

    def reason(self, mode):
        reasons = []
        if mode in ("Trend only","V2") and not self.trend:
            reasons.append("trend")
        if mode in ("Range only","V2") and not self.calm:
            reasons.append("range")
        return " + ".join(reasons)

def window(step):
    if step==HOUR:
        return 4,0       # 4h UTC candle ends at 00, 04, 08, 12, 16, 20 UTC
    if step==DAY:
        return 7,4*DAY   # Mondays 00:00 UTC. Epoch was a Thursday.
    raise ValueError("Expected 1-hour or daily candles.")

def cutoff(through,step):
    group,anchor=window(step)
    width=group*step
    return (through-anchor)//width*width+anchor

def context(bars, step, i=None):
    """Only bars before i may affect entry i. Require 30 *complete* aggregates."""
    i=len(bars) if i is None else i
    if not 16<=i<=len(bars):
        return None
    size,_=window(step)
    through=bars[i-1].t+step
    end=cutoff(through,step)
    j=i-(through-end)//step
    if j<30*size:
        return None
    # For a moving average of complete aggregate closes, only the last close
    # of each aligned 4-hour interval or week is needed. No partial intervals.
    closes=[bars[j-1-k*size].c for k in range(30)]
    def true_range(k):
        return max(bars[k].h,bars[k-1].c)-min(bars[k].l,bars[k-1].c)
    usual=fmean(true_range(k) for k in range(i-15,i-1))
    return Context(end,fmean(closes[:10]),fmean(closes),true_range(i-1),usual)

def run(bars,step,mode,rule,start):
    if mode not in MODES: raise ValueError("Unknown rule")
    w=Wallet.fresh(rule)
    history,events,decisions=[],[],[]
    for i in range(start,len(bars)):
        b=bars[i]
        sig=signal(bars[i-rule.warm:i],rule)
        if w.pos:
            reason=("Drawdown halt" if w.halted else "Gap below stop" if b.o<=w.pos.stop
                    else "Cross down" if sig.down else None)
            if reason:
                events.append(w.sell(b.t,b.t,step,b.o,reason,rule))
        elif sig.up and not w.halted and b.t>=w.eligible:
            ctx=context(bars,step,i)
            block=ctx.reason(mode)
            if not block:
                fill=w.buy(b.t,b.t,b.o,sig,rule)
                if fill:
                    events.append(fill)
                else:
                    block="size or stop"
            decisions.append(dict(t=b.t,block=block,context=ctx))
        if w.pos and b.l<=w.pos.stop:
            events.append(w.sell(b.t,b.t,step,w.pos.stop,"Stop",rule))
        w.trail(b.c,signal(bars[i+1-rule.warm:i+1],rule),rule)
        if i==len(bars)-1 and w.pos:
            events.append(w.sell(b.t,b.t,step,b.c,"End of test",rule))
        value,dd=w.mark(b.c,rule)
        history.append((b.t,value,dd))
    trades=[e for e in events if e["side"]=="SELL"]
    pnl=sum(e["pnl"] for e in trades)
    if not math.isclose(rule.capital+pnl,w.cash,abs_tol=1e-7):
        raise ValueError("Unreconciled paper account")
    return dict(name=mode,history=history,events=events,decisions=decisions,
        trades=trades,wins=sum(e["pnl"]>0 for e in trades),count=len(trades),pnl=pnl,
        equity=w.cash,dd=w.max_dd,fees=w.fees,halt=w.halted)

def experiment(bars,step,rule=RULES):
    validate(bars,step,rule.warm+1)
    start=next((i for i in range(rule.warm,len(bars)) if context(bars,step,i)),None)
    if start is None: raise ValueError("Need 30 completed higher intervals and another bar.")
    results={name:run(bars,step,name,rule,start) for name in MODES}
    orig=backtest(bars,step,rule,start=start)
    base=results["Original"]
    if orig["events"]!=base["events"] or [a[1] for a in base["history"]]!=[a[1] for a in orig["curve"]]:
        raise ValueError("Original simulation mismatch. No comparison should be used.")
    return results

def studies():
    result={}
    for title,step,file in WINDOWS:
        bars=load_csv(DATA/file,step)
        runs={n:experiment(bars,step,replace(RULES,fee=n*RULES.fee,slip=n*RULES.slip)) for n in (1,0,2)}
        result[title]=(step,runs)
    return result
