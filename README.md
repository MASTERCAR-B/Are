# evals-arena

A standalone, no-leakage backtest harness for testing trading
strategies against live-equivalent risk and prop-firm-style account
constraints.

Built around a small `LaneAdapter` plug-in contract: write a class
that emits trade candidates, plug it in, get a verdict. The framework
owns the time loop, the live-equivalent risk router, account drawdown
tracking, breach detection, and reporting.

## What you get

- `arena/framework/` - time-loop runner, risk router, account
  simulator, manifest, HTML/JSON/Markdown reporters. Self-contained;
  no external trading code dependencies.
- `arena/lanes/example_sma_cross.py` - a clean reference lane (SMA
  20/50 crossover on 15m candles, 1:2 R/R, 24h expiry). Copy this file
  and reimplement `_build_for_asset` to ship your own strategy.
- `arena/configs/example_50k.yaml` - an example $50K prop-firm account
  spec (4% trailing EOD DD, 6% profit target, $750 max trade risk).
- `arena/parity.py` - a CLI tool that compares arena candidates to
  live `signal_fired` events from a paper-trading ledger, so you can
  validate that arena reproduces what your live runner emitted.
- `tests/test_arena_leakage.py` - smoke tests gating against simulator
  bias and look-ahead leaks.

## Quickstart

```bash
# 1. Install
python -m venv .venv
source .venv/bin/activate   # or .venv\Scripts\activate on Windows
pip install -r requirements.txt

# 2. Get historical OHLC CSVs into data/market/<ASSET>/<TF>.csv
#    Required format: columns timestamp,open,high,low,close,volume.
#    See docs/data_format.md.

# 3. Run the example lane
python -m arena \
    --lane example_sma_cross \
    --window 2026-01-01:2026-03-31 \
    --accounts example_50k \
    --workers 4 \
    --allow-dirty

# 4. Inspect the verdict
ls data/reports/      # HTML report
ls data/benchmarks/   # JSON + per-trade CSV
```

## Writing your own lane

Copy `arena/lanes/example_sma_cross.py` to a new file, e.g.
`arena/lanes/my_strategy.py`. Implement the two abstract methods of
`LaneAdapter`:

- `validate_data(asset_data)` - assert your CSVs have the timeframes
  you need.
- `generate_candidates(asset_data, *, start, end, workers)` - emit a
  chronologically-sorted list of `CandidateRow` over the window.

Then register it in `arena/cli.py` (and `arena/parity.py` if you want
parity testing):

```python
from arena.lanes.my_strategy import MyStrategyLane

LANE_TABLE = {
    "example_sma_cross": ExampleSmaCrossLane,
    "my_strategy": MyStrategyLane,   # <-- add this
}
```

See `docs/lane_contract.md` for the full contract and gotchas.

## Running parity against a live ledger

If you have a paper-trading ledger that logs `signal_fired` events
(JSONL, one event per line), the parity tool replays the same window
through arena and tells you if arena reproduces what live emitted:

```bash
python -m arena.parity \
    --ledger path/to/your_ledger.jsonl \
    --lane my_strategy \
    --window 2026-05-01:2026-05-03 \
    --accounts example_50k \
    --allow-dirty
```

Output: PASS/FAIL plus a markdown report under `data/reports/`. See
`docs/parity_tool.md` for the full ledger schema and tolerance flags.

## Running the leakage smoke

```bash
pytest tests/test_arena_leakage.py -v
```

Four tests:
- `test_oracle_wr_bounded` - oracle (peeks 1 bar ahead) WR <= 65%
- `test_random_wr_bounded` - random direction WR in [40%, 60%]
- `test_oracle_beats_random_or_ties` - sanity: future info shouldn't lose
- `test_anti_oracle_wr_complements_oracle` - direction routing isn't inverted

If any fail, the simulator has a real bias or leak. Don't ship without
green tests.

## Architecture in 30 seconds

```
LaneAdapter.generate_candidates()   ->   CandidateRow stream
                                    |
                                    v
                       arena/framework/risk_router.route_like_live()
                                    |
                                    v
                       arena/framework/metrics.daily_equity_curve()
                                    |
                                    v
              HTML / JSON / Markdown reports + manifest (git sha,
              dataset hashes, run-config hash, pin date)
```

The framework is single-process; per-asset parallelism lives inside
`LaneAdapter.generate_candidates` via `ProcessPoolExecutor`.

## Repo layout

```
evals-arena/
|-- arena/
|   |-- cli.py             # python -m arena ... entry point
|   |-- parity.py          # python -m arena.parity ... parity tool
|   |-- models.py          # Candle, MarketContext, Setup, Signal, TradeResult
|   |-- framework/         # runner, risk router, simulator, etc.
|   |-- lanes/             # LaneAdapter base + example
|   |-- configs/           # account YAMLs
|   `-- pinned/            # frozen strategy snapshots (optional)
|-- data/
|   `-- market/            # OHLC CSVs go here
|-- tests/
|   `-- test_arena_leakage.py
`-- docs/
    |-- lane_contract.md
    |-- parity_tool.md
    `-- data_format.md
```

## License

MIT. See LICENSE.
