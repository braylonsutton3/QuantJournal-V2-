# QuantJournal V1.1

A separate web application based on [QuantJournal V1.0](https://github.com/braylonsutton3/QuantJournal-V1/tree/f78c6d5a2571aca4493d95562992c1e152c6a147). V1.1 adds four navigation tabs, historical performance calendars, and a read-only view of Notion research.

## Deployment

Create a separate Render Python web service from this repository. The build, start, health check, and environment variable names are in `render.yaml`. Use one service instance and one Gunicorn worker. The Gunicorn configuration starts polling after the worker initializes, including during preloading.

Set the following on the **V1.1** service:

| Setting | Value |
| --- | --- |
| `NOTION_API_KEY` | Secret for a dedicated internal Notion connection with **Read content** access to the three pages below |
| `TRADING_JOURNAL_ID` | Futures Trades parent page ID |
| `STATISTICS_JOURNAL_ID` | Quantitative Statistics Journal parent page ID |
| `RESEARCH_JOURNAL_ID` | Quantitative Research Journal parent page ID |
| `APP_PASSWORD` | Unique dashboard password, used with username `quantjournal` |

Keep credentials in Render. Add the dedicated connection only to the three journal pages. There is no per-trade or per-research-page setup for newly created children.

## Synchronization

In the parallel deployment, **V1.0 remains the publisher** of the numbered statistical reports and the aggregate Notion summary. V1.1 recomputes the same trade statistics for its interface and reads the published reports. A newly validated trade can appear in V1.1 before the V1.0 publisher creates its report. The report link appears on a later sync after publication.

The existing publisher code remains available for a single-publisher deployment with `PUBLISH_STATISTICS=1`. Leave that unset while the V1.0 service publishes to the same journal. Research is always read-only. V1.1 discovers direct child research pages and loads current Notion blocks when a report opens. Native Notion blocks without a web equivalent link back to the original.

The same **Sync Notion** button is on each tab. Background sync rechecks excluded entries every five minutes after a run completes while Render is awake. The free plan may sleep. Render's health check reports web-process availability.

## Calculations

The existing V1 formulas and validation are unchanged. Results use MES quarter-point prices, five dollars per point, and the same reported-R tolerance. Results are normalized to one contract before commissions and slippage. Calendars group daily totals by the journal's Eastern Time trade date, using normalized gross dollar P&L for each day's color. Dates outside the selected month are context only.

## Local checks

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
ENABLE_SYNC=0 APP_PASSWORD=local-test python -m flask --app app run
```
