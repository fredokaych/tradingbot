# Crypto Practice Bot

Use the saved HTML guide in `runs/lessons` before writing any code. This is a single-market, long-only, cash-funded BTC/USD simulation for learning. It never places an exchange order. There is no login, no deposit flow, no wallet and no API key. Public pricing does not establish regulatory approval of a venue.

## Reproduce the experiment

Python 3.10 or newer with the standard library, including SQLite, is sufficient. Run the commands in the folder that contains `bot.py`. Windows users can use `py -3` in place of `python`. Linux and macOS users may need `python3`.

```powershell
python -m unittest -v
python bot.py
python bot.py --help
python bot.py backtest --help
```

The demo always uses the bundled price history. It regenerates the guide, the three cost cases in each trade ledger and base-case equity CSVs in `runs/lessons`. Keep personal notes elsewhere. In Excel, filter the trade CSV by cost_case before summing amounts. Each buy and sale has a separate row. The sale row contains the net result for the whole trade.

| Sample | First and last tradable candles, UTC | No costs | Base | Double | Trades at base |
| --- | --- | ---: | ---: | ---: | ---: |
| Daily | 2 Feb 2025 to 22 Dec 2026 | -0.11% | -1.60% | -2.54% | 14 |
| Daily, earlier | 2 Feb to 31 Dec 2025 | -0.03% | -0.87% | -1.42% | 8 |
| Daily, later | 1 Jan to 22 Dec 2026 | -0.07% | -0.73% | -1.14% | 6 |
| Hourly | 25 Nov 2026 02:00 to 23 Dec 2026 18:00 | +2.66% | -0.79% | -2.21% | 11 |

A base-case daily $1,000 simulation finished at $984.04. Four out of fourteen trades made money. The mean result was a $1.14 loss per trade. The worst decline from a sampled equity high was 2.90%. Cash with no interest would have stayed at $1,000. Buying BTC once with 20% of the account and leaving the remainder in cash would have lost 10.63% after modelled costs. This difference includes very different amounts of time in the market. The sample does not establish profitable trading skill.

## Experiments

Choose one change before you look at the outcome and use a different name to retain each report. Every experiment also saves the input data. Fee, slippage and risk flags take percentages, so 0.8 means 0.8% per side. A cost change can alter the quantity and triggers, as well as the total fees.

```powershell
python bot.py backtest --minutes 60 --name hour_baseline
python bot.py backtest --minutes 60 --fee-pct 0.4 --name lower_fee
python bot.py backtest --fast 12 --slow 35 --name slower
python bot.py backtest --multiple 3 --name wider_stop
python bot.py backtest --risk-pct 0.25 --name smaller
```

The first two tests hold the price history fixed. If the conclusion changes with the fee, find out which fee would actually apply before drawing conclusions. Do not pick a low fee just to turn a loss into a gain. Additional independent data would be needed after any tuning.

Use `--recent` to request a rolling public snapshot, or `--csv` to test your own BTC/USD file. The bundled data remains unchanged.

```powershell
python bot.py backtest --recent --minutes 1440 --name fresh_daily
python bot.py backtest --csv data/btcusd_60.csv --minutes 60 --name from_csv
```

The CSV header must be exactly `time,open,high,low,close`. Use UTC Unix seconds at the start of each completed interval, oldest first. The accepted intervals are 60 and 1440 minutes. Do not supply a live, unfinished last candle. The validator rejects gaps, duplicates, out-of-order rows, invalid prices and inconsistent highs or lows. The backtest relies on the user to provide authentic, completed BTC/USD data. Each run needs at least 32 bars with the default parameters.

## How a decision works

1. The previous and current 10-bar and 30-bar simple averages require 31 completed bars. Crossing from at or below to above is the only entry signal. A down cross is an exit signal. Moving averages lag price. Frequent reversals can cause repeated losses.
2. A true range is the maximum of high minus low, absolute high minus previous close and absolute low minus previous close. The code takes the arithmetic mean of the last 14 true ranges. This differs from the recursive smoothing used by some chart packages.
3. The initial stop is two mean true ranges below the simulated purchase fill. The quantity is the smaller of the risk-based amount and the amount affordable with 20% of cash including the fee, rounded down to eight BTC decimal places. At a planned stop fill, the risk budget includes entry fee, price loss, adverse exit slippage and exit fee. It is at most 0.5% of current cash under those assumptions. Gaps can exceed it.
4. At a close, the stop can rise to that close minus two new mean ranges. In the backtest that new stop applies from the next candle. The stop cannot be loosened. There is no profit target. A profitable sale can be recorded as a stop.
5. An exit blocks a fresh entry for the next three full bars. At a 5% drawdown from a recorded account peak, new entries are locked. Open exposure is closed at the next open after a historical close triggers the halt, or at the sampled bid that triggers it in the watcher. Prices may move beyond this threshold.

### Accounting

The historical model buys at the next open times 1.0005. It sells at the applicable reference price times 0.9995. A fee of 0.008 times fill value applies on both sides. Each is an example. Historical bids, asks and market depth are unavailable in the CSV. Treat the adverse price adjustment as a crude allowance for execution friction. A stop reached by the candle low fills at the trigger subject to slippage, or at the worse open if the candle gaps through it. The final open position is sold at the last close less costs.

Equity is cash plus the amount a closing sale would return net of costs. Backtest drawdown uses this value at each close. It misses intrabar lows. Holding benchmarks start at the same first eligible open and include costs on entry and final exit. They do not rebalance. Cash earns zero. Separate year tests start fresh using earlier bars for warm-up. They are educational slices with known outcomes. They cannot serve as independent future tests once inspected.

This learning tool uses floating-point arithmetic. It omits market impact, partial fills, minimum order sizes, venue tick sizes, changing fee tiers, interest, latency queues, cross-currency conversion, tax, transfers and withdrawals. Its accounting is unsuitable for settling trades or preparing a tax return.

## Watch public prices with paper funds

```powershell
python bot.py watch --once --session check
python bot.py watch --session lesson
```

Use Ctrl+C to stop polling. Restart with the same name and interval to resume. To study daily signals, specify `--minutes 1440` on both watch and export. The watcher uses the default rules, regardless of settings used in a separate backtest. Use only one process per session. A session starts flat and ignores past signals.

```powershell
python bot.py export --session lesson
```

The database is `runs/paper_lesson_60.sqlite3`. The CSV export with the same stem contains one row per accepted observation, including cash, equity, BTC, stop, signal averages and a reason. The details column contains JSON on simulated fills. The database writes its latest state and log together. Time columns are UTC. To see Nairobi time, add three hours. A fresh session name preserves the previous journal. A locked session will not make new purchases.

The watcher uses two public HTTPS requests in each cycle, separated by a short pause. It discards the uncommitted candle, checks timestamps and candle continuity, and reads the current bid and ask. The ask is used for simulated buys and the bid for sales. Example slippage and fees still apply. A spread over 0.20% of the bid blocks new entries. Quotes do not contain precise proof of freshness. A sampled stop can miss a fast fall and rebound.

On invalid data or a network failure it makes no new simulated fill and retries with a delay of up to ten minutes. More than 180 seconds without a valid observation causes a simulated close at the next observed bid if holding, or skips old entries if flat. No stop monitoring occurs while offline. Closing the process leaves a paper position in the database. A recent-data test or watcher that cannot get valid prices should be left offline until the data is reliable. Check the system clock, network and service availability. The default demo always works from local files.

## Keep a research journal

Before each run record the date, interval, data source, starting funds, hypothesis, parameter changed, expected effect, benchmark and rejection criteria. After the run add net return, realised costs, trade count, mean result, worst drawdown, any interruptions and one thing that could invalidate your conclusion. Use the blank journal CSV provided. Keep a new period untouched for forward evaluation.

The aim is to understand losses and test decisions. Never use borrowed funds, essential expenses or funds belonging to others for trading. Avoid guaranteed-return schemes. Real money would require separate review of the venue, custody, execution, recovery, security, risks and applicable Kenyan requirements. This project has no executable live-order path.

## Sources and file map

The two CSVs contain the first five numeric fields from Kraken's public BTC/USD candles, captured on 23 December 2026 with the unfinished last row removed. Each has 720 closed bars. Public URLs roll over and will return different dates. The guide contains further reading and a Kenya-specific section.

- [Daily candles](https://api.kraken.com/0/public/OHLC?interval=1440&pair=XBTUSD) and [hourly candles](https://api.kraken.com/0/public/OHLC?interval=60&pair=XBTUSD)
- [Candle schema](https://docs.kraken.com/api-reference/market-data/get-ohlc-data) and [ticker schema](https://docs.kraken.com/api-reference/market-data/get-ticker-information)
- [Kraken Pro fees](https://www.kraken.com/pro/fees) and [public API limits](https://support.kraken.com/articles/206548367-what-are-the-api-rate-limits-)
- [CFTC on bot scams](https://www.cftc.gov/PressRoom/PressReleases/8854-24) and [Investor.gov on hypothetical performance](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-47)
- [CBK and CMA joint notice](https://centralbank.go.ke/wp-content/uploads/page/CBK-CMA-Public-Notice-Operationalisation-of-the-VASP-Regulations-2026-.pdf)

Read `engine.py` for the logic, `market.py` for read-only prices and state, `bot.py` for commands and report generation, and `test_bot.py` for the checks. The file under `assets` is the unpopulated HTML template.
