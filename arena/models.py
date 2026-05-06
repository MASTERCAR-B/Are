"""Vendored data models for the arena package.

Pinned snapshot of the strategy/backtest model contracts so the arena
does not break when ``src/strategy/models.py`` or ``src/backtest/models.py``
are edited as part of in-flight strategy/backtest development.

Vendored from:
  - src/strategy/models.py — Candle, MarketContext, Signal, Setup, RouteScope
  - src/backtest/models.py  — TradeResult (the only backtest model the arena needs)

Pin date: 2026-05-06.
Repin step: copy the public dataclasses from the source files above into this file.
The arena framework / lanes / pinned detector code import from here, never from src/.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


# ── Strategy contract models ─────────────────────────────────────────────────

@dataclass(frozen=True)
class RouteScope:
    """Describes where a specialist is allowed to trade."""

    regimes: frozenset[str]
    assets: frozenset[str]
    setup_families: frozenset[str]

    def matches(self, *, asset: str, regime: str) -> bool:
        return asset in self.assets and regime in self.regimes


@dataclass(frozen=True)
class Candle:
    """Minimal OHLCV candle used by the context builder and backtests."""

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class MarketContext:
    """A compact, precomputed market snapshot for strategy decisions."""

    asset: str
    timestamp: datetime
    regime: str
    price: float
    daily_trend: str
    h4_trend: str
    daily_structure_state: str | None = None
    daily_structure_quality: float | None = None
    h4_structure_state: str | None = None
    h4_structure_quality: float | None = None
    h4_trend_clean: bool = False
    h4_last_structure_event: str | None = None
    intraday_structure_state: str | None = None
    intraday_structure_quality: float | None = None
    intraday_trend_clean: bool = False
    intraday_last_structure_event: str | None = None
    bundle_id: str = "core_crypto_v1"
    liquidity_tier: str = "high"
    support_level: float | None = None
    resistance_level: float | None = None
    pullback_depth_pct: float | None = None
    overhead_resistance_pct: float | None = None
    funding_rate: float | None = None
    daily_rsi: float | None = None
    daily_supertrend_value: float | None = None
    daily_supertrend_direction: str | None = None
    daily_log_return_20: float | None = None
    h4_rsi: float | None = None
    h4_macd_line: float | None = None
    h4_macd_signal: float | None = None
    h4_macd_histogram: float | None = None
    h4_supertrend_value: float | None = None
    h4_supertrend_direction: str | None = None
    h4_bollinger_basis: float | None = None
    h4_bollinger_upper: float | None = None
    h4_bollinger_lower: float | None = None
    h4_bollinger_percent_b: float | None = None
    h4_volume_profile_poc: float | None = None
    h4_volume_profile_value_area_low: float | None = None
    h4_volume_profile_value_area_high: float | None = None
    intraday_rsi: float | None = None
    intraday_macd_line: float | None = None
    intraday_macd_signal: float | None = None
    intraday_macd_histogram: float | None = None
    intraday_supertrend_value: float | None = None
    intraday_supertrend_direction: str | None = None
    intraday_bollinger_basis: float | None = None
    intraday_bollinger_upper: float | None = None
    intraday_bollinger_lower: float | None = None
    intraday_bollinger_percent_b: float | None = None
    intraday_bollinger_bandwidth_pct: float | None = None
    volume_delta: float | None = None
    volume_delta_bias: str | None = None
    structure_break_long: bool = False
    structure_break_short: bool = False
    dom_pressure: float | None = None
    whale_heatmap_support: float | None = None
    whale_heatmap_resistance: float | None = None
    whale_buy_activity: float | None = None
    whale_sell_activity: float | None = None
    volume_pullback_contracting: bool = False
    volume_rebound_expanding: bool = False
    micro_reclaim: bool = False
    micro_higher_low: bool = False
    h4_range_position: str | None = None
    h4_range_flags: tuple[str, ...] = ()
    h4_price_to_range_low: float | None = None
    h4_price_to_range_high: float | None = None
    h4_range_width_pct: float | None = None
    structure_bullish_break: bool = False
    structure_bearish_break: bool = False
    structure_break_direction: str | None = None
    bearish_structure_break: bool = False
    risk_off_event: bool = False
    h1_trend: str | None = None
    h1_supertrend_direction: str | None = None
    h1_close_above_ema50: bool | None = None
    h1_rsi_14: float | None = None
    h1_volume_ratio_20: float | None = None
    h1_lower_wick_ratio: float | None = None
    h1_atr_14: float | None = None
    h1_bar_close_above_open: bool | None = None
    h1_oversold_touches_20: int | None = None
    h1_accumulation_zone_low: float | None = None
    h1_accumulation_zone_high: float | None = None
    h1_bars_since_last_oversold_touch: int | None = None
    h1_upper_wick_ratio: float | None = None
    h1_recent_pump_pct_4h: float | None = None
    h1_swing_high: float | None = None
    h1_prior_swing_high: float | None = None
    h1_rsi_at_prior_swing_high: float | None = None
    h1_swing_low: float | None = None
    h1_prior_swing_low: float | None = None
    h1_rsi_at_prior_swing_low: float | None = None
    h1_range_reclaim_zone_low: float | None = None
    h1_range_reclaim_level: float | None = None
    h1_range_reclaim_zone_high: float | None = None
    h1_range_sweep_low: float | None = None
    h1_range_resistance: float | None = None
    h1_range_touch_count: int | None = None
    h1_range_sweep_pct: float | None = None
    h1_range_height_pct: float | None = None
    h1_range_zone_width_pct: float | None = None
    h1_range_entry_above_reclaim_pct: float | None = None
    h1_range_resistance_rr: float | None = None
    hidden_liquidity_zones: tuple[Any, ...] = ()
    h4_volume_ratio_20: float | None = None
    h4_bar_close_above_open: bool | None = None
    h4_lower_wick_ratio: float | None = None
    h4_broke_prior_day_low: bool | None = None
    h4_atr_14: float | None = None
    h4_rsi_14: float | None = None
    h4_ema_50: float | None = None
    h4_ema_200: float | None = None
    h4_ema_200_slope_20: float | None = None
    h4_swing_low: float | None = None
    h4_prior_swing_low: float | None = None
    h4_swing_high: float | None = None
    h4_prior_swing_high: float | None = None
    h4_rsi_at_prior_swing_high: float | None = None
    h4_rsi_at_prior_swing_low: float | None = None
    h4_upper_wick_ratio: float | None = None
    h4_recent_5bar_high: float | None = None
    h4_bb_upper_2sd: float | None = None
    h4_bb_lower_2sd: float | None = None
    h4_bb_width_pct: float | None = None
    h4_bb_squeeze_count: int | None = None
    h4_bar_range_atr_ratio: float | None = None
    h4_recent_6bar_high: float | None = None
    h4_recent_drop_pct_8bar: float | None = None
    h4_consolidation_range_4bar: float | None = None
    h4_consolidation_high_4bar: float | None = None
    h4_consolidation_low_4bar: float | None = None
    h4_atr_prior_12bar: float | None = None
    h4_last_close_pct_change: float | None = None
    btc_h4_last_close_pct_change: float | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Signal:
    """Portable specialist output that can be adapted into an executable setup."""

    direction: str
    entry_price: float
    stop_loss: float
    take_profit: float
    grade: str
    score: int
    strategy_id: str
    lane_id: str
    setup_family: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Setup:
    """Canonical setup object used by backtest and live execution."""

    setup_id: str
    schema_version: str
    config_hash: str
    asset: str
    direction: str
    grade: str
    score: int
    strategy_id: str
    lane_id: str
    bundle_id: str
    entry_price: float
    entry_type: str
    entry_condition: str
    stop_loss: float
    take_profit: float
    take_profit_2: float | None
    risk_reward: float
    timeframe_analysis: dict[str, dict[str, Any]]
    signals: list[str]
    invalidation: str
    timestamp: datetime
    expires_at: datetime


# ── Backtest result model (the only one the arena needs) ────────────────────

@dataclass(frozen=True)
class TradeResult:
    """Resolved trade outcome from a single setup."""

    asset: str
    strategy_id: str
    lane_id: str
    setup_id: str
    entry_timestamp: datetime
    exit_timestamp: datetime
    outcome: str
    r_multiple: float
    entry_price: float
    exit_price: float
    stop_loss: float
    take_profit: float
    trailing_stop_active: bool = False
    exit_reason: str = ""
    mfe_r: float | None = None
    mae_r: float | None = None
    tp_distance_r: float | None = None
