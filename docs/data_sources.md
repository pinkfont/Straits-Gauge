# Data sources

Straits Gauge uses only free data. No paid service or subscription is needed.

## Prices: Yahoo Finance (through `yfinance`)

| Bank | Yahoo ticker | SGX code |
|---|---|---|
| DBS Group Holdings | `D05.SI` | D05 |
| Oversea-Chinese Banking Corporation (OCBC) | `O39.SI` | O39 |
| United Overseas Bank (UOB) | `U11.SI` | U11 |

- **Fields:** daily Open, High, Low, Close, Adj Close, Volume, Dividends and Stock Splits (`auto_adjust=False`, `actions=True`). All prices are in SGD; `check` confirms the currency.
- **Adjusted close** folds dividends into the price history, so returns include dividends as if they were reinvested. Taxes on dividends are ignored.
- **History:** from 1 January 2021 (`data.start_date`). The first SGX trading day in the data is 4 Jan 2021.
- **Timing:** Yahoo stamps SGX daily bars at 00:00 Singapore time; the pipeline stores plain dates. A day's bar is only used after the 5pm SGT close.

### Known limitations of Yahoo Finance

- It's an **unofficial, free source** with no service guarantee. Its API can change or be rate-limited, and `yfinance` is a community library.
- **Gaps happen.** 23 Nov 2026 is missing for all three banks, although SGX traded that day. The pipeline reports it as a WARN (sent to Telegram once) and carries on. The next day's return simply covers two sessions.
- **Late corrections and re-adjustments.** Recent bars are re-downloaded on every run, and a dividend re-adjustment triggers a full re-download (see `methodology.md`).
- `yfinance` has a `repair=True` option that can rebuild missing bars from intraday data. It is **not** used: rebuilt prices are reconstructions, not official closes, and can be wrong.

### Fallback: manual CSV import

If Yahoo stops working, load prices for one bank from your own CSV:

```
python -m straits_gauge.main import-csv D05.SI my_dbs_prices.csv
```

The CSV needs a `Date` column plus `Open, High, Low, Close, Adj Close, Volume`, the same layout as a Yahoo download. Imported rows replace cached rows on the same dates, and then the normal checks run.

## Trading calendar: `pandas_market_calendars` (XSES)

The SGX calendar decides which days *should* have data, so holidays aren't flagged as missing. It also decides when the latest session has closed (5pm SGT), and which day is the last trading day of a week (for example, the Thursday before Good Friday). A one-off closure that isn't in the library would show up as a "missing day" warning.

The library has no SGX holidays after 2026, so the 2027 ones are listed in `EXTRA_HOLIDAYS` (`data_quality.py`), taken from the [Ministry of Manpower's list](https://www.mom.gov.sg/employment-practices/public-holidays). Later years need adding once announced; the weekly job warns about a month before an uncovered year starts. SGX half-days aren't in the library either.

## Telegram Bot API

Messages are sent with plain HTTPS calls to `api.telegram.org`. The bot token and chat ID are kept in `.env`, which Git ignores, and are never printed or logged.

## Survivorship and selection

The universe is the three Singapore banks as they exist today. All three were large, liquid SGX stocks throughout 2021–2026, so an investor in 2021 would very likely have picked the same three. Still, the results apply to a hand-picked group, not a rule-based universe. With only three stocks, any ranking result has very little statistical power.

_Research only, not investment advice._
