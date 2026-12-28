"""Read the running Lesson 3 session in short read-only transactions.
File writes to the original project are never needed. V2 stores a separate pair.
"""
from __future__ import annotations
from dataclasses import asdict
from contextlib import closing
import math
import sqlite3
import json
from paper_engine import signal, validate, valid_price, Wallet
from strategy import local, HOUR, context, RULES, MAX_SPIKE
from feed import MAX_GAP

FRESH = 100
ACCOUNTS = ("Original", "V2")
CFG = {"format":2, "step":HOUR,"rules":asdict(RULES),"limit":MAX_SPIKE,
       "condition":"SMA10/30 of complete UTC 4h bars, TR relative to previous 14"}
def source_db(project,name):
    return project / "runs" / "lesson3" / ("pair_"+name+".sqlite3")

def read_lesson(path):
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=0.6)) as db:
        db.execute("PRAGMA query_only=ON")
        db.row_factory=sqlite3.Row
        db.execute("BEGIN")
        record=db.execute("SELECT data FROM pair_state WHERE id=1").fetchone()
        if not record: return None
        state=json.loads(record[0])
        cfg=state["config"]
        if cfg["market" if "market" in cfg else "pair"]!="BTC/USD" or cfg["seconds"]!=HOUR:
            raise ValueError("Select the hourly BTC/USD Lesson 3 session.")
        if cfg["rules"]!=asdict(RULES):
            raise ValueError("The Lesson 3 strategy settings differ from this release.")
        pair={r['strategy']:dict(r) for r in db.execute("SELECT * FROM samples WHERE t=?",(state["t"],))}
        if set(pair)!={"Original","RSI"}:
            raise ValueError("Incomplete paired snapshot.")
        q=pair["Original"]
        if any(q[k]!=pair["RSI"][k] for k in ("t","bid","ask","candle","fast","slow","rsi")):
            raise ValueError("The two accounts disagree on the last quote.")
        if q["candle"]+HOUR!=q["t"]//HOUR*HOUR or not (valid_price(q["ask"]) and valid_price(q["bid"]) and q["ask"]>=q["bid"]):
            raise ValueError("Invalid Lesson 3 prices or timestamps.")
        rows=db.execute("""SELECT count(*) AS n, min(t) AS first,
            COALESCE(sum(CASE WHEN action LIKE 'BUY%' THEN 1 ELSE 0 END),0) AS buys,
            COALESCE(sum(CASE WHEN action LIKE 'SELL%' THEN 1 ELSE 0 END),0) AS sells
            FROM samples WHERE strategy='Original'""").fetchone()
        facts=dict(rows)
        last=list(db.execute("""SELECT t,bid FROM samples WHERE strategy='Original'
                                  ORDER BY t DESC LIMIT 240"""))
        last.reverse()
        # Identify actual hourly transitions. A pause is not a checked close.
        counts=db.execute("""WITH x AS (
           SELECT t,candle,fast,slow,lag(t) OVER (ORDER BY t) tp,
             lag(candle) OVER (ORDER BY t) cp,lag(fast) OVER (ORDER BY t) fp,
             lag(slow) OVER (ORDER BY t) sp
             FROM samples WHERE strategy='Original')
           SELECT count(CASE WHEN t-tp<=180 AND candle>cp THEN 1 END),
             count(CASE WHEN t-tp<=180 AND candle>cp AND fp<=sp AND fast>slow THEN 1 END),
             count(CASE WHEN t-tp>180 THEN 1 END) FROM x""").fetchone()
        facts.update(closes=counts[0],crosses=counts[1],gaps=counts[2])
        return dict(pair=pair,quote=q,facts=facts,first=facts["first"],
                    points=[(r["t"],r["bid"]) for r in last])

def connect(path):
    db=sqlite3.connect(path,timeout=4)
    db.row_factory=sqlite3.Row
    db.executescript("""
      CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS observations(
        t INTEGER, account TEXT, bid REAL, ask REAL, equity REAL, cash REAL, btc REAL, stop REAL,
        drawdown REAL, fees REAL, action TEXT, reason TEXT, details TEXT,
        hourly_fast REAL,hourly_slow REAL, higher_close INTEGER, higher_fast REAL,
        higher_slow REAL,range_ratio REAL, PRIMARY KEY(t,account));
    """)
    return db

def checked_context(q,bars):
    validate(bars,HOUR,124)
    if bars[-1].t!=q["candle"] or q["candle"]+HOUR != q["t"]//HOUR*HOUR:
        raise ValueError("Waiting for candles and Lesson 3 to agree on the latest hour.")
    sig=signal(bars,RULES)
    if not (math.isclose(sig.fast,q["fast"],abs_tol=.0001) and math.isclose(sig.slow,q["slow"],abs_tol=.0001)):
        raise ValueError("The feed and Lesson 3 averages differ. Waiting for agreement.")
    ctx=context(bars,HOUR)
    if not ctx: raise ValueError("Insufficient full four-hour bars.")
    return sig,ctx

def step(w,mode,t,bid,ask,first,gap,boundary,bar,sig,ctx):
    bucket=t//HOUR*HOUR
    if boundary and not gap:
        w.trail(bar.c,sig,RULES)
    w.mark(bid,RULES)
    action="WAIT"; reason="Next hourly close"; fill=None
    if w.pos:
        exit_reason=("Drawdown halt" if w.halted else "Feed gap" if gap
                     else "Sampled stop" if bid<=w.pos.stop else "Cross down"
                     if boundary and sig.down else None)
        if exit_reason:
            action="SELL";reason=exit_reason
            fill=w.sell(t,bucket,HOUR,bid,reason,RULES)
        else:
            action="HOLD";reason="Watching the bid"
    elif w.halted:
        action="HALT"; reason="Drawdown lock"
    elif first:
        reason="Start in cash"
    elif gap:
        action="SKIP"; reason="Feed gap"
    elif boundary:
        if not sig.up:
            reason="No new upward cross"
        elif ask/bid-1>0.002:
            action="SKIP";reason="Wide spread"
        elif bucket<w.eligible:
            action="SKIP";reason="Cooldown"
        elif ctx.reason(mode):
            action="SKIP";reason="Blocked by "+ctx.reason(mode)
        else:
            fill=w.buy(t,bucket,ask,sig,RULES)
            if fill: action,reason="BUY","Fresh upward cross"
            else: action,reason="SKIP","Invalid size or stop"
    equity,dd=w.mark(bid,RULES)
    return (t,mode,bid,ask,equity,w.cash,w.pos.qty if w.pos else 0,w.pos.stop if w.pos else None,
            dd,w.fees,action,reason,json.dumps(fill,allow_nan=False) if fill else "",
            sig.fast,sig.slow,ctx.through,ctx.fast,ctx.slow,ctx.ratio)

def state_of(db):
    entry=db.execute("SELECT body FROM state WHERE id=1").fetchone()
    return json.loads(entry[0]) if entry else None

def advance(db,src,bars,now):
    q=src["quote"]
    t,bid,ask=q["t"],q["bid"],q["ask"]
    if not 0<=now-t<=FRESH or now//HOUR!=t//HOUR:
        raise ValueError("The quote is late or the next candle is due. Waiting for a fresh observation.")
    if not valid_price(bid) or not valid_price(ask) or ask<bid:
        raise ValueError("Invalid quote.")
    sig,ctx=checked_context(q,bars)
    with db:
        db.execute("BEGIN IMMEDIATE")
        old=state_of(db)
        if old is not None:
            if old["config"]!=CFG or old["first"]!=src["first"]:
                raise RuntimeError("The source log or rules changed. Choose a different --run name.")
            if t==old["t"]: return False
            if t<old["t"]: raise ValueError("Quotes are out of sequence.")
        prev=old["t"] if old else t
        wallets={k:Wallet.restore(old["wallets"][k]) if old else Wallet.fresh(RULES) for k in ACCOUNTS}
        for mode,w in wallets.items():
            row=step(w,mode,t,bid,ask,old is None,t-prev>MAX_GAP,t//HOUR>prev//HOUR,bars[-1],sig,ctx)
            db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",row)
        st=dict(config=CFG,t=t,first=src["first"],wallets={k:asdict(w) for k,w in wallets.items()})
        db.execute("INSERT OR REPLACE INTO state VALUES(1,?)",(json.dumps(st,allow_nan=False),))
        return True

def read_pair(db):
    with db:
        db.execute("BEGIN")
        st=state_of(db)
        if not st: return None
        accounts={}
        for name in ACCOUNTS:
            latest=dict(db.execute("SELECT * FROM observations WHERE account=? ORDER BY t DESC LIMIT 1",(name,)).fetchone())
            vals=db.execute("""SELECT count(*),min(t),count(case when action='BUY' then 1 end),
                count(case when action='SELL' then 1 end),max(drawdown)
                FROM observations WHERE account=?""",(name,)).fetchone()
            latest.update(n=vals[0],first=vals[1],buys=vals[2],closed=vals[3],dd=vals[4],
                          halted=st["wallets"][name]["halted"])
            accounts[name]=latest
        changes=[dict(x) for x in db.execute("""SELECT t, account, action, reason, equity,details FROM observations
            WHERE action NOT IN ('WAIT','HOLD') OR reason='No new upward cross'
            ORDER BY t DESC,account LIMIT 14""")]
        counts=db.execute("""WITH steps AS (
          SELECT t,lag(t) OVER (ORDER BY t) prev FROM observations WHERE account='Original')
          SELECT count(CASE WHEN t-prev<=180 AND t/3600>prev/3600 THEN 1 END),
                 count(CASE WHEN t-prev>180 THEN 1 END) FROM steps""").fetchone()
        return dict(accounts=accounts,events=changes,t=st["t"],closes=counts[0],gaps=counts[1])

def write_csv(db,path):
    import csv
    rows=db.execute("SELECT * FROM observations ORDER BY t,account")
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.writer(f)
        out.writerow(["time_EAT"]+[c[0] for c in rows.description])
        for row in rows:
            out.writerow([local(row[0],"%Y-%m-%d %H:%M:%S"),*row])
