"""Self-contained local pages for the paper monitor and the frozen Lesson 5 replay."""
from __future__ import annotations

import csv
from html import escape
from pathlib import Path
import tempfile
import time
from strategy import local, HOUR, ROOT, RULES

CSS = (ROOT / 'style.css').read_text(encoding="utf-8")
CLOCK = "%d %b %Y %H:%M:%S"
DATE = "%d %b %H:%M"

def esc(s):
    return escape(str(s), quote=True)

def money(x):
    return f"{'-' if x<0 else ''}${abs(x):,.2f}"

def net(x):
    return ("+" if x>0 else "") + money(x)

def result(x):
    color = 'red' if x<0 else 'green'
    return f'<b class="{color}">{net(x)}</b>'

def cell(title, value, note):
    return f'<div class="stat"><div class="tiny">{esc(title)}</div><strong>{value}</strong><div class="muted">{esc(note)}</div></div>'

def table(head, rows, highlight=-1):
    """Callers supply escaped strings or formatted numbers in body cells."""
    out=['<div class="scroll"><table><thead><tr>']
    out.extend(f'<th scope="col">{esc(v)}</th>' for v in head)
    out.append('</tr></thead><tbody>')
    for n,row in enumerate(rows):
        out.append('<tr class="pick">' if n==highlight else '<tr>')
        out.extend(f'<td>{val}</td>' for val in row)
        out.append('</tr>')
    out.append('</tbody></table></div>')
    return ''.join(out)

def chart(series, labels, desc, gap=None):
    """Plot time in seconds. Leave breaks in sampled quotes after interruptions."""
    points=[p for seq in series for p in seq]
    if len(points)<2 or points[0][0]==points[-1][0]:
        return '<p class="muted top">The chart needs a second quote.</p>'
    lo,hi=min(v for _,v in points),max(v for _,v in points)
    pad=max((hi-lo)*.085,.10)
    lo-=pad
    hi+=pad
    start=min(t for t,_ in points)
    end=max(t for t,_ in points)
    def x(t): return 82+494*(t-start)/(end-start)
    def y(v): return 16+169*(hi-v)/(hi-lo)
    out=[f'<svg class="plot" role="img" aria-label="{esc(desc)}" xmlns="http://www.w3.org/2000/svg" width="592" height="228" viewBox="0 0 592 228"><title>{esc(desc)}</title>']
    def text(a,b,txt,anchor):
        out.append(f'<text x="{a:.2f}" y="{b:.2f}" text-anchor="{anchor}" font-family="Arial, sans-serif" font-size="16" fill="#466166">{esc(txt)}</text>')
    for i in range(5):
        val=lo+(hi-lo)*i/4
        yy=y(val)
        out.append(f'<path d="M82 {yy:.2f}H576" stroke="#d6e1de" stroke-width="1" />')
        text(74,yy+5,(f'{val:,.2f}' if abs(val)<10000 else f'{val:,.1f}'),'end')
    if lo<1000<hi:
        out.append(f'<path d="M82 {y(1000):.2f}H576" stroke="#637975" stroke-dasharray="3,4" />')
    for k,data in reversed(list(enumerate(series))):
        color=("#007467","#b15621")[k]
        dash=' stroke-dasharray="6 4"' if k else ''
        prev=None
        d=[]
        for t,v in data:
            move=prev is None or (gap and t-prev>gap)
            d.append(f'{"M" if move else "L"}{x(t):.2f} {y(v):.2f}')
            if gap and move:
                out.append(f'<circle cx="{x(t):.2f}" cy="{y(v):.2f}" r="2" fill="{color}"/>')
            prev=t
        out.append(f'<path d="{" ".join(d)}" stroke="{color}" stroke-width="2.7" fill="none" stroke-linejoin="round"{dash}/>')
        out.append(f'<circle cx="{x(data[-1][0]):.2f}" cy="{y(data[-1][1]):.2f}" r="4" fill="{color}"/>')
    fmt="%H:%M" if end-start<20*HOUR else ("%d %b" if end-start<95*86400 else "%b %y")
    for frac,align in ((0,'start'),(.5,'middle'),(1,'end')):
        t=start+(end-start)*frac
        text(x(t),215,local(t,fmt),align)
    legend=''.join(f'<span>{esc(s)}</span>' for s in labels)
    return '<div class="legend">'+legend+'</div>'+''.join(out)+'</svg>'

def atomic(path, content):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=path.parent,delete=False) as f:
        temp=Path(f.name)
        f.write(content)
    try:
        # Windows can briefly lock a file while the browser is loading it.
        for n in range(6):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if n==5: raise
                time.sleep(.15)
    finally:
        temp.unlink(missing_ok=True)

def page(title, label, content, refresh=None):
    script=""
    if refresh is not None:
        script="""<script>
(function(){
const savedAt = """+str(int(refresh*1000))+""";
function next(){
    const elapsed = Date.now()-savedAt;
    if(elapsed>55000 || elapsed< -10000){
        const note=document.getElementById("freshness");
        note.className="alert top";
        note.textContent="Saved snapshot. Check the V2 window and reload this page to see new observations.";
        return;
    }
    setTimeout(function(){location.reload()},15000);
}
next();
})();
</script>"""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{esc(title)} · Crypto Practice Bot</title><style>{CSS}</style></head>
<body><header><div class="wrap bar"><div class="brand"><span class="icon">02</span> Crypto Practice Bot</div>
<div class="flag">{esc(label)}</div></div></header>
<main class="wrap">{content}</main>{script}</body></html>"""

def study_block(title, step, runs):
    base=runs[1]['Original']
    both=runs[1]['V2']
    start=base['history'][0][0]
    end=base['history'][-1][0]+step
    seq=[[(start,RULES.capital)]+[(t+step,v) for t,v,_ in r['history']] for r in (both,base)]
    plot=chart(seq,["V2","Original"],f"{title} paper account values in USD. V2 ends at {money(both['equity'])} and Original ends at {money(base['equity'])}.")
    rows=[[key,r['count'],r['wins'],result(r['pnl']),f"{r['fees']:.2f}",f"{r['dd']:.2%}"] for key,r in runs[1].items()]
    grid=table(['Rule','Trades','Wins','Net USD','Fees USD','Drop'],rows,3)
    delta=both['pnl']-base['pnl']
    note=(f"V2 finished {money(abs(delta))} {'ahead of' if delta>0 else 'behind'} the original. "
          +("It skipped profitable trades as well as losses." if step==HOUR else "Every V2 trade lost money in this sample."))
    desc="Hourly entries · 4-hour trend" if step==HOUR else "Daily entries · weekly trend"
    return f"""<section class="card top"><div class="cap">{desc}</div>
    <h2>{esc(title)} replay</h2><p class="muted">{local(start)} – {local(end)} EAT · {len(seq[0])-1} candles tested</p>
    <div class="two top"><div>{plot}<p class="muted">Simulated account value in USD at each close. The vertical scale shows small changes around $1,000.</p></div>
    <div>{grid}<p class="small top">{note}</p></div></div></section>"""

def export_studies(dst, study):
    dst.mkdir(parents=True,exist_ok=True)
    def save(name,head,rows):
        with (dst/name).open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f)
            writer.writerow(head)
            writer.writerows(rows)
    totals=[]
    choices=[]
    trades=[]
    values=[]
    for title,(step,runs) in study.items():
        for factor in (0,1,2):
            for mode,r in runs[factor].items():
                hist=r['history']
                totals.append([title,mode,factor,local(hist[0][0]),local(hist[-1][0]+step),len(hist),r['count'],r['wins'],
                               r['pnl'],r['fees'],r['equity'],100*r['dd'],r['halt']])
                if factor!=1: continue
                for d in r['decisions']:
                    ctx=d['context']
                    choices.append([title,mode,local(d['t']),local(ctx.through),ctx.fast,ctx.slow,
                        ctx.latest_range,ctx.usual_range,ctx.ratio,'SKIP' if d['block'] else 'BUY',d['block']])
                for e in r['trades']:
                    trades.append([title,mode,local(e['opened']),local(e['t']),e['reason'],e['entry'],e['price'],
                                   e['qty'],e['entry_fee']+e['fee'],e['pnl'],e['cash']])
                for t,v,dd in hist:
                    values.append([title,mode,local(t+step),v,dd*100])
    save('comparison.csv',['timeframe','rule','cost_multiplier','start_EAT','end_EAT','bars','trades','wins','net_usd','fees_usd','end_usd','max_drop_pct','halted'],totals)
    save('decisions.csv',['timeframe','rule','decision_EAT','trend_through_EAT','trend_sma10','trend_sma30','true_range','prior_mean_14','ratio','action','blocked_by'],choices)
    save('trades.csv',['timeframe','rule','entry_bar_EAT','exit_bar_EAT','reason','entry_price','exit_price','btc','fees_usd','net_usd','cash_after_usd'],trades)
    save('equity.csv',['timeframe','rule','close_EAT','value_usd','drop_pct'],values)

def lesson(study):
    hourly=study['Hourly'][1]
    normal=hourly[1]
    orig, v2 = normal['Original'], normal['V2']
    fees_saved=orig['fees']-v2['fees']
    cards=''.join([cell("Original",result(orig['pnl']),f"{orig['count']} hourly trades"),
                   cell("V2",result(v2['pnl']),f"{v2['count']} hourly trades"),
                   cell("Fees saved",money(fees_saved),"V2 vs original"),
                   cell("V2 worst drop",f"{v2['dd']:.2%}",f"Original · {orig['dd']:.2%}")])
    panels=''.join(study_block(title,*info) for title,info in study.items())
    cost_rows=[]
    for mult,name in ((0,"No costs"),(1,"Lesson costs"),(2,"Double costs")):
        cost_rows.append([name,f"{mult*RULES.fee:.2%}",f"{mult*RULES.slip:.2%}",result(hourly[mult]['Original']['pnl']),result(hourly[mult]['V2']['pnl'])])
    costs=table(['Hourly replay','Fee','Slippage','Original net','V2 net'],cost_rows,1)
    original_trades={e["opened"]:e["pnl"] for e in orig['trades']}
    log=[]
    for d in v2["decisions"]:
        t,ctx=d["t"],d["context"]
        why="Buy" if not d["block"] else f"Skip · {esc(d['block'])}"
        ratio=f"{ctx.ratio:.2f}×" if ctx.ratio is not None else "Unknown"
        log.append([local(t,DATE),"Up" if ctx.trend else "Flat / down",ratio,why,
                    result(original_trades[t]) if t in original_trades else "—"])
    choices=table(['Decision · EAT','4-hour trend','Range','V2 action','Original trade net'],log)
    body=f"""<div class="cap">Lesson 05 &nbsp; / &nbsp; BTC · USD &nbsp; / &nbsp; Paper trading</div>
    <h1 class="serif">Which buys should the bot skip?</h1>
    <p class="lead">Start with the same $1,000 in each account. V2 traded less often and paid {money(fees_saved)} less in fees on the hourly sample. It still finished {money(abs(v2['pnl']-orig['pnl']))} behind the original. One missed winner helps explain why.</p>
    <div class="four top">{cards}</div>
    <p class="muted top">Historical replay · 28 November to 28 December 2026 · Net results include assumed trading costs. Your running Lesson 3 session has its own balances.</p>
    <nav class="row strip small"><a href="#start">Open the dashboard</a><a href="#rules">Learn the rules</a><a href="#quiz">Try a decision</a><a href="#compare">See the results</a><a href="#practice">Your next close</a></nav>

    <section class="more" id="start"><div class="cap">01 &nbsp; / &nbsp; On your Windows laptop</div><h2>Keep Lesson 3 running</h2>
    <div class="two"><div class="card"><h3>1 &nbsp; Open a separate folder</h3>
    <p>Leave the PowerShell window running <code>python lesson3.py watch</code> alone. In Downloads, right-click <b>CryptoBotV2.zip</b> and choose <b>Extract All</b>. Keep the default <b>CryptoBotV2</b> folder separate from CryptoPracticeBot.</p>
    <p>Open the extracted folder containing <code>v2.py</code>. Click the File Explorer address bar, type <code>powershell</code> and press Enter. In this second window run</p>
    <pre>python .&#92;v2.py</pre>
    <p class="muted">Uses your existing Python 3.10+ installation. No extra packages, keys, wallets or deposits. Stop V2 alone with Ctrl+C in this second window.</p></div>
    <div class="card"><h3>2 &nbsp; Check the dashboard</h3><p>Your browser should open a local HTML file. If it stays closed, open <code>output&#92;first&#92;first&#92;dashboard.html</code> in the V2 folder. Keep the second terminal open while watching.</p>
    <p><b>Lesson 3</b> shows the existing Original and RSI accounts. <b>New comparison</b> starts two fresh accounts on the first accepted quote. Both begin in cash. They share the same sampled prices.</p>
    <p class="soft top">Compare the two accounts inside <b>New comparison</b>. The earlier Lesson 3 accounts may have started hours or days before V2.</p></div></div>
    <details><summary>If the dashboard says it is waiting</summary><div>
    <p>Look at the first terminal. The paired watcher prints <b>Two paper accounts</b> and normally logs a quote about once a minute. Running <code>python lesson3.py</code> by itself prints a study and exits. Start <code>python lesson3.py watch</code> in your original folder only if there is no active watcher.</p>
    <p>If Lesson 3 is active elsewhere, stop only V2 with Ctrl+C and point it to your project from the V2 folder.</p>
    <pre>python .&#92;v2.py --project "$HOME&#92;AndroidStudioProjects&#92;CryptoPracticeBot" --session first</pre>
    <p>If the Lesson 3 window shows <code>pair_test.sqlite3</code>, substitute <code>test</code> for <code>first</code>. If it reports a network problem, let it retry. Check the Windows clock and keep the laptop awake.</p>
    <p>You can still read your logs without contacting Kraken by adding <code>--view-only</code>, or run the frozen study with <code>python .&#92;v2.py --offline</code>.</p></div></details></section>

    <section id="rules" class="more"><div class="cap">02 &nbsp; / &nbsp; The decision</div><h2>Three checks before a buy</h2>
    <div class="three"><article class="card"><div class="cap">01 · New hourly cross</div><h3 class="top">Has momentum changed?</h3>
    <p class="small">Average the last 10 completed hourly closing prices. Compare that number with the average of the last 30. A fresh cross means the fast average was at or below the slow one, then moved above it.</p><p class="small">If the fast line stays above, the bot waits. Starting mid-hour never creates an entry.</p></article>
    <article class="card"><div class="cap">02 · Four-hour trend</div><h3 class="top">Does the longer view agree?</h3>
    <p class="small">Take one close per complete four-hour interval. The average of the latest 10 of those closes must be above the average of the latest 30. This check needs no new crossover of its own.</p>
    <p class="small">Four-hour candles close at 03:00, 07:00, 11:00, 15:00, 19:00 and 23:00 EAT. At 09:00 the latest available one closed at 07:00.</p></article>
    <article class="card"><div class="cap">03 · Range limit</div><h3 class="top">Was the hour unusually volatile?</h3>
    <p class="small">The true range spans the highest and lowest of the high, low and previous close. Divide the latest true range by the simple average of the preceding 14 true ranges.</p>
    <p class="small">Up to and including 2× passes. Above 2×, or with a zero denominator, V2 skips the entry. This threshold is an experiment.</p></article></div>
    <p class="soft top"><b>Why return to simple averages?</b> Lessons 3 and 4 tested RSI, EMA and MACD. Keeping the original SMA crossover lets us measure each new filter separately. An entry must also pass the existing risk checks.</p></section>

    <section class="more" id="quiz"><div class="cap">03 &nbsp; / &nbsp; Your turn</div><h2>Replay 24 December at 09:00 EAT</h2>
    <div class="two"><article class="card dark"><div class="cap">BTC/USD · 2026</div><h3 class="top">The hourly averages just crossed up.</h3>
    <p>The four-hour averages are $46,819.80 and $46,340.21. The latest hourly range is $711.80. The previous 14 averaged $306.57.</p>
    <p class="bold">$711.80 ÷ $306.57</p><p class="muted">Which rule would buy, and which would wait? Decide before opening the answer.</p></article>
    <div><details><summary>Reveal the decision</summary><div>
    <p>The trend passes because $46,819.80 is greater than $46,340.21. The range is <b>2.32×</b> its recent average. That exceeds the 2× limit. The original buys, while V2 stays in cash.</p></div></details>
    <details><summary>What happened after the signal?</summary><div><p>The original trade later closed at its trailing stop for a net gain of <b>$1.25</b>. Avoiding a volatile hour can also mean missing a winner. Changing 2× to 2.33× just to admit this trade would tailor the rule to an outcome we already know.</p></div></details>
    <details><summary>Inspect all hourly V2 entry decisions</summary><div>{choices}<p class="muted top">The last column shows what the original trade eventually earned or lost. Future outcomes never enter the buy test. Times refer to the next candle open.</p></div></details></div></div></section>

    <section class="more" id="compare"><div class="cap">04 &nbsp; / &nbsp; Compare the evidence</div><h2>What changed after costs?</h2>
    <p class="lead">Read each table across a single period. All four accounts start together after 30 complete higher-timeframe candles. “Drop” is the largest fall from an earlier account peak at a candle close. Fees are already included in net results.</p>
    {panels}
    <article class="card top"><h3>How sensitive is the result to costs?</h3>
    <div class="two"><div>{costs}<p class="muted top">Fee and slippage assumptions apply on each side. All amounts are simulated US dollars.</p></div>
    <div><p class="small">Slippage means getting a slightly worse price than the one the rule saw. The hourly V2 result turns from {result(hourly[0]['V2']['pnl'])} without costs to {result(v2['pnl'])} with the lesson assumptions.</p>
    <p class="small">Each row runs the full simulation again. Costs affect how much BTC the bot can buy, so simply adding back the fees gives a different answer.</p></div></div></article>
    <details><summary>How the replay works and why Lesson 3 totals differ</summary><div>
    <p>The hourly file contains 835 completed Kraken BTC/USD candles. It extends the earlier history through 28 December. The daily file uses the original 720 candles. Hourly averages use 4-hour closes aligned to UTC. The separate daily experiment uses weekly closes ending Monday at 00:00 UTC. Earlier data warms up the averages. Both the start date and eligible trades can differ from Lesson 3.</p>
    <p>A signal at the close can enter at the following open. A stop breach at the open uses that open. Otherwise the replay fills a touched stop at the stop price before applying slippage and costs. Trailing stops update only after the close. Any final position is sold at the last close. Historical bars cannot tell us the true execution price or spread.</p>
    <p>Each account holds at most one position. It commits at most 20% of cash and sizes for a planned 0.5% loss at the initial stop, including assumed costs. The initial stop is two times the mean of the last 14 true ranges below entry. This mean includes the signal candle. The separate range filter compares that candle with the prior 14.</p>
    <p>After a sale the bot skips the rest of the candle and three full candles. A 5% observed drawdown locks new entries. Gaps can produce bigger losses than the target. Neither a stop nor a drawdown limit guarantees a maximum loss.</p>
    <p>The results reuse historical periods from earlier lessons. They are hypothetical. Three closed trades give us little evidence about how V2 will behave in the future.</p></div></details></section>

    <section class="more" id="practice"><div class="cap">05 &nbsp; / &nbsp; Practice</div><h2>Your next hourly close</h2>
    <div class="card"><ol><li>When the dashboard says <b>Following</b>, note the number of checked closes under New comparison. Check that the quote time is advancing.</li>
    <li>Leave both windows open through the next full hour. Wait for the first fresh quote after the hour. A gap over three minutes can cause the bot to skip an entry or close a simulated position.</li>
    <li>Read the latest hourly decision. If it says <b>No new upward cross</b>, the bot had no new reason to buy, even if both filters passed. Record the two averages, range multiple and action. You do not need a trade to finish the exercise.</li></ol>
    <p class="soft top"><b>Keep the settings fixed.</b> A check on future prices tells us something new. Trying to make the earlier table turn green by adjusting thresholds does not.</p></div></section>
    <footer><b>Data &amp; reading</b><p>Saved BTC/USD candles from the practice project and <a href="https://api.kraken.com/0/public/OHLC?pair=XBTUSD&amp;interval=60">Kraken’s public hourly feed</a> through 28 December 2026. The online feed changes. This study uses the files inside the ZIP.</p>
    <p><a href="https://docs.kraken.com/api-reference/market-data/get-ohlc-data">Kraken on the unfinished candle</a> · <a href="https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/atr">Fidelity on true range</a> · <a href="https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-47">Investor.gov on backtested performance</a></p></footer>"""
    return page("Lesson 5 · Two timeframes","Lesson 05  /  Simulation",body)

def new_comparison(pair):
    if not pair:
        return """<section class="more"><div class="cap">V2 &nbsp; / &nbsp; Paper only</div><h2>New comparison</h2>
        <div class="card"><h3>Waiting for the first matching quote</h3>
        <p>Both new accounts will begin with $1,000 in cash when a fresh Lesson 3 quote and the completed hourly candles agree. No past trades are added.</p></div></section>"""
    accounts=pair["accounts"]
    q=accounts["V2"]
    stats=''.join([cell("Quotes each",str(q["n"]),"Same observed prices"),
                   cell("Checked closes",str(pair["closes"]),"Uninterrupted hours"),
                   cell("Gaps over 3 min",str(pair["gaps"]),"Between accepted quotes"),
                   cell("Last accepted",local(q["t"],"%H:%M:%S"),local(q["t"],"%d %b %Y EAT"))])
    cards=[]
    for name,row in accounts.items():
        stop=money(row['stop']) if row['stop'] is not None else "—"
        subtitle="Hourly crossover" if name=="Original" else "Crossover + trend + range"
        tag="Locked" if row['halted'] else row['action']
        cls="tag blocked" if row['halted'] or tag=="SKIP" else "tag"
        cards.append(f"""<article class="card"><div class="row"><div class="cap">{name}</div>
            <span class="{cls}">{esc(tag)}</span></div><div class="muted">{subtitle}</div>
            <div class="row top"><strong class="bold">{money(row['equity'])}</strong>
            <span class="small">{result(row['equity']-RULES.capital)} net</span></div>
            <div class="small">{esc(row['reason'])}</div>
            <div class="strip small">{row['buys']} buys · {row['closed']} closed · Fees {money(row['fees'])} · Worst drop {row['dd']:.2%}</div>
            <p class="muted">Holding {row['btc']:.8f} BTC · Stop {stop}</p></article>""")
    ratio=q["range_ratio"]
    limit=ratio is not None and ratio<=2
    trend=q["higher_fast"]>q["higher_slow"]
    def badge(ok):
        return '<span class="tag">Pass</span>' if ok else '<span class="tag blocked">Block</span>'
    events=table(["Time · EAT","Account","Action","Reason","Equity"],
        [[local(e["t"],DATE),esc(e["account"]),esc(e["action"]),esc(e["reason"]),money(e["equity"])] for e in pair["events"]])
    if not pair["events"]:
        events='<p class="muted">Waiting for the next observed hourly change. Repeated quotes within an hour cannot create a fresh crossover.</p>'
    multiple=f"{ratio:.3f}×" if ratio is not None else "Unknown"
    return f"""<section class="more"><div class="cap">V2 &nbsp; / &nbsp; Started together at {local(q['first'],CLOCK)} EAT</div>
    <h2>New comparison</h2><div class="four">{stats}</div><div class="two top">{''.join(cards)}</div>
    <div class="card top"><h3>Latest decisions</h3>{events}
    <p class="muted top">Routine waiting and holding are hidden. The action above each balance refers to the latest observation.</p></div>
    <div class="row more"><h2>What the bot sees</h2><span class="tiny">At the last accepted quote</span></div>
    <div class="three"><div class="card"><div class="tiny">1 · Hourly averages</div>
    <strong class="bold">{'Above' if q['hourly_fast']>q['hourly_slow'] else 'At or below'}</strong>
    <p class="small">Fast {money(q['hourly_fast'])} · Slow {money(q['hourly_slow'])}</p>
    <p class="muted">A new cross from at or below to above is required to buy.</p></div>
    <div class="card"><div class="row"><div class="tiny">2 · Four-hour trend</div>{badge(trend)}</div>
    <strong class="bold">{'Up' if trend else 'Flat or down'}</strong>
    <p class="small">Fast {money(q['higher_fast'])} · Slow {money(q['higher_slow'])}</p>
    <p class="muted">Last complete interval ended at {local(q['higher_close'],DATE)} EAT.</p></div>
    <div class="card"><div class="row"><div class="tiny">3 · Hourly range</div>{badge(limit)}</div>
    <strong class="bold">{multiple}</strong><p class="small">Limit of 2.00×</p>
    <p class="muted">Latest true range divided by the mean of the previous 14. Decisions use the unrounded numbers.</p></div></div></section>"""

def monitor(src,pair,status,message,updated,source,view=False,refresh=True):
    label="Read only" if view else "Paper only"
    tone="soft" if status in ("Following","Viewing") else "alert"
    info="Auto-refresh every 15 seconds." if refresh else "Saved snapshot. Automatic refresh is off."
    body=f"""<div class="cap">BTC / USD &nbsp; · &nbsp; Hourly &nbsp; · &nbsp; East Africa Time</div>
    <h1 class="serif">Paper dashboard</h1>
    <div class="{tone} top" id="freshness"><b>{esc(status)}</b> &nbsp; {esc(message)}</div>
    <p class="muted top">Page written {local(updated,CLOCK)} EAT · {info} Check the quote time for market updates.</p>"""
    if src:
        q=src["quote"]
        facts=src['facts']
        seconds=updated-q['t']
        age=f"{seconds:,} s old" if seconds>=0 else "Check the system clock"
        cards=''.join([cell("Last bid",money(q['bid']),f"Ask {money(q['ask'])}"),
                cell("Lesson 3 quote",local(q['t'],"%H:%M:%S"),local(q["t"],"%d %b %Y")+" · "+age),
                cell("Last hour ended",local(q['candle']+HOUR,"%H:%M"),local(q['candle']+HOUR,"%d %b %Y EAT")),
                cell("RSI · 14",f"{q['rsi']:.2f}" if q["rsi"] is not None else "—","Lesson 3 only")])
        body+=f'<div class="four top">{cards}</div>'
    if not view:
        body+=new_comparison(pair)
    if src:
        rows=[[esc(key),money(v['equity']),result(v['equity']-RULES.capital),f"{v['btc']:.8f}",esc(v['action'])] for key,v in src["pair"].items()]
        grid=table(["Account","Equity","Net","BTC","Activity"],rows)
        plot=chart([src['points']],['BTC bid in USD'],"Last sampled Lesson 3 bids in USD, East Africa Time",gap=180)
        body+=f"""<section class="more"><div class="cap">Lesson 3 &nbsp; / &nbsp; Reading since {local(src['first'],CLOCK)} EAT</div>
        <h2>Existing paper session</h2><div class="two"><div class="card"><h3>Original and RSI</h3>
        {grid}<p class="small top">{facts['n']:,} quotes per account · {facts['closes']} checked closes · {facts['crosses']} upward crosses · {facts['gaps']} gaps over 3 min</p>
        <p class="muted">The first quote sets the starting point. Only an observed change of hour without a long gap counts as a checked close.</p></div>
        <div class="card">{plot}<p class="muted top">Most recent {len(src['points'])} quotes. Breaks indicate gaps over three minutes.</p></div></div></section>"""
    else:
        body+="""<div class="card top"><h3>Check the Lesson 3 window</h3><p>Look for the paired Original and RSI balances. If that watcher is running, leave it open and check the folder and session below. The default name is <b>first</b>.</p><p>If you see only the study summary and a PowerShell prompt, no watcher is active in that window. Start <code>python lesson3.py watch</code> in the original project only if another watcher is not already active.</p></div>"""
    body+=f"""<footer><p><b>Read-only Lesson 3 source</b> &nbsp; <code>{esc(source)}</code></p>
    <p>Equity includes estimated costs to sell open BTC. The bot uses observed quotes only. It can miss a stop or a crossover between samples. If a gap exceeds three minutes, V2 skips entry or simulates an exit at the next valid bid with costs.</p>
    <p>All balances are virtual. No exchange account access or orders. Ctrl+C in the V2 window stops only this dashboard.</p></footer>"""
    return page("Paper dashboard",label,body,updated if refresh else None)
