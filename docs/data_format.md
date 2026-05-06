# Data format

Arena reads OHLC candle CSVs from `data/market/<ASSET>/<TF>.csv`. One
file per (asset, timeframe). Required columns:

```
timestamp,open,high,low,close,volume
```

`timestamp` may be:
- ISO 8601 string (`2026-01-15T12:00:00Z` or `2026-01-15T12:00:00+00:00`)
- Unix epoch seconds (integer)
- Unix epoch milliseconds (integer)

Internally everything is normalized to UTC.

## Example

```
data/market/BTC/15m.csv
data/market/BTC/1H.csv
data/market/BTC/4H.csv
data/market/ETH/15m.csv
data/market/ETH/1H.csv
```

## Fetching data

The arena does not ship a data fetcher. Recommended sources:
- Binance public market data: https://data.binance.vision/
- ccxt library for live fetching during development

Whatever source you use, the candles must be bar-open-timestamped
(i.e. the bar at `12:00` covers `[12:00, 12:15)` for 15m).
Bar-close-timestamped data will produce subtle off-by-one bugs in
multi-timeframe lanes.

## Validation

The framework does not deeply validate input data. If your CSVs have
gaps, duplicates, or mis-aligned timestamps, the lane's strategy
output will be garbage. Recommended sanity checks before running:

- monotonically increasing timestamps
- no duplicate timestamps
- no time gaps larger than the timeframe
- low <= open, close <= high on every bar
- positive volume
