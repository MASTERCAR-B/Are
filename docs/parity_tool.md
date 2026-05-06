# Parity tool - python -m arena.parity

Compares the candidates an arena lane would emit against the
`signal_fired` events captured in a paper-trading ledger over the
same window. Catches:

- Detector / filter drift between live runner and arena pin
- Off-by-N timestamp issues (15m bar-open vs bar-close, 1H rolling
  buffer cutoffs)
- Dedup / re-fire bugs (same setup logged 5 times in 7 hours when
  one fire was expected)

## Ledger format

The tool reads JSONL with one event per line. Required event types:

```json
{"ts": "2026-05-02T07:00:02Z", "type": "startup",
 "account_id": "acc_123", "payload": {"lane": "my_lane"}}

{"ts": "2026-05-02T07:00:02Z", "type": "signal_fired",
 "account_id": "acc_123",
 "payload": {"asset": "BTC", "direction": "SHORT",
             "grade": "A", "score": 7,
             "signal_id": "abc",  "signals": ["my_setup"]}}
```

Optional: `shutdown` events with `{final_balance: ...}` in the payload.

## Usage

```bash
python -m arena.parity \
    --ledger path/to/your_ledger.jsonl \
    --lane my_lane \
    --window 2026-05-01:2026-05-03 \
    --accounts example_50k \
    --workers 4 \
    --tolerance-min 15 \
    --max-miss-pct 5.0 \
    --max-extra-pct 5.0 \
    --allow-dirty
```

Filters:
- `--ledger-account ACC` - only signals for this account_id
- `--ledger-lane LANE` - only signals from accounts whose startup
  events listed this lane (defaults to `--lane`)

Tolerances:
- `--tolerance-min` - match window in minutes (default 15)
- `--max-miss-pct` - PASS if ledger-only count <= this %
- `--max-extra-pct` - PASS if arena-only count <= this %

## Output

- Console: JSON summary with verdict
- `data/reports/parity_<lane>_<window>_<sha>.md` - markdown report
- `data/benchmarks/parity_<lane>_<window>_<sha>.json` - full machine-readable

Exit code 0 on PASS, 1 on FAIL.

## Reading the diff

The markdown report breaks the diff into three buckets:

- matched - ledger signal paired with an arena candidate within
  tolerance. Direction-disagreements among matched are flagged
  separately.
- ledger_only - live emitted, arena did not. Arena drift / detector
  staleness / data drift between local CSV and live data feed.
- arena_only - arena emitted, live did not. Often explained by
  live downtime in the window, or live having a tighter pre-signal
  filter than arena reproduces.

## Common false-failures

Live runners restart, miss bars, or skip days. Arena replays the
whole window continuously. So `arena_only` is naturally inflated by
the % of the window the live runner was down. To diagnose: check the
ledger for `startup`/`shutdown` events around the window.
