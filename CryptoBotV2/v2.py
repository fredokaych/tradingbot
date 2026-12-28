"""Crypto Practice Bot V2, for paper trading only. Run python v2.py --help."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from http.client import HTTPException
from pathlib import Path
import re
import sqlite3
import sys
import time
import webbrowser

import feed
import follow
import report
from strategy import local, HOUR, ROOT, OUT, studies

RECOVERABLE = (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError,
               HTTPException, sqlite3.Error, RuntimeError)
POLL_SECONDS=10

def project_path(explicit,session):
    if explicit:
        return explicit.expanduser().resolve()
    usual=Path.home() / "AndroidStudioProjects" / "CryptoPracticeBot"
    candidates=[usual, ROOT.parent / "CryptoPracticeBot", ROOT.parent,
                Path.cwd(), ROOT, Path.home() / "Downloads" / "CryptoPracticeBot"]
    for folder in candidates:
        if follow.source_db(folder,session).is_file():
            return folder.resolve()
    for folder in candidates:
        if (folder / "lesson3.py").is_file() or (folder / "runs" / "lesson3").is_dir():
            return folder.resolve()
    return usual.resolve()

def open_report(path,auto):
    print("Open this local report:",path,flush=True)
    if auto:
        try:
            if not webbrowser.open(path.resolve().as_uri(),new=2):
                print("Open the HTML file above in your browser.")
        except (OSError,webbrowser.Error):
            print("Open the HTML file above in your browser.")

def offline(auto):
    study=studies()
    target=OUT/"study"/"Lesson5-V2.html"
    report.export_studies(target.parent,study)
    report.atomic(target,report.lesson(study))
    print("Saved BTC/USD replay | USD 1,000 per account | Net includes costs")
    print("                Rule      Trades  Wins     Net USD     Fees   Max drop")
    for title,(_,runs) in study.items():
        for key,r in runs[1].items():
            print(f"{title:<8} {key:<15} {r['count']:5d} {r['wins']:5d} {r['pnl']:11.2f} {r['fees']:8.2f} {r['dd']:9.2%}")
    print("Original matched the earlier engine at every tested close.")
    print("CSVs in",target.parent)
    open_report(target,auto)

class HourlyCache:
    def __init__(self):
        self.bars=[]
        self.retry=0
        self.delay=0

    def get(self,candle):
        if self.bars and self.bars[-1].t==candle:
            return self.bars
        if time.monotonic()<self.retry:
            raise ValueError("Waiting to retry the hourly public feed. Lesson 3 is unchanged.")
        try:
            bars=feed.fetch()
            if bars[-1].t!=candle:
                raise ValueError("Waiting for the feed and the paired session to agree on the hour.")
        except RECOVERABLE:
            self.delay=min(300,max(30,self.delay*2))
            self.retry=time.monotonic()+self.delay
            raise
        self.delay=self.retry=0
        self.bars=bars
        return bars

def observe(source,db,cache,view):
    src=follow.read_lesson(source)
    if src is None:
        return None,"Waiting","No paired data yet. Check the original folder and --session name below."
    q=src["quote"]
    now=int(time.time())
    if not 0<=now-q["t"]<=follow.FRESH or now//HOUR!=q["t"]//HOUR:
        return src,"Waiting","The last Lesson 3 quote is old, from a different hour or ahead of the clock. No new paper decisions."
    if view:
        return src,"Viewing","Showing Lesson 3 alone. V2 simulation is off."
    try:
        bars=cache.get(q["candle"])
        follow.advance(db,src,bars,int(time.time()))
    except RECOVERABLE as ex:
        # A later call can get corrected candles without repeatedly fetching on every poll.
        if cache.bars:
            cache.bars=[]
            cache.retry=max(cache.retry,time.monotonic()+30)
        return src,"Paused",str(ex)
    return src,"Following","Both new accounts use the same observed Lesson 3 quotes. Waiting within an hour is normal."

def monitor(args,folder):
    project=project_path(args.project,args.session)
    source=follow.source_db(project,args.session)
    print("Paper only | Local dashboard | Times in EAT")
    print("Reading",source)
    if not args.once:
        print("Keep this window open. Ctrl+C here stops V2 only.",flush=True)
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/("lesson3-view.html" if args.view_only else "dashboard.html")
    cache=HourlyCache()
    src=pair=None
    last=None
    opened=False
    def render(status,message,refresh):
        report.atomic(target,report.monitor(src,pair,status,message,int(time.time()),
                                            source,args.view_only,refresh))
    with ExitStack() as stack:
        db=None if args.view_only else stack.enter_context(closing(follow.connect(folder/"paper.sqlite3")))
        try:
            while True:
                try:
                    src,status,note=observe(source,db,cache,args.view_only)
                except RECOVERABLE as ex:
                    src,status,note=None,"Paused",str(ex)
                if db is not None:
                    try:
                        pair=follow.read_pair(db)
                    except RECOVERABLE as ex:
                        pair,status,note=None,"Paused",str(ex)
                stamp=src["quote"]["t"] if src else None
                if (stamp,status,note)!=last:
                    print(local(int(time.time()),"%H:%M:%S"),status,"|",note,flush=True)
                    if pair and status=="Following":
                        print("  "+"  |  ".join(
                            f"{k} {v['equity']:,.2f} {v['action']} / {v['reason']}"
                            for k,v in pair["accounts"].items()),flush=True)
                    last=(stamp,status,note)
                if args.once and status in ("Following","Viewing"):
                    status,note="Snapshot","This is a single reading. Run without --once to keep updating."
                try:
                    render(status,note,not args.once)
                except PermissionError:
                    if args.once or not opened: raise
                    print("Dashboard file in use. Retrying shortly.",flush=True)
                if not opened:
                    open_report(target,not args.no_open)
                    opened=True
                if args.once:
                    return
                time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            print("\nV2 stopped. Lesson 3 was left alone.")
            render("Stopped","Saved V2 snapshot. Run the same command to resume.",False)

def name(value):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}",value) or re.fullmatch(
            r"(?i)CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]",value):
        raise argparse.ArgumentTypeError("Use 1-32 letters, digits, underscores or hyphens and avoid reserved device names.")
    return value

def main(argv=None):
    p=argparse.ArgumentParser(description="Practice Bot V2 | Only simulated trades. No keys. No real orders.")
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--offline",action="store_true",help="Reproduce Lesson 5 using bundled candles and exit.")
    mode.add_argument("--view-only",action="store_true",help="Read Lesson 3 only, with no price requests or V2 trades.")
    mode.add_argument("--export",action="store_true",help="Write the selected V2 log to a local CSV and exit.")
    p.add_argument("--project",type=Path,help="Path to the original CryptoPracticeBot folder.")
    p.add_argument("--session",type=name,default="first",help="Lesson 3 session name. Default is first.")
    p.add_argument("--run",type=name,default="first",help="V2 run name. Use a new name to start flat again.")
    p.add_argument("--no-open",action="store_true",help="Write HTML without opening the default browser.")
    p.add_argument("--once",action="store_true",help="Take one snapshot and exit, with automatic refresh off.")
    args=p.parse_args(argv)
    folder=OUT/args.session/args.run
    if args.offline:
        return offline(not args.no_open)
    if args.export:
        path=folder/"paper.sqlite3"
        if not path.is_file():
            raise ValueError("No matching V2 paper account. Start V2 first or check --session and --run.")
        target=folder/"observations.csv"
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            follow.write_csv(db,target)
        print("Saved",target)
        return
    return monitor(args,folder)

if __name__=="__main__":
    try:
        main()
    except RECOVERABLE as error:
        sys.exit(f"V2 stopped. {error}")
