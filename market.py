"""Read-only public data and forward paper trading. No account or credentials."""
from __future__ import annotations
import csv
import json
import sqlite3
import time
from dataclasses import asdict
from email.utils import parsedate_to_datetime
from pathlib import Path
from http.client import HTTPException
from urllib.request import Request, build_opener, HTTPRedirectHandler

from engine import Bar, Rules, Wallet, signal, utc, valid_price, validate

ROOT = "https://api.kraken.com/0/public/"
INTERVALS = (60, 1440)
MAX_GAP = 180  # If observations stop, never backfill at old prices.

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def public(resource: str):
    if resource not in ["Ticker?pair=XXBTZUSD"] + [f"OHLC?pair=XBTUSD&interval={n}" for n in INTERVALS]:
        raise ValueError("Only the public BTC/USD price feeds are supported.")
    req = Request(ROOT + resource, headers={"User-Agent": "CryptoPracticeBot/1.0",
                                          "Accept": "application/json", "Cache-Control": "no-cache"})
    with build_opener(NoRedirect).open(req, timeout=12) as response:
        raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("Oversize response.")
        dt = response.headers.get("Date")
        if (not dt or abs(parsedate_to_datetime(dt).timestamp() - time.time()) > 90 or
                int(response.headers.get("Age","0")) > 90):
            raise ValueError("Missing or old response date. Check network and clock.")
    return json.loads(raw)

def payload(data):
    if not isinstance(data, dict) or data.get("error") != []:
        raise ValueError("The public feed returned an error.")
    result = data.get("result")
    if not isinstance(result, dict) or "XXBTZUSD" not in result:
        raise ValueError("Unexpected market or missing data.")
    return result["XXBTZUSD"]

def completed(data, step, now, minimum):
    rows = payload(data)
    if not isinstance(rows, list) or not rows or int(rows[-1][0]) != now // step * step:
        raise ValueError("Unexpected active candle time. Check clock and try later.")
    # Kraken includes the open candle as its last row. Discard it entirely.
    bars = [Bar(int(v[0]), float(v[1]), float(v[2]), float(v[3]), float(v[4])) for v in rows[:-1]]
    validate(bars, step, minimum)
    if bars[-1].t + step != now // step * step or int(rows[-2][7]) <= 0:
        raise ValueError("Missing or inactive last completed candle.")
    return bars

def quotes(data):
    values = payload(data)
    bid, ask = float(values["b"][0]), float(values["a"][0])
    if not (valid_price(bid) and valid_price(ask) and bid <= ask):
        raise ValueError("Invalid or crossed bid/ask.")
    # A wide spread blocks entry in observe(). It must not suppress a simulated exit.
    return bid, ask

def fetch_bars(minutes, r):
    result = public(f"OHLC?pair=XBTUSD&interval={minutes}")
    return completed(result, minutes * 60, int(time.time()), r.warm+1)

def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS log(
        t INTEGER PRIMARY KEY, candle INTEGER, bid REAL, ask REAL, fast REAL, slow REAL,
        cash REAL, equity REAL, drawdown REAL, btc REAL, stop REAL, action TEXT, details TEXT)""")
    db.commit()
    return db

def observe(db, bars, step, bid, ask, now, r):
    """One atomic observation. A new session starts flat, without historical fills."""
    validate(bars, step, r.warm)
    bucket = now // step * step
    if (bars[-1].t != bucket - step or not valid_price(bid) or not valid_price(ask)
            or ask < bid):
        raise ValueError("Candle or quote is invalid or stale.")
    sig = signal(bars, r)
    config = {"step":step, "rules":asdict(r), "schema":1, "market":"BTC/USD"}
    with db:
        db.execute("BEGIN IMMEDIATE")
        rec = db.execute("SELECT data FROM state WHERE id=1").fetchone()
        first = rec is None
        if first:
            w, prev, last = Wallet.fresh(r), bucket, now
        else:
            saved = json.loads(rec[0])
            if saved["config"] != config:
                raise ValueError("Different settings in this database. Use another session name.")
            w = Wallet.restore(saved["wallet"])
            prev, last = saved["bucket"], saved["observed"]
            if now <= last:
                raise ValueError("Duplicate or out-of-order observation. Nothing changed.")
        interrupted = (now - last > MAX_GAP or bucket - prev > step)
        boundary = bucket > prev
        note = "Waiting for a new close"
        fill = None
        # Only tighten a stop after the candle that just closed. Stops are checked
        # at sampled bids, never retrospectively filled at an old high or low.
        if boundary and not interrupted:
            w.trail(bars[-1].c, sig, r)
        w.mark(bid, r)
        if w.pos:
            reason = ("Drawdown halt" if w.halted else "Data interruption" if interrupted
                      else "Sampled stop" if bid <= w.pos.stop else
                      "Cross down" if boundary and sig.down else None)
            if reason:
                fill = w.sell(now, bucket, step, bid, reason, r)
            else:
                note = "Holding paper BTC"
        elif w.halted:
            note = "Drawdown halt locked"
        elif first:
            note = "Started flat. Waiting for a future crossover"
        elif interrupted:
            note = "Data interruption. Skipping past signals"
        elif boundary:
            if not sig.up:
                note = "No fresh upward crossover"
            elif ask / bid - 1 > 0.002:
                note = "Wide spread. Entry skipped"
            elif bucket < w.eligible:
                note = "Cooldown. Entry skipped"
            else:
                fill = w.buy(now, bucket, ask, sig, r)
                note = "Size or stop invalid. Entry skipped"
        equity, dd = w.mark(bid, r)
        if fill:
            note = fill["side"] + " / " + fill["reason"]
        state = dict(config=config, wallet=asdict(w), observed=now, bucket=bucket)
        db.execute("INSERT OR REPLACE INTO state VALUES(1,?)", (json.dumps(state, allow_nan=False),))
        db.execute("INSERT INTO log VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (now, bars[-1].t, bid, ask, sig.fast, sig.slow, w.cash, equity, dd,
                    w.pos.qty if w.pos else 0, w.pos.stop if w.pos else None,
                    note, json.dumps(fill, allow_nan=False) if fill else ""))
        return dict(action=note, equity=equity, drawdown=dd, fill=fill, wallet=w, signal=sig)

def export_log(path: Path, dest: Path):
    if not path.is_file():
        raise ValueError("No such paper session. Start watch first.")
    db = sqlite3.connect(path)
    try:
        rows = db.execute("SELECT * FROM log ORDER BY t")
        with dest.open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["observed_utc", "closed_bar_start_utc"]+[x[0] for x in rows.description][2:])
            for row in rows:
                out.writerow([utc(row[0]) + f":{row[0]%60:02d}",utc(row[1]),*row[2:]])
    finally:
        db.close()

def poll(db, minutes, r):
    bars = fetch_bars(minutes, r)
    time.sleep(1.2)
    bid, ask = quotes(public("Ticker?pair=XXBTZUSD"))
    now = int(time.time())
    result = observe(db, bars, minutes * 60, bid, ask, now, r)
    w = result["wallet"]
    print(f"{utc(now)} UTC | bid {bid:,.2f} | paper USD {result['equity']:,.2f} | "
          f"{result['action']}", flush=True)
    if result["fill"]:
        e = result["fill"]
        print(f"  {e['qty']:.8f} BTC at {e['price']:,.2f} | fee USD {e['fee']:.4f}", flush=True)
    if w.halted and not w.pos:
        print("Drawdown halt saved. Review the paper log. This session cannot re-enter.")
        return False
    return True

def watch(path: Path, minutes: int, once: bool, r: Rules):
    print(f"PAPER ONLY | BTC/USD | {minutes} min | public data | Ctrl+C stops monitoring.\n{path}")
    db = connect(path)
    delay = 60
    try:
        while True:
            try:
                if not poll(db, minutes, r) or once:
                    break
                delay = 60
            except (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError, HTTPException) as exc:
                if once or "Different settings" in str(exc):
                    raise
                delay = min(600, delay * 2)
                print(f"No simulated action on error. {exc} Retrying in {delay}s.", flush=True)
            time.sleep(delay)
    except KeyboardInterrupt:
        print("\nStopped. Any open paper position stays in the local file until resumed.")
    finally:
        db.close()
