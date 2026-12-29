"""Lesson 9 | BTC/USD paper log audit and offline V3 risk prototype.

Use in the same folder as v2.py. Python 3.10+. No network or real orders.
    python lesson9.py              # V2 gap audit plus sizing illustration
    python lesson9.py --gaps       # all gaps, including source comparison
    python lesson9.py --stress     # simulated interruptions and risk limits
    python lesson9.py --replay     # fixed Lesson 8 prices, needs lessons 7 and 8
All balances used in the exercises exist only in memory.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from contextlib import closing
from dataclasses import dataclass, replace
import math
from pathlib import Path
import re
import sqlite3
import sys

sys.dont_write_bytecode = True
try:
    from paper_engine import Wallet, Signal, signal, valid_price
    from strategy import RULES, HOUR, context, local, run
except ImportError as exc:
    raise SystemExit("Place lesson9.py beside v2.py, paper_engine.py and strategy.py. " + str(exc)) from exc

ROOT = Path(__file__).resolve().parent
GAP = 180
DAY_LIMIT = .02
LOSS_COUNT = 3
BASE_RISK = .005
REDUCED_RISK = .0025
PEAK_LIMIT = .05
CASH_CAP = .20
CHECKPOINT = 1798473600  # 28 December 2026, 19:00 EAT
STAMP = "%Y-%m-%d %H:%M:%S"


def read_db(path, query, params=()):
    # Use the local file URI so that spaces and # in Windows paths are safe.
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro",
                                 uri=True, timeout=1.0)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        return db.execute(query, params).fetchall()


def load_pairs(path):
    # A single SELECT gives both accounts the same snapshot, even during updates.
    rows = read_db(path, """SELECT t, account, bid, ask, equity, btc, action, reason
        FROM observations WHERE account IN ('Original','V2') ORDER BY t, account""")
    if len(rows) % 2:
        raise ValueError("Incomplete V2 pair. Retry after the next observation.")
    pairs = []
    for i in range(0, len(rows), 2):
        a, b = rows[i:i+2]
        if (a["account"] != "Original" or b["account"] != "V2"
                or any(a[k] != b[k] for k in ("t", "bid", "ask"))
                or not isinstance(a["t"], int)
                or (pairs and a["t"] <= pairs[-1][0]["t"])
                or not valid_price(a["bid"]) or not valid_price(a["ask"])
                or a["bid"] > a["ask"]):
            raise ValueError("Invalid or mismatched observations. Check the run name.")
        pairs.append((a, b))
    return pairs


def source_path(project, session):
    filename = "pair_" + session + ".sqlite3"
    if project:
        folders = [project.expanduser()]
    else:
        folders = [ROOT.parent, ROOT.parent / "CryptoPracticeBot",
                   Path.home() / "AndroidStudioProjects" / "CryptoPracticeBot",
                   Path.home() / "Downloads" / "CryptoPracticeBot"]
    for folder in folders:
        path = folder / "runs" / "lesson3" / filename
        if path.is_file():
            return path
    return None


def read_source(path, pairs):
    if not path or not pairs:
        return {}
    rows = read_db(path, """SELECT t, bid, ask FROM samples
        WHERE strategy='Original' AND t BETWEEN ? AND ? ORDER BY t""",
        (pairs[0][0]["t"], pairs[-1][0]["t"]))
    return {r["t"]: (r["bid"], r["ask"]) for r in rows}


def audit(pairs, source):
    if not pairs:
        raise ValueError("No paired quotes to inspect.")
    stamps = sorted(source)
    gaps, checked, checkpoint = [], 0, None
    for left, right in zip(pairs, pairs[1:]):
        a, b = left[0], right[0]
        t0, t1 = a["t"], b["t"]
        seconds = t1 - t0
        crossed = t1 // HOUR - t0 // HOUR
        if t0 < CHECKPOINT <= t1:
            checkpoint = (right, seconds)
        if seconds <= GAP:
            checked += crossed
            continue
        endpoints = all(source.get(r["t"]) == (r["bid"], r["ask"]) for r in (a, b))
        extra = bisect_left(stamps, t1) - bisect_right(stamps, t0) if endpoints else None
        gaps.append(dict(start=t0, end=t1, seconds=seconds, crossed=crossed, extra=extra,
                         held=[r["account"] for r in left if r["btc"] > 0],
                         actions=[r["action"] for r in right]))
    elapsed = pairs[-1][0]["t"] // HOUR - pairs[0][0]["t"] // HOUR
    missed = sum(g["crossed"] for g in gaps)
    if checked + missed != elapsed:
        raise ValueError("Close counts do not reconcile.")
    return dict(gaps=gaps, checked=checked, missed=missed, elapsed=elapsed,
                checkpoint=checkpoint)


def duration(n):
    hours, rest = divmod(n, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def show_audit(args):
    path = ROOT / "output" / args.session / args.run / "paper.sqlite3"
    pairs = load_pairs(path)
    if not pairs:
        print("No V2 observations found at", path)
        print("Check --session and --run. No file was created.")
        return False
    source = {}
    try:
        source = read_source(source_path(args.project, args.session), pairs)
    except (sqlite3.Error, OSError) as exc:
        print("Lesson 3 comparison unavailable.", exc)
    data = audit(pairs, source)
    gaps = data["gaps"]
    print("\nLESSON 9  |  SAVED PAPER LOG  |  EAT  |  read only")
    print(local(pairs[0][0]["t"], STAMP), "to", local(pairs[-1][0]["t"], STAMP))
    print(f"{len(pairs)} quotes each  |  {len(gaps)} gaps over 3 min")
    print(f"Hour boundaries {data['elapsed']}  =  checked {data['checked']}  "
          f"+ unverified {data['missed']}")
    print("Only whole-hour boundaries between the first and last accepted quotes count.")
    for i, r in enumerate(pairs[-1]):
        buys = sum(pair[i]["action"] == "BUY" for pair in pairs)
        sells = sum(pair[i]["action"] == "SELL" for pair in pairs)
        print(f"{r['account']:<10} {buys} buys, {sells} sells  |  {r['btc']:.8f} BTC  "
              f"|  equity USD {r['equity']:,.2f}")
    if data["checkpoint"]:
        checkpoint, delta = data["checkpoint"]
        status = "checked" if delta <= GAP else "unverified due to a gap"
        print("28 Dec 2026 19:00", status, "|", " / ".join(r["action"] for r in checkpoint))
    if not gaps:
        print("No intervals exceeded 180 seconds in this saved period.")
        return True
    print("Source check  |  gaps with extra Lesson 3 quotes",
          sum(bool(g["extra"]) for g in gaps), "| no extra quotes",
          sum(g["extra"] == 0 for g in gaps), "| unknown",
          sum(g["extra"] is None for g in gaps))
    print("Longest gap", duration(max(g["seconds"] for g in gaps)),
          "| Gaps starting with an open paper position", sum(bool(g["held"]) for g in gaps))
    print("\nGAPS  |  Times of adjacent V2 quotes, not exact outage times")
    visible = gaps if args.gaps else gaps[-10:]
    if len(visible) < len(gaps):
        print("Latest 10 only. Use --gaps for all intervals.")
    for i, g in enumerate(visible, len(gaps)-len(visible)+1):
        print(f"{i:>3}  {local(g['start'], '%d %b %H:%M:%S')} -> "
              f"{local(g['end'], '%d %b %H:%M:%S')}  |  {duration(g['seconds'])}  "
              f"|  unverified closes {g['crossed']}")
        if g["crossed"]:
            first = (g["start"]//HOUR+1)*HOUR
            last = g["end"]//HOUR*HOUR
            print("     Boundary", local(first), ("through " + local(last)) if last != first else "")
        detail = ("unavailable or endpoints differ" if g["extra"] is None
                  else f"{g['extra']} {'quote' if g['extra']==1 else 'quotes'} strictly inside this interval")
        print("     Lesson 3:", detail, "| Held:", ", ".join(g["held"]) or "neither",
              "| Next Original/V2:", "/".join(g["actions"]))
    print("A gap can cross zero or several hours. Logs alone cannot identify the cause.")
    if any(g["extra"] is None for g in gaps):
        print("Check --project and --session if a Lesson 3 comparison was unavailable.")
    return True


@dataclass
class Guard:
    """Additional paper checks for one in-memory V3 exercise."""
    day: str = ""
    last: int = 0
    opening: float = RULES.capital
    previous: float = RULES.capital
    peak: float = RULES.capital
    losses: int = 0
    reduced: bool = False
    pause: str = ""
    halt: str = ""

    def mark(self, t, equity, manual=False):
        if t < self.last or not math.isfinite(equity) or equity < 0:
            raise ValueError("Invalid time or equity. No decision.")
        date = local(t, "%Y-%m-%d")
        if self.day != date:
            # The previous observation carries overnight price movement into today.
            self.opening = self.previous
            self.losses = 0
            self.pause = ""
            self.day = date
        self.peak = max(self.peak, equity)
        self.previous = equity
        self.last = t
        if manual:
            self.halt = "Manual emergency stop"
        if not self.halt and equity <= self.peak*(1-PEAK_LIMIT):
            self.halt = "5% peak drawdown"
        if equity <= self.opening*(1-DAY_LIMIT):
            self.pause = "2% daily loss"
        return self.block

    @property
    def block(self):
        return self.halt or self.pause

    def closed(self, t, cash, net):
        if not math.isfinite(net):
            raise ValueError("Invalid trade result.")
        self.mark(t, cash)
        if net < 0:
            self.reduced = True
            self.losses += 1
        else:
            self.losses = 0
            if net > 0:
                self.reduced = False
        if self.losses >= LOSS_COUNT and not self.pause:
            self.pause = "Three consecutive losses today"

    def budget(self, cash):
        # Called only when flat, after marking cash at the current observation.
        if self.block or cash <= 0:
            return 0.0
        fraction = REDUCED_RISK if self.reduced else BASE_RISK
        return max(0.0, min(cash*fraction,
                            cash - self.opening*(1-DAY_LIMIT),
                            cash - self.peak*(1-PEAK_LIMIT)))

    def enter(self, w, t, ask, sig):
        if w.pos or w.halted or not valid_price(ask):
            return None
        self.mark(t, w.cash)
        risk = self.budget(w.cash)
        if risk <= 0:
            return None
        rules = replace(RULES, risk=risk/w.cash, cap=CASH_CAP)
        # Existing wallet rounds BTC down and includes both sides' assumed costs.
        return w.buy(t, t//HOUR*HOUR, ask, sig, rules)


def close_trade(w, guard, t, bid, reason):
    event = w.sell(t, t//HOUR*HOUR, HOUR, bid, reason, RULES)
    guard.closed(t, w.cash, event["pnl"])
    return event


def resume(w, guard, prev, t, bid, manual=False):
    """One recovery drill, with a fresh simulated bid. No interpolation."""
    if t <= prev or not valid_price(bid):
        raise ValueError("Use a later valid paper observation.")
    guard.mark(t, w.value(bid, RULES), manual)
    reason = guard.block or ("Feed gap" if t-prev > GAP else "")
    if w.pos and not reason and bid <= w.pos.stop:
        reason = "Sampled stop"
    if w.pos and reason:
        return close_trade(w, guard, t, bid, reason)
    return {"side": "SKIP" if reason else "WAIT", "reason": reason or "Observe"}


def demo_order(distance):
    # Hypothetical signal for a unit test. This is not a market observation.
    w, g = Wallet.fresh(RULES), Guard()
    ask = 50000.
    sig = Signal(2., 1., distance/RULES.multiple, True, False)
    event = g.enter(w, CHECKPOINT, ask, sig)
    if not event:
        raise ValueError("Could not reproduce the illustrative order.")
    return w, g, event


def show_size():
    print("\nV3 SIZING DRILL  |  Synthetic USD 50,000 ask  |  USD 1,000 virtual cash")
    print("Stop distance    BTC size     Cash used   Planned loss at stop")
    for distance in (250., 1000., 2000.):
        w, g, fill = demo_order(distance)
        print(f"{distance:>10,.2f}     {fill['qty']:.8f}   {fill['paid']:>10,.2f}   "
              f"{fill['risk_usd']:>12.2f}")
    print("Stop distance is measured from the simulated fill, in USD per BTC.")
    print("This V3 exercise cannot change the running V2 bot.")


def stress():
    show_size()
    t = CHECKPOINT
    print("\nINTERRUPTION  |  The same hypothetical trade in two situations")
    normal, g, initial = demo_order(1000.)
    at_stop = resume(normal, g, t, t+60, initial["stop"])
    gap, g, _ = demo_order(1000.)
    after_gap = resume(gap, g, t, t+480, 47000.)
    print(f"Planned stop at {initial['stop']:,.2f}  |  simulated net USD {at_stop['pnl']:+.2f}")
    print(f"Next bid 47,000 after 8 min  |  simulated net USD {after_gap['pnl']:+.2f}")
    flat = resume(Wallet.fresh(RULES), Guard(), t, t+480, 47000.)
    print("Starting flat after the same gap  | ", flat["side"], flat["reason"])

    print("\nCONTROL CHECKS  |  Separate synthetic cases")
    g = Guard()
    g.mark(t, 1000.)
    g.closed(t+60, 995., -5.)
    print(f"One loss  |  next planned risk USD {g.budget(995.):.4f} before rounding")
    g.closed(t+120, 993., -2.)
    g.closed(t+180, 991., -2.)
    print("Losing streak  | ", g.block, "| Next budget", g.budget(991.))
    g.mark(t+5*HOUR, 991.)
    print("Midnight EAT  |  daily pause cleared. Smaller sizing remains until a win.")
    day = Guard()
    day.mark(t, 981.)
    print(f"One dollar above daily floor  |  risk budget USD {day.budget(981.):.2f}")
    print("Daily threshold  | ", day.mark(t+60, 980.))
    print("Peak threshold   | ", day.mark(t+120, 950.))
    print("Next day         | ", day.mark(t+5*HOUR, 955.))
    manual, g, _ = demo_order(1000.)
    event = resume(manual, g, t, t+60, 50000., manual=True)
    print("Emergency drill  | ", event["side"], event["reason"], "| New entries blocked")
    print("Only the in-memory example is stopped. V2 remains unchanged.")


def simulate(bars, start):
    """One continuous, bar-based replay with V2 entries and separate V3 controls."""
    w, g = Wallet.fresh(RULES), Guard()
    trades, entries, equity = [], [], []
    for i in range(start, len(bars)):
        b = bars[i]
        sig = signal(bars[i-RULES.warm:i], RULES)
        g.mark(b.t, w.value(b.o, RULES))
        if w.pos:
            exit_at_open = (g.block or ("Drawdown halt" if w.halted else "")
                            or ("Gap below stop" if b.o <= w.pos.stop else "")
                            or ("Cross down" if sig.down else ""))
            if exit_at_open:
                trades.append(close_trade(w, g, b.t, b.o, exit_at_open))
        elif sig.up and not context(bars, HOUR, i).reason("V2"):
            budget = g.budget(w.cash)
            fill = g.enter(w, b.t, b.o, sig)
            entries.append((b.t, budget, fill, g.block))
        # Full bars cannot model an interruption between two live bids.
        if w.pos and b.l <= w.pos.stop:
            trades.append(close_trade(w, g, b.t, w.pos.stop, "Stop"))
        w.trail(b.c, signal(bars[i+1-RULES.warm:i+1], RULES), RULES)
        # Attribute the closing mark to the ending hour, before the new EAT day.
        end = b.t + HOUR - 1
        if w.pos and i == len(bars)-1:
            trades.append(close_trade(w, g, end, b.c, "End of test"))
        val, dd = w.mark(b.c, RULES)
        g.mark(end, val)
        equity.append(val)
    pnl = sum(trade["pnl"] for trade in trades)
    if not math.isclose(RULES.capital+pnl, w.cash, abs_tol=1e-7, rel_tol=0):
        raise ValueError("Replay cash does not reconcile.")
    return dict(count=len(trades), pnl=pnl, dd=w.max_dd, fees=w.fees, trades=trades,
                entries=entries, equity=equity, guard=g)


def comparison():
    try:
        from lesson8 import prices
    except ImportError as exc:
        raise ValueError("Place lesson7.py and lesson8.py in this V2 folder.") from exc
    bars, _ = prices()
    start = next(i for i in range(RULES.warm, len(bars)) if context(bars, HOUR, i))
    old = run(bars, HOUR, "V2", RULES, start)
    new = simulate(bars, start)
    return old, new, bars[start].t, bars[-1].t+HOUR


def show_comparison():
    old, new, start, end = comparison()
    print("\nHISTORICAL EXERCISE  |  Same V2 entry filters, one continuous account each")
    print(local(start), "through", local(end), "EAT  |  USD 1,000 each")
    print("Version          Trades     Net USD    Fees USD   Worst close drop")
    for label, data in (("V2", old), ("V3 exercise", new)):
        print(f"{label:<15} {data['count']:7d}  {data['pnl']:10.2f}  "
              f"{data['fees']:10.2f}  {data['dd']:14.2%}")
    print("V3 eligible signals, EAT  |  planned risk before BTC rounding")
    for t, amount, event, block in new["entries"]:
        note = f"{event['qty']:.8f} BTC" if event else "SKIP " + (block or "cooldown or size")
        print(f"  {local(t)}  USD {amount:5.2f}  {note}")
    print("This uses completed candles and simulated costs. It cannot reconstruct missing quotes.")
    print("No reset at the Lesson 8 split. These few trades do not establish future returns.")


def valid_name(value):
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", value)
            or re.fullmatch(r"(?i)CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", value)):
        raise argparse.ArgumentTypeError("Choose a valid V2 session or run name.")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--gaps", action="store_true", help="Show every V2 gap and its boundaries.")
    modes.add_argument("--stress", action="store_true", help="Run synthetic tests only.")
    modes.add_argument("--replay", action="store_true", help="Run the historical exercise only.")
    parser.add_argument("--session", default="first", type=valid_name)
    parser.add_argument("--run", default="first", type=valid_name)
    parser.add_argument("--project", type=Path, help="Original CryptoPracticeBot folder for Lesson 3.")
    args = parser.parse_args()
    if args.stress:
        stress()
    elif args.replay:
        show_comparison()
    else:
        show_audit(args)
        if not args.gaps:
            show_size()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, OSError, sqlite3.Error, ArithmeticError, KeyError, IndexError) as exc:
        sys.exit(f"Lesson 9 could not complete the check. {exc}")
