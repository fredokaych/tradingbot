# Crypto Practice Bot V2.0

A local, educational BTC/USD simulator for Lesson 5. All accounts use virtual money. Read START_HERE.txt first. No dependencies outside Python 3.10+ are required. The dashboard opens an HTML file on your computer. There is no web server or remote login.

## Commands

In a second PowerShell window, use the directory containing v2.py. Leave the existing Lesson 3 watcher running in the first window.

| Command | Effect |
| --- | --- |
| `python .\v2.py` | Read the paired Lesson 3 log and run a matched paper comparison. |
| `python .\v2.py --view-only` | Read Lesson 3 alone and write lesson3-view.html. No network request or V2 observation. |
| `python .\v2.py --once` | Check once and write a static snapshot. |
| `python .\v2.py --offline` | Replay the frozen Lesson 5 data and write the study and CSV files in output/study. |
| `python .\v2.py --export` | Export the selected V2 observation log to observations.csv and exit. |
| `python .\v2.py --run second` | Start or resume a separate matched pair without deleting the first one. |
| `python -m unittest -v test_v2` | Run offline tests with temporary databases. |

You can append `--no-open` to skip browser launch. Use `--project` to set the original project folder and `--session` for the Lesson 3 name. For example, if the original command used `--session friday`, launch V2 with

```powershell
python .\v2.py --project "$HOME\AndroidStudioProjects\CryptoPracticeBot" --session friday
```

All defaults use the name first. V2 keeps its records under output/SESSION/RUN/. To export a different pair, use the same session and run flags. Rerunning the offline study or export updates its generated files. Preserve a copy of any earlier CSV you want to keep. Avoid running two dashboard writers on the same pair.

## How to read the dashboard

- **Following** means the latest Lesson 3 quote is recent and the hourly indicators agree. The two V2 comparison accounts share the same quotes. They can diverge only after their entry rules make different decisions.
- **Viewing** shows just the old paired accounts. **Waiting** or **Paused** means there was no new acceptable observation. Existing balances refer to the displayed timestamps. Check the original session, clock, public feed and file location. If the underlying run changed, choose a new V2 run name.
- **Checked closes** counts changes of hour with no gap over three minutes. The first quote establishes the starting hour. A fresh cross must be observed to open a trade. An average that is already above another is insufficient.
- **Net** includes a hypothetical sale of any open position at the last bid, after estimated exit costs. Previously paid fees are included. Worst drop is the largest decline from a prior observed account peak.
- **Existing paper session** reads the Original and RSI balances directly from Lesson 3. They may have prior trades. Only compare the two accounts within one pair.

The dashboard is regenerated roughly every ten seconds and reloads in the browser every fifteen seconds. If the loop stops, check the page timestamp. Reload manually if the browser blocks local JavaScript. Keep the computer awake across the next hour boundary.

## Price source and storage

V2 opens runs/lesson3/pair_SESSION.sqlite3 in SQLite read-only mode with short transactions. It reads the latest paired quote. It does not import historical fills. New V2 balances are kept in a separate paper.sqlite3 in the V2 output folder. The browser report and exports contain local session details. Keep them private.

For the matched comparison, V2 requests only Kraken's public BTC/USD hourly candle history on startup and on a change of candle, with retries on error. Existing bid and ask prices come from Lesson 3. The current unfinished candle is discarded. The feed and paired log must agree on the latest completed hour and both moving averages. Duplicate samples are ignored. Quotes more than 100 seconds old, future timestamps and quotes from a different hour are rejected.

A valid observation after a gap longer than 180 seconds closes an open paper position at the observed bid with simulated costs, or skips an entry if flat. The bot cannot observe price moves between samples, including during sleep. The live comparison uses sampled bid and ask quotes. In the historical study, candles and simulated fills replace quotes. Results can differ.

## What to inspect

- **strategy.py** defines the 4-hour trend, range filter, comparable historical start dates and experiments.
- **paper_engine.py** is the original lesson engine under a separate module name. It defines wallet accounting, position limits, stops and the baseline replay.
- **follow.py** checks the read-only Lesson 3 snapshot and updates the V2 pair in a transaction.
- **feed.py** reads the public hourly feed. **v2.py** handles commands, the clock and browser launch.
- **report.py** and **style.css** generate the lesson and dashboard. **test_v2.py** covers the frozen results and observation logic.

The saved hourly sample extends the original BTC/USD input by 115 completed hours after checking the common rows. The daily history is the original file. Times stored in data/*.csv are candle start times in Unix seconds. Reports use East Africa Time. The historical decisions file lists eligible upward crosses. The trades file names the candle containing each exit, with no claim about the precise second of an intrabar stop. Cost multipliers in comparison.csv scale both fees and slippage. Other study CSVs use the default cost assumptions.

The historical examples and explanations in Lesson 5 refer to the supplied data and settings. The 0.80% fee and 0.05% adverse price adjustment on each side are illustrative. The simulator makes no performance guarantee. A stop or drawdown limit cannot guarantee the amount of a loss.

## References

- [Kraken public OHLC data](https://docs.kraken.com/api-reference/market-data/get-ohlc-data)
- [Fidelity on true range](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/atr)
- [Investor.gov on backtesting](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-47)
