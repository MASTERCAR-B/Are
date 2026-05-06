"""Example lane: SMA-crossover trend follower.

This is a *reference* implementation showing how to write a lane that
plugs into the arena framework. Copy this file, rename the class, and
implement your own ``generate_candidates`` to ship your strategy.

Mechanics
---------
* Timeframe: 15m candles only (the simplest possible setup).
* Direction: LONG when SMA(fast) crosses ABOVE SMA(slow); SHORT on the
  reverse cross.
* Entry: market at the close of the cross-confirming bar.
* Stop:  ±1% from entry.
* TP:    ±2% from entry (1:2 R/R).
* Expiry: 96 bars (24 hours on 15m).

What the framework does for you
-------------------------------
1. Loads the CSV(s) per ``needed_timeframes`` for every asset in the
   universe you pass to ``python -m arena``.
2. Calls ``validate_data`` once to assert your CSVs are present.
3. Calls ``generate_candidates`` to get a chronological list of
   ``CandidateRow`` (one per setup, already simulated forward via
   ``simulate_trade``).
4. Routes those candidates through the live-equivalent risk router
   (``arena.framework.risk_router``) for every account YAML you list.
5. Computes per-day equity, max-DD, breach detection, verdict.
6. Writes HTML + JSON + Markdown reports.

What you need to do
-------------------
Implement ``generate_candidates`` so it returns a chronologically-sorted
list of ``CandidateRow`` over the requested window. That's it. The risk
router and account simulation come for free.

Test your lane with:

    python -m arena --lane example_sma_cross \\
        --window 2026-01-01:2026-03-31 \\
        --accounts example_50k --workers 4 --allow-dirty
"""

from __future__ import annotations

import bisect
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Sequence

from arena.framework.adapter import signal_to_setup
from arena.framework.simulator import simulate_trade
from arena.lanes.base import CandidateRow, LaneAdapter
from arena.models import Candle, MarketContext, Signal


FAST_PERIOD = 20
SLOW_PERIOD = 50
RISK_PCT = 0.01     # 1% stop distance
TP_PCT = 0.02       # 2% target (1:2 R/R)
EXPIRES_AFTER_BARS = 96   # 24h on 15m
ENTRY_TIMEFRAME = "15m"

EXAMPLE_UNIVERSE = ("BTC", "ETH", "SOL")


def _sma(values: Sequence[float], period: int) -> list[float | None]:
    """Trailing simple moving average; first ``period-1`` outputs are None."""
    out: list[float | None] = []
    rolling = 0.0
    for i, v in enumerate(values):
        rolling += v
        if i >= period:
            rolling -= values[i - period]
        out.append(rolling / period if i >= period - 1 else None)
    return out


def _build_signal(
    *,
    asset: str,
    direction: str,
    entry: float,
) -> Signal:
    if direction == "LONG":
        stop = entry * (1.0 - RISK_PCT)
        tp = entry * (1.0 + TP_PCT)
    else:
        stop = entry * (1.0 + RISK_PCT)
        tp = entry * (1.0 - TP_PCT)
    return Signal(
        direction=direction,
        entry_price=entry,
        stop_loss=stop,
        take_profit=tp,
        grade="B",
        score=5,
        strategy_id="example_sma_cross",
        lane_id="example_sma_cross",
        setup_family="trend_follow_sma",
        metadata={
            "fast": FAST_PERIOD,
            "slow": SLOW_PERIOD,
            "entry_type": "MARKET",
        },
    )


def _build_for_asset(
    *,
    asset: str,
    candles_15m: list[Candle],
    start: datetime,
    end: datetime,
) -> list[CandidateRow]:
    if len(candles_15m) <= SLOW_PERIOD:
        return []
    closes = [c.close for c in candles_15m]
    fast = _sma(closes, FAST_PERIOD)
    slow = _sma(closes, SLOW_PERIOD)
    times = [c.timestamp for c in candles_15m]
    rows: list[CandidateRow] = []

    # Need both SMAs at i-1 and i to detect a cross.
    lo = bisect.bisect_left(times, start)
    hi = bisect.bisect_right(times, end)
    for i in range(max(lo, SLOW_PERIOD), hi):
        f_prev, f_now = fast[i - 1], fast[i]
        s_prev, s_now = slow[i - 1], slow[i]
        if f_prev is None or s_prev is None or f_now is None or s_now is None:
            continue

        cross_up = f_prev <= s_prev and f_now > s_now
        cross_dn = f_prev >= s_prev and f_now < s_now
        if not (cross_up or cross_dn):
            continue

        direction = "LONG" if cross_up else "SHORT"
        candle = candles_15m[i]

        signal = _build_signal(asset=asset, direction=direction, entry=candle.close)
        ctx = MarketContext(
            asset=asset,
            timestamp=candle.timestamp,
            regime="UNKNOWN",
            price=candle.close,
            daily_trend="UNKNOWN",
            h4_trend="UNKNOWN",
        )
        setup = signal_to_setup(
            signal,
            ctx,
            config_hash="arena_example_sma_cross",
            setup_defaults={
                "entry_timeframe": ENTRY_TIMEFRAME,
                "expires_after_bars": EXPIRES_AFTER_BARS,
                "entry_type": "MARKET",
            },
        )

        # Future bars to resolve the trade. Skip the entry bar itself
        # (already captured in entry_price) and pass the next bars to
        # the simulator.
        future_start = i + 1
        future_end = future_start + EXPIRES_AFTER_BARS
        future = candles_15m[future_start:future_end]
        if not future:
            continue
        trade = simulate_trade(setup, future)
        rows.append(CandidateRow(
            asset=asset,
            direction=direction,
            entry_timestamp=trade.entry_timestamp,
            exit_timestamp=trade.exit_timestamp,
            entry_price=float(setup.entry_price),
            stop_loss=float(setup.stop_loss),
            take_profit=float(setup.take_profit),
            r_multiple=float(trade.r_multiple),
            setup=setup,
            metadata=dict(signal.metadata),
        ))
    return rows


class ExampleSmaCrossLane(LaneAdapter):
    """SMA(20)/SMA(50) crossover on 15m candles.

    Replace this with your own lane: copy the file, change the class
    name, change ``name`` and ``needed_timeframes``, and reimplement
    ``_build_for_asset``.
    """

    name = "example_sma_cross"
    needed_timeframes = ("15m",)

    def validate_data(self, asset_data: dict[str, dict[str, list]]) -> None:
        for asset, frames in asset_data.items():
            if "15m" not in frames or not frames["15m"]:
                raise RuntimeError(
                    f"example_sma_cross lane: asset {asset!r} missing 15m timeframe"
                )

    def generate_candidates(
        self,
        asset_data: dict[str, dict[str, list]],
        *,
        start: datetime,
        end: datetime,
        workers: int,
    ) -> list[CandidateRow]:
        self.validate_data(asset_data)
        rows: list[CandidateRow] = []

        if workers > 1 and len(asset_data) > 1:
            with ProcessPoolExecutor(
                max_workers=min(workers, len(asset_data))
            ) as pool:
                futs = {
                    pool.submit(
                        _build_for_asset,
                        asset=asset,
                        candles_15m=frames["15m"],
                        start=start,
                        end=end,
                    ): asset
                    for asset, frames in asset_data.items()
                }
                for idx, fut in enumerate(as_completed(futs), 1):
                    asset = futs[fut]
                    asset_rows = fut.result()
                    rows.extend(asset_rows)
                    print(
                        f"  [{idx}/{len(asset_data)}] {asset}: "
                        f"candidates={len(asset_rows)} done",
                        flush=True,
                    )
        else:
            for idx, (asset, frames) in enumerate(asset_data.items(), 1):
                asset_rows = _build_for_asset(
                    asset=asset,
                    candles_15m=frames["15m"],
                    start=start,
                    end=end,
                )
                rows.extend(asset_rows)
                print(
                    f"  [{idx}/{len(asset_data)}] {asset}: "
                    f"candidates={len(asset_rows)}",
                    flush=True,
                )

        rows.sort(key=lambda r: (r.entry_timestamp, r.asset, r.direction))
        return rows
