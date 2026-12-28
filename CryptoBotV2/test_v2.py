"""Offline checks. From the V2 folder run python -m unittest -v test_v2."""
import csv
from dataclasses import asdict,replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import paper_engine as engine
import feed
import follow
import report
import strategy
import v2
from strategy import HOUR,DAY,DATA,RULES,context

BARS=engine.load_csv(DATA/"hourly.csv",HOUR)
DAILY=engine.load_csv(DATA/"daily.csv",DAY)
RANGE_SKIP=1798092000    # 24 Dec 2026 09:00 EAT
BOTH_BUY=1798358400      # 27 Dec 2026 11:00 EAT
TREND_SKIP=1797933600    # 22 Dec 2026 13:00 EAT

def quote(t,first,bid=None,spread=.1):
    bars=[b for b in BARS if b.t+HOUR<=t][-720:]
    s=engine.signal(bars,RULES)
    if bid is None: bid=bars[-1].c
    row=dict(t=t,bid=bid,ask=bid+spread,candle=bars[-1].t,fast=s.fast,slow=s.slow)
    return dict(first=first,quote=row),bars

class HistoryTests(unittest.TestCase):
    def test_completed_and_no_lookahead(self):
        i=next(i for i,b in enumerate(BARS) if b.t==RANGE_SKIP)
        ctx=context(BARS,HOUR,i)
        self.assertEqual(ctx,context(BARS[:i],HOUR))
        self.assertEqual(ctx.through,RANGE_SKIP-2*HOUR)
        self.assertAlmostEqual(ctx.fast,46819.80)
        self.assertAlmostEqual(ctx.slow,46340.21)
        self.assertAlmostEqual(ctx.ratio,2.321808,places=5)
        # Later hourly closes within the incomplete 4h interval cannot move the trend.
        altered=BARS[:i-1]+[replace(BARS[i-1],c=BARS[i-1].h)]
        self.assertEqual(context(altered,HOUR).fast,ctx.fast)
        self.assertIsNone(context(BARS[:119],HOUR))

    def test_monday_boundaries(self):
        ctx=context(DAILY,DAY)
        self.assertEqual((ctx.through-4*DAY)%(7*DAY),0)
        self.assertTrue(ctx.through<=DAILY[-1].t+DAY<ctx.through+7*DAY)
        selected=[b.c for b in DAILY if b.t+DAY<=ctx.through and (b.t+DAY-4*DAY)%(7*DAY)==0]
        self.assertAlmostEqual(ctx.slow,sum(selected[-30:])/30)
        self.assertIsNone(context(DAILY[:209],DAY))

    def test_exact_limit_and_zero_average(self):
        ctx=strategy.Context(0,2,1,2,1)
        self.assertTrue(ctx.calm)
        self.assertFalse(replace(ctx,latest_range=2.00001).calm)
        self.assertFalse(replace(ctx,usual_range=0).calm)
        self.assertFalse(replace(ctx,slow=2).trend)

    def test_validation(self):
        with self.assertRaises(ValueError):
            strategy.experiment(BARS[:145]+BARS[146:],HOUR)
        with self.assertRaises(ValueError):
            strategy.experiment(BARS[:90],HOUR)
        with self.assertRaises(ValueError):
            engine.validate([replace(BARS[0],h=float('nan'))],HOUR)

    def test_replay_and_accounting(self):
        study=strategy.studies()  # Includes exact event and curve comparisons to the original.
        for title,(_step,runs) in study.items():
            for scale,group in runs.items():
                self.assertEqual(len({r['history'][0][0] for r in group.values()}),1)
                for r in group.values():
                    self.assertAlmostEqual(r["equity"],1000+sum(e["pnl"] for e in r["trades"]))
                    self.assertEqual(len(r["events"]),2*r["count"])
                    if scale==0: self.assertEqual(r["fees"],0)
                    self.assertTrue(all(e['risk_usd']<=.005*(e['cash']+e['paid'])+.000001
                                        for e in r['events'] if e['side']=='BUY'))
        hourly=study['Hourly'][1][1]
        self.assertEqual((hourly['Original']['count'],hourly['V2']['count']),(11,3))
        self.assertAlmostEqual(hourly['V2']['pnl'],-3.9312,places=3)
        self.assertAlmostEqual(hourly['Original']['pnl'],-3.5464,places=3)
        self.assertEqual(study['Daily'][1][1]['V2']['wins'],0)
        page=report.lesson(study)
        self.assertIn('2.32×',page)
        self.assertEqual(page.count("<svg"),2)
        with tempfile.TemporaryDirectory() as directory:
            report.export_studies(Path(directory),study)
            with (Path(directory)/'comparison.csv').open(encoding='utf-8-sig',newline='') as f:
                self.assertEqual(len(list(csv.DictReader(f))),24)

    def test_public_feed_drops_the_active_bar(self):
        rows=[[b.t,b.o,b.h,b.l,b.c,0,0,10] for b in BARS[-126:]]
        rows[-1][4]="incomplete"
        fake={"error":[],"result":{"XXBTZUSD":rows}}
        self.assertEqual(feed.completed(fake,HOUR,rows[-1][0]+2,124),BARS[-126:-1])
        with self.assertRaises(ValueError):
            feed.completed(fake,HOUR,rows[-1][0]+HOUR,124)
        with self.assertRaises(ValueError):
            feed.public("unknown")

class FollowTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project=Path(temp.name)/"test #1"
        self.path=Path(temp.name)/"paper.sqlite3"
        self.db=follow.connect(self.path)
        self.addCleanup(self.db.close)
        self.first=None

    def observe(self,t,**kwargs):
        self.first=self.first or t
        src,bars=quote(t,self.first,**kwargs)
        return follow.advance(self.db,src,bars,t+1)

    def test_starts_flat_and_no_duplicate(self):
        self.assertTrue(self.observe(BOTH_BUY+15))
        self.assertFalse(self.observe(BOTH_BUY+15))
        self.observe(BOTH_BUY+75)
        snap=follow.read_pair(self.db)
        self.assertEqual(snap['closes'],0)
        self.assertTrue(all(a['n']==2 and a['buys']==0 for a in snap['accounts'].values()))
        with self.assertRaises(ValueError): self.observe(BOTH_BUY+20)
        src,bars=quote(BOTH_BUY+95,self.first+1)
        with self.assertRaises(RuntimeError): follow.advance(self.db,src,bars,BOTH_BUY+99)
        self.assertEqual(snap,follow.read_pair(self.db))

    def test_range_skips_buy(self):
        self.observe(RANGE_SKIP-35)
        self.observe(RANGE_SKIP+30)
        pair=follow.read_pair(self.db)
        self.assertEqual(pair["closes"],1)
        self.assertEqual(pair["accounts"]["Original"]["action"],"BUY")
        self.assertEqual(pair["accounts"]["V2"]["reason"],"Blocked by range")

    def test_trend_skips_buy(self):
        self.observe(TREND_SKIP-40)
        self.observe(TREND_SKIP+20)
        pair=follow.read_pair(self.db)
        self.assertEqual(pair["accounts"]["Original"]["action"],"BUY")
        self.assertEqual(pair["accounts"]["V2"]["reason"],"Blocked by trend")

    def test_resume_then_interruption(self):
        self.observe(BOTH_BUY-50)
        self.observe(BOTH_BUY+10)
        pair=follow.read_pair(self.db)
        self.assertTrue(all(a['action']=="BUY" for a in pair["accounts"].values()))
        with sqlite3.connect(self.path) as other:
            self.assertFalse(follow.advance(other,*quote(BOTH_BUY+10,self.first),BOTH_BUY+12))
        other.close()
        self.observe(BOTH_BUY+192)
        pair=follow.read_pair(self.db)
        self.assertEqual(pair['gaps'],1)
        self.assertTrue(all(a['closed']==1 and a['reason']=='Feed gap' for a in pair['accounts'].values()))

    def test_sampling_gap_does_not_buy(self):
        self.observe(BOTH_BUY-170)
        self.observe(BOTH_BUY+20)
        pair=follow.read_pair(self.db)
        self.assertEqual(pair['closes'],0)
        self.assertEqual(pair['gaps'],1)
        self.assertTrue(all(a['action']=="SKIP" for a in pair["accounts"].values()))

    def test_wide_spread_then_wait(self):
        self.observe(BOTH_BUY-50)
        self.observe(BOTH_BUY+10,spread=200)
        self.assertEqual(follow.read_pair(self.db)['accounts']['V2']['reason'],'Wide spread')
        self.observe(BOTH_BUY+70)
        self.assertEqual(follow.read_pair(self.db)['accounts']['V2']['buys'],0)

    def test_invalid_prices_age_or_average(self):
        t=RANGE_SKIP+2
        src,bars=quote(t,t)
        for now in (t-5,t+101):
            with self.assertRaises(ValueError): follow.advance(self.db,src,bars,now)
        for change in (dict(ask=10),dict(bid=-1),dict(slow=1.0),dict(candle=t)):
            damaged=dict(src,quote=dict(src['quote'],**change))
            with self.assertRaises(ValueError): follow.advance(self.db,damaged,bars,t)
        self.assertIsNone(follow.read_pair(self.db))

    def test_log_is_read_only_and_dashboard_escapes_text(self):
        src_path=follow.source_db(self.project,"first")
        self.assertIsNone(follow.read_lesson(src_path))
        self.assertFalse(src_path.exists())
        src_path.parent.mkdir(parents=True)
        mock=sqlite3.connect(src_path)
        self.addCleanup(mock.close)
        mock.executescript("""CREATE TABLE pair_state(id INTEGER PRIMARY KEY,data TEXT);
            CREATE TABLE samples(strategy TEXT,t INTEGER,candle INTEGER,bid REAL,ask REAL,fast REAL,
            slow REAL,rsi REAL,cash REAL,equity REAL,drawdown REAL,btc REAL,stop REAL,action TEXT,
            details TEXT,PRIMARY KEY(strategy,t));""")
        cfg=dict(pair="BTC/USD",seconds=HOUR,rules=asdict(RULES))
        for t in (BOTH_BUY-20,BOTH_BUY+40):
            src,bars=quote(t,BOTH_BUY-20)
            q=src['quote']
            for side in ('Original','RSI'):
                mock.execute('INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (side,t,q['candle'],q['bid'],q['ask'],q['fast'],q['slow'],59,1000,1000,0,0,None,'<unsafe>',''))
            mock.execute("INSERT OR REPLACE INTO pair_state VALUES(1,?)",(json.dumps(dict(t=t,config=cfg)),))
            mock.commit()
        before=src_path.read_bytes()
        src=follow.read_lesson(src_path)
        self.assertEqual(src["facts"]["crosses"],1)
        self.assertEqual(src["facts"]["closes"],1)
        page=report.monitor(src,None,"Viewing","<danger>",t,src_path,True)
        self.assertNotIn("<unsafe>",page)
        self.assertIn("&lt;danger&gt;",page)
        with patch("v2.time.time",return_value=t+1),patch("feed.fetch",return_value=bars) as fetch:
            cache=v2.HourlyCache()
            self.assertEqual(v2.observe(src_path,None,cache,True)[1],"Viewing")
            fetch.assert_not_called()
            for _ in range(2):
                self.assertEqual(v2.observe(src_path,self.db,cache,False)[1],"Following")
            fetch.assert_called_once()
        with patch("v2.time.time",return_value=t+110),patch("feed.fetch") as fetch:
            self.assertEqual(v2.observe(src_path,self.db,v2.HourlyCache(),False)[1],"Waiting")
            fetch.assert_not_called()
        self.assertEqual(src_path.read_bytes(),before)
        self.assertEqual(follow.read_pair(self.db)['accounts']['V2']['n'],1)

if __name__=="__main__":
    unittest.main()
