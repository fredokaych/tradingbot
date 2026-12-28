"""Crypto Trading Lab 03. Drop this file beside bot.py and run python lesson3.py.
No exchange account, credentials, orders or third-party packages. Offline by default.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sqlite3
import sys
import time
from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path

try:
    import engine
    import market
    from engine import Rules, Wallet, backtest, load_csv, signal, validate
except ImportError:
    sys.exit("Put lesson3.py in the extracted CryptoPracticeBot folder next to bot.py, engine.py and market.py.")

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "runs" / "lesson3"
EAT = timezone(timedelta(hours=3))
BASE = Rules()
STEP = 3600
N = 14
STRATEGIES = ("Original", "RSI")
CONFIG = {"version": 1, "pair": "BTC/USD", "seconds": STEP, "rules": asdict(BASE),
          "rsi": "Wilder 14, 50 < RSI < 70, entry only"}

def local(t):
    return datetime.fromtimestamp(t, EAT).strftime("%Y-%m-%d %H:%M:%S")

def money(n):
    return f"{n:+,.2f}"

def rsi_values(bars):
    """One RSI per candle close. Ignore the unformed values before 14 changes."""
    values = [None] * len(bars)
    gain = loss = 0.0
    for i in range(1, len(bars)):
        delta = bars[i].c - bars[i - 1].c
        pos, neg = max(delta, 0), max(-delta, 0)
        if i <= N:
            gain += pos
            loss += neg
            if i < N:
                continue
            gain /= N
            loss /= N
        else:
            gain = ((N-1)*gain + pos) / N
            loss = ((N-1)*loss + neg) / N
        values[i] = 100 * gain / (gain + loss) if gain + loss else 50.0
    return values

def passes(v):
    return v is not None and 50 < v < 70

def permitted(w, t, sig):
    return sig.up and not w.pos and not w.halted and t >= w.eligible

def replay(bars, step, r, filtered, start=None, end=None):
    """Match v1. Use the previous completed bar for the entry filter and signal."""
    start = r.warm if start is None else start
    end = len(bars) if end is None else end
    validate(bars, step, r.warm + 1)
    if not r.warm <= start < end <= len(bars):
        raise ValueError("Insufficient history or invalid test range.")
    osc = rsi_values(bars)
    w = Wallet.fresh(r)
    entries, closed, skipped, equity = {}, {}, {}, []
    sig = signal(bars[start-r.warm:start], r)

    def sell(ref, reason):
        event = w.sell(bar.t, bar.t, step, ref, reason, r)
        closed[event["opened"]] = event

    for i in range(start, end):
        bar = bars[i]
        if w.pos:
            if w.halted:
                sell(bar.o, "Drawdown halt")
            elif bar.o <= w.pos.stop:
                sell(bar.o, "Gap below stop")
            elif sig.down:
                sell(bar.o, "Cross down")
        elif permitted(w, bar.t, sig):
            value = osc[i-1]
            if filtered and not passes(value):
                skipped[bar.t] = value
            else:
                buy = w.buy(bar.t, bar.t, bar.o, sig, r)
                if buy:
                    entries[bar.t] = value
        if w.pos and bar.l <= w.pos.stop:
            sell(w.pos.stop, "Stop")
        sig = signal(bars[i-r.warm+1:i+1], r)
        w.trail(bar.c, sig, r)
        if i == end-1 and w.pos:
            sell(bar.c, "End of test")
        equity.append(w.mark(bar.c, r)[0])

    total = sum(v["pnl"] for v in closed.values())
    if not math.isclose(w.cash, r.capital+total, abs_tol=1e-7) or len(closed) != len(entries):
        raise ValueError("The ledger does not reconcile.")
    return dict(cash=w.cash, pnl=total, fees=w.fees, dd=w.max_dd, entries=entries,
                trades=closed, skipped=skipped, equity=equity, halted=w.halted)

def compare_bars(bars, step, r=BASE, start=None, end=None):
    old = backtest(bars, step, r, start, end)
    a = replay(bars, step, r, False, start, end)
    if (len(a["trades"]) != old["count"] or len(a["equity"]) != len(old["curve"]) or
            any(abs(x-y[1]) > 1e-7 for x,y in zip(a["equity"],old["curve"]))):
        raise ValueError("The local engine has changed. Comparison stopped because the baseline does not match.")
    b = replay(bars, step, r, True, start, end)
    return a,b

def csv_file(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)

def compare():
    totals, choices = [], []
    print("\nSAME PRICES, ONE CHANGE     |    $1,000 virtual USD per account")
    print("RSI checks the previous close only. Accept the buy when 50 < RSI(14) < 70.")
    print("                          Trades      Net USD       Fees USD   Worst drop")
    for name,minutes in [("Hourly",60),("Daily",1440)]:
        bars = load_csv(ROOT / "data" / f"btcusd_{minutes}.csv", minutes*60)
        for factor in (1,0,2):
            r = replace(BASE, fee=BASE.fee*factor, slip=BASE.slip*factor)
            a,b = compare_bars(bars, minutes*60, r)
            for label,res in zip(STRATEGIES,(a,b)):
                count = len(res["trades"])
                wins = sum(t["pnl"]>0 for t in res["trades"].values())
                if factor==1:
                    print(f"{name+' / '+label:24}{count:8d}{money(res['pnl']):>13}"
                          f"{res['fees']:15.2f}{res['dd']:12.2%}")
                totals.append([name,factor,label,local(bars[r.warm].t),local(bars[-1].t+minutes*60),
                               count,wins,round(res["cash"],6),round(res["pnl"],6),
                               round(res["fees"],6),round(res["dd"]*100,5),res["halted"]])
            if factor == 1:
                for t in sorted(set(a["trades"])|set(b["trades"])|set(b["skipped"])):
                    original = a["trades"].get(t)
                    trial = b["trades"].get(t)
                    val = a["entries"].get(t,b["entries"].get(t,b["skipped"].get(t)))
                    why = ("RSI rejected" if t in b["skipped"] else "Both bought" if original and trial
                           else "Different wallet state")
                    choices.append([name,local(t),round(val,5),why,
                                    round(original["pnl"],6) if original else "",
                                    round(trial["pnl"],6) if trial else "",
                                    original["reason"] if original else "",trial["reason"] if trial else ""])
    OUT.mkdir(exist_ok=True,parents=True)
    csv_file(OUT/"comparison.csv",["Interval","Cost multiple","Rule","Start EAT","End exclusive EAT",
        "Trades","Wins","Ending USD","Net USD","Fees USD","Max drawdown percent","Halted"],totals)
    csv_file(OUT/"decisions.csv",["Interval","Next open EAT","Signal RSI","Decision",
        "Original net USD","RSI net USD","Original exit","RSI exit"],choices)
    print("Both variants use the same fee and slippage. A blank result means no position.")
    print("The original account matched your installed engine at every close.")
    print("Open comparison.csv and decisions.csv in", OUT)

def readonly(path):
    # Do not create an absent database or change an existing session.
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    db.execute("PRAGMA query_only=ON")
    db.row_factory=sqlite3.Row
    return db

def session_stats(rows, capital=1000.0):
    """Read accepted samples in time order. A first snapshot is not a decision."""
    n = checks = crossings = buys = sells = gaps = skips = wins = 0
    first = prev = last = None
    maxgap = peakdd = fees = realised = 0.0
    for row in rows:
        if first is None:
            first=row
        if prev is not None:
            gap=row["t"]-prev["t"]
            if gap<=0:
                raise ValueError("Session times must be strictly increasing.")
            maxgap=max(maxgap,gap)
            if gap>market.MAX_GAP:
                gaps+=1
            elif row["candle"]>prev["candle"]:
                checks+=1
                if prev["fast"]<=prev["slow"] and row["fast"]>row["slow"]:
                    crossings+=1
        if row["details"]:
            ev=json.loads(row["details"])
            fees+=ev["fee"]
            if ev["side"]=="BUY":
                buys+=1
            elif ev["side"]=="SELL":
                sells+=1
                realised+=ev["pnl"]
                wins+=int(ev["pnl"]>0)
        if row["action"].startswith("RSI skipped"):
            skips+=1
        peakdd=max(peakdd,row["drawdown"])
        n+=1
        prev=last=row
    if not n:
        return None
    return dict(samples=n,first=first["t"],last=last["t"],closes=checks,up=crossings,
                buys=buys,sells=sells,wins=wins,gaps=gaps,maxgap=maxgap,fees=fees,
                realised=realised,dd=peakdd,btc=last["btc"],equity=last["equity"],
                total=last["equity"]-capital,skips=skips,action=last["action"])

def show_stats(name,s):
    print("\n"+name)
    if not s:
        print("  No accepted prices yet. Check the price feed and computer clock.")
        return
    print(f"  {local(s['first'])} to {local(s['last'])} EAT | {s['samples']} quotes")
    print(f"  New closes checked {s['closes']} | Up crosses {s['up']} | Gaps over 3 min {s['gaps']}")
    print(f"  Buys {s['buys']} | Closed {s['sells']} | Wins {s['wins']} | Open BTC {s['btc']:.8f}")
    print(f"  Closed P/L USD {money(s['realised'])} | Fees paid {s['fees']:.2f} | Max drop {s['dd']:.2%}")
    print(f"  Last equity USD {s['equity']:,.2f} | Total P/L USD {money(s['total'])} | {s['action']}")
    if s["skips"]:
        print(f"  RSI skipped {s['skips']} potential entries.")
    if not s["closes"]:
        print("  No uninterrupted new candle close yet. A single price check does not test the rule.")
    elif not s["up"]:
        print("  No new upward crossover during the checked closes. Waiting can be correct.")
    if s["gaps"]:
        print("  Monitoring gaps can skip entries or close a paper position at the next bid.")

def review():
    files = sorted((ROOT / "runs").glob("paper_*.sqlite3"))
    print("\nPAPER SESSION REVIEW  |  Read only. All times EAT. Values as of the last quote.")
    if not files:
        print("No original sessions found beside this project. Run this in your original bot folder.")
    for file in files:
        try:
            with closing(readonly(file)) as db:
                show_stats(file.stem,session_stats(db.execute("SELECT * FROM log ORDER BY t")))
        except (sqlite3.Error, ValueError, KeyError, TypeError,IndexError) as exc:
            print(f"  Could not read {file.name}: {exc}")
    for file in sorted(OUT.glob("pair_*.sqlite3")):
        try:
            with closing(readonly(file)) as db:
                db.execute("BEGIN")
                for side in STRATEGIES:
                    show_stats(file.stem+" / "+side,session_stats(db.execute(
                        "SELECT * FROM samples WHERE strategy=? ORDER BY t",(side,))))
        except (sqlite3.Error,ValueError,KeyError,TypeError,IndexError) as exc:
            print(f"  Could not read {file.name}: {exc}")
    print("\nTotal includes estimated sale costs on any open position. Fees are already counted.")

def open_pair(path):
    db=sqlite3.connect(path, timeout=5)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS pair_state(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS samples(
            strategy TEXT, t INTEGER, candle INTEGER, bid REAL, ask REAL, fast REAL, slow REAL,
            rsi REAL, cash REAL, equity REAL, drawdown REAL, btc REAL, stop REAL, action TEXT,
            details TEXT, PRIMARY KEY(strategy,t));
    """)
    return db

def update_wallet(w, variant, now, bucket, first, gap, boundary, bar, sig, value, bid, ask):
    # Same observed prices and risk rules in both accounts. Only entry differs.
    if boundary and not gap:
        w.trail(bar.c, sig, BASE)
    w.mark(bid, BASE)
    event=None
    if w.pos:
        reason=("Drawdown halt" if w.halted else "Data interruption" if gap
                else "Sampled stop" if bid<=w.pos.stop else "Cross down" if boundary and sig.down
                else None)
        if reason:
            event=w.sell(now,bucket,STEP,bid,reason,BASE)
        note="Holding"
    elif w.halted:
        note="Drawdown halt"
    elif first:
        note="Start flat"
    elif gap:
        note="Monitoring gap, skipped"
    elif not boundary:
        note="Waiting"
    elif not sig.up:
        note="No up cross"
    elif ask/bid-1>0.002:
        note="Spread too wide"
    elif bucket<w.eligible:
        note="Cooldown"
    elif variant=="RSI" and not passes(value):
        note="RSI skipped entry"
    else:
        event=w.buy(now,bucket,ask,sig,BASE)
        note="Invalid size or stop"
    if event:
        note=event["side"]+" / "+event["reason"]
    equity,dd=w.mark(bid,BASE)
    return note,event,equity,dd

def paired_sample(db, bars, bid, ask, now):
    validate(bars,STEP,BASE.warm)
    bucket=now//STEP*STEP
    if (bars[-1].t!=bucket-STEP or not engine.valid_price(bid)
            or not engine.valid_price(ask) or bid>ask):
        raise ValueError("Latest candle or quote is invalid or late.")
    sig=signal(bars,BASE)
    # Recompute over the available rolling history. Only closed hours enter RSI.
    value=rsi_values(bars)[-1]
    with db:
        db.execute("BEGIN IMMEDIATE")
        rec=db.execute("SELECT data FROM pair_state WHERE id=1").fetchone()
        first=rec is None
        if first:
            previous=now
            wallets={k:Wallet.fresh(BASE) for k in STRATEGIES}
        else:
            state=json.loads(rec[0])
            if state["config"]!=CONFIG:
                raise RuntimeError("Session settings changed. Choose a fresh --session name.")
            previous=state["t"]
            if now<=previous:
                raise ValueError("Duplicate or out-of-order quote. No changes.")
            wallets={k:Wallet.restore(state["wallets"][k]) for k in STRATEGIES}
        boundary=previous//STEP!=bucket//STEP
        gap=(now-previous>market.MAX_GAP)
        observed={}
        for k,w in wallets.items():
            note,ev,eq,dd=update_wallet(w,k,now,bucket,first,gap,boundary,bars[-1],
                                         sig,value,bid,ask)
            db.execute("INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (k,now,bars[-1].t,bid,ask,sig.fast,sig.slow,value,w.cash,eq,dd,
                 w.pos.qty if w.pos else 0,w.pos.stop if w.pos else None,note,
                 json.dumps(ev,allow_nan=False) if ev else ""))
            observed[k]=(eq,note)
        data=dict(config=CONFIG,t=now,wallets={k:asdict(w) for k,w in wallets.items()})
        db.execute("INSERT OR REPLACE INTO pair_state VALUES(1,?)",(json.dumps(data,allow_nan=False),))
        return value,observed,all(w.halted and not w.pos for w in wallets.values())

def watch(name,once):
    OUT.mkdir(parents=True,exist_ok=True)
    path=OUT/("pair_"+name+".sqlite3")
    print("Two paper accounts | BTC/USD hourly | Ctrl+C stops sampling")
    print("No order access. Using",path)
    with closing(open_pair(path)) as db:
        delay=60
        while True:
            try:
                bars=market.fetch_bars(60,BASE)
                time.sleep(1.2)
                bid,ask=market.quotes(market.public("Ticker?pair=XXBTZUSD"))
                now=int(time.time())
                osc,result,done=paired_sample(db,bars,bid,ask,now)
                msg=" | ".join(f"{k} {eq:.2f} {note}" for k,(eq,note) in result.items())
                print(f"{local(now)} EAT | RSI {osc:.2f} | {msg}",flush=True)
                if done or once:
                    break
                delay=60
            except (ValueError,KeyError,TypeError,IndexError,OSError,OverflowError,HTTPException) as exc:
                if once:
                    raise
                delay=min(600,delay*2)
                print(f"No sample accepted. {exc} Retrying in {delay}s.",flush=True)
            time.sleep(delay)

def export_pair(name):
    path=OUT/("pair_"+name+".sqlite3")
    if not path.is_file():
        raise ValueError("No paired log with this name. Use watch first.")
    with closing(readonly(path)) as db:
        rows=db.execute("SELECT * FROM samples ORDER BY t,strategy")
        names=[x[0] for x in rows.description]
        names[1:3]=["quote_EAT","closed_bar_start_EAT"]
        dest=path.with_suffix(".csv")
        csv_file(dest,names,([row[0],local(row[1]),local(row[2]),*row[3:]] for row in rows))
        print(dest)

def main():
    p=argparse.ArgumentParser(description="Lesson 3. Local paper-session review and RSI comparison.")
    p.add_argument("action",nargs="?",choices=("study","review","compare","watch","export"),default="study")
    p.add_argument("--session",default="first",help="Name for a paired watch or export only.")
    p.add_argument("--once",action="store_true",help="Watch one shared quote, then stop.")
    a=p.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}",a.session):
        p.error("Use 1-32 letters, digits, underscores or hyphens for the session.")
    if a.once and a.action!="watch":
        p.error("--once applies to watch.")
    if a.action in ("study","review"):
        review()
    if a.action in ("study","compare"):
        compare()
    if a.action=="watch":
        watch(a.session,a.once)
    if a.action=="export":
        export_pair(a.session)

if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Monitoring pauses. The next valid quote after a gap over 3 minutes"
              " closes any open paper positions at the simulated bid.")
    except (OSError,HTTPException,RuntimeError,ValueError,KeyError,TypeError,IndexError,
            OverflowError,sqlite3.Error) as exc:
        sys.exit(f"Stopped. {exc}")
