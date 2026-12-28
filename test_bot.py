"""Offline tests. Run python -m unittest -v from the extracted folder."""
from dataclasses import asdict, replace
from pathlib import Path
import csv
import math
import json
import tempfile
import unittest
from unittest.mock import patch

import bot
import engine
import market

R = engine.Rules()
H = 3600
B = H * 480000

def candles(prices):
    return [engine.Bar(B+i*H,p,p+1,p-1,p) for i,p in enumerate(prices)]

def history():
    return candles([100]*31+[104])

def observation(db, series, offset=15, bid=104, ask=104.01):
    return market.observe(db,series,H,bid,ask,series[-1].t+H+offset,R)

def feed(bars):
    rows = [[b.t, b.o, b.h, b.l, b.c, b.c, 20, 10] for b in bars]
    return {"error":[],"result":{"XXBTZUSD":rows}}

class Strategy(unittest.TestCase):
    def test_needs_prior_bar_and_cross(self):
        with self.assertRaises(ValueError):
            engine.signal(history()[:30],R)
        self.assertFalse(engine.signal(history()[:-1],R).up)
        self.assertTrue(engine.signal(history(),R).up)
        self.assertFalse(engine.signal(candles([100]*31+[104,105]),R).up)
        self.assertTrue(engine.signal(candles([100]*31+[90]),R).down)

    def test_no_lookahead(self):
        # Signal closes at 104. Model must buy at the NEXT open of 111.
        bars = history()+[engine.Bar(B+32*H,111,132,110,130)]
        a = engine.backtest(bars,H,R)
        self.assertEqual(a["events"][0]["t"],bars[-1].t)
        self.assertAlmostEqual(a["events"][0]["price"],111*(1+R.slip))
        self.assertEqual(a["events"][1]["reason"],"End of test")
        bars[-1] = replace(bars[-1],h=112,c=111)
        self.assertEqual(a["events"][0],engine.backtest(bars,H,R)["events"][0])

    def test_same_bar_stop(self):
        bars = history()+[engine.Bar(B+32*H,105,120,70,118)]
        res = engine.backtest(bars,H,R)
        self.assertEqual(res["events"][1]["reason"],"Stop")
        self.assertAlmostEqual(res["equity"],995,places=5)

    def test_gap_can_exceed_budget(self):
        bars = history()+[engine.Bar(B+32*H,105,106,104,105),engine.Bar(B+33*H,70,71,68,69)]
        e = engine.backtest(bars,H,R)["events"][-1]
        self.assertEqual(e["reason"],"Gap below stop")
        self.assertAlmostEqual(e["price"],70*(1-R.slip))
        self.assertLess(e["pnl"],-5)

    def test_cash_cap_and_risk_rounding(self):
        for span in (0.01,1,5,20):
            sig = replace(engine.signal(history(), R),span=span)
            w = engine.Wallet.fresh(R)
            e = w.buy(B,B,100,sig,R)
            self.assertLessEqual(e["risk_usd"],R.capital*R.risk+1e-10)
            self.assertLessEqual(e["paid"],R.capital*R.cap+1e-10)
            self.assertIsNone(w.buy(B,B,100,sig,R))
            self.assertAlmostEqual(w.value(e["stop"],R),1000-e["risk_usd"])
        self.assertIsNone(engine.Wallet.fresh(R).buy(B,B,1,sig,R))

    def test_trail_and_cooldown(self):
        sig = engine.signal(history(), R)
        w = engine.Wallet.fresh(R)
        w.buy(B,B,104,sig,R)
        w.trail(140,sig,R)
        high = w.pos.stop
        w.trail(90,sig,R)
        self.assertEqual(w.pos.stop, high)
        w.sell(B,B,H,138,"test",R)
        for i in range(4):
            self.assertIsNone(w.buy(B+i*H,B+i*H,100,sig,R))
        self.assertIsNotNone(w.buy(B+4*H,B+4*H,100,sig,R))

    def test_drawdown_latch(self):
        w = engine.Wallet.fresh(R)
        w.cash = 949
        w.mark(100,R)
        w.cash = 1100
        w.mark(100,R)
        self.assertTrue(w.halted)
        self.assertIsNone(w.buy(B,B,104,engine.signal(history(),R),R))

    def test_flat_prices_no_buys(self):
        a = engine.backtest(candles([100]*80),H,R)
        self.assertEqual(a["ret"],0)
        self.assertEqual(a["count"],0)
        self.assertIsNone(a["expectancy"])
        self.assertLess(a["hold"],0)

    def test_bad_series(self):
        for bad in (engine.Bar(B,1,2,1,1),engine.Bar(B+H,1,0,1,1),
                    engine.Bar(B+H,100,101,99,math.nan),engine.Bar(B+H*2,1,2,1,1)):
            with self.assertRaises(ValueError):
                engine.validate([candles([100])[0], bad],H)
        with self.assertRaises(ValueError):
            engine.Rules(fast=90,slow=30)

    def test_cash_reconciliation_and_fixed_data(self):
        for n, count, end_cash in ((60,11,992.05016),(1440,14,984.04130)):
            bars = bot.existing(n)
            self.assertEqual(len(bars),720)
            for factor in (0,1,2):
                r = replace(R,fee=R.fee*factor,slip=R.slip*factor)
                a = engine.backtest(bars,n*60,r)
                self.assertAlmostEqual(a["equity"],1000+sum(e["pnl"] or 0 for e in a["events"]))
                self.assertAlmostEqual(a["fees"],sum(e["fee"] for e in a["events"]))
                self.assertAlmostEqual(a["equity"],a["curve"][-1][1])
                self.assertTrue(all(x["cash"]>=0 for x in a["events"]))
                if factor == 1:
                    self.assertEqual(a["count"],count)
                    self.assertAlmostEqual(a["equity"],end_cash,places=4)

class Paper(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "test.db"
        self.db = market.connect(self.path)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def enter(self):
        observation(self.db,history()[:-1],H-30)
        result = observation(self.db,history())
        self.assertEqual(result["fill"]["side"],"BUY")
        return result

    def test_skip_initial_signal(self):
        self.assertIsNone(observation(self.db,history())["fill"])

    def test_restart_avoids_duplicate(self):
        first = self.enter()
        self.db.close()
        self.db = market.connect(self.path)
        again = observation(self.db,history(),45)
        self.assertEqual(first["wallet"].pos,again["wallet"].pos)
        self.assertIsNone(again["fill"])
        with self.assertRaises(ValueError):
            observation(self.db,history(),45)
        self.assertEqual(self.db.execute("SELECT count(*) FROM log").fetchone()[0],3)
        csvfile = self.path.with_suffix(".csv")
        market.export_log(self.path,csvfile)
        with csvfile.open() as f:
            self.assertEqual(len(list(csv.reader(f))),4)

    def test_interrupt_exits_at_current_bid(self):
        self.enter()
        exit = observation(self.db,history(),300,106,107)["fill"]
        self.assertEqual(exit["reason"],"Data interruption")
        self.assertAlmostEqual(exit["price"],106*(1-R.slip))

    def test_watch_drawdown_halts(self):
        self.enter()
        r = observation(self.db,history(),60,1,1.01)
        self.assertTrue(r["wallet"].halted)
        self.assertEqual(r["fill"]["reason"],"Drawdown halt")
        self.assertIsNone(r["wallet"].pos)

    def test_stop_at_next_seen_bid(self):
        self.enter()
        e = observation(self.db,history(),70,97,97.1)["fill"]
        self.assertEqual(e["reason"],"Sampled stop")
        self.assertAlmostEqual(e["price"],97*(1-R.slip))

    def test_wide_spread(self):
        observation(self.db,history()[:-1],H-30)
        r = observation(self.db,history(),bid=100,ask=103)
        self.assertIn("spread",r["action"])
        self.assertIsNone(r["fill"])

    def test_skip_old_signal_on_resume(self):
        observation(self.db,history()[:-1])
        r = observation(self.db,history())
        self.assertIsNone(r["fill"])
        self.assertIn("interruption",r["action"])

    def test_no_updates_on_bad_input(self):
        self.enter()
        old = self.db.execute("SELECT data FROM state").fetchone()
        with self.assertRaises(ValueError):
            observation(self.db,history(),H+12)
        with self.assertRaises(ValueError):
            observation(self.db,history(),20,bid=105)
        self.assertEqual(old,self.db.execute("SELECT data FROM state").fetchone())

    def test_unfinished_bar_dropped(self):
        raw = feed(candles([100]*31+[104,9000]))
        bars = market.completed(raw,H,B+H*32+1,31)
        self.assertEqual(bars,history())
        with self.assertRaises(ValueError):
            market.completed(raw,H,B+H*33,31)
        raw["error"] = ["service offline"]
        with self.assertRaises(ValueError):
            market.completed(raw,H,B+H*32,31)

    def test_invalid_quote(self):
        for bid,ask in ((0,1),(2,1),("nan",2),(3,"inf")):
            with self.assertRaises(ValueError):
                market.quotes({"error":[],"result":{"XXBTZUSD":{"b":[bid],"a":[ask]}}})

    def test_public_reader_allowlist(self):
        with self.assertRaises(ValueError):
            market.public("unsupported")

    def test_mock_poll(self):
        raw = feed(candles([100]*31+[104,105]))
        prices = {"error":[],"result":{"XXBTZUSD":{"b":["104.00"],"a":["104.01"]}}}
        with patch("market.public",side_effect=[raw,prices]),patch("market.time.time",return_value=B+32*H+10), \
             patch("market.time.sleep"),patch("builtins.print"):
            self.assertTrue(market.poll(self.db,60,R))
        self.assertEqual(self.db.execute("SELECT equity FROM log").fetchone()[0],1000)

if __name__ == "__main__":
    unittest.main()
