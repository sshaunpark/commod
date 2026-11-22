# EIA natural gas futures prices

Downloads daily EIA contract 1 through 4 prices (`RNGC1`–`RNGC4`) for
**April 6, 2014 through April 5, 2024**, inclusive. EIA discontinued these series
after that date. The first observation is April 7 because April 6 was a Sunday.

```sh
uv run --frozen python -m data.eia.natgas.prices.scrape
```

Uses the existing `EIA_API_KEY` environment variable or local `.env`. Raw responses
are archived under `storage/raw/`; normalized observations are stored in
`eia_natgas_prices` in the configured SQLite database, with exactly three columns:

| Column | Meaning |
| --- | --- |
| `trade_date` | EIA observation date |
| `contract` | Dated delivery contract, such as `NGG24` for February 2024 |
| `value` | Published price in dollars per MMBtu |

The primary key is `(trade_date, contract)`. The table holds the latest captured
prices; raw files retain source snapshots. Missing prices remain null; holidays
and gaps are not filled.

Values follow the daily API. EIA's archived weekly tables sometimes disagree:
on August 25, 2016, the [daily Contract 2 history](https://www.eia.gov/dnav/ng/hist/rngc2d.htm)
reports 2.885, while the [weekly October-contract table](https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/2016/09_01/)
shows 2.827. The scraper does not replace daily values with weekly-report values.

```python
from data.eia.natgas.prices.api import get_prices

prices = get_prices(contracts="NGG24", start_date="2023-10-01", end_date="2024-01-31")
```

```sql
SELECT trade_date, contract, value
FROM eia_natgas_prices
WHERE contract = 'NGG24'
ORDER BY trade_date;
```

These are **real published prices**, separate from **dummy backtest** logic.
Contract identities follow NYMEX rule 220102.F: trading ends three settlement
business days before the delivery month begins. The expiring contract remains
rank 1 on its last trading day; EIA advances the ranks afterward. The historical
calendar includes holiday observance, Good Friday, and normal settlement on
December 31, 2021. Date mapping is restricted to the window above.

Contract 1 supplies valuation prices when a prior NG2 holding becomes NG1 after
a monthly roll. Dummy strategies continue to select NG2, NG3, and NG4.

Only the portion of each contract's history appearing in EIA ranks 1–4 is
available. No prices outside those ranks, roll adjustments, or trading returns
are invented.

Date bounds are configured in `config.yaml`. The scraper rejects date ranges
ending after EIA's final publication and responses that do not span the requested
history. `--force` processes an unchanged capture, including after a table rebuild.

[EIA source](https://www.eia.gov/dnav/ng/ng_pri_fut_s1_d.htm),
[series definitions](https://www.eia.gov/dnav/ng/TblDefs/ng_pri_fut_tbldef2.asp),
[NYMEX expiration rule](https://www.cmegroup.com/rulebook/NYMEX/2/220.pdf),
[CME year-end settlement advisory](https://www.cmegroup.com/tools-information/holiday-calendar/files/2021-new-years-advisory.pdf).
