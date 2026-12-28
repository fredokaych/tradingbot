"""Crypto Practice Bot | Run 'python bot.py' for an offline lesson. Paper only."""
from __future__ import annotations
import argparse
import csv
import json
import re
from http.client import HTTPException
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path
from datetime import datetime, timezone
from engine import Rules, backtest, load_csv, utc, signal
from market import INTERVALS, export_log, fetch_bars, watch

HERE = Path(__file__).resolve().parent
OUT = HERE / "runs"

def existing(minutes):
    return load_csv(HERE / "data" / f"btcusd_{minutes}.csv", minutes * 60)

def number(v):
    return round(v, 8) if isinstance(v, float) else v

def compact(result):
    # Keep the full precision for test calculations. Round only the output.
    return {k:([[number(x) for x in row] for row in v] if k == "curve" else
               [{key:number(value) for key,value in e.items()} for e in v] if k == "events"
               else number(v)) for k, v in result.items()}

def write_ledger(path, results):
    with path.open("w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        fields = ["side","reason","qty","price","fee","pnl","cash","paid","initial","stop","risk_usd"]
        out.writerow(["cost_case","candle_start_utc","entry_candle_utc",*fields])
        for case,res in results.items():
            for ev in res["events"]:
                out.writerow([case, utc(ev["t"]), utc(ev["opened"]),*[ev[k] for k in fields]])

def report(datasets, windows, r, folder, bundled):
    folder.mkdir(parents=True, exist_ok=True)
    info = {"bundled":bundled, "series":{}, "windows":[]}
    for key,(bars,step) in datasets.items():
        series = []
        for i,b in enumerate(bars):
            sig = signal(bars[i+1-r.warm:i+1], r) if i+1 >= r.warm else None
            series.append([b.t,b.o,b.h,b.l,b.c,number(sig.fast) if sig else None,
                           number(sig.slow) if sig else None,number(sig.span) if sig else None])
        info["series"][key] = series
    for key, dataset, label, start, end in windows:
        bars, step = datasets[dataset]
        scenarios = {}
        for option, factor in (("base",1), ("free",0), ("double",2)):
            rules = replace(r, fee=r.fee*factor, slip=r.slip*factor)
            scenarios[option] = compact(backtest(bars, step, rules, start, end))
        info["windows"].append(dict(label=label,dataset=dataset,scenarios=scenarios))
        write_ledger(folder / f"{key}_trades.csv", scenarios)
        s = scenarios["base"]
        with (folder / f"{key}_equity.csv").open("w", encoding="utf-8", newline="") as f:
            out = csv.writer(f)
            out.writerow(["candle_start_utc","bot_usd","partial_hold_usd","full_hold_usd",
                          "drawdown_fraction","next_stop_usd"])
            out.writerows([utc(row[0]), *row[1:]] for row in s["curve"])
        print(f"\n{label} | {utc(s['start'])} to {utc(s['end'])} UTC (bar starts)")
        print(f"Paper value USD {s['equity']:,.2f} | return {s['ret']:+.2%} | "
              f"close drawdown {s['maxdd']:.2%} | {s['wins']} wins in {s['count']} trades")
        print(f"Entry and exit fees USD {s['fees']:.2f} | hold {r.cap:.0%} initially {s['partial']:+.2%} | "
              f"all cash 0% | halt {s['halted']}")
        print("Cost comparison:", " / ".join(f"{k} {v['ret']:+.2%}" for k,v in scenarios.items()))
    tpl = (HERE / "assets" / "lesson.html.in").read_text(encoding="utf-8")
    source = json.dumps(info, separators=(",",":"), allow_nan=False).replace("<",r"\u003c")
    if tpl.count("/*__RESULTS__*/") != 1:
        raise ValueError("Missing report template marker.")
    output = folder / "CryptoTradingLab.html"
    output.write_text(tpl.replace("/*__RESULTS__*/",source), encoding="utf-8")
    print(f"\nOpen {output}\nPaper simulation only. These results do not predict returns.")
    return output

def demo():
    daily, hourly = existing(1440), existing(60)
    split = next(i for i,b in enumerate(daily) if b.t >= datetime(2026,1,1,tzinfo=timezone.utc).timestamp())
    return report({"day":(daily,86400), "hour":(hourly,3600)}, [
        ("daily","day","Daily · Full sample",None,None),
        ("early","day","Daily · 2025",None,split),
        ("late","day","Daily · 2026",split,None),
        ("hourly","hour","Hourly · Short sample",None,None)
    ],Rules(),OUT / "lessons",True)

def experiment(args):
    r = Rules(fast=args.fast, slow=args.slow, fee=args.fee_pct/100,
              slip=args.slip_pct/100, risk=args.risk_pct/100, multiple=args.multiple)
    if r.fee > 0.05 or r.slip > 0.05:
        raise ValueError("Use fee and slippage between 0 and 5 percent for the stress comparison.")
    n = args.minutes
    step = n*60
    if args.recent:
        bars = fetch_bars(n, r)
        origin = "Public candles"
    elif args.csv:
        bars = load_csv(args.csv, step)
        origin = "Local CSV"
    else:
        bars = existing(n)
        origin = "Bundled candles"
    if len(bars) < r.warm + 1:
        raise ValueError(f"Need at least {r.warm+1} closed bars for these settings.")
    folder = OUT / ("experiment_" + args.name)
    folder.mkdir(parents=True, exist_ok=True)
    if args.csv and args.csv.resolve() == (folder / "input.csv").resolve():
        raise ValueError("Use a new experiment name to keep the original CSV.")
    with (folder / "input.csv").open("w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(["time","open","high","low","close"])
        out.writerows([b.t, b.o, b.h, b.l, b.c] for b in bars)
    return report({"input":(bars,step)},[("run","input",origin + (" · Daily" if n==1440 else " · Hourly"),
                                        None,None)],r,folder,False)

def session_name(s):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}",s):
        raise argparse.ArgumentTypeError("Use 1 to 32 letters, numbers, underscores or hyphens.")
    return s

def main(argv=None):
    parser = argparse.ArgumentParser(description="Local BTC/USD practice. No account access or real orders.")
    subs = parser.add_subparsers(dest="command")
    subs.add_parser("demo",help="Run four historical lessons offline (the default)")
    b = subs.add_parser("backtest",help="Test a variation and compare its costs")
    b.add_argument("--name",type=session_name,default="first",help="Output label. Reusing it replaces that experiment.")
    b.add_argument("--minutes",type=int,choices=INTERVALS,default=1440)
    b.add_argument("--fast",type=int,default=10)
    b.add_argument("--slow",type=int,default=30)
    b.add_argument("--multiple",type=float,default=2)
    b.add_argument("--risk-pct",type=float,default=0.5)
    b.add_argument("--fee-pct",type=float,default=0.8,help="Percent per side, e.g. 0.8")
    b.add_argument("--slip-pct",type=float,default=0.05,help="Adverse percent per side")
    src = b.add_mutually_exclusive_group()
    src.add_argument("--recent",action="store_true",help="Read recent closed public candles over HTTPS")
    src.add_argument("--csv",type=Path,help="Local BTC/USD CSV containing only completed bars")
    for name,help_text in (("watch","Start or resume a public-price paper session"),
                           ("export","Write a saved watch log to CSV")):
        cmd = subs.add_parser(name,help=help_text)
        cmd.add_argument("--minutes",type=int,choices=INTERVALS,default=60)
        cmd.add_argument("--session",type=session_name,default="practice")
        if name=="watch":
            cmd.add_argument("--once",action="store_true",help="Sample once, then stop")
    args = parser.parse_args(argv)
    if args.command in (None,"demo"):
        demo()
    elif args.command == "backtest":
        experiment(args)
    else:
        OUT.mkdir(exist_ok=True)
        db = OUT / f"paper_{args.session}_{args.minutes}.sqlite3"
        if args.command == "export":
            dest = db.with_suffix(".csv")
            export_log(db,dest)
            print(dest)
        else:
            watch(db,args.minutes,args.once,Rules())

if __name__ == "__main__":
    try:
        main()
    except (OSError, HTTPException, ValueError, TypeError, OverflowError, KeyError, IndexError, sqlite3.Error) as exc:
        sys.exit(f"Stopped. {exc}")
