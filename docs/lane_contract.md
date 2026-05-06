# Lane contract

Every lane is a subclass of `arena.lanes.base.LaneAdapter`. Minimum:

```python
from arena.lanes.base import CandidateRow, LaneAdapter

class MyLane(LaneAdapter):
    name = "my_lane"
    needed_timeframes = ("15m", "1H")  # CSVs that must be present per asset

    def validate_data(self, asset_data):
        for asset, frames in asset_data.items():
            for tf in self.needed_timeframes:
                if tf not in frames or not frames[tf]:
                    raise RuntimeError(f"{asset!r} missing {tf!r}")

    def generate_candidates(self, asset_data, *, start, end, workers):
        rows = []
        for asset, frames in asset_data.items():
            # ... your logic ...
            rows.append(CandidateRow(
                asset=asset,
                direction="LONG",  # or "SHORT"
                entry_timestamp=...,
                exit_timestamp=...,
                entry_price=...,
                stop_loss=...,
                take_profit=...,
                r_multiple=...,    # net of fees, from arena.framework.simulator
                setup=...,         # the canonical Setup object
                metadata={...},
            ))
        rows.sort(key=lambda r: (r.entry_timestamp, r.asset, r.direction))
        return rows
```

## What r_multiple means

`r_multiple` is the realized R-multiple after the simulator resolves
the trade against future bars. The risk router then translates it into
account dollar PnL by sizing the position based on the account's
per-trade risk cap.

You should produce `r_multiple` by calling
`arena.framework.simulator.simulate_trade(setup, future_candles)`.
Don't try to compute it yourself - the simulator handles fees,
slippage haircut, conservative bar ordering on stop-and-target same-bar
hits, and timeout resolution.

## Look-ahead discipline

The framework can't enforce no-look-ahead by inspection - it's your
job to only consume bars and features that would be visible at
decision time. Specifically:

- When iterating bar `i`, the strategy may read bars `0..i` (closed
  bars only).
- The strategy may NOT read `candles[i+1]` for a decision at `i`.
- Pass bars `[i+1..i+1+expires_after]` to `simulate_trade` as the
  resolution window.
- If your lane uses zones / levels / regimes, recompute them at every
  decision time (or maintain them with a rolling buffer that excludes
  the future).

To verify: run `pytest tests/test_arena_leakage.py -v`. The oracle
test will fail if your lane is leaking future information into the
decision.

## Per-asset parallelism

Use `ProcessPoolExecutor` inside `generate_candidates` for per-asset
work. The example lane shows the pattern. The framework runs lanes
single-process at the top level (the lane owns parallelism inside).

Workers must be deterministic given a fixed seed and fixed input data.
Don't read from shared mutable state, environment variables, or the
filesystem inside the worker function.

## Registering the lane

Add it to `LANE_TABLE` in both `arena/cli.py` and `arena/parity.py`:

```python
from arena.lanes.my_lane import MyLane

LANE_TABLE = {
    "example_sma_cross": ExampleSmaCrossLane,
    "my_lane": MyLane,
}
```

If your lane has a default universe (which assets it expects), add a
case in `_default_universe`.
