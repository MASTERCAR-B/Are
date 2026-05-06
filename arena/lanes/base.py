"""Lane adapter ABC.

A lane adapter glues a live trading lane (HOB, fade, scalp, trend_long,
chop) to the arena framework. It owns:

- which timeframes the lane needs loaded from CSV
- how to generate raw setup candidates over a window (no risk gating)
- which strategies the lane implements (the arena reuses the strategy
  template's own logic where stable; for HOB we bypass the template
  because its filter dependency is unstable today — see arena/pinned/)

The framework owns the time loop, risk routing, accounting, and
reporting. Lanes never see the account state — they emit candidates,
the risk router decides what to trade.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Sequence


@dataclass(frozen=True)
class CandidateRow:
    """One emitted setup, simulated forward to its exit.

    Mirrors `scripts/live_hob_parity_replay.py:CandidateRow`.

    `pnl_per_unit_risk` is the realized R-multiple net of any fees the
    simulator applied. The risk router translates that into account
    PnL by sizing the position based on the account's per-trade risk
    cap.
    """

    asset: str
    direction: str  # "LONG" | "SHORT"
    entry_timestamp: datetime
    exit_timestamp: datetime
    entry_price: float
    stop_loss: float
    take_profit: float
    r_multiple: float
    setup: Any            # the original src.strategy.models.Setup
    metadata: dict[str, Any]


class LaneAdapter(ABC):
    """One per live trading lane. Lifecycle:

      1. `validate_data(asset_data)` — assert the loaded CSV has the
         needed timeframes per asset; raise loudly otherwise.
      2. `generate_candidates(asset_data, start, end)` — emit a
         chronologically-sorted list of `CandidateRow` over the window.

    Workers parallelize per-asset within `generate_candidates`; the
    lane is responsible for being multiprocess-safe (no shared mutable
    state across asset workers).
    """

    name: str
    needed_timeframes: tuple[str, ...]

    @abstractmethod
    def validate_data(self, asset_data: dict[str, dict[str, list]]) -> None:
        """Raise loudly on missing timeframes or otherwise unfit data."""

    @abstractmethod
    def generate_candidates(
        self,
        asset_data: dict[str, dict[str, list]],
        *,
        start: datetime,
        end: datetime,
        workers: int,
    ) -> Sequence[CandidateRow]:
        """Emit chronological candidates over [start, end] across all assets."""
