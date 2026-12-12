# QuantJournal V2

**Notion-backed trade statistics, performance calendars, and research browsing**

QuantJournal V2 turns Notion journal entries into a password-protected research workspace. Flask validates trade arithmetic, calculates performance and renders the journal. Research and backtesting pages retain their Notion block structure. The chart uses the same ordered trades and cumulative R series as the performance summary. Its USD view accumulates the same one-contract gross dollar results.

The application runs with one Gunicorn worker and one designated Statistics publisher. It requires no chart service, database, client-side storage or external frontend packages.

## Explore QuantJournal

[Open the interactive demo](https://quantjournal-v11.onrender.com/demo/) to explore all five tabs. Switch between R and USD, select a chart point to open its trade, and compare the weekly and monthly calendars. The demo uses a fixed, synthetic dataset. The examples illustrate the software and make no claims about trading performance.

The [private journal](https://quantjournal-v11.onrender.com/journal) uses HTTP Basic authentication and reads from Notion. Public routes under `/demo/` always use the same synthetic records, even when a viewer has signed in. They cannot trigger a sync. The original authenticated URLs remain available.

## Quick start

1. **Prepare Notion.** Use or create four separate parent pages: **Futures Trades**, **Quantitative Statistics Journal**, **Quantitative Research Journal**, and **Quantitative Backtesting Journal**.
2. **Connect Notion to Render.** Create a Notion internal integration with read, insert, and update content access. Add it to all four journal pages using each page's **Connections** menu. In Render, create a Web Service from this repository and set `NOTION_API_KEY`, `TRADING_JOURNAL_ID`, `STATISTICS_JOURNAL_ID`, `RESEARCH_JOURNAL_ID`, and `BACKTESTING_JOURNAL_ID` to the integration secret and matching page IDs. Set `PUBLISH_STATISTICS=1` and configure a unique `APP_PASSWORD`. See [Deploy on Render](#deploy-on-render) for details.
3. **Open the dashboard.** Select **Private sign-in** at the top of the demo or visit `/journal`. Sign in with username `quantjournal` and your app password. Press **Sync Notion** and check the timestamp in the header. Research pages appear in Research, and backtesting reports appear in Backtesting. Trade reports and the aggregate summary are published to the Statistics journal.
4. **Start journaling.** Add each completed trade as a child page under **Futures Trades** with the required `QuantJournal Statistical Data` fields. Use the [trade format below](#data-flow-and-trade-format). Press **Sync Notion** to update the dashboard and Notion reports. While Render is awake, it also polls automatically every five minutes.

Use a separate destination when testing publication. Leave existing services unchanged during review.

## Capabilities

- **Overview:** all-time MES and MNQ performance, current Eastern Time week and month summaries, and a navigable weekly/monthly calendar.
- **Trades:** paginated trade directory and individual trade details linked to their Notion sources.
- **Statistics:** numbered Notion reports and the aggregate performance summary.
- **Research:** directory and detail views for direct child pages in the Quantitative Research Journal. Research content is read from Notion and is not edited by the application.
- **Backtesting:** directory and detail views for direct child pages in the Quantitative Backtesting Journal. Each report is read from Notion when opened; supported headings, paragraphs, lists, tables, callouts, code blocks, and links use the existing report renderer.
- **Sync:** manual **Sync Notion** from each tab, plus background polling while the Render service is awake.

Backtesting is a read-only presentation layer: it displays calculations and validation notes produced in the Notion workflow; it does not run, change, or independently verify a backtest. New direct child pages are picked up on sync. Results remain in development as the evidence set grows.

V2 is the active publisher when configured with `PUBLISH_STATISTICS=1`. It validates and calculates the current trade set, publishes numbered reports and the aggregate summary to Notion, and refreshes the dashboard state from that sync. Run only one publisher for a given statistics journal.

## Data flow and trade format

The app reads direct child trade pages from the Futures Trades parent page. Each completed trade must contain one `QuantJournal Statistical Data` section with the required values below. The heading and fields may use separate Notion blocks or lines in a block.

```text
QuantJournal Statistical Data
Trade date: 2026-12-09
Entry time (ET): 18:18
Session: Asia
Direction: Long
Entry price: 7287.00
Original stop-loss price: 7278.50
Original take-profit price: 7303.50
Executed exit price: 7291.00
Initial risk in points: 8.50
Initial risk in dollars: $42.50
Original target R: 1.94R
Realized R (+/-): +0.47R
Realized dollar amount (+/-): +$20.00
Outcome: Win
```

The application validates MES and MNQ prices in quarter-point increments and checks the supplied risk, target R, realized R, dollar P&L, and outcome against the entry, original stop, original target, and executed exit. Invalid, incomplete, or observation entries are shown as excluded or pending and can be reconsidered on later syncs.

## Statistics model

The V1 formulas are retained. Trade values are normalized to one contract before commissions and slippage: **$5 per MES point** and **$2 per MNQ point**. Put MES or MNQ in the Notion page title, or add an optional `Instrument: MES` or `Instrument: MNQ` line in the statistics section. Legacy entries without an instrument still default to MES. Both instruments appear in Trades, the overview, calendars, and aggregate statistics. Dollar results remain normalized to one contract of the instrument traded; R-based results are pooled across valid trades. The dashboard and aggregate summary report trade count, wins/losses/breakevens, win rate, cumulative R, gross P&L, expectancy in R, profit factor in R, and maximum drawdown in R. Breakevens remain in the win-rate denominator. Weekly summaries use the ISO week; weekly and monthly groupings follow Eastern Time trade dates.

The calendar shows daily trade count, cumulative R, and normalized gross dollar P&L for the selected week or month. Days outside the selected month are context only.

## Deploy on Render

1. Create a separate Render Python web service from this repository. The build, start, health-check, and environment settings are in `render.yaml`.
2. Create a dedicated Notion internal integration with **Read content**, **Insert content**, and **Update content** capabilities. Connect it to the Futures Trades, Quantitative Statistics Journal, Quantitative Research Journal, and Quantitative Backtesting Journal parent pages.
3. Configure these Render environment variables:

   | Variable | Purpose |
   | --- | --- |
   | `NOTION_API_KEY` | Notion integration secret |
   | `TRADING_JOURNAL_ID` | Futures Trades parent page ID |
   | `STATISTICS_JOURNAL_ID` | Quantitative Statistics Journal parent page ID |
   | `RESEARCH_JOURNAL_ID` | Quantitative Research Journal parent page ID |
   | `BACKTESTING_JOURNAL_ID` | Quantitative Backtesting Journal parent page ID |
   | `APP_PASSWORD` | Dashboard password; the Render blueprint can generate it |
   | `PUBLISH_STATISTICS` | Set to `1` on V2 so this service publishes reports and summary |

4. Set `PUBLISH_STATISTICS=1` only on the designated publishing service. Readers must leave it unset or set it to `0`.
5. Sign in with username `quantjournal` and the configured password. Check the latest successful trade sync time in the header, then compare a source trade, its report, and the aggregate summary. Use **Sync Notion** to request a manual run.

Keep Notion credentials and the dashboard password in Render; never commit them. The `/health` route checks web-process availability only. It does not confirm a successful sync or fresh Notion data. On Render's free plan, the service may sleep and background polling pauses until it wakes.

## Sync behavior and operations

Manual sync runs in the background. During a run, the browser checks the authenticated status endpoint. A completed run refreshes the directory or dashboard once. Open reports and expanded summaries can be refreshed manually to avoid losing the reading position. Automatic polling runs every five minutes after a sync completes while the process is awake. V2 is configured for one service instance and one Gunicorn worker. Same-host locking serializes syncs, but Notion writes are not transactional across hosts; avoid overlapping publisher instances during deployment.

If a sync fails, the dashboard retains its last successful state and reports the error. A later sync reconciles partial writes. Reports are keyed to source page IDs, and excluded reports keep their links. Research and backtesting pages are listed from Notion; opening a page retrieves its current blocks. Backtesting reports are displayed as supplied by the journal, not recalculated by QuantJournal. Notion blocks that do not have a web equivalent link back to the source.

## Run locally

Requires Python 3.9 or later.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
ENABLE_SYNC=0 PUBLISH_STATISTICS=0 APP_PASSWORD=local-test python -m flask --app app run --host 127.0.0.1
```

Open [the local sample](http://127.0.0.1:5000/demo/) or [the local private journal](http://127.0.0.1:5000/journal). For isolated tests, leave real credentials and journal IDs out of the environment. `ENABLE_SYNC=0` disables automatic polling only. The manual button still initiates a sync. `PUBLISH_STATISTICS=0` disables writes from either path. Use a separate test destination before testing writes.

## Reviewing performance

Select R or USD to change chart units. The horizontal axis counts trades from a zero starting value in chronological order. Move across the curve, tap a point or focus the chart and use the arrow keys, Home and End. The link below the chart opens the selected trade. The calendar has an independent week or month selection. Its shading follows gross dollars, which can have a different sign from daily R when risk varies.

The test suite uses local fixtures. It covers first publication, subsequent corrections, exclusions and reinstatement, duplicate handling, partial outages, authentication, chart values and calendar periods. It never requires a production Notion connection.

## Scope and limitations

- Supports the existing direct child-page Notion journal structure for trades, research, and backtesting reports.
- Backtesting display is read-only and currently limited to direct child pages; nested report indexes are not traversed as additional reports. The app does not execute the backtester, reproduce its calculations, or certify methodology or statistical conclusions.
- Backtest results are in development and depend on the available historical data, trade records, signal definitions, and assumptions in Notion. Small, selected, or incomplete samples cannot establish a durable trading edge; more data and prospective validation are planned.
- Performance is a normalized journal calculation, not broker-verified execution or a full historical backtest.
- No broker connection, order placement, independent market-data feed, AI-generated research, or statistical validation is included.
- Results pool simulated and actual journal entries and exclude commissions, fees, slippage, spread, and other execution costs.
- The dashboard depends on Notion availability and the completeness and consistency of the journal fields.
- Free Render service sleep can delay scheduled polling; the health endpoint does not measure data freshness.

## Repository contents

| Path | Purpose |
| --- | --- |
| `app.py` | Flask routes, Notion synchronization, validation, statistics, and publishing |
| `demo.py` | Isolated read-only sample routes and illustrative data |
| `journal_views.py` | Calendar, Notion-directory, and content presentation helpers |
| `templates/` | Dashboard, trades, statistics, research, and backtesting pages |
| `static/` | Styles and static assets |
| `gunicorn.conf.py` | Worker startup configuration |
| `render.yaml` | Render service definition and build-time test command |
| `requirements.txt` | Python dependencies |
| `test_app.py`, `test_v11.py`, `test_integrity.py`, `test_demo.py` | Automated unit tests |

## Disclaimer

For educational and paper-trading journal research. Futures trading involves substantial risk. Historical journal statistics do not predict future performance and are not a guarantee of achievable execution or limited losses.
