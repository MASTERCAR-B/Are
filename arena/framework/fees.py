"""Vendored fee/slippage cost model for arena simulations.

Pinned snapshot of ``src/execution/fees.py``. Pin date: 2026-05-06.

Repin step: copy the constants and the four public callables from the
source file. Keep the env-var overrides intact — the same EVALSAUTO_RT_COST_PCT
must work for both the live runner and the arena replay so they agree.

NOTE (2026-05-06 forensic finding): the round-trip cost model is the
single largest contributor to the HOB lane bleed (~27,000R of fee bill on
a strategy that's gross +4,843R). When the cost model is revisited, edit
the source file under src/execution/ AND repin this file in lock-step.
"""

from __future__ import annotations

import os


# Latest user-provided fee sample implies about 4 bps commission per side on
# normal-size crypto fills, with cent rounding on tiny fills.
REFERENCE_COMMISSION_BPS_PER_SIDE = 4.0
REFERENCE_COMMISSION_RATE_PER_SIDE = REFERENCE_COMMISSION_BPS_PER_SIDE / 10_000.0

# Keep a conservative 1 bp per-side slippage buffer in backtests/replays.
REFERENCE_SLIPPAGE_BPS_PER_SIDE = 1.0
REFERENCE_SLIPPAGE_RATE_PER_SIDE = REFERENCE_SLIPPAGE_BPS_PER_SIDE / 10_000.0

# Percent-of-notional round trip: (4 bps commission + 1 bp slippage) * 2 sides.
DEFAULT_ROUND_TRIP_COST_PCT = (
    2.0 * (REFERENCE_COMMISSION_BPS_PER_SIDE + REFERENCE_SLIPPAGE_BPS_PER_SIDE) / 100.0
)


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return default


def paper_fee_rate_per_side() -> float:
    """Return per-fill fee rate as a decimal fraction.

    Example: 0.0004 means 0.04% / 4 bps per side.
    """
    return env_float(
        "EVALSAUTO_FEE_RATE_PER_SIDE",
        REFERENCE_COMMISSION_RATE_PER_SIDE,
    )


def round_trip_cost_pct() -> float:
    """Return backtest fee+slippage round-trip cost as a percent."""
    return env_float("EVALSAUTO_RT_COST_PCT", DEFAULT_ROUND_TRIP_COST_PCT)


def fill_commission_usd(
    *,
    price: float,
    quantity: float,
    fee_rate: float | None = None,
) -> float:
    rate = paper_fee_rate_per_side() if fee_rate is None else max(0.0, float(fee_rate))
    return abs(float(price) * float(quantity)) * rate
